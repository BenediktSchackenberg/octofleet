using System.Globalization;

namespace OctofleetAgent.Service.Cluster;

/// <summary>Is this machine a failover cluster node: none (no cluster service, or it is disabled), member (the cluster
/// answered), unknown (the cluster service is enabled but the cluster could not be read - treated as a member)</summary>
public enum ClusterState
{
    None,
    Member,
    Unknown,
}

/// <summary>
/// The machine's failover cluster membership, as the agent read it (ClusterProbe): the cluster's name, its nodes and
/// whether Storage Spaces Direct (S2D) is enabled. Reported with the system inventory (<see cref="Report"/>).
///
/// Fail safe: a machine whose cluster service is enabled but whose cluster cannot be read is <see cref="ClusterState.Unknown"/>
/// and counts as a cluster node (<see cref="Blocks"/>): Octofleet never restarts it.
/// </summary>
public sealed record ClusterMembership(ClusterState State, string? Name, IReadOnlyList<string> Nodes, bool? S2D, string? Error)
{
    public static readonly ClusterMembership NotClustered = new(ClusterState.None, null, Array.Empty<string>(), null, null);

    /// <summary>A member or unknown: Octofleet does not restart this machine</summary>
    public bool Blocks => State != ClusterState.None;

    /// <summary>For the system inventory (`cluster`): member (true for unknown too - fail safe), state, name, nodes, s2d, error</summary>
    public ClusterReport Report() => new()
    {
        Member = Blocks,
        State = State switch { ClusterState.Member => "member", ClusterState.Unknown => "unknown", _ => "none" },
        Name = Name,
        Nodes = Nodes.ToList(),
        S2d = S2D,
        Error = Error,
    };
}

/// <summary>The `cluster` object of the system inventory (camelCase JSON: member, state, name, nodes, s2d, error)</summary>
public sealed class ClusterReport
{
    public bool Member { get; set; }
    public string State { get; set; } = "none";
    public string? Name { get; set; }
    public List<string> Nodes { get; set; } = new();
    public bool? S2d { get; set; }
    public string? Error { get; set; }
    /// <summary>The cluster run protocol this agent knows (1: pretend runs, job type cluster_pretend); missing: an older
    /// agent - the server starts no cluster run on a cluster where a node's agent does not know it</summary>
    public int RunVersion { get; set; } = ClusterRunProtocol.Version;
    /// <summary>C8-18: the cluster logs job this agent knows (cluster_logs); missing: an older agent - the server sends it none</summary>
    public int LogsVersion { get; set; } = ClusterLogProtocol.Version;
    /// <summary>The cluster's nodes, roles, CSVs and S2D health as this node reads them (ClusterInventory); members only,
    /// null when not read</summary>
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public ClusterInventoryReport? Inventory { get; set; }
    /// <summary>This node's own values for the run's checks (memory, VMs, PowerShell lockdown): stored per node</summary>
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public NodeLocalReport? Local { get; set; }
}

/// <summary>The cluster logs job this agent knows, reported with its membership (`logsVersion`): the server sends the job
/// only to an agent that reports it (an older agent would run an unknown job type as a script)</summary>
public static class ClusterLogProtocol
{
    /// <summary>1: cluster_logs (C8-18) - the read-only collection after a confirmed run failed or stopped;
    /// 2: with the Hyper-V logs and the cluster's events of the System log</summary>
    public const int Version = 2;
}

/// <summary>The cluster run protocol of this agent, reported with the membership</summary>
public static class ClusterRunProtocol
{
    /// <summary>1: pretend runs (cluster_pretend); 2: with the node's own values (memory, VMs, PowerShell lockdown), possible
    /// owners and status codes; 3: confirmed runs (cluster_step, the restart permit, pretend from a step); 4: pretend with
    /// Hyper-V, the VMs' stop action, build, pending restart, update source and policy, Exchange, the access point, role
    /// kinds, the update check line and the next node; 5: confirmed runs of round 3 (the update check step, the background
    /// wait, the cancel); 6: round 7 (the cluster checks before every node's drain, the update check knows which updates
    /// are OS cumulative updates, no self-update while a run of the cluster is active); 7: round 8 (the storage state
    /// after the drain as Windows Server 2019+ leaves it - the node's disks in maintenance, virtual disks Degraded, a
    /// repair Suspended - and storage maintenance on/off run only when Windows has not done it already); 8: round 9 (the
    /// storage maintenance codes as Windows names them - In Maintenance Mode 0xD016, Starting 0xD01C, Stopping 0xD01D: a
    /// round 8 agent had 0xD011..0xD013 and took a disk in maintenance for one that is not - and the S2D Health Service
    /// check, C8-8); 9: round 10 (the Health Service's faults - an Error/Critical fault stops, Q1; the language mode and
    /// AppLocker read from documented values, Q5; the Health Service on its way Online marked to wait, Q3)</summary>
    public const int Version = 9;
}

