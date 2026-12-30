using System.Globalization;
using OctofleetAgent.Service.Cluster.Run;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>What the update check read on the node after its restart (registry and a Windows Update scan)</summary>
public sealed class UpdateState
{
    /// <summary>Windows' build and update revision (CurrentBuildNumber.UBR), null when not read</summary>
    public string? Build { get; init; }
    public bool? RestartPending { get; init; }
    public List<string> RestartReasons { get; init; } = new();
    /// <summary>The servicing packages of cumulative updates that wait for the restart; null when not read</summary>
    public List<string>? PendingRollups { get; init; }
    /// <summary>Where the scan asked: "WSUS &lt;server&gt;" or "Windows Update"</summary>
    public string? Source { get; init; }
    /// <summary>KB IDs (KB1234567) installed on the node: the scan's installed updates and Win32_QuickFixEngineering;
    /// null when neither was read</summary>
    public HashSet<string>? InstalledKbs { get; init; }
    /// <summary>KB IDs the scan found applicable and not installed; null when the scan did not finish</summary>
    public HashSet<string>? PendingKbs { get; init; }
    /// <summary>Why the scan did not finish (time limit, error, blocked by policy); null when it did</summary>
    public string? ScanError { get; init; }
    public double ScanSeconds { get; init; }
}

/// <summary>Reads the node's own update state: the registry alone (cheap: build, pending restart), or with a Windows Update
/// scan against the node's configured source (WSUS or Windows Update) within a time limit</summary>
public interface IUpdateStateReader
{
    UpdateState ReadLocal();
    UpdateState Scan(TimeSpan limit, CancellationToken ct);
}

/// <summary>
/// The update check after a node's restart (step update_check, after wait_healthy, before the roles move back): the
/// build was raised when something was installed, every installed KB is present, none of the approved KBs is still
/// pending, no restart is pending - and the scan itself finished. Unknown is never fine. Pure: the values in, the checks
/// out (Windows-free, tested with fake states).
/// </summary>
public static class UpdateCheckRules
{
    /// <summary>"KB5044281" (upper case, with the prefix) from "kb5044281", "5044281" or " KB5044281 "; null for anything else</summary>
    public static string? Kb(string? value)
    {
        var v = (value ?? "").Trim();
        if (v.StartsWith("KB", StringComparison.OrdinalIgnoreCase))
            v = v[2..];
        return v.Length is > 0 and <= 10 && v.All(char.IsAsciiDigit) ? "KB" + v : null;
    }

    /// <summary>Compares two builds "20348.2849" (build, then update revision) - null when either is not a build</summary>
    public static int? CompareBuild(string? a, string? b)
    {
        static (int, int)? Parse(string? s)
        {
            var parts = (s ?? "").Split('.');
            if (parts.Length is < 1 or > 2 || !int.TryParse(parts[0], NumberStyles.None, CultureInfo.InvariantCulture, out var build))
                return null;
            var ubr = 0;
            if (parts.Length == 2 && !int.TryParse(parts[1], NumberStyles.None, CultureInfo.InvariantCulture, out ubr))
                return null;
            return (build, ubr);
        }
        if (Parse(a) is not { } x || Parse(b) is not { } y)
            return null;
        return x.Item1 != y.Item1 ? x.Item1.CompareTo(y.Item1) : x.Item2.CompareTo(y.Item2);
    }

