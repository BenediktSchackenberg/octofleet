namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// What a cluster-aware run would do on one node, step by step, from a snapshot of the cluster (ClusterSnapshot) - pure:
/// no WMI, no PowerShell, no state change; tested off Windows with fake clusters (OctofleetAgent.ClusterRun.Tests).
///
/// The checks are generalised from a careful manual S2D patch procedure (and Windows Cluster-Aware Updating's own,
/// Invoke-CauScan being the closest thing to this pretend run):
/// before: every node Up, no Cluster-Aware Updating role (two engines must never run), with S2D every virtual disk
/// Healthy/OK, the pool and its disks Healthy, no storage job unfinished, no other scale unit in maintenance, the target's
/// disks not (partly) in maintenance; a node that is already paused or in maintenance is reported, never touched.
/// Then: drain (which role would move where, by its preferred owners), storage maintenance on the node's scale unit
/// (S2D), install, restart, maintenance off, resume without failback, wait for the repair, failback, and roles back to
/// their first preferred owner. Non-S2D clusters skip the storage steps but keep the role affinity steps.
/// </summary>
public static class ClusterRunPlanner
{
    public const int NodeUp = 0, NodeDown = 1, NodePaused = 2;
    public const int VmGroupType = 111;
    /// <summary>CLUSGROUP_TYPE ClusGroupTypeClusterUpdateAgent: the Cluster-Aware Updating clustered role</summary>
    public const int CauGroupType = 117;
    public const string CauResourceType = "ClusterAwareUpdatingResource";

    public static NodeRunReport Evaluate(ClusterSnapshot snapshot, PretendRequest request, string localName)
    {
        var report = new NodeRunReport
        {
            RunId = request.RunId,
            Node = request.Node,
            Cluster = snapshot.Name,
            ClusterId = snapshot.Id,
            S2d = snapshot.S2d,
        };
        var steps = new List<RunStepReport>
        {
            Precheck(snapshot, request, localName),
            Drain(snapshot, request.Node),
            MaintenanceOn(snapshot, request),
            Install(request.Node, request.Updates),
            Restart(snapshot, request.Node),
            MaintenanceOff(snapshot, request.Node),
            Resume(request.Node),
            WaitHealthy(snapshot, request),
            Failback(snapshot, request.Node),
            Rebalance(snapshot, request.Node, request.Last),
        };
        foreach (var listed in steps)
        {
            var step = Bounded(listed);
            if (report.StopStep != null)
            {
                report.Steps.Add(step with
                {
                    Decision = RunDecisions.NotReached,
                    Reason = $"not reached: the run would stop at {report.StopStep}",
                });
                continue;
            }
            report.Steps.Add(step);
            if (step.Decision == RunDecisions.WouldStop)
            {
                report.StopStep = step.Step;
                report.StopReason = step.Reason;
            }
        }
        return report;
    }

    // --- the steps ---

