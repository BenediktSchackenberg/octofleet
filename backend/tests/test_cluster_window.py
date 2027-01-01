"""Installs on a failover cluster node only in a maintenance window, one node of a cluster at a time (cluster_window):
the window's schedule, the decision and its reason, the lock per cluster, what the console gets."""
import asyncio
import inspect
import json
import unittest
from datetime import datetime, time

import cluster_window as cw

S2D = {"member": True, "state": "member", "name": "CLU-S2D", "nodes": ["NODE-A", "NODE-B"], "s2d": True}
UNKNOWN = {"member": True, "state": "unknown", "name": None, "nodes": [], "error": "the cluster service (ClusSvc) runs"}
NODE = "6b1f2a52-9a55-4c53-9d1b-0d8d6c1e0a11"
# Saturday 12 December 2026, 23:30 local
SAT_2330 = datetime(2026, 12, 12, 23, 30)


def window(name="Night", days=(1, 2, 3, 4, 5, 6, 7), start=time(22, 0), end=time(6, 0), now=SAT_2330, wid="w1"):
    return {"id": wid, "name": name, "days_of_week": list(days), "start_time": start, "end_time": end,
            "timezone": "UTC", "local_now": now}


def sddc_group(state=0, health=2, perf=2, resources=True):
    """The S2D Health Service's group as the lab read it (2026-12-20): GroupType 123 with the performance history disk,
    Health (Health Service) and SDDC Management"""
    names = {-1: "Unknown", 0: "Online", 1: "Offline", 2: "Failed", 4: "Pending"}
    rnames = {2: "Online", 3: "Offline", 4: "Failed", 129: "Online pending"}
    return {"name": "SDDC Group", "type": 123, "isCore": True, "state": state, "stateName": names[state], "resources": [
        {"name": "Cluster Virtual Disk (ClusterPerformanceHistory)", "type": "Physical Disk", "state": perf, "stateName": rnames[perf]},
        {"name": "Health", "type": "Health Service", "state": health, "stateName": rnames[health]},
        {"name": "SDDC Management", "type": "SDDC Management", "state": 2, "stateName": "Online"}] if resources else None}


def fault(severity, name="Microsoft.Health.FaultType.Volume.Capacity", description="LabVol1"):
    """A Health Service fault as the agent reports it (MSFT_StorageDiagnoseResult; invented object names)"""
    return {"name": name, "faultId": "{f1}", "severity": severity, "severityName": str(severity), "blocks": False,
            "reason": "-", "description": description, "location": None, "recommendedActions": []}


def _parts(at="2026-12-19T20:16:00+00:00", nodes=None, maintenance=(0, 0, 0), jobs=(), vds=None, s2d=True, roles=None,
           faults=()):
    """A 3-node S2D cluster's parts as last read (invented names): healthy unless told otherwise"""
    nodes = nodes or [("LABN1", 0, 0), ("LABN2", 0, 0), ("LABN3", 0, 0)]
    states = {0: "Up", 1: "Down", 2: "Paused"}
    parts = {"nodes": {"ok": True, "at": at, "items": [{"name": n, "state": st, "stateName": states[st], "drain": d} for n, st, d in nodes]}}
    if s2d:
        parts["disks"] = {"ok": True, "at": at, "items": [{"name": n, "total": 4, "maintenance": m} for (n, _, _), m in zip(nodes, maintenance)]}
        parts["jobs"] = {"ok": True, "at": at, "items": [{"name": j, "stateName": "Suspended", "running": False} for j in jobs]}
        parts["virtualDisks"] = {"ok": True, "at": at, "items": vds if vds is not None else [
            {"name": "ClusterPerformanceHistory", "health": 0, "healthName": "Healthy", "statusCodes": [2]},
            {"name": "LabVol1", "health": 0, "healthName": "Healthy", "statusCodes": [2]}]}
        parts["roles"] = {"ok": True, "at": at, "items": roles if roles is not None else [sddc_group()]}
        parts["faults"] = {"ok": True, "at": at, "items": list(faults)}
    return parts


# C8-11: an S2D cluster's installs go only through cluster runs by default; the window tests below switched it off
RUNS_ONLY_OFF = {"on": False, "by": "admin", "at": "2026-12-20T08:00:00+00:00", "reason": "installs in the night window"}
HEALTHY = {"id": "c8d10000-0000-4000-8000-000000000001", "s2d": True, "parts": _parts(), "last_run": None,
           "runs_only": RUNS_ONLY_OFF}


class FakeConn:
    def __init__(self, windows=(), busy=None, run=None, health=HEALTHY):
        self.windows = list(windows) if windows is not None else None
        self.busy = busy
        self.run = run
        self.health = health
        self.locks = []
        self.busy_args = None

    async def fetch(self, sql, *args):
        assert sql == cw.NODE_WINDOWS_SQL and args == (NODE,)
        assert self.windows is not None, "the windows are not read"
        return self.windows

    async def execute(self, sql, *args):
        assert "pg_advisory_xact_lock" in sql
        self.locks.append(args[0])

    async def fetchrow(self, sql, *args):
        if sql == cw.RUN_HOLD_SQL:
            assert args == (NODE,)
            return self.run
        if sql == cw.HEALTH_SQL:
            assert args == (NODE,)
            return self.health
        assert sql == cw.BUSY_PEER_SQL
        self.busy_args = args
        return self.busy


