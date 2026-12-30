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
        ILogger logger, CancellationToken ct, IReadOnlyDictionary<string, string>? updateIds = null, bool includeDrivers = false,
        string? source = null, bool ignoreAccessPolicy = false, bool deferReboot = false, InstallCancel? cancel = null)
    {
        updateIds ??= new Dictionary<string, string>();
        // the job's cancel (InstallCancel): asked before the download and before each installation call
        cancel ??= InstallCancel.Never();
        // "Install from Microsoft Update": updates picked from the Microsoft Update search, by update ID
        // (MicrosoftUpdateInstall). ignoreAccessPolicy: a manual installation that ignores "Turn off access to all
        // Windows Update features" (as the search it was picked from could)
        bool fromMicrosoftUpdate = MicrosoftUpdateInstall.Requested(source);
        logger.LogInformation("PatchInstaller: Installing {Count} patches{From}: {KBs}", kbIds.Count,
            fromMicrosoftUpdate ? " from Microsoft Update (not approved in WSUS)" : "", string.Join(", ", kbIds));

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
            object? serviceManager = null;
            bool serviceRegisteredHere = false;
            long muGuard = 0; // MicrosoftUpdateGuard: no comparison registers or removes the service meanwhile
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
                var plan = PatchScanner.CurrentPlan(includeDrivers, ignoreAccessPolicy);
                result.Source = fromMicrosoftUpdate ? MicrosoftUpdateInstall.Source : plan.Source;
                var updateCollType = Type.GetTypeFromProgID("Microsoft.Update.UpdateColl");
                dynamic toDownload = Activator.CreateInstance(updateCollType!)!;
                dynamic toInstall = Activator.CreateInstance(updateCollType!)!;
                var matched = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase); // kb -> title
                var installKeys = new List<string>(); // the requested key of each update in toInstall, same order
                dynamic searcher;

                if (fromMicrosoftUpdate)
                {
                    // --- Search Microsoft Update (as the comparison: ssOthers + its service ID), pick by update ID ---
                    if (MicrosoftUpdateInstall.NotAllowed(plan) is { } refused)
                    {
                        result.ErrorMessage = refused;
                        foreach (var kb in kbIds) result.FailBeforeInstall(kb, refused);
                        PatchInstallCheck.FillOutcomes(result);
                        logger.LogWarning("PatchInstaller: {Error}", refused);
                        return;
                    }
                    // one Microsoft Update search at a time: not while a comparison still runs in the background
                    if (!MicrosoftUpdateGuard.TryEnter(MicrosoftUpdateGuard.Install, out muGuard, out var busy))
                    {
                        result.ErrorMessage = busy!.Error;
                        foreach (var kb in kbIds) result.FailBeforeInstall(kb, busy.Error ?? MicrosoftUpdateGuard.PreviousStillRunning);
                        PatchInstallCheck.FillOutcomes(result);
                        logger.LogWarning("PatchInstaller: {Error}", busy.Error);
                        return;
                    }
                    var managerType = Type.GetTypeFromProgID("Microsoft.Update.ServiceManager");
                    serviceManager = managerType == null ? null : Activator.CreateInstance(managerType);
                    if (MicrosoftUpdateComparison.Register(serviceManager, out serviceRegisteredHere,
                            m => logger.LogInformation("PatchInstaller: {Message}", m)) is { } notRegistered)
                    {
                        result.ErrorMessage = notRegistered.Error;
                        foreach (var kb in kbIds) result.FailBeforeInstall(kb, notRegistered.Error ?? "Microsoft Update not available");
                        PatchInstallCheck.FillOutcomes(result);
                        logger.LogWarning("PatchInstaller: {Error}", notRegistered.Error);
                        return;
                    }
                    logger.LogInformation("PatchInstaller: Searching Microsoft Update ({Criteria}); the node stays a WSUS client", MicrosoftUpdateComparison.Criteria(plan));
                    // cancelled at its time limit or when the agent stops (RequestAbort); it returns once the
                    // search has ended, so the service is removed below only then
                    using var searchLimit = CancellationTokenSource.CreateLinkedTokenSource(ct);
                    searchLimit.CancelAfter(MicrosoftUpdateInstall.SearchLimit);
                    var (muSearcher, found, code, cancelled) = MicrosoftUpdateInstall.Search((object)session, plan,
                        m => logger.LogInformation("PatchInstaller: {Message}", m),
                        new SearchControl(searchLimit.Token, MicrosoftUpdateInstall.SearchLimit, SearchControl.DefaultGrace, SearchControl.DefaultPoll));
                    searcher = muSearcher;
                    if (code != 2 && code != 3)
                    {
                        result.ErrorMessage = cancelled ?? $"The Microsoft Update search ended with result code {code}";
                        foreach (var kb in kbIds) result.FailBeforeInstall(kb, result.ErrorMessage);
                        PatchInstallCheck.FillOutcomes(result);
                        return;
                    }
                    var selection = MicrosoftUpdateInstall.Select(found, kbIds, updateIds, plan, m => logger.LogDebug("{Message}", m));
                    foreach (var pick in selection.Picked)
                    {
                        dynamic update = pick.Update;
                        try { if (!update.EulaAccepted) update.AcceptEula(); }
                        catch (Exception ex) { logger.LogWarning("PatchInstaller: EULA of {KB} not accepted: {Error}", pick.Key, ex.Message); }
                        toDownload.Add(update);
                        toInstall.Add(update);
                        installKeys.Add(pick.Key);
                        matched[pick.Key] = pick.Title ?? "";
                        result.AddTitle(pick.Key, pick.Title);
                        logger.LogInformation("PatchInstaller: Matched {KB} ({UpdateId}) from Microsoft Update - {Title}", pick.Key, pick.UpdateId, pick.Title);
                    }
                    foreach (var kb in selection.WithoutId) result.FailBeforeInstall(kb, MicrosoftUpdateInstall.NoUpdateId);
                    if (selection.NotOffered.Count > 0)
                    {
                        // installed meanwhile: done, not an error; otherwise it fails with the reason (replaced or gone)
                        var offeredMu = found.Select(u => new KnownUpdate(null, WindowsUpdateItems.UpdateId(u), WindowsUpdateItems.SupersededIds(u))).ToList();
                        var outcomes = PatchInstallCheck.ClassifyMissing(selection.NotOffered, updateIds,
                            InstalledUpdates((object)searcher, logger), offeredMu, ReadHistory((object)searcher, logger, 1000));
                        foreach (var (kb, outcome) in outcomes)
                        {
                            if (outcome.Outcome == "already_installed") { result.Outcomes[kb] = outcome; continue; }
                            var reason = MicrosoftUpdateInstall.NoLongerOffered + (outcome.ReplacedBy != null ? $" (replaced by {outcome.ReplacedBy})" : "");
                            result.FailBeforeInstall(kb, reason);
                            logger.LogWarning("PatchInstaller: {KB}: {Reason}", kb, reason);
                        }
                        result.Note = PatchInstallCheck.Describe(outcomes.Where(o => o.Value.Outcome == "already_installed")
                            .ToDictionary(o => o.Key, o => o.Value, StringComparer.OrdinalIgnoreCase));
                    }
                    var failedBefore = result.FailedKBs.Select(kb => $"{kb}: {result.Reasons.GetValueOrDefault(kb)}").ToList();
                    if (failedBefore.Count > 0) result.ErrorMessage = string.Join("; ", failedBefore);
                }
                else
                {
                    if (plan.Blocked)
                    {
                        result.ErrorMessage = UpdateSearchPlan.BlockedError;
                        foreach (var kb in kbIds) result.FailedKBs.Add(kb);
                        PatchInstallCheck.FillOutcomes(result);
                        logger.LogWarning("PatchInstaller: {Error}", result.ErrorMessage);
                        return;
                    }
                    logger.LogInformation("PatchInstaller: Searching for updates ({Criteria}, server selection {Selection})...", plan.Criteria, plan.ServerSelection);
                    searcher = session.CreateUpdateSearcher();
                    searcher.ServerSelection = plan.ServerSelection;
                    dynamic searchResult = searcher.Search(plan.Criteria);

                    // Filter to requested KB IDs
                    var kbSet = new HashSet<string>(kbIds, StringComparer.OrdinalIgnoreCase);

                    // Build collection of matching updates (C9-13: all offered updates per KB first, one chosen per KB below)
                    var offered = new List<KnownUpdate>();
                    var candidates = new List<(KbCandidate Candidate, dynamic Update, string? Title)>();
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
                        if (kb != null)
                        {
                            DateTime? changed = WindowsUpdateItems.Read<DateTime?>(() => (DateTime?)Convert.ToDateTime((object?)update.LastDeploymentChangeTime), null, "LastDeploymentChangeTime");
                            candidates.Add((new KbCandidate(kb, id, WindowsUpdateItems.SupersededIds(updateObject), changed), update, title));
                        }
                    }
                    var picked = KbChoice.PickPerKb(candidates.Select(c => c.Candidate).ToList(), updateIds);
                    foreach (var skipped in candidates.Where((_, i) => !picked.Contains(i)))
                        logger.LogInformation("PatchInstaller: {KB} - {Title} ({Id}) not installed: another offered update of {KB} is chosen (newer, or it supersedes this one)",
                            skipped.Candidate.Kb, skipped.Title, skipped.Candidate.UpdateId, skipped.Candidate.Kb);
                    foreach (var i in picked)
                    {
                        var (candidate, update, title) = candidates[i];
                        var kb = candidate.Kb;
                        // Accept EULA if needed
                        try { if (!update.EulaAccepted) update.AcceptEula(); }
                        catch (Exception ex) { logger.LogWarning("PatchInstaller: EULA of {KB} not accepted: {Error}", kb, ex.Message); }

                        toDownload.Add(update);
                        toInstall.Add(update);
                        installKeys.Add(kb);
                        matched[kb] = title ?? "";
                        result.AddTitle(kb, title);
                        logger.LogInformation("PatchInstaller: Matched {KB} - {Title} ({Id})", kb, title, candidate.UpdateId);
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
                }

                if ((int)toInstall.Count == 0)
                {
                    // Nothing left to install: every requested update is accounted for
                    PatchInstallCheck.FillOutcomes(result);
                    return;
                }

                // the job's cancel was requested: nothing is downloaded or installed
                if (cancel.StopBefore("the download"))
                {
                    InstallCancel.MarkCancelled(result, installKeys);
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
                    result.ErrorMessage = JoinErrors(result.ErrorMessage, $"Download failed with result code {dlResultCode}");
                    foreach (var kb in matched.Keys) result.FailedKBs.Add(kb);
                    PatchInstallCheck.FillOutcomes(result);
                    return;
                }
                logger.LogInformation("PatchInstaller: Download complete (code {Code})", dlResultCode);

                // --- Install --- SQL Server updates first and alone (InstallOrder): their setup refuses to run while
                // a restart is pending, and Windows then cancels everything after them in the same installation;
                // while Windows already waits for a restart they are postponed. A cumulative update never goes in while a
                // restart is pending or not known (PendingRestart): read here, and again right before each installer call
                var restartBefore = PendingRestartReader.Read(logger);
                logger.LogInformation("PatchInstaller: restart pending before the installation: {State}", restartBefore);
                var order = InstallOrder.Plan(installKeys.Select(k => (string?)matched[k]).ToList(), restartBefore.Pending != false);
                foreach (int i in order.Postponed)
                {
                    string kb = installKeys[i];
                    result.Outcomes[kb] = new PatchOutcome(CombinedPatchInstall.PostponedOutcome);
                    result.Reasons[kb] = InstallOrder.WaitsForRestart;
                    logger.LogWarning("PatchInstaller: {KB} postponed - Windows waits for a restart", kb);
                }
                var installStart = DateTime.UtcNow;
                bool installationSays = false;
                var installedSay = new List<bool>();
                // one installation call per batch; before each the job's cancel is asked - a call that started always
                // finishes (Windows Update is never interrupted), the batches after a cancel do not start
                var batches = new[] { order.First, order.Others }.Where(b => b.Count > 0).Select(b => (IReadOnlyList<int>)b).ToList();
                var notRun = cancel.RunBatches(batches, planned =>
                {
                    var hold = PendingRestart.Hold(restartBefore, PendingRestartReader.Read(logger));
                    var (batch, held) = InstallOrder.Split(planned,
                        i => PendingRestart.MayBeCumulative(installKeys[i], matched[installKeys[i]], WindowsUpdateItems.CategoryIds((object)toInstall.Item(i))), hold);
                    foreach (int i in held)
                    {
                        string kb = installKeys[i];
                        result.Outcomes[kb] = new PatchOutcome(CombinedPatchInstall.PostponedOutcome);
                        result.Reasons[kb] = hold!;
                        logger.LogWarning("PatchInstaller: {KB} postponed - {Reason}", kb, hold);
                    }
                    if (batch.Count == 0) return;
                    dynamic part = Activator.CreateInstance(updateCollType!)!;
                    foreach (int i in batch) part.Add(toInstall.Item(i));
                    logger.LogInformation("PatchInstaller: Installing {Count} updates ({KBs})...", batch.Count,
                        string.Join(", ", batch.Select(i => installKeys[i])));
                    dynamic installer = session.CreateUpdateInstaller();
                    installer.Updates = part;
                    dynamic installResult = installer.Install();
                    // false for an installation Windows cancelled, even when an update in it needs a restart
                    installationSays |= WindowsUpdateItems.Read(() => (bool)installResult.RebootRequired, false, "RebootRequired");

                    string? stoppedAt = null;
                    var notStarted = new List<string>();
                    for (int j = 0; j < batch.Count; j++)
                    {
                        // The key the server asked for (installKeys has the same order as toInstall)
                        string kb = installKeys[batch[j]];
                        dynamic updateResult = installResult.GetUpdateResult(j);
                        int itemCode = (int)updateResult.ResultCode;
                        int itemHResult = (int)updateResult.HResult;
                        result.Details[kb] = new PatchDetail(itemCode, itemHResult, "installer");
                        if (itemCode == 2) // succeeded
                        {
                            result.InstalledKBs.Add(kb);
                            installedSay.Add(WindowsUpdateItems.Read(() => (bool)updateResult.RebootRequired, false, "RebootRequired"));
                            logger.LogInformation("PatchInstaller: Installed {KB}", kb);
                        }
                        else
                        {
                            result.FailedKBs.Add(kb);
                            if (itemCode == PatchInstallCheck.NotStarted) notStarted.Add(kb);
                            else stoppedAt ??= kb;
                            logger.LogWarning("PatchInstaller: Failed {KB} (code {Code}, 0x{HResult:X8})", kb, itemCode, itemHResult);
                        }
                    }
                    foreach (var kb in notStarted) result.Reasons[kb] = PatchInstallCheck.NotStartedReason(stoppedAt);
                }, batch => $"installing {string.Join(", ", batch.Select(i => installKeys[i]))}");
                InstallCancel.MarkCancelled(result, notRun.Select(i => installKeys[i]));
                // the job's error says why updates were left (each also has its reason in the outcomes)
                result.ErrorMessage = InstallOrder.PostponedMessage(result, result.ErrorMessage);
                result.RebootRequired = PatchInstallCheck.RebootNeeded(installationSays, installedSay,
                    result.InstalledKBs.Count > 0, result.InstalledKBs.Count > 0 && PatchScanner.RebootPending() == true);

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
                // A pass of a job that installs from two sources (CombinedPatchInstall): does Windows need a restart
                // before anything else can install? Then the next pass is postponed.
                if (deferReboot && session != null)
                {
                    try { result.RebootRequiredBeforeMore = (bool)session!.CreateUpdateInstaller().RebootRequiredBeforeInstallation; }
                    catch (Exception ex) { logger.LogDebug("PatchInstaller: RebootRequiredBeforeInstallation not readable: {Error}", ex.Message); }
                }
                // a Microsoft Update service registered for this installation is removed again: nothing persistent
                MicrosoftUpdateComparison.Unregister(serviceManager, serviceRegisteredHere, m => logger.LogWarning("PatchInstaller: {Message}", m));
                if (muGuard != 0) MicrosoftUpdateGuard.Exit(muGuard);
                if (serviceManager != null)
                    try { Marshal.ReleaseComObject(serviceManager); } catch (Exception ex) { logger.LogDebug("PatchInstaller: service manager not released: {Error}", ex.Message); }
                if (session != null)
                    try { Marshal.ReleaseComObject(session); } catch (Exception ex) { logger.LogDebug("PatchInstaller: update session not released: {Error}", ex.Message); }
            }
        }, ct);

        // --- Reboot policy --- (a pass of a two-source job leaves it to the job: one decision for both passes)
        if (!deferReboot) result.RestartNote = ApplyRebootPolicy(result.RebootRequired, rebootPolicy, rebootScheduleTime, logger);

        return result;
    }

    /// <summary>The job's reboot policy after the installation: force (in 60 s), schedule (at the given time, at
    /// least 60 s ahead) or no_reboot - only when a restart is required. With the server's notification policy
    /// (`notifications` in the job) the restart goes to the RestartCoordinator (restart toast, postpones, deadline);
    /// without one (an older server) Windows schedules it as before (SystemRestart, with Windows' own notice).
    /// On a failover cluster node nothing restarts: the updates stay installed and the result's note says
    /// "restart needed - not done: cluster node" (the returned text; null otherwise).</summary>
    public static string? ApplyRebootPolicy(bool rebootRequired, string? rebootPolicy, string? rebootScheduleTime, ILogger logger,
        string? jobId = null, Notifications.NotificationPolicy? notifications = null)
    {
        var coordinator = Notifications.RestartCoordinator.Current;
        if (rebootRequired && rebootPolicy?.ToLowerInvariant() is "force" or "schedule"
            && SystemRestart.RefusedOnCluster(RestartCaller.AfterInstallation, logger) is { } refusal)
        {
            coordinator?.ReportBlocked(jobId, refusal);
            return Cluster.ClusterRestartGuard.InstallNote;
        }
        void Restart(int delaySec)
        {
            if (notifications != null && coordinator != null)
                coordinator.Plan(jobId, DateTimeOffset.UtcNow.AddSeconds(delaySec), notifications, "update installation");
            else
                StartReboot(delaySec, jobId, logger);
        }
        if (rebootRequired)
        {
            switch (rebootPolicy?.ToLowerInvariant())
            {
                case "force":
                    logger.LogInformation("PatchInstaller: Forcing reboot in 60s");
                    Restart(60);
                    break;
                case "schedule" when !string.IsNullOrEmpty(rebootScheduleTime):
                    // DateTimeOffset keeps the time's offset ("…Z", "+01:00"); DateTime.TryParse turned it
                    // into local time, compared with UtcNow - an hour off on a UTC+1 machine
                    if (DateTimeOffset.TryParse(rebootScheduleTime, System.Globalization.CultureInfo.InvariantCulture,
                            System.Globalization.DateTimeStyles.AssumeUniversal, out var scheduled))
                    {
                        var delay = (int)Math.Max((scheduled - DateTimeOffset.UtcNow).TotalSeconds, 60);
                        logger.LogInformation("PatchInstaller: Scheduling reboot in {Delay}s", delay);
                        Restart(delay);
                    }
                    break;
                default: // no_reboot
                    logger.LogInformation("PatchInstaller: Reboot required but policy is no_reboot");
                    break;
            }
        }
        return null;
    }

    private static string JoinErrors(string? first, string second) => string.IsNullOrEmpty(first) ? second : $"{first}; {second}";

    /// <summary>An older server (no notification policy): Windows restarts after the delay with its own notice,
    /// event 1074 says "Octofleet: restart after update installation (job ...)" (SystemRestart)</summary>
    private static void StartReboot(int delaySec, string? jobId, ILogger logger)
    {
        var comment = Notifications.RestartComment.Build(Notifications.RestartComment.AfterUpdates(jobId));
        var result = SystemRestart.Restart(delaySec, comment, RestartCause.Updates, RestartCaller.AfterInstallation, logger, out _);
        if (result.Ok)
            logger.LogInformation("PatchInstaller: reboot starts in {Seconds} s", delaySec);
        else
            logger.LogWarning("PatchInstaller: reboot could not be started: {Error}", result);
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
