namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// The rules of one changing step of a cluster run, from a snapshot - pure, shared by the fresh pretend output shown
/// before every confirmation (ClusterRunPlanner with PretendRequest.From) and by the agent that runs the step
/// (the step runner in Cluster/Steps), so the admin confirms exactly what the agent checks:
/// - Preconditions: checked right before the step; one that fails refuses the step and nothing is done.
/// - Command: the one PowerShell command of the step (text; only Steps/ runs it), null when there is nothing to do.
/// - Done: the state the step must reach, polled after the command until it is reached or the step's time is up.
/// - Manual: the commands an admin types to continue or to roll back when a run stops at the step (never run).
/// Generalised from a careful manual S2D procedure: drain and check that no role is left, enable storage maintenance on
/// the node's scale unit and wait until all its disks are In Maintenance Mode, restart, disable it, resume without
/// failback, wait until no storage job runs, all virtual disks are healthy, no disk is in maintenance and all nodes are
/// Up, then fail back; at the end every role to its first preferred owner. One node offline at a time, always.
/// </summary>
public static class ClusterStepRules
{
    /// <summary>The steps the agent runs (install is the server's: it hands out the node's waiting installations)</summary>
    public static readonly string[] AgentSteps =
    {
        RunSteps.Drain, RunSteps.MaintenanceOn, RunSteps.Restart, RunSteps.MaintenanceOff, RunSteps.Resume,
        RunSteps.WaitHealthy, RunSteps.UpdateCheck, RunSteps.Failback, RunSteps.Rebalance,
    };

    /// <summary>The steps the agent runs in the background: they only read and wait (minutes, up to an hour) - meanwhile
    /// the agent keeps polling, a stop (cluster_cancel) reaches them at once, read-only jobs run</summary>
    public static readonly string[] Background = { RunSteps.WaitHealthy, RunSteps.UpdateCheck };

    /// <summary>The steps that change something and wait for an admin's click in a confirmed run</summary>
    public static readonly string[] Changing =
    {
        RunSteps.Drain, RunSteps.MaintenanceOn, RunSteps.Install, RunSteps.Restart, RunSteps.MaintenanceOff,
        RunSteps.Resume, RunSteps.Failback, RunSteps.Rebalance,
    };

    public const int DrainCompleted = MsClusterNode.NodeDrainStatus.Completed;