def gate(conn, cluster):
    return asyncio.run(cw.gate(conn, NODE, cluster))


class ScheduleTests(unittest.TestCase):
    def test_inside_and_outside_a_day_window(self):
        self.assertTrue(cw.is_open([6], time(9), time(17), datetime(2026, 12, 12, 12, 0)))
        self.assertFalse(cw.is_open([6], time(9), time(17), datetime(2026, 12, 12, 18, 0)))
        # Friday is not a day of it
        self.assertFalse(cw.is_open([6], time(9), time(17), datetime(2026, 12, 11, 12, 0)))

    def test_the_end_second_counts_to_its_end(self):
        # an all-day window is open in the last second of the day too, and a window is closed right after its end second
        day = datetime(2026, 12, 12, 23, 59, 59, 500000)
        self.assertTrue(cw.is_open([6], time(0), time(23, 59, 59), day))
        self.assertTrue(cw.is_open([5], time(22), time(6), datetime(2026, 12, 12, 6, 0, 0, 999999)))
        self.assertFalse(cw.is_open([5], time(22), time(6), datetime(2026, 12, 12, 6, 0, 1)))
        self.assertEqual(cw.open_stretch([(None, time(0), time(23, 59, 59), day)]), cw.WINDOW_HORIZON)

    def test_past_midnight_belongs_to_the_day_it_starts(self):
        # Saturday 22:00 - Sunday 06:00: Sunday 02:00 is open, Monday 02:00 is not (it started Sunday, not listed)
        self.assertTrue(cw.is_open([6], time(22), time(6), datetime(2026, 12, 13, 2, 0)))
        self.assertFalse(cw.is_open([6], time(22), time(6), datetime(2026, 12, 14, 2, 0)))
        # Monday 02:00 belongs to Sunday (7)
        self.assertTrue(cw.is_open([7], time(22), time(6), datetime(2026, 12, 14, 2, 0)))
        self.assertFalse(cw.is_open([6], time(22), time(6), datetime(2026, 12, 12, 12, 0)))

    def test_every_day_when_none(self):
        self.assertTrue(cw.is_open(None, time(0), time(23, 59, 59), SAT_2330))


