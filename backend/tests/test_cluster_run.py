"""Cluster runs (cluster_run.py), the pure parts: the node order with its reasons, the refusals before a start (Windows
CAU, a node not Up, disks in maintenance, an agent too old or missing), the agent's report from the job output, the run
page's node/step view and the text to compare with one's own scripts."""
import json
import unittest

import cluster_run
import cluster_setting


def part(items):
    return {"ok": True, "items": items}


def node(name, state=0):
    return {"name": name, "state": state, "stateName": {0: "Up", 1: "Down", 2: "Paused"}[state]}


def role(name, owner, preferred=None, type_=111, core=False, resources=None):
    return {"name": name, "ownerNode": owner, "preferredOwners": preferred, "type": type_, "isCore": core,
            "resources": resources or [], "state": 0}


S2D_PARTS = {
    "nodes": part([node("S2N1"), node("S2N2"), node("S2N3")]),
    "roles": part([role("Cluster Group", "S2N1", None, 1, True), role("VM1", "S2N2", ["S2N2", "S2N3"]),
                   role("VM2", "S2N2", ["S2N1", "S2N2"])]),
    "disks": part([{"name": "S2N1", "total": 6, "maintenance": 0}, {"name": "S2N2", "total": 6, "maintenance": 0},
                   {"name": "S2N3", "total": 6, "maintenance": 0}]),
}


def members(names, run_version=9):
    return [{"nodeId": f"00000000-0000-0000-0000-00000000000{i}", "hostname": f"{n}.example.test", "agentVersion": "0.12.2.0",
             "cluster": {"runVersion": run_version}, "local": {"exchange": False, "accessPoint": 1}} for i, n in enumerate(names, 1)]


class OrderTests(unittest.TestCase):
    """R3-2b: the least to move first (running VM roles, their memory, other roles), the core group's owner last, by name"""

    def test_the_least_to_move_first_the_core_groups_owner_last(self):
        order = cluster_run.plan_order(S2D_PARTS)
        # S2N3: nothing to move; S2N2: 2 running VMs; S2N1 owns the Cluster Group (last, whatever it runs)
        self.assertEqual([n["name"] for n in order], ["S2N3", "S2N2", "S2N1"])
        self.assertEqual([n["position"] for n in order], [1, 2, 3])
        self.assertEqual(order[0]["reason"], "no running VM and no other role to move; the least to move first")
        self.assertEqual(order[1]["reason"], "2 running VMs and no other role to move; the least to move first")
        self.assertIn("owns the cluster's core group (Cluster Group): last, so that group moves once", order[2]["reason"])

    def test_fewest_running_vms_then_their_memory_then_by_name(self):
        # the user's 3-node case: 003 runs fewer VMs than 001 and 002 (7 each); 002 owns the core group
        roles = [role("Cluster Group", "N2", None, 1, True)]
        roles += [role(f"vm1-{i}", "N1", ["N1"]) for i in range(7)] + [role(f"vm2-{i}", "N2", ["N2"]) for i in range(7)]
        roles += [role(f"vm3-{i}", "N3", ["N3"]) for i in range(3)]
        parts = {"nodes": part([node("N1"), node("N2"), node("N3")]), "roles": part(roles)}
        self.assertEqual([n["name"] for n in cluster_run.plan_order(parts)], ["N3", "N1", "N2"])
        # equal counts: the smaller memory first; equal memory: by name
        parts = {"nodes": part([node("A"), node("B"), node("C")]),
                 "roles": part([role("va", "A"), role("vb", "B"), role("vc", "C")])}
        locals_ = {"a": {"vms": [vm("va", 16)]}, "b": {"vms": [vm("vb", 8)]}, "c": {"vms": [vm("vc", 8)]}}
        order = cluster_run.plan_order(parts, locals_)
        self.assertEqual([n["name"] for n in order], ["B", "C", "A"])
        self.assertEqual(order[2]["vmMb"], 16 * GB)

    def test_a_vm_not_running_and_other_roles(self):
        parts = {"nodes": part([node("A"), node("B")]),
                 "roles": part([{**role("v-off", "A"), "state": 1}, role("fs", "A", None, 100), role("v-on", "B")])}
        order = cluster_run.plan_order(parts)
        # A: no running VM, 2 other roles (the VM that is off counts as another role to move); B: one running VM
        self.assertEqual([n["name"] for n in order], ["A", "B"])
        self.assertEqual(order[0]["otherRoles"], 2)

    def test_file_server_cluster(self):
        parts = {"nodes": part([node("FSN1"), node("FSN2")]),
                 "roles": part([role("Cluster Group", "FSN2", None, 1, True), role("FS-DATA", "FSN1", ["FSN1", "FSN2"], 100)])}
        self.assertEqual([n["name"] for n in cluster_run.plan_order(parts)], ["FSN1", "FSN2"])

    def test_an_admins_fixed_order_wins(self):
        order = cluster_run.plan_order(S2D_PARTS, None, ["s2n1.example.test", "S2N3", "s2n2"])
        self.assertEqual([n["name"] for n in order], ["S2N1", "S2N3", "S2N2"])
        self.assertTrue(order[0]["reason"].startswith("fixed order (set for this cluster); "))
        self.assertIsNone(cluster_run.fixed_order_problem(["S2N1", "S2N3", "S2N2"], order))
        # a fixed order that does not name exactly the nodes: the rule, and a refusal
        for stale in (["S2N1", "S2N2"], ["S2N1", "S2N2", "S2N3", "S2N4"], ["S2N1", "S2N1", "S2N2"]):
            order = cluster_run.plan_order(S2D_PARTS, None, stale)
            self.assertEqual([n["name"] for n in order], ["S2N3", "S2N2", "S2N1"], stale)
            self.assertIn("does not name exactly the cluster's nodes", cluster_run.fixed_order_problem(stale, order))

    def test_unread_parts_give_no_order(self):
        self.assertEqual(cluster_run.plan_order({"nodes": {"ok": False, "error": "timed out"}}), [])


class RefusalTests(unittest.TestCase):
    def setUp(self):
        cluster_setting.apply("auto")

    def tearDown(self):
        cluster_setting.apply("auto")

    def codes(self, parts, ms, s2d=True, mode="pretend"):
        order = cluster_run.plan_order(parts)
        return [r["code"] for r in cluster_run.refusals({"s2d": s2d}, parts, ms, order, mode)], order

    def test_a_healthy_cluster_may_start_and_gets_node_ids(self):
        codes, order = self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"]))
        self.assertEqual(codes, [])
        self.assertTrue(all(n.get("nodeId") for n in order))

    def test_windows_cau_refuses_by_group_type_or_resource(self):
        for cau in (role("S2DCLU-CAU", "S2N3", None, 117),
                    role("Updating", "S2N3", None, 9999, resources=[{"type": "ClusterAwareUpdatingResource"}])):
            parts = {**S2D_PARTS, "roles": part(S2D_PARTS["roles"]["items"] + [cau])}
            codes, _ = self.codes(parts, members(["S2N1", "S2N2", "S2N3"]))
            self.assertEqual(codes, ["cau_configured"])

    def test_unread_roles_refuse_cau_unknown(self):
        parts = {**S2D_PARTS, "roles": {"ok": False, "error": "timed out"}}
        self.assertIn("roles_unknown", self.codes(parts, members(["S2N1", "S2N2", "S2N3"]))[0])

    def test_a_paused_or_down_node_and_disks_in_maintenance_are_reported_not_touched(self):
        parts = {**S2D_PARTS, "nodes": part([node("S2N1", 2), node("S2N2"), node("S2N3", 1)]),
                 "disks": part([{"name": "S2N1", "total": 6, "maintenance": 6}])}
        codes, _ = self.codes(parts, members(["S2N1", "S2N2", "S2N3"]))
        self.assertEqual(codes, ["node_not_up", "node_not_up", "disks_in_maintenance"])
        refusal = cluster_run.refusals({"s2d": True}, parts, members(["S2N1", "S2N2", "S2N3"]),
                                       cluster_run.plan_order(parts), "pretend")[0]
        self.assertEqual(refusal["message"], "node S2N1 is Paused: reported, not touched")
        # C7-2: one disk, several disks
        for count, text in ((1, "1 disk of S2N1 is in storage maintenance"), (6, "6 disks of S2N1 are in storage maintenance")):
            p = {**parts, "disks": part([{"name": "S2N1", "total": 6, "maintenance": count}])}
            found = [r for r in cluster_run.refusals({"s2d": True}, p, members(["S2N1", "S2N2", "S2N3"]), cluster_run.plan_order(p), "pretend")
                     if r["code"] == "disks_in_maintenance"]
            self.assertEqual(found[0]["message"], f"{text}: reported, not touched")

    def test_unread_disks_refuse_only_with_s2d(self):
        parts = {**S2D_PARTS, "disks": {"ok": False}}
        self.assertIn("disks_unknown", self.codes(parts, members(["S2N1", "S2N2", "S2N3"]))[0])
        self.assertEqual(self.codes(parts, members(["S2N1", "S2N2", "S2N3"]), s2d=False)[0], [])

    def test_a_node_without_agent_and_an_old_agent(self):
        codes, _ = self.codes(S2D_PARTS, members(["S2N1", "S2N2"]))
        self.assertEqual(codes, ["node_without_agent"])
        old = members(["S2N1", "S2N2", "S2N3"])
        old[0]["cluster"] = {"state": "member"}  # before runVersion
        self.assertEqual(self.codes(S2D_PARTS, old)[0], ["agent_too_old"])
        old[0]["cluster"] = {"runVersion": 1}  # pretend without the node's own values (memory, VMs, PowerShell)
        self.assertEqual(self.codes(S2D_PARTS, old)[0], ["agent_too_old"])

    def test_setting_off_and_modes(self):
        cluster_setting.apply("off")
        self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"]))[0], ["setting_off"])
        cluster_setting.apply("auto")
        # every mode needs run protocol 9 (round 10: the Health Service's faults, Q1; round 9: the storage maintenance
        # codes, C9-4; the Health Service, C8-8; the opt-in for automatic runs is checked with the database)
        for version in (4, 5, 6, 7, 8):
            for mode in ("pretend", "confirm", "auto"):
                self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"], version), mode=mode)[0], ["agent_too_old"] * 3)
        self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"], 9), mode="confirm")[0], [])
        self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"], 9), mode="auto")[0], [])
        self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"]), mode="x")[0], ["mode"])
        # whether Exchange is installed: a pretend run reports the agent's "not read", a confirmed run refuses
        unknown = members(["S2N1", "S2N2", "S2N3"], 9)
        unknown[1]["local"] = {}
        self.assertEqual(self.codes(S2D_PARTS, unknown)[0], [])
        self.assertEqual(self.codes(S2D_PARTS, unknown, mode="confirm")[0], ["exchange_unknown"])

    def test_one_node_is_not_a_cluster_run(self):
        parts = {"nodes": part([node("ONE")]), "roles": part([])}
        self.assertEqual(self.codes(parts, members(["ONE"]), s2d=False)[0], ["too_few_nodes"])


