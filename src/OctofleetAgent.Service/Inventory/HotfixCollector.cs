using System.Management;
using System.Runtime.InteropServices;

namespace OctofleetAgent.Service.Inventory;

public class HotfixInfo
{
    public string? KbId { get; set; }
    public string? Description { get; set; }
    public string? InstalledOn { get; set; }
    public string? InstalledBy { get; set; }
    public string? Source { get; set; }  // "WMI" or "UpdateHistory"
    /// <summary>From the KB's servicing package (CbsPackages): its display name and kind, when it has one</summary>
    public string? Title { get; set; }
    public string? Kind { get; set; }
    /// <summary>The servicing state of the KB's package, as DISM shows it (CbsPackages.StateName): installed,
    /// installPending (waits for the restart), partiallyInstalled, uninstallPending, permanent; null without a package</summary>
    public string? State { get; set; }
}

public class UpdateHistoryEntry
{
    public string? Title { get; set; }
    public string? KbId { get; set; }
    public string? Description { get; set; }
    public string? InstalledOn { get; set; }
    public string? Operation { get; set; }  // Installation, Uninstallation
    public string? ResultCode { get; set; }  // Succeeded, Failed, etc.
    /// <summary>Windows' code of the entry ("0x8024000B"); null for 0</summary>
    public string? Hresult { get; set; }
    /// <summary>Windows' own message for that code, in the node's language</summary>
    public string? HresultText { get; set; }
    public string? UpdateId { get; set; }
    public string? SupportUrl { get; set; }
    public List<string> Categories { get; set; } = new();
}

public class HotfixResult
{
    public int HotfixCount { get; set; }
    public int UpdateHistoryCount { get; set; }
    public int TotalCount { get; set; }
    public List<HotfixInfo> Hotfixes { get; set; } = new();
    public List<UpdateHistoryEntry> UpdateHistory { get; set; } = new();
    public string? Error { get; set; }
    public string? UpdateHistoryError { get; set; }
}