class GateTests(unittest.TestCase):
    def test_not_a_cluster_node_never_waits(self):
        conn = FakeConn()
        self.assertIsNone(gate(conn, None))
        self.assertIsNone(gate(conn, {"member": False, "state": "none"}))
        self.assertEqual(conn.locks, [])

    def test_no_window_applies(self):
        detail = gate(FakeConn([]), S2D)
        self.assertEqual(detail["reason"], "cluster_maintenance_window")
        self.assertEqual(detail["wait"], cw.NO_WINDOW)
        self.assertEqual(detail["cluster"], "CLU-S2D")
        self.assertEqual(detail["windows"], [])

    def test_unknown_state_counts_as_a_cluster_node(self):
        detail = gate(FakeConn([]), UNKNOWN)
        self.assertEqual((detail["wait"], detail["cluster_state"], detail["cluster"]), (cw.NO_WINDOW, "unknown", None))

    def test_windows_apply_but_none_is_open(self):
        closed = window(start=time(1), end=time(4))
        detail = gate(FakeConn([closed]), S2D)
        self.assertEqual(detail["wait"], cw.WINDOW_CLOSED)
        self.assertEqual(detail["windows"], [{"id": "w1", "name": "Night"}])

    def test_open_window_and_no_other_node_installs(self):
        conn = FakeConn([window()])
        self.assertIsNone(gate(conn, S2D))
        # the cluster's lock, by its name in lower case; the busy check without this node
        self.assertEqual(conn.locks, ["octofleet-cluster-install:clu-s2d"])
        self.assertEqual(conn.busy_args[:2], (NODE, "clu-s2d"))
        self.assertEqual(set(conn.busy_args[2]), set(cw.INSTALL_TYPES))

    def test_a_cluster_run_holds_every_install_but_its_node_at_its_install_step(self):
        run = {"id": "r1", "ending": False, "current_node_id": "other-node", "current_step": "install", "phase": "execute", "run_when": "window"}
        detail = gate(FakeConn([window()], run=run), S2D)
        self.assertEqual((detail["wait"], detail["run_id"]), (cw.CLUSTER_RUN, "r1"))
        # this node, but not yet at its install step (draining): held too, even with an open window and forced
        here = {**run, "current_node_id": NODE, "current_step": "drain"}
        self.assertEqual(gate(FakeConn([window()], run=here), S2D)["wait"], cw.CLUSTER_RUN)
        self.assertEqual(asyncio.run(cw.gate(FakeConn(None, run=here), NODE, S2D, forced=True))["wait"], cw.CLUSTER_RUN)
        self.assertEqual(gate(FakeConn([window()], run={**here, "current_step": "install", "phase": "confirm", "run_when": "window"}), S2D)["wait"], cw.CLUSTER_RUN)
        # at its install step: the normal rules (an open window, no other node installing)
        installing = {**here, "current_step": "install", "phase": "execute", "run_when": "window"}
        self.assertIsNone(gate(FakeConn([window()], run=installing), S2D))
        self.assertEqual(gate(FakeConn([window(start=time(1), end=time(4))], run=installing), S2D)["wait"], cw.WINDOW_CLOSED)

    def test_c8_11_windows_updates_only_through_cluster_runs(self):
        """Decided 2026-12-23: the default on every cluster - an update outside a run waits, a forced one too, saying how to
        get one; an admin can opt out per cluster (audited, cluster_run.set_runs_only)"""
        for health in ({**HEALTHY, "runs_only": None}, {**HEALTHY, "runs_only": {"on": None}}, {**HEALTHY, "runs_only": {"on": True}},
                       {**HEALTHY, "s2d": False, "parts": _parts(s2d=False), "runs_only": None}):
            for forced in (False, True):
                conn = FakeConn([window()], health=health)
                detail = asyncio.run(cw.gate(conn, NODE, S2D, forced=forced))
                self.assertEqual((detail["wait"], detail.get("forced", False)), (cw.RUNS_ONLY, forced))
                self.assertIn("only through a cluster run: start one", detail["message"])
                self.assertIsNone(conn.busy_args, "no busy check: nothing goes")
        # opted out: the windows decide
        self.assertIsNone(gate(FakeConn([window()], health=HEALTHY), S2D))
        self.assertEqual(gate(FakeConn([], health=HEALTHY), S2D)["wait"], cw.NO_WINDOW)
        # the run's own install step goes (its node, its install step) - the run is how updates go
        run = {"id": "r1", "ending": False, "current_node_id": NODE, "current_step": "install", "phase": "execute", "run_when": "window"}
        self.assertIsNone(gate(FakeConn([window()], run=run, health={**HEALTHY, "runs_only": None}), S2D))

    def test_software_needs_no_cluster_run_and_never_goes_with_one(self):
        """Decided 2026-12-23: cluster runs install Windows updates and nothing else. Software keeps every other rule"""
        def software(conn, forced=False):
            return asyncio.run(cw.gate(conn, NODE, S2D, forced=forced, updates=False))
        default = {**HEALTHY, "runs_only": None}
        self.assertIsNone(software(FakeConn([window()], health=default)))
        self.assertIsNone(software(FakeConn(None, health=default), forced=True))
        self.assertEqual(software(FakeConn([], health=default))["wait"], cw.NO_WINDOW)
        self.assertEqual(software(FakeConn([window()], busy={"id": "x", "hostname": "NODE-B"}, health=default))["wait"], cw.NODE_BUSY)
        self.assertEqual(software(FakeConn([window()], health={**default, "last_run": RUN_LEFT}))["wait"], cw.CLUSTER_NOT_HEALTHY)
        run = {"id": "r1", "ending": False, "current_node_id": NODE, "current_step": "install", "phase": "execute", "run_when": "window"}
        for forced in (False, True):
            self.assertEqual(software(FakeConn([window()], run=run, health=default), forced)["wait"], cw.CLUSTER_RUN)

    def test_one_poll_decides_updates_and_software_apart(self):
        async def poll():
            gates = cw.Gates(FakeConn([window()], health={**HEALTHY, "runs_only": None}), NODE, S2D)
            return [await gates.wait(False, updates) for updates in (True, False, True)]
        first, software, again = asyncio.run(poll())
        self.assertEqual((first["wait"], software), (cw.RUNS_ONLY, None))
        self.assertIs(first, again)

    def test_c8_12_the_lock_comes_before_the_run_check(self):
        """C8-12: the gate takes the cluster's install lock before it reads for a run (a start holds it until its run is
        in): the first statement is the lock"""
        order = []

        class Watch(FakeConn):
            async def execute(self, sql, *args):
                order.append("lock")
                await super().execute(sql, *args)

            async def fetchrow(self, sql, *args):
                order.append("run" if sql == cw.RUN_HOLD_SQL else "health" if sql == cw.HEALTH_SQL else "busy")
                return await super().fetchrow(sql, *args)
        asyncio.run(cw.gate(Watch([window()]), NODE, S2D))
        self.assertEqual(order, ["lock", "run", "health", "busy"])

    def test_another_node_of_the_cluster_installs(self):
        detail = gate(FakeConn([window()], busy={"id": "x", "hostname": "NODE-B"}), S2D)
        self.assertEqual(detail["wait"], cw.NODE_BUSY)
        self.assertEqual(detail["busy_node"], "NODE-B")

    def test_forced_needs_no_window_but_waits_for_another_node(self):
        # an admin started it outside a window: the windows are not read, the busy check still runs
        conn = FakeConn(None)
        self.assertIsNone(asyncio.run(cw.gate(conn, NODE, S2D, forced=True)))
        self.assertEqual(conn.locks, ["octofleet-cluster-install:clu-s2d"])
        detail = asyncio.run(cw.gate(FakeConn(None, busy={"id": "x", "hostname": "NODE-B"}), NODE, S2D, forced=True))
        self.assertEqual((detail["wait"], detail["busy_node"], detail["forced"]), (cw.NODE_BUSY, "NODE-B", True))

    def test_unknown_cluster_without_a_name_has_no_peers(self):
        conn = FakeConn([window()], busy={"id": "x", "hostname": "NODE-B"})
        self.assertIsNone(gate(conn, UNKNOWN))
        self.assertEqual(conn.locks, [])