class ReportTests(unittest.TestCase):
    def test_the_report_is_the_last_json_line_of_its_kind(self):
        report = {"kind": "cluster_run_report", "node": "S2N1", "steps": []}
        out = "noise\n{\"other\": 1}\n" + json.dumps(report) + "\n"
        self.assertEqual(cluster_run.parse_report(out), report)
        self.assertIsNone(cluster_run.parse_report("{\"kind\": \"x\"}"))
        self.assertIsNone(cluster_run.parse_report("{broken"))
        self.assertIsNone(cluster_run.parse_report(None))


class ViewTests(unittest.TestCase):
    def row(self):
        plan = [{"position": 1, "name": "FSN2", "nodeId": "n2", "reason": "owns no role and is no role's first preferred owner"},
                {"position": 2, "name": "FSN1", "nodeId": "n1", "reason": "first preferred owner of 1 role(s) (FS-DATA)"}]
        events = [
            {"kind": "report", "position": 1, "node": "FSN2", "result": "would_complete", "message": "m",
             "detail": {"readMs": 410, "cpuMs": 12, "agentVersion": "0.12.2.0", "partMs": {"nodes": 8}, "readAt": "2026-12-17T09:00:00Z"}},
            {"kind": "step", "position": 1, "step": "precheck", "attempt": 1, "result": "would_do",
             "detail": {"action": "would check the cluster before touching FSN2", "decision": "would_do", "reason": "every check passed",
                        "checks": [{"id": "nodes_up", "value": "FSN1 Up, FSN2 Up", "expected": "every node Up",
                                    "reads": "MSCluster_Node.State", "ok": True}]}},
            {"kind": "step", "position": 1, "step": "drain", "attempt": 1, "result": "would_do",
             "detail": {"action": "would drain FSN2 (pause it): it owns no roles", "decision": "would_do",
                        "command": "Suspend-ClusterNode -Name 'FSN2' -Drain -Wait", "checks": [], "details": []}},
        ]
        return {"id": "11111111-1111-1111-1111-111111111111", "cluster_id": "22222222-2222-2222-2222-222222222222",
                "cluster_name": "FSCLU", "mode": "pretend", "state": "running", "outcome": None, "reason": None,
                "started_by": "admin", "started_at": "2026-12-17T09:00:00+00:00", "finished_at": None, "position": 2,
                "current_step": "evaluate", "step_deadline": None, "stop_requested_at": None, "stop_requested_by": None,
                "stop_reason": None, "failed_nodes": 0, "plan": json.dumps(plan), "settings": "{}", "would_stop": "[]",
                "phase": None, "current_node_id": None, "confirmed_by": None, "stop_detail": None,
                "s2d": False, "event_count": 6, "events": json.dumps(events)}

    def test_nodes_with_their_report_and_steps(self):
        view = cluster_run.detail_view(self.row())
        self.assertEqual([n["name"] for n in view["nodes"]], ["FSN2", "FSN1"])
        self.assertEqual(view["nodes"][0]["report"]["detail"]["readMs"], 410)
        self.assertEqual([s["step"] for s in view["nodes"][0]["steps"]], ["precheck", "drain"])
        self.assertIsNone(view["nodes"][1]["report"])
        self.assertEqual(view["eventCount"], 6)

    def test_the_text_to_compare_with_ones_scripts(self):
        text = cluster_run.as_text(cluster_run.detail_view(self.row()))
        self.assertIn("pretend (read-only: nothing on the cluster was changed)", text)
        self.assertIn("Cluster: FSCLU (no S2D)", text)
        self.assertIn("  1. FSN2 - owns no role and is no role's first preferred owner", text)
        self.assertIn("Node FSN2 (1/2) - read at 2026-12-17T09:00:00Z, in 410 ms, agent CPU <16 ms, agent 0.12.2.0", text)
        self.assertIn("      ok   nodes_up: FSN1 Up, FSN2 Up (expected every node Up; reads MSCluster_Node.State)", text)
        self.assertIn("      > Suspend-ClusterNode -Name 'FSN2' -Drain -Wait", text)
        self.assertIn("Node FSN1 (2/2) - not evaluated", text)

    def test_versions(self):
        self.assertEqual(cluster_run.versions(cluster_run.detail_view(self.row())),
                         {"agents": {"FSN2": "0.12.2.0"}, "runProtocol": 9})


class SchemaTests(unittest.TestCase):
    def test_one_active_run_per_cluster_is_a_database_constraint(self):
        self.assertIn("CREATE UNIQUE INDEX IF NOT EXISTS uq_cluster_runs_active ON cluster_runs (cluster_id) "
                      "WHERE state IN ('running', 'waiting', 'stopping')", cluster_run.SCHEMA)
        self.assertEqual(cluster_run.ACTIVE_STATES, ("running", "waiting", "stopping"))

    def test_the_mode_never_changes(self):
        self.assertIn("BEFORE UPDATE OF mode ON cluster_runs", cluster_run.SCHEMA)

    def test_the_job_type_is_server_only(self):
        import job_types
        self.assertIn("cluster_pretend", job_types.SERVER_ONLY_TYPES)
        with self.assertRaises(ValueError):
            job_types.check_command_type("cluster_pretend")

    def test_retention_category(self):
        import retention
        target = retention.TARGETS["cluster_runs"]
        self.assertEqual((target.table, target.time_column, target.keep_days, target.kind, target.time_index),
                         ("cluster_runs", "finished_at", 90, "rows", "idx_cluster_runs_finished_at"))
        self.assertIn("idx_cluster_runs_finished_at ON cluster_runs (finished_at)", cluster_run.SCHEMA)


# --- C7 capacity (invented values; the reserve per destination node is CAPACITY_RESERVE_MB = 4 GB) ---
from datetime import datetime, timedelta, timezone  # noqa: E402

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
GB = 1024


def vm(name, gb, running=True, estimated=False):
    return {"name": name, "running": running, "neededMb": gb * GB if running else 0, "estimated": estimated}


def local(free_gb, vms=(), at=NOW):
    return {"readAt": at.isoformat().replace("+00:00", "Z"), "totalMb": 256 * GB, "freeMb": free_gb * GB, "vms": list(vms)}


def with_local(names, values):
    out = members(names)
    for m, v in zip(out, values):
        m["local"] = v
    return out


S2D_VM_PARTS = {
    "nodes": part([node("S2N1"), node("S2N2"), node("S2N3")]),
    "roles": part([role("Cluster Group", "S2N1", None, 1, True), role("VM1", "S2N2", ["S2N2", "S2N3"]),
                   role("VM2", "S2N2", ["S2N1", "S2N2"]), role("VM3", "S2N3", None)]),
}