/// <summary>
/// From what the agent read to the membership. Pure, tested off Windows (OctofleetAgent.Reboot.Tests) with fixtures of the
/// WMI answers.
///
/// Inputs: the cluster service's start type (HKLM\SYSTEM\CurrentControlSet\Services\ClusSvc, value Start: null = not
/// installed, 4 = disabled - Windows sets it to disabled while the machine is in no cluster, also after an eviction) and the
/// answer of the cluster WMI namespace root/MSCluster (MSCluster_Cluster: Name, S2DEnabled; MSCluster_Node: Name), or the
/// error of that query.
/// </summary>
public static class ClusterDetection
{
    /// <summary>The service's Start value for "disabled"</summary>
    public const int StartDisabled = 4;
    public const int MaxNodes = 64;
    public const int MaxName = 128;
    public const int MaxError = 300;

    /// <summary>One WMI object's properties (name -> value), as read from a ManagementObject</summary>
    public sealed record WmiAnswer(IReadOnlyList<IReadOnlyDictionary<string, object?>> Clusters,
                                   IReadOnlyList<IReadOnlyDictionary<string, object?>> Nodes);

    /// <summary>
    /// The membership: not installed or disabled -> none; the registry not readable -> unknown; enabled and the cluster
    /// answered -> member with name, nodes, S2D; enabled and the query failed or found no cluster -> unknown.
    /// </summary>
    public static ClusterMembership Evaluate(int? clusSvcStart, string? registryError, WmiAnswer? answer, string? queryError)
    {
        if (registryError != null)
            return Unknown($"cluster service not readable: {registryError}");
        if (clusSvcStart is null || clusSvcStart == StartDisabled)
            return ClusterMembership.NotClustered;
        if (answer == null)
            return Unknown($"cluster service enabled, cluster not readable: {queryError ?? "no answer"}");
        var cluster = answer.Clusters.FirstOrDefault();
        var name = Text(cluster, "Name");
        if (cluster == null || name == null)
            return Unknown("cluster service enabled, but the cluster WMI namespace returned no cluster");
        var nodes = answer.Nodes.Select(n => Text(n, "Name")).OfType<string>()
            .Distinct(StringComparer.OrdinalIgnoreCase).OrderBy(n => n, StringComparer.OrdinalIgnoreCase).Take(MaxNodes).ToList();
        return new ClusterMembership(ClusterState.Member, name, nodes, S2DEnabled(cluster), null);
    }

    /// <summary>MSCluster_Cluster.S2DEnabled: 1 enabled, 0 not; null when the property is missing (Windows Server 2012 R2
    /// and older have no S2D) or not a number</summary>
    public static bool? S2DEnabled(IReadOnlyDictionary<string, object?>? cluster)
    {
        if (cluster == null || !cluster.TryGetValue("S2DEnabled", out var value) || value == null)
            return null;
        return value switch
        {
            bool b => b,
            string s when long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out var n) => n != 0,
            string s when bool.TryParse(s, out var b) => b,
            IConvertible c when value is not string => SafeNumber(c) is { } n ? n != 0 : null,
            _ => null,
        };
    }

    private static long? SafeNumber(IConvertible c)
    {
        try { return c.ToInt64(CultureInfo.InvariantCulture); }
        catch (Exception ex) when (ex is FormatException or InvalidCastException or OverflowException) { return null; }
    }

    private static ClusterMembership Unknown(string error) =>
        new(ClusterState.Unknown, null, Array.Empty<string>(), null, Cut(error, MaxError));

    private static string? Text(IReadOnlyDictionary<string, object?>? properties, string name)
    {
        if (properties == null || !properties.TryGetValue(name, out var value) || value == null)
            return null;
        var text = Convert.ToString(value, CultureInfo.InvariantCulture)?.Trim();
        return string.IsNullOrEmpty(text) ? null : Cut(text, MaxName);
    }

    private static string Cut(string text, int max) => text.Length > max ? text[..max] : text;
}