class ConsoleTests(unittest.TestCase):
    def test_public_while_waiting(self):
        detail = {"reason": cw.REASON, "wait": cw.NO_WINDOW}
        row = cw.public({"id": 1, "status": "pending", "waiting_reason": cw.REASON, "waiting_detail": json.dumps(detail),
                         "waiting_checked_at": "x"}, ("pending",))
        self.assertEqual(row["waiting_detail"], detail)
        self.assertNotIn("waiting_checked_at", row)

    def test_public_after_it_started(self):
        row = cw.public({"status": "queued", "waiting_reason": cw.REASON, "waiting_detail": "{}"}, ("pending",))
        self.assertIsNone(row["waiting_reason"])
        self.assertIsNone(row["waiting_detail"])

    def test_install_types(self):
        for t in ("install_package", "uninstall_package", "update_package", "patch_install"):
            self.assertTrue(cw.is_install(t))
        for t in ("run", "script", "reboot", "patch_scan", "inventory"):
            self.assertFalse(cw.is_install(t))

    def test_a_server_built_install_script_is_an_install(self):
        # smart install and the software baselines write their Chocolatey install as a script with the mark
        marked = cw.mark_install({"command": "choco install demo-pkg -y"})
        self.assertEqual(marked["command"], "choco install demo-pkg -y")
        for t in ("run", "script"):
            self.assertTrue(cw.is_install(t, marked))
        # a user's script is not held: no mark, a mark that is not true, or another job type
        self.assertFalse(cw.is_install("run", {"command": "choco install demo-pkg -y"}))
        self.assertFalse(cw.is_install("run", {"command": "x", "install": "true"}))
        self.assertFalse(cw.is_install("run", None))
        self.assertFalse(cw.is_install("inventory", marked))
        # a service reconcile installs its required packages: marked only when it has some
        definition = {"serviceDefinition": {"requiredPackages": ["demo-pkg"]}}
        self.assertTrue(cw.is_install("service_reconcile", cw.mark_install(definition, True)))
        self.assertFalse(cw.is_install("service_reconcile", cw.mark_install(definition, False)))

    def test_the_busy_check_counts_marked_scripts(self):
        self.assertIn("j.command_data -> 'install' = 'true'::jsonb", cw.BUSY_PEER_SQL)
        self.assertIn("('run', 'script', 'service_reconcile')", cw.BUSY_PEER_SQL)

    def test_due_condition(self):
        self.assertIn("ji.waiting_reason IS NULL", cw.due_sql("ji"))
        self.assertIn(f"{cw.RECHECK_SECONDS} seconds", cw.due_sql("ji"))


if __name__ == "__main__":
    unittest.main()


# --- Auto-Fix: the remediation poll on a cluster node (whatever the rule's "maintenance window only" says) ---

class _PollConn:
    def __init__(self, jobs, cluster):
        self.jobs, self.cluster = jobs, cluster
        self.claimed = []
        self.transactions = 0

    async def fetchrow(self, query, *args):
        return {"id": NODE}

    async def fetch(self, query, *args):
        return self.jobs

    async def fetchval(self, query, *args):
        if "SELECT cluster FROM system_current" in query:
            return json.dumps(self.cluster) if self.cluster else None
        self.claimed.append(args[0])
        return args[0]

    def transaction(self):
        conn = self

        class _T:
            async def __aenter__(self):
                conn.transactions += 1

            async def __aexit__(self, *exc):
                return False
        return _T()


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class _A:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return _A()


def remediation_job(job_id, window_only=False):
    return {"id": job_id, "maintenance_window_only": window_only, "software_name": "7-Zip", "software_version": "15.14",
            "cve_id": "CVE-2026-1", "cve_ids": ["CVE-2026-1"], "fix_method": "winget", "fix_command": None,
            "winget_id": "7zip.7zip", "architecture": None, "package_name": "7-Zip"}