class CapacityTests(unittest.TestCase):
    def fits(self, values, parts=S2D_VM_PARTS):
        return {f["node"]: f for f in cluster_run.capacity(parts, with_local(["S2N1", "S2N2", "S2N3"], values), NOW)}

    def test_fits_n_minus_one_with_preferred_owners(self):
        fits = self.fits([local(64), local(40, [vm("VM1", 16), vm("VM2", 8)]), local(32, [vm("VM3", 24)])])
        self.assertTrue(all(f["ok"] is True for f in fits.values()), fits)
        moves = {m["vm"]: m["to"] for m in fits["S2N2"]["moves"]}
        self.assertEqual(moves, {"VM1": "S2N3", "VM2": "S2N1"})  # each to its next preferred owner
        self.assertEqual(fits["S2N2"]["value"], "S2N2: fits on the others - once these VMs have moved: S2N1 keeps 56.0 GB free, "
                         "S2N3 keeps 16.0 GB free (2 running VM roles, 24.0 GB; memory counted per VM: the larger of assigned now and "
                         "startup memory)")
        self.assertEqual(fits["S2N2"]["keeps"], [{"node": "S2N1", "freeMb": 56 * GB}, {"node": "S2N3", "freeMb": 16 * GB}])

    def test_does_not_fit(self):
        # S2N2's 48 GB VM: S2N1 has 40 - 4 GB, S2N3 20 - 4 GB
        fits = self.fits([local(40), local(64, [vm("VM1", 48)]), local(20)])
        self.assertIs(fits["S2N2"]["ok"], False)
        self.assertIn("VM1 (48.0 GB) fits on no other node", fits["S2N2"]["value"])
        self.assertIn("fits on no other node once the other VMs have moved: S2N1 keeps 40.0 GB free, S2N3 keeps 20.0 GB free",
                      fits["S2N2"]["value"])

    def test_the_vms_fit_one_by_one_not_only_in_sum(self):
        # 2 x 20 GB from S2N3: 26 + 26 GB free, each takes one (sum 40 < 44, and each fits only once per node)
        parts = {**S2D_VM_PARTS, "roles": part(S2D_VM_PARTS["roles"]["items"] + [role("VMX", "S2N3", None)])}
        fits = self.fits([local(26), local(26), local(64, [vm("VM3", 20), vm("VMX", 20)])], parts)
        self.assertIs(fits["S2N3"]["ok"], True)
        self.assertEqual(sorted(m["to"] for m in fits["S2N3"]["moves"]), ["S2N1", "S2N2"])
        fits = self.fits([local(26), local(20), local(64, [vm("VM3", 20), vm("VMX", 20)])], parts)
        self.assertIs(fits["S2N3"]["ok"], False)

    def test_off_vms_need_nothing_and_a_vm_without_role_does_not_move(self):
        # R3-1: a running VM that is no cluster role is never moved by a drain - it goes down with the restart
        fits = self.fits([local(10), local(10), local(64, [vm("OFFVM", 64, running=False),
                                                           {**vm("LOCALVM", 40), "stopActionName": "save"}])])
        self.assertIs(fits["S2N3"]["ok"], True)
        self.assertEqual([m["vm"] for m in fits["S2N3"]["moves"]], [])  # VM3 is a role, but this fake node does not run it
        self.assertEqual(fits["S2N3"]["down"], [{"vm": "LOCALVM", "stopAction": "save", "mb": 40 * GB}])
        self.assertEqual(fits["S2N3"]["value"], "S2N3: no running VM role to move; not moved (no cluster role), down with the "
                         "restart: LOCALVM (stop action: save)")

    def test_the_vm_role_by_its_resource_name(self):
        parts = {**S2D_VM_PARTS, "roles": part([role("app-role", "S2N2", ["S2N2", "S2N3"],
                                                     resources=[{"name": "Virtual Machine APP01", "type": "Virtual Machine"}])])}
        fits = self.fits([local(64), local(64, [vm("app01", 8)]), local(16)], parts)
        self.assertEqual(fits["S2N2"]["moves"][0]["to"], "S2N3")
        self.assertTrue(fits["S2N2"]["moves"][0]["clustered"])

    def test_unknown_is_never_fine(self):
        cases = [
            ([local(64), None, local(64)], "S2N2", "were not reported"),
            ([local(64), local(64, [vm("VM1", 8)], at=NOW - timedelta(hours=4)), local(64)], "S2N2", "older than 180 min"),
            ([local(64), {**local(64), "vms": None, "vmsError": "access denied"}, local(64)], "S2N2", "VMs were not read: access denied"),
            ([local(64), local(64, [{"name": "VM1", "running": True, "neededMb": None}]), local(64)], "S2N2", "memory of VM1 is unknown"),
            ([{**local(0), "freeMb": None}, local(64, [vm("VM1", 8)]), local(64)], "S2N2", "S2N1: its free memory was not read"),
        ]
        for values, name, text in cases:
            fit = self.fits(values)[name]
            self.assertIsNone(fit["ok"], text)
            self.assertIn(text, fit["value"])

    def test_no_other_node_up(self):
        parts = {**S2D_VM_PARTS, "nodes": part([node("S2N1", 1), node("S2N2"), node("S2N3", 1)])}
        fit = self.fits([local(64), local(64, [vm("VM1", 8)]), local(64)], parts)["S2N2"]
        self.assertIs(fit["ok"], False)
        self.assertEqual(fit["value"], "S2N2: no other node is Up")

    def test_a_changing_run_is_refused_a_pretend_run_reports(self):
        tight = with_local(["S2N1", "S2N2", "S2N3"], [local(40), local(64, [vm("VM1", 48)]), local(20)])
        fits = cluster_run.capacity(S2D_VM_PARTS, tight, NOW)
        self.assertEqual([f["node"] for f in fits if f["ok"] is not True], ["S2N2"])
        check = cluster_run.capacity_check(fits[1])
        self.assertEqual((check["id"], check["ok"], check["expected"]), ("capacity", False, "every running VM fits"))
        self.assertTrue(check["label"].startswith("Fits on the others: "))

    def test_the_drain_step_stops_before_anything_is_touched(self):
        steps = [{"step": s, "decision": "would_do", "reason": "-", "checks": []} for s in cluster_run.STEPS]
        report = {"stopStep": None, "steps": steps}
        cluster_run.apply_capacity(report, {"node": "S2N2", "ok": False, "value": "S2N2: VM1 (48.0 GB) does not fit", "moves": []})
        self.assertEqual(report["stopStep"], "drain")
        self.assertTrue(report["stopReason"].startswith("the VMs do not fit: "))
        self.assertEqual([s["decision"] for s in steps][:3], ["would_do", "would_stop", "not_reached"])
        self.assertEqual(steps[1]["checks"][-1]["id"], "capacity")
        # an earlier stop stays; a later one moves to the drain; unknown stops too
        report = {"stopStep": "precheck", "steps": [dict(s, checks=[]) for s in steps]}
        cluster_run.apply_capacity(report, {"node": "S2N2", "ok": None, "value": "x", "moves": []})
        self.assertEqual(report["stopStep"], "precheck")
        steps = [{"step": s, "decision": "would_do", "reason": "-", "checks": []} for s in cluster_run.STEPS]
        report = {"stopStep": "failback", "steps": steps}
        cluster_run.apply_capacity(report, {"node": "S2N2", "ok": None, "value": "S2N2: x", "moves": []})
        self.assertEqual((report["stopStep"], steps[1]["decision"]), ("drain", "would_stop"))
        self.assertTrue(report["stopReason"].startswith("the capacity is unknown: "))
        ok = {"stopStep": None, "steps": [{"step": "drain", "decision": "would_do", "checks": []}]}
        cluster_run.apply_capacity(ok, {"node": "S2N2", "ok": True, "value": "fits", "moves": []})
        self.assertIsNone(ok["stopStep"])
        self.assertIs(ok["steps"][0]["checks"][0]["ok"], True)


