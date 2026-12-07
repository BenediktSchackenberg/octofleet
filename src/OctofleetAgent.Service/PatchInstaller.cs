using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;

namespace OctofleetAgent.Service;

/// <summary>
/// Installs Windows Updates via the WUA COM API (Microsoft.Update.Session).
/// Called by JobPoller when command_type is "patch_install".
/// </summary>
public static class PatchInstaller
{
    /// <summary>Default time limit of a patch_install job (the installation itself is never stopped)</summary>
    public static readonly TimeSpan InstallTimeout = TimeSpan.FromMinutes(30);

    public static async Task<PatchInstallResult> InstallPatchesAsync(
        List<string> kbIds, string rebootPolicy, string? rebootScheduleTime,
        ILogger logger, CancellationToken ct, IReadOnlyDictionary<string, string>? updateIds = null, bool includeDrivers = false)
    {
        updateIds ??= new Dictionary<string, string>();
        logger.LogInformation("PatchInstaller: Installing {Count} patches: {KBs}", kbIds.Count, string.Join(", ", kbIds));

        var result = new PatchInstallResult();

        if (!RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
        {
            result.ErrorMessage = "PatchInstaller only runs on Windows";
            return result;
        }

        // COM calls on a dedicated thread
        await Task.Run(() =>
        {
            dynamic? session = null;
            try
            {
                var sessionType = Type.GetTypeFromProgID("Microsoft.Update.Session");
                if (sessionType == null)
                {
                    result.ErrorMessage = "Windows Update Session COM not available";
                    return;
                }

                session = Activator.CreateInstance(sessionType);
                if (session == null) { result.ErrorMessage = "Failed to create Update Session"; return; }

                // --- Search --- with the scan's criteria (UpdateSearchPolicy): an update the list hid by
                // policy (a driver) is never installed, and Microsoft Update is never searched online when
                // a policy turns access to it off
                // includeDrivers: drivers chosen from an "Include drivers this time" search - searched with the
                // same criteria, and only the chosen update IDs (UpdateSearchPolicy.MayInstall)
                var plan = PatchScanner.CurrentPlan(includeDrivers);
                if (plan.Blocked)
                {
                    result.ErrorMessage = UpdateSearchPlan.BlockedError;
                    foreach (var kb in kbIds) result.FailedKBs.Add(kb);
                    PatchInstallCheck.FillOutcomes(result);
                    logger.LogWarning("PatchInstaller: {Error}", result.ErrorMessage);
                    return;
                }
                logger.LogInformation("PatchInstaller: Searching for updates ({Criteria}, server selection {Selection})...", plan.Criteria, plan.ServerSelection);
                dynamic searcher = session.CreateUpdateSearcher();
                searcher.ServerSelection = plan.ServerSelection;
                dynamic searchResult = searcher.Search(plan.Criteria);

                // Filter to requested KB IDs
                var kbSet = new HashSet<string>(kbIds, StringComparer.OrdinalIgnoreCase);

                // Build collection of matching updates
                var updateCollType = Type.GetTypeFromProgID("Microsoft.Update.UpdateColl");
                dynamic toDownload = Activator.CreateInstance(updateCollType!)!;
                dynamic toInstall = Activator.CreateInstance(updateCollType!)!;

                var matched = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase); // kb -> title
                var installKeys = new List<string>(); // the requested key of each update in toInstall, same order
                var offered = new List<KnownUpdate>();
                foreach (object updateObject in searchResult.Updates)
                {
                    dynamic update = updateObject;
                    string? title = WindowsUpdateItems.Read(() => WindowsUpdateItems.Text((object?)update.Title), null, "Title");
                    string? id = WindowsUpdateItems.UpdateId(updateObject);
                    string? key = WindowsUpdateItems.UpdateKey(updateObject, title, id);
                    offered.Add(new KnownUpdate(key, id, WindowsUpdateItems.SupersededIds(updateObject)));
                    // A job queued before the agent read KBArticleIDs may name the update by its older key
                    // ("UPDATE-..." for e.g. a feature update): accept that one too, and answer by the requested key
                    string? oldKey = WindowsUpdateItems.UpdateKey(title, id);
                    string? kb = key != null && kbSet.Contains(key) ? key
                        : oldKey != null && kbSet.Contains(oldKey) ? oldKey : null;
                    if (kb != null && !UpdateSearchPolicy.MayInstall(plan, WindowsUpdateItems.Read(() => Convert.ToInt32((object?)update.Type ?? 1), 1, "Type"), id, updateIds.Values))
                    {
                        logger.LogWarning("PatchInstaller: {KB} is a driver that was not chosen by its update ID - not installed", kb);
                        kb = null;
                    }
                    if (kb != null && !matched.ContainsKey(kb))
                    {
                        // Accept EULA if needed
                        try { if (!update.EulaAccepted) update.AcceptEula(); }
                        catch (Exception ex) { logger.LogWarning("PatchInstaller: EULA of {KB} not accepted: {Error}", kb, ex.Message); }

                        toDownload.Add(update);
                        toInstall.Add(update);
                        installKeys.Add(kb);
                        matched[kb] = title ?? "";
                        result.AddTitle(kb, title);
                        logger.LogInformation("PatchInstaller: Matched {KB} - {Title}", kb, title);
                    }
                }

                // Requested updates the search no longer offers: the list was older than what Windows did
                // meanwhile. Installed, replaced or gone - not an installation error.
                var missing = kbSet.Where(kb => !matched.ContainsKey(kb)).ToList();
                if (missing.Count > 0)
                {
                    logger.LogInformation("PatchInstaller: not offered any more: {KBs} - checking installed updates and the history",
                        string.Join(", ", missing));
                    var outcomes = PatchInstallCheck.ClassifyMissing(missing, updateIds,
                        InstalledUpdates((object)searcher, logger), offered, ReadHistory((object)searcher, logger, 1000));
                    foreach (var (kb, outcome) in outcomes)
                    {
                        result.Outcomes[kb] = outcome;
                        logger.LogInformation("PatchInstaller: {KB}: {Outcome}{By}", kb, outcome.Outcome,
                            outcome.ReplacedBy != null ? $" by {outcome.ReplacedBy}" : "");
                    }
                    result.Note = PatchInstallCheck.Describe(outcomes);
                }

                if ((int)toInstall.Count == 0)
                {
                    // Nothing left to install: every requested update is accounted for
                    PatchInstallCheck.FillOutcomes(result);
                    return;
                }

                // --- Download ---
                logger.LogInformation("PatchInstaller: Downloading {Count} updates...", (int)toDownload.Count);
                dynamic downloader = session.CreateUpdateDownloader();
                downloader.Updates = toDownload;
                dynamic downloadResult = downloader.Download();

                int dlResultCode = (int)downloadResult.ResultCode;
                // orcSucceeded=2, orcSucceededWithErrors=3
                if (dlResultCode != 2 && dlResultCode != 3)
                {
                    result.ErrorMessage = $"Download failed with result code {dlResultCode}";
                    foreach (var kb in matched.Keys) result.FailedKBs.Add(kb);
                    PatchInstallCheck.FillOutcomes(result);
                    return;
                }
                logger.LogInformation("PatchInstaller: Download complete (code {Code})", dlResultCode);

                // --- Install ---
                logger.LogInformation("PatchInstaller: Installing {Count} updates...", (int)toInstall.Count);
                dynamic installer = session.CreateUpdateInstaller();
                installer.Updates = toInstall;
                var installStart = DateTime.UtcNow;
                dynamic installResult = installer.Install();

                int instResultCode = (int)installResult.ResultCode;
                result.RebootRequired = (bool)installResult.RebootRequired;

                for (int i = 0; i < (int)toInstall.Count; i++)
                {
                    // The key the server asked for (installKeys has the same order as toInstall)
                    string kb = installKeys[i];

                    dynamic updateResult = installResult.GetUpdateResult(i);
                    int itemCode = (int)updateResult.ResultCode;
                    int itemHResult = (int)updateResult.HResult;
                    result.Details[kb] = new PatchDetail(itemCode, itemHResult, "installer");
                    if (itemCode == 2) // succeeded
                    {
                        result.InstalledKBs.Add(kb);
                        logger.LogInformation("PatchInstaller: Installed {KB}", kb);
                    }
                    else
                    {
                        result.FailedKBs.Add(kb);
                        logger.LogWarning("PatchInstaller: Failed {KB} (code {Code}, 0x{HResult:X8})", kb, itemCode, itemHResult);
                    }
                }

                // The installer can report success while the update history records a failure (e.g.
                // 0x800F0823: Windows installed a newer servicing stack first; the update is offered
                // again after the restart) - the history decides
                PatchInstallCheck.ApplyHistory(result, ReadHistory((object)searcher, logger, 50), installStart.AddMinutes(-1));
                foreach (var kb in result.FailedKBs)
                    if (result.Details.TryGetValue(kb, out var d) && d.Source == "history")
                        logger.LogWarning("PatchInstaller: {KB} reported as installed, but the update history says failed (0x{HResult:X8})", kb, d.HResult);
                PatchInstallCheck.FillOutcomes(result);
                logger.LogInformation("PatchInstaller: Done. Installed={Installed}, Failed={Failed}, RebootRequired={Reboot}",
                    result.InstalledKBs.Count, result.FailedKBs.Count, result.RebootRequired);
            }
            catch (COMException ex)
            {
                result.ErrorMessage = $"COM error: 0x{ex.HResult:X8} - {ex.Message}";
                logger.LogError(ex, "PatchInstaller COM error");
            }
            catch (Exception ex)
            {
                result.ErrorMessage = ex.Message;
                logger.LogError(ex, "PatchInstaller error");
            }
            finally
            {
                if (session != null)
                    try { Marshal.ReleaseComObject(session); } catch (Exception ex) { logger.LogDebug("PatchInstaller: update session not released: {Error}", ex.Message); }
            }
        }, ct);

        // --- Reboot policy ---
        if (result.RebootRequired)
        {
            switch (rebootPolicy?.ToLowerInvariant())
            {
                case "force":
                    logger.LogInformation("PatchInstaller: Forcing reboot in 60s");
                    StartReboot(60, logger);
                    break;
                case "schedule" when !string.IsNullOrEmpty(rebootScheduleTime):
                    // DateTimeOffset keeps the time's offset ("…Z", "+01:00"); DateTime.TryParse turned it
                    // into local time, compared with UtcNow - an hour off on a UTC+1 machine
                    if (DateTimeOffset.TryParse(rebootScheduleTime, System.Globalization.CultureInfo.InvariantCulture,
                            System.Globalization.DateTimeStyles.AssumeUniversal, out var scheduled))
                    {
                        var delay = (int)Math.Max((scheduled - DateTimeOffset.UtcNow).TotalSeconds, 60);
                        logger.LogInformation("PatchInstaller: Scheduling reboot in {Delay}s", delay);
                        StartReboot(delay, logger);
                    }
                    break;
                default: // no_reboot
                    logger.LogInformation("PatchInstaller: Reboot required but policy is no_reboot");
                    break;
            }
        }

        return result;
    }