/// <summary>
/// Collects Windows Hotfixes via WMI AND Windows Update History via COM
/// </summary>
public static class HotfixCollector
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(HotfixCollector));

    public static async Task<HotfixResult> CollectAsync()
    {
        return await Task.Run(() =>
        {
            var result = new HotfixResult();

            // 1. Collect classic hotfixes via WMI
            try
            {
                using var searcher = Wmi.Searcher("SELECT * FROM Win32_QuickFixEngineering");
                
                foreach (ManagementObject obj in searcher.Get())
                {
                    var hotfixId = obj["HotFixID"]?.ToString();
                    if (string.IsNullOrEmpty(hotfixId)) continue;

                    result.Hotfixes.Add(new HotfixInfo
                    {
                        KbId = hotfixId,
                        Description = obj["Description"]?.ToString(),
                        InstalledOn = HotfixDates.Parse(obj["InstalledOn"]?.ToString()),
                        InstalledBy = obj["InstalledBy"]?.ToString(),
                        Source = "WMI"
                    });
                }

                result.HotfixCount = result.Hotfixes.Count;
                result.Hotfixes = result.Hotfixes
                    .OrderByDescending(h => h.InstalledOn)
                    .ToList();
            }
            catch (Exception ex)
            {
                Log.Warning("Hotfix query (Win32_QuickFixEngineering) failed: {Error}", ex.Message);
                result.Error = ex.Message;
            }

            // 1b. Names and servicing states of the KBs from their servicing packages (servicing stack, enablement package):
            //     Win32_QuickFixEngineering says only "Update" / "Security Update" for them
            var titlesFromBuild = new List<HotfixInfo>();
            if (result.Hotfixes.Count > 0)
            {
                try
                {
                    var packages = ReadCbsPackages();
                    foreach (var h in result.Hotfixes)
                    {
                        if (h.KbId != null && packages.TryGetValue(h.KbId, out var info))
                        {
                            h.Title = info.Title;
                            h.Kind = info.Kind;
                            h.State = info.State;
                            if (info.TitleFromBuild) titlesFromBuild.Add(h);
                        }
                    }
                }
                catch (Exception ex)
                {
                    // optional: the hotfixes are sent without names
                    Log.Debug("Hotfix names from Component Based Servicing not read: {Error}", ex.Message);
                }
            }

            // 2. Collect Windows Update History via COM
            try
            {
                result.UpdateHistory = GetWindowsUpdateHistory();
                result.UpdateHistoryCount = result.UpdateHistory.Count;
            }
            catch (Exception ex)
            {
                Log.Warning("Windows Update history failed: {Error}", ex.Message);
                result.UpdateHistoryError = ex.Message;
            }
            // 2b. A title made from the OS build gives way to Microsoft's title from the history for the same KB
            foreach (var h in titlesFromBuild)
            {
                var title = CbsPackages.HistoryTitle(h.KbId!, result.UpdateHistory.Select(u => (u.KbId, (string?)u.Title)));
                if (title != null) h.Title = title;
            }

            Log.Debug("Hotfixes: {Hotfixes} from WMI, {History} update history entries", result.HotfixCount, result.UpdateHistoryCount);

            result.TotalCount = result.HotfixCount + result.UpdateHistoryCount;
            return result;
        });
    }

    private static List<UpdateHistoryEntry> GetWindowsUpdateHistory()
    {
        var updates = new List<UpdateHistoryEntry>();
        
        try
        {
            // Create Windows Update Session via COM
            var updateSessionType = Type.GetTypeFromProgID("Microsoft.Update.Session");
            if (updateSessionType == null)
            {
                Log.Warning("Windows Update history: Microsoft.Update.Session is not registered");
                return updates;
            }
            
            dynamic? session = Activator.CreateInstance(updateSessionType);
            if (session == null) return updates;
            
            try
            {
                dynamic searcher = session.CreateUpdateSearcher();
                int count = searcher.GetTotalHistoryCount();
                
                if (count == 0) return updates;
                
                // The history is read newest first, in blocks, up to MaxHistoryEntries. Defender
                // installs several signature updates a day: the newest 200 entries (the old limit) were
                // almost only those, so the monthly cumulative updates fell out within weeks. Only the
                // newest signature update is kept.
                int toRead = Math.Min(count, MaxHistoryEntries);
                bool signatureKept = false;
                for (int start = 0; start < toRead; start += HistoryBlock)
                {
                    dynamic history = searcher.QueryHistory(start, Math.Min(HistoryBlock, toRead - start));

                    foreach (dynamic entry in history)
                    {
                        try
                        {
                            string title = entry.Title?.ToString() ?? "";
                            string? kbId = ExtractKbId(title);
                            if (IsDefenderSignatureUpdate(kbId, title))
                            {
                                if (signatureKept) continue;
                                signatureKept = true;
                            }

                            var categories = new List<string>();
                            try
                            {
                                foreach (dynamic cat in entry.Categories)
                                {
                                    categories.Add(cat.Name?.ToString() ?? "");
                                }
                            }
                            catch (Exception ex)
                            {
                                Log.Debug("Update history entry {Title}: categories not readable: {Error}", title, ex.Message);
                            }
                        
                            int hresult = 0;
                            try { hresult = (int)entry.HResult; }
                            catch (Exception ex) { Log.Debug("Update history entry {Title}: code not readable: {Error}", title, ex.Message); }
                            updates.Add(new UpdateHistoryEntry
                            {
                                Title = title,
                                KbId = kbId,
                                Description = entry.Description?.ToString(),
                                InstalledOn = ParseComDate(entry.Date),
                                Operation = ParseOperation(entry.Operation),
                                ResultCode = ParseResultCode(entry.ResultCode),
                                Hresult = hresult != 0 ? $"0x{hresult:X8}" : null,
                                HresultText = WindowsErrorText.For(hresult),
                                UpdateId = entry.UpdateIdentity?.UpdateID?.ToString(),
                                SupportUrl = entry.SupportUrl?.ToString(),
                                Categories = categories
                            });
                        }
                        catch (Exception ex)
                        {
                            // Skip problematic entries
                            Log.Debug("Update history entry skipped: {Error}", ex.Message);
                        }
                    }
                }
            }
            finally
            {
                if (session != null)
                    Marshal.ReleaseComObject(session);
            }
        }
        catch (Exception ex)
        {
            // COM not available or failed: the history read so far is kept
            Log.Warning("Windows Update history failed after {Count} entries: {Error}", updates.Count, ex.Message);
        }
        
        return updates.OrderByDescending(u => u.InstalledOn).ToList();
    }

    private const string CbsPackagesKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\Packages";

    /// <summary>The installed KB packages of Component Based Servicing: key names (one enumeration of ~5000
    /// names), then CurrentState/InstallName/InstallLocation and the manifest only of the few KB-level packages.</summary>
    private static Dictionary<string, CbsPackageInfo> ReadCbsPackages()
    {
        using var root = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(CbsPackagesKey);
        if (root == null) return new Dictionary<string, CbsPackageInfo>();
        var servicing = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "servicing", "Packages");
        IEnumerable<(string, int?, string?, string?)> Candidates()
        {
            foreach (var name in root.GetSubKeyNames())
            {
                if (!CbsPackages.IsCandidate(name)) continue;
                using var key = root.OpenSubKey(name);
                if (key == null) continue;
                yield return (name, key.GetValue("CurrentState") as int?, key.GetValue("InstallName") as string,
                    key.GetValue("InstallLocation") as string);
            }
        }
        return CbsPackages.Resolve(Candidates(), installName =>
        {
            var file = new FileInfo(Path.Combine(servicing, installName));
            if (!file.Exists) return null;
            using var reader = new StreamReader(file.FullName, System.Text.Encoding.UTF8, detectEncodingFromByteOrderMarks: true);
            return CbsPackages.ReadStart(reader);
        });
    }

    /// <summary>History entries read at most (newest first) and per QueryHistory call.</summary>
    private const int MaxHistoryEntries = 2000;
    private const int HistoryBlock = 500;

    /// <summary>Microsoft Defender security intelligence (signature) updates - several a day.</summary>
    private static bool IsDefenderSignatureUpdate(string? kbId, string title) =>
        kbId == "KB2267602" || title.Contains("Security Intelligence Update", StringComparison.OrdinalIgnoreCase);

    private static string? ExtractKbId(string title)
    {
        // Extract KB number from title like "2024-01 Cumulative Update for Windows 11 (KB5034123)"
        var match = System.Text.RegularExpressions.Regex.Match(title, @"KB(\d+)", 
            System.Text.RegularExpressions.RegexOptions.IgnoreCase);
        return match.Success ? $"KB{match.Groups[1].Value}" : null;
    }

    private static string ParseOperation(int operation)
    {
        return operation switch
        {
            1 => "Installation",
            2 => "Uninstallation",
            3 => "Other",
            _ => $"Unknown ({operation})"
        };
    }

    private static string ParseResultCode(int resultCode)
    {
        return resultCode switch
        {
            0 => "NotStarted",
            1 => "InProgress",
            2 => "Succeeded",
            3 => "SucceededWithErrors",
            4 => "Failed",
            5 => "Aborted",
            _ => $"Unknown ({resultCode})"
        };
    }

    private static string? ParseComDate(dynamic date)
    {
        try
        {
            if (date == null) return null;
            DateTime dt = (DateTime)date;
            // invariant: a Thai or Arabic default calendar would write another year, the time separator differs
            return dt.ToString("yyyy-MM-dd HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture);
        }
        catch
        {
            return null;
        }
    }
}