    public static RunStepReport Precheck(ClusterSnapshot s, PretendRequest r, string localName)
    {
        var checks = new List<RunCheck>();
        var node = r.Node;
        checks.Add(new RunCheck("local_node", "The job runs on the node it is for", "the computer name of this machine",
            localName, node, Same(localName, node)));
        if (r.ClusterId != null)
            checks.Add(new RunCheck("cluster_id", "The node is in the cluster of the run", "MSCluster_Cluster.Id (registry ClusterInstanceID)",
                s.Id ?? "-", r.ClusterId, SameId(s.Id, r.ClusterId)));
        var needed = new List<(string Name, bool Ok, string? Error)> { ("nodes", s.Nodes.Ok, s.Nodes.Error), ("roles", s.Roles.Ok, s.Roles.Error) };
        if (s.S2d == true)
        {
            needed.Add(("virtualDisks", s.VirtualDisks?.Ok == true, s.VirtualDisks?.Error ?? "not read"));
            needed.Add(("pools", s.Pools?.Ok == true, s.Pools?.Error ?? "not read"));
            needed.Add(("disks", s.Disks?.Ok == true, s.Disks?.Error ?? "not read"));
            needed.Add(("jobs", s.Jobs?.Ok == true, s.Jobs?.Error ?? "not read"));
        }
        var unread = needed.Where(p => !p.Ok).Select(p => $"{p.Name}: {p.Error}").ToList();
        checks.Add(new RunCheck("parts_read", "Everything the checks need was read", "root/MSCluster and (S2D) root/Microsoft/Windows/Storage",
            unread.Count == 0 ? string.Join(", ", needed.Select(p => p.Name)) + " read" : "not read - " + string.Join("; ", unread),
            "all read (unknown is never healthy)", unread.Count == 0));
        if (s.S2d is null)
            checks.Add(new RunCheck("s2d_known", "Whether S2D is enabled is known", "MSCluster_Cluster.S2DEnabled", "unknown", "0 or 1", false));

        if (s.Nodes.Ok)
        {
            var nodes = s.Nodes.Items!;
            var target = Find(nodes, node);
            checks.Add(new RunCheck("target_in_cluster", "The node is a node of this cluster", "MSCluster_Node.Name",
                string.Join(", ", nodes.Select(n => n.Name)), node, target != null));
            checks.Add(new RunCheck("nodes_up", "Every node is Up (no other node paused, down or joining)", "MSCluster_Node.State",
                string.Join(", ", nodes.Select(n => $"{n.Name} {n.StateName}")), "every node Up", nodes.All(n => n.State == NodeUp)));
            if (target != null)
                checks.Add(new RunCheck("target_not_paused", "The node is not paused or draining (a paused node is reported, not touched)",
                    "MSCluster_Node.State, NodeDrainStatus",
                    $"{target.StateName}, drain {target.DrainName ?? "-"}", "Up, drain not in progress",
                    target.State == NodeUp && target.Drain != 1));
        }

        if (s.Roles.Ok)
        {
            var cau = s.Roles.Items!.Where(IsCau).Select(g => g.Name).ToList();
            var resourcesKnown = s.Roles.Items!.All(g => g.Resources != null);
            checks.Add(new RunCheck("cau", "Windows Cluster-Aware Updating is not configured (two engines must never run)",
                "MSCluster_ResourceGroup.GroupType 117, MSCluster_Resource.Type ClusterAwareUpdatingResource",
                cau.Count > 0 ? "CAU role: " + string.Join(", ", cau)
                    : resourcesKnown ? "no CAU role" : "no CAU role (group types read; resource types not read)",
                "no CAU role", cau.Count == 0));
            var offline = s.Roles.Items!.Where(g => !g.IsCore && g.State is not 0).Select(g => $"{g.Name} {g.StateName}").ToList();
            checks.Add(new RunCheck("roles_online", "Roles not online (information)", "MSCluster_ResourceGroup.State",
                offline.Count == 0 ? "all online" : string.Join(", ", offline), "-", null));
        }

        if (s.S2d == true)
            StorageChecks(s, node, checks);
        else if (s.S2d == false)
            checks.Add(new RunCheck("storage", "Storage checks", "MSCluster_Cluster.S2DEnabled", "0 (no S2D)",
                "skipped without S2D", null));
        LocalChecks(s, checks);
        return CheckStep(RunSteps.Precheck, $"would check the cluster before touching {node}", checks);
    }

    /// <summary>A step made of checks only: its line says how many passed, or which failed (with value and expectation)</summary>
    public static RunStepReport CheckStep(string step, string what, List<RunCheck> checks)
    {
        var verdicts = checks.Where(c => c.Ok != null).ToList();
        var failed = verdicts.Where(c => c.Ok == false).ToList();
        var line = failed.Count == 0
            ? $"{what}: {verdicts.Count} checks ok"
            : $"{what}: {failed.Count} of {verdicts.Count} checks failed - " + string.Join("; ", failed.Select(f => $"{f.Label}: {f.Value} (expected {f.Expected})"));
        return new RunStepReport(step, line, null, checks, failed.Count == 0 ? RunDecisions.WouldDo : RunDecisions.WouldStop,
            failed.Count == 0 ? "every check passed" : $"{failed[0].Label}: {failed[0].Value} (expected {failed[0].Expected})");
    }