class RemediationPollTests(unittest.TestCase):
    def poll(self, conn, gate_answer):
        from unittest import mock

        from routers import remediation as router
        marked = []

        async def gate(c, node, cluster, forced=False, updates=True):
            assert updates is False, "Auto-Fix updates software, never Windows"
            return gate_answer(forced) if callable(gate_answer) else gate_answer

        async def mark(c, table, item, detail, node, hostname=None, resource_id=None, extra=None):
            marked.append((table, item, detail["wait"]))

        async def no_window(*a, **k):
            raise AssertionError("the rule's own window check is not used for a cluster node")
        with mock.patch.object(router, "get_pool", return_value=_Pool(conn)), \
                mock.patch.object(router.cluster_window, "gate", gate), \
                mock.patch.object(router.cluster_window, "mark_waiting", mark), \
                mock.patch.object(router, "is_in_maintenance_window", no_window):
            answer = asyncio.run(router.get_pending_remediation_jobs("win-node-a"))
        return answer, marked

    def test_cluster_node_outside_a_window_gets_nothing(self):
        conn = _PollConn([remediation_job(1), remediation_job(2, window_only=True)], S2D)
        answer, marked = self.poll(conn, {"reason": cw.REASON, "wait": cw.NO_WINDOW})
        self.assertEqual(answer, {"jobs": [], "count": 0})
        self.assertEqual(marked, [("remediation_jobs", 1, "no_window"), ("remediation_jobs", 2, "no_window")])
        self.assertEqual(conn.claimed, [])

    def test_cluster_node_in_its_window_gets_every_fix(self):
        conn = _PollConn([remediation_job(1), remediation_job(2, window_only=True)], S2D)
        answer, marked = self.poll(conn, None)
        self.assertEqual([j["jobId"] for j in answer["jobs"]], [1, 2])
        self.assertEqual(marked, [])
        self.assertEqual(conn.claimed, [1, 2])
        # the decision and the claims in one transaction (the cluster's lock is held until the claims)
        self.assertEqual(conn.transactions, 1)

    def test_a_fix_an_admin_started_needs_no_window(self):
        forced = {**remediation_job(2), "forced_at": "2026-12-13T12:00:00Z"}
        conn = _PollConn([remediation_job(1), forced], S2D)
        answer, marked = self.poll(conn, lambda is_forced: None if is_forced else {"reason": cw.REASON,
                                                                                    "wait": cw.NO_WINDOW})
        self.assertEqual([j["jobId"] for j in answer["jobs"]], [2])
        self.assertEqual(marked, [("remediation_jobs", 1, "no_window")])


# --- R3-2 (decided 2026-12-19): the poll answer says whether a run of the node's cluster is active ---

class _RunConn:
    def __init__(self, row=None, error=None):
        self.row, self.error, self.sql = row, error, None

    async def fetchrow(self, sql, *args):
        self.sql = sql
        if self.error:
            raise self.error
        return self.row


def test_r3_2_the_agent_is_told_about_any_active_run_of_its_cluster():
    import asyncio

    import cluster_run
    conn = _RunConn({"id": "11111111-2222-3333-4444-555555555555", "mode": "pretend"})
    assert asyncio.run(cw.agent_run_state(conn, "n1")) == {
        "active": True, "runId": "11111111-2222-3333-4444-555555555555", "mode": "pretend"}
    # every mode (no "mode <> 'pretend'"), the states of an active run, every member of the cluster
    assert "pretend" not in conn.sql and "failover_cluster_nodes" in conn.sql
    assert all(f"'{state}'" in conn.sql for state in cluster_run.ACTIVE_STATES)
    assert asyncio.run(cw.agent_run_state(_RunConn(None), "n1")) == {"active": False}
    # not read: never "no run"
    assert asyncio.run(cw.agent_run_state(_RunConn(error=RuntimeError("db gone")), "n1")) == \
        {"active": None, "error": "not read"}


# --- R3-4 (decided 2026-12-19): how long the node's windows stay open from now ---

def _at(h, m=0, s=0, day=17):
    return datetime(2026, 12, day, h, m, s)  # Thursday 17 December 2026


def test_r3_4_time_left_in_one_window():
    from datetime import timedelta
    assert cw.left_at(None, time(8), time(12), _at(10)) == timedelta(hours=2, seconds=1)
    assert cw.left_at(None, time(22), time(6), _at(23)) == timedelta(hours=7, seconds=1)  # past midnight
    assert cw.left_at(None, time(22), time(6), _at(5)) == timedelta(hours=1, seconds=1)
    assert cw.left_at(None, time(8), time(12), _at(13)) is None
    assert cw.left_at([1, 2, 3], time(8), time(12), _at(10)) is None  # Thursday is not one of its days


def test_r3_4_windows_that_follow_each_other_count_as_one_stretch():
    from datetime import timedelta
    all_day = (None, time(0), time(23, 59, 59), _at(20))
    assert cw.open_stretch([all_day]) == cw.WINDOW_HORIZON
    evening, night = (None, time(20), time(23, 59, 59), _at(21)), (None, time(0), time(2), _at(21))
    assert cw.open_stretch([evening, night]) == timedelta(hours=5, seconds=1)
    # a gap of a minute is no break, five minutes is
    assert cw.open_stretch([(None, time(8), time(9, 59), _at(9)), (None, time(10), time(11), _at(9))]) == timedelta(hours=2, seconds=1)
    assert cw.open_stretch([(None, time(8), time(10), _at(9)), (None, time(10, 5), time(11), _at(9))]) == timedelta(hours=1, seconds=1)
    assert cw.open_stretch([(None, time(8), time(10), _at(11))]) is None and cw.open_stretch([]) is None


# === C8-14 (lab 2026-12-19): the gate holds every node's installs while the cluster is not healthy ===
# Tonight: the run drained node 3, stopped at maintenance_on (21:22:52 CET), node 3 stayed Paused with its disks going
# into maintenance; the inventory the server had was read at 21:16 (every node Up); at 21:23:09 the gate released
# node 1's waiting install. With the hold it stays held, with the reason.
RUN_LEFT = {"id": "72528602-0000-4000-8000-000000000000", "state": "failed", "outcome": "failed", "step": "maintenance_on",
            "finished_at": "2026-12-19T20:22:52+00:00", "cleared_at": None, "nodes": ["LABN3"]}


