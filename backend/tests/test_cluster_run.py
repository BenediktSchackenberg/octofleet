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
            "resources": resources or []}


S2D_PARTS = {
    "nodes": part([node("S2N1"), node("S2N2"), node("S2N3")]),
    "roles": part([role("Cluster Group", "S2N1", None, 1, True), role("VM1", "S2N2", ["S2N2", "S2N3"]),
                   role("VM2", "S2N2", ["S2N1", "S2N2"])]),
    "disks": part([{"name": "S2N1", "total": 6, "maintenance": 0}, {"name": "S2N2", "total": 6, "maintenance": 0},
                   {"name": "S2N3", "total": 6, "maintenance": 0}]),
}


def members(names, run_version=2):
    return [{"nodeId": f"00000000-0000-0000-0000-00000000000{i}", "hostname": f"{n}.example.test", "agentVersion": "0.12.2.0",
             "cluster": {"runVersion": run_version}} for i, n in enumerate(names, 1)]


class OrderTests(unittest.TestCase):
    def test_no_roles_first_preferred_owners_last(self):
        order = cluster_run.plan_order(S2D_PARTS)
        # S2N3: nothing; S2N1 and S2N2 are each one role's first preferred owner - S2N1 owns fewer roles now (the core
        # group does not count), so it goes first
        self.assertEqual([n["name"] for n in order], ["S2N3", "S2N1", "S2N2"])
        self.assertEqual([n["position"] for n in order], [1, 2, 3])
        self.assertEqual(order[0]["reason"], "owns no role and is no role's first preferred owner")
        self.assertEqual(order[2]["preferredOf"], ["VM1"])
        self.assertIn("first preferred owner of 1 role(s) (VM1)", order[2]["reason"])
        self.assertIn("owns 2 now", order[2]["reason"])

    def test_file_server_cluster_node_one_last(self):
        parts = {"nodes": part([node("FSN1"), node("FSN2")]),
                 "roles": part([role("FS-DATA", "FSN1", ["FSN1", "FSN2"], 100)])}
        order = cluster_run.plan_order(parts)
        self.assertEqual([n["name"] for n in order], ["FSN2", "FSN1"])
        self.assertEqual(order[1]["tier"], 2)

    def test_owners_before_preferred_owners_and_core_groups_do_not_count(self):
        parts = {"nodes": part([node("A"), node("B"), node("C")]),
                 "roles": part([role("Cluster Group", "A", ["A"], 1, True), role("R1", "B", []), role("R2", "C", ["C"])])}
        self.assertEqual([n["name"] for n in cluster_run.plan_order(parts)], ["A", "B", "C"])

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
        self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"]), mode="confirm")[0], ["mode_not_available"])
        self.assertEqual(self.codes(S2D_PARTS, members(["S2N1", "S2N2", "S2N3"]), mode="x")[0], ["mode", "mode_not_available"])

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
        self.assertIn("Node FSN2 (1/2) - read at 2026-12-17T09:00:00Z, in 410 ms, agent CPU 12 ms, agent 0.12.2.0", text)
        self.assertIn("      ok   nodes_up: FSN1 Up, FSN2 Up (expected every node Up; reads MSCluster_Node.State)", text)
        self.assertIn("      > Suspend-ClusterNode -Name 'FSN2' -Drain -Wait", text)
        self.assertIn("Node FSN1 (2/2) - not evaluated", text)

    def test_versions(self):
        self.assertEqual(cluster_run.versions(cluster_run.detail_view(self.row())),
                         {"agents": {"FSN2": "0.12.2.0"}, "runProtocol": 2})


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
        self.assertIn("S2N2: 2 running VM(s), 24.0 GB fit", fits["S2N2"]["value"])

    def test_does_not_fit(self):
        # S2N2's 48 GB VM: S2N1 has 40 - 4 GB, S2N3 20 - 4 GB
        fits = self.fits([local(40), local(64, [vm("VM1", 48)]), local(20)])
        self.assertIs(fits["S2N2"]["ok"], False)
        self.assertIn("VM1 (48.0 GB) does not fit", fits["S2N2"]["value"])
        self.assertIn("S2N1 40.0 GB, S2N3 20.0 GB", fits["S2N2"]["value"])

    def test_the_vms_fit_one_by_one_not_only_in_sum(self):
        # 2 x 20 GB from S2N3: 26 + 26 GB free, each takes one (sum 40 < 44, and each fits only once per node)
        fits = self.fits([local(26), local(26), local(64, [vm("VM3", 20), vm("VMX", 20)])])
        self.assertIs(fits["S2N3"]["ok"], True)
        self.assertEqual(sorted(m["to"] for m in fits["S2N3"]["moves"]), ["S2N1", "S2N2"])
        fits = self.fits([local(26), local(20), local(64, [vm("VM3", 20), vm("VMX", 20)])])
        self.assertIs(fits["S2N3"]["ok"], False)

    def test_off_vms_need_nothing_and_an_unmatched_vm_counts_as_moving(self):
        fits = self.fits([local(10), local(10), local(64, [vm("OFFVM", 64, running=False), vm("LOCALVM", 4)])])
        self.assertIs(fits["S2N3"]["ok"], True)
        self.assertIn("counted as moving, no VM role found: LOCALVM", fits["S2N3"]["value"])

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


class RelatedTests(unittest.TestCase):
    def test_notes(self):
        self.assertEqual(cluster_run.related_note({"relation": "guest", "name": "FSCLU", "nodes": ["fsn1", "fsn2"]}),
                         "guest cluster FSCLU: its nodes (fsn1, fsn2) are VMs on this cluster and move live during this run")
        self.assertEqual(cluster_run.related_note({"relation": "host", "name": "S2DCLU", "nodes": ["fsn1"]}),
                         "host cluster S2DCLU: this cluster's nodes (fsn1) are VMs on it")


if __name__ == "__main__":
    unittest.main()
