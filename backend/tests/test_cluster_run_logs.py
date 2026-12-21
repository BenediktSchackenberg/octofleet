"""C8-18: the cluster logs of a failed or stopped run - who collects (cluster_run_logs.choose), what is accepted from the
agent (decode_bundle, parse_manifest), the job type (server only, never held as node-changing), the agent's logsVersion
kept with its cluster report. DB-free; the run's ends are in test_cluster_run_logs_db."""
import base64
import hashlib
import io
import json
import unittest
import zipfile

import cluster_guard
import cluster_run_logs as logs
import cluster_window
import job_types


def parts(*nodes, core=None):
    return {"nodes": {"ok": True, "items": [{"name": n, "state": {"Up": 0, "Down": 1, "Paused": 2}[s], "stateName": s} for n, s in nodes]},
            "roles": {"ok": True, "items": [{"name": "Cluster Group", "type": 1, "isCore": True, "ownerNode": core}] if core else []}}


def member(name, logs_version=1, seen=30, agent="0.12.9.0"):
    return {"nodeId": f"id-{name}", "hostname": f"{name}.contoso.example", "logs": logs_version, "seenAgoSeconds": seen,
            "agentVersion": agent}


class Choose(unittest.TestCase):
    def test_the_affected_node_collects_also_when_paused(self):
        got, passed = logs.choose("NODE1", "NODE3", parts(("NODE1", "Paused"), ("NODE2", "Up"), ("NODE3", "Up"), core="NODE3"),
                                  [member("NODE1"), member("NODE2"), member("NODE3")])
        self.assertEqual((got["name"], passed), ("NODE1", []))

    def test_then_the_core_group_owner_then_the_others_by_name(self):
        p = parts(("NODE1", "Paused"), ("NODE2", "Up"), ("NODE3", "Up"), core="NODE3")
        got, passed = logs.choose("NODE1", "NODE3", p, [member("NODE1", seen=3600), member("NODE2"), member("NODE3")])
        self.assertEqual(got["name"], "NODE3")
        self.assertEqual(passed, [{"node": "NODE1", "why": "not_seen", "minutes": 60}])
        got, passed = logs.choose("NODE1", "NODE3", p, [member("NODE1", seen=3600), member("NODE2"), member("NODE3", None)])
        self.assertEqual(got["name"], "NODE2")
        self.assertEqual([x["why"] for x in passed], ["not_seen", "agent_too_old"])

    def test_every_reason_a_node_is_passed_over(self):
        p = parts(("NODE1", "Paused"), ("NODE2", "Paused"), ("NODE3", "Down"), ("NODE4", "Up"), ("NODE5", "Up"))
        got, passed = logs.choose("NODE1", None, p, [member("NODE1", logs_version=0), member("NODE2"), member("NODE3"),
                                                     member("NODE4", seen=None), member("NODE5", logs_version=True)])
        self.assertIsNone(got)
        self.assertEqual(passed, [{"node": "NODE1", "why": "agent_too_old", "agentVersion": "0.12.9.0"},
                                  {"node": "NODE2", "why": "not_up", "state": "Paused"},
                                  {"node": "NODE3", "why": "not_up", "state": "Down"},
                                  {"node": "NODE4", "why": "not_seen", "minutes": None},
                                  {"node": "NODE5", "why": "agent_too_old", "agentVersion": "0.12.9.0"}])
        self.assertEqual(logs.choose("NODE1", None, parts(("NODE1", "Up")), [])[1], [{"node": "NODE1", "why": "no_agent"}])
        text = "; ".join(logs.passed_text(x) for x in passed)
        self.assertIn("NODE2: not Up in the cluster (Paused)", text)
        self.assertIn("NODE4: its agent was never seen", text)
        self.assertIn("NODE1: its agent does not know cluster logs (update it)", text)

    def test_the_core_group_owner(self):
        self.assertEqual(logs.core_owner(parts(("NODE1", "Up"), core="NODE1")), "NODE1")
        self.assertIsNone(logs.core_owner(parts(("NODE1", "Up"))))
        self.assertIsNone(logs.core_owner(None))

    def test_only_confirmed_or_automatic_runs_that_failed_or_stopped(self):
        for mode in ("confirm", "auto"):
            for state in ("failed", "stopped"):
                self.assertTrue(logs.wanted(mode, state))
            for state in ("finished", "running", "stopping", "waiting"):
                self.assertFalse(logs.wanted(mode, state))
        for state in ("failed", "stopped", "finished"):
            self.assertFalse(logs.wanted("pretend", state))