    /// <summary>This node's own values: PowerShell runs the run's commands in full language mode, and the VMs and memory
    /// were read (the server checks with them that the other nodes can take the VMs). Unknown is never fine.</summary>
    public static void LocalChecks(ClusterSnapshot s, List<RunCheck> checks)
    {
        var local = s.Local;
        var policy = local?.Policy;
        checks.Add(new RunCheck("powershell_language", "PowerShell runs the run's commands in full language mode",
            "registry __PSLockdownPolicy, AppLocker SrpV2\\Script EnforcementMode, Win32_DeviceGuard user-mode enforcement",
            policy == null ? "not read" : policy.Reason, "no lockdown (constrained language mode refuses the run)", policy?.Locked == false));
        var vms = local?.Vms;
        checks.Add(new RunCheck("node_memory", "This node's VMs and memory were read (for the capacity check)",
            "Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem",
            local == null ? "not read"
                : vms == null ? $"VMs not read: {local.VmsError}"
                : local.FreeMb == null ? $"memory not read: {local.MemoryError}"
                : $"{vms.Count} VM(s), {vms.Count(v => v.Running)} running, needing {vms.Sum(v => v.NeededMb ?? 0) / 1024.0:0.#} GB; {local.FreeMb / 1024.0:0.#} of {local.TotalMb / 1024.0:0.#} GB free",
            "read", local?.FreeMb != null && vms != null && vms.All(v => v.NeededMb != null)));
    }

    private static void StorageChecks(ClusterSnapshot s, string node, List<RunCheck> checks)
    {
        if (s.VirtualDisks?.Ok == true)
        {
            var vds = s.VirtualDisks.Items!;
            checks.Add(new RunCheck("virtual_disks", "Every virtual disk is Healthy and OK", "MSFT_VirtualDisk.HealthStatus, OperationalStatus",
                vds.Count == 0 ? "no virtual disk" : string.Join(", ", vds.Select(v => $"{v.Name} {v.HealthName}/{string.Join("+", v.OperationalStatus)}")),
                "Healthy/OK", vds.All(VirtualDiskOk)));
        }
        if (s.Pools?.Ok == true)
        {
            var pools = s.Pools.Items!;
            checks.Add(new RunCheck("pool", "The storage pool is Healthy", "MSFT_StoragePool.HealthStatus (not primordial)",
                pools.Count == 0 ? "no pool" : string.Join(", ", pools.Select(p => $"{p.Name} {p.HealthName}")), "Healthy",
                pools.Count > 0 && pools.All(p => p.Health == 0)));
        }
        if (s.Jobs?.Ok == true)
        {
            var jobs = s.Jobs.Items!;
            checks.Add(new RunCheck("storage_jobs", "No storage job is unfinished", "MSFT_StorageJob.JobState (not Completed)",
                jobs.Count == 0 ? "none" : string.Join(", ", jobs.Select(j => $"{j.Name} {j.StateName}{(j.Percent is { } p ? $" {p}%" : "")}")),
                "none", jobs.Count == 0));
        }
        if (s.Disks?.Ok == true)
        {
            var groups = s.Disks.Items!;
            var notHealthy = groups.Sum(g => g.Warning + g.Unhealthy + g.UnknownHealth);
            var notOk = groups.Sum(g => g.Disks.Count(d => !d.Ok && !d.Maintenance));
            checks.Add(new RunCheck("pool_disks", "Every pool disk is Healthy and OK", "MSFT_PhysicalDisk.HealthStatus, OperationalStatus (codes, in the pool)",
                $"{groups.Sum(g => g.Total)} disks, {notHealthy} not Healthy, {notOk} not OK", "0 not Healthy, 0 not OK", notHealthy == 0 && notOk == 0));
            var others = groups.Where(g => !Same(g.Name, node) && g.Maintenance > 0).ToList();
            checks.Add(new RunCheck("other_scale_units", "No other scale unit (node) is in storage maintenance",
                "MSFT_PhysicalDisk.OperationalStatus In Maintenance Mode, per MSFT_StorageNode",
                others.Count == 0 ? "none" : string.Join(", ", others.Select(g => $"{g.Name ?? "node unknown"}: {g.Maintenance} of {g.Total}")),
                "none", others.Count == 0));
            var own = groups.FirstOrDefault(g => Same(g.Name, node));
            var unknown = groups.FirstOrDefault(g => g.Name == null);
            var value = own == null ? $"the node's pool disks were not found{(unknown != null ? $" ({unknown.Total} disks of no known node)" : "")}"
                : $"{own.Maintenance} of {own.Total} in maintenance";
            var reason = own == null ? null
                : own.Total == 0 ? "no disk"
                : own.Maintenance == own.Total ? "already in maintenance (reported, not touched)"
                : own.Maintenance > 0 ? "partly in maintenance: stop" : null;
            checks.Add(new RunCheck("target_scale_unit", "The node's own disks are known and none is in maintenance",
                "MSFT_PhysicalDisk per MSFT_StorageNode (MSFT_StorageNodeToPhysicalDisk)",
                reason == null ? value : $"{value} - {reason}", "0 of N in maintenance, N > 0", own != null && own.Total > 0 && own.Maintenance == 0));
        }
    }