class HoldTests(unittest.TestCase):
    def test_tonight_a_failed_run_after_its_drain_holds_node_1s_install(self):
        conn = FakeConn([window()], health={**HEALTHY, "last_run": RUN_LEFT})
        detail = gate(conn, S2D)
        self.assertEqual(detail["wait"], cw.CLUSTER_NOT_HEALTHY)
        self.assertEqual(detail["problems"], [{"c": "run_left", "run_id": RUN_LEFT["id"], "state": "failed", "step": "maintenance_on",
                                               "nodes": "LABN3", "at": "2026-12-19T20:22:52+00:00"}])
        self.assertEqual(detail["as_of"], "2026-12-19T20:16:00+00:00")
        # held before any window or busy check (C8-12: the cluster's lock is taken first, before the run check), a forced
        # install neither goes
        self.assertEqual(conn.locks, ["octofleet-cluster-install:clu-s2d"])
        self.assertIsNone(conn.busy_args)
        forced = asyncio.run(cw.gate(FakeConn(None, health={**HEALTHY, "last_run": RUN_LEFT}), NODE, S2D, forced=True))
        self.assertEqual((forced["wait"], forced["forced"]), (cw.CLUSTER_NOT_HEALTHY, True))

    def test_a_read_after_the_run_decides(self):
        later = "2026-12-19T20:40:00+00:00"
        # node 3 still Paused, its disks in maintenance, the repair Suspended, a virtual disk Degraded: held for those
        paused = _parts(at=later, nodes=[("LABN1", 0, 0), ("LABN2", 0, 0), ("LABN3", 2, 2)], maintenance=(0, 0, 4), jobs=("LabVol1-Repair",),
                        vds=[{"name": "LabVol1", "health": 1, "healthName": "Warning", "statusCodes": [3]}])
        problems, as_of = cw.health_problems(True, paused, RUN_LEFT)
        self.assertEqual([p["c"] for p in problems], ["node", "maintenance", "jobs", "virtual_disks"])
        self.assertEqual((problems[0]["node"], problems[0]["state"], problems[1]["count"]), ("LABN3", "Paused", 4))
        self.assertEqual(as_of, later)
        # back: every node Up, storage healthy, read after the run -> released
        self.assertEqual(cw.health_problems(True, _parts(at=later), RUN_LEFT), ([], later))
        # one part read after the run, another before: not known that the node is back
        mixed = _parts(at=later)
        mixed["jobs"]["at"] = "2026-12-19T20:10:00+00:00"
        self.assertEqual([p["c"] for p in cw.health_problems(True, mixed, RUN_LEFT)[0]], ["run_left"])

    def test_c9_4_maintenance_by_the_disks_codes_not_by_a_round_8_agents_flags(self):
        # the 09:49 lab state as a round 8 agent sent it: node 2's disks [53270] (0xD016 In Maintenance Mode) with
        # maintenance false and a count of 0 - held for 4 disks in maintenance, by the codes
        parts = _parts(maintenance=(0, 0, 0))
        parts["disks"]["items"][1]["disks"] = [{"name": "Msft Virtual Disk", "health": 1, "statusCodes": [53270], "maintenance": False}
                                               for _ in range(4)]
        problems, _ = cw.health_problems(True, parts)
        self.assertEqual([(p["c"], p.get("count")) for p in problems], [("maintenance", 4)])
        # round 8's wrong code (0xD012 is MSFT_Disk's "No Media") is no maintenance code
        for d in parts["disks"]["items"][1]["disks"]:
            d["statusCodes"] = [0xD012]
        self.assertEqual(cw.health_problems(True, parts)[0], [])

    def test_c8_8_the_health_service_holds_the_installs(self):
        for group, expected in [
            (sddc_group(health=4), "Health Failed"),
            (sddc_group(state=4), "SDDC Group Pending"),
            (sddc_group(perf=4), "Cluster Virtual Disk (ClusterPerformanceHistory) Failed"),
            (sddc_group(perf=129), "Cluster Virtual Disk (ClusterPerformanceHistory) Online pending"),
            (sddc_group(resources=False), "SDDC Group: resources not read"),
        ]:
            problems, _ = cw.health_problems(True, _parts(roles=[group]))
            self.assertEqual(problems, [{"c": "health_service", "state": expected}])
        self.assertEqual(cw.health_problems(True, _parts(roles=[]))[0], [{"c": "health_service", "state": "no SDDC Group"}])
        # roles not read: unknown is never healthy
        unread = _parts()
        unread["roles"] = {"ok": False, "error": "timed out"}
        self.assertEqual([p["c"] for p in cw.health_problems(True, unread)[0]], ["unknown"])
        # not S2D: no Health Service to check, roles not needed
        self.assertEqual(cw.health_problems(False, _parts(s2d=False))[0], [])

    def test_q1_an_error_or_critical_health_fault_holds_the_installs_a_warning_does_not(self):
        # the faults page's example (capacity, PerceivedSeverity 5 "Warning"), Information..Major: shown, not held
        for severity in (2, 3, 4, 5):
            self.assertEqual(cw.health_problems(True, _parts(faults=[fault(severity)]))[0], [], severity)
        # 6 Critical/Error, 7 Fatal, 0 Unknown, undocumented, none: held - by the code, never the agent's flag or text
        for severity in (6, 7, 0, 1, 8, 65535, None, "6", True):
            problems, _ = cw.health_problems(True, _parts(faults=[fault(4), {**fault(severity, "Microsoft.Health.FaultType.PhysicalDisk.FailedMedia", "Disk 1003"), "blocks": False}]))
            self.assertEqual([p["c"] for p in problems], ["health_faults"], severity)
            self.assertEqual(problems[0]["count"], 1)
            self.assertIn("Microsoft.Health.FaultType.PhysicalDisk.FailedMedia (Disk 1003)", problems[0]["faults"])
        # the faults not read (an older agent, Diagnose failed): unknown is never healthy
        unread = _parts()
        del unread["faults"]
        self.assertEqual(cw.health_problems(True, unread)[0], [{"c": "unknown", "part": "faults"}])
        failed = _parts()
        failed["faults"] = {"ok": False, "error": "Diagnose did not answer within 20 s"}
        self.assertEqual(cw.health_problems(True, failed)[0], [{"c": "unknown", "part": "faults"}])
        # no S2D: no Health Service, no faults part needed
        self.assertEqual(cw.health_problems(False, _parts(s2d=False))[0], [])

    def test_q2_no_performance_history_disk_is_information(self):
        # Stop-ClusterPerformanceHistory removes the disk: the group and Health Online - not held
        group = sddc_group()
        group["resources"] = [r for r in group["resources"] if r["type"] != "Physical Disk"]
        self.assertEqual(cw.health_problems(True, _parts(roles=[group]))[0], [])
        # without its Health resource: held
        no_health = sddc_group()
        no_health["resources"] = [r for r in no_health["resources"] if r["type"] == "SDDC Management"]
        self.assertEqual(cw.health_problems(True, _parts(roles=[no_health]))[0],
                         [{"c": "health_service", "state": "SDDC Group: no Health Service resource"}])

    def test_an_admin_clears_the_runs_hold_but_not_the_clusters_state(self):
        cleared = {**RUN_LEFT, "cleared_at": "2026-12-19T20:30:00+00:00"}
        self.assertEqual(cw.health_problems(True, _parts(), cleared), ([], "2026-12-19T20:16:00+00:00"))
        paused = _parts(nodes=[("LABN1", 0, 0), ("LABN2", 0, 0), ("LABN3", 2, 2)])
        self.assertEqual([p["c"] for p in cw.health_problems(True, paused, cleared)[0]], ["node"])

    def test_a_run_that_touched_no_node_or_finished_holds_nothing(self):
        self.assertEqual(cw.health_problems(True, _parts(), {**RUN_LEFT, "nodes": []})[0], [])
        self.assertEqual(cw.health_problems(True, _parts(), {**RUN_LEFT, "state": "finished"})[0], [])
        self.assertEqual(cw.health_problems(True, _parts(), {**RUN_LEFT, "state": "stopped"})[0][0]["c"], "run_left")

    def test_each_unhealthy_state_holds(self):
        cases = {
            "node": _parts(nodes=[("LABN1", 0, 0), ("LABN2", 1, 0), ("LABN3", 0, 0)]),
            "draining": _parts(nodes=[("LABN1", 0, 1), ("LABN2", 0, 0), ("LABN3", 0, 0)]),
            "maintenance": _parts(maintenance=(0, 1, 0)),
            "jobs": _parts(jobs=("Repair",)),
            "virtual_disks": _parts(vds=[{"name": "V", "health": 0, "healthName": "Healthy", "statusCodes": [3]}]),
        }
        for code, parts in cases.items():
            self.assertEqual([p["c"] for p in cw.health_problems(True, parts)[0]], [code], code)

    def test_unknown_is_never_healthy(self):
        no_jobs = _parts()
        del no_jobs["jobs"]
        self.assertEqual(cw.health_problems(True, no_jobs)[0], [{"c": "unknown", "part": "jobs"}])
        failed = _parts()
        failed["virtualDisks"] = {"ok": False, "error": "timed out"}
        self.assertEqual(cw.health_problems(True, failed)[0], [{"c": "unknown", "part": "virtualDisks"}])
        self.assertEqual(cw.health_problems(None, _parts(s2d=False))[0], [{"c": "s2d_unknown"}])
        # a cluster without S2D: only its nodes are read
        self.assertEqual(cw.health_problems(False, _parts(s2d=False))[0], [])
        # no cluster inventory at all for the node: held
        detail = gate(FakeConn([window()], health=None), S2D)
        self.assertEqual((detail["wait"], detail["problems"]), (cw.CLUSTER_NOT_HEALTHY, [{"c": "unknown", "part": "inventory"}]))

    def test_the_runs_own_install_step_is_not_held_by_the_drained_node(self):
        # its node is drained and its storage in maintenance by design: the run's own install goes (window permitting)
        installing = {"id": "r1", "ending": False, "current_node_id": NODE, "current_step": "install", "phase": "execute", "run_when": "window"}
        sick = {**HEALTHY, "parts": _parts(nodes=[("LABN1", 0, 0), ("LABN2", 0, 0), ("LABN3", 2, 2)], maintenance=(0, 0, 4))}
        self.assertIsNone(gate(FakeConn([window()], run=installing, health=sick), S2D))

    def test_the_same_query_by_cluster_for_the_cluster_page(self):
        self.assertIn("WHERE c.id = $1::uuid", cw.HEALTH_BY_CLUSTER_SQL)
        self.assertNotIn("failover_cluster_nodes m", cw.HEALTH_BY_CLUSTER_SQL)