/// <summary>
/// Octofleet never restarts a failover cluster node: draining its roles and putting its storage (S2D) into maintenance
/// mode first is the cluster's own procedure (Cluster-Aware Updating, or ConfigMgr's cluster-aware updates do it); a forced
/// restart without it can damage the cluster. Every restart path asks <see cref="Decide"/> (SystemRestart, before the
/// restart toast and before a reboot job or an installation plans one). Not switchable. Pure, tested off Windows.
/// </summary>
public static class ClusterRestartGuard
{
    /// <summary>The installation result's note when a restart was needed but not done</summary>
    public const string InstallNote = "restart needed - not done: cluster node";

    /// <summary>The restart report's state for a refused restart (POST /api/v1/agent/restart/{node})</summary>
    public const string ReportState = "blocked_cluster";

    /// <summary>Null: the restart may happen; else why not (the log line, the job output). The same for every caller -
    /// except a cluster run's restart step (caller ClusterRun) with a permit its own fresh read produced: then the node
    /// must be the one named, paused, own no role and with S2D have all its disks In Maintenance Mode, read at most
    /// <see cref="ClusterRestartPermit.MaxAge"/> ago. Anything else is refused as before.</summary>
    public static string? Decide(ClusterMembership membership, RestartCaller caller, ClusterRestartPermit? permit = null,
        DateTimeOffset? now = null, string? localName = null)
    {
        if (!membership.Blocks)
            return null;
        if (caller != RestartCaller.ClusterRun || permit == null)
            return Refusal(membership);
        var problem = permit.Problem(now ?? DateTimeOffset.UtcNow, localName ?? Environment.MachineName);
        return problem == null ? null : $"Restart refused: the cluster run's permit does not hold ({problem}); Octofleet does not restart cluster nodes otherwise";
    }

    /// <summary>"Restart refused: this machine is a node of failover cluster FS-CLU (S2D: yes); Octofleet does not restart
    /// cluster nodes" - or, unknown, why it could not be read</summary>
    public static string Refusal(ClusterMembership membership)
    {
        if (membership.State == ClusterState.Member)
        {
            var s2d = membership.S2D switch { true => "yes", false => "no", null => "unknown" };
            return $"Restart refused: this machine is a node of failover cluster {membership.Name} (S2D: {s2d}); " +
                   "Octofleet does not restart cluster nodes";
        }
        return $"Restart refused: this machine may be a failover cluster node (cluster state unknown: {membership.Error}); " +
               "Octofleet does not restart cluster nodes";
    }
}

/// <summary>A cluster run's restart permit: what the restart step read right before the restart (Steps/ClusterStepExecutor).
/// The restart guard lets a cluster node restart only with one whose facts hold (Problem null).</summary>
public sealed record ClusterRestartPermit(string RunId, string Node, DateTimeOffset ReadAt, bool Paused, int RolesOwned,
    bool? S2d, int Disks, int DisksInMaintenance)
{
    public static readonly TimeSpan MaxAge = TimeSpan.FromSeconds(120);

    /// <summary>Null: the permit holds; else why not</summary>
    public string? Problem(DateTimeOffset now, string localName)
    {
        if (string.IsNullOrWhiteSpace(RunId))
            return "no run";
        if (!string.Equals(Node.Split('.')[0], localName.Split('.')[0], StringComparison.OrdinalIgnoreCase))
            return $"it is for {Node}, this is {localName}";
        if (now - ReadAt > MaxAge || ReadAt - now > TimeSpan.FromSeconds(5))
            return string.Create(System.Globalization.CultureInfo.InvariantCulture, $"read {(now - ReadAt).TotalSeconds:0} s ago, at most {MaxAge.TotalSeconds:0} s");
        if (!Paused)
            return "the node is not paused";
        if (RolesOwned != 0)
            return RolesOwned == 1 ? "the node owns 1 role" : $"the node owns {RolesOwned} roles";
        if (S2d is null)
            return "S2D state unknown";
        if (S2d == true && (Disks == 0 || DisksInMaintenance != Disks))
            return $"{DisksInMaintenance} of {Disks} disks In Maintenance Mode";
        return null;
    }
}