class RoundThreeTests(unittest.TestCase):
    def test_role_kinds(self):
        def kind(r):
            return cluster_run.role_kind(r)["key"]
        self.assertEqual(kind(role("AG1", "N1", None, 9999, resources=[{"type": "SQL Server Availability Group"}])), "sql_ag")
        self.assertEqual(kind(role("SQL1", "N1", None, 9999, resources=[{"type": "SQL Server"}, {"type": "SQL Server Agent"}])), "sql_fci")
        self.assertEqual([kind(role("x", "N1", None, t)) for t in (111, 100, 114, 107, 108, 109, 102, 113, 103, 115, 101)],
                         ["vm", "file_server", "sofs", "generic_application", "generic_service", "generic_script", "dhcp",
                          "iscsi_target", "msdtc", "replica_broker", "print"])
        self.assertEqual(kind(role("Cluster Group", "N1", None, 1, True)), "cluster")
        self.assertEqual(kind(role("User Manager Group", "N1", None, 124)), "cluster")
        unknown = cluster_run.role_kind(role("X1", "N1", None, 130))
        self.assertEqual((unknown["key"], unknown["label"], unknown["needsOk"]), ("unknown", "unknown (130)", True))
        self.assertTrue(cluster_run.role_kind(role("AG1", "N1", None, 9999, resources=[{"type": "SQL Server Availability Group"}]))["needsOk"])
        types = cluster_run.role_types({"roles": part([role("Cluster Group", "N1", None, 1, True), role("FS1", "N1", None, 100),
                                                        role("VM1", "N1"), role("X1", "N1", None, 130)])})
        self.assertEqual([(t["label"], t["count"]) for t in types],
                         [("VM", 1), ("File Server", 1), ("unknown (130)", 1), ("cluster group", 1)])

    def test_vms_without_role_and_roles_that_need_an_ok(self):
        parts = {**S2D_VM_PARTS, "roles": part(S2D_VM_PARTS["roles"]["items"] + [
            role("AG1", "S2N1", None, 9999, resources=[{"type": "SQL Server Availability Group"}])])}
        ms = with_local(["S2N1", "S2N2", "S2N3"], [local(64), local(64, [vm("VM1", 8)]),
                                                   local(64, [vm("VM3", 8), {**vm("wks-alpha-001", 4), "stopActionName": "save"},
                                                              vm("srv-off-001", 2, running=False)])])
        self.assertEqual(cluster_run.local_vms(parts, ms), [{"node": "S2N3.example.test", "vm": "wks-alpha-001", "stopAction": None,
                                                            "stopActionName": "save", "mb": 4 * GB, "affected": True, "note": None}])
        refused = cluster_run.acceptance_refusals(parts, ms, cluster_run.clean_accept(None))
        self.assertEqual([(r["code"], r["accept"]) for r in refused],
                         [("non_clustered_vm", "s2n3/wks-alpha-001"), ("role_needs_ok", "ag1")])
        self.assertIn("the restart stops it (stop action: save)", refused[0]["message"])
        accepted = cluster_run.clean_accept({"vms": ["S2N3/WKS-alpha-001", "bogus"], "roles": ["AG1"]})
        self.assertEqual(accepted, {"vms": ["s2n3/wks-alpha-001"], "roles": ["ag1"], "drivers": []})
        # R3-3: the OK for a node's drivers and firmware, by its short name
        self.assertEqual(cluster_run.clean_accept({"drivers": ["S2N1.contoso.example", " s2n2 ", 7]})["drivers"], ["s2n1", "s2n2"])
        self.assertEqual(cluster_run.acceptance_refusals(parts, ms, accepted), [])

    def test_q2_roles_that_need_an_ok_are_always_asked_and_say_what_can_happen(self):
        """Q2: an SQL availability group or a role of unknown type is asked for whatever its node does - and the plan says
        per role what this run can do to it (drained with its node / moved by the last step / no step moves it)"""
        ag = [{"type": "SQL Server Availability Group"}]
        parts = {**S2D_VM_PARTS, "roles": part(S2D_VM_PARTS["roles"]["items"] + [
            role("AG1", "S2N1", None, 9999, resources=ag),                 # S2N1 installs: drained
            role("AG2", "S2N3", ["S2N2", "S2N3"], 9999, resources=ag),     # S2N3 untouched, first preferred S2N2: rebalance
            role("X1", "S2N3", ["S2N3"], 130)])}                           # S2N3 untouched, on its first preferred: stays
        values = {**local(64), "restartPending": False}
        ms = with_local(["S2N1", "S2N2", "S2N3"], [local(64), local(64), values])
        touches = {"s2n1": "install", "s2n2": "install", "s2n3": "untouched"}
        fates = {f["role"]: (f["fate"], f["owner"], f["first"]) for f in cluster_run.role_fates(parts, ms, touches, NOW)}
        self.assertEqual(fates, {"AG1": ("drained", "S2N1", None), "AG2": ("rebalance", "S2N3", "S2N2"), "X1": ("stays", "S2N3", None)})
        refused = {r["role"]: r for r in cluster_run.acceptance_refusals(parts, ms, cluster_run.clean_accept(None), touches, NOW)
                   if r["code"] == "role_needs_ok"}
        self.assertEqual(sorted(refused), ["AG1", "AG2", "X1"])  # always asked, also on the node that is not touched
        self.assertIn("on S2N1, which this run may drain: it moves off with the drain and back with Move roles back", refused["AG1"]["message"])
        self.assertIn("would move it to S2N2", refused["AG2"]["message"])
        self.assertIn("no step of this run moves it as planned", refused["X1"]["message"])
        self.assertEqual((refused["AG2"]["fate"], refused["AG2"]["first"]), ("rebalance", "S2N2"))
        # its first preferred owner not Up: no step moves it
        down = {**parts, "nodes": part([node("S2N1"), node("S2N2", 2), node("S2N3")])}
        self.assertEqual({f["role"]: f["fate"] for f in cluster_run.role_fates(down, ms, touches, NOW)}["AG2"], "stays")
        # the node's values stale or unknown: treated as drained (fail safe)
        stale = with_local(["S2N1", "S2N2", "S2N3"], [local(64), local(64), {**values, "readAt": None}])
        self.assertEqual({f["role"]: f["fate"] for f in cluster_run.role_fates(parts, stale, touches, NOW)}["X1"], "drained")
        self.assertEqual({f["role"]: f["fate"] for f in cluster_run.role_fates(parts, ms, None, NOW)}["X1"], "drained")
        # accepted: not refused, still listed in the plan
        ok = cluster_run.clean_accept({"roles": ["ag1", "AG2", "x1"]})
        self.assertEqual([r for r in cluster_run.acceptance_refusals(parts, ms, ok, touches, NOW) if r["code"] == "role_needs_ok"], [])

    def test_a_vm_without_role_needs_an_ok_only_where_the_node_may_restart(self):
        # C5-3: four VMs without a role on S2N3; the OK is asked only when S2N3 may restart
        vms = [{**vm(n, 4), "stopActionName": "save"} for n in ("wks-alpha-001", "srv-beta-001", "srv-gamma-001", "srv-delta-001")]

        def values(pending=False, at=NOW, **extra):
            return {**local(64, vms, at), "restartPending": pending, **extra}

        def asked(touch, value):
            ms = with_local(["S2N1", "S2N2", "S2N3"], [local(64), local(64), value])
            touches = {"s2n1": "install", "s2n2": "install", "s2n3": touch}
            listed = cluster_run.local_vms(S2D_VM_PARTS, ms, touches, NOW)
            refused = cluster_run.acceptance_refusals(S2D_VM_PARTS, ms, cluster_run.clean_accept(None), touches, NOW)
            return listed, sorted(r["vm"] for r in refused if r["code"] == "non_clustered_vm")

        every = sorted(v["name"] for v in vms)
        # not touched (nothing to install, no restart pending, read now): listed as information, nothing asked
        listed, refused = asked("untouched", values())
        self.assertEqual(refused, [])
        self.assertEqual({(v["affected"], v["note"]) for v in listed},
                         {(False, "not affected: the node is not restarted (nothing to install, no restart pending)")})
        self.assertEqual(len(listed), 4)
        # it restarts (updates, or a restart pending): asked for each
        for touch in ("install", "restart_only"):
            listed, refused = asked(touch, values(pending=touch == "restart_only"))
            self.assertEqual(refused, every, touch)
            self.assertTrue(all(v["affected"] and v["note"] is None for v in listed), touch)
        # unknown: the list or the pending restart not known, the inventory stale, its readAt or memory missing - asked
        for touch, value in (("unknown", values(pending=None)),
                             ("untouched", values(at=NOW - timedelta(minutes=cluster_run.LOCAL_MAX_AGE_MINUTES + 1))),
                             ("untouched", {**values(), "readAt": None}),
                             ("untouched", {**values(), "freeMb": None}),
                             (None, values())):
            listed, refused = asked(touch, value)
            self.assertEqual(refused, every, (touch, value.get("readAt")))
            self.assertTrue(all(v["affected"] for v in listed))
        # no touches given (old callers): every node may restart
        ms = with_local(["S2N1", "S2N2", "S2N3"], [local(64), local(64), values()])
        self.assertEqual(len(cluster_run.acceptance_refusals(S2D_VM_PARTS, ms, cluster_run.clean_accept(None))), 4)
        # accepted: nothing asked even where it restarts
        ok = cluster_run.clean_accept({"vms": [f"s2n3/{n}" for n in every]})
        ms = with_local(["S2N1", "S2N2", "S2N3"], [local(64), local(64), values(pending=True)])
        self.assertEqual(cluster_run.acceptance_refusals(S2D_VM_PARTS, ms, ok, {"s2n3": "restart_only"}, NOW), [])

    def test_an_exchange_dag_is_refused(self):
        ms = members(["N1", "N2"])
        ms[0]["local"] = {"exchange": True, "accessPoint": 0}
        ms[1]["local"] = {"exchange": True, "accessPoint": 0}
        codes = [r["code"] for r in cluster_run.dag_refusals(ms, "pretend")]
        self.assertEqual(codes, ["exchange_dag", "no_access_point", "exchange_dag"])
        ms[0]["local"], ms[1]["local"] = {"exchange": False, "accessPoint": 1}, {}
        self.assertEqual(cluster_run.dag_refusals(ms, "pretend"), [])
        self.assertEqual([r["code"] for r in cluster_run.dag_refusals(ms, "confirm")], ["exchange_unknown"])
        self.assertIn("StartDagServerMaintenance", cluster_run.dag_refusals([{"hostname": "N1", "local": {"exchange": True}}], "pretend")[0]["message"])

    def test_what_a_run_does_with_a_node(self):
        self.assertEqual(cluster_run.node_touch(["KB5044281"], {}), "install")
        self.assertEqual(cluster_run.node_touch([], {"restartPending": True}), "restart_only")
        self.assertEqual(cluster_run.node_touch([], {"restartPending": False}), "untouched")
        self.assertEqual(cluster_run.node_touch([], {}), "unknown")
        self.assertEqual(cluster_run.node_touch(None, {"restartPending": False}), "unknown")

    def test_the_drain_gets_the_oks_and_an_untouched_node_nothing(self):
        steps = [{"step": s, "decision": "would_do", "reason": "-", "checks": []} for s in cluster_run.STEPS]
        report = {"stopStep": None, "steps": steps}
        fit = {"node": "S2N3", "ok": True, "value": "fits", "moves": [], "down": [{"vm": "wks-alpha-001", "stopAction": "save", "mb": 1}]}
        roles = [role("AG1", "S2N3", None, 9999, resources=[{"type": "SQL Server Availability Group"}])]
        cluster_run.apply_capacity(report, fit, {"vms": [], "roles": []}, "S2N3", roles)
        self.assertEqual(report["stopStep"], "drain")
        self.assertEqual(report["stopReason"], "VM wks-alpha-001 is no cluster role and is not accepted (stop action: save); "
                                               "role AG1 (SQL Server availability group) needs an OK")
        self.assertEqual([c["id"] for c in steps[1]["checks"]], ["capacity", "accepted_vms", "accepted_roles"])
        ok = {"stopStep": None, "steps": [{"step": "drain", "decision": "would_do", "checks": []}]}
        cluster_run.apply_capacity(ok, {"node": "S2N2", "ok": True, "value": "fits", "moves": []}, {}, "S2N2", [])
        self.assertEqual([c["id"] for c in ok["steps"][0]["checks"]], ["capacity"])  # no VM without role: no extra check
        steps = [{"step": s, "decision": "would_do", "reason": "-", "checks": []} for s in cluster_run.STEPS]
        report = {"stopStep": None, "steps": steps}
        cluster_run.apply_capacity(report, fit, {"vms": ["s2n3/wks-alpha-001"], "roles": ["ag1"]}, "S2N3", roles)
        self.assertIsNone(report["stopStep"])
        self.assertEqual(steps[1]["checks"][1]["value"], "wks-alpha-001 (stop action: save) - accepted")
        # a node that is not touched: its drain is skipped, no capacity or OK is asked
        steps = [{"step": s, "decision": "skip" if s != "precheck" else "would_do", "reason": "-", "checks": []} for s in cluster_run.STEPS]
        report = {"stopStep": None, "steps": steps}
        cluster_run.apply_capacity(report, {"node": "S2N3", "ok": None, "value": "unknown", "moves": []}, {}, "S2N3", roles)
        self.assertIsNone(report["stopStep"])
        self.assertEqual(steps[1]["checks"], [])

    def test_step_labels(self):
        self.assertEqual(cluster_run.STEP_LABELS["failback"], "Move roles back (failback)")
        self.assertEqual(cluster_run.STEPS.index("update_check"), cluster_run.STEPS.index("wait_healthy") + 1)
        # confirmed runs: also the staged steps (install first, then the rolling restarts)
        self.assertEqual(set(cluster_run.STEP_LABELS), set(cluster_run.STEPS) | {"stage_install", "stage_health", "stage_install_all", "stage_health_all",
                                                                                         "pre_script", "post_script"})


