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

    public const int DrainCompleted = 2;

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
        if (s.S2d == true && step != RunSteps.Restart)
            parts.AddRange(new[] { ("virtualDisks", s.VirtualDisks?.Ok == true), ("disks", s.Disks?.Ok == true), ("jobs", s.Jobs?.Ok == true) });
        if (s.S2d == true && step == RunSteps.Restart)
            parts.Add(("disks", s.Disks?.Ok == true));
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
                checks.Add(State(Tx.Of("rule.state.up_no_drain", "Up, no drain in progress"), target.State == ClusterRunPlanner.NodeUp && target.Drain != 1));
                if (s.S2d == true)
                    StorageHealthy(s, node, checks, ownDisksFree: true);
                break;
            case RunSteps.MaintenanceOn:
                checks.Add(State(Tx.Of("rule.state.paused_drained", "Paused, drain completed"), target.State == ClusterRunPlanner.NodePaused && target.Drain == DrainCompleted));
                checks.Add(NoRoles());
                if (s.S2d == true)
                    StorageHealthy(s, node, checks, ownDisksFree: true);
                break;
            case RunSteps.Restart:
                checks.Add(State(Tx.Of("rule.state.paused", "Paused"), target.State == ClusterRunPlanner.NodePaused));
                checks.Add(NoRoles());
                if (s.S2d == true)
                    checks.Add(OwnDisks(Tx.Of("rule.disks.all_in", "all In Maintenance Mode"), d => d.InMaintenance == d.Total));
                break;
            case RunSteps.MaintenanceOff:
                checks.Add(State(Tx.Of("rule.state.paused_back", "Paused (back after the restart)"), target.State == ClusterRunPlanner.NodePaused));
                break;
            case RunSteps.Resume:
                checks.Add(State(Tx.Of("rule.state.paused", "Paused"), target.State == ClusterRunPlanner.NodePaused));
                if (s.S2d == true)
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

    private static readonly Tx DisksNotRead = Tx.Of("rule.done.disks_not_read", "disks not read");

    /// <summary>"3 of 6 In Maintenance Mode"</summary>
    public static Tx InMaintenance(int count, int total) =>
        Tx.Of("rule.in_maintenance", "{count} of {total} In Maintenance Mode", ("count", count), ("total", total));

    /// <summary>The S2D health a step needs: virtual disks Healthy/OK, no unfinished storage job, no other scale unit in
    /// maintenance (and the node's own disks free / no disk in maintenance at all)</summary>
    private static void StorageHealthy(ClusterSnapshot s, string node, List<RunCheck> checks, bool ownDisksFree, bool allDisksFree = false)
    {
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
            moves.Add((role.Name, first, role.Type == ClusterRunPlanner.VmGroupType
                ? $"Move-ClusterVirtualMachineRole -Name {ClusterRunPlanner.Q(role.Name)} -Node {ClusterRunPlanner.Q(first)} -MigrationType Live -ErrorAction Stop | Out-Null"
                : $"Move-ClusterGroup -Name {ClusterRunPlanner.Q(role.Name)} -Node {ClusterRunPlanner.Q(first)} -ErrorAction Stop | Out-Null"));
        }
        return moves;
    }

    /// <summary>Whether the step reached its end state (polled after the command), with the value read</summary>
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
                return (drained, Tx.Of("rule.done.drain", "{state}, drain {drain}, roles on it: {roles}",
                    ("state", target?.StateName ?? (object)Tx.Of("value.unknown", "unknown")), ("drain", target?.DrainName ?? "-"),
                    ("roles", owned == null ? ClusterRunPlanner.NotRead : owned.Count == 0 ? ClusterRunPlanner.None : string.Join(", ", owned))));
            case RunSteps.MaintenanceOn:
                return (own != null && own.Total > 0 && own.InMaintenance == own.Total, own == null ? DisksNotRead : InMaintenance(own.InMaintenance, own.Total));
            case RunSteps.MaintenanceOff:
                return (own != null && own.Maintenance == 0, own == null ? DisksNotRead : InMaintenance(own.Maintenance, own.Total));
            case RunSteps.Resume:
                return (target?.State == ClusterRunPlanner.NodeUp, target?.StateName ?? Tx.Of("value.unknown", "unknown"));
            case RunSteps.WaitHealthy:
                var problems = new List<Tx>();
                problems.AddRange(s.Nodes.Items!.Where(n => n.State != ClusterRunPlanner.NodeUp).Select(n => (Tx)$"{n.Name} {n.StateName}"));
                if (s.S2d == true)
                {
                    if (s.Jobs?.Ok != true || s.VirtualDisks?.Ok != true || s.Disks?.Ok != true)
                        problems.Add(Tx.Of("rule.done.storage_not_read", "storage not read"));
                    else
                    {
                        if (s.Jobs.Items!.Count > 0)
                            problems.Add(Tx.Plural("rule.done.jobs", s.Jobs.Items!.Count, "{count} storage job: {jobs}", "{count} storage jobs: {jobs}",
                                ("jobs", string.Join(", ", s.Jobs.Items!.Select(j => $"{j.Name} {j.Percent?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?"}%")))));
                        var bad = s.VirtualDisks.Items!.Where(v => !ClusterRunPlanner.VirtualDiskOk(v)).Select(v => $"{v.Name} {v.HealthName}").ToList();
                        if (bad.Count > 0)
                            problems.Add(Tx.Of("rule.done.virtual_disks", "virtual disks {disks}", ("disks", string.Join(", ", bad))));
                        var maintenance = s.Disks.Items!.Sum(g => g.Maintenance);
                        if (maintenance > 0)
                            problems.Add(Tx.Plural("rule.done.disks_in_maintenance", maintenance, "{count} disk in maintenance", "{count} disks in maintenance"));
                    }
                }
                return (problems.Count == 0, problems.Count > 0 ? Tx.Join("; ", problems)
                    : s.S2d == true ? Tx.Of("rule.done.healthy_s2d", "every node Up, no storage job, every virtual disk Healthy, no disk in maintenance")
                    : Tx.Of("rule.done.healthy", "every node Up"));
            case RunSteps.Failback:
                if (!s.Roles.Ok || moved == null)
                    return (false, Tx.Of("value.roles_not_read", "roles not read"));
                var away = moved.Where(d => s.Roles.Items!.FirstOrDefault(g => string.Equals(g.Name, d.Name, StringComparison.OrdinalIgnoreCase)) is not { } g
                    || !ClusterRunPlanner.Same(g.OwnerNode, node)).Select(d => d.Name).ToList();
                return (target?.State == ClusterRunPlanner.NodeUp && away.Count == 0,
                    Tx.Of("rule.done.failback", "{state}; {roles}", ("state", target?.StateName ?? (object)Tx.Of("value.unknown", "unknown")),
                        ("roles", away.Count == 0
                            ? Tx.Plural("rule.done.failback_back", moved.Count, "the {count} drained role back on {node}", "all {count} drained roles back on {node}", ("node", node))
                            : Tx.Of("rule.done.failback_away", "not back yet: {roles}", ("roles", string.Join(", ", away))))));
            case RunSteps.Rebalance:
                var left = RebalanceMoves(s, node).Select(m => Tx.Of("rule.done.rebalance_item", "{role} (to {node})", ("role", m.Role), ("node", m.Owner))).ToList();
                return (left.Count == 0, left.Count == 0 ? Tx.Of("rule.done.rebalanced", "every role on its first preferred owner (where that owner is Up)")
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
