"""C8-16: a run that waits behind the job its node's agent runs now says so (job_queue), DB-free."""
import asyncio
import datetime
import unittest
import uuid

import cluster_run_steps
import job_queue

SINCE = datetime.datetime(2026, 12, 19, 20, 20, tzinfo=datetime.timezone.utc)
NODE = str(uuid.uuid4())


def running_row(node=NODE, command_type="patch_install"):
    return {"node_id": node, "instance_id": uuid.uuid4(), "job_id": uuid.uuid4(), "job_name": "2026-12 updates",
            "command_type": command_type, "started_at": SINCE}


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        return [r for r in self.rows if r["node_id"] in args[0]]


class Waits(unittest.TestCase):
    def test_pending_and_queued_runs_wait_behind_others(self):
        self.assertTrue(job_queue.waits("pending", None))
        self.assertTrue(job_queue.waits("queued", None))
        for status in ("running", "success", "failed", "cancelled"):
            self.assertFalse(job_queue.waits(status, None), status)

    def test_a_run_the_server_holds_shows_the_servers_reason_instead(self):
        # the cluster window or a cluster run holds it: that is why it waits, whatever the agent runs
        self.assertFalse(job_queue.waits("pending", "cluster_maintenance_window"))

    def test_the_background_steps_are_the_agents_names(self):
        # the agent runs wait_healthy and update_check beside its poller (ClusterStepRules.Background); the staged
        # mode's stage_health is wait_healthy on the agent
        self.assertEqual(job_queue.BACKGROUND_STEPS, ("update_check", "wait_healthy"))
        self.assertIn(cluster_run_steps.STEP_JOB, job_queue.FOREGROUND)
        self.assertIn(cluster_run_steps.CANCEL_JOB, job_queue.FOREGROUND)


class Attach(unittest.TestCase):
    def test_the_second_job_of_a_node_shows_the_job_it_waits_behind(self):
        install = running_row()
        conn = FakeConn([install])
        script = {"id": uuid.uuid4(), "node_id": NODE, "status": "pending", "waiting_reason": None}
        asyncio.run(job_queue.attach(conn, [script]))
        self.assertEqual(script["waits_behind"], {
            "instance_id": str(install["instance_id"]), "job_id": str(install["job_id"]), "job_name": "2026-12 updates",
            "command_type": "patch_install", "started_at": SINCE})
        # one query for the page, the background steps passed as not blocking
        self.assertEqual(len(conn.calls), 1)
        self.assertEqual(conn.calls[0][1], ([NODE], ["update_check", "wait_healthy"]))

    def test_no_reason_once_it_runs_or_when_nothing_runs_or_on_another_node(self):
        install = running_row()
        conn = FakeConn([install])
        runs = [{"id": uuid.uuid4(), "node_id": NODE, "status": "running", "waiting_reason": None},
                {"id": uuid.uuid4(), "node_id": NODE, "status": "success", "waiting_reason": None},
                {"id": uuid.uuid4(), "node_id": str(uuid.uuid4()), "status": "pending", "waiting_reason": None},
                {"id": uuid.uuid4(), "node_id": NODE, "status": "pending", "waiting_reason": "cluster_maintenance_window"}]
        asyncio.run(job_queue.attach(conn, runs))
        self.assertEqual([r["waits_behind"] for r in runs], [None, None, None, None])

    def test_no_query_when_no_run_waits(self):
        conn = FakeConn([running_row()])
        runs = [{"id": uuid.uuid4(), "node_id": NODE, "status": "success", "waiting_reason": None}]
        asyncio.run(job_queue.attach(conn, runs))
        self.assertEqual(conn.calls, [])
        self.assertIsNone(runs[0]["waits_behind"])


if __name__ == "__main__":
    unittest.main()
