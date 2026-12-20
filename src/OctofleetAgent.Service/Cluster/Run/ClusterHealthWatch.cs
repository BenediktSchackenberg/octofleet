namespace OctofleetAgent.Service.Cluster.Run;

public enum HealthState { Waiting, Healthy, Failed }

/// <summary>
/// The wait until the cluster is healthy after a node's restart (a confirmed or automatic run's wait_healthy): pure, fed
/// one read after another. Healthy: every node Up and, with S2D, no storage job, every virtual disk Healthy/OK, no disk in
/// maintenance - for HealthyReads reads in a row, none before MinWaitSeconds. A repair that runs (a job whose percent or
/// bytes go up) is waited for, with its progress; a repair that failed or is stuck stops at once:
/// - a storage job Terminated (8), Killed (9) or Exception (10) (MSFT_StorageJob.JobState, Codes/MsftStorageJob.cs),
/// - a storage job Suspended (5) for SuspendedGraceMinutes (at most StuckMinutes) after no disk is in maintenance any more
///   (C8-13: a repair waits Suspended while a node's disks are in maintenance and resumes after; tonight's lab showed it),
/// - a job whose percent and bytes did not change for StuckMinutes,
/// - a physical disk Unhealthy (HealthStatus 2) or Lost Communication (OperationalStatus 13),
/// - a virtual disk Detached (0xD002) or Incomplete (0xD003).
/// Decided by the status codes only, never by names (a machine gives them in its own language). A read that failed
/// counts as not healthy (the healthy reads start again), never as a failure on its own: the time limit ends the wait.
/// </summary>
public sealed class ClusterHealthWatch
{
    private static readonly int[] FailedJobStates = MsftStorageJob.JobState.Failed;
    public const int SuspendedGraceMinutes = 5;
    private readonly Dictionary<string, DateTimeOffset> _suspended = new(StringComparer.OrdinalIgnoreCase);
    private readonly HealthWaitSettings _settings;
    private readonly DateTimeOffset _start;
    private readonly Dictionary<string, (int? Percent, long? Bytes, DateTimeOffset Since)> _jobs = new(StringComparer.OrdinalIgnoreCase);
    private int _inRow;

    public ClusterHealthWatch(HealthWaitSettings settings, DateTimeOffset start)
    {
        _settings = settings;
        _start = start;
    }

    public int HealthyInRow => _inRow;

    /// <summary>One read: Waiting (with the problems and the repair's progress), Healthy (the last of the reads in a row)
    /// or Failed (why the repair failed or is stuck)</summary>
    public (HealthState State, Tx Value) Observe(ClusterSnapshot? s, DateTimeOffset now)
    {
        if (s == null || !s.Nodes.Ok)
        {
            _inRow = 0;
            return (HealthState.Waiting, Tx.Of("health.not_read", "the cluster was not read (counts as not healthy)"));
        }
        var failure = Failure(s, now);
        if (failure != null)
        {
            _inRow = 0;
            return (HealthState.Failed, failure);
        }
        var problems = Problems(s, out var progress);
        if (problems.Count > 0)
        {
            _inRow = 0;
            var listed = Tx.Join("; ", problems);
            return (HealthState.Waiting, progress.Count > 0
                ? Tx.Of("health.problems_repair", "{problems} - repair: {progress}", ("problems", listed), ("progress", string.Join(", ", progress)))
                : listed);
        }
        var healthy = s.S2d == true ? Tx.Of("health.healthy_s2d", "every node Up, no storage job, every virtual disk Healthy/OK, no disk in maintenance")
            : Tx.Of("rule.done.healthy", "every node Up");
        var waited = now - _start;
        if (waited < TimeSpan.FromSeconds(_settings.MinWaitSeconds))
        {
            _inRow = 0;
            return (HealthState.Waiting, Tx.Of("health.min_wait", "{healthy} - not counted: the minimum wait of {seconds} s is not over ({waited} s)",
                ("healthy", healthy), ("seconds", _settings.MinWaitSeconds), ("waited", (int)waited.TotalSeconds)));
        }
        _inRow++;
        return _inRow >= _settings.HealthyReads
            ? (HealthState.Healthy, Tx.Of("health.healthy_reads", "{healthy} - {count} reads in a row, {seconds} s apart",
                ("healthy", healthy), ("count", _inRow), ("seconds", _settings.ReadIntervalSeconds)))
            : (HealthState.Waiting, Tx.Of("health.healthy_read", "{healthy} - healthy read {count} of {total}",
                ("healthy", healthy), ("count", _inRow), ("total", _settings.HealthyReads)));
    }