    /// <param name="drained">failback: the roles the drain moved from the node (null there: unknown - the step stops)</param>
    public static List<RunCheck> Preconditions(string step, ClusterSnapshot s, string node, string? clusterId, string localName,
        IReadOnlyList<DrainedRole>? drained = null)
    {
        var checks = new List<RunCheck>
        {
            // rebalance runs on the last node but moves roles cluster-wide: it still must run where it was sent
            RunCheck.Of("local_node", Tx.Of("rule.local_node.label", "The step runs on the node it is for"),
                Tx.Of("check.local_node.reads", "the computer name of this machine"), localName, node, ClusterRunPlanner.Same(localName, node)),
        };
        if (clusterId != null)
            checks.Add(RunCheck.Of("cluster_id", Tx.Of("check.cluster_id.label", "The node is in the cluster of the run"), "MSCluster_Cluster.Id", s.Id ?? "-", clusterId,
                Guid.TryParse(s.Id?.Trim('{', '}'), out var a) && Guid.TryParse(clusterId.Trim('{', '}'), out var b) && a == b));
        var parts = new List<(string Name, bool Ok)> { ("nodes", s.Nodes.Ok), ("roles", s.Roles.Ok) };
        if (s.S2d == true)
            parts.AddRange(new[] { ("virtualDisks", s.VirtualDisks?.Ok == true), ("disks", s.Disks?.Ok == true), ("jobs", s.Jobs?.Ok == true) });
        // C8-13: after the drain the pool may read Warning (its disks in maintenance) - never Unhealthy, never unknown
        if (s.S2d == true && step is RunSteps.MaintenanceOn or RunSteps.Restart)
            parts.Add(("pools", s.Pools?.Ok == true));
        var unread = parts.Where(p => !p.Ok).Select(p => p.Name).ToList();
        checks.Add(RunCheck.Of("parts_read", Tx.Of("check.parts_read.label", "Everything the checks need was read"),
            Tx.Of("check.parts_read.reads", "root/MSCluster and (S2D) root/Microsoft/Windows/Storage"),
            unread.Count == 0 ? Tx.Of("rule.parts_read.all", "all read") : Tx.Of("value.not_read_because", "not read: {error}", ("error", string.Join(", ", unread))),
            Tx.Of("check.parts_read.expected", "all read (unknown is never healthy)"), unread.Count == 0));
        if (s.S2d is null)
            checks.Add(RunCheck.Of("s2d_known", Tx.Of("rule.s2d_known.label", "Whether S2D is enabled is known"), "MSCluster_Cluster.S2DEnabled",
                Tx.Of("value.unknown", "unknown"), Tx.Of("rule.s2d_known.expected", "0 or 1"), false));
        if (!s.Nodes.Ok)
            return checks;

        var nodes = s.Nodes.Items!;
        var target = nodes.FirstOrDefault(n => ClusterRunPlanner.Same(n.Name, node));
        checks.Add(RunCheck.Of("target_in_cluster", Tx.Of("rule.target_in_cluster.label", "The node is a node of this cluster"), "MSCluster_Node.Name",
            string.Join(", ", nodes.Select(n => n.Name)), node, target != null));
        if (target == null)
            return checks;
        // one node offline at a time, always: every other node Up before any step
        var others = nodes.Where(n => !ClusterRunPlanner.Same(n.Name, node)).ToList();
        checks.Add(RunCheck.Of("others_up", Tx.Of("rule.others_up.label", "Every other node is Up (one node offline at a time)"), "MSCluster_Node.State",
            others.Count == 0 ? Tx.Of("rule.others_up.none", "no other node") : string.Join(", ", others.Select(n => $"{n.Name} {n.StateName}")),
            Tx.Of("rule.others_up.expected", "every other node Up"),
            others.Count > 0 && others.All(n => n.State == ClusterRunPlanner.NodeUp)));
        if (s.Roles.Ok)
        {
            var cau = s.Roles.Items!.Where(ClusterRunPlanner.IsCau).Select(g => g.Name).ToList();
            checks.Add(RunCheck.Of("cau", Tx.Of("rule.cau.label", "Windows Cluster-Aware Updating is not configured"), "MSCluster_ResourceGroup.GroupType 117",
                cau.Count == 0 ? Tx.Of("check.cau.none", "no CAU role") : Tx.Of("check.cau.found", "CAU role: {roles}", ("roles", string.Join(", ", cau))),
                Tx.Of("check.cau.none", "no CAU role"), cau.Count == 0));
        }
        var owned = s.Roles.Ok ? s.Roles.Items!.Where(g => !g.IsCore && ClusterRunPlanner.Same(g.OwnerNode, node)).ToList() : new();
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node)) : null;
        RunCheck State(Tx expected, bool ok) => RunCheck.Of("target_state", Tx.Of("rule.target_state.label", "The state of {node}", ("node", node)),
            "MSCluster_Node.State, NodeDrainStatus", Tx.Of("rule.target_state.value", "{state}, drain {drain}", ("state", target.StateName), ("drain", target.DrainName ?? "-")),
            expected, ok);
        RunCheck NoRoles() => RunCheck.Of("no_roles", Tx.Of("rule.no_roles.label", "{node} owns no role", ("node", node)),
            Tx.Of("rule.no_roles.reads", "MSCluster_ResourceGroup.OwnerNode (not core)"),
            owned.Count == 0 ? ClusterRunPlanner.None : string.Join(", ", owned.Select(g => g.Name)), ClusterRunPlanner.None, owned.Count == 0);
        RunCheck OwnDisks(Tx expected, Func<StorageNodeDisks, bool> ok) => RunCheck.Of("target_disks",
            Tx.Of("rule.target_disks.label", "The disks of scale unit {node}", ("node", node)), "MSFT_PhysicalDisk.OperationalStatus per MSFT_StorageNode",
            own == null ? Tx.Of("value.unknown", "unknown")
                : own.Maintenance != own.InMaintenance
                    ? Tx.Of("rule.disks_in_maintenance_moving", "{count} of {total} In Maintenance Mode ({moving} entering or leaving)",
                        ("count", own.InMaintenance), ("total", own.Total), ("moving", own.Maintenance - own.InMaintenance))
                    : InMaintenance(own.InMaintenance, own.Total),
            expected, own != null && own.Total > 0 && ok(own));

        switch (step)
        {
            case RunSteps.Drain:
                checks.Add(State(Tx.Of("rule.state.up_no_drain", "Up, no drain in progress"), target.State == ClusterRunPlanner.NodeUp && target.Drain != MsClusterNode.NodeDrainStatus.InProgress));
                if (s.S2d == true)
                    StorageHealthy(s, node, checks, ownDisksFree: true);
                // what would stop the way back stops here, before anything is touched: a role that is Failed or Pending now, one whose
                // possible owners are not known
                if (s.Roles.Ok)
                    checks.AddRange(ClusterRunPlanner.FailbackPlan(s, node, null).Checks);
                break;
            case RunSteps.MaintenanceOn:
                checks.Add(State(Tx.Of("rule.state.paused_drained", "Paused, drain completed"), target.State == ClusterRunPlanner.NodePaused && target.Drain == DrainCompleted));
                checks.Add(NoRoles());
                // C8-13: right after this run's drain - Windows Server 2019+ puts a paused node's disks into storage
                // maintenance by itself, so its virtual disks are degraded now: expected, but only for that reason
                if (s.S2d == true)
                    AfterDrain(s, node, checks);
                break;
            case RunSteps.Restart:
                checks.Add(State(Tx.Of("rule.state.paused", "Paused"), target.State == ClusterRunPlanner.NodePaused));
                checks.Add(NoRoles());
                if (s.S2d == true)
                {
                    checks.Add(OwnDisks(Tx.Of("rule.disks.all_in", "all In Maintenance Mode"), d => d.InMaintenance == d.Total));
                    // the node's copies are away: every other copy must be there before it goes down
                    AfterDrain(s, node, checks, ownDisks: false);
                }
                break;
            case RunSteps.MaintenanceOff:
                checks.Add(State(Tx.Of("rule.state.paused_back", "Paused (back after the restart)"), target.State == ClusterRunPlanner.NodePaused));
                break;
            case RunSteps.Resume:
                checks.Add(State(Tx.Of("rule.state.paused", "Paused"), target.State == ClusterRunPlanner.NodePaused));
                // C9-10: on Windows Server 2022+ the resume itself takes the disks out of maintenance
                if (s.S2d == true && !WindowsEndsMaintenance(s))
                    checks.Add(OwnDisks(Tx.Of("rule.disks.none_in", "none In Maintenance Mode"), d => d.Maintenance == 0));
                break;
            case RunSteps.WaitHealthy:
                checks.Add(State(Tx.Of("rule.state.up_resumed", "Up (resumed)"), target.State == ClusterRunPlanner.NodeUp));
                break;
            case RunSteps.UpdateCheck:
                checks.Add(State(Tx.Of("rule.state.up_resumed_healthy", "Up (resumed, the cluster healthy)"), target.State == ClusterRunPlanner.NodeUp));
                break;
            case RunSteps.Failback:
                checks.Add(State(Tx.Of("rule.state.up", "Up"), target.State == ClusterRunPlanner.NodeUp));
                if (s.S2d == true)
                    StorageHealthy(s, node, checks, ownDisksFree: true, allDisksFree: true);
                if (drained == null)
                    checks.Add(RunCheck.Of("drained_roles", Tx.Of("rule.drained_roles.label", "The roles the drain moved are known"),
                        Tx.Of("rule.drained_roles.reads", "the drain's result, kept by the server"), Tx.Of("rule.drained_roles.not_known", "not known"),
                        Tx.Of("rule.drained_roles.expected", "the list from the drain"), false));
                else
                    checks.AddRange(ClusterRunPlanner.FailbackPlan(s, node, drained).Checks);
                break;
            case RunSteps.Rebalance:
                checks.Add(State(Tx.Of("rule.state.up", "Up"), target.State == ClusterRunPlanner.NodeUp));
                if (s.S2d == true)
                    StorageHealthy(s, node, checks, ownDisksFree: true, allDisksFree: true);
                break;
        }
        return checks;
    }

    /// <summary>
    /// The one rule for "the cluster is healthy": the checks the cluster must pass before the roles move back and before the
    /// rebalance - taken from there, so the wait before those steps can never end on less than they ask for. (Two rules
    /// for it once let a wait end over a blocking Health Service fault, and the check before the failback stopped the run.)
    /// Left out are the two that no wait changes: where the job runs, and a CAU role. With S2D the pool and its disks count
    /// too: the checks before the next node ask for them, and a wait that ends without them only moves the stop there.
    /// </summary>
    public static List<RunCheck> HealthyChecks(ClusterSnapshot s, string node)
    {
        var checks = Preconditions(RunSteps.Rebalance, s, node, null, node).Where(c => c.Id is not ("local_node" or "cau")).ToList();
        if (s.S2d == true)
        {
            checks.Add(ClusterRunPlanner.PoolHealthy(s));
            if (s.Disks?.Ok == true)
                checks.Add(ClusterRunPlanner.PoolDisksHealthy(s));
        }
        return checks;
    }

    /// <summary>Before the wait for a healthy cluster: what no wait changes. Everything else is what the wait is for: a cluster that
    /// is not readable yet, a node that is still joining</summary>
    public static RunCheck? NoWaitHelps(List<RunCheck> checks, ClusterSnapshot s, string node) => checks.FirstOrDefault(c => c.Ok == false
        && (c.Id is "local_node" or "cluster_id" or "target_in_cluster" or "cau"
            || (c.Id == "target_state" && s.Nodes.Items!.Any(n => ClusterRunPlanner.Same(n.Name, node) && n.State == ClusterRunPlanner.NodePaused))));

    /// <summary>What keeps the cluster from being healthy, in short texts (empty: healthy). HealthyChecks alone decides; a
    /// check without a short text of its own is named with its label and value.</summary>
    public static List<Tx> NotHealthy(ClusterSnapshot s, string node)
    {
        var problems = new List<Tx>();
        foreach (var check in HealthyChecks(s, node).Where(c => c.Ok == false))
        {
            Tx Value() => Tx.From(check.Value, check.T?["value"]);
            var texts = new List<Tx>();
            switch (check.Id)
            {
                case "parts_read":
                    texts.Add(Value());
                    break;
                case "others_up" or "target_state":
                    texts.AddRange(s.Nodes.Items!.Where(n => n.State != ClusterRunPlanner.NodeUp).Select(n => (Tx)$"{n.Name} {n.StateName}"));
                    break;
                case "storage_jobs":
                    texts.Add(Tx.Plural("health.jobs_running", s.Jobs!.Items!.Count, "{count} storage job running", "{count} storage jobs running"));
                    break;
                case "virtual_disks":
                    texts.Add(Tx.Of("rule.done.virtual_disks", "virtual disks {disks}",
                        ("disks", string.Join(", ", s.VirtualDisks!.Items!.Where(v => !ClusterRunPlanner.VirtualDiskOk(v)).Select(v => $"{v.Name} {v.HealthName}")))));
                    break;
                case "other_scale_units" or "target_disks" when s.Disks!.Items!.Sum(g => g.Maintenance) is > 0 and var maintenance:
                    texts.Add(Tx.Plural("rule.done.disks_in_maintenance", maintenance, "{count} disk in maintenance", "{count} disks in maintenance"));
                    break;
                case "pool_disks" when s.Disks!.Items!.Sum(g => g.Maintenance) > 0:
                    continue;   // a disk in maintenance is Warning: said above
                case "health_service":
                    texts.Add(Tx.Of("rule.done.health_service", "Health Service: {value}", ("value", Value())));
                    break;
                case "health_faults":
                    texts.Add(Tx.Of("rule.done.health_faults", "Health Service faults: {value}", ("value", Value())));
                    break;
            }
            if (texts.Count == 0)
                texts.Add(ClusterRunPlanner.FailedCheck(check));
            problems.AddRange(texts.Where(t => problems.All(p => p.En != t.En)));
        }
        return problems;
    }

    /// <summary>What was checked, when nothing keeps the cluster from being healthy</summary>
    public static Tx HealthyText(ClusterSnapshot s) => s.S2d == true
        ? Tx.Of("rule.done.healthy_s2d", "every node Up, no storage job, every virtual disk Healthy, no disk in maintenance, the Health Service Online, no blocking fault")
        : Tx.Of("rule.done.healthy", "every node Up");

    private static readonly Tx DisksNotRead = Tx.Of("rule.done.disks_not_read", "disks not read");

    /// <summary>"3 of 6 In Maintenance Mode"</summary>
    public static Tx InMaintenance(int count, int total) =>
        Tx.Of("rule.in_maintenance", "{count} of {total} In Maintenance Mode", ("count", count), ("total", total));

    /// <summary>The OperationalStatus codes a virtual disk may have while one node's disks are in maintenance: OK,
    /// Degraded and In Service (repairing) - never Incomplete or Detached (data not available) or anything else
    /// (Codes/MsftVirtualDisk.cs)</summary>
    private static readonly int[] DegradedCodes =
        { MsftVirtualDisk.OperationalStatus.Ok, MsftVirtualDisk.OperationalStatus.Degraded, MsftVirtualDisk.OperationalStatus.InService };
    /// <summary>The codes a disk of the drained node may have: OK, Starting Maintenance Mode, In Maintenance Mode
    /// (Codes/MsftPhysicalDisk.cs - 0xD01C and 0xD016 as Windows' own ValueMap names them, read on the lab)</summary>
    private static readonly int[] OwnDiskCodes =
        { MsftPhysicalDisk.OperationalStatus.Ok, MsftPhysicalDisk.OperationalStatus.StartingMaintenance, MsftPhysicalDisk.OperationalStatus.InMaintenance };
    /// <summary>MSFT_StorageJob.JobState Suspended: a repair that waits while a node's disks are in maintenance</summary>
    public const int JobSuspended = MsftStorageJob.JobState.Suspended;
    private const int Healthy = MsftPhysicalDisk.HealthStatus.Healthy, Warning = MsftPhysicalDisk.HealthStatus.Warning;
    /// <summary>MSFT_StorageJob.JobState New (2), Starting (3), Running (4) - the documented values
    /// (learn.microsoft.com windows-hardware/drivers/storage/msft-storagejob); the class page gives no meaning per state</summary>
    public static readonly int[] JobActive = { MsftStorageJob.JobState.New, MsftStorageJob.JobState.Starting, MsftStorageJob.JobState.Running };
    /// <summary>Suspended (5) and Completed (7): a job that is not working now</summary>
    public static readonly int[] JobResting = { MsftStorageJob.JobState.Suspended, MsftStorageJob.JobState.Completed };

    /// <summary>C9-15 (lab 2026-12-20: Windows started a pool Optimize about a minute after a failback; the next node's
    /// check after its drain found it New and stopped the run; it ended by itself 45 s later. User: "a productive cluster
    /// also needs time to sync disks again and it could be long"): the storage checks that failed only because Windows
    /// is still working on the storage - a storage job is New, Starting or Running, every job is that or resting, no
    /// virtual disk worse than Warning, no pool worse than Warning or read-only. Those checks are marked Wait: the
    /// server reads again later instead of stopping. Never for a check about nodes, disks of a node or reads that failed.</summary>
    public static HashSet<string> StorageWaitChecks(ClusterSnapshot s)
    {
        var ids = new HashSet<string>(StringComparer.Ordinal);
        if (s.Jobs?.Ok != true) return ids;
        var jobs = s.Jobs.Items!;
        if (!jobs.Any(j => j.State is { } st && JobActive.Contains(st))) return ids;
        if (!jobs.All(j => j.State is { } st && (JobActive.Contains(st) || JobResting.Contains(st)))) return ids;
        ids.UnionWith(new[] { "storage_jobs", "now_storage_jobs", "after_drain_storage_jobs" });
        if (s.VirtualDisks?.Ok == true && s.VirtualDisks.Items!.All(v => v.Health is MsftVirtualDisk.HealthStatus.Healthy or MsftVirtualDisk.HealthStatus.Warning))
            ids.UnionWith(new[] { "virtual_disks", "now_virtual_disks", "after_drain_virtual_disks" });
        if (s.Pools?.Ok == true && s.Pools.Items!.All(p => p.Health is MsftStoragePool.HealthStatus.Healthy or MsftStoragePool.HealthStatus.Warning && p.ReadOnly != true))
            ids.UnionWith(new[] { "pool", "after_drain_pool" });
        return ids;
    }

    /// <summary>C9-15: marks the failed checks the server may wait for (StorageWaitChecks); the rest stays as it is</summary>
    public static void MarkStorageWaits(NodeRunReport report, ClusterSnapshot s)
    {
        report.Steps = report.Steps.Select(step => step with { Checks = MarkStorageWaits(step.Checks, s) }).ToList();
    }

    /// <summary>The same for the checks a step makes right before it acts: the click may come hours after the checks before it</summary>
    public static List<RunCheck> MarkStorageWaits(List<RunCheck> checks, ClusterSnapshot s)
    {
        var ids = StorageWaitChecks(s);
        if (HealthServicePendingOnly(s))   // Q3: the Health Service on its way Online - the server waits for it too
            ids.UnionWith(new[] { "health_service", "now_health_service" });
        // a role that was moved a moment ago comes Online: Pending for some seconds
        if (s.Roles.Ok)
            ids.UnionWith(s.Roles.Items!.Where(r => r.State == MsClusterResourceGroup.State.Pending).Select(r => $"role_state:{r.Name}"));
        return ids.Count == 0 ? checks : checks.Select(c => c.Ok == false && ids.Contains(c.Id) ? c with { Wait = true } : c).ToList();
    }

    /// <summary>
    /// C8-13 - the storage state right after this run drained the node (and while it is down): Windows Server 2019 and
    /// later put a paused node's disks into storage maintenance on Suspend-ClusterNode -Drain by themselves, so a virtual
    /// disk is Degraded and its repair job Suspended right after every drain. Expected - but only because of this node's
    /// disks: every other node's disk Healthy/OK and not in maintenance, the node's own disks OK or (going) In
    /// Maintenance Mode and nothing else, every virtual disk Healthy/OK or Degraded/In Service (never Unhealthy,
    /// Incomplete, Detached), the pool not Unhealthy and not read-only, no storage job other than a Suspended one.
    /// Anything else is a second cause: the step is refused. Decided by codes, never by names.
    /// </summary>
    public static void AfterDrain(ClusterSnapshot s, string node, List<RunCheck> checks, bool ownDisks = true)
    {
        // the Health Service's group moves with the drain (a core group): it must be Online again, on another node; its
        // faults (Q1) the same as before the drain
        checks.AddRange(HealthChecks(s));
        if (s.Disks?.Ok == true)
        {
            var groups = s.Disks.Items!;
            var others = groups.Where(g => !ClusterRunPlanner.Same(g.Name, node)).ToList();
            var bad = new List<Tx>();
            foreach (var g in others)
            {
                var name = g.Name != null ? (Tx)g.Name : Tx.Of("value.node_unknown", "node unknown");
                if (g.Maintenance > 0)
                    bad.Add(Tx.Of("rule.after_drain.other_in_maintenance", "{node}: {count} of {total} in maintenance", ("node", name), ("count", g.Maintenance), ("total", g.Total)));
                var listed = g.Disks.Where(d => !d.Ok && !d.Maintenance).Select(d => $"{d.Name} {d.HealthName}/{string.Join("+", d.OperationalStatus)}").ToList();
                if (listed.Count > 0)
                    bad.Add(Tx.Of("rule.after_drain.other_not_ok", "{node}: {disks}", ("node", name), ("disks", string.Join(", ", listed))));
                else if (g.Healthy + g.Maintenance < g.Total || g.Unhealthy > 0 || g.UnknownHealth > 0)
                    bad.Add(Tx.Of("rule.after_drain.other_not_healthy", "{node}: {count} of {total} not Healthy", ("node", name),
                        ("count", g.Total - g.Healthy), ("total", g.Total)));
            }
            // a node whose disks are not seen at all is a second cause too (its disks lost, or not read)
            if (s.Nodes.Ok)
                foreach (var n in s.Nodes.Items!.Where(n => !ClusterRunPlanner.Same(n.Name, node)
                             && !others.Any(g => ClusterRunPlanner.Same(g.Name, n.Name) && g.Total > 0)))
                    bad.Add(Tx.Of("rule.after_drain.other_missing", "{node}: no disk seen", ("node", n.Name)));
            var disks = others.Sum(g => g.Total);
            checks.Add(RunCheck.Of("after_drain_other_disks",
                Tx.Of("rule.after_drain.other_disks.label", "Every disk of the other nodes is Healthy and OK, none in maintenance"),
                "MSFT_PhysicalDisk.HealthStatus, OperationalStatus per MSFT_StorageNode",
                bad.Count > 0 ? Tx.Join("; ", bad) : Tx.Plural("rule.after_drain.other_disks.value", disks, "{count} disk Healthy/OK", "{count} disks Healthy/OK"),
                Tx.Of("rule.after_drain.other_disks.expected", "all Healthy/OK, none in maintenance"),
                bad.Count == 0 && disks > 0));
            if (ownDisks)
            {
                var own = groups.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node));
                var wrong = own?.Disks.Where(d => !(d.Health is Healthy or Warning)
                        || !(d.StatusCodes is { Count: > 0 } codes && codes.All(c => OwnDiskCodes.Contains(c))))
                    .Select(d => $"{d.Name} {d.HealthName}/{string.Join("+", d.OperationalStatus)}").ToList() ?? new();
                checks.Add(RunCheck.Of("after_drain_own_disks",
                    Tx.Of("rule.after_drain.own_disks.label", "The disks of {node} are OK or (going) In Maintenance Mode - nothing else", ("node", node)),
                    "MSFT_PhysicalDisk.HealthStatus, OperationalStatus per MSFT_StorageNode",
                    own == null ? Tx.Of("value.unknown", "unknown")
                        : wrong.Count > 0 ? (Tx)string.Join(", ", wrong)
                        : Tx.Of("rule.after_drain.own_disks.value", "{count} of {total} In Maintenance Mode, {moving} entering",
                            ("count", own.InMaintenance), ("total", own.Total), ("moving", own.Maintenance - own.InMaintenance)),
                    Tx.Of("rule.after_drain.own_disks.expected", "known, no disk Unhealthy or lost"),
                    own != null && own.Total > 0 && wrong.Count == 0 && own.Unhealthy == 0 && own.UnknownHealth == 0));
            }
        }
        if (s.VirtualDisks?.Ok == true)
        {
            var vds = s.VirtualDisks.Items!;
            bool Fine(VirtualDiskItem v) => v.Ok || (v.Health is MsftVirtualDisk.HealthStatus.Healthy or MsftVirtualDisk.HealthStatus.Warning && v.StatusCodes is { Count: > 0 } codes && codes.All(c => DegradedCodes.Contains(c)));
            checks.Add(RunCheck.Of("after_drain_virtual_disks",
                Tx.Of("rule.after_drain.virtual_disks.label", "Every virtual disk is Healthy/OK, or Degraded only because the node's disks are away"),
                "MSFT_VirtualDisk.HealthStatus, OperationalStatus",
                vds.Count == 0 ? Tx.Of("check.virtual_disks.none", "no virtual disk")
                    : string.Join(", ", vds.Select(v => $"{v.Name} {v.HealthName}/{string.Join("+", v.OperationalStatus)}")),
                Tx.Of("rule.after_drain.virtual_disks.expected", "Healthy/OK or Warning/Degraded (In Service); never Unhealthy, Incomplete, Detached"),
                vds.All(Fine)));
        }
        if (s.Pools?.Ok == true)
        {
            var pools = s.Pools.Items!;
            checks.Add(RunCheck.Of("after_drain_pool", Tx.Of("rule.after_drain.pool.label", "The storage pool is not Unhealthy and not read-only"),
                Tx.Of("check.pool.reads", "MSFT_StoragePool.HealthStatus (not primordial)"),
                pools.Count == 0 ? Tx.Of("check.pool.none", "no pool")
                    : string.Join(", ", pools.Select(p => $"{p.Name} {p.HealthName}" + (p.ReadOnly == true ? " read-only" : ""))),
                Tx.Of("rule.after_drain.pool.expected", "Healthy or Warning, writable"),
                pools.Count > 0 && pools.All(p => p.Health is MsftStoragePool.HealthStatus.Healthy or MsftStoragePool.HealthStatus.Warning && p.ReadOnly != true)));
        }
        if (s.Jobs?.Ok == true)
        {
            var jobs = s.Jobs.Items!;
            checks.Add(RunCheck.Of("after_drain_storage_jobs",
                Tx.Of("rule.after_drain.storage_jobs.label", "No storage job, or only repairs Suspended while the node's disks are away"),
                "MSFT_StorageJob.JobState",
                jobs.Count == 0 ? ClusterRunPlanner.None : string.Join(", ", jobs.Select(j => $"{j.Name} {j.StateName}")),
                Tx.Of("rule.after_drain.storage_jobs.expected", "none or Suspended (JobState 5)"),
                jobs.All(j => j.State == JobSuspended)));
        }
    }

    /// <summary>C8-10/C8-13 for the pretend run: the cluster as the drain of the node is expected to leave it on Windows
    /// Server 2019+ (the worst expected case) - the node Paused and drained, its roles on other nodes, all its disks In
    /// Maintenance Mode, every Healthy virtual disk Warning/Degraded (one without redundancy - Simple - Incomplete:
    /// its data is on the node too), the pool Warning, a repair job Suspended. The pretend run checks this model with the
    /// same rules (AfterDrain) as the real run checks the real state after the drain.</summary>
    public static ClusterSnapshot ModelAfterDrain(ClusterSnapshot s, string node)
    {
        var nodes = s.Nodes.Ok ? s.Nodes.Items! : new();
        var away = nodes.FirstOrDefault(n => !ClusterRunPlanner.Same(n.Name, node) && n.State == ClusterRunPlanner.NodeUp)?.Name ?? "-";
        return s with
        {
            Nodes = s.Nodes.Ok
                ? new SnapshotPart<ClusterNodeItem>(nodes.Select(n => ClusterRunPlanner.Same(n.Name, node)
                    ? n with { State = ClusterRunPlanner.NodePaused, StateName = "Paused", Drain = DrainCompleted, DrainName = "Completed" } : n).ToList(), null)
                : s.Nodes,
            Roles = s.Roles.Ok
                ? new SnapshotPart<ClusterRoleItem>(s.Roles.Items!.Select(g => ClusterRunPlanner.Same(g.OwnerNode, node) ? g with { OwnerNode = away } : g).ToList(), null)
                : s.Roles,
            Disks = s.Disks?.Ok == true
                ? new SnapshotPart<StorageNodeDisks>(s.Disks.Items!.Select(g => ClusterRunPlanner.Same(g.Name, node)
                    ? g with
                    {
                        Maintenance = g.Total, InMaintenanceCount = g.Total, Healthy = 0, Warning = g.Total,
                        Disks = g.Disks.Select(d => d with { Health = Warning, HealthName = "Warning", OperationalStatus = new() { "In Maintenance Mode" },
                            StatusCodes = new() { MsftPhysicalDisk.OperationalStatus.InMaintenance }, Maintenance = true, InMaintenance = true }).ToList(),
                    }
                    : g).ToList(), null)
                : s.Disks,
            VirtualDisks = s.VirtualDisks?.Ok == true
                ? new SnapshotPart<VirtualDiskItem>(s.VirtualDisks.Items!.Select(v => !v.Ok ? v
                    : string.Equals(v.Resiliency, "Simple", StringComparison.OrdinalIgnoreCase)
                        ? v with { Health = MsftVirtualDisk.HealthStatus.Unhealthy, HealthName = "Unhealthy", OperationalStatus = new() { "Incomplete" },
                            StatusCodes = new() { MsftVirtualDisk.OperationalStatus.Incomplete } }
                        : v with { Health = MsftVirtualDisk.HealthStatus.Warning, HealthName = "Warning", OperationalStatus = new() { "Degraded" },
                            StatusCodes = new() { MsftVirtualDisk.OperationalStatus.Degraded } }).ToList(), null)
                : s.VirtualDisks,
            Pools = s.Pools?.Ok == true
                ? new SnapshotPart<StoragePoolItem>(s.Pools.Items!.Select(p => p.Health == MsftStoragePool.HealthStatus.Healthy ? p with { Health = MsftStoragePool.HealthStatus.Warning, HealthName = "Warning" } : p).ToList(), null)
                : s.Pools,
            Jobs = s.Jobs?.Ok == true
                ? new SnapshotPart<StorageJobItem>(s.Jobs.Items!.Append(new StorageJobItem("Repair", JobSuspended, "Suspended", false, 0, null, null)).ToList(), null)
                : s.Jobs,
        };
    }

    /// <summary>C8-13 - a step whose end state Windows reached by itself is not run again (idempotent): storage
    /// maintenance on when all the node's disks are In Maintenance Mode already (Windows Server 2019+ does it on the
    /// drain), off when none is in maintenance any more (Windows leaves it on resume). Not the resume: Windows never
    /// resumes a paused node by itself - a node found Up there was resumed by someone else, and the step is refused.
    /// Null: the step's command runs.</summary>
    public static Tx? AlreadyThere(string step, ClusterSnapshot s, string node)
    {
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node)) : null;
        return step switch
        {
            RunSteps.MaintenanceOn when s.S2d == true && own is { Total: > 0 } && own.InMaintenance == own.Total =>
                Tx.Of("rule.already.maintenance_on", "all {total} disks of {node} are In Maintenance Mode already (Windows does it when a node is paused): nothing to run",
                    ("total", own.Total), ("node", node)),
            RunSteps.MaintenanceOff when s.S2d == true && own is { Total: > 0 } && own.Maintenance == 0 =>
                Tx.Of("rule.already.maintenance_off", "no disk of {node} is in maintenance any more: nothing to run", ("node", node)),
            _ => null,
        };
    }

    /// <summary>Windows is on its way to the step's end state by itself (some of the node's disks entering maintenance,
    /// or leaving it): the command is not run while that lasts (a race with Windows), the end state is waited for</summary>
    public static bool WindowsMoving(string step, ClusterSnapshot s, string node)
    {
        var own = s.S2d == true && s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node)) : null;
        return step switch
        {
            RunSteps.MaintenanceOn => own is { Total: > 0 } && own.Maintenance > 0,
            RunSteps.MaintenanceOff => own is { Total: > 0 } && own.Maintenance > own.InMaintenance,
            _ => false,
        };
    }

    /// <summary>
    /// C8-8 - the S2D Health Service (https://learn.microsoft.com/en-us/windows-server/failover-clustering/health-service-overview:
    /// "enabled by default with Storage Spaces Direct"; the troubleshooting guide,
    /// https://learn.microsoft.com/en-us/troubleshoot/windows-server/high-availability/windows-server-failover-cluster-health-service:
    /// "Verify that the Health Service is online" and "no dependent resources ... are failing"). Windows keeps it in the
    /// core group of type ClusGroupTypeCoreSddc ("SDDC Group", real read on the lab: GroupType 123) with the resources
    /// "Health" (type Health Service), "SDDC Management" and the ClusterPerformanceHistory disk (type Physical Disk,
    /// https://learn.microsoft.com/en-us/windows-server/storage/storage-spaces/performance-history). Healthy: the group
    /// Online and every one of its resources Online - none Failed, Pending or Offline. No such group, or its resources not
    /// read, is not healthy (unknown is never healthy): the run stops. Decided by group type, resource type and state
    /// codes (Codes/MsClusterResourceGroup.cs, Codes/MsClusterResource.cs), never by names. Null: no S2D, or the roles
    /// were not read (parts_read stops then).
    /// </summary>
    public static RunCheck? HealthService(ClusterSnapshot s) =>
        HealthServiceProblems(s) is not { } state ? null
            : RunCheck.Of("health_service", Tx.Of("rule.health_service.label", "The S2D Health Service and its group are Online (the performance history disk too, where there is one)"),
                "MSCluster_ResourceGroup.GroupType 123, State; MSCluster_Resource.Type, State",
                state.Problems.Count > 0 ? Tx.Join("; ", state.Problems) : state.Value,
                Tx.Of("rule.health_service.expected", "the group and every resource in it Online"), state.Problems.Count == 0);

    /// <summary>What is wrong with the Health Service (empty: Online), with the value read; null: not to check</summary>
    public static (List<Tx> Problems, Tx Value)? HealthServiceProblems(ClusterSnapshot s)
    {
        if (s.S2d != true || !s.Roles.Ok)
            return null;
        var groups = s.Roles.Items!.Where(g => g.Type == MsClusterResourceGroup.GroupType.CoreSddc).ToList();
        var problems = new List<Tx>();
        if (groups.Count == 0)
            problems.Add(Tx.Of("rule.health_service.no_group", "no SDDC Group (the group of the Health Service) found"));
        foreach (var g in groups)
        {
            if (g.State != MsClusterResourceGroup.State.Online)
                problems.Add(Tx.Of("rule.health_service.group_state", "{group} {state}", ("group", g.Name), ("state", g.StateName)));
            if (g.Resources == null)
                problems.Add(Tx.Of("rule.health_service.resources_not_read", "{group}: its resources not read", ("group", g.Name)));
            else
            {
                if (!g.Resources.Any(r => string.Equals(r.Type, MsClusterResource.Type.HealthService, StringComparison.OrdinalIgnoreCase)))
                    problems.Add(Tx.Of("rule.health_service.no_resource", "{group}: no Health Service resource", ("group", g.Name)));
                problems.AddRange(g.Resources.Where(r => r.State != MsClusterResource.State.Online)
                    .Select(r => (Tx)$"{r.Name} ({r.Type ?? "-"}) {r.StateName}"));
            }
        }
        var read = groups.SelectMany(g => g.Resources ?? new()).ToList();
        var value = Tx.Of("rule.health_service.value", "{group} Online: {resources}", ("group", string.Join(", ", groups.Select(g => g.Name))),
            ("resources", string.Join(", ", read.Select(r => $"{r.Name} {r.StateName}"))));
        // Q2 (the user's decision, round 10): performance history switched off (Stop-ClusterPerformanceHistory removes its
        // volume - no disk resource in the group) is information while the group and the Health resource are Online
        if (groups.Count > 0 && groups.All(g => g.Resources != null) && !read.Any(r => string.Equals(r.Type, MsClusterResource.Type.PhysicalDisk, StringComparison.OrdinalIgnoreCase)))
            value = Tx.Of("rule.health_service.no_history", "{value} (performance history off: no ClusterPerformanceHistory disk - information only)", ("value", value));
        return (problems, value);
    }

    /// <summary>Q3 (the user's decision, round 10): the Health Service is not Online only because its group or resources
    /// are on their way Online - the group Pending (MSCluster_ResourceGroup.State 4), a resource Pending (128) or Online
    /// Pending (129) - while it moves with a drain or failback. The server then waits (as for C9-15's storage) and reads
    /// again up to the healthy wait's limit, then stops with the reason. Offline Pending (130), Failed, Offline, a missing
    /// group or Health resource, resources not read: no wait - stop.</summary>
    public static bool HealthServicePendingOnly(ClusterSnapshot s)
    {
        if (HealthServiceProblems(s) is not { Problems.Count: > 0 } || !s.Roles.Ok)
            return false;
        var groups = s.Roles.Items!.Where(g => g.Type == MsClusterResourceGroup.GroupType.CoreSddc).ToList();
        if (groups.Count == 0 || groups.Any(g => g.Resources == null)
            || groups.Any(g => !g.Resources!.Any(r => string.Equals(r.Type, MsClusterResource.Type.HealthService, StringComparison.OrdinalIgnoreCase))))
            return false;
        return groups.All(g => g.State is MsClusterResourceGroup.State.Online or MsClusterResourceGroup.State.Pending
                && g.Resources!.All(r => r.State is MsClusterResource.State.Online or MsClusterResource.State.Pending or MsClusterResource.State.OnlinePending));
    }

    /// <summary>
    /// Q1 (the user's decision, round 10) - the Health Service's faults on the cluster's storage subsystem
    /// (Codes/MsftStorageDiagnoseResult.cs): a fault of severity Critical/Error, Fatal or not documented stops the run; the
    /// others (Information, Warning, Minor, Major) are shown in the value, not blocking. The faults not read on S2D: unknown,
    /// the run stops. Decided by PerceivedSeverity's code, never by the fault's text. Null: no S2D.
    /// </summary>
    public static RunCheck? HealthFaults(ClusterSnapshot s)
    {
        if (s.S2d != true)
            return null;
        var label = Tx.Of("rule.health_faults.label", "No Health Service fault of severity Error/Critical on the cluster's storage");
        const string reads = "MSFT_StorageSubSystem.Diagnose (MSFT_StorageDiagnoseResult.PerceivedSeverity)";
        var expected = Tx.Of("rule.health_faults.expected", "none blocking (Warning and below shown only)");
        if (s.Faults is not { Ok: true } part)
            return RunCheck.Of("health_faults", label, reads,
                Tx.Of("rule.health_faults.not_read", "not read: {error}", ("error", s.Faults?.Error ?? "not reported (agent too old)")), expected, false);
        var faults = part.Items!;
        string Line(HealthFaultItem f) => $"{f.SeverityName}: {f.Name}" + (f.Description != null ? $" ({f.Description})" : "") + (f.Reason != null ? $" - {f.Reason}" : "");
        var blocking = faults.Where(f => f.Blocks).ToList();
        var shown = faults.Where(f => !f.Blocks).ToList();
        Tx value = faults.Count == 0 ? Tx.Of("rule.health_faults.none", "no fault")
            : blocking.Count > 0 ? Tx.Of("rule.health_faults.blocking", "{faults}", ("faults", string.Join("; ", faults.Take(5).Select(Line))))
            : Tx.Plural("rule.health_faults.shown", shown.Count, "{count} fault, not blocking: {faults}", "{count} faults, not blocking: {faults}",
                ("faults", string.Join("; ", shown.Take(5).Select(Line))));
        return RunCheck.Of("health_faults", label, reads, value, expected, blocking.Count == 0);
    }

    /// <summary>The Health Service's checks: its group and resources Online (C8-8), its faults (Q1)</summary>
    public static IEnumerable<RunCheck> HealthChecks(ClusterSnapshot s)
    {
        if (HealthService(s) is { } health)
            yield return health;
        if (HealthFaults(s) is { } faults)
            yield return faults;
    }

    /// <summary>The S2D health a step needs: virtual disks Healthy/OK, no unfinished storage job, no other scale unit in
    /// maintenance (and the node's own disks free / no disk in maintenance at all)</summary>
    private static void StorageHealthy(ClusterSnapshot s, string node, List<RunCheck> checks, bool ownDisksFree, bool allDisksFree = false)
    {
        checks.AddRange(HealthChecks(s));
        if (s.VirtualDisks?.Ok == true)
        {
            var vds = s.VirtualDisks.Items!;
            checks.Add(RunCheck.Of("virtual_disks", Tx.Of("rule.virtual_disks.label", "Every virtual disk is Healthy and OK"), "MSFT_VirtualDisk.HealthStatus, OperationalStatus",
                Tx.Of("rule.virtual_disks.value", "{count} of {total} Healthy/OK", ("count", vds.Count(ClusterRunPlanner.VirtualDiskOk)), ("total", vds.Count)),
                Tx.Of("rule.all", "all"), vds.All(ClusterRunPlanner.VirtualDiskOk)));
        }
        if (s.Jobs?.Ok == true)
            checks.Add(RunCheck.Of("storage_jobs", Tx.Of("rule.storage_jobs.label", "No storage job is unfinished"), "MSFT_StorageJob.JobState",
                s.Jobs.Items!.Count == 0 ? ClusterRunPlanner.None : string.Join(", ", s.Jobs.Items!.Select(j => $"{j.Name} {j.StateName}")),
                ClusterRunPlanner.None, s.Jobs.Items!.Count == 0));
        if (s.Disks?.Ok == true)
        {
            var groups = s.Disks.Items!;
            var others = groups.Where(g => !ClusterRunPlanner.Same(g.Name, node) && g.Maintenance > 0).ToList();
            checks.Add(RunCheck.Of("other_scale_units", Tx.Of("rule.other_scale_units.label", "No other scale unit is in storage maintenance"),
                "MSFT_PhysicalDisk.OperationalStatus per MSFT_StorageNode",
                others.Count == 0 ? ClusterRunPlanner.None : Tx.Join(", ", others.Select(g => Tx.Of("rule.other_scale_units.item", "{node}: {count} of {total}",
                    ("node", g.Name ?? (object)Tx.Of("value.node_unknown", "node unknown")), ("count", g.Maintenance), ("total", g.Total)))),
                ClusterRunPlanner.None, others.Count == 0));
            var own = groups.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node));
            if (ownDisksFree || allDisksFree)
                checks.Add(RunCheck.Of("target_disks", Tx.Of("rule.target_disks_free.label", "The disks of scale unit {node} are known, none in maintenance", ("node", node)),
                    "MSFT_PhysicalDisk per MSFT_StorageNode",
                    own == null ? Tx.Of("value.unknown", "unknown") : InMaintenance(own.Maintenance, own.Total), Tx.Of("rule.target_disks_free.expected", "0 of N, N > 0"),
                    own != null && own.Total > 0 && own.Maintenance == 0));
        }
    }

    /// <summary>C9-10 - looked up, not assumed (learn.microsoft.com .../storage/storage-spaces/maintain-servers): on Windows
    /// Server 2022 / Azure Stack HCI 21H2 and later, pausing and draining puts the node's disks into storage maintenance
    /// and resuming takes them out ("you can skip this step because the disks are automatically taken out of maintenance
    /// mode when the server is resumed"); on 2019/2016 the disks must be taken out before the resume. Build numbers from
    /// learn.microsoft.com/windows/release-health/windows-server-release-info: 2016 14393, 2019 17763, 2022 20348, 2025
    /// 26100. Lab 2026-12-20 (26100): Disable-StorageMaintenanceMode on the paused node exits 0, the disks stay In
    /// Maintenance Mode until the resume. An unknown build keeps the documented 2019 order.</summary>
    public const int WindowsEndsMaintenanceFromBuild = 20348;

    /// <summary>C9-11 (user 2026-12-20: only supported OS versions): the Windows Server releases a cluster run works on -
    /// those in Microsoft's support, each until its extended end date (learn.microsoft.com/lifecycle/products/windows-server-
    /// 2016, -2019, -2022, -2025: 1/13/2027, 1/10/2029, 10/15/2031, 11/15/2034). Any other build, an unknown one, or one past
    /// its date stops the run before the drain - never a guessed order. Builds: Microsoft's Windows Server release info.</summary>
    public sealed record WindowsServerRelease(int Build, string Name, DateOnly SupportEnds, bool EndsMaintenanceOnResume);

    public static readonly IReadOnlyList<WindowsServerRelease> SupportedReleases = new[]
    {
        new WindowsServerRelease(14393, "Windows Server 2016", new DateOnly(2027, 1, 13), false),
        new WindowsServerRelease(17763, "Windows Server 2019", new DateOnly(2029, 1, 10), false),
        new WindowsServerRelease(20348, "Windows Server 2022", new DateOnly(2031, 10, 15), true),
        new WindowsServerRelease(26100, "Windows Server 2025", new DateOnly(2034, 11, 15), true),
    };

    public static WindowsServerRelease? Release(int? build) => SupportedReleases.FirstOrDefault(x => x.Build == build);

    public static bool WindowsEndsMaintenance(ClusterSnapshot s) => Release(s.Local?.BuildNumber)?.EndsMaintenanceOnResume == true;

    /// <summary>C9-11: the node's Windows Server release is supported on the day of the read</summary>
    public static RunCheck OsSupported(NodeLocalReport? local)
    {
        var build = local?.BuildNumber;
        var day = DateTime.TryParse(local?.ReadAt, System.Globalization.CultureInfo.InvariantCulture,
            System.Globalization.DateTimeStyles.AdjustToUniversal | System.Globalization.DateTimeStyles.AssumeUniversal, out var at)
            ? DateOnly.FromDateTime(at) : DateOnly.FromDateTime(DateTime.UtcNow);
        var release = Release(build);
        Tx value = build == null ? Tx.Of("value.unknown", "unknown")
            : release == null ? Tx.Of("check.os_supported.other", "build {build}: not a supported Windows Server release", ("build", build.Value))
            : Tx.Of("check.os_supported.release", "{name} (build {build}), supported until {until}", ("name", release.Name), ("build", build.Value),
                ("until", release.SupportEnds.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture)));
        return RunCheck.Of("os_supported",
            Tx.Of("check.os_supported.label", "The node runs a Windows Server release in Microsoft's support (2016, 2019, 2022, 2025)"),
            Tx.Of("check.os_supported.reads", "registry CurrentBuildNumber; Microsoft's lifecycle dates"),
            value, Tx.Of("check.os_supported.expected", "a supported release, before its end of support"),
            release != null && day < release.SupportEnds);
    }

    public static Tx WindowsEndsMaintenanceTx(ClusterSnapshot s, string node) =>
        Tx.Of("rule.maintenance_off.windows", "Windows takes the disks of {node} out of maintenance on the resume (Windows Server 2022 and later, build {build}): nothing to run", ("node", node), ("build", s.Local!.BuildNumber!.Value));

    /// <summary>The step's command (what the agent runs, shown as is), null: nothing to do (reason in skip)</summary>
    public static string? Command(string step, ClusterSnapshot s, string node, out Tx? skip, IReadOnlyList<DrainedRole>? drained = null)
    {
        skip = null;
        var n = ClusterRunPlanner.Q(node);
        switch (step)
        {
            case RunSteps.Drain:
                return $"Suspend-ClusterNode -Name {n} -Drain -Wait -ErrorAction Stop | Out-Null";
            case RunSteps.MaintenanceOn:
            case RunSteps.MaintenanceOff:
                if (s.S2d != true)
                {
                    skip = Tx.Of("maintenance.no_s2d", "the cluster has no S2D");
                    return null;
                }
                if (step == RunSteps.MaintenanceOff && WindowsEndsMaintenance(s))
                {
                    skip = WindowsEndsMaintenanceTx(s, node);
                    return null;
                }
                var verb = step == RunSteps.MaintenanceOn ? "Enable" : "Disable";
                return $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {n} | {verb}-StorageMaintenanceMode -ErrorAction Stop";
            case RunSteps.Resume:
                return $"Resume-ClusterNode -Name {n} -Failback NoFailBack -ErrorAction Stop | Out-Null";
            case RunSteps.Failback:
                // the roles the drain moved, back one by one (what -Failback Immediate does, but only these and checked)
                var back = drained == null ? new() : ClusterRunPlanner.FailbackPlan(s, node, drained).Moves;
                if (back.Count == 0)
                {
                    skip = drained == null ? Tx.Of("rule.failback.unknown", "the roles the drain moved are not known")
                        : drained.Count == 0 ? Tx.Of("failback.why_none_drained", "no role was drained from the node")
                        : Tx.Of("rule.failback.all_there", "every drained role is on the node already");
                    return null;
                }
                return string.Join("\n", back.Select(m => m.Command + " -ErrorAction Stop | Out-Null"));
            case RunSteps.Rebalance:
                var moves = RebalanceMoves(s, node).Select(m => m.Command).ToList();
                if (moves.Count == 0)
                {
                    skip = Tx.Of("rule.rebalance.none", "every role is on its first preferred owner (or that owner is not Up)");
                    return null;
                }
                return string.Join("\n", moves);
            default:
                return null;   // restart and wait_healthy have no command; install is the server's
        }
    }

    /// <summary>Every role not on its first preferred owner whose first preferred owner is Up: the move to it</summary>
    public static List<(string Role, string Owner, string Command)> RebalanceMoves(ClusterSnapshot s, string node)
    {
        var moves = new List<(string, string, string)>();
        if (!s.Roles.Ok || !s.Nodes.Ok)
            return moves;
        foreach (var role in s.Roles.Items!.Where(g => !g.IsCore && g.PreferredOwners is { Count: > 0 }))
        {
            var first = role.PreferredOwners![0];
            if (ClusterRunPlanner.Same(role.OwnerNode, first))
                continue;
            if (s.Nodes.Items!.FirstOrDefault(x => ClusterRunPlanner.Same(x.Name, first))?.State != ClusterRunPlanner.NodeUp)
                continue;
            moves.Add((role.Name, first, ClusterRunPlanner.MoveCommand(role, first) + " -ErrorAction Stop | Out-Null"));
        }
        return moves;
    }

    /// <summary>The roles a step moved that are not Online (or as they were before the drain) where they are now: the move is not over,
    /// or it failed. With the state read; a role that is gone too</summary>
    private static List<Tx> NotOnline(ClusterSnapshot s, IReadOnlyList<DrainedRole> moved) => moved
        .Select(d => (d, now: s.Roles.Items!.FirstOrDefault(g => string.Equals(g.Name, d.Name, StringComparison.OrdinalIgnoreCase))))
        .Where(x => x.now == null || !ClusterRunPlanner.RoleStateOk(x.now.State, true, x.d.State))
        .Select(x => (Tx)$"{x.d.Name} {x.now?.StateName ?? "-"}").ToList();

    private static Tx WithNotOnline(Tx value, List<Tx> bad) => bad.Count == 0 ? value
        : Tx.Of("rule.done.roles_not_online", "{value}; not Online: {roles}", ("value", value), ("roles", Tx.Join(", ", bad)));

    /// <summary>Whether the step reached its end state (polled after the command), with the value read. moved: the roles the step
    /// moves, with their state before - each must be Online again, or as it was: a role that Failed on its new node is no end state</summary>
    public static (bool Done, Tx Value) Done(string step, ClusterSnapshot s, string node, IReadOnlyList<DrainedRole>? moved = null)
    {
        if (!s.Nodes.Ok)
            return (false, Tx.Of("rule.done.nodes_not_read", "nodes not read"));
        var target = s.Nodes.Items!.FirstOrDefault(n => ClusterRunPlanner.Same(n.Name, node));
        var owned = s.Roles.Ok ? s.Roles.Items!.Where(g => !g.IsCore && ClusterRunPlanner.Same(g.OwnerNode, node)).Select(g => g.Name).ToList() : null;
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node)) : null;
        switch (step)
        {
            case RunSteps.Drain:
                var drained = target?.State == ClusterRunPlanner.NodePaused && target.Drain == DrainCompleted && owned is { Count: 0 };
                var notOnline = s.Roles.Ok && moved != null ? NotOnline(s, moved) : new();
                return (drained && notOnline.Count == 0, WithNotOnline(Tx.Of("rule.done.drain", "{state}, drain {drain}, roles on it: {roles}",
                    ("state", target?.StateName ?? (object)Tx.Of("value.unknown", "unknown")), ("drain", target?.DrainName ?? "-"),
                    ("roles", owned == null ? ClusterRunPlanner.NotRead : owned.Count == 0 ? ClusterRunPlanner.None : string.Join(", ", owned))), notOnline));
            case RunSteps.MaintenanceOn:
                return (own != null && own.Total > 0 && own.InMaintenance == own.Total, own == null ? DisksNotRead : InMaintenance(own.InMaintenance, own.Total));
            case RunSteps.MaintenanceOff:
                return (own != null && own.Maintenance == 0, own == null ? DisksNotRead : InMaintenance(own.Maintenance, own.Total));
            case RunSteps.Resume:
                return (target?.State == ClusterRunPlanner.NodeUp, target?.StateName ?? Tx.Of("value.unknown", "unknown"));
            case RunSteps.WaitHealthy:
                var problems = NotHealthy(s, node);
                return (problems.Count == 0, problems.Count > 0 ? Tx.Join("; ", problems) : HealthyText(s));
            case RunSteps.Failback:
                if (!s.Roles.Ok || moved == null)
                    return (false, Tx.Of("value.roles_not_read", "roles not read"));
                var away = moved.Where(d => s.Roles.Items!.FirstOrDefault(g => string.Equals(g.Name, d.Name, StringComparison.OrdinalIgnoreCase)) is not { } g
                    || !ClusterRunPlanner.Same(g.OwnerNode, node)).Select(d => d.Name).ToList();
                var failed = away.Count == 0 ? NotOnline(s, moved) : new();
                return (target?.State == ClusterRunPlanner.NodeUp && away.Count == 0 && failed.Count == 0,
                    WithNotOnline(Tx.Of("rule.done.failback", "{state}; {roles}", ("state", target?.StateName ?? (object)Tx.Of("value.unknown", "unknown")),
                        ("roles", away.Count == 0
                            ? Tx.Plural("rule.done.failback_back", moved.Count, "the {count} drained role back on {node}", "all {count} drained roles back on {node}", ("node", node))
                            : Tx.Of("rule.done.failback_away", "not back yet: {roles}", ("roles", string.Join(", ", away))))), failed));
            case RunSteps.Rebalance:
                var left = RebalanceMoves(s, node).Select(m => Tx.Of("rule.done.rebalance_item", "{role} (to {node})", ("role", m.Role), ("node", m.Owner))).ToList();
                var broken = s.Roles.Ok && left.Count == 0 && moved != null ? NotOnline(s, moved) : new();
                return (s.Roles.Ok && left.Count == 0 && broken.Count == 0, !s.Roles.Ok ? Tx.Of("value.roles_not_read", "roles not read")
                    : left.Count == 0 ? WithNotOnline(Tx.Of("rule.done.rebalanced", "every role on its first preferred owner (where that owner is Up)"), broken)
                    : Tx.Of("rule.done.rebalance_left", "still to move: {roles}", ("roles", Tx.Join(", ", left))));
            default:
                return (true, "-");
        }
    }

    /// <summary>What an admin types when a run stopped at this step: to continue by hand, or to roll back. Never run by
    /// Octofleet; shown and copyable on the run page.</summary>
    public static (List<string> Continue, List<string> Rollback) Manual(string step, string node, bool? s2d, IReadOnlyList<DrainedRole>? drained = null)
    {
        var n = ClusterRunPlanner.Q(node);
        var check = new List<string>
        {
            $"Get-ClusterNode | Format-Table Name, State, DrainStatus",
            $"Get-ClusterGroup | Where-Object OwnerNode -eq {n} | Format-Table Name, State, OwnerNode",
        };
        if (s2d == true)
        {
            check.Add("Get-StorageJob | Format-Table Name, JobState, PercentComplete");
            check.Add("Get-VirtualDisk | Format-Table FriendlyName, HealthStatus, OperationalStatus");
            check.Add($"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {n} | Get-PhysicalDisk | Format-Table FriendlyName, HealthStatus, OperationalStatus");
        }
        var maintenanceOn = $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {n} | Enable-StorageMaintenanceMode";
        var maintenanceOff = $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {n} | Disable-StorageMaintenanceMode";
        var drain = $"Suspend-ClusterNode -Name {n} -Drain -Wait";
        var resumeNo = $"Resume-ClusterNode -Name {n} -Failback NoFailBack";
        var resumeNow = $"Resume-ClusterNode -Name {n} -Failback Immediate";
        // failback as the run does it: the roles the drain moved, each back to the node (known once the drain ran)
        var back = drained == null || drained.Count == 0
            ? new[] { "# move each role the drain moved back to the node:",
                      $"Move-ClusterVirtualMachineRole -Name '<vm>' -Node {n} -MigrationType Live", $"Move-ClusterGroup -Name '<role>' -Node {n}" }
            : drained.Select(d => d.Type == ClusterRunPlanner.VmGroupType
                ? $"Move-ClusterVirtualMachineRole -Name {ClusterRunPlanner.Q(d.Name)} -Node {n} -MigrationType Live"
                : $"Move-ClusterGroup -Name {ClusterRunPlanner.Q(d.Name)} -Node {n}").ToArray();
        var restart = $"Restart-Computer -ComputerName {n} -Force";
        var storage = s2d == true;
        List<string> L(params string?[] lines) => check.Concat(lines.Where(l => l != null).Select(l => l!)).ToList();
        return step switch
        {
            RunSteps.Precheck or RunSteps.Drain => (L(drain), L(resumeNow)),
            RunSteps.MaintenanceOn => (L(storage ? maintenanceOn : null), L(storage ? maintenanceOff : null, resumeNow)),
            RunSteps.Install => (L("# install the updates (Settings app, sconfig or your tool), then:", restart),
                L(storage ? maintenanceOff : null, resumeNow)),
            RunSteps.Restart => (L(restart), L(storage ? maintenanceOff : null, resumeNow)),
            RunSteps.MaintenanceOff => (L(storage ? maintenanceOff : null, resumeNo), L(storage ? maintenanceOff : null, resumeNow)),
            RunSteps.Resume => (L(resumeNo), L(resumeNow)),
            RunSteps.WaitHealthy => (L("# wait until no storage job runs and every virtual disk is Healthy, then:", resumeNow), L(resumeNow)),
            // the update check failed: the roles stay where they are; check the node by hand, then move them back
            RunSteps.UpdateCheck => (L(new[]
            {
                "# compare the build, the installed updates and a pending restart by hand:",
                "Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion' | Select-Object CurrentBuildNumber, UBR",
                "Get-HotFix | Sort-Object InstalledOn | Select-Object -Last 10 HotFixID, InstalledOn",
                "Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired'",
                "# when all is right, move the roles back:",
            }.Concat(back).ToArray()), L()),
            RunSteps.Failback => (L(back), L()),
            RunSteps.Rebalance => (L("# move each role to its first preferred owner:",
                "Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<first preferred owner>' -MigrationType Live",
                "Move-ClusterGroup -Name '<role>' -Node '<first preferred owner>'"), L()),
            _ => (L(), L()),
        };
    }
}
