namespace OctofleetAgent.Service;

/// <summary>
/// The client's own policies that decide what the agent's Windows Update search may look for and where,
/// as read from the registry (null: not set). Windows applies these policies only to its own scans; a
/// program that calls the Windows Update Agent API gets every update the source offers unless it filters
/// itself - so the agent reads them and filters the same way (<see cref="UpdateSearchPolicy"/>).
/// </summary>
public sealed record UpdateSearchPolicyValues
{
    /// <summary>Group Policy "Do not include drivers with Windows Updates":
    /// HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate ExcludeWUDriversInQualityUpdate</summary>
    public int? ExcludeDriversGpo { get; init; }
    /// <summary>Intune/MDM Update/ExcludeWUDriversInQualityUpdate:
    /// HKLM\SOFTWARE\Microsoft\PolicyManager\current\device\Update ExcludeWUDriversInQualityUpdate</summary>
    public int? ExcludeDriversMdm { get; init; }
    /// <summary>ControlPolicyConflict/MDMWinsOverGP = 1: an MDM value wins over the Group Policy one</summary>
    public int? MdmWinsOverGp { get; init; }
    /// <summary>Group Policy "Turn off Windows Update device driver searching":
    /// HKLM\SOFTWARE\Policies\Microsoft\Windows\DriverSearching DontSearchWindowsUpdate</summary>
    public int? DontSearchWindowsUpdate { get; init; }
    /// <summary>Group Policy "Specify search order for device driver source locations":
    /// HKLM\SOFTWARE\Policies\Microsoft\Windows\DriverSearching SearchOrderConfig
    /// (0 do not search Windows Update, 1 always, 2 only if needed)</summary>
    public int? SearchOrderConfig { get; init; }
    /// <summary>Group Policy "Turn off access to all Windows Update features":
    /// HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate DisableWindowsUpdateAccess</summary>
    public int? DisableWindowsUpdateAccess { get; init; }
    /// <summary>Group Policy "Do not connect to any Windows Update Internet locations":
    /// HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate DoNotConnectToWindowsUpdateInternetLocations.
    /// Only the comparison search against Microsoft Update reads it (MicrosoftUpdateComparison)</summary>
    public int? DoNotConnectToInternetLocations { get; init; }
    /// <summary>WindowsUpdate\AU UseWUServer = 1</summary>
    public bool UseWsus { get; init; }
    /// <summary>WindowsUpdate WUServer</summary>
    public string? WsusServer { get; init; }

    /// <summary>Values that are there but could not be used (an exception while reading, or a type that is
    /// no number), for the agent's log: such a value counts as not set</summary>
    public IReadOnlyList<string> ReadProblems { get; init; } = Array.Empty<string>();

    /// <summary>The values as read, one line for the agent's log ("-": not set)</summary>
    public string Describe()
    {
        static string S(int? v) => v?.ToString() ?? "-";
        var text = $"ExcludeWUDriversInQualityUpdate GP {S(ExcludeDriversGpo)} MDM {S(ExcludeDriversMdm)}, MDMWinsOverGP {S(MdmWinsOverGp)}, "
            + $"DriverSearching DontSearchWindowsUpdate {S(DontSearchWindowsUpdate)} SearchOrderConfig {S(SearchOrderConfig)}, "
            + $"DisableWindowsUpdateAccess {S(DisableWindowsUpdateAccess)}, UseWUServer {(UseWsus ? "1" : "-")}, WUServer {(WsusServer != null ? "set" : "-")}";
        return ReadProblems.Count == 0 ? text : $"{text}; not usable: {string.Join("; ", ReadProblems)}";
    }

    public const string WindowsUpdateKey = @"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate";
    public const string AuKey = @"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU";
    public const string DriverSearchingKey = @"SOFTWARE\Policies\Microsoft\Windows\DriverSearching";
    public const string MdmUpdateKey = @"SOFTWARE\Microsoft\PolicyManager\current\device\Update";
    public const string MdmConflictKey = @"SOFTWARE\Microsoft\PolicyManager\current\device\ControlPolicyConflict";

    /// <summary>
    /// The values from the registry through <paramref name="read"/> (HKLM key path, value name: the raw
    /// value or null). Never throws: an unreadable value counts as not set.
    /// </summary>
    public static UpdateSearchPolicyValues Read(Func<string, string, object?> read)
    {
        var problems = new List<string>();
        object? Raw(string key, string name)
        {
            try { return read(key, name); }
            catch (Exception ex) { problems.Add($"{name}: {ex.GetType().Name} {ex.Message}"); return null; }
        }
        int? Int(string key, string name)
        {
            var raw = Raw(key, name);
            switch (raw)
            {
                case null: return null;
                case int i: return i;
                case long l: return (int)l;
                case uint u: return (int)u;
                case string s when int.TryParse(s.Trim(), out var i): return i;
                default: problems.Add($"{name}: {raw.GetType().Name}"); return null;
            }
        }
        var server = Raw(WindowsUpdateKey, "WUServer") as string;
        return new UpdateSearchPolicyValues
        {
            ExcludeDriversGpo = Int(WindowsUpdateKey, "ExcludeWUDriversInQualityUpdate"),
            ExcludeDriversMdm = Int(MdmUpdateKey, "ExcludeWUDriversInQualityUpdate"),
            MdmWinsOverGp = Int(MdmConflictKey, "MDMWinsOverGP"),
            DontSearchWindowsUpdate = Int(DriverSearchingKey, "DontSearchWindowsUpdate"),
            SearchOrderConfig = Int(DriverSearchingKey, "SearchOrderConfig"),
            DisableWindowsUpdateAccess = Int(WindowsUpdateKey, "DisableWindowsUpdateAccess"),
            DoNotConnectToInternetLocations = Int(WindowsUpdateKey, "DoNotConnectToWindowsUpdateInternetLocations"),
            UseWsus = Int(AuKey, "UseWUServer") == 1,
            WsusServer = string.IsNullOrWhiteSpace(server) ? null : server.Trim(),
            ReadProblems = problems,
        };
    }
}