    public static RunStepReport Drain(ClusterSnapshot s, string node)
    {
        var checks = new List<RunCheck>();
        var details = new List<string>();
        var owned = s.Roles.Ok ? s.Roles.Items!.Where(g => Same(g.OwnerNode, node)).ToList() : new();
        var others = s.Nodes.Ok ? s.Nodes.Items!.Where(n => !Same(n.Name, node) && n.State == NodeUp).Select(n => n.Name).ToList() : new();
        checks.Add(new RunCheck("roles_on_node", "Roles the node owns now", "MSCluster_ResourceGroup.OwnerNode",
            owned.Count == 0 ? "none" : string.Join(", ", owned.Select(g => $"{g.Name} ({g.TypeName})")), "-", null));
        checks.Add(new RunCheck("drain_destination", "Another node is Up to take the roles", "MSCluster_Node.State",
            others.Count == 0 ? "none" : string.Join(", ", others), "at least one", others.Count > 0));
        checks.Add(new RunCheck("after_drain", $"After the drain: no role is owned by {node}", "MSCluster_ResourceGroup.OwnerNode",
            "checked after the drain", $"no role on {node}", null));
        var vms = s.Local?.Vms ?? new List<VmItem>();
        var moves = owned.Select(role =>
        {
            var vm = role.Type == VmGroupType ? vms.FirstOrDefault(v => string.Equals(v.Name, role.Name, StringComparison.OrdinalIgnoreCase)) : null;
            var memory = vm == null ? "" : vm.NeededMb is { } mb ? $", {mb / 1024.0:0.#} GB{(vm.Estimated ? " (startup memory)" : "")}" : ", memory unknown";
            return $"{role.Name}{memory} -> {Destination(s, role, node)}";
        }).ToList();
        foreach (var (role, move) in owned.Zip(moves))
            details.Add($"{Kind(role)} {move}");
        // a CSV owned by the node: its ownership moves too (the cluster picks the new owner)
        var csvs = s.Csvs?.Ok == true ? s.Csvs.Items!.Where(c => Same(c.OwnerNode, node)).ToList() : new();
        var csvTo = others.Count == 0 ? "no node" : others.Count == 1 ? others[0] : $"the cluster picks between {string.Join(" and ", others)}";
        foreach (var csv in csvs)
            details.Add($"CSV {csv.Resource ?? csv.Name} (owned by {node}): its ownership moves -> {csvTo}");
        checks.Add(new RunCheck("csv_owner", $"CSVs owned by {node} (their ownership moves with the drain)", "MSCluster_ClusterSharedVolume -> its resource's OwnerNode",
            s.Csvs == null ? "not read" : !s.Csvs.Ok ? $"not read: {s.Csvs.Error}" : csvs.Count == 0 ? "none"
                : string.Join(", ", csvs.Select(c => c.Resource ?? c.Name)), "-", null));
        var ok = others.Count > 0;
        var line = owned.Count == 0 ? $"would drain {node} (pause it): it owns no roles"
            : $"would drain {node}: {string.Join("; ", moves.Take(MaxListed))}" + (moves.Count > MaxListed ? $"; and {moves.Count - MaxListed} more" : "");
        if (csvs.Count > 0)
            line += $"; CSV ownership {string.Join(", ", csvs.Select(c => c.Resource ?? c.Name))} -> {csvTo}";
        return new RunStepReport(RunSteps.Drain, line,
            $"Suspend-ClusterNode -Name {Q(node)} -Drain -Wait", checks,
            ok ? RunDecisions.WouldDo : RunDecisions.WouldStop,
            ok ? "the node would be paused and its roles moved" : "no other node is Up to take the roles", details);
    }