# === C8-15: a fresh cluster read after a run's changes; how old the read is ===
class _RefreshConn:
    def __init__(self, open_=False, node=None, fail=False):
        self.open, self.node, self.fail, self.sql, self.args = open_, node, fail, [], []

    def transaction(self):
        conn = self

        class _Tx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return _Tx()

    async def fetchval(self, sql, *args):
        import cluster_run_steps as steps
        assert sql == steps.REFRESH_OPEN_SQL and args[1] == "cluster-run"
        if self.fail:
            raise RuntimeError("db gone")
        return self.open

    async def fetchrow(self, sql, *args):
        import cluster_run_steps as steps
        assert sql == steps.REFRESH_NODE_SQL
        self.args.append(args)
        return self.node

    async def execute(self, sql, *args):
        self.sql.append((sql, args))


RUN = {"id": "r1", "cluster_id": "c1", "cluster_name": "LABCLU"}


class RefreshTests(unittest.TestCase):
    def test_another_node_reads_the_cluster_after_a_change(self):
        import cluster_run_steps as steps
        conn = _RefreshConn(node={"id": "11111111-1111-4111-8111-111111111111", "hostname": "LABN1"})
        avoid = "33333333-3333-4333-8333-333333333333"
        self.assertIsNotNone(asyncio.run(steps.queue_refresh(conn, RUN, "drain", avoid=[avoid])))
        # never the node the run works on (its agent runs one job at a time), only agents seen lately
        self.assertEqual([str(a) for a in conn.args[0][1]], [avoid])
        self.assertEqual(conn.args[0][2], steps.REFRESH_SEEN_MINUTES)
        job_sql, job_args = conn.sql[0]
        self.assertIn("'inventory'", job_sql)
        self.assertEqual((job_args[3], job_args[4], job_args[1]), ("11111111-1111-4111-8111-111111111111", "cluster-run",
                                                                   "Cluster read (LABCLU) after drain"))
        self.assertEqual(conn.sql[1][1][2], "11111111-1111-4111-8111-111111111111")

    def test_one_open_read_at_a_time_none_without_a_node_and_never_a_failure(self):
        import cluster_run_steps as steps
        self.assertIsNone(asyncio.run(steps.queue_refresh(_RefreshConn(open_=True), RUN, "resume")))
        none = _RefreshConn(node=None)
        self.assertIsNone(asyncio.run(steps.queue_refresh(none, RUN, "resume")))
        self.assertEqual(none.sql, [])
        self.assertIsNone(asyncio.run(steps.queue_refresh(_RefreshConn(fail=True), RUN, "the run's end")))

    def test_the_read_after_a_step_avoids_the_node_the_run_goes_to_next(self):
        import cluster_run_steps as steps
        plan = json.dumps([{"nodeId": "n1"}, {"nodeId": "n2"}, {"nodeId": "n3"}])
        self.assertEqual(steps.next_node_id({"plan": plan, "position": 1}), "n2")
        self.assertIsNone(steps.next_node_id({"plan": plan, "position": 3}))
        src = inspect.getsource(steps.on_step_result)
        self.assertIn('avoid=[node["nodeId"], next_node_id(run)]', src)

    def test_every_changing_step_counts_as_a_change(self):
        import cluster_run_steps as steps
        self.assertEqual(cw.changing_steps(), [*steps.CHANGING, "stage_install", "stage_install_all"])
        self.assertIn("e.kind = 'install' AND e.result = 'released'", cw.CHANGED_SINCE_SQL)
        self.assertIn("r.mode <> 'pretend'", cw.CHANGED_SINCE_SQL)


