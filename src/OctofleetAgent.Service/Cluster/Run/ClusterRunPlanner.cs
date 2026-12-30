using System.Globalization;
using System.Text.Json.Nodes;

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
/// Every text is made as a run text (RunText.cs, C7-1): its English as before and a code the UI renders in its language.
/// </summary>
public static class ClusterRunPlanner
{
    // codes: Codes/MsClusterNode.cs, Codes/MsClusterResourceGroup.cs (doc URLs there)
    public const int NodeUp = MsClusterNode.State.Up, NodeDown = MsClusterNode.State.Down, NodePaused = MsClusterNode.State.Paused;
    public const int VmGroupType = MsClusterResourceGroup.GroupType.VirtualMachine;
    /// <summary>CLUSGROUP_TYPE ClusGroupTypeClusterUpdateAgent: the Cluster-Aware Updating clustered role</summary>
    public const int CauGroupType = MsClusterResourceGroup.GroupType.ClusterUpdateAgent;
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
        if (request.From != null)
            return EvaluateFrom(snapshot, request, localName, report);
        var steps = new List<RunStepReport>
        {
            Precheck(snapshot, request, localName),
            Drain(snapshot, request.Node),
            MaintenanceOn(snapshot, request),
            Install(request.Node, request.Updates, snapshot.Local),
            Restart(snapshot, request.Node),
            MaintenanceOff(snapshot, request.Node),
            Resume(request.Node),
            WaitHealthy(snapshot, request),
            UpdateCheck(request.Node, request.Updates, snapshot.Local),
            Failback(snapshot, request.Node, null, request.Next),
            Rebalance(snapshot, request.Node, request.Last),
        };
        // a node with nothing to install and no restart pending is not touched at all (only its checks are read)
        var untouched = UntouchedTx(request.Updates, snapshot.Local);
        if (untouched != null)
            report.Untouched = true;
        foreach (var listed in steps)
        {
            var step = Bounded(listed);
            if (untouched != null && step.Step == RunSteps.Precheck)
                step = step.WithAction(ChecksOnlyActionTx(step.ActionText, request.Node));
            if (untouched != null && step.Step != RunSteps.Precheck && step.Step != RunSteps.Rebalance && report.StopStep == null)
            {
                report.Steps.Add((step with { Decision = RunDecisions.Skip, Command = null }).WithAction(NotTouchedActionTx).WithReason(untouched));
                continue;
            }
            if (report.StopStep != null)
            {
                report.Steps.Add((step with { Decision = RunDecisions.NotReached }).WithReason(NotReachedTx(report.StopStep)));
                continue;
            }
            report.Steps.Add(step);
            if (step.Decision == RunDecisions.WouldStop)
                report.SetStop(step.Step, step.ReasonText);
        }
        return report;
    }

    /// <summary>A fresh pretend before a confirmation (confirmed runs): the step asked for and the ones after it, the step's
    /// own checks being exactly those the agent makes before running it (ClusterStepRules.Preconditions). A failing one
    /// means the step would be refused - and the run stops there.</summary>
    private static NodeRunReport EvaluateFrom(ClusterSnapshot s, PretendRequest r, string localName, NodeRunReport report)
    {
        report.From = r.From;
        // the commands shown when the run stops at this step (a failed check below, or the step itself later)
        (report.ManualContinue, report.ManualRollback) = ClusterStepRules.Manual(r.From!, r.Node, s.S2d, r.Drained);
        var all = new List<RunStepReport>
        {
            Drain(s, r.Node), MaintenanceOn(s, r), Install(r.Node, r.Updates, s.Local), Restart(s, r.Node), MaintenanceOff(s, r.Node),
            Resume(r.Node), WaitHealthy(s, r), UpdateCheck(r.Node, r.Updates, s.Local), Failback(s, r.Node, r.Drained, r.Next),
            Rebalance(s, r.Node, r.Last),
        };
        // Q1 (2026-12-19): before the drain the confirmed run reads the same cluster checks as the pretend run (Precheck) -
        // for every node, the untouched one too: a failing check stops the run in both modes alike
        var untouchedReason = r.From == RunSteps.Drain ? UntouchedTx(r.Updates, s.Local) : null;
        if (r.From == RunSteps.Drain)
        {
            var precheck = Bounded(Precheck(s, r, localName));
            if (untouchedReason != null)
                precheck = precheck.WithAction(ChecksOnlyActionTx(precheck.ActionText, r.Node));
            report.Steps.Add(precheck);
            if (precheck.Decision == RunDecisions.WouldStop)
                report.SetStop(RunSteps.Precheck, precheck.ReasonText);
        }
        // before the drain: a node with nothing to install and no restart pending is not touched - every step skipped (not
        // reached after a failed check, as in the pretend run)
        if (untouchedReason != null)
        {
            report.Untouched = true;
            foreach (var listed in all.Where(x => x.Step != RunSteps.Rebalance))
                report.Steps.Add(report.StopStep != null
                    ? Bounded(listed).WithReason(NotReachedTx(report.StopStep)) with { Decision = RunDecisions.NotReached }
                    : Bounded(listed).WithAction(NotTouchedActionTx).WithReason(untouchedReason) with { Decision = RunDecisions.Skip, Command = null });
            return report;
        }
        var start = all.FindIndex(x => x.Step == r.From);
        if (start < 0)
        {
            report.SetError(Tx.Of("report.unknown_step", "unknown step {step}", ("step", r.From)));
            return report;
        }
        for (var i = start; i < all.Count; i++)
        {
            var step = Bounded(all[i]);
            // before the drain: nothing to install and a pending restart not read - unknown is never "nothing to do"
            if (i == start && step.Step == RunSteps.Drain && r.Updates is { Count: 0 } && s.Local?.RestartPending == null)
            {
                var unknown = RunCheck.Of("restart_pending", Tx.Of("check.restart_pending.label", "Whether a restart is pending is known"),
                    Tx.Of("check.restart_pending.reads", "registry RebootRequired (Windows Update), RebootPending (CBS)"),
                    NotRead, Tx.Of("check.restart_pending.expected_known", "read (unknown is never \"nothing to do\")"), false);
                step = step.WithReason(Tx.Of("drain.why_restart_unknown", "nothing to install and whether a restart is pending was not read: the node is not drained"))
                    with { Checks = step.Checks.Append(unknown).ToList(), Decision = RunDecisions.WouldStop };
            }
            else if (i == start && step.Step != RunSteps.Install)
            {
                var pre = ClusterStepRules.Preconditions(step.Step, s, r.Node, r.ClusterId, localName, r.Drained);
                var command = ClusterStepRules.Command(step.Step, s, r.Node, out var skip, r.Drained);
                var failed = pre.FirstOrDefault(c => c.Ok == false);
                step = step.WithReason(failed != null ? FailedCheck(failed) : skip ?? Tx.Of("check_step.all_passed", "every check passed")) with
                {
                    Checks = pre.Concat(step.Checks.Where(c => c.Id != ExpectedAfterDrain && pre.All(p => p.Id != c.Id))).ToList(),
                    Command = command ?? step.Command,
                    Decision = failed != null ? RunDecisions.WouldStop : skip != null && step.Step is not (RunSteps.Restart or RunSteps.WaitHealthy) ? RunDecisions.Skip : step.Decision == RunDecisions.Skip ? RunDecisions.WouldDo : step.Decision,
                };
            }
            if (report.StopStep != null)
            {
                report.Steps.Add(step.WithReason(NotReachedTx(report.StopStep)) with { Decision = RunDecisions.NotReached });
                continue;
            }
            report.Steps.Add(step);
            if (step.Decision == RunDecisions.WouldStop)
                report.SetStop(step.Step, step.ReasonText);
        }
        return report;
    }

    // --- the steps ---

    public static RunStepReport Precheck(ClusterSnapshot s, PretendRequest r, string localName)
    {
        var checks = new List<RunCheck>();
        var node = r.Node;
        checks.Add(RunCheck.Of("local_node", Tx.Of("check.local_node.label", "The job runs on the node it is for"),
            Tx.Of("check.local_node.reads", "the computer name of this machine"),
            localName, node, Same(localName, node)));
        checks.Add(ClusterStepRules.OsSupported(s.Local));   // C9-11: only supported Windows Server releases
        if (r.ClusterId != null)
            checks.Add(RunCheck.Of("cluster_id", Tx.Of("check.cluster_id.label", "The node is in the cluster of the run"),
                Tx.Of("check.cluster_id.reads", "MSCluster_Cluster.Id (registry ClusterInstanceID)"),
                s.Id ?? "-", r.ClusterId, SameId(s.Id, r.ClusterId)));
        var needed = new List<(string Name, bool Ok, string? Error)> { ("nodes", s.Nodes.Ok, s.Nodes.Error), ("roles", s.Roles.Ok, s.Roles.Error) };
        if (s.S2d == true)
        {
            needed.Add(("virtualDisks", s.VirtualDisks?.Ok == true, s.VirtualDisks?.Error ?? "not read"));
            needed.Add(("pools", s.Pools?.Ok == true, s.Pools?.Error ?? "not read"));
            needed.Add(("disks", s.Disks?.Ok == true, s.Disks?.Error ?? "not read"));
            needed.Add(("jobs", s.Jobs?.Ok == true, s.Jobs?.Error ?? "not read"));
        }
        var unread = needed.Where(p => !p.Ok).Select(p => Tx.Of("check.parts_read.part", "{part}: {error}", ("part", PartName(p.Name)),
            ("error", p.Error == null ? "" : p.Error == "not read" ? NotRead : p.Error))).ToList();
        checks.Add(RunCheck.Of("parts_read", Tx.Of("check.parts_read.label", "Everything the checks need was read"),
            Tx.Of("check.parts_read.reads", "root/MSCluster and (S2D) root/Microsoft/Windows/Storage"),
            unread.Count == 0 ? Tx.Of("check.parts_read.all", "{parts} read", ("parts", Tx.Join(", ", needed.Select(p => PartName(p.Name)))))
                : Tx.Of("check.parts_read.missing", "not read - {parts}", ("parts", Tx.Join("; ", unread))),
            Tx.Of("check.parts_read.expected", "all read (unknown is never healthy)"), unread.Count == 0));
        if (s.S2d is null)
            checks.Add(RunCheck.Of("s2d_known", Tx.Of("check.s2d_known.label", "Whether S2D is enabled is known"), "MSCluster_Cluster.S2DEnabled",
                Tx.Of("value.unknown", "unknown"), Tx.Of("check.s2d_known.expected", "0 or 1"), false));

        if (s.Nodes.Ok)
        {
            var nodes = s.Nodes.Items!;
            var target = Find(nodes, node);
            checks.Add(RunCheck.Of("target_in_cluster", Tx.Of("check.target_in_cluster.label", "The node is a node of this cluster"), "MSCluster_Node.Name",
                string.Join(", ", nodes.Select(n => n.Name)), node, target != null));
            checks.Add(RunCheck.Of("nodes_up", Tx.Of("check.nodes_up.label", "Every node is Up (no other node paused, down or joining)"), "MSCluster_Node.State",
                string.Join(", ", nodes.Select(n => $"{n.Name} {n.StateName}")), Tx.Of("check.nodes_up.expected", "every node Up"),
                nodes.All(n => n.State == NodeUp)));
            if (target != null)
                checks.Add(RunCheck.Of("target_not_paused",
                    Tx.Of("check.target_not_paused.label", "The node is not paused or draining (a paused node is reported, not touched)"),
                    "MSCluster_Node.State, NodeDrainStatus",
                    Tx.Of("check.target_not_paused.value", "{state}, drain {drain}", ("state", target.StateName), ("drain", target.DrainName ?? "-")),
                    Tx.Of("check.target_not_paused.expected", "Up, drain not in progress"),
                    target.State == NodeUp && target.Drain != MsClusterNode.NodeDrainStatus.InProgress));
        }

        if (s.Roles.Ok)
        {
            var cau = s.Roles.Items!.Where(IsCau).Select(g => g.Name).ToList();
            var resourcesKnown = s.Roles.Items!.All(g => g.Resources != null);
            checks.Add(RunCheck.Of("cau", Tx.Of("check.cau.label", "Windows Cluster-Aware Updating is not configured (two engines must never run)"),
                "MSCluster_ResourceGroup.GroupType 117, MSCluster_Resource.Type ClusterAwareUpdatingResource",
                cau.Count > 0 ? Tx.Of("check.cau.found", "CAU role: {roles}", ("roles", string.Join(", ", cau)))
                    : resourcesKnown ? Tx.Of("check.cau.none", "no CAU role")
                    : Tx.Of("check.cau.none_types_only", "no CAU role (group types read; resource types not read)"),
                Tx.Of("check.cau.none", "no CAU role"), cau.Count == 0));
            checks.Add(RunCheck.Of("roles_online", Tx.Of("check.roles_online.label", "Roles not online (information)"), "MSCluster_ResourceGroup.State",
                RolesOnlineTx(s.Roles.Items!), "-", null));
        }
        DagChecks(s, checks);
        var local = s.Local;
        Tx autoUpdate = local?.AutoUpdate == null ? NotRead : local.AutoUpdateText();
        if (local?.WuaSetting != null)
            autoUpdate += Tx.Of("check.wu_auto_install.and_wua", "; {setting}", ("setting", local.WuaSettingTextOf()));
        checks.Add(RunCheck.Of("wu_auto_install", Tx.Of("check.wu_auto_install.label", "Windows Update does not install and restart the node by itself (information)"),
            Tx.Of("check.wu_auto_install.reads", "registry Policies\\...\\WindowsUpdate\\AU NoAutoUpdate, AUOptions"),
            autoUpdate, Tx.Of("check.wu_auto_install.expected", "no automatic install (the staged mode needs it)"), null));

        if (s.S2d == true)
            StorageChecks(s, node, checks);
        else if (s.S2d == false)
            checks.Add(RunCheck.Of("storage", Tx.Of("check.storage.label", "Storage checks"), "MSCluster_Cluster.S2DEnabled",
                Tx.Of("check.storage.value", "0 (no S2D)"), Tx.Of("check.storage.expected", "skipped without S2D"), null));
        LocalChecks(s, checks);
        return CheckStep(RunSteps.Precheck, PrecheckWhatTx(node), checks);
    }

    /// <summary>"not read" (a value that was not read)</summary>
    public static readonly Tx NotRead = Tx.Of("value.not_read", "not read");

    /// <summary>"none" (no item)</summary>
    public static readonly Tx None = Tx.Of("value.none", "none");

    /// <summary>The roles not online, by name; the cluster's own groups (core) named apart with what their state means - an
    /// "Available Storage" group without a disk is offline on every cluster, which is normal</summary>
    public static string RolesOnline(List<ClusterRoleItem> roles) => RolesOnlineTx(roles).En;

    public static Tx RolesOnlineTx(List<ClusterRoleItem> roles)
    {
        var offline = roles.Where(g => !g.IsCore && g.State is not MsClusterResourceGroup.State.Online).Select(g => $"{Display(g)} {g.StateName}").ToList();
        var core = roles.Where(g => g.IsCore && g.State is not MsClusterResourceGroup.State.Online).Select(g =>
            g.Type == AvailableStorageType && g.Resources is { Count: 0 } && g.State == MsClusterResourceGroup.State.Offline
                ? Tx.Of("check.roles_online.empty_storage", "{name} offline - holds no disk, normal", ("name", g.Name))
                : Tx.Of("check.roles_online.core", "{name} {state} (the cluster's own group)", ("name", Display(g)), ("state", g.StateName))).ToList();
        Tx head = offline.Count == 0 ? Tx.Of("check.roles_online.all", "all online") : string.Join(", ", offline);
        return core.Count == 0 ? head : head + "; " + Tx.Join("; ", core);
    }

    public const int AvailableStorageType = MsClusterResourceGroup.GroupType.AvailableStorage;

    /// <summary>An Exchange DAG is a cluster with its own maintenance order (StartDagServerMaintenance /
    /// StopDagServerMaintenance): a run refuses it. Exchange installed on the node, or a cluster without an administrative
    /// access point (as every DAG since Exchange 2013 SP1) - both stop; not read: stop (unknown is never fine).</summary>
    public static void DagChecks(ClusterSnapshot s, List<RunCheck> checks)
    {
        var local = s.Local;
        checks.Add(RunCheck.Of("exchange", Tx.Of("check.exchange.label", "Exchange Server is not installed (an Exchange DAG needs its own maintenance order)"),
            Tx.Of("check.exchange.reads", "registry HKLM\\SOFTWARE\\Microsoft\\ExchangeServer\\v14|v15\\Setup"),
            local?.Exchange switch
            {
                true => Tx.Of("check.exchange.installed", "installed: this node is a DAG member"),
                false => Tx.Of("check.exchange.not_installed", "not installed"),
                null => NotRead,
            },
            Tx.Of("check.exchange.not_installed", "not installed"), local?.Exchange == false));
        if (local?.AccessPoint is { } aap)
            checks.Add(RunCheck.Of("access_point", Tx.Of("check.access_point.label", "The cluster has an administrative access point (a DAG has none)"),
                "MSCluster_Cluster.AdministrativeAccessPoint",
                aap switch
                {
                    0 => Tx.Of("check.access_point.0", "0 (none)"),
                    1 => Tx.Of("check.access_point.1", "1 (Active Directory and DNS)"),
                    2 => Tx.Of("check.access_point.2", "2 (DNS)"),
                    _ => aap.ToString(CultureInfo.InvariantCulture),
                },
                Tx.Of("check.access_point.expected", "1 or 2"), aap != 0));
    }

    /// <summary>A step made of checks only: its line says how many passed, or which failed (with value and expectation)</summary>
    public static RunStepReport CheckStep(string step, Tx what, List<RunCheck> checks)
    {
        var verdicts = checks.Where(c => c.Ok != null).ToList();
        var failed = verdicts.Where(c => c.Ok == false).ToList();
        var line = failed.Count == 0
            ? Tx.Plural("check_step.ok", verdicts.Count, "{what}: {count} check ok", "{what}: {count} checks ok", ("what", what))
            : Tx.Plural("check_step.failed", verdicts.Count, "{what}: {failed} of {count} check failed - {list}",
                "{what}: {failed} of {count} checks failed - {list}",
                ("what", what), ("failed", failed.Count), ("list", Tx.Join("; ", failed.Select(FailedCheck))));
        return RunStepReport.Of(step, line, null, checks, failed.Count == 0 ? RunDecisions.WouldDo : RunDecisions.WouldStop,
            failed.Count == 0 ? Tx.Of("check_step.all_passed", "every check passed") : FailedCheck(failed[0]));
    }

    /// <summary>"label: value (expected ...)" - a check that failed, as a line names it</summary>
    public static Tx FailedCheck(RunCheck c) =>
        Tx.Of("check.failed", "{label}: {value} (expected {expected})", ("label", c.Text("label")), ("value", c.Text("value")),
            ("expected", c.Text("expected")));

    /// <summary>This node's own values: PowerShell runs the run's commands in full language mode, and the VMs and memory
    /// were read (the server checks with them that the other nodes can take the VMs). Unknown is never fine.</summary>
    /// <summary>The memory check's value on a node without Hyper-V (the server says the same: cluster_run.NO_HYPER_V)</summary>
    public const string NoHyperV = "no Hyper-V: memory not needed for moves";

    public static void LocalChecks(ClusterSnapshot s, List<RunCheck> checks)
    {
        var local = s.Local;
        var policy = local?.Policy;
        checks.Add(RunCheck.Of("powershell_language", Tx.Of("check.powershell_language.label", "PowerShell runs the run's commands in full language mode"),
            Tx.Of("check.powershell_language.reads", "$ExecutionContext.SessionState.LanguageMode in the run's PowerShell, Get-AppLockerPolicy -Effective -Xml (Script EnforcementMode), Win32_DeviceGuard user-mode enforcement"),
            policy == null ? NotRead : policy.ReasonText(),
            Tx.Of("check.powershell_language.expected", "no lockdown (constrained language mode refuses the run)"), policy?.Locked == false));
        var vms = local?.Vms;
        // C6-4: a node without Hyper-V is never told about VMs - its check names what was read (the vmms service)
        if (local?.HyperV == false)
        {
            checks.Add(RunCheck.Of("node_memory", Tx.Of("check.node_memory.label_no_hyperv", "Hyper-V on this node (memory for moves)"),
                Tx.Of("check.node_memory.reads_no_hyperv", "registry: the Hyper-V management service (vmms)"),
                Tx.Of("check.node_memory.no_hyperv", "no Hyper-V: memory not needed for moves"), Tx.Of("check.node_memory.expected", "read"), true));
            return;
        }
        checks.Add(RunCheck.Of("node_memory", Tx.Of("check.node_memory.label", "This node's VMs and memory were read (for the capacity check)"),
            "Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem",
            local == null ? NotRead
                : vms == null ? Tx.Of("check.node_memory.vms_not_read", "VMs not read: {error}", ("error", local.VmsError))
                : local.FreeMb == null ? Tx.Of("check.node_memory.memory_not_read", "memory not read: {error}", ("error", local.MemoryError))
                : Tx.Plural("check.node_memory.value", vms.Count, "{count} VM, {running} running, needing {needed}; {free} of {total} free",
                    "{count} VMs, {running} running, needing {needed}; {free} of {total} free",
                    ("running", vms.Count(v => v.Running)), ("needed", Gb(vms.Sum(v => v.NeededMb ?? 0))), ("free", Gb(local.FreeMb ?? 0)),
                    ("total", Gb(local.TotalMb ?? 0))),
            Tx.Of("check.node_memory.expected", "read"), local?.FreeMb != null && vms != null && vms.All(v => v.NeededMb != null)));
    }

    /// <summary>The storage pool Healthy: asked before a node is touched, and by the wait for a healthy cluster (ClusterStepRules.HealthyChecks)</summary>
    public static RunCheck PoolHealthy(ClusterSnapshot s)
    {
        var pools = s.Pools?.Ok == true ? s.Pools.Items! : null;
        return RunCheck.Of("pool", Tx.Of("check.pool.label", "The storage pool is Healthy"),
            Tx.Of("check.pool.reads", "MSFT_StoragePool.HealthStatus (not primordial)"),
            pools == null ? NotRead : pools.Count == 0 ? Tx.Of("check.pool.none", "no pool") : string.Join(", ", pools.Select(p => $"{p.Name} {p.HealthName}")), "Healthy",
            pools is { Count: > 0 } && pools.All(p => p.Health == MsftStoragePool.HealthStatus.Healthy));
    }

    /// <summary>Every pool disk Healthy and OK (one in maintenance is another check's): asked at the same two places</summary>
    public static RunCheck PoolDisksHealthy(ClusterSnapshot s)
    {
        var groups = s.Disks?.Ok == true ? s.Disks.Items! : null;
        var notHealthy = groups?.Sum(g => g.Warning + g.Unhealthy + g.UnknownHealth);
        var notOk = groups?.Sum(g => g.Disks.Count(d => !d.Ok && !d.Maintenance));
        return RunCheck.Of("pool_disks", Tx.Of("check.pool_disks.label", "Every pool disk is Healthy and OK"),
            Tx.Of("check.pool_disks.reads", "MSFT_PhysicalDisk.HealthStatus, OperationalStatus (codes, in the pool)"),
            groups == null ? NotRead : Tx.Of("check.pool_disks.value", "{total} disks, {notHealthy} not Healthy, {notOk} not OK", ("total", groups.Sum(g => g.Total)),
                ("notHealthy", notHealthy), ("notOk", notOk)),
            Tx.Of("check.pool_disks.expected", "0 not Healthy, 0 not OK"), notHealthy == 0 && notOk == 0);
    }

    private static void StorageChecks(ClusterSnapshot s, string node, List<RunCheck> checks)
    {
        checks.AddRange(ClusterStepRules.HealthChecks(s));
        if (s.VirtualDisks?.Ok == true)
        {
            var vds = s.VirtualDisks.Items!;
            checks.Add(RunCheck.Of("virtual_disks", Tx.Of("check.virtual_disks.label", "Every virtual disk is Healthy and OK"),
                "MSFT_VirtualDisk.HealthStatus, OperationalStatus",
                vds.Count == 0 ? Tx.Of("check.virtual_disks.none", "no virtual disk")
                    : string.Join(", ", vds.Select(v => $"{v.Name} {v.HealthName}/{string.Join("+", v.OperationalStatus)}")),
                "Healthy/OK", vds.All(VirtualDiskOk)));
        }
        if (s.Pools?.Ok == true)
            checks.Add(PoolHealthy(s));
        if (s.Jobs?.Ok == true)
        {
            var jobs = s.Jobs.Items!;
            checks.Add(RunCheck.Of("storage_jobs", Tx.Of("check.storage_jobs.label", "No storage job is unfinished"),
                Tx.Of("check.storage_jobs.reads", "MSFT_StorageJob.JobState (not Completed)"),
                jobs.Count == 0 ? None : string.Join(", ", jobs.Select(j => $"{j.Name} {j.StateName}{(j.Percent is { } p ? $" {p}%" : "")}")),
                None, jobs.Count == 0));
        }
        if (s.Disks?.Ok == true)
        {
            var groups = s.Disks.Items!;
            checks.Add(PoolDisksHealthy(s));
            var others = groups.Where(g => !Same(g.Name, node) && g.Maintenance > 0).ToList();
            checks.Add(RunCheck.Of("other_scale_units", Tx.Of("check.other_scale_units.label", "No other scale unit (node) is in storage maintenance"),
                Tx.Of("check.other_scale_units.reads", "MSFT_PhysicalDisk.OperationalStatus In Maintenance Mode, per MSFT_StorageNode"),
                others.Count == 0 ? None : Tx.Join(", ", others.Select(g => Tx.Of("check.other_scale_units.item", "{node}: {maintenance} of {total}",
                    ("node", g.Name == null ? Tx.Of("value.node_unknown", "node unknown") : g.Name), ("maintenance", g.Maintenance), ("total", g.Total)))),
                None, others.Count == 0));
            var own = groups.FirstOrDefault(g => Same(g.Name, node));
            var unknown = groups.FirstOrDefault(g => g.Name == null);
            var value = own == null
                ? unknown != null
                    ? Tx.Of("check.target_scale_unit.not_found_unknown", "the node's pool disks were not found ({count} disks of no known node)", ("count", unknown.Total))
                    : Tx.Of("check.target_scale_unit.not_found", "the node's pool disks were not found")
                : Tx.Of("check.target_scale_unit.value", "{maintenance} of {total} in maintenance", ("maintenance", own.Maintenance), ("total", own.Total));
            Tx? reason = own == null ? null
                : own.Total == 0 ? Tx.Of("check.target_scale_unit.no_disk", "no disk")
                : own.Maintenance == own.Total ? Tx.Of("check.target_scale_unit.already", "already in maintenance (reported, not touched)")
                : own.Maintenance > 0 ? Tx.Of("check.target_scale_unit.partly", "partly in maintenance: stop") : null;
            checks.Add(RunCheck.Of("target_scale_unit", Tx.Of("check.target_scale_unit.label", "The node's own disks are known and none is in maintenance"),
                Tx.Of("check.target_scale_unit.reads", "MSFT_PhysicalDisk per MSFT_StorageNode (MSFT_StorageNodeToPhysicalDisk)"),
                reason == null ? value : value + " - " + reason, Tx.Of("check.target_scale_unit.expected", "0 of N in maintenance, N > 0"),
                own != null && own.Total > 0 && own.Maintenance == 0));
        }
    }

    public static RunStepReport Drain(ClusterSnapshot s, string node)
    {
        var checks = new List<RunCheck>();
        var details = new List<Tx>();
        var owned = s.Roles.Ok ? s.Roles.Items!.Where(g => Same(g.OwnerNode, node)).ToList() : new();
        var others = s.Nodes.Ok ? s.Nodes.Items!.Where(n => !Same(n.Name, node) && n.State == NodeUp).Select(n => n.Name).ToList() : new();
        checks.Add(RunCheck.Of("roles_on_node", Tx.Of("check.roles_on_node.label", "Roles the node owns now"), "MSCluster_ResourceGroup.OwnerNode",
            owned.Count == 0 ? None : string.Join(", ", owned.Select(g => $"{g.Name} ({g.TypeName})")), "-", null));
        checks.Add(RunCheck.Of("drain_destination", Tx.Of("check.drain_destination.label", "Another node is Up to take the roles"), "MSCluster_Node.State",
            others.Count == 0 ? None : string.Join(", ", others), Tx.Of("check.drain_destination.expected", "at least one"), others.Count > 0));
        checks.Add(RunCheck.Of("after_drain", Tx.Of("check.after_drain.label", "After the drain: no role is owned by {node}", ("node", node)),
            "MSCluster_ResourceGroup.OwnerNode",
            Tx.Of("check.after_drain.value", "checked after the drain"), Tx.Of("check.after_drain.expected", "no role on {node}", ("node", node)), null));
        var vms = s.Local?.Vms ?? new List<VmItem>();
        var moves = owned.Select(role =>
        {
            var vm = role.Type == VmGroupType ? vms.FirstOrDefault(v => VmNames(role).Contains(v.Name)) : null;
            Tx memory = vm == null ? ""
                : vm.NeededMb is { } mb
                    ? vm.Estimated ? Tx.Of("drain.memory_startup", ", {memory} (startup memory)", ("memory", Gb(mb))) : ", " + Gb(mb)
                    : Tx.Of("drain.memory_unknown", ", memory unknown");
            return Tx.Of("drain.move", "{role}{memory} -> {destination}", ("role", Display(role)), ("memory", memory),
                ("destination", DestinationTx(s, role, node)));
        }).ToList();
        foreach (var (role, move) in owned.Zip(moves))
        {
            var kind = RoleKinds.Of(role);
            var how = role.Type == VmGroupType && role.State is not MsClusterResourceGroup.State.Online ? Tx.Of("drain.vm_not_running", "moves while not running") : kind.HowText;
            details.Add(Tx.Of("drain.detail", "{kind} {move} [{label}: {how}]", ("kind", Kind(role)), ("move", move), ("label", kind.LabelText), ("how", how)));
        }
        // VMs on the node that are no cluster role: a drain never moves them - the restart stops them by their stop action
        var clustered = s.Roles.Ok ? s.Roles.Items!.Where(g => g.Type == VmGroupType).SelectMany(VmNames).ToHashSet(StringComparer.OrdinalIgnoreCase)
            : new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var local = s.Roles.Ok ? vms.Where(v => v.Running && !clustered.Contains(v.Name)).OrderBy(v => v.Name, StringComparer.OrdinalIgnoreCase).ToList() : new();
        foreach (var vm in local)
            details.Add(Tx.Of("drain.local_vm", "VM {vm} (not a cluster role): not moved by the drain - goes down with the restart ({stop})",
                ("vm", vm.Name), ("stop", StopActionTx(vm))));
        // no Hyper-V on the node: no VM can run there - no check about VMs (C6-4)
        if (s.Local?.HyperV != false)
            checks.Add(RunCheck.Of("non_clustered_vms", Tx.Of("check.non_clustered_vms.label", "Running VMs that are no cluster role (a drain never moves them)"),
                Tx.Of("check.non_clustered_vms.reads", "Msvm_ComputerSystem (running) without a VM role (MSCluster_ResourceGroup type 111), Msvm_VirtualSystemSettingData.AutomaticShutdownAction"),
                !s.Roles.Ok ? Tx.Of("value.roles_not_read", "roles not read") : s.Local?.Vms == null ? Tx.Of("value.vms_not_read", "VMs not read")
                    : local.Count == 0 ? None
                    : Tx.Join(", ", local.Select(v => Tx.Of("check.non_clustered_vms.item", "{vm} ({stop})", ("vm", v.Name), ("stop", StopActionTx(v))))),
                Tx.Of("check.non_clustered_vms.expected", "none - or each accepted by an admin (they go down with the restart)"), null));
        // a CSV owned by the node: its ownership moves too (the cluster picks the new owner)
        var csvs = s.Csvs?.Ok == true ? s.Csvs.Items!.Where(c => Same(c.OwnerNode, node)).ToList() : new();
        Tx csvTo = others.Count == 0 ? Tx.Of("drain.no_node", "no node") : others.Count == 1 ? others[0]
            : Tx.Of("drain.cluster_picks", "the cluster picks between {nodes}", ("nodes", AndList(others)));
        foreach (var csv in csvs)
            details.Add(Tx.Of("drain.csv", "CSV {csv} (owned by {node}): its ownership moves -> {to}", ("csv", csv.Resource ?? csv.Name), ("node", node),
                ("to", csvTo)));
        checks.Add(RunCheck.Of("csv_owner", Tx.Of("check.csv_owner.label", "CSVs owned by {node} (their ownership moves with the drain)", ("node", node)),
            Tx.Of("check.csv_owner.reads", "MSCluster_ClusterSharedVolume -> its resource's OwnerNode"),
            s.Csvs == null ? NotRead : !s.Csvs.Ok ? Tx.Of("value.not_read_because", "not read: {error}", ("error", s.Csvs.Error)) : csvs.Count == 0 ? None
                : string.Join(", ", csvs.Select(c => c.Resource ?? c.Name)), "-", null));
        var ok = others.Count > 0;
        var line = owned.Count == 0 ? Tx.Of("drain.line_none", "would drain {node} (pause it): it owns no roles", ("node", node))
            : Tx.Of("drain.line", "would drain {node}: {moves}", ("node", node), ("moves", Tx.Join("; ", moves.Take(MaxListed))))
                + (moves.Count > MaxListed ? Tx.Of("drain.and_more", "; and {count} more", ("count", moves.Count - MaxListed)) : "");
        if (local.Count > 0)
            line += Tx.Of("drain.line_local_vms", "; not moved (no cluster role), go down with the restart: {vms}",
                ("vms", Tx.Join(", ", local.Take(MaxListed).Select(v => Tx.Of("check.non_clustered_vms.item", "{vm} ({stop})", ("vm", v.Name), ("stop", StopActionTx(v)))))));
        if (csvs.Count > 0)
            line += Tx.Of("drain.line_csv", "; CSV ownership {csvs} -> {to}", ("csvs", string.Join(", ", csvs.Select(c => c.Resource ?? c.Name))), ("to", csvTo));
        return RunStepReport.Of(RunSteps.Drain, line,
            $"Suspend-ClusterNode -Name {Q(node)} -Drain -Wait", checks,
            ok ? RunDecisions.WouldDo : RunDecisions.WouldStop,
            ok ? Tx.Of("drain.why_ok", "the node would be paused and its roles moved") : Tx.Of("drain.why_no_node", "no other node is Up to take the roles"),
            details);
    }

    /// <summary>Where a role would go when its node is drained: its next preferred owner that is Up, else the cluster picks
    /// one of the nodes that are Up</summary>
    public static string Destination(ClusterSnapshot s, ClusterRoleItem role, string node) => DestinationTx(s, role, node).En;

    public static Tx DestinationTx(ClusterSnapshot s, ClusterRoleItem role, string node)
    {
        var nodes = s.Nodes.Ok ? s.Nodes.Items! : new List<ClusterNodeItem>();
        var preferred = role.PreferredOwners ?? new List<string>();
        var next = preferred.Where(p => !Same(p, node)).FirstOrDefault(p => Find(nodes, p)?.State == NodeUp);
        var owners = role.PreferredOwners == null ? Tx.Of("drain.owners_unknown", "preferred owners unknown")
            : preferred.Count > 0 ? Tx.Of("drain.owners", "preferred owners: {owners}", ("owners", string.Join(", ", preferred)))
            : Tx.Of("drain.owners_none", "no preferred owners");
        if (next != null)
            return Tx.Of("drain.to_next", "{node} ({owners})", ("node", next), ("owners", owners));
        var up = nodes.Where(n => !Same(n.Name, node) && n.State == NodeUp).Select(n => n.Name).ToList();
        return up.Count switch
        {
            0 => Tx.Of("drain.to_none", "no node ({owners}; no other node is Up)", ("owners", owners)),
            1 => Tx.Of("drain.to_only", "{node} ({owners}; the only other node Up)", ("node", up[0]), ("owners", owners)),
            _ => Tx.Of("drain.to_picks", "the cluster picks between {nodes} ({owners})", ("nodes", AndList(up)), ("owners", owners)),
        };
    }

    public static RunStepReport MaintenanceOn(ClusterSnapshot s, PretendRequest r)
    {
        var node = r.Node;
        if (s.S2d != true)
            return RunStepReport.Of(RunSteps.MaintenanceOn, NoStorageMaintenance, null, new(), RunDecisions.Skip, NoS2dWhy(s));
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => Same(g.Name, node)) : null;
        var checks = new List<RunCheck>
        {
            RunCheck.Of("scale_unit_disks", Tx.Of("check.scale_unit_disks.label", "The disks of scale unit {node}", ("node", node)),
                Tx.Of("check.scale_unit_disks.reads", "MSFT_PhysicalDisk per MSFT_StorageNode"),
                own == null ? Tx.Of("value.unknown", "unknown") : Tx.Of("check.scale_unit_disks.value", "{count} disks", ("count", own.Total)),
                Tx.Of("check.drain_destination.expected", "at least one"), own is { Total: > 0 }),
            RunCheck.Of("maintenance_wait",
                Tx.Of("check.maintenance_wait.label", "After enabling: all {count} disks In Maintenance Mode within {seconds} s",
                    ("count", own?.Total.ToString(CultureInfo.InvariantCulture) ?? "?"), ("seconds", r.MaintenanceWaitSeconds)),
                "MSFT_PhysicalDisk.OperationalStatus", Tx.Of("check.maintenance_wait.value", "checked after enabling"),
                Tx.Of("check.maintenance_wait.expected", "all in maintenance; else stop"), null),
        };
        var ok = own is { Total: > 0 };
        // C8-13: the checks the real run makes right after the drain, on the state the drain is expected to leave
        // (Windows Server 2019+: the node's disks In Maintenance Mode, virtual disks Degraded, a repair Suspended) -
        // the pretend run never says "would go through" where the real run could not
        if (ok && s.Nodes.Ok)
        {
            var model = new List<RunCheck>();
            ClusterStepRules.AfterDrain(ClusterStepRules.ModelAfterDrain(s, node), node, model);
            var failedModel = model.FirstOrDefault(c => c.Ok == false);
            checks.Add(RunCheck.Of(ExpectedAfterDrain,
                Tx.Of("check.expected_after_drain.label", "The checks after the drain, on the state the drain is expected to leave (its disks In Maintenance Mode, virtual disks Degraded)"),
                "MSFT_VirtualDisk.ResiliencySettingName, MSFT_PhysicalDisk, MSFT_StoragePool, MSFT_StorageJob",
                failedModel == null ? Tx.Plural("check.expected_after_drain.value", model.Count, "{count} check would pass", "{count} checks would pass")
                    : FailedCheck(failedModel),
                Tx.Of("check.expected_after_drain.expected", "every check passes"), failedModel == null));
            if (failedModel != null)
                return RunStepReport.Of(RunSteps.MaintenanceOn,
                    Tx.Of("maintenance_on.line", "would make sure all {count} disks of scale unit {node} are In Maintenance Mode (Windows Server 2019+ puts them there on the drain; else it is enabled), waiting up to {seconds} s",
                        ("node", node), ("count", own!.Total), ("seconds", r.MaintenanceWaitSeconds)),
                    $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {Q(node)} | Enable-StorageMaintenanceMode",
                    checks, RunDecisions.WouldStop, Tx.Of("maintenance_on.why_after_drain", "after the drain: {check}", ("check", FailedCheck(failedModel))));
        }
        return RunStepReport.Of(RunSteps.MaintenanceOn,
            own == null
                ? Tx.Of("maintenance_on.line_unknown", "would enable storage maintenance on scale unit {node}: unknown number of disks, then wait up to {seconds} s until all are In Maintenance Mode",
                    ("node", node), ("seconds", r.MaintenanceWaitSeconds))
                : Tx.Of("maintenance_on.line", "would make sure all {count} disks of scale unit {node} are In Maintenance Mode (Windows Server 2019+ puts them there on the drain; else it is enabled), waiting up to {seconds} s",
                    ("node", node), ("count", own.Total), ("seconds", r.MaintenanceWaitSeconds)),
            $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {Q(node)} | Enable-StorageMaintenanceMode",
            checks, ok ? RunDecisions.WouldDo : RunDecisions.WouldStop,
            ok ? Tx.Of("maintenance_on.why_ok", "the node's disks are known") : Tx.Of("maintenance_on.why_unknown", "the node's pool disks are unknown"));
    }

    /// <summary>The pretend run's modeled after-drain check (C8-13); left out where the real check is made</summary>
    public const string ExpectedAfterDrain = "expected_after_drain";

    private static readonly Tx NoStorageMaintenance = Tx.Of("maintenance.none", "no storage maintenance");

    private static Tx NoS2dWhy(ClusterSnapshot s) =>
        s.S2d == false ? Tx.Of("maintenance.no_s2d", "the cluster has no S2D") : Tx.Of("maintenance.s2d_unknown", "S2D state unknown");

    /// <summary>Why the node is not touched at all (null: it is): nothing to install and no restart pending. Unknown
    /// (no list from the server, or a pending restart not read) is never "nothing": the install step says so.</summary>
    /// <summary>The line of every step of a node that is not touched (its planned action would read as if it ran)</summary>
    public const string NotTouchedAction = "skipped - not touched";

    /// <summary>"not reached: the run would stop at &lt;step&gt;"</summary>
    public static Tx NotReachedTx(string? step) => Tx.Of("plan.not_reached", "not reached: the run would stop at {step}", ("step", Tx.Step(step ?? "-")));

    public static readonly Tx NotTouchedActionTx = Tx.Of("plan.not_touched_step", "skipped - not touched");

    /// <summary>The precheck line of a node that is not touched: its checks are read, nothing is done to it (a real run
    /// reads the same before the drain and skips the node) - never "before touching"</summary>
    public const string ChecksOnly = "checks only - the node is not touched";

    public static readonly Tx ChecksOnlyTx = Tx.Of("plan.checks_only", "checks only - the node is not touched");

    public static string ChecksOnlyAction(string action, string node)
    {
        var touching = PrecheckWhat(node);
        if (!action.StartsWith(touching, StringComparison.Ordinal))
            return action;
        var rest = action[touching.Length..];
        return rest.Length == 0 || rest[0] == ':' ? ChecksOnly + rest : action;
    }

    /// <summary>ChecksOnlyAction on a coded line: its "what" becomes ChecksOnly (the line's own code keeps the rest)</summary>
    public static Tx ChecksOnlyActionTx(Tx action, string node)
    {
        var en = ChecksOnlyAction(action.En, node);
        if (en == action.En)
            return action;
        if (action.Node?.DeepClone() is JsonObject o && o["a"] is JsonObject a && a.ContainsKey("what"))
        {
            a["what"] = ChecksOnlyTx.Node!.DeepClone();
            return Tx.From(en, o);
        }
        return action.En == PrecheckWhat(node) ? ChecksOnlyTx : en;
    }

    public static string PrecheckWhat(string node) => PrecheckWhatTx(node).En;

    public static Tx PrecheckWhatTx(string node) => Tx.Of("precheck.what", "would check the cluster before touching {node}", ("node", node));

    public static string? Untouched(List<string>? updates, NodeLocalReport? local) => UntouchedTx(updates, local)?.En;

    public static Tx? UntouchedTx(List<string>? updates, NodeLocalReport? local) =>
        updates is { Count: 0 } && local?.RestartPending == false
            ? Tx.Of("plan.untouched", "nothing to install and no restart pending: not touched (no drain, no restart)")
            : null;

    /// <summary>The updates the server would hand the node: approved and pending on it, by KB ID; none: nothing to install
    /// (then only a pending restart makes the node go through the run - restart only)</summary>
    public static RunStepReport Install(string node, List<string>? updates, NodeLocalReport? local = null)
    {
        if (updates == null)
            return RunStepReport.Of(RunSteps.Install, Tx.Of("install.no_list", "would install the approved updates pending on {node} (the server sent no list)", ("node", node)),
                null, new(), RunDecisions.WouldDo, Tx.Of("install.why_no_list", "updates are handed out by the server"));
        if (updates.Count == 0 && local?.RestartPending == true)
            return RunStepReport.Of(RunSteps.Install,
                Tx.Of("install.restart_only", "would install no update on {node}: none - restart only, a restart is pending ({reasons})", ("node", node),
                    ("reasons", Tx.Join("; ", local.RestartReasonTexts()))),
                null, new(), RunDecisions.Skip, Tx.Of("install.why_restart_only", "none: no approved update is pending; the node restarts because a restart is pending"));
        if (updates.Count == 0 && local?.RestartPending == null)
            return RunStepReport.Of(RunSteps.Install, Tx.Of("install.pending_unknown", "no update to install on {node}, but whether a restart is pending was not read", ("node", node)),
                null, new()
                {
                    RunCheck.Of("restart_pending", Tx.Of("check.restart_pending.label", "Whether a restart is pending is known"),
                        Tx.Of("check.restart_pending.reads", "registry RebootRequired (Windows Update), RebootPending (CBS)"),
                        NotRead, Tx.Of("check.restart_pending.expected", "read (unknown is never \"nothing to do\")"), false),
                }, RunDecisions.WouldStop, Tx.Of("install.why_pending_unknown", "nothing to install and whether a restart is pending is unknown: a real run stops here"));
        if (updates.Count == 0)
            return RunStepReport.Of(RunSteps.Install, Tx.Of("install.none", "would install no update on {node}: none (no approved update is pending on it)", ("node", node)),
                null, new(), RunDecisions.Skip, Tx.Of("install.why_none", "none: no approved update is pending on the node"));
        return RunStepReport.Of(RunSteps.Install,
            Tx.Plural("install.line", updates.Count, "would install {count} approved update on {node}: {kbs}{more} (the installation itself never restarts)",
                "would install {count} approved updates on {node}: {kbs}{more} (the installation itself never restarts)",
                ("node", node), ("kbs", string.Join(", ", updates.Take(20))),
                ("more", updates.Count > 20 ? Tx.Of("install.and_more", " and {count} more", ("count", updates.Count - 20)) : "")),
            null, new(), RunDecisions.WouldDo, Tx.Of("install.why", "approved and pending on the node"), updates.Take(MaxListed).Select(u => (Tx)u).ToList());
    }

    public static RunStepReport Restart(ClusterSnapshot s, string node) =>
        RunStepReport.Of(RunSteps.Restart, Tx.Of("restart.line", "would restart {node} - only inside a cluster run; the restart guard refuses every other restart", ("node", node)),
            null, new()
            {
                RunCheck.Of("restart_preconditions", Tx.Of("check.restart_preconditions.label", "Checked again on the node right before the restart"),
                    "MSCluster_Node.State, MSCluster_ResourceGroup.OwnerNode" + (s.S2d == true ? ", MSFT_PhysicalDisk.OperationalStatus" : ""),
                    Tx.Of("check.restart_preconditions.value", "checked before the restart"),
                    s.S2d == true ? Tx.Of("check.restart_preconditions.expected_s2d", "{node} paused, owns no role, all its disks In Maintenance Mode", ("node", node))
                        : Tx.Of("check.restart_preconditions.expected", "{node} paused, owns no role", ("node", node)), null),
            }, RunDecisions.WouldDo, Tx.Of("restart.why", "the node would restart once"));

    public static RunStepReport MaintenanceOff(ClusterSnapshot s, string node) =>
        s.S2d != true
            ? RunStepReport.Of(RunSteps.MaintenanceOff, NoStorageMaintenance, null, new(), RunDecisions.Skip, NoS2dWhy(s))
            : ClusterStepRules.WindowsEndsMaintenance(s)   // C9-10: Windows Server 2022+ ends it on the resume
            ? RunStepReport.Of(RunSteps.MaintenanceOff, ClusterStepRules.WindowsEndsMaintenanceTx(s, node), null, new(), RunDecisions.Skip,
                ClusterStepRules.WindowsEndsMaintenanceTx(s, node))
            : RunStepReport.Of(RunSteps.MaintenanceOff, Tx.Of("maintenance_off.line", "would disable storage maintenance on scale unit {node}", ("node", node)),
                $"Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq {Q(node)} | Disable-StorageMaintenanceMode",
                new(), RunDecisions.WouldDo, Tx.Of("maintenance_off.why", "after the node is back"));

    public static RunStepReport Resume(string node) =>
        RunStepReport.Of(RunSteps.Resume, Tx.Of("resume.line", "would resume {node} without failback", ("node", node)),
            $"Resume-ClusterNode -Name {Q(node)} -Failback NoFailBack",
            new(), RunDecisions.WouldDo, Tx.Of("resume.why", "the roles stay where they are until the cluster is healthy again"));

    public static RunStepReport WaitHealthy(ClusterSnapshot s, PretendRequest r)
    {
        var checks = new List<RunCheck>();
        if (s.Nodes.Ok)
            checks.Add(RunCheck.Of("now_nodes_up", Tx.Of("check.now_nodes_up.label", "All nodes Up (value now)"), "MSCluster_Node.State",
                string.Join(", ", s.Nodes.Items!.Select(n => $"{n.Name} {n.StateName}")), Tx.Of("check.nodes_up.expected", "every node Up"),
                s.Nodes.Items!.All(n => n.State == NodeUp)));
        if (s.S2d == true)
        {
            if (s.Jobs?.Ok == true)
                checks.Add(RunCheck.Of("now_storage_jobs", Tx.Of("check.now_storage_jobs.label", "No storage job (value now)"), "MSFT_StorageJob",
                    s.Jobs.Items!.Count == 0 ? None : string.Join(", ", s.Jobs.Items!.Select(j => $"{j.Name} {j.StateName}")), None, s.Jobs.Items!.Count == 0));
            if (s.VirtualDisks?.Ok == true)
                checks.Add(RunCheck.Of("now_virtual_disks", Tx.Of("check.now_virtual_disks.label", "All virtual disks Healthy (value now)"),
                    "MSFT_VirtualDisk.HealthStatus, OperationalStatus",
                    Tx.Of("check.now_virtual_disks.value", "{ok} of {count} Healthy/OK", ("ok", s.VirtualDisks.Items!.Count(VirtualDiskOk)),
                        ("count", s.VirtualDisks.Items!.Count)),
                    Tx.Of("check.now_virtual_disks.expected", "all"), s.VirtualDisks.Items!.All(VirtualDiskOk)));
            if (ClusterStepRules.HealthService(s) is { } health)
                checks.Add(health with { Id = "now_health_service" });
            if (ClusterStepRules.HealthFaults(s) is { } faults)
                checks.Add(faults with { Id = "now_health_faults" });
            if (s.Disks?.Ok == true)
                checks.Add(RunCheck.Of("now_disks_maintenance", Tx.Of("check.now_disks_maintenance.label", "No disk in maintenance (value now)"),
                    "MSFT_PhysicalDisk.OperationalStatus",
                    Tx.Of("check.now_disks_maintenance.value", "{count} in maintenance", ("count", s.Disks.Items!.Sum(g => g.Maintenance))), "0",
                    s.Disks.Items!.Sum(g => g.Maintenance) == 0));
        }
        var what = s.S2d == true
            ? Tx.Of("wait_healthy.what_s2d", "every node Up, the storage repair finished (no storage job), every virtual disk Healthy/OK, no disk in maintenance, the Health Service Online, no blocking Health Service fault")
            : Tx.Of("wait_healthy.what", "every node Up (no storage: the cluster has no S2D)");
        return RunStepReport.Of(RunSteps.WaitHealthy,
            Tx.Of("wait_healthy.line", "would wait until the cluster is healthy (up to {minutes} min): {what}", ("minutes", r.HealthWaitMinutes), ("what", what)),
            null, checks, RunDecisions.WouldDo,
            Tx.Of("wait_healthy.why", "a real run checks these again and again with a pause between, and stops when the time is up"));
    }

    /// <summary>After the node is back and the cluster healthy: a Windows Update scan on the node (from its own source,
    /// WSUS or Windows Update - the scan also reports the node's status to WSUS), then the checks: the build raised
    /// (when something was installed), every installed KB present, no approved update still pending, no restart pending.
    /// A failure stops the run before the roles move back (they stay where they are).</summary>
    public static RunStepReport UpdateCheck(string node, List<string>? updates, NodeLocalReport? local)
    {
        Tx source = local?.UpdateSource ?? Tx.Of("update_check.source_not_read", "its update source (not read)");
        Tx build = local?.Build ?? NotRead;
        var checks = new List<RunCheck>
        {
            RunCheck.Of("build_now", Tx.Of("check.build_now.label", "Windows build and update revision now (before the run)"),
                Tx.Of("check.build_now.reads", "registry CurrentBuildNumber, UBR"), build, "-", null),
            RunCheck.Of("restart_pending_now", Tx.Of("check.restart_pending_now.label", "A restart pending now"),
                Tx.Of("check.restart_pending.reads", "registry RebootRequired (Windows Update), RebootPending (CBS)"),
                local?.RestartPending switch
                {
                    true => Tx.Of("check.restart_pending_now.yes", "yes - {reasons}", ("reasons", Tx.Join("; ", local.RestartReasonTexts()))),
                    false => Tx.Of("value.no", "no"),
                    null => NotRead,
                }, "-", null),
            RunCheck.Of("update_source", Tx.Of("check.update_source.label", "Where the node scans for updates"),
                Tx.Of("check.update_source.reads", "registry WUServer, UseWUServer (policy)"), source, "-", null),
        };
        var installs = updates is { Count: > 0 };
        var what = new List<Tx>();
        if (installs)
            what.Add(Tx.Of("update_check.build_raised", "the build raised above {build}", ("build", build)));
        if (installs)
            what.Add(Tx.Plural("update_check.present", updates!.Count, "{count} installed update present ({kbs})", "{count} installed updates present ({kbs})",
                ("kbs", string.Join(", ", updates.Take(10)) + (updates.Count > 10 ? ", ..." : ""))));
        what.Add(Tx.Of("update_check.none_pending", "no approved update still pending"));
        what.Add(Tx.Of("update_check.no_restart", "no restart pending"));
        return RunStepReport.Of(RunSteps.UpdateCheck,
            Tx.Of("update_check.line", "would scan for updates on {node} ({source}; the scan also reports the node's status there) and check: {what}",
                ("node", node), ("source", source), ("what", Tx.Join(", ", what))),
            null, checks, RunDecisions.WouldDo,
            Tx.Of("update_check.why", "after the restart, before the roles move back: a failed check stops the run and the roles stay where they are"));
    }

    /// <summary>Every role the drain would move off the node goes back to it - core groups included (what
    /// Resume-ClusterNode -Failback Immediate does); a role that was not on the node is never moved. A role that cannot go
    /// back stops the run: failed, or the node not a possible owner of all its resources (unknown counts as not).</summary>
    /// <param name="drained">a confirmed run: the roles its drain moved from the node; null (a pretend run): the roles the
    /// node owns now - those a drain would move</param>
    /// <param name="next">the next node of the run (null: the last): roles that wait on it are cleared from it too</param>
    public static RunStepReport Failback(ClusterSnapshot s, string node, IReadOnlyList<DrainedRole>? drained = null, string? next = null)
    {
        var (roles, checks, moves) = FailbackPlan(s, node, drained);
        var details = roles.Select(g => drained != null && Same(g.OwnerNode, node)
            ? Tx.Of("failback.detail_there", "{kind} {role} is on {node} already", ("kind", Kind(g)), ("role", Display(g)), ("node", node))
            : Tx.Of("failback.detail", "{kind} {role} would move back to {node}", ("kind", Kind(g)), ("role", Display(g)), ("node", node))).ToList();
        var failed = checks.FirstOrDefault(c => c.Ok == false);
        var none = drained != null ? Tx.Of("failback.why_none_drained", "no role was drained from the node")
            : Tx.Of("failback.why_none", "the node owns no role now");
        // where the roles wait during the node's turn (the drain's destination): the next node too, then this clears it
        var moving = roles.Where(g => drained == null || !Same(g.OwnerNode, node)).ToList();
        var clears = next != null && moving.Any(g => Same(drained == null ? WaitsOn(s, g, node) : g.OwnerNode, next));
        return RunStepReport.Of(RunSteps.Failback,
            roles.Count == 0 ? Tx.Of("failback.line_none", "move roles back: none to {node} ({why})", ("node", node), ("why", none))
                : moving.Count == 0 ? Tx.Of("failback.line_all_there", "move roles back: every role is on {node} already", ("node", node))
                : MoveBackLineTx(moving.Select(Display).ToList(), node, clears ? next : null),
            moves.Count == 0 ? null : string.Join("\n", moves.Select(m => m.Command)), checks,
            failed != null ? RunDecisions.WouldStop : moves.Count == 0 ? RunDecisions.Skip : RunDecisions.WouldDo,
            failed != null ? FailedCheck(failed)
                : roles.Count == 0 ? none : moves.Count == 0 ? Tx.Of("failback.why_all_there", "every role is on the node already")
                : Tx.Of("failback.why", "each role goes back to the node it was drained from"), details);
    }

    /// <summary>Failback, the rule (shared with the agent's step, ClusterStepRules): every role the drain moved from the node
    /// goes back to it - core groups too, no role type left out, as Resume-ClusterNode -Failback Immediate would; a role
    /// that was not on the node is never moved. Each one must exist, not be Failed or Pending, be Online or in the state
    /// it had before the drain, and the node must be a possible owner of all its resources - else the step stops.
    /// drained null: the roles the node owns now (a pretend run's plan). The roles (as read now), the checks, the moves.</summary>
    public static (List<ClusterRoleItem> Roles, List<RunCheck> Checks, List<(string Role, string Command)> Moves) FailbackPlan(
        ClusterSnapshot s, string node, IReadOnlyList<DrainedRole>? drained)
    {
        var checks = new List<RunCheck>();
        if (!s.Roles.Ok)
        {
            checks.Add(RunCheck.Of("roles_read", Tx.Of("check.roles_read.label", "The roles were read"), "MSCluster_ResourceGroup",
                s.Roles.Error is { } error ? Tx.Of("value.not_read_because", "not read: {error}", ("error", error)) : NotRead,
                Tx.Of("check.roles_read.expected", "read"), false));
            return (new(), checks, new());
        }
        List<ClusterRoleItem> roles;
        Dictionary<string, int?> before;
        if (drained == null)
        {
            roles = s.Roles.Items!.Where(g => Same(g.OwnerNode, node)).ToList();
            // in the plan the state before the drain is the state now: a role offline now goes back offline (not a stop)
            before = roles.ToDictionary(g => g.Name, g => g.State, StringComparer.OrdinalIgnoreCase);
        }
        else
        {
            var byName = s.Roles.Items!.GroupBy(g => g.Name, StringComparer.OrdinalIgnoreCase).ToDictionary(g => g.Key, g => g.First(), StringComparer.OrdinalIgnoreCase);
            var missing = drained.Where(d => !byName.ContainsKey(d.Name)).Select(d => d.Name).ToList();
            checks.Add(RunCheck.Of("drained_roles", Tx.Of("check.drained_roles.label", "Every role the drain moved still exists"), "MSCluster_ResourceGroup.Name",
                missing.Count == 0 ? Tx.Plural("check.drained_roles.found", drained.Count, "{count} role found", "{count} roles found")
                    : Tx.Of("check.drained_roles.missing", "not found: {roles}", ("roles", string.Join(", ", missing))),
                Tx.Of("check.drained_roles.expected", "all found"), missing.Count == 0));
            roles = drained.Where(d => byName.ContainsKey(d.Name)).Select(d => byName[d.Name]).ToList();
            before = drained.GroupBy(d => d.Name, StringComparer.OrdinalIgnoreCase).ToDictionary(g => g.Key, g => g.First().State, StringComparer.OrdinalIgnoreCase);
        }
        checks.AddRange(FailbackChecks(s, roles, node, before));
        // a plan (drained null): the roles are still on the node - after the drain each of them moves back
        var moves = roles.Where(g => drained == null || !Same(g.OwnerNode, node)).Select(g => (g.Name, MoveCommand(g, node))).ToList();
        return (roles, checks, moves);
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
            Tx expected = hadBefore && before != MsClusterResourceGroup.State.Online
                ? Tx.Of("check.role_state.expected_before", "not Failed (it was {state} before the drain)", ("state", StateName(before)))
                : "Online";
            var stateOk = RoleStateOk(role.State, hadBefore, before);
            checks.Add(RunCheck.Of($"role_state:{role.Name}", Tx.Of("check.role_state.label", "{role} can go back: its state", ("role", role.Name)),
                "MSCluster_ResourceGroup.State", role.StateName, expected, stateOk));
            var resources = role.Resources;
            var unknown = resources == null || resources.Any(r => r.PossibleOwners == null);
            var missing = unknown ? new List<string>() : resources!.Where(r => !r.PossibleOwners!.Any(o => Same(o, node))).Select(r => r.Name).ToList();
            checks.Add(RunCheck.Of($"role_owner:{role.Name}",
                Tx.Of("check.role_owner.label", "{role} can go back: {node} is a possible owner", ("role", role.Name), ("node", node)),
                "MSCluster_ResourceToPossibleOwner",
                unknown ? Tx.Of("check.role_owner.not_read", "possible owners not read")
                    : missing.Count == 0 ? Tx.Plural("check.role_owner.all", resources!.Count, "{node} possible owner of all {count} resource",
                        "{node} possible owner of all {count} resources", ("node", node))
                    : Tx.Of("check.role_owner.missing", "{node} not a possible owner of {resources}", ("node", node), ("resources", string.Join(", ", missing))),
                Tx.Of("check.role_owner.expected", "{node} possible owner of every resource", ("node", node)), !unknown && missing.Count == 0));
        }
        return checks;
    }

    /// <summary>The one rule for "the role is as it should be" after a move and before the next one: Online, or in the state it had
    /// before the drain - never Failed, never Pending</summary>
    public static bool RoleStateOk(int? now, bool hadBefore, int? before) =>
        now != MsClusterResourceGroup.State.Failed && now != MsClusterResourceGroup.State.Pending
        && (now == MsClusterResourceGroup.State.Online || (hadBefore && before == now));

    private static string StateName(int? state) => state switch
    {
        0 => "Online", 1 => "Offline", 2 => "Failed", 3 => "Partial Online", 4 => "Pending", _ => "Unknown",
    };

    /// <summary>"Move roles back" (Microsoft's term: failback): what the step does and why, in one line</summary>
    public static string MoveBackLine(List<string> roles, string node, string? clears) => MoveBackLineTx(roles, node, clears).En;

    public static Tx MoveBackLineTx(List<string> roles, string node, string? clears) =>
        Tx.Of("failback.line", "would move {roles}{more} back to {node}, where they ran before the run{clears}",
            ("roles", string.Join(", ", roles.Take(MaxListed))),
            ("more", roles.Count > MaxListed ? Tx.Of("failback.and_more", " and {count} more", ("count", roles.Count - MaxListed)) : ""),
            ("node", node),
            ("clears", clears != null ? Tx.Of("failback.clears", " (also clears {node} for its turn)", ("node", clears)) : ""));

    /// <summary>The node a role waits on while its node is drained: its next preferred owner that is Up, else the only
    /// other node Up; null: the cluster picks</summary>
    public static string? WaitsOn(ClusterSnapshot s, ClusterRoleItem role, string node)
    {
        var nodes = s.Nodes.Ok ? s.Nodes.Items! : new List<ClusterNodeItem>();
        var next = (role.PreferredOwners ?? new()).Where(p => !Same(p, node)).FirstOrDefault(p => Find(nodes, p)?.State == NodeUp);
        if (next != null)
            return next;
        var up = nodes.Where(n => !Same(n.Name, node) && n.State == NodeUp).Select(n => n.Name).ToList();
        return up.Count == 1 ? up[0] : null;
    }

    /// <summary>A role's name as the run shows it (the name WMI gives it)</summary>
    public static string Display(ClusterRoleItem role) => role.Name;

    public const int UserManagerGroupType = 124;
    /// <summary>How long MoveToNewNode waits for the User Manager group (seconds; lab: moved in about 1 s)</summary>
    public const int UserManagerMoveSeconds = 120;

    /// <summary>The move of one role to a node: a VM live, any other role (core groups too) with Move-ClusterGroup; the
    /// User Manager group by its Id with the WMI method MSCluster_ResourceGroup.MoveToNewNode(NodeName, TimeOut in seconds)
    /// (learn.microsoft.com cluswmi/mscluster-resourcegroup-movetonewnode). C9-14, lab 2026-12-20 (Windows Server 2025):
    /// Get-ClusterGroup does not list that group at all (the GUID-named group it lists is the storage pool, type 5), so the
    /// earlier lookup by Id in Get-ClusterGroup found nothing and the failback failed; WMI lists and moves it.</summary>
    public static string MoveCommand(ClusterRoleItem role, string node) => role.Type == VmGroupType
        ? $"Move-ClusterVirtualMachineRole -Name {Q(role.Name)} -Node {Q(node)} -MigrationType Live"
        : role.Type == UserManagerGroupType && role.Id != null
            ? $"Invoke-CimMethod -InputObject (Get-CimInstance -Namespace root/MSCluster -ClassName MSCluster_ResourceGroup -Filter \"Id='{role.Id.Trim('{', '}').Replace("'", "")}'\" -ErrorAction Stop) -MethodName MoveToNewNode -Arguments @{{ NodeName = {Q(node)}; TimeOut = [uint32]{UserManagerMoveSeconds} }}"
            : $"Move-ClusterGroup -Name {Q(role.Name)} -Node {Q(node)}";

    /// <summary>Roles back to their first preferred owner (the manual procedure's rebalance, cluster-wide after each node):
    /// every role that does not run on its first preferred owner moves there when that node is Up (the node of this
    /// step counts as Up: it was resumed). A role whose first preferred owner is not Up stays where it is.</summary>
    public static RunStepReport Rebalance(ClusterSnapshot s, string node, bool last)
    {
        var details = new List<Tx>();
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
                    details.Add(Tx.Of("rebalance.stays", "{kind} {role} stays on {owner}: its first preferred owner {first} is not Up", ("kind", Kind(role)),
                        ("role", role.Name), ("owner", role.OwnerNode ?? "-"), ("first", first)));
                    continue;
                }
                details.Add(Tx.Of("rebalance.moves", "{kind} {role} would move from {owner} to its first preferred owner {first}", ("kind", Kind(role)),
                    ("role", role.Name), ("owner", role.OwnerNode ?? "-"), ("first", first)));
                commands.Add(MoveCommand(role, first));
            }
        }
        var unknown = !s.Roles.Ok || s.Roles.Items!.Any(g => !g.IsCore && g.PreferredOwners == null);
        return RunStepReport.Of(RunSteps.Rebalance,
            commands.Count == 0 ? Tx.Of("rebalance.line_none", "no role to move to its first preferred owner")
                : Tx.Plural("rebalance.line", commands.Count, "would move {count} role to its first preferred owner",
                    "would move {count} roles to their first preferred owner"),
            commands.Count == 0 ? null : string.Join("\n", commands),
            unknown
                ? new()
                {
                    RunCheck.Of("preferred_owners", Tx.Of("check.preferred_owners.label", "Preferred owners known"), "MSCluster_ResourceGroupToPreferredNode",
                        Tx.Of("check.preferred_owners.value", "not read for every role"), Tx.Of("check.node_memory.expected", "read"), null),
                }
                : new(),
            commands.Count == 0 ? RunDecisions.Skip : RunDecisions.WouldDo,
            last ? Tx.Of("rebalance.why_last", "the last node of the run: values as read now")
                : Tx.Of("rebalance.why", "values as read now; the roles of nodes not yet updated may move again later"), details);
    }

    // --- helpers ---

    /// <summary>The VM names of a VM role: the role's name and the name in its "Virtual Machine &lt;name&gt;" resource</summary>
    public static HashSet<string> VmNames(ClusterRoleItem role)
    {
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { role.Name };
        foreach (var r in role.Resources ?? new())
            if (r.Name.StartsWith("Virtual Machine ", StringComparison.OrdinalIgnoreCase))
                names.Add(r.Name["Virtual Machine ".Length..]);
        return names;
    }

    public static string StopActionText(VmItem vm) => StopActionTx(vm).En;

    /// <summary>"stop action: save" - by the VM's stop action code (Msvm AutomaticShutdownAction), its name as the fallback</summary>
    public static Tx StopActionTx(VmItem vm)
    {
        Tx name = vm.StopActionName == null ? Tx.Of("vm.stop.unknown", "unknown")
            : vm.StopAction switch
            {
                2 when vm.StopActionName == "turn off" => Tx.Of("vm.stop.2", "turn off"),
                3 when vm.StopActionName == "save" => Tx.Of("vm.stop.3", "save"),
                4 when vm.StopActionName == "shut down" => Tx.Of("vm.stop.4", "shut down"),
                _ => vm.StopActionName,
            };
        return Tx.Of("vm.stop_action", "stop action: {action}", ("action", name));
    }

    /// <summary>C8-3: what the cluster read is made of, in words (and in the reader's language on the run page) - never
    /// the part's ID ("virtualDisks")</summary>
    public static Tx PartName(string id) => id switch
    {
        "nodes" => Tx.Of("part.nodes", "nodes"),
        "roles" => Tx.Of("part.roles", "roles"),
        "virtualDisks" => Tx.Of("part.virtual_disks", "virtual disks"),
        "pools" => Tx.Of("part.pools", "storage pools"),
        "disks" => Tx.Of("part.disks", "physical disks"),
        "jobs" => Tx.Of("part.jobs", "storage jobs"),
        _ => id,
    };

    /// <summary>MB as GB with one decimal, always with a point (never the node's own culture: "11.5 GB", not "11,5 GB")</summary>
    public static string Gb(long mb) => (mb / 1024.0).ToString("0.#", CultureInfo.InvariantCulture) + " GB";

    /// <summary>Per step at most this many detail lines and commands: a report of a cluster with hundreds of roles stays
    /// a few dozen KB (the rest is counted, "... and 412 more")</summary>
    public const int MaxListed = 100;

    private static RunStepReport Bounded(RunStepReport step)
    {
        var details = step.DetailTexts();
        var cut = details == null || details.Count <= MaxListed ? details
            : details.Take(MaxListed).Append(Tx.Of("plan.and_more", "... and {count} more", ("count", details.Count - MaxListed))).ToList();
        static List<string> Cut(List<string> lines) =>
            lines.Count <= MaxListed ? lines : lines.Take(MaxListed).Append($"... and {lines.Count - MaxListed} more").ToList();
        return (step with
        {
            Command = step.Command == null ? null : string.Join("\n", Cut(step.Command.Split('\n').ToList())),
        }).WithDetails(cut);
    }

    public static bool IsCau(ClusterRoleItem role) =>
        role.Type == CauGroupType
        || (role.Resources ?? new()).Any(r => string.Equals(r.Type, CauResourceType, StringComparison.OrdinalIgnoreCase));

    /// <summary>By the codes (VirtualDiskItem.Ok), never by the names</summary>
    public static bool VirtualDiskOk(VirtualDiskItem v) => v.Ok;

    private static Tx Kind(ClusterRoleItem role) => role.Type == VmGroupType ? Tx.Of("role.vm", "VM")
        : role.IsCore ? Tx.Of("role.core", "core group") : Tx.Of("role.role", "role");

    /// <summary>Names as a list in words: "A", "A and B", "A, B and C" (C7-1: the "and" in the reader's language)</summary>
    public static Tx AndList(IReadOnlyList<string> names) => names.Count < 2 ? string.Join("", names)
        : Tx.Of("list.and", "{items} and {last}", ("items", string.Join(", ", names.Take(names.Count - 1))), ("last", names[^1]));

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
