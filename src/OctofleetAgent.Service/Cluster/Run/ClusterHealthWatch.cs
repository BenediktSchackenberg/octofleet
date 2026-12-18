namespace OctofleetAgent.Service.Cluster.Run;

public enum HealthState { Waiting, Healthy, Failed }

/// <summary>
/// The wait until the cluster is healthy after a node's restart (a confirmed or automatic run's wait_healthy): pure, fed
/// one read after another. Healthy: every node Up and, with S2D, no storage job, every virtual disk Healthy/OK, no disk in
/// maintenance - for HealthyReads reads in a row, none before MinWaitSeconds. A repair that runs (a job whose percent or
/// bytes go up) is waited for, with its progress; a repair that failed or is stuck stops at once:
/// - a storage job Suspended (5), Terminated (8), Killed (9) or Exception (10) (MSFT_StorageJob.JobState),
/// - a job whose percent and bytes did not change for StuckMinutes,
/// - a physical disk Unhealthy (HealthStatus 2) or Lost Communication (OperationalStatus 13),
/// - a virtual disk Detached (0xD002) or Incomplete (0xD003).
/// Decided by the status codes only, never by names (a machine gives them in its own language). A read that failed
/// counts as not healthy (the healthy reads start again), never as a failure on its own: the time limit ends the wait.
/// </summary>
public sealed class ClusterHealthWatch
{
    private static readonly int[] FailedJobStates = { 5, 8, 9, 10 };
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
    public (HealthState State, string Value) Observe(ClusterSnapshot? s, DateTimeOffset now)
    {
        if (s == null || !s.Nodes.Ok)
        {
            _inRow = 0;
            return (HealthState.Waiting, "the cluster was not read (counts as not healthy)");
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
            return (HealthState.Waiting, string.Join("; ", problems) + (progress.Count > 0 ? " - repair: " + string.Join(", ", progress) : ""));
        }
        var healthy = "every node Up" + (s.S2d == true ? ", no storage job, every virtual disk Healthy/OK, no disk in maintenance" : "");
        var waited = now - _start;
        if (waited < TimeSpan.FromSeconds(_settings.MinWaitSeconds))
        {
            _inRow = 0;
            return (HealthState.Waiting, $"{healthy} - not counted: the minimum wait of {_settings.MinWaitSeconds} s is not over ({(int)waited.TotalSeconds} s)");
        }
        _inRow++;
        return _inRow >= _settings.HealthyReads
            ? (HealthState.Healthy, $"{healthy} - {_inRow} reads in a row, {_settings.ReadIntervalSeconds} s apart")
            : (HealthState.Waiting, $"{healthy} - healthy read {_inRow} of {_settings.HealthyReads}");
    }

    private string? Failure(ClusterSnapshot s, DateTimeOffset now)
    {
        if (s.S2d != true)
            return null;
        if (s.Jobs?.Ok == true)
        {
            foreach (var job in s.Jobs.Items!)
            {
                if (job.State is { } state && FailedJobStates.Contains(state))
                    return $"the storage repair failed: job {job.Name} is {job.StateName} (JobState {state})";
                if (!_jobs.TryGetValue(job.Name, out var seen) || seen.Percent != job.Percent || seen.Bytes != job.BytesProcessed)
                    _jobs[job.Name] = (job.Percent, job.BytesProcessed, now);
                else if (now - seen.Since >= TimeSpan.FromMinutes(_settings.StuckMinutes))
                    return $"the storage repair is stuck: job {job.Name} at {job.Percent?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?"}% has not moved for {(int)(now - seen.Since).TotalMinutes} min";
            }
            foreach (var gone in _jobs.Keys.Where(k => s.Jobs.Items!.All(j => !string.Equals(j.Name, k, StringComparison.OrdinalIgnoreCase))).ToList())
                _jobs.Remove(gone);
        }
        if (s.Disks?.Ok == true)
            foreach (var group in s.Disks.Items!)
            {
                var bad = group.Disks.FirstOrDefault(d => d.Health == 2 || d.StatusCodes?.Contains(StatusCode.LostCommunication) == true);
                if (bad != null)
                    return $"a disk failed: {bad.Name} of {group.Name ?? "an unknown node"} is " +
                           (bad.Health == 2 ? "Unhealthy" : "Lost Communication") + (bad.Serial != null ? $" (serial {bad.Serial})" : "");
                if (group.Disks.Count == 0 && group.Unhealthy > 0)
                    return $"a disk failed: {group.Unhealthy} disk(s) of {group.Name ?? "an unknown node"} Unhealthy";
            }
        if (s.VirtualDisks?.Ok == true)
        {
            var lost = s.VirtualDisks.Items!.FirstOrDefault(v => v.StatusCodes != null
                && (v.StatusCodes.Contains(StatusCode.Detached) || v.StatusCodes.Contains(StatusCode.Incomplete)));
            if (lost != null)
                return $"a virtual disk failed: {lost.Name} is {(lost.StatusCodes!.Contains(StatusCode.Detached) ? "Detached" : "Incomplete")}";
        }
        return null;
    }

    private static List<string> Problems(ClusterSnapshot s, out List<string> progress)
    {
        progress = new();
        var problems = s.Nodes.Items!.Where(n => n.State != ClusterRunPlanner.NodeUp).Select(n => $"{n.Name} {n.StateName}").ToList();
        if (s.S2d == true)
        {
            if (s.Jobs?.Ok != true || s.VirtualDisks?.Ok != true || s.Disks?.Ok != true)
                problems.Add("storage not read");
            else
            {
                if (s.Jobs.Items!.Count > 0)
                {
                    problems.Add($"{s.Jobs.Items!.Count} storage job(s) running");
                    progress.AddRange(s.Jobs.Items!.Select(j => $"{j.Name} {j.StateName} {j.Percent?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?"}%"));
                }
                var bad = s.VirtualDisks.Items!.Where(v => !v.Ok).Select(v => $"{v.Name} {v.HealthName}").ToList();
                if (bad.Count > 0)
                    problems.Add("virtual disks " + string.Join(", ", bad));
                var maintenance = s.Disks.Items!.Sum(g => g.Maintenance);
                if (maintenance > 0)
                    problems.Add($"{maintenance} disk(s) in maintenance");
            }
        }
        return problems;
    }
}