class RelatedTests(unittest.TestCase):
    def test_notes(self):
        self.assertEqual(cluster_run.related_note({"relation": "guest", "name": "FSCLU", "nodes": ["fsn1", "fsn2"]}),
                         "guest cluster FSCLU: its nodes (fsn1, fsn2) are VMs on this cluster and move live during this run")
        self.assertEqual(cluster_run.related_note({"relation": "host", "name": "S2DCLU", "nodes": ["fsn1"]}),
                         "host cluster S2DCLU: this cluster's nodes (fsn1) are VMs on it")


if __name__ == "__main__":
    unittest.main()


class RoundFourTests(unittest.TestCase):
    """Round 4: a node that is not touched says so once (C4-2), CPU below one Windows tick (C4-3), the other roles by
    name (C4-5)"""

    def record(self, report):
        import asyncio
        from unittest import mock
        events = []

        async def fake_event(conn, run_id, kind, **kw):
            events.append({"kind": kind, **kw})

        async def fake_capacity(conn, run, node, report):
            return {"node": node["name"], "ok": True, "value": "fits", "moves": []}

        run = {"id": "r1", "settings": "{}", "position": 1, "cluster_name": "S2DCLU", "mode": "pretend"}
        with mock.patch.object(cluster_run, "event", fake_event), mock.patch.object(cluster_run, "node_capacity", fake_capacity), \
                mock.patch.object(cluster_run, "apply_capacity", lambda *a, **k: None):
            asyncio.run(cluster_run.record_report(None, run, {"name": "S2N3", "nodeId": "n3"}, report, 300, None))
        return events

    STEPS = ["precheck", "drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy",
             "update_check", "failback", "rebalance"]

    def untouched_report(self, flag=True):
        steps = [{"step": s, "action": "would check the cluster before touching S2N3" if s == "precheck" else f"would {s} S2N3",
                  "command": f"Do-{s}", "decision": "would_do" if s in ("precheck", "rebalance") else "skip",
                  "reason": "every check passed" if s in ("precheck", "rebalance") else cluster_run.AGENT_UNTOUCHED_REASON,
                  "checks": []} for s in self.STEPS]
        report = {"readMs": 296, "cpuMs": 0, "steps": steps}
        if flag:
            report["untouched"] = True
        return report

    def test_a_node_not_touched_says_so_once_and_its_steps_read_skipped(self):
        for flag in (True, False):  # the round 4 agent's flag, and an older agent's skip reasons
            events = self.record(self.untouched_report(flag))
            head = events[0]
            self.assertEqual(head["result"], "not_touched")
            self.assertEqual(head["message"], "S2N3: not touched: nothing to install, no restart pending (read in 296 ms, agent CPU <16 ms)")
            self.assertTrue(head["detail"]["untouched"])
            steps = {e["step"]: e for e in events[1:]}
            for s in self.STEPS[1:-1]:
                self.assertEqual(steps[s]["message"], "skipped - not touched", s)
                self.assertEqual(steps[s]["detail"]["action"], "skipped - not touched")
                self.assertIsNone(steps[s]["detail"]["command"])
                self.assertTrue(steps[s]["detail"]["untouched"])
                self.assertNotIn("would", steps[s]["message"])
            # C5-2: the round 4 agent's "before touching" line becomes "checks only" (the agent's own text since round 5)
            self.assertEqual(steps["precheck"]["message"], "checks only - the node is not touched")
            self.assertEqual(steps["precheck"]["detail"]["action"], "checks only - the node is not touched")

    def test_the_precheck_of_a_node_not_touched_says_checks_only(self):
        cases = {"would check the cluster before touching S2N3: 16 checks ok": "checks only - the node is not touched: 16 checks ok",
                 "would check the cluster before touching S2N3: 1 of 16 checks failed - Every node is Up: S2N1 Down (expected every node Up)":
                     "checks only - the node is not touched: 1 of 16 checks failed - Every node is Up: S2N1 Down (expected every node Up)",
                 "checks only - the node is not touched: 16 checks ok": "checks only - the node is not touched: 16 checks ok"}
        for before, after in cases.items():
            self.assertEqual(cluster_run.checks_only(before, "S2N3"), after)
        self.assertEqual(cluster_run.checks_only("would check the cluster before touching S2N1: 16 checks ok", "S2N3"),
                         "would check the cluster before touching S2N1: 16 checks ok")  # another node's line: kept
        self.assertEqual(cluster_run.checks_only("would check the cluster before touching S2N30: 16 checks ok", "S2N3"),
                         "would check the cluster before touching S2N30: 16 checks ok")  # a longer name: kept
        self.assertIsNone(cluster_run.checks_only(None, "S2N3"))

    def test_a_touched_node_is_unchanged(self):
        report = self.untouched_report(False)
        report["steps"][1] = {**report["steps"][1], "decision": "would_do", "reason": "the node can be drained"}
        events = self.record(report)
        self.assertEqual(events[0]["result"], "would_complete")
        self.assertIn("every step would run", events[0]["message"])
        self.assertNotIn("untouched", events[0]["detail"])
        self.assertEqual(events[2]["message"], "would drain S2N3")
        self.assertEqual(events[1]["message"], "would check the cluster before touching S2N3")  # C5-2: touched: unchanged
        # a restart-only node: install skipped with another reason - touched
        report = self.untouched_report(False)
        for s in report["steps"]:
            if s["step"] == "install":
                s["reason"] = "none: no approved update is pending; the node restarts because a restart is pending"
            elif s["decision"] == "skip":
                s["decision"], s["reason"] = "would_do", "ok"
        self.assertFalse(cluster_run.is_untouched(report))
        # a node that would stop is never "not touched"
        report = self.untouched_report(False)
        report["stopStep"] = "install"
        self.assertFalse(cluster_run.is_untouched(report))
        self.assertFalse(cluster_run.is_untouched({"steps": []}))

    def test_q1_an_untouched_node_whose_check_fails_stops_the_run(self):
        """Q1: nothing to install and no restart pending, but a cluster check fails on the node: the run stops there (would
        stop), it is not reported as "not touched" and none of its steps reads "skipped - not touched" """
        report = self.untouched_report(True)
        report["steps"][0] = {**report["steps"][0], "decision": "would_stop", "reason": "Every node is Up: S2N1 Paused (expected every node Up)",
                              "action": "checks only - the node is not touched: 1 of 16 checks failed - Every node is Up: S2N1 Paused"}
        for s in report["steps"][1:]:
            s["decision"], s["reason"] = "not_reached", "not reached: the run would stop at precheck"
        report["stopStep"], report["stopReason"] = "precheck", report["steps"][0]["reason"]
        self.assertFalse(cluster_run.is_untouched(report))
        events = self.record(report)
        self.assertEqual(events[0]["result"], "would_stop")
        self.assertIn("a real run would stop at precheck", events[0]["message"])
        self.assertNotIn("untouched", events[0]["detail"])
        for e in events[1:]:
            self.assertNotEqual(e["message"], "skipped - not touched", e["step"])
            self.assertNotIn("ifTouched", {k: v for k, v in e["detail"].items() if v})

    def test_the_diagnostics_text_says_not_touched(self):
        row = ViewTests().row()
        events = json.loads(row["events"])
        events[0]["detail"]["untouched"] = True
        events[0]["detail"]["cpuMs"] = 0
        events.append({"kind": "step", "position": 1, "step": "restart", "attempt": 1, "result": "skip",
                       "detail": {"action": "skipped - not touched", "decision": "skip", "untouched": True,
                                  "reason": cluster_run.AGENT_UNTOUCHED_REASON}})
        row["events"] = json.dumps(events)
        text = cluster_run.as_text(cluster_run.detail_view(row))
        self.assertIn("in 410 ms, agent CPU <16 ms, agent 0.12.2.0\n  not touched: nothing to install, no restart pending", text)
        self.assertIn("[Restart] skip - skipped - not touched", text)

    def test_cpu_below_one_tick(self):
        for ms, want in ((0, "<16 ms"), (15, "<16 ms"), (15.9, "<16 ms"), (16, "16 ms"), (31, "31 ms"), (296, "296 ms"),
                         (None, "-"), (-1, "-"), ("12", "-"), (True, "-")):
            self.assertEqual(cluster_run.cpu_text(ms), want, ms)
        # the run page gets the text for every report, also one stored before round 4
        view = cluster_run.detail_view(ViewTests().row())
        self.assertEqual(view["nodes"][0]["report"]["detail"]["cpuText"], "<16 ms")

    def test_the_other_roles_are_named(self):
        um = {**role("User Manager Group", "S2N3", None, 124), "id": "{6a1b0c2d-0000-4000-8000-000000000001}"}
        sddc = role("SDDC Group", "S2N3", None, 123)
        parts = {"nodes": part([node("S2N1"), node("S2N3")]),
                 "roles": part([role("Cluster Group", "S2N1", None, 1, True), sddc, um, role("VM9", "S2N1")])}
        by = {n["name"]: n for n in cluster_run.plan_order(parts)}
        self.assertEqual(by["S2N3"]["reason"], "no running VM and 2 other roles to move (SDDC Group, User Manager Group); "
                                               "the least to move first")
        self.assertEqual(cluster_run.other_roles_text([sddc]), " and 1 other role to move (SDDC Group)")
        self.assertEqual(cluster_run.other_roles_text([]), " and no other role to move")
        many = [role(n, "X", None, 100) for n in ("fs-d", "FS-A", "fs-c", "fs-b", "fs-e")]
        self.assertEqual(cluster_run.other_roles_text(many), " and 5 other roles to move (FS-A, fs-b, fs-c +2)")
        # a User Manager group without its Id: its name only
        self.assertEqual(cluster_run.role_display(role("User Manager Group", "X", None, 124)), "User Manager Group")