    public static List<RunCheck> Checks(UpdateCheckRequest r, UpdateState now)
    {
        var installed = r.Installed.Select(Kb).Where(k => k != null).Select(k => k!).Distinct().ToList();
        var approved = r.Approved.Select(Kb).Where(k => k != null).Select(k => k!).Distinct().ToList();
        var checks = new List<RunCheck>
        {
            RunCheck.Of("scan", Tx.Of("update_check.scan.label", "The Windows Update scan finished"), Source(now),
                now.ScanError ?? Tx.Of("update_check.scan.value", "finished in {seconds} s", ("seconds", Seconds(now.ScanSeconds))),
                Tx.Of("update_check.scan.expected", "finished"), now.ScanError == null),
        };
        // R3-1 (decided 2026-12-19): the build must rise only when an OS cumulative update was installed (a .NET, servicing
        // stack, Defender or driver update leaves it); every other update is confirmed per KB (Windows Update's result on
        // the server, present here) and by no restart pending. Not sent: every installed KB counts (fail safe).
        var cumulative = r.Cumulative == null ? installed
            : r.Cumulative.Select(Kb).Where(k => k != null).Select(k => k!).Distinct().ToList();
        var compared = CompareBuild(now.Build, r.BuildBefore);
        checks.Add(cumulative.Count == 0
            ? RunCheck.Of("build_raised", Tx.Of("update_check.build.label_info", "Windows' build after the restart"), "registry CurrentBuildNumber, UBR",
                BuildChange(r, now),
                installed.Count == 0 ? Tx.Of("update_check.build.nothing_installed", "- (nothing was installed)")
                    : Tx.Of("update_check.build.no_cumulative", "- (no OS cumulative update installed)"), null)
            : RunCheck.Of("build_raised", Tx.Of("update_check.build.label", "Windows' build was raised by the cumulative update"), "registry CurrentBuildNumber, UBR",
                Tx.Of("update_check.build.value_kbs", "{change} ({kbs})", ("change", BuildChange(r, now)), ("kbs", string.Join(", ", cumulative.Take(5)))),
                Tx.Of("update_check.build.expected", "higher than before"), compared is > 0));
        var missing = now.InstalledKbs == null ? installed : installed.Where(k => !now.InstalledKbs.Contains(k)).ToList();
        checks.Add(RunCheck.Of("installed_present", Tx.Of("update_check.installed.label", "Every update the run installed is present"),
            Tx.Of("update_check.installed.reads", "Windows Update API (installed) and Win32_QuickFixEngineering"),
            installed.Count == 0 ? Tx.Of("update_check.installed.nothing", "nothing was installed")
                : now.InstalledKbs == null ? ClusterRunPlanner.NotRead
                : missing.Count == 0 ? Tx.Plural("update_check.installed.all", installed.Count, "the {count} update present: {kbs}", "all {count} present: {kbs}",
                    ("kbs", string.Join(", ", installed.Take(10))))
                : Tx.Of("update_check.installed.missing", "missing: {kbs}", ("kbs", string.Join(", ", missing.Take(20)))),
            Tx.Of("update_check.installed.expected", "each present"), installed.Count == 0 ? true : now.InstalledKbs != null && missing.Count == 0));
        var pending = now.PendingKbs == null ? null : approved.Where(k => now.PendingKbs.Contains(k)).ToList();
        checks.Add(RunCheck.Of("nothing_pending", Tx.Of("update_check.pending.label", "No approved update is still pending"),
            Tx.Of("update_check.pending.reads", "Windows Update API (not installed)"),
            pending == null ? Tx.Of("update_check.pending.not_read", "not read (the scan did not finish)")
                : pending.Count == 0 ? Tx.Of("update_check.pending.none", "none of {count} approved", ("count", approved.Count))
                : Tx.Of("update_check.pending.still", "still pending: {kbs}", ("kbs", string.Join(", ", pending.Take(20)))),
            ClusterRunPlanner.None, pending is { Count: 0 }));
        checks.Add(RunCheck.Of("restart_pending_now", Tx.Of("update_check.restart.label", "No restart is pending"),
            Tx.Of("check.restart_pending.reads", "registry RebootRequired (Windows Update), RebootPending (CBS)"),
            now.RestartPending switch
            {
                true => Tx.Of("update_check.restart.yes", "yes - {reasons}", ("reasons", string.Join("; ", now.RestartReasons))),
                false => No, null => ClusterRunPlanner.NotRead,
            },
            No, now.RestartPending == false));
        return checks;
    }

    private static readonly Tx No = Tx.Of("value.no", "no");

    private static string Seconds(double seconds) => seconds.ToString("0.0", CultureInfo.InvariantCulture);

    private static Tx Source(UpdateState now) => Tx.Of("update_check.scan.reads", "Windows Update API search ({source})",
        ("source", now.Source ?? (object)Tx.Of("update_check.scan_source_not_read", "source not read")));

    private static Tx BuildChange(UpdateCheckRequest r, UpdateState now) => Tx.Of("update_check.build.change", "{before} -> {after}",
        ("before", r.BuildBefore ?? (object)ClusterRunPlanner.NotRead), ("after", now.Build ?? (object)ClusterRunPlanner.NotRead));

    /// <summary>The values before -> after, one line each (the step result and Cluster.log)</summary>
    public static List<Tx> Values(UpdateCheckRequest r, UpdateState now) => new()
    {
        Tx.Of("update_check.values.build", "build: {change}", ("change", BuildChange(r, now))),
        Tx.Of("update_check.values.installed", "installed by the run: {kbs}", ("kbs", r.Installed.Count == 0
            ? (r.RestartOnly ? Tx.Of("update_check.values.restart_only", "none (restart only)") : ClusterRunPlanner.None)
            : (Tx)string.Join(", ", r.Installed.Take(20)))),
        Tx.Of("update_check.values.restart", "restart pending: {value}", ("value", now.RestartPending switch
            { true => Tx.Of("value.yes", "yes"), false => No, null => ClusterRunPlanner.NotRead })),
        Tx.Of("update_check.values.scan", "scan ({source}): {result}", ("source", now.Source ?? (object)Tx.Of("update_check.scan_source_not_read", "source not read")),
            ("result", now.ScanError ?? (object)Tx.Of("update_check.values.scan_counts", "{pending} pending, {installed} installed, {seconds} s",
                ("pending", now.PendingKbs?.Count ?? 0), ("installed", now.InstalledKbs?.Count ?? 0), ("seconds", Seconds(now.ScanSeconds))))),
    };
}