    private Tx? Failure(ClusterSnapshot s, DateTimeOffset now)
    {
        if (s.S2d != true)
            return null;
        if (s.Jobs?.Ok == true)
        {
            var inMaintenance = s.Disks?.Ok != true || s.Disks.Items!.Any(g => g.Maintenance > 0);
            foreach (var job in s.Jobs.Items!)
            {
                if (job.State is { } state && FailedJobStates.Contains(state))
                    return Tx.Of("health.repair_failed", "the storage repair failed: job {job} is {state} (JobState {code})",
                        ("job", job.Name), ("state", job.StateName), ("code", state));
                if (job.State == ClusterStepRules.JobSuspended && !inMaintenance)
                {
                    if (!_suspended.TryGetValue(job.Name, out var since))
                        _suspended[job.Name] = since = now;
                    var grace = Math.Min(SuspendedGraceMinutes, _settings.StuckMinutes);
                    if (now - since >= TimeSpan.FromMinutes(grace))
                        return Tx.Of("health.repair_suspended", "the storage repair does not go on: job {job} is still Suspended {minutes} min after no disk is in maintenance any more",
                            ("job", job.Name), ("minutes", (int)(now - since).TotalMinutes));
                }
                else
                    _suspended.Remove(job.Name);
                if (!_jobs.TryGetValue(job.Name, out var seen) || seen.Percent != job.Percent || seen.Bytes != job.BytesProcessed)
                    _jobs[job.Name] = (job.Percent, job.BytesProcessed, now);
                else if (now - seen.Since >= TimeSpan.FromMinutes(_settings.StuckMinutes))
                    return Tx.Of("health.repair_stuck", "the storage repair is stuck: job {job} at {percent}% has not moved for {minutes} min",
                        ("job", job.Name), ("percent", job.Percent?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?"),
                        ("minutes", (int)(now - seen.Since).TotalMinutes));
            }
            foreach (var gone in _jobs.Keys.Where(k => s.Jobs.Items!.All(j => !string.Equals(j.Name, k, StringComparison.OrdinalIgnoreCase))).ToList())
                _jobs.Remove(gone);
            foreach (var gone in _suspended.Keys.Where(k => s.Jobs.Items!.All(j => !string.Equals(j.Name, k, StringComparison.OrdinalIgnoreCase))).ToList())
                _suspended.Remove(gone);
        }
        if (s.Disks?.Ok == true)
            foreach (var group in s.Disks.Items!)
            {
                var bad = group.Disks.FirstOrDefault(d => d.Health == MsftPhysicalDisk.HealthStatus.Unhealthy || d.StatusCodes?.Contains(MsftPhysicalDisk.OperationalStatus.LostCommunication) == true);
                if (bad != null)
                    return bad.Serial != null
                        ? Tx.Of("health.disk_failed_serial", "a disk failed: {disk} of {node} is {state} (serial {serial})", ("disk", bad.Name),
                            ("node", group.Name ?? (object)UnknownNode), ("state", bad.Health == MsftPhysicalDisk.HealthStatus.Unhealthy ? "Unhealthy" : "Lost Communication"), ("serial", bad.Serial))
                        : Tx.Of("health.disk_failed", "a disk failed: {disk} of {node} is {state}", ("disk", bad.Name),
                            ("node", group.Name ?? (object)UnknownNode), ("state", bad.Health == MsftPhysicalDisk.HealthStatus.Unhealthy ? "Unhealthy" : "Lost Communication"));
                if (group.Disks.Count == 0 && group.Unhealthy > 0)
                    return Tx.Plural("health.disks_failed", group.Unhealthy, "a disk failed: {count} disk of {node} Unhealthy",
                        "a disk failed: {count} disks of {node} Unhealthy", ("node", group.Name ?? (object)UnknownNode));
            }
        if (s.VirtualDisks?.Ok == true)
        {
            var lost = s.VirtualDisks.Items!.FirstOrDefault(v => v.StatusCodes != null
                && (v.StatusCodes.Contains(MsftVirtualDisk.OperationalStatus.Detached) || v.StatusCodes.Contains(MsftVirtualDisk.OperationalStatus.Incomplete)));
            if (lost != null)
                return Tx.Of("health.virtual_disk_failed", "a virtual disk failed: {disk} is {state}", ("disk", lost.Name),
                    ("state", lost.StatusCodes!.Contains(MsftVirtualDisk.OperationalStatus.Detached) ? "Detached" : "Incomplete"));
        }
        return null;
    }

    private static readonly Tx UnknownNode = Tx.Of("health.unknown_node", "an unknown node");

    private static List<Tx> Problems(ClusterSnapshot s, out List<string> progress)
    {
        progress = new();
        var problems = s.Nodes.Items!.Where(n => n.State != ClusterRunPlanner.NodeUp).Select(n => (Tx)$"{n.Name} {n.StateName}").ToList();
        if (s.S2d == true)
        {
            if (s.Jobs?.Ok != true || s.VirtualDisks?.Ok != true || s.Disks?.Ok != true)
                problems.Add(Tx.Of("rule.done.storage_not_read", "storage not read"));
            else
            {
                if (s.Jobs.Items!.Count > 0)
                {
                    problems.Add(Tx.Plural("health.jobs_running", s.Jobs.Items!.Count, "{count} storage job running", "{count} storage jobs running"));
                    progress.AddRange(s.Jobs.Items!.Select(j => $"{j.Name} {j.StateName} {j.Percent?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?"}%"));
                }
                var bad = s.VirtualDisks.Items!.Where(v => !v.Ok).Select(v => $"{v.Name} {v.HealthName}").ToList();
                if (bad.Count > 0)
                    problems.Add(Tx.Of("rule.done.virtual_disks", "virtual disks {disks}", ("disks", string.Join(", ", bad))));
                var maintenance = s.Disks.Items!.Sum(g => g.Maintenance);
                if (maintenance > 0)
                    problems.Add(Tx.Plural("rule.done.disks_in_maintenance", maintenance, "{count} disk in maintenance", "{count} disks in maintenance"));
            }
        }
        return problems;
    }
}