def zipped(**files) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


class FromTheAgent(unittest.TestCase):
    def test_the_zip_with_its_checksum(self):
        raw = zipped(**{"manifest.json": "{}"})
        b = {"base64": base64.b64encode(raw).decode(), "sha256": hashlib.sha256(raw).hexdigest().upper()}
        self.assertEqual(logs.decode_bundle(b), (raw, None))
        self.assertEqual(logs.decode_bundle({**b, "sha256": "ab"})[1][0], "checksum")
        self.assertEqual(logs.decode_bundle({**b, "sha256": None})[1][0], "checksum")
        self.assertEqual(logs.decode_bundle(None)[1][0], "no_file")
        self.assertEqual(logs.decode_bundle({"base64": 5})[1][0], "no_file")
        self.assertEqual(logs.decode_bundle({"base64": "!!"})[1][0], "unreadable")
        not_zip = b"MZ" + b"\0" * 10
        self.assertEqual(logs.decode_bundle({"base64": base64.b64encode(not_zip).decode(),
                                             "sha256": hashlib.sha256(not_zip).hexdigest()})[1][0], "unreadable")

    def test_larger_than_the_cap_is_refused_before_it_is_decoded(self):
        big = b"PK" + b"\0" * logs.MAX_ZIP_BYTES
        self.assertEqual(logs.decode_bundle({"base64": base64.b64encode(big).decode(), "sha256": hashlib.sha256(big).hexdigest()})[1][0],
                         "too_big")
        exact = b"PK" + b"\0" * (logs.MAX_ZIP_BYTES - 2)
        self.assertIsNotNone(logs.decode_bundle({"base64": base64.b64encode(exact).decode(), "sha256": hashlib.sha256(exact).hexdigest()})[0])

    def test_the_manifest_is_the_last_json_line(self):
        self.assertEqual(logs.parse_manifest('noise\n{"a": 1}\n{"kind": "m", "truncated": true}\n'), {"kind": "m", "truncated": True})
        self.assertIsNone(logs.parse_manifest("no json"))
        self.assertIsNone(logs.parse_manifest(None))

    def test_the_file_name_keeps_only_safe_characters(self):
        self.assertEqual(logs.file_name("0123456789ab-cdef", "NODE1"), "cluster-logs-01234567-NODE1.zip")
        self.assertEqual(logs.file_name("0123456789ab", 'N"\\/..X'), "cluster-logs-01234567-NX.zip")
        self.assertEqual(logs.file_name("0123456789ab", None), "cluster-logs-01234567.zip")


class TheJobType(unittest.TestCase):
    def test_server_only_and_never_created_by_hand(self):
        self.assertIn(logs.JOB_TYPE, job_types.SERVER_ONLY_TYPES)
        with self.assertRaises(ValueError):
            job_types.check_command_type(logs.JOB_TYPE)

    def test_read_only_never_held_as_node_changing(self):
        self.assertNotIn(logs.JOB_TYPE, cluster_window.NODE_CHANGING_TYPES)
        self.assertNotIn(logs.JOB_TYPE, cluster_window.INSTALL_TYPES)

    def test_the_agents_logs_version_is_kept_with_its_cluster_report(self):
        base = {"member": True, "state": "member", "runVersion": 6}
        self.assertEqual(cluster_guard.normalize({**base, "logsVersion": 1})["logsVersion"], 1)
        for bad in (None, True, "1", -1, 1000, 1.5):
            self.assertIsNone(cluster_guard.normalize({**base, "logsVersion": bad})["logsVersion"], bad)
        self.assertIsNone(cluster_guard.normalize(base)["logsVersion"])

    def test_the_schema_deletes_the_logs_with_their_run(self):
        self.assertIn("REFERENCES cluster_runs(id) ON DELETE CASCADE", logs.SCHEMA)
        self.assertEqual(json.loads(json.dumps(logs.STATES)), ["collecting", "ready", "failed", "skipped"])


if __name__ == "__main__":
    unittest.main()