/// <summary>A policy that excludes drivers, as reported to the server: its id and where it is set</summary>
public sealed record DriverExclusion(string Policy, string Origin);

/// <summary>What one search may do: the WUA criteria, the server selection and why</summary>
public sealed class UpdateSearchPlan
{
    /// <summary>The IUpdateSearcher.Search criteria</summary>
    public string Criteria { get; init; } = UpdateSearchPolicy.AllUpdates;
    /// <summary>IUpdateSearcher.ServerSelection: 0 ssDefault, 1 ssManagedServer (WSUS), 3 ssOthers (a service
    /// by its ServiceID: the comparison search against Microsoft Update)</summary>
    public int ServerSelection { get; init; }
    /// <summary>Drivers are left out of this search</summary>
    public bool DriversExcluded { get; init; }
    /// <summary>A manual search or installation asked for drivers this time ("Include drivers this time"):
    /// searched with drivers although a policy excludes them (never past a blocked online access)</summary>
    public bool DriversIncludedThisTime { get; init; }
    /// <summary>The policies that exclude drivers (empty when none)</summary>
    public IReadOnlyList<DriverExclusion> DriversExcludedBy { get; init; } = Array.Empty<DriverExclusion>();
    /// <summary>The policy values this plan was made from (for the agent's log)</summary>
    public UpdateSearchPolicyValues? Values { get; init; }
    /// <summary>Microsoft Update / Windows Update online may not be searched (DisableWindowsUpdateAccess)</summary>
    public bool OnlineBlocked { get; init; }
    /// <summary>"Search anyway (ignores the policy, this time)": a manual search on one node searched as if
    /// "Turn off access to all Windows Update features" were not set (the policy is set; nothing on the node
    /// is changed - Windows itself allows a Windows Update API search under it)</summary>
    public bool AccessPolicyOverridden { get; init; }
    /// <summary>No search at all: online is blocked and there is no WSUS server to search instead</summary>
    public bool Blocked { get; init; }
    /// <summary>wsus or windows_update</summary>
    public string Source { get; init; } = "windows_update";
    public string? Server { get; init; }

    /// <summary>The error a blocked search reports (scan and installation)</summary>
    public const string BlockedError = "Blocked by policy: \"Turn off access to all Windows Update features\" is enabled and no WSUS server is configured - the agent does not search Microsoft Update online";
}

/// <summary>
/// Decides the criteria of the agent's Windows Update searches from the client's policies (Windows-free,
/// so it is tested anywhere). The scanner and the installer use the same plan: an installation never finds
/// an update the list hid.
/// - Drivers are excluded by "Do not include drivers with Windows Updates" (Group Policy or Intune/MDM,
///   Group Policy wins unless MDMWinsOverGP), "Turn off Windows Update device driver searching" and
///   "Specify search order for device driver source locations" = "Do not search Windows Update"
///   (SearchOrderConfig 0): each says the admin does not want drivers from Windows Update. Values 1 and 2
///   of SearchOrderConfig allow Windows Update and exclude nothing.
/// - "Turn off access to all Windows Update features" blocks Microsoft Update online: with a WSUS server
///   the search is pinned to it (ssManagedServer), without one nothing is searched - unless a manual search
///   asks to ignore it this time ("Search anyway"): then it is searched as if the policy were not set.
/// </summary>
public static class UpdateSearchPolicy
{
    public const string AllUpdates = "IsInstalled=0 AND IsHidden=0";
    public const string SoftwareOnly = "IsInstalled=0 AND IsHidden=0 AND Type='Software'";

    /// <summary>IUpdateSearcher.ServerSelection values</summary>
    public const int SsDefault = 0, SsManagedServer = 1;

