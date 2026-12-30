"""Confirmed cluster runs (cluster_run_steps): the order of the steps, the settings a run keeps, the agent's step result,
the time limits, that a cluster job is never handed out twice, and the refusals that only a run that changes needs."""
import asyncio
import json
import uuid

import pytest

import cluster_run
import cluster_run_steps as steps
import job_types
import job_upkeep


def run(position, step, nodes=3):
    return {"position": position, "current_step": step, "plan": json.dumps([{"name": f"N{i}"} for i in range(1, nodes + 1)]),
            "settings": "{}"}


def test_every_node_takes_every_step_in_the_manual_order_then_the_rebalance():
    order = steps.steps_of(run(1, "drain", 2))
    assert order[:9] == [(1, s) for s in ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume",
                                          "wait_healthy", "update_check", "failback")]
    assert order[9] == (2, "drain") and order[-1] == (2, "rebalance") and len(order) == 19
    assert steps.next_step(run(1, "failback", 2)) == (2, "drain")
    assert steps.next_step(run(1, "wait_healthy", 2)) == (1, "update_check")
    assert steps.next_step(run(1, "update_check", 2)) == (1, "failback")
    assert steps.next_step(run(2, "failback", 2)) == (2, "rebalance")
    assert steps.next_step(run(2, "rebalance", 2)) is None
    # the order follows the manual scripts: drain before storage maintenance, the health wait and the update check
    # before the roles move back
    names = [s for _, s in order[:9]]
    assert names.index("drain") < names.index("maintenance_on") < names.index("install") < names.index("restart")
    assert names.index("maintenance_off") < names.index("resume") < names.index("wait_healthy") < names.index("update_check") \
        < names.index("failback")


def test_only_the_health_wait_and_the_update_check_run_without_a_click_in_the_background():
    assert set(steps.NODE_STEPS + (steps.FINAL_STEP,) + steps.SCRIPT_STEPS) - set(steps.CHANGING) == {"wait_healthy", "update_check"}
    assert set(steps.BACKGROUND) == {"wait_healthy", "update_check", "stage_health"}
    assert steps.DEFAULT_TIMEOUTS["update_check"] == 30
    assert "cluster_cancel" in job_types.SERVER_ONLY_TYPES


def test_kb_ids_the_update_check_looks_for():
    assert [k for k in ("KB5044281", "kb5044099", "Cumulative Update", "KB12", "KB5044281x") if steps.KB_RE.match(k)] == \
        ["KB5044281", "kb5044099"]


class _Conn:
    def __init__(self, row):
        self.row, self.calls = row, 0

    async def fetchrow(self, sql, *args):
        self.calls += 1
        return self.row


def test_a_job_that_changes_the_node_waits_while_the_node_is_in_a_run():
    asyncio.run(_hold_case())


async def _hold_case():
    import cluster_window
    busy = _Conn({"id": "11111111-1111-1111-1111-111111111111", "cluster_name": "CLU-S2D", "current_step": "wait_healthy",
                   "current_node_id": "44444444-4444-4444-4444-444444444444",
                   "current_instance": "33333333-3333-3333-3333-333333333333"})
    hold = await cluster_window.run_node_hold(busy, "22222222-2222-2222-2222-222222222222", "powershell")
    assert hold["wait"] == "cluster_run_node" and hold["message"] == "a cluster run of its cluster is active" and hold["step"] == "wait_healthy"
    for kind in ("run", "script", None, "restart-agent", "service_reconcile"):
        assert (await cluster_window.run_node_hold(busy, "2", kind)) is not None
    # read-only jobs and the run's own jobs are never held (no query either)
    calls = busy.calls
    for kind in ("inventory", "patch_scan", "cluster_pretend", "cluster_step", "cluster_cancel", "patch_install"):
        assert (await cluster_window.run_node_hold(busy, "2", kind)) is None
    assert busy.calls == calls
    assert (await cluster_window.run_node_hold(_Conn(None), "2", "powershell")) is None
    # R3-5: any node of the cluster, any mode - the query joins the cluster's members and does not filter the mode
    assert "failover_cluster_nodes" in cluster_window.RUN_NODE_SQL and "pretend" not in cluster_window.RUN_NODE_SQL
    assert "pretend" not in cluster_window.RUN_HOLD_SQL
    at = await cluster_window.run_node_hold(_Conn({**busy.row, "current_node_id": "22222222-2222-2222-2222-222222222222"}),
                                            "22222222-2222-2222-2222-222222222222", "run")
    assert at["atNode"] is True and at["message"] == "node is in a cluster run"
    other = await cluster_window.run_node_hold(_Conn({**busy.row, "current_node_id": "33333333-3333-3333-3333-333333333333"}),
                                               "22222222-2222-2222-2222-222222222222", "run")
    assert other["atNode"] is False and other["message"] == "a cluster run of its cluster is active"
    # the run's own pre/post script (its current job instance) goes; any other instance waits
    assert (await cluster_window.run_node_hold(busy, "2", "powershell", "33333333-3333-3333-3333-333333333333")) is None
    assert (await cluster_window.run_node_hold(busy, "2", "powershell", "44444444-4444-4444-4444-444444444444")) is not None