    private static void StartReboot(int delaySec, ILogger logger)
    {
        try
        {
            var psi = new ProcessStartInfo("shutdown.exe")
            {
                UseShellExecute = false,
                CreateNoWindow = true
            };
            psi.ArgumentList.Add("/r");
            psi.ArgumentList.Add("/t");
            psi.ArgumentList.Add(delaySec.ToString());
            psi.ArgumentList.Add("/c");
            psi.ArgumentList.Add("Octofleet Agent: Reboot after patch installation");
            Process.Start(psi);
            logger.LogInformation("PatchInstaller: reboot starts in {Seconds} s (shutdown /r)", delaySec);
        }
        catch (Exception ex)
        {
            // best effort
            logger.LogWarning("PatchInstaller: reboot could not be started: {Error}", ex.Message);
        }
    }

    /// <summary>The newest <paramref name="max"/> entries of the Windows Update history (what could be read)</summary>
    private static List<PatchHistoryEntry> ReadHistory(object searcherObject, ILogger logger, int max)
    {
        // object, not dynamic: a call with a dynamic argument is bound at run time and returns dynamic
        dynamic searcher = searcherObject;
        var entries = new List<PatchHistoryEntry>();
        try
        {
            int count = (int)searcher.GetTotalHistoryCount();
            if (count == 0) return entries;
            dynamic history = searcher.QueryHistory(0, Math.Min(count, max));
            for (int i = 0; i < (int)history.Count; i++)
            {
                try
                {
                    dynamic entry = history.Item(i);
                    string? title = WindowsUpdateItems.Read(() => WindowsUpdateItems.Text((object?)entry.Title), null, "Title");
                    string? updateId = WindowsUpdateItems.Read(() => WindowsUpdateItems.Text((object?)entry.UpdateIdentity.UpdateID), null, "UpdateID");
                    // IUpdateHistoryEntry.Date is UTC
                    entries.Add(new PatchHistoryEntry(WindowsUpdateItems.ExtractKbId(title),
                        DateTime.SpecifyKind((DateTime)entry.Date, DateTimeKind.Utc),
                        (int)entry.Operation, (int)entry.ResultCode, (int)entry.HResult, updateId));
                }
                catch (Exception ex)
                {
                    logger.LogDebug("PatchInstaller: history entry {Index} not readable: {Error}", i, ex.Message);
                }
            }
        }
        catch (Exception ex)
        {
            logger.LogWarning("PatchInstaller: could not read the update history: {Error}", ex.Message);
        }
        return entries;
    }

    /// <summary>The installed updates Windows Update knows (search IsInstalled=1); empty if the search fails</summary>
    private static List<KnownUpdate> InstalledUpdates(object searcherObject, ILogger logger)
    {
        dynamic searcher = searcherObject;
        var installed = new List<KnownUpdate>();
        try
        {
            dynamic found = searcher.Search("IsInstalled=1");
            foreach (object updateObject in found.Updates)
            {
                dynamic update = updateObject;
                string? title = WindowsUpdateItems.Read(() => WindowsUpdateItems.Text((object?)update.Title), null, "Title");
                string? id = WindowsUpdateItems.UpdateId(updateObject);
                installed.Add(new KnownUpdate(WindowsUpdateItems.UpdateKey(updateObject, title, id), id, WindowsUpdateItems.SupersededIds(updateObject)));
            }
        }
        catch (Exception ex)
        {
            logger.LogWarning("PatchInstaller: search for installed updates failed: {Error}", ex.Message);
        }
        return installed;
    }
}