class RoundFiveTests(unittest.TestCase):
    """Round 5: the read's own queries' CPU beside the agent process's, each query's cost (C5-4)"""

    def test_the_costs_of_the_queries_are_kept_typed_and_cut(self):
        sent = [{"query": "local Msvm_MemorySettingData", "rows": 412, "ms": 230, "cpuMs": 187.5, "error": None},
                {"query": "MSCluster_Node", "rows": 3, "ms": 12, "cpuMs": None, "error": "x" * 300},
                {"query": "MSFT_StorageJob", "rows": True, "ms": "4", "cpuMs": -1},
                "junk", {"rows": 1}]
        kept = cluster_run.clean_queries(sent)
        self.assertEqual(kept[0], sent[0])
        self.assertEqual(kept[1]["error"], "x" * 200)
        self.assertEqual(kept[2], {"query": "MSFT_StorageJob", "rows": None, "ms": None, "cpuMs": None, "error": None})
        self.assertEqual(len(kept), 3)
        self.assertIsNone(cluster_run.clean_queries(None))
        self.assertEqual(len(cluster_run.clean_queries([{"query": "q"}] * 500)), cluster_run.MAX_QUERIES)
        self.assertEqual(cluster_run.queries_text(kept), "local Msvm_MemorySettingData 412 rows 230 ms CPU 188 ms, "
                         "MSCluster_Node 3 rows 12 ms CPU - ms (failed), MSFT_StorageJob - rows - ms CPU - ms")
        self.assertIsNone(cluster_run.queries_text(None))

    def test_the_cost_line_names_the_reads_own_cpu_beside_the_process(self):
        self.assertEqual(cluster_run.cost_text({"cpuMs": 359, "queryCpuMs": 62.4}), "agent CPU 359 ms (the read's own queries 62 ms)")
        self.assertEqual(cluster_run.cost_text({"cpuMs": 359, "queryCpuMs": 3}), "agent CPU 359 ms (the read's own queries <16 ms)")
        self.assertEqual(cluster_run.cost_text({"cpuMs": 31}), "agent CPU 31 ms")  # a round 4 agent: as before
        self.assertEqual(cluster_run.cost_text({"cpuMs": 31, "queryCpuMs": True}), "agent CPU 31 ms")

    def test_the_report_event_and_the_diagnostics_carry_them(self):
        report = RoundFourTests().untouched_report()
        report.update({"cpuMs": 359, "queryCpuMs": 62.4,
                       "queries": [{"query": "MSCluster_Node", "rows": 3, "ms": 12, "cpuMs": 15.6, "error": None}]})
        head = RoundFourTests().record(report)[0]
        self.assertTrue(head["message"].endswith("(read in 296 ms, agent CPU 359 ms (the read's own queries 62 ms))"), head["message"])
        self.assertEqual((head["detail"]["queryCpuText"], head["detail"]["queries"][0]["query"]), ("62 ms", "MSCluster_Node"))
        old = RoundFourTests().record(RoundFourTests().untouched_report())[0]
        self.assertEqual((old["detail"]["queryCpuMs"], old["detail"]["queries"]), (None, None))
        self.assertTrue(old["message"].endswith("agent CPU <16 ms)"))

    def test_the_diagnostics_text_lists_the_queries(self):
        row = ViewTests().row()
        events = json.loads(row["events"])
        events[0]["detail"].update({"cpuMs": 359, "queryCpuMs": 62.4, "queries": [
            {"query": "MSCluster_Node", "rows": 3, "ms": 12, "cpuMs": 15.6, "error": None},
            {"query": "local Msvm_MemorySettingData", "rows": 412, "ms": 230, "cpuMs": 46.8, "error": None}]})
        row["events"] = json.dumps(events)
        view = cluster_run.detail_view(row)
        self.assertEqual(view["nodes"][0]["report"]["detail"]["costText"], "agent CPU 359 ms (the read's own queries 62 ms)")
        text = cluster_run.as_text(view)
        self.assertIn("in 410 ms, agent CPU 359 ms (the read's own queries 62 ms), agent 0.12.2.0", text)
        self.assertIn("  queries (2), costliest first: local Msvm_MemorySettingData 412 rows 230 ms CPU 47 ms, "
                      "MSCluster_Node 3 rows 12 ms CPU 16 ms", text)