def test_the_settings_a_run_keeps_and_their_limits():
    kept = steps.run_settings({}, {"nodeMinutes": 15}, 3)
    assert kept["maxRetriesPerNode"] == 0 and kept["maxFailedNodes"] == 0  # CAU's defaults
    assert kept["timeouts"] == steps.DEFAULT_TIMEOUTS and kept["nodeMinutes"] == 15
    kept = steps.run_settings({"maxRetriesPerNode": 2, "maxFailedNodes": 2}, {}, 3)
    assert (kept["maxRetriesPerNode"], kept["maxFailedNodes"]) == (2, 2)
    for bad in ({"maxRetriesPerNode": -1}, {"maxRetriesPerNode": 6}, {"maxRetriesPerNode": True}, {"maxRetriesPerNode": "1"},
                {"maxFailedNodes": 3}):
        with pytest.raises(ValueError):
            steps.run_settings(bad, {}, 3)
    # a 2-node cluster: never both nodes failed
    with pytest.raises(ValueError):
        steps.run_settings({"maxFailedNodes": 2}, {}, 2)


def test_time_limits_have_defaults_and_unknown_ones_are_ignored():
    limits = steps.timeouts({"timeouts": {"drain": 45, "nonsense": 1}})
    assert limits["drain"] == 45 and "nonsense" not in limits and limits["wait_healthy"] == 60


def test_the_step_result_is_the_last_line_of_its_kind():
    result = {"kind": "cluster_step_result", "step": "drain", "result": "done"}
    stdout = "=== CLUSTER ===\nnoise\n" + json.dumps({"kind": "other"}) + "\n" + json.dumps(result) + "\n{broken"
    assert steps.parse_step_result(stdout) == result
    assert steps.parse_step_result("no json") is None and steps.parse_step_result(None) is None


def test_boot_times():
    assert steps._parse_time("2026-12-17T09:00:00Z").isoformat() == "2026-12-17T09:00:00+00:00"
    assert steps._parse_time("2026-12-17T09:00:00").tzinfo is not None
    assert steps._parse_time("yesterday") is None and steps._parse_time(None) is None


def test_manual_commands_from_a_report():
    assert steps._manual_from({"manualContinue": ["a"], "manualRollback": ["b"]}) == {"manualContinue": ["a"], "manualRollback": ["b"]}
    assert steps._manual_from(None) == {"manualContinue": [], "manualRollback": []}


def test_cluster_jobs_are_server_only_and_never_handed_out_twice():
    for kind in cluster_run.JOB_TYPES:
        assert kind in job_types.SERVER_ONLY_TYPES
        with pytest.raises(ValueError):
            job_types.check_command_type(kind)
        # the job upkeep puts queued jobs back to pending - never a cluster run's: a step must not run twice
        assert f"'{kind}'" in job_upkeep.QUEUED_RESET_SQL
    assert "NOT IN ('cluster_pretend', 'cluster_step')" in job_upkeep.QUEUED_RESET_SQL
    # the cluster's pre/post scripts are powershell jobs marked with the run
    assert "command_data ? 'clusterRunId'" in job_upkeep.QUEUED_RESET_SQL


def test_the_modes_this_version_starts_and_the_agent_protocol_they_need():
    assert cluster_run.AVAILABLE_MODES == ("pretend", "confirm", "auto")
    # round 10 (Q1, Q3, Q5): every mode needs protocol 9 - a round 9 agent reads no Health Service faults and would go on
    # over an Error/Critical one, in pretend runs too
    assert cluster_run.MODE_PROTOCOL == {"pretend": 9, "confirm": 9, "auto": 9}


def test_every_mode_needs_protocol_9(monkeypatch):
    monkeypatch.setattr(cluster_run.cluster_setting, "detail", lambda: True)
    parts = {"nodes": {"ok": True, "items": [{"name": "A", "state": 0}, {"name": "B", "state": 0}]},
             "roles": {"ok": True, "items": []}}
    order = [{"name": "A"}, {"name": "B"}]
    known = {"exchange": False, "accessPoint": 1}
    members = [{"hostname": "a", "nodeId": "1", "cluster": {"runVersion": 4}, "local": known},
               {"hostname": "b", "nodeId": "2", "cluster": {"runVersion": 9}, "local": known}]
    codes = lambda mode: [r["code"] for r in cluster_run.refusals({"s2d": False}, parts, members, [dict(n) for n in order], mode)]  # noqa: E731
    assert codes("pretend") == ["agent_too_old"]
    assert codes("confirm") == ["agent_too_old"]
    # whether the cluster opted in is checked with the database (cluster_run.preview), not here
    assert codes("auto") == ["agent_too_old"]
    # round 7: a protocol 5 agent (no cluster checks before every drain, no cumulative list) is too old
    members[0]["cluster"] = {"runVersion": 5}
    assert codes("confirm") == ["agent_too_old"] and codes("auto") == ["agent_too_old"]
    # round 8 (C8-13): a protocol 6 agent refuses maintenance_on after every drain on Windows Server 2019+ - too old
    members[0]["cluster"] = {"runVersion": 6}
    assert codes("confirm") == ["agent_too_old"] and codes("auto") == ["agent_too_old"]
    # round 9 (C9-4): a protocol 7 agent has the wrong storage maintenance codes - too old for pretend runs as well
    members[0]["cluster"] = {"runVersion": 7}
    assert codes("confirm") == ["agent_too_old"] and codes("auto") == ["agent_too_old"] and codes("pretend") == ["agent_too_old"]
    # round 10 (Q1): a protocol 8 agent reads no Health Service faults - too old for every mode
    members[0]["cluster"] = {"runVersion": 8}
    assert codes("confirm") == ["agent_too_old"] and codes("auto") == ["agent_too_old"] and codes("pretend") == ["agent_too_old"]
    members[0]["cluster"] = {"runVersion": 9}
    assert codes("confirm") == [] and codes("auto") == [] and codes("pretend") == []


