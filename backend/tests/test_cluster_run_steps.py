"""Confirmed cluster runs (cluster_run_steps): the order of the steps, the settings a run keeps, the agent's step result,
the time limits, that a cluster job is never handed out twice, and the refusals that only a run that changes needs."""
import json

import pytest

import cluster_run
import cluster_run_steps as steps
import job_types
import job_upkeep


def run(position, step, nodes=3):
    return {"position": position, "current_step": step, "plan": json.dumps([{"name": f"N{i}"} for i in range(1, nodes + 1)])}


def test_every_node_takes_every_step_in_the_manual_order_then_the_rebalance():
    order = steps.steps_of(run(1, "drain", 2))
    assert order[:8] == [(1, s) for s in ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume",
                                          "wait_healthy", "failback")]
    assert order[8] == (2, "drain") and order[-1] == (2, "rebalance") and len(order) == 17
    assert steps.next_step(run(1, "failback", 2)) == (2, "drain")
    assert steps.next_step(run(2, "failback", 2)) == (2, "rebalance")
    assert steps.next_step(run(2, "rebalance", 2)) is None
    # the order follows the manual scripts: drain before storage maintenance, the health wait before the failback
    names = [s for _, s in order[:8]]
    assert names.index("drain") < names.index("maintenance_on") < names.index("install") < names.index("restart")
    assert names.index("maintenance_off") < names.index("resume") < names.index("wait_healthy") < names.index("failback")


def test_only_the_health_wait_runs_without_a_click():
    assert set(steps.NODE_STEPS + (steps.FINAL_STEP,)) - set(steps.CHANGING) == {"wait_healthy"}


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


def test_the_modes_this_version_starts_and_the_agent_protocol_they_need():
    assert cluster_run.AVAILABLE_MODES == ("pretend", "confirm")
    assert cluster_run.MODE_PROTOCOL["confirm"] == 3 and cluster_run.MODE_PROTOCOL["pretend"] == 2


def test_auto_is_refused_and_confirm_needs_protocol_2(monkeypatch):
    monkeypatch.setattr(cluster_run.cluster_setting, "detail", lambda: True)
    parts = {"nodes": {"ok": True, "items": [{"name": "A", "state": 0}, {"name": "B", "state": 0}]},
             "roles": {"ok": True, "items": []}}
    order = [{"name": "A"}, {"name": "B"}]
    members = [{"hostname": "a", "nodeId": "1", "cluster": {"runVersion": 1}}, {"hostname": "b", "nodeId": "2", "cluster": {"runVersion": 2}}]
    codes = lambda mode: [r["code"] for r in cluster_run.refusals({"s2d": False}, parts, members, [dict(n) for n in order], mode)]  # noqa: E731
    assert codes("pretend") == []
    assert codes("confirm") == ["agent_too_old"]
    assert "mode_not_available" in codes("auto")