class _HoldPageConn:
    def __init__(self, row, since):
        self.row, self.since, self.args = row, since, None

    async def fetchrow(self, sql, *args):
        if sql == cw.HEALTH_BY_CLUSTER_SQL:
            return self.row
        assert sql == cw.CHANGED_SINCE_SQL
        self.args = args
        return self.since


def test_c8_15_the_cluster_page_says_how_old_the_read_is_and_that_a_run_changed_it_since():
    from datetime import timezone
    since = {"run_id": "72528602-0000-4000-8000-000000000000", "at": datetime(2026, 12, 19, 20, 22, 51, tzinfo=timezone.utc),
             "step": "drain", "node": "LABN3"}
    page = asyncio.run(cw.cluster_hold(_HoldPageConn({**HEALTHY, "last_run": None}, since), "c1"))
    assert page["as_of"] == "2026-12-19T20:16:00+00:00" and page["held"] is False
    assert page["changedSince"] == {"runId": since["run_id"], "at": "2026-12-19T20:22:51+00:00", "step": "drain", "node": "LABN3"}
    conn = _HoldPageConn({**HEALTHY, "last_run": None}, None)
    assert asyncio.run(cw.cluster_hold(conn, "c1"))["changedSince"] is None
    # changes are looked for after the read the decision is made on
    assert conn.args[1] == datetime(2026, 12, 19, 20, 16, tzinfo=timezone.utc)