    /// <summary>Where a role would go when its node is drained: its next preferred owner that is Up, else the cluster picks
    /// one of the nodes that are Up</summary>
    public static string Destination(ClusterSnapshot s, ClusterRoleItem role, string node)
    {
        var nodes = s.Nodes.Ok ? s.Nodes.Items! : new List<ClusterNodeItem>();
        var preferred = role.PreferredOwners ?? new List<string>();
        var next = preferred.Where(p => !Same(p, node)).FirstOrDefault(p => Find(nodes, p)?.State == NodeUp);
        var owners = preferred.Count > 0 ? $"preferred owners: {string.Join(", ", preferred)}" : "no preferred owners";
        if (role.PreferredOwners == null)
            owners = "preferred owners unknown";
        if (next != null)
            return $"{next} ({owners})";
        var up = nodes.Where(n => !Same(n.Name, node) && n.State == NodeUp).Select(n => n.Name).ToList();
        return up.Count switch
        {
            0 => $"no node ({owners}; no other node is Up)",
            1 => $"{up[0]} ({owners}; the only other node Up)",
            _ => $"the cluster picks between {string.Join(" and ", up)} ({owners})",
        };
    }

    public static RunStepReport MaintenanceOn(ClusterSnapshot s, PretendRequest r)
    {
        var node = r.Node;
        if (s.S2d != true)
            return new RunStepReport(RunSteps.MaintenanceOn, "no storage maintenance", null, new(), RunDecisions.Skip,
                s.S2d == false ? "the cluster has no S2D" : "S2D state unknown");
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => Same(g.Name, node)) : null;
        var checks = new List<RunCheck>
        {
            new("scale_unit_disks", $"The disks of scale unit {node}", "MSFT_PhysicalDisk per MSFT_StorageNode",
                own == null ? "unknown" : $"{own.Total} disks", "at least one", own is { Total: > 0 }),
            new("maintenance_wait", $"After enabling: all {own?.Total.ToString() ?? "?"} disks In Maintenance Mode within {r.MaintenanceWaitSeconds} s",
                "MSFT_PhysicalDisk.OperationalStatus", "checked after enabling", "all in maintenance; else stop", null),
        };
        var ok = own is { Total: > 0 };
        return new RunStepReport(RunSteps.MaintenanceOn,
            $"would enable storage maintenance on scale unit {node}: {own?.Total.ToString() ?? "unknown number of"} disks, then wait up to {r.MaintenanceWaitSeconds} s until all are In Maintenance Mode",
            $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {Q(node)} | Enable-StorageMaintenanceMode",
            checks, ok ? RunDecisions.WouldDo : RunDecisions.WouldStop, ok ? "the node's disks are known" : "the node's pool disks are unknown");
    }

    /// <summary>The updates the server would hand the node: approved and pending on it, by KB ID; none: nothing to install</summary>
    public static RunStepReport Install(string node, List<string>? updates)
    {
        if (updates == null)
            return new(RunSteps.Install, $"would install the approved updates pending on {node} (the server sent no list)",
                null, new(), RunDecisions.WouldDo, "updates are handed out by the server");
        if (updates.Count == 0)
            return new(RunSteps.Install, $"would install no update on {node}: none (no approved update is pending on it)",
                null, new(), RunDecisions.Skip, "none: no approved update is pending on the node");
        return new(RunSteps.Install, $"would install {updates.Count} approved update(s) on {node}: {string.Join(", ", updates.Take(20))}{(updates.Count > 20 ? $" and {updates.Count - 20} more" : "")} (the installation itself never restarts)",
            null, new(), RunDecisions.WouldDo, "approved and pending on the node", updates.Take(MaxListed).ToList());
    }

    public static RunStepReport Restart(ClusterSnapshot s, string node) =>
        new(RunSteps.Restart, $"would restart {node} - only inside a cluster run; the restart guard refuses every other restart",
            null, new()
            {
                new("restart_preconditions", "Checked again on the node right before the restart",
                    "MSCluster_Node.State, MSCluster_ResourceGroup.OwnerNode" + (s.S2d == true ? ", MSFT_PhysicalDisk.OperationalStatus" : ""),
                    "checked before the restart",
                    s.S2d == true ? $"{node} paused, owns no role, all its disks In Maintenance Mode" : $"{node} paused, owns no role", null),
            }, RunDecisions.WouldDo, "the node would restart once");

    public static RunStepReport MaintenanceOff(ClusterSnapshot s, string node) =>
        s.S2d != true
            ? new(RunSteps.MaintenanceOff, "no storage maintenance", null, new(), RunDecisions.Skip,
                s.S2d == false ? "the cluster has no S2D" : "S2D state unknown")
            : new(RunSteps.MaintenanceOff, $"would disable storage maintenance on scale unit {node}",
                $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {Q(node)} | Disable-StorageMaintenanceMode",
                new(), RunDecisions.WouldDo, "after the node is back");

    public static RunStepReport Resume(string node) =>
        new(RunSteps.Resume, $"would resume {node} without failback", $"Resume-ClusterNode -Name {Q(node)} -Failback NoFailBack",
            new(), RunDecisions.WouldDo, "the roles stay where they are until the cluster is healthy again");

    public static RunStepReport WaitHealthy(ClusterSnapshot s, PretendRequest r)
    {
        var checks = new List<RunCheck>();
        if (s.Nodes.Ok)
            checks.Add(new("now_nodes_up", "All nodes Up (value now)", "MSCluster_Node.State",
                string.Join(", ", s.Nodes.Items!.Select(n => $"{n.Name} {n.StateName}")), "every node Up", s.Nodes.Items!.All(n => n.State == NodeUp)));
        if (s.S2d == true)
        {
            if (s.Jobs?.Ok == true)
                checks.Add(new("now_storage_jobs", "No storage job (value now)", "MSFT_StorageJob", s.Jobs.Items!.Count == 0 ? "none"
                    : string.Join(", ", s.Jobs.Items!.Select(j => $"{j.Name} {j.StateName}")), "none", s.Jobs.Items!.Count == 0));
            if (s.VirtualDisks?.Ok == true)
                checks.Add(new("now_virtual_disks", "All virtual disks Healthy (value now)", "MSFT_VirtualDisk.HealthStatus, OperationalStatus",
                    $"{s.VirtualDisks.Items!.Count(VirtualDiskOk)} of {s.VirtualDisks.Items!.Count} Healthy/OK", "all", s.VirtualDisks.Items!.All(VirtualDiskOk)));
            if (s.Disks?.Ok == true)
                checks.Add(new("now_disks_maintenance", "No disk in maintenance (value now)", "MSFT_PhysicalDisk.OperationalStatus",
                    $"{s.Disks.Items!.Sum(g => g.Maintenance)} in maintenance", "0", s.Disks.Items!.Sum(g => g.Maintenance) == 0));
        }
        var what = s.S2d == true
            ? "every node Up, the storage repair finished (no storage job), every virtual disk Healthy/OK, no disk in maintenance"
            : "every node Up (no storage: the cluster has no S2D)";
        return new RunStepReport(RunSteps.WaitHealthy, $"would wait until the cluster is healthy (up to {r.HealthWaitMinutes} min): {what}", null, checks,
            RunDecisions.WouldDo, "a real run checks these again and again with a pause between, and stops when the time is up");
    }

    /// <summary>Every role the drain would move off the node goes back to it - core groups included (what
    /// Resume-ClusterNode -Failback Immediate does); a role that was not on the node is never moved. A role that cannot go
    /// back stops the run: failed, or the node not a possible owner of all its resources (unknown counts as not).</summary>
    public static RunStepReport Failback(ClusterSnapshot s, string node)
    {
        var owned = s.Roles.Ok ? s.Roles.Items!.Where(g => Same(g.OwnerNode, node)).ToList() : new();
        // in the plan the state before the drain is the state now: a role offline now goes back offline (not a stop)
        var checks = FailbackChecks(s, owned, node, owned.ToDictionary(g => g.Name, g => g.State, StringComparer.OrdinalIgnoreCase));
        var details = owned.Select(g => $"{Kind(g)} {g.Name} would move back to {node}").ToList();
        var failed = checks.FirstOrDefault(c => c.Ok == false);
        return new RunStepReport(RunSteps.Failback,
            owned.Count == 0 ? $"no role to move back to {node} (it owns none now)"
                : $"would move back to {node} every role the drain moved: {string.Join(", ", owned.Select(g => g.Name))}",
            owned.Count == 0 ? null : string.Join("\n", owned.Select(g => MoveCommand(g, node))), checks,
            !s.Roles.Ok || failed != null ? RunDecisions.WouldStop : owned.Count == 0 ? RunDecisions.Skip : RunDecisions.WouldDo,
            !s.Roles.Ok ? "the roles were not read" : failed != null ? $"{failed.Label}: {failed.Value} (expected {failed.Expected})"
                : owned.Count == 0 ? "the node owns no role now" : "each role goes back to the node it was drained from", details);
    }

    /// <summary>Per role that goes back: not Failed, Online unless it was not Online before the drain (stateBefore), and the
    /// node a possible owner of all its resources</summary>
    public static List<RunCheck> FailbackChecks(ClusterSnapshot s, List<ClusterRoleItem> roles, string node, IReadOnlyDictionary<string, int?>? stateBefore)
    {
        var checks = new List<RunCheck>();
        foreach (var role in roles)
        {
            int? before = null;
            var hadBefore = stateBefore != null && stateBefore.TryGetValue(role.Name, out before);
            var expected = hadBefore && before != 0 ? $"not Failed (it was {StateName(before)} before the drain)" : "Online";
            var stateOk = role.State != 2 && role.State != 4 && (role.State == 0 || (hadBefore && before == role.State));
            checks.Add(new RunCheck($"role_state:{role.Name}", $"{role.Name} can go back: its state", "MSCluster_ResourceGroup.State",
                role.StateName, expected, stateOk));
            var resources = role.Resources;
            var unknown = resources == null || resources.Any(r => r.PossibleOwners == null);
            var missing = unknown ? new List<string>() : resources!.Where(r => !r.PossibleOwners!.Any(o => Same(o, node))).Select(r => r.Name).ToList();
            checks.Add(new RunCheck($"role_owner:{role.Name}", $"{role.Name} can go back: {node} is a possible owner", "MSCluster_ResourceToPossibleOwner",
                unknown ? "possible owners not read" : missing.Count == 0 ? $"{node} possible owner of all {resources!.Count} resource(s)"
                    : $"{node} not a possible owner of {string.Join(", ", missing)}", $"{node} possible owner of every resource", !unknown && missing.Count == 0));
        }
        return checks;
    }

    private static string StateName(int? state) => state switch
    {
        0 => "Online", 1 => "Offline", 2 => "Failed", 3 => "Partial Online", 4 => "Pending", _ => "Unknown",
    };

    /// <summary>The move of one role to a node: a VM live, any other role (core groups too) with Move-ClusterGroup</summary>
    public static string MoveCommand(ClusterRoleItem role, string node) => role.Type == VmGroupType
        ? $"Move-ClusterVirtualMachineRole -Name {Q(role.Name)} -Node {Q(node)} -MigrationType Live"
        : $"Move-ClusterGroup -Name {Q(role.Name)} -Node {Q(node)}";

    /// <summary>Roles back to their first preferred owner (the manual procedure's rebalance, cluster-wide after each node):
    /// every role that does not run on its first preferred owner moves there when that node is Up (the node of this
    /// step counts as Up: it was resumed). A role whose first preferred owner is not Up stays where it is.</summary>
    public static RunStepReport Rebalance(ClusterSnapshot s, string node, bool last)
    {
        var details = new List<string>();
        var commands = new List<string>();
        if (s.Roles.Ok)
        {
            var nodes = s.Nodes.Ok ? s.Nodes.Items! : new List<ClusterNodeItem>();
            foreach (var role in s.Roles.Items!.Where(g => !g.IsCore && g.PreferredOwners is { Count: > 0 }))
            {
                var first = role.PreferredOwners![0];
                if (Same(role.OwnerNode, first))
                    continue;
                if (!Same(first, node) && Find(nodes, first)?.State != NodeUp)
                {
                    details.Add($"{Kind(role)} {role.Name} stays on {role.OwnerNode ?? "-"}: its first preferred owner {first} is not Up");
                    continue;
                }
                details.Add($"{Kind(role)} {role.Name} would move from {role.OwnerNode ?? "-"} to its first preferred owner {first}");
                commands.Add(MoveCommand(role, first));
            }
        }
        var unknown = !s.Roles.Ok || s.Roles.Items!.Any(g => !g.IsCore && g.PreferredOwners == null);
        return new RunStepReport(RunSteps.Rebalance,
            commands.Count == 0 ? "no role to move to its first preferred owner" : $"would move {commands.Count} role(s) to their first preferred owner",
            commands.Count == 0 ? null : string.Join("\n", commands),
            unknown ? new() { new("preferred_owners", "Preferred owners known", "MSCluster_ResourceGroupToPreferredNode", "not read for every role", "read", null) } : new(),
            commands.Count == 0 ? RunDecisions.Skip : RunDecisions.WouldDo,
            last ? "the last node of the run: values as read now" : "values as read now; the roles of nodes not yet updated may move again later", details);
    }

    // --- helpers ---

    /// <summary>Per step at most this many detail lines and commands: a report of a cluster with hundreds of roles stays
    /// a few dozen KB (the rest is counted, "... and 412 more")</summary>
    public const int MaxListed = 100;

    private static RunStepReport Bounded(RunStepReport step)
    {
        static List<string> Cut(List<string> lines) =>
            lines.Count <= MaxListed ? lines : lines.Take(MaxListed).Append($"... and {lines.Count - MaxListed} more").ToList();
        return step with
        {
            Details = step.Details == null ? null : Cut(step.Details),
            Command = step.Command == null ? null : string.Join("\n", Cut(step.Command.Split('\n').ToList())),
        };
    }

    public static bool IsCau(ClusterRoleItem role) =>
        role.Type == CauGroupType
        || (role.Resources ?? new()).Any(r => string.Equals(r.Type, CauResourceType, StringComparison.OrdinalIgnoreCase));

    /// <summary>By the codes (VirtualDiskItem.Ok), never by the names</summary>
    public static bool VirtualDiskOk(VirtualDiskItem v) => v.Ok;

    private static string Kind(ClusterRoleItem role) => role.Type == VmGroupType ? "VM" : role.IsCore ? "core group" : "role";

    /// <summary>Short names, any case: "S2N1" and "s2n1.example.test" are the same node</summary>
    public static bool Same(string? a, string? b) =>
        a != null && b != null && string.Equals(Short(a), Short(b), StringComparison.OrdinalIgnoreCase);

    public static string Short(string name) => name.Split('.')[0];

    private static bool SameId(string? a, string? b) =>
        Guid.TryParse(a?.Trim('{', '}'), out var x) && Guid.TryParse(b?.Trim('{', '}'), out var y) && x == y;

    private static ClusterNodeItem? Find(List<ClusterNodeItem> nodes, string name) => nodes.FirstOrDefault(n => Same(n.Name, name));

    /// <summary>A PowerShell single-quoted string (shown to the admin, never run by the pretend run)</summary>
    public static string Q(string text) => "'" + text.Replace("'", "''") + "'";
}