def test_the_health_wait_settings_have_defaults_and_limits():
    assert steps.health_wait({}) == {"minWaitSeconds": 60, "healthyReads": 3, "readIntervalSeconds": 30, "stuckMinutes": 20}
    own = steps.health_wait({"healthWait": {"minWaitSeconds": 120, "healthyReads": 5, "readIntervalSeconds": 4,
                                            "stuckMinutes": True, "x": 1}})
    # out of its limits or not a whole number: the default
    assert own == {"minWaitSeconds": 120, "healthyReads": 5, "readIntervalSeconds": 30, "stuckMinutes": 20}
    assert steps.run_settings({}, {}, 3)["healthWait"] == steps.DEFAULT_HEALTH_WAIT


def test_the_drained_roles_are_checked_and_unknown_stays_unknown():
    assert steps.drained_roles(None) is None and steps.drained_roles("VM1") is None
    assert steps.drained_roles([]) == []
    roles = steps.drained_roles([{"name": "Cluster Group", "type": 1, "core": True, "state": 0},
                                 {"name": "VM1", "type": 111, "core": "yes", "state": None},
                                 {"name": "  "}, {"type": 111}, "VM2", {"name": "x" * 300, "type": True, "state": "0"}])
    assert roles == [{"name": "Cluster Group", "type": 1, "core": True, "state": 0},
                     {"name": "VM1", "type": 111, "core": False, "state": None},
                     {"name": "x" * 256, "type": 0, "core": False, "state": None}]
    assert len(steps.drained_roles([{"name": f"VM{i}"} for i in range(1500)])) == steps.MAX_DRAINED


def test_the_updates_of_waiting_installations():
    rows = [{"command_type": "patch_install", "name": "Install updates", "command_data": json.dumps({"kb_ids": ["KB5050001", " KB5050002 ", 7]})},
            {"command_type": "patch_install", "name": "Patch deployment", "command_data": {"microsoft_update": {"kb_ids": ["KB5050003", "KB5050001"]}}},
            {"command_type": "install_package", "name": "Install 7-Zip 24.08 (a very long name of the package itself)", "command_data": {}}]
    assert steps._updates(rows) == ["KB5050001", "KB5050002", "KB5050003", "Install 7-Zip 24.08 (a very long name of"]
    assert steps._updates([]) == []