    /// <param name="includeDriversThisTime">A deliberate manual search (or the installation of drivers it
    /// found) on this node: drivers are searched although a driver policy or the server's setting excludes
    /// them. Never overrides "Turn off access to all Windows Update features" by itself: the search stays on
    /// WSUS, and without WSUS there is none.</param>
    /// <param name="ignoreAccessPolicy">"Search anyway (ignores the policy, this time)": a deliberate manual
    /// search on one node is planned as if "Turn off access to all Windows Update features" were not set -
    /// the policy only turns off Windows' own Windows Update features; the Windows Update API still searches
    /// under it. Scheduled searches and every other search keep the block.</param>
    public static UpdateSearchPlan Decide(UpdateSearchPolicyValues v, bool includeDriversThisTime = false, bool ignoreAccessPolicy = false)
    {
        var exclusions = new List<DriverExclusion>();

        // ExcludeWUDriversInQualityUpdate: the value in effect (Group Policy wins over MDM by default)
        bool mdmWins = v.MdmWinsOverGp == 1;
        (int? value, string origin) = mdmWins
            ? (v.ExcludeDriversMdm ?? v.ExcludeDriversGpo, v.ExcludeDriversMdm != null ? "mdm" : "gpo")
            : (v.ExcludeDriversGpo ?? v.ExcludeDriversMdm, v.ExcludeDriversGpo != null ? "gpo" : "mdm");
        if (value == 1) exclusions.Add(new DriverExclusion("excludeWuDriversInQualityUpdate", origin));
        if (v.DontSearchWindowsUpdate == 1) exclusions.Add(new DriverExclusion("dontSearchWindowsUpdate", "gpo"));
        if (v.SearchOrderConfig == 0) exclusions.Add(new DriverExclusion("searchOrderConfig", "gpo"));

        bool wsus = v.UseWsus && v.WsusServer != null;
        bool accessPolicy = v.DisableWindowsUpdateAccess == 1;
        bool onlineBlocked = accessPolicy && !ignoreAccessPolicy;
        bool excluded = exclusions.Count > 0 && !includeDriversThisTime;
        return new UpdateSearchPlan
        {
            Criteria = excluded ? SoftwareOnly : AllUpdates,
            DriversExcluded = excluded,
            DriversIncludedThisTime = includeDriversThisTime,
            DriversExcludedBy = exclusions,
            Values = v,
            OnlineBlocked = onlineBlocked,
            AccessPolicyOverridden = accessPolicy && ignoreAccessPolicy,
            Blocked = onlineBlocked && !wsus,
            // pinned to WSUS when online is blocked: the default selection may still reach Microsoft
            // Update (dual scan, per-class sources)
            ServerSelection = onlineBlocked && wsus ? SsManagedServer : SsDefault,
            Source = wsus ? "wsus" : "windows_update",
            Server = wsus ? v.WsusServer : null,
        };
    }

    /// <summary>IUpdate.Type of a driver</summary>
    public const int DriverType = 2;

    /// <summary>
    /// Whether an installation may install this found update. Only one case is refused: a driver found by
    /// an "Include drivers this time" search whose update ID is not one of the chosen ones - drivers are
    /// installed by their exact update ID (the keys of KB-less updates are only the ID's first eight
    /// characters), never because they happened to be found too.
    /// </summary>
    public static bool MayInstall(UpdateSearchPlan plan, int updateType, string? updateId, IEnumerable<string> chosenUpdateIds)
    {
        if (!plan.DriversIncludedThisTime || updateType != DriverType) return true;
        return updateId != null && chosenUpdateIds.Any(id => string.Equals(id, updateId, StringComparison.OrdinalIgnoreCase));
    }
}


/// <summary>An offered update that matches a requested KB (C9-13)</summary>
public sealed record KbCandidate(string Kb, string? UpdateId, IReadOnlyList<string> Supersedes, DateTime? Changed);

/// <summary>C9-13 (lab 2026-12-20): one KB can name several offered updates - the Malicious Software Removal Tool comes
/// every month as a new update under KB890830 (WSUS offered v5.131 from July and v5.148 from December; the first match,
/// v5.131, was installed and v5.148 stayed pending). Per KB one update: never one another offered update of that KB
/// supersedes; the job's update ID when it names one of those; else the newest (LastDeploymentChangeTime).</summary>
public static class KbChoice
{
    public static List<int> PickPerKb(IReadOnlyList<KbCandidate> candidates, IReadOnlyDictionary<string, string> updateIds)
    {
        var picks = new List<int>();
        foreach (var group in candidates.Select((c, i) => (c, i)).GroupBy(x => x.c.Kb, StringComparer.OrdinalIgnoreCase))
        {
            var all = group.ToList();
            var current = all.Where(x => !all.Any(o => o.i != x.i && x.c.UpdateId != null
                && o.c.Supersedes.Contains(x.c.UpdateId, StringComparer.OrdinalIgnoreCase))).ToList();
            var pool = current.Count > 0 ? current : all;
            var wanted = updateIds.FirstOrDefault(p => string.Equals(p.Key, group.Key, StringComparison.OrdinalIgnoreCase)).Value;
            var named = wanted != null
                ? pool.Where(x => string.Equals(x.c.UpdateId, wanted, StringComparison.OrdinalIgnoreCase)).Select(x => (int?)x.i).FirstOrDefault()
                : null;
            picks.Add(named ?? pool.OrderByDescending(x => x.c.Changed ?? DateTime.MinValue).ThenBy(x => x.i).First().i);
        }
        return picks.OrderBy(i => i).ToList();
    }
}