VM_WORD = __import__("re").compile(r"\bVMs?\b|virtual machine", __import__("re").IGNORECASE)


def strings(value):
    """Every text in a JSON-like value (dict keys are names, not texts)"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from strings(v)


FS_PARTS = {"nodes": part([node("FSN1"), node("FSN2")]),
            "roles": part([role("Cluster Group", "FSN2", None, 1, True), role("FS-DATA", "FSN1", ["FSN1", "FSN2"], 100),
                           role("Available Storage", "FSN2", None, 2, True)])}


def fs_locals(hyper_v=False):
    return {"fsn1": {"hyperV": hyper_v, "vms": [], "freeMb": 12595, "readAt": "2026-12-19T09:00:00Z"},
            "fsn2": {"hyperV": hyper_v, "vms": [], "freeMb": 12595, "readAt": "2026-12-19T09:00:00Z"}}


class RoundSixTests(unittest.TestCase):
    """Round 6: no VM wording on a cluster without Hyper-V (C6-4), the guest cluster note (C6-2), an untouched node's
    moves collapsed (C6-3)"""

    def test_one_place_decides_hyper_v(self):
        self.assertIs(cluster_run.cluster_hyper_v(FS_PARTS, fs_locals(False)), False)
        self.assertIs(cluster_run.cluster_hyper_v(FS_PARTS, fs_locals(True)), True)
        one_unknown = fs_locals(False)
        one_unknown["fsn2"].pop("hyperV")
        self.assertIsNone(cluster_run.cluster_hyper_v(FS_PARTS, one_unknown))      # not reported: not known, never a guess
        self.assertIsNone(cluster_run.cluster_hyper_v(FS_PARTS, {"fsn1": fs_locals()["fsn1"]}))  # a node without agent
        self.assertIsNone(cluster_run.cluster_hyper_v(FS_PARTS, {"fsn1": {"hyperV": "no"}, "fsn2": {"hyperV": False}}))
        self.assertIs(cluster_run.cluster_hyper_v(S2D_PARTS, {}), True)              # a VM role: VMs, whatever was reported
        mixed = fs_locals(False)
        mixed["fsn2"]["hyperV"] = True
        self.assertIs(cluster_run.cluster_hyper_v(FS_PARTS, mixed), True)
        self.assertIsNone(cluster_run.cluster_hyper_v({"nodes": part([])}, {}))

    def test_the_order_reason_without_hyper_v_names_no_vm(self):
        order = {n["name"]: n["reason"] for n in cluster_run.plan_order(FS_PARTS, fs_locals(), None, False)}
        self.assertEqual(order["FSN1"], "1 role to move (FS-DATA); the least to move first")
        self.assertEqual(order["FSN2"], "no role to move; owns the cluster's core group (Cluster Group): last, so that group moves once")
        parts = {**FS_PARTS, "roles": part([role(f"FS-{i}", "FSN1", None, 100) for i in range(5)])}
        self.assertEqual(cluster_run.plan_order(parts, {}, None, False)[1]["reason"],
                         "5 roles to move (FS-0, FS-1, FS-2 +2); the least to move first")
        unknown = {n["name"]: n["reason"] for n in cluster_run.plan_order(FS_PARTS, {}, None, None)}
        self.assertEqual(unknown["FSN1"], "no running VM role (Hyper-V on the nodes not reported) and 1 other role to move (FS-DATA); "
                         "the least to move first")
        # with Hyper-V: as before
        with_hv = {n["name"]: n["reason"] for n in cluster_run.plan_order(FS_PARTS, {}, None, True)}
        self.assertEqual(with_hv["FSN1"], "no running VM and 1 other role to move (FS-DATA); the least to move first")
        self.assertEqual(cluster_run.plan_order(FS_PARTS, {}), cluster_run.plan_order(FS_PARTS, {}, None, True))

    def test_the_capacity_without_hyper_v_names_no_vm(self):
        members = [{"hostname": "FSN1.example.test", "local": fs_locals()["fsn1"]},
                   {"hostname": "FSN2.example.test", "local": fs_locals()["fsn2"]}]
        fits = cluster_run.capacity(FS_PARTS, members)
        self.assertEqual([f["value"] for f in fits], ["FSN1: no Hyper-V: memory not needed for moves",
                                                      "FSN2: no Hyper-V: memory not needed for moves"])
        self.assertTrue(all(f["ok"] is True for f in fits))
        check = cluster_run.capacity_check(fits[0], False)
        self.assertEqual(check["label"], "Fits on the others (checked by the server)")
        self.assertFalse([t for t in strings(check) if VM_WORD.search(t)])
        # not known (one node did not report Hyper-V): the capacity is checked - its memory/VMs missing is never fine
        members[1]["local"] = {"vms": [], "freeMb": 1, "readAt": "2026-12-19T09:00:00Z"}
        self.assertIsNot(cluster_run.capacity(FS_PARTS, members)[0]["value"], "FSN1: no Hyper-V: memory not needed for moves")

    def round5_report(self):
        """A round 5 agent's report of a node without Hyper-V (its texts as that agent wrote them)"""
        return {"steps": [
            {"step": "precheck", "decision": "would_do", "checks": [
                {"id": "node_memory", "label": "This node's VMs and memory were read (for the capacity check)",
                 "reads": "Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem",
                 "value": "no Hyper-V: memory not needed for moves", "expected": "read", "ok": True},
                {"id": "nodes_up", "label": "Every node is Up", "reads": "MSCluster_Node.State", "value": "FSN1 Up, FSN2 Up",
                 "expected": "every node Up", "ok": True}]},
            {"step": "drain", "decision": "would_do", "details": ["role FS-DATA -> FSN2 (preferred owners: FSN1, FSN2)"], "checks": [
                {"id": "non_clustered_vms", "label": "Running VMs that are no cluster role (a drain never moves them)",
                 "reads": "Msvm_ComputerSystem (running) without a VM role (MSCluster_ResourceGroup type 111), "
                          "Msvm_VirtualSystemSettingData.AutomaticShutdownAction",
                 "value": "none", "expected": "none - or each accepted by an admin (they go down with the restart)", "ok": None}]}],
            "log": ["2026-12-19T09:00:00Z [info] pretend FSN1: node values - memory 12595 of 16384 MB free; 0 VM(s): ; "
                    "PowerShell: full language mode; Hyper-V no; build 20348.2849",
                    "2026-12-19T09:00:00Z [info] pretend FSN1 precheck: check node_memory = no Hyper-V: memory not needed for moves "
                    "(expected read; reads Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem) -> ok",
                    "2026-12-19T09:00:00Z [info] pretend FSN1 drain: check non_clustered_vms = none (expected none - or each "
                    "accepted by an admin (they go down with the restart); reads Msvm_ComputerSystem (running) ...) -> info"]}

    def test_a_round_5_agents_report_without_hyper_v_loses_its_vm_wording(self):
        report = self.round5_report()
        cluster_run.no_hyper_v_texts(report)
        hits = [t for t in strings(report) if VM_WORD.search(t) or "Msvm_" in t]
        self.assertEqual(hits, [])
        memory = report["steps"][0]["checks"][0]
        self.assertEqual((memory["label"], memory["value"], memory["ok"]),
                         ("Hyper-V on this node (memory for moves)", "no Hyper-V: memory not needed for moves", True))
        self.assertEqual([c["id"] for c in report["steps"][1]["checks"]], [])
        self.assertEqual(report["steps"][0]["checks"][1]["value"], "FSN1 Up, FSN2 Up")   # other checks unchanged
        self.assertIn("MB free; PowerShell: full language mode; Hyper-V no;", report["log"][0])
        self.assertEqual(len(report["log"]), 2)

    def test_record_report_applies_it_only_to_a_node_without_hyper_v(self):
        import asyncio
        from unittest import mock
        for node_hyper_v, cleaned in ((False, True), (True, False), (None, False)):
            events = []

            async def fake_event(conn, run_id, kind, **kw):
                events.append({"kind": kind, **kw})

            async def fake_capacity(conn, run, node, report, value=node_hyper_v):
                return {"node": node["name"], "ok": True, "value": "fits", "moves": [], "nodeHyperV": value,
                        "hyperV": value}

            run = {"id": "r1", "settings": "{}", "position": 1, "cluster_name": "FSCLU", "mode": "pretend"}
            with mock.patch.object(cluster_run, "event", fake_event), mock.patch.object(cluster_run, "node_capacity", fake_capacity):
                asyncio.run(cluster_run.record_report(None, run, {"name": "FSN1", "nodeId": "n1"}, self.round5_report(), 300, None))
            texts = [t for e in events for t in strings(e)]
            self.assertEqual(not any(VM_WORD.search(t) or "Msvm_" in t for t in texts), cleaned, node_hyper_v)

    def test_the_drain_capacity_check_without_hyper_v(self):
        report = {"steps": [{"step": "drain", "decision": "would_do", "checks": []}]}
        fit = {"node": "FSN1", "ok": True, "value": "FSN1: no Hyper-V: memory not needed for moves", "down": [], "hyperV": False}
        cluster_run.apply_capacity(report, fit, {"vms": [], "roles": []}, "FSN1", [])
        self.assertEqual([c["label"] for c in report["steps"][0]["checks"]], ["Fits on the others (checked by the server)"])
        self.assertFalse([t for t in strings(report) if VM_WORD.search(t)])

    # --- C6-2 ---
    def guest(self, hosts, nodes=("fsn1", "fsn2")):
        return {"relation": "guest", "name": "FSCLU", "nodes": list(nodes), "hostOf": hosts}

    ORDER = [{"name": "S2N1", "restarts": True}, {"name": "S2N2", "restarts": False}, {"name": "S2N3", "restarts": False}]

    def note(self, rel):
        cluster_run.guest_moves(rel, self.ORDER)
        return cluster_run.related_note(rel)

    def test_a_guest_cluster_moves_live_only_when_its_host_is_drained(self):
        self.assertEqual(self.note(self.guest({"fsn1": "S2N2", "fsn2": "s2n3.example.test"})),
                         "guest cluster FSCLU: its nodes (fsn1, fsn2) are VMs on this cluster - not moved: no node that hosts "
                         "them (S2N2, s2n3.example.test) is touched")
        self.assertEqual(self.note(self.guest({"fsn1": "S2N1", "fsn2": "S2N1"})),
                         "guest cluster FSCLU: its nodes (fsn1, fsn2) are VMs on this cluster and move live during this run")
        rel = self.guest({"fsn1": "S2N1", "fsn2": "S2N3"})
        self.assertEqual(self.note(rel), "guest cluster FSCLU: its nodes (fsn1, fsn2) are VMs on this cluster - fsn1 move live "
                         "during this run; fsn2 not moved (their host is not touched)")
        self.assertEqual((rel["moving"], rel["staying"], rel["hosts"]), (["fsn1"], ["fsn2"], {"fsn1": "S2N1", "fsn2": "S2N3"}))
        self.assertNotIn("hostOf", rel)

    def test_a_host_not_known_is_treated_as_moving(self):
        for hosts, moving in ((None, ["fsn1", "fsn2"]), ({}, ["fsn1", "fsn2"]), ({"fsn1": None, "fsn2": "S2N2"}, ["fsn1"]),
                              ({"fsn1": "S2N9", "fsn2": "S2N2"}, ["fsn1"])):
            rel = self.guest(hosts)
            self.note(rel)
            self.assertEqual(rel["moving"], moving, hosts)
        # a node whose restart is not known (restarts not False) is a drain
        rel = self.guest({"fsn1": "S2N1", "fsn2": "S2N1"})
        cluster_run.guest_moves(rel, [{"name": "S2N1"}])
        self.assertEqual(rel["moving"], ["fsn1", "fsn2"])

    def test_a_run_stored_before_round_6_keeps_its_note(self):
        self.assertEqual(cluster_run.related_note({"relation": "guest", "name": "FSCLU", "nodes": ["fsn1"]}),
                         "guest cluster FSCLU: its nodes (fsn1) are VMs on this cluster and move live during this run")
        self.assertEqual(cluster_run.related_note({"relation": "host", "name": "S2DCLU", "nodes": ["fsn1"]}),
                         "host cluster S2DCLU: this cluster's nodes (fsn1) are VMs on it")

    # --- C6-3 ---
    def untouched_with_moves(self):
        report = RoundFourTests().untouched_report(True)
        for s in report["steps"]:
            if s["step"] == "drain":
                s["details"] = ["VM VM1, 8 GB -> S2N1 (preferred owners: S2N3, S2N1)",
                                "VM VMX (not a cluster role): not moved by the drain - goes down with the restart (stop action: save)"]
                s["checks"] = [{"id": "csv_owner", "label": "CSVs owned by S2N3", "reads": "x", "value": "none", "expected": "-", "ok": None}]
            if s["step"] == "failback":
                s["details"] = ["VM VM1 would move back to S2N3"]
        return report

    def test_an_untouched_nodes_moves_are_collapsed(self):
        events = RoundFourTests().record(self.untouched_with_moves())
        steps = {e["step"]: e["detail"] for e in events[1:]}
        for name in ("drain", "failback"):
            self.assertIsNone(steps[name]["details"], name)
            self.assertIsNone(steps[name]["checks"], name)
            self.assertEqual(steps[name]["action"], "skipped - not touched")
        self.assertEqual(steps["drain"]["ifTouched"]["details"][1],
                         "VM VMX (not a cluster role): not moved by the drain - goes down with the restart (stop action: save)")
        self.assertEqual(steps["drain"]["ifTouched"]["checks"][0]["id"], "csv_owner")
        self.assertEqual(steps["failback"]["ifTouched"], {"details": ["VM VM1 would move back to S2N3"]})
        self.assertIsNone(steps["restart"]["ifTouched"])                # nothing to hide
        visible = [t for name, d in steps.items() for k, v in d.items() if k != "ifTouched" for t in strings(v)]
        self.assertFalse([t for t in visible if "goes down" in t or "would move back" in t or "->" in t])
        # a touched node keeps them visible
        report = self.untouched_with_moves()
        report.pop("untouched")
        report["steps"][1]["decision"] = "would_do"
        touched = {e["step"]: e["detail"] for e in RoundFourTests().record(report)[1:]}
        self.assertEqual(len(touched["drain"]["details"]), 2)
        self.assertIsNone(touched["drain"].get("ifTouched"))

    def test_copy_as_text_says_nothing_moves(self):
        row = ViewTests().row()
        events = json.loads(row["events"])
        events[0]["detail"]["untouched"] = True
        events[2] = {"kind": "step", "position": 1, "step": "drain", "attempt": 1, "result": "skip",
                     "detail": {"action": "skipped - not touched", "decision": "skip", "untouched": True, "details": None,
                                "checks": None, "ifTouched": {"details": ["VM VM1 -> S2N1", "VM VMX ... goes down with the restart"],
                                                              "checks": [{"id": "csv_owner"}]}}}
        row["events"] = json.dumps(events)
        text = cluster_run.as_text(cluster_run.detail_view(row))
        self.assertIn("  [Drain] skip - skipped - not touched\n      nothing moves: the node is not touched (3 lines of what it "
                      "would do if it were touched: collapsed on the run page)", text)
        self.assertNotIn("goes down", text)
        self.assertNotIn("VM1 ->", text)

    def test_copy_as_text_of_a_run_without_hyper_v_names_no_vm(self):
        row = ViewTests().row()
        plan = cluster_run.plan_order(FS_PARTS, fs_locals(), None, False)
        for i, n in enumerate(plan):
            n["nodeId"] = f"n{i}"
        row["plan"] = json.dumps(plan)
        report = self.round5_report()
        cluster_run.no_hyper_v_texts(report)
        events = [{"kind": "report", "position": 1, "node": "FSN1", "result": "not_touched", "message": "m",
                   "detail": {"readMs": 300, "cpuMs": 10, "agentVersion": "0.12.1.116", "untouched": True, "log": report["log"]}}]
        events += [{"kind": "step", "position": 1, "step": s["step"], "attempt": 1, "result": s["decision"], "detail": s}
                   for s in report["steps"]]
        row["events"] = json.dumps(events)
        row["settings"] = json.dumps({"related": [{"relation": "host", "name": "S2DCLU", "nodes": ["FSN1", "FSN2"],
                                                   "note": cluster_run.related_note({"relation": "host", "name": "S2DCLU",
                                                                                     "nodes": ["FSN1", "FSN2"]})}]})
        text = cluster_run.as_text(cluster_run.detail_view(row))
        lines = [ln for ln in text.splitlines() if VM_WORD.search(ln) or "Msvm_" in ln]
        # the one exception: the host cluster note (this cluster's nodes are VMs on the S2D cluster)
        self.assertEqual(lines, ["  host cluster S2DCLU: this cluster's nodes (FSN1, FSN2) are VMs on it"])