def test_the_servers_own_outage_moves_the_deadlines(monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
    gap = cluster_run.OUTAGE_GAP_SECONDS
    assert cluster_run.outage_gap(None, now) is None  # no heartbeat yet
    assert cluster_run.outage_gap("not a time", now) is None and cluster_run.outage_gap("2026-12-17T08:59:00", now) is None
    assert cluster_run.outage_gap((now - timedelta(seconds=gap)).isoformat(), now) is None  # an upkeep round or two late
    assert cluster_run.outage_gap((now - timedelta(seconds=600)).isoformat(), now) == 600  # a 10-minute outage

    class Conn:
        def __init__(self, last):
            self.last, self.calls, self.events = last, [], []

        def transaction(self):
            class T:
                async def __aenter__(s):
                    return s

                async def __aexit__(s, *a):
                    return False
            return T()

        async def execute(self, sql, *args):
            self.calls.append((" ".join(sql.split()), args))

        async def fetchval(self, sql, *args):
            return now if "clock_timestamp" in sql else self.last

        async def fetch(self, sql, *args):
            self.calls.append((" ".join(sql.split()), args))
            return [{"id": "r1", "current_step": "wait_healthy", "position": 2}]

    async def event(conn, run_id, kind, **kw):
        conn.events.append((run_id, kind, kw["message"]))
    monkeypatch.setattr(cluster_run, "event", event)
    import asyncio
    away = Conn((now - timedelta(seconds=600)).isoformat())
    assert asyncio.run(cluster_run.outage_shift(away)) == 600
    moved = [c for c in away.calls if c[0].startswith("UPDATE cluster_runs SET step_deadline = step_deadline + make_interval")]
    assert len(moved) == 1 and moved[0][1] == (600.0,) and "state IN ('running', 'waiting', 'stopping')" in moved[0][0]
    assert away.events == [("r1", "outage", "the server was away for 600 s: the step's deadline moved by 600 s")]
    assert away.calls[-1][1] == (cluster_run.HEARTBEAT_KEY, now.isoformat())  # the heartbeat written last
    steady = Conn((now - timedelta(seconds=60)).isoformat())
    assert asyncio.run(cluster_run.outage_shift(steady)) is None and steady.events == []
    assert not any("step_deadline +" in c[0] for c in steady.calls)


def test_staged_runs_install_on_every_node_first_then_the_rolling_restarts():
    staged = {**run(1, "stage_install", 2), "settings": json.dumps({"staged": True})}
    order = steps.steps_of(staged)
    assert order[:4] == [(1, "stage_install"), (1, "stage_health"), (2, "stage_install"), (2, "stage_health")]
    assert order[4] == (1, "drain") and order[-1] == (2, "rebalance") and len(order) == 4 + 19
    assert steps.next_step({**staged, "position": 2, "current_step": "stage_health"}) == (1, "drain")
    # not staged: as before
    assert steps.steps_of(run(1, "drain", 2))[0] == (1, "drain")
    assert steps.AGENT_STEP["stage_health"] == "wait_healthy" and "stage_install" in steps.INSTALL_STEPS


def test_the_staged_settings_off_by_default_and_checked():
    kept = steps.run_settings({}, {}, 3)
    assert kept["staged"] is False and kept["stagedOnFail"] == "stop"
    kept = steps.run_settings({"staged": True, "stagedOnFail": "skip_node"}, {}, 3)
    assert kept["staged"] is True and kept["stagedOnFail"] == "skip_node"
    for bad in ({"staged": "yes"}, {"staged": 1}, {"stagedOnFail": "ignore"}):
        with pytest.raises(ValueError):
            steps.run_settings(bad, {}, 3)


def test_before_the_first_drain_every_node_that_installed_has_its_restart_pending():
    ok = {"installed": {"N1": ["KB5044281"], "N2": []}, "stagedPending": {"N1": True, "N2": True}}
    assert steps.staged_pending_problem(ok) is None
    assert steps.staged_pending_problem({}) is None  # nothing installed anywhere
    no = {"installed": {"N1": ["KB5044281"]}, "stagedPending": {"N1": False}}
    assert "N1: no restart pending" in steps.staged_pending_problem(no)
    unread = {"installed": {"N1": ["KB5044281"]}, "stagedPending": {"N1": None}}
    assert "N1: whether a restart is pending was not read" in steps.staged_pending_problem(unread)
    # a node whose staged install failed (skip_node) is not restarted: not checked
    failed = {"installed": {"N1": ["KB5044281"]}, "stagedPending": {}, "stagedFailed": {"N1": True}}
    assert steps.staged_pending_problem(failed) is None



# --- R3-1 (decided 2026-12-19): every update confirmed from Windows Update's own result; the build only for OS CUs ---

def _row(status="success", kbs=("KB5044281",), command_type="patch_install", ended_ago=600):
    from datetime import datetime, timedelta, timezone
    return {"id": uuid.uuid4(), "status": status, "error_message": None, "command_type": command_type,
            "command_data": json.dumps({"kb_ids": list(kbs)}),
            "completed_at": datetime.now(timezone.utc) - timedelta(seconds=ended_ago)}


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def test_r3_1_an_update_counts_only_when_windows_update_says_installed():
    for outcome, confirmed in (("installed", True), ("already_installed", True), ("replaced", False), ("not_offered", False),
                               ("postponed", False), ("not_started", False), ("failed", False)):
        row = _row(kbs=("kb5044281", "5044099"))
        outcomes = [{"instance_id": row["id"], "kb": "KB5044281", "outcome": outcome},
                    {"instance_id": row["id"], "kb": "KB5044099", "outcome": "installed"}]
        failed, wait = steps.unconfirmed_installs([row], outcomes, _now())
        assert not wait
        if confirmed:
            assert failed == [], outcome
        else:
            assert len(failed) == 1 and failed[0]["status"] == "unconfirmed" and failed[0]["id"] == row["id"]
            assert failed[0]["error_message"] == f"not confirmed by Windows Update: KB5044281 ({outcome.replace('_', ' ')})"


def test_r3_1_no_result_is_never_installed_but_a_fresh_end_waits_for_the_outcomes():
    row = _row(kbs=("KB5044281", "KB5044500"))
    outcomes = [{"instance_id": row["id"], "kb": "KB5044281", "outcome": "installed"}]
    failed, _ = steps.unconfirmed_installs([row], outcomes, _now())
    assert failed[0]["error_message"] == "not confirmed by Windows Update: KB5044500 (no result)"
    fresh = _row(ended_ago=5)
    assert steps.unconfirmed_installs([fresh], [], _now()) == ([], True)  # stored right after the status
    old = _row(ended_ago=steps.OUTCOME_GRACE_SECONDS + 1)
    failed, wait = steps.unconfirmed_installs([old], [], _now())
    assert not wait and failed[0]["error_message"] == "not confirmed by Windows Update: KB5044281 (no result)"
    # a patch_install naming no KB has nothing Windows Update could confirm
    empty = _row(kbs=())
    assert steps.unconfirmed_installs([empty], [{"instance_id": empty["id"], "kb": "KB1234", "outcome": "installed"}],
                                                  _now())[0][0]["error_message"].endswith("the job names no KB - nothing to confirm")


def test_r3_1_other_installations_and_failed_jobs_are_left_to_their_status():
    package = _row(command_type="install_package")
    failed_job = _row(status="failed")
    assert steps.unconfirmed_installs([package, failed_job], [], _now()) == ([], False)


def test_r3_1_the_kbs_of_a_job_with_a_microsoft_update_part():
    assert steps.job_kbs({"kb_ids": ["kb5044281", "x"], "microsoft_update": {"kb_ids": ["5044099", "KB5044281"]}}) == \
        ["KB5044281", "KB5044099"]
    assert steps.job_kbs("not json") == [] and steps.norm_kb(" KB123 ") is None


def test_r3_1_only_an_os_cumulative_update_must_raise_the_build():
    cu = steps.is_os_cumulative
    assert cu(["2026-12 Cumulative Update for Microsoft server operating system version 21H2 for x64-based Systems (KB5044281)"])
    assert not cu(["2026-12 Cumulative Update for .NET Framework 3.5 and 4.8.1 for Microsoft server operating system (KB5044099)"])
    assert not cu(["2026-12 Servicing Stack Update for Windows Server 2022 (KB5044500)"])
    assert not cu(["Security Intelligence Update for Microsoft Defender Antivirus - KB2267602"])
    assert not cu(["Cumulative Security Update for Internet Explorer 11"])
    assert cu([]) and cu([None, " "])  # no title known: counted as one (fail safe - the build must rise)


# --- R3-3 (decided 2026-12-19): drivers and firmware only in a confirmed run, with an OK per node ---

def test_r3_3_the_kind_of_an_update_from_the_nodes_update_list():
    def row(category, title):
        return {"category": category, "title": title}

    assert steps.update_kind([row("driver", "Contoso - Storage - 1.2.3")]) == "driver"
    assert steps.update_kind([row("security", "Contoso Firmware Update 2.1 for Server")]) == "firmware"
    assert steps.update_kind([row("security", "2026-12 Servicing Stack Update for Windows Server")]) == "servicing_stack"
    assert steps.update_kind([row("security", "2026-12 Cumulative Update for Windows Server")]) is None
    # not on the node's update list: its kind is not known - it may be a driver (fail safe)
    assert steps.update_kind([]) == "unknown" and steps.update_kind(None) == "unknown"
    assert set(steps.NEEDS_OK_KINDS) == {"driver", "firmware", "unknown"}


class _KindConn:
    def __init__(self, listed, waiting=()):
        self.listed, self.waiting = listed, waiting

    async def fetch(self, sql, *args):
        import update_settings
        if sql == update_settings.INSTALL_KBS_SQL:  # the hand-out's left-out read (C8-10): nothing left out
            return [{"kb_id": k, "driver": False, "superseded": False, "patch_id": None} for k in args[1]]
        if "node_available_updates" in sql:
            return [{"kb": kb, "title": t, "category": c} for kb, (t, c) in self.listed.items() if kb in args[1]]
        return [{"id": uuid.uuid4(), "status": "pending", "command_type": "patch_install", "name": "x", "patch_kbs": None,
                 "command_data": json.dumps({"kb_ids": list(self.waiting)})}]


def test_r3_3_what_needs_the_ok_of_a_node():
    conn = _KindConn({"KB1000001": ("2026-12 Cumulative Update", "security"), "KB1000002": ("Contoso - NIC - 4.5", "driver"),
                      "KB1000003": ("2026-12 Servicing Stack Update", "security")}, waiting=["kb1000004", "KB1000003"])
    found = asyncio.run(steps.ok_updates(conn, "n1", ["KB1000001", "KB1000002"]))
    # the approved driver and the waiting update that is not on the list; the servicing stack update needs no OK
    assert [(u["kb"], u["kind"]) for u in found] == [("KB1000002", "driver"), ("KB1000004", "unknown")]
    assert steps.ok_update_text(found) == "KB1000002 (driver: Contoso - NIC - 4.5), KB1000004 (unknown)"


# --- R3-4 (decided 2026-12-19): a node's turn must fit into its window ---

def test_r3_4_the_estimate_of_a_turn():
    limits = steps.timeouts({})
    none = steps.estimate_from(None, limits, steps.PASS_LIMIT_STEPS)
    # no turn measured yet: the sum of the steps' time limits (drain 30 + maintenance on 2 + install 180 + restart 30 +
    # maintenance off 10 + resume 10 + wait 60 + update check 30 + failback 30 = 382 min)
    assert none == {"seconds": 382 * 60, "source": "limits", "measured": None, "margin": 0, "limits": 382 * 60}
    assert steps.estimate_text(none) == "6 h 22 min (no turn measured yet: the sum of the steps' time limits)"
    long = steps.estimate_from(3600, limits, steps.PASS_LIMIT_STEPS)
    assert (long["seconds"], long["margin"], long["source"]) == (4500, 900, "measured")  # + 25 %
    short = steps.estimate_from(600, limits, steps.PASS_LIMIT_STEPS)
    assert (short["seconds"], short["margin"]) == (900, 300)  # + at least 5 min
    assert steps.estimate_text(long) == "1 h 15 min (longest turn measured on this cluster 1 h 0 min + 15 min)"
    # every changing step is gated; the waits that only read are not
    assert set(steps.CHANGING) == {"drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "failback", "rebalance",
                                   "pre_script", "post_script"}  # C: the cluster's own scripts change the node too


def test_r3_4_the_measured_turn_comes_as_a_decimal_from_the_database():
    from decimal import Decimal

    class Conn:
        async def fetchrow(self, sql, *args):
            return {"seconds": Decimal("1200.5"), "turns": 2} if args[1] == "drain" else {"seconds": None, "turns": 0}

    est = asyncio.run(steps.turn_estimate(Conn(), "c1", {}, True))
    # 1200.5 s + 25 % (300.1 s, more than 5 min) = 1500 s; the rebalance not measured: its limit (60 min)
    assert est["source"] == "measured" and est["turns"] == 2 and est["seconds"] == 1500 + 3600, est
    # C: the pre and post scripts add their whole time limits (the admin's limits apply); the text says so
    with_scripts = asyncio.run(steps.turn_estimate(Conn(), "c1", {"scripts": {"pre": {"length": 3}, "post": {"length": 4}},
                                                                   "timeouts": {"pre_script": 10, "post_script": 20}}, False))
    assert with_scripts["seconds"] == 1500 + 30 * 60 and with_scripts["scripts"] == 30 * 60
    assert steps.estimate_text(with_scripts) == \
        "55 min (longest turn measured on this cluster 20 min + 5 min + pre/post scripts 30 min)"
    assert steps.estimate_text(with_scripts).node["c"] == "steps.estimate.measured_scripts"  # C7-1: in the reader's language
    # after the last node the roles move to their first preferred owner: part of the number, so named in the text
    assert steps.estimate_text(est) == ("1 h 25 min (longest turn measured on this cluster 20 min + 5 min + roles to their first preferred "
                                        "owner after the last node 1 h 0 min)")
    both = asyncio.run(steps.turn_estimate(Conn(), "c1", {"scripts": {"pre": {"length": 3}}, "timeouts": {"pre_script": 10}}, True))
    assert steps.estimate_text(both) == ("1 h 35 min (longest turn measured on this cluster 20 min + 5 min + pre/post scripts 10 min + roles to "
                                         "their first preferred owner after the last node 1 h 0 min)")



# --- C8-10 (lab 2026-12-19): one source for plan, pretend, confirmed and automatic runs ---
def _deployment_row(patch_kbs=("KB5044281", "KB5044099"), left_out=None, **extra):
    """A patch deployment's job run as INSTALLS_SELECT reads it: catalog IDs in command_data, their KBs in patch_kbs"""
    row = {**_row(kbs=()), "command_data": {"deployment_id": "d1", "patches": ["c1", "c2"], "reboot_policy": "no_reboot"},
           "patch_kbs": list(patch_kbs), "name": "Lab: 2026-12 CU + .NET", "job_id": "j1", "deployment_id": "d1",
           "deployment_name": "Lab: 2026-12 CU + .NET", "status": "pending", **extra}
    if left_out is not None:
        row["left_out"] = left_out
    return row


def test_c8_10_a_deployments_updates_are_its_catalog_kbs_everywhere():
    row = _deployment_row()
    assert steps.row_kbs(row) == ["KB5044281", "KB5044099"]
    assert steps._updates([row]) == ["KB5044281", "KB5044099"]
    assert steps.hand_out_payload(row)["kb_ids"] == ["KB5044281", "KB5044099"]
    item = steps.install_items([row])[0]
    assert (item["deployment"], item["updates"], item["leftOut"]) == ({"id": "d1", "name": "Lab: 2026-12 CU + .NET"},
                                                                      ["KB5044281", "KB5044099"], [])
    # R3-1: confirmed by Windows Update's outcomes - before, the deployment's job named "no KB" and the node failed
    done = {**row, "status": "success"}
    outcomes = [{"instance_id": row["id"], "kb": k, "outcome": "installed"} for k in ("KB5044281", "KB5044099")]
    assert steps.unconfirmed_installs([done], outcomes, _now()) == ([], False)
    failed, _ = steps.unconfirmed_installs([done], outcomes[:1], _now())
    assert failed[0]["error_message"] == "not confirmed by Windows Update: KB5044099 (no result)"


def test_c8_10_what_the_hand_out_leaves_out_is_neither_planned_nor_expected():
    row = _deployment_row(left_out={"KB5044099": "superseded"})
    assert steps.row_kbs(row) == ["KB5044281"] and steps._updates([row]) == ["KB5044281"]
    assert steps.install_items([row])[0]["leftOut"] == ["KB5044099"]
    done = {**row, "status": "success"}
    # never sent: no outcome expected for it
    assert steps.unconfirmed_installs([done], [{"instance_id": row["id"], "kb": "KB5044281", "outcome": "installed"}],
                                      _now()) == ([], False)
    # sent after all (an outcome for it): judged by that outcome
    failed, _ = steps.unconfirmed_installs([done], [{"instance_id": row["id"], "kb": "KB5044281", "outcome": "installed"},
                                                    {"instance_id": row["id"], "kb": "KB5044099", "outcome": "failed"}], _now())
    assert "KB5044099 (failed)" in failed[0]["error_message"]
    # everything left out: nothing was installed, nothing to confirm - no "names no KB" failure
    all_out = {**_deployment_row(left_out={"KB5044281": "driver", "KB5044099": "superseded"}), "status": "success"}
    assert steps._updates([all_out]) == [] and steps.unconfirmed_installs([all_out], [], _now()) == ([], False)


class _InstallsConn:
    """Answers the one source's query with the fixture rows and the hand-out's driver/superseded read"""
    def __init__(self, rows, superseded=()):
        self.rows, self.superseded, self.sql = rows, set(superseded), []

    async def fetch(self, sql, *args):
        self.sql.append(sql)
        if sql == steps.NODE_INSTALLS_SQL:
            assert args[1] == list(steps.cluster_window.UPDATE_TYPES) == ["patch_install"]
            return self.rows
        import update_settings
        assert sql == update_settings.INSTALL_KBS_SQL
        return [{"kb_id": k, "driver": False, "superseded": k in self.superseded, "patch_id": None} for k in args[1]]


def test_c8_10_one_fixture_one_decision_for_plan_pretend_confirmed_and_auto(monkeypatch):
    """The plan, the pretend run's job, the check before each step (confirmed and automatic runs) and the install step
    all read cluster_run_steps.node_installs: the same rows give the same updates and the same instances"""
    rows = [_deployment_row(), {**_row(kbs=("KB5050001",)), "name": "Install updates", "job_id": "j2", "deployment_id": None,
                                "deployment_name": None, "patch_kbs": None, "status": "pending"}]
    import update_settings

    async def effective(conn, node_id):
        return {"include_drivers": False}
    monkeypatch.setattr(update_settings, "effective", effective)
    conn = _InstallsConn(rows, superseded={"KB5044099"})
    got = asyncio.run(steps.node_installs(conn, "n1"))
    waiting = asyncio.run(steps.waiting_updates(_InstallsConn(rows, superseded={"KB5044099"}), "n1"))
    assert steps._updates(got) == waiting == ["KB5044281", "KB5050001"]
    assert [r["id"] for r in got] == [r["id"] for r in rows]  # the install step releases exactly these
    assert [i["leftOut"] for i in steps.install_items(got)] == [["KB5044099"], []]
    kinds = asyncio.run(steps.waiting_kbs(_InstallsConn(rows, superseded={"KB5044099"}), "n1"))
    assert kinds == ["KB5044281", "KB5050001"]  # the driver/firmware OKs (R3-3) see the deployment's updates too


def test_c8_10_every_mode_reads_the_one_source():
    import inspect
    src = inspect.getsource(cluster_run)
    # the plan and the pretend run's job: the waiting installations, never the approved list as what is installed
    assert "node[\"updates\"] = cluster_run_steps._updates(rows)" in src
    assert "\"updates\": await cluster_run_steps.waiting_updates(conn, node[\"nodeId\"])" in src
    step_src = inspect.getsource(steps)
    assert "else await waiting_updates(conn, node[\"nodeId\"])}" in step_src  # the check before each step
    assert "rows = await node_installs(conn, node[\"nodeId\"])\n    ids = [r[\"id\"] for r in rows]" in step_src  # the install step
    assert "\"approved\": list(dict.fromkeys(installed))" in step_src  # the update check: what this run installed


def test_a_cumulative_update_with_its_servicing_stack_inside_is_an_ordinary_update():
    """Decided 2026-12-21 (lab: the staged run installed KB5143580): since February 2021 the cumulative update carries the
    servicing stack update and installs it first (learn.microsoft.com .../update/servicing-stack-updates; KB5143580 carries
    KB5134634). Its catalog title names no servicing stack: ordinary. A standalone servicing stack update stays refused."""
    combined = [{"title": "2026-12 Cumulative Update for Microsoft server operating system version 24H2 for x64-based Systems "
                          "(KB5143580) (26100.34034)", "category": "Security Updates"}]
    assert steps.update_kind(combined) is None
    standalone = [{"title": "2026-10 Servicing Stack Update for Microsoft server operating system version 24H2 for x64-based "
                            "Systems (KB5099999)", "category": "Security Updates"}]
    assert steps.update_kind(standalone) == "servicing_stack"


def test_r3_4_an_automatic_start_waits_until_the_first_node_it_touches_fits(monkeypatch):
    import cluster_run_auto
    plans = {"order": [{"name": "A", "touch": "untouched", "turn": {"fitsNow": False}},
                       {"name": "B", "touch": "install", "turn": {"fitsNow": False, "text": "1 h 0 min (...)"}}]}

    async def preview(conn, cluster_id, mode):
        assert mode == "auto"
        return plans
    monkeypatch.setattr(cluster_run_auto.cr, "preview", preview)
    assert asyncio.run(cluster_run_auto.first_turn_problem(None, "c")) == \
        {"code": "auto_no_fit", "node": "B", "message": "B: its turn needs 1 h 0 min (...), the window does not fit it now"}
    plans["order"][1]["turn"]["fitsNow"] = True
    assert asyncio.run(cluster_run_auto.first_turn_problem(None, "c")) is None
def test_scripts_frame_each_node_when_set():
    plain = {"plan": json.dumps([{"name": "A"}, {"name": "B"}]), "settings": json.dumps({}), "position": 1, "current_step": "drain"}
    assert steps.node_steps({}) == steps.NODE_STEPS
    both = {"scripts": {"pre": {"length": 3}, "post": {"length": 4}}}
    assert steps.node_steps(both)[0] == "pre_script" and steps.node_steps(both)[-1] == "post_script"
    run_ = {**plain, "settings": json.dumps(both), "current_step": "post_script"}
    assert steps.next_step(run_) == (2, "pre_script")
    assert steps.next_step({**run_, "position": 2}) == (2, "rebalance")
    assert steps.steps_of(plain)[0] == (1, "drain")
    # staged with scripts: every node's install first (no script around it), then each node framed by its scripts
    staged = {**plain, "settings": json.dumps({**both, "staged": True})}
    assert steps.steps_of(staged)[:5] == [(1, "stage_install"), (1, "stage_health"), (2, "stage_install"), (2, "stage_health"),
                                          (1, "pre_script")]
    assert set(steps.SCRIPT_STEPS) <= set(steps.CHANGING)
    assert steps.DEFAULT_TIMEOUTS["pre_script"] == 15


def test_admin_settings_and_scripts_are_validated():
    import cluster_run_auto as auto
    assert auto.validate_settings({}) == {"confirmedRunsRequired": 3, "stageLimit": 0, "timeouts": {}, "healthWait": {}}
    assert auto.validate_settings({"confirmedRunsRequired": 5, "timeouts": {"drain": 45}}) == \
        {"confirmedRunsRequired": 5, "stageLimit": 0, "timeouts": {"drain": 45}, "healthWait": {}}
    assert auto.validate_settings({"healthWait": {"minWaitSeconds": 300, "healthyReads": 5}})["healthWait"] == \
        {"minWaitSeconds": 300, "healthyReads": 5}
    for bad in ({"confirmedRunsRequired": 0}, {"confirmedRunsRequired": 51}, {"confirmedRunsRequired": True},
                {"timeouts": {"drain": 0}}, {"timeouts": {"drain": 1441}}, {"timeouts": {"nonsense": 5}}, {"timeouts": []}, [],
                {"healthWait": {"healthyReads": 0}}, {"healthWait": {"stuckMinutes": 601}}, {"healthWait": {"x": 1}},
                {"healthWait": {"readIntervalSeconds": True}}, {"healthWait": []},
                # the minimum wait and the reads must fit in wait_healthy's time limit
                {"healthWait": {"minWaitSeconds": 3600}}, {"timeouts": {"wait_healthy": 2}}):
        with pytest.raises(ValueError):
            auto.validate_settings(bad)
    assert auto.validate_scripts({"pre": "Write-Output 1\n", "post": ""}) == ("Write-Output 1", None)
    for bad in ({"pre": 5}, {"post": "x" * (auto.MAX_SCRIPT_CHARS + 1)}, "x"):
        with pytest.raises(ValueError):
            auto.validate_scripts(bad)
    digest = auto._digest("Write-Output 1")
    assert digest["length"] == 14 and len(digest["sha256"]) == 64 and auto._digest(None) is None


def test_the_alert_events_and_the_automatic_start_rules():
    import cluster_run_auto as auto
    assert auto.ALERT_EVENTS == ("cluster_run_stopped", "cluster_run_finished", "cluster_run_waiting_for_confirmation")
    # only opted-in clusters without a kill switch, no active run, no automatic start in the gap, installs waiting
    for part in ("s.auto_enabled", "NOT s.kill", "state IN ('running', 'waiting', 'stopping')", "r.mode = 'auto'",
                 "ji.status = 'pending'"):
        assert part in auto.DUE_SQL
