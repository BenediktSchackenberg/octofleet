"""The query engine's node_overview and missing_updates: one row per node whatever the agents sent, unknown is never 0,
and the number of missing updates is the one on the node's Updates tab."""
import json
import os
import random
import re
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg

import cluster_inventory
import cluster_run
import job_failures
import linux_updates
import node_removal
import pending_restart
import query_schema
import query_sources as qs
import vulnerability
from app.db import group_tree
from routers import inventory, patches
from routers.query_engine import QueryRequest, _build_query

NOW = datetime.now(timezone.utc)


def date_ms(when):
    return f"/Date({int(when.timestamp() * 1000)})/"


def defender(on=True, updated=None, **more):
    return {"available": True, "antivirusEnabled": on, "realTimeProtectionEnabled": on, "signatureVersion": "1.400.1.0",
            "signatureLastUpdated": date_ms(NOW - timedelta(days=2)) if updated is None else updated, "error": None, **more}


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class NodeOverview(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "nodeoverview_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=2)
        await self.pool.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await node_removal.ensure_schema_on(self.pool)
        await job_failures.ensure_schema(self.pool)
        await group_tree.ensure_schema(self.pool)
        await vulnerability.ensure_schema(self.pool)
        await inventory.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        # as main.py: a pending restart is read from the cluster node and its runs too
        await cluster_inventory.ensure_schema(self.pool)
        await cluster_run.ensure_schema(self.pool)
        await query_schema.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def node(self, name, os_name="Microsoft Windows Server 2025 Standard", seen="1 minute"):
        return await self.pool.fetchval("INSERT INTO nodes (node_id, hostname, os_name, last_seen) "
                                        "VALUES ($1, $1, $2, now() - $3::text::interval) RETURNING id", name, os_name, seen)

    async def put(self, table, node, **values):
        columns = ["node_id", *values]
        marks = ", ".join(f"${i + 1}" for i in range(len(columns)))
        await self.pool.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})", node,
                                *[json.dumps(v) if isinstance(v, (dict, list)) else v for v in values.values()])

    async def update(self, node, kb, title="Update", category="security", **more):
        await self.put("node_available_updates", node, kb_id=kb, title=title, category=category, **more)

    async def linux(self, node, updates, release="ubuntu:24.04"):
        """As the agent's push stores it"""
        stored = json.dumps(patches.linux_updates_for_list(updates)) if isinstance(updates, dict) else None
        await self.pool.execute("INSERT INTO linux_data_current (node_id, updates, updates_for_list) VALUES ($1, $2, $3)",
                                str(node), json.dumps(updates), stored)
        if isinstance(updates, dict):
            async with self.pool.acquire() as conn, conn.transaction():
                await linux_updates.store_node_updates(conn, str(node), {**updates, "release": {
                    "id": release.split(":")[0], "versionId": release.split(":")[1]}})

    async def query(self, query):
        sql, params = _build_query(QueryRequest(**query))
        return [dict(r) for r in await self.pool.fetch(sql, *params)]

    async def overview(self, node=None):
        rows = await self.query({"from": "node_overview"})
        return rows if node is None else next(r for r in rows if r["node_id"] == node)

    # ── rows ──

    async def test_a_node_without_inventory_is_a_row_with_empty_values(self):
        node = await self.node("new", os_name=None)
        rows = await self.overview()
        self.assertEqual(len(rows), 1)
        self.assertEqual({k: v for k, v in rows[0].items() if v is not None},
                         {"node_id": node, "hostname": "new", "is_online": True, "last_seen": rows[0]["last_seen"]})

    async def test_every_node_is_one_row_with_any_joined_data(self):
        a, b = await self.node("a"), await self.node("b", "Ubuntu")
        for name in ("one", "two"):
            group = await self.pool.fetchval("INSERT INTO groups (name) VALUES ($1) RETURNING id", name)
            tag = await self.pool.fetchval("INSERT INTO tags (name) VALUES ($1) RETURNING id", name)
            await self.pool.execute("INSERT INTO device_groups (node_id, group_id) VALUES ($1, $2)", a, group)
            await self.pool.execute("INSERT INTO device_tags (node_id, tag_id) VALUES ($1, $2)", a, tag)
        product = {"name": "Other AV", "enabled": True}
        await self.put("security_current", a, antivirus={"products": [product, product]})
        await self.put("node_patch_scans", a, status="succeeded")
        for kb in ("KB1", "KB2"):
            await self.update(a, kb)
        rows = await self.overview()
        self.assertEqual(sorted(r["hostname"] for r in rows), ["a", "b"])
        row = await self.overview(a)
        self.assertEqual((row["groups"], row["tags"], row["antivirus"], row["missing_updates"]), ("one, two", "one, two", "Other AV", 2))
        self.assertIsNone((await self.overview(b))["groups"])

    async def test_bad_data_is_unknown_and_never_an_error(self):
        bad = ({}, [], "text", 5, None, {"totalGB": "8 GB", "cores": "four", "name": {"a": 1}, "releaseDate": "07/30/2026", "isVirtual": "yes"},
               {"totalGB": -1, "cores": 1.0e300, "name": "  ", "releaseDate": "2026-02-31", "isVirtual": None},
               {"totalGB": None, "cores": [], "releaseDate": "2026-99-99T00:00:00"})
        dates = ("", "never", "/Date(x)/", "/Date(-62135596800000)/", "/Date(99999999999999999999)/", "0001-01-01T00:00:00", "31.12.2026",
                 "2026-13-45T99:00:00Z", 5, None, {"DateTime": "x"}, [], "infinity", "now")
        for i, value in enumerate(bad):
            node = await self.node(f"hardware-{i}")
            await self.put("hardware_current", node, **{c: json.dumps(value) for c in ("cpu", "ram", "bios", "virtualization")})
            await self.put("security_current", node, antivirus=json.dumps(value), defender=json.dumps(value))
            await self.put("system_current", node, uptime_hours=float("nan"), last_boot_time=datetime(2026, 1, 1))
        for i, value in enumerate(dates):
            node = await self.node(f"date-{i}")
            await self.put("security_current", node, defender=defender(updated=value or ""), antivirus={"products": value})
        for i, value in enumerate((None, [], "x", {"packageManager": 5}, {"packageManager": "apt", "totalUpdates": "3", "updates": "x"},
                                   {"packageManager": "apt", "updates": ["x", None, 5]})):
            node = await self.node(f"linux-{i}", "Ubuntu")
            await self.pool.execute("INSERT INTO linux_data_current (node_id, updates) VALUES ($1, $2)", str(node), json.dumps(value))
        rows = await self.overview()
        self.assertEqual(len(rows), len(bad) + len(dates) + 6)
        for r in rows:
            for column in ("memory_gb", "processor", "cpu_cores", "bios_date", "is_virtual", "last_boot", "uptime_days",
                           "definition_date", "definition_age_days"):
                self.assertIsNone(r[column], (r["hostname"], column))
        # every column can be sorted and filtered with it
        for column, kind in qs.ALLOWED_TABLES["node_overview"].items():
            value = {"text": "a", "uuid": str(uuid.uuid4()), "integer": 1, "numeric": 1, "boolean": True}.get(kind, "-7d")
            await self.query({"from": "node_overview", "orderBy": [{"field": column}]})
            await self.query({"from": "node_overview", "where": [{"field": column, "op": "!=", "value": value}]})

    # ── start, hardware ──

    async def test_the_last_start_is_right_in_every_time_zone(self):
        boot = (NOW - timedelta(days=40, hours=3)).replace(microsecond=0)
        for minutes in (0, 60, 120, -480, 330, 345, 840, -720):
            node = await self.node(f"win{minutes}")
            await self.put("system_current", node, last_boot_time=(boot + timedelta(minutes=minutes)).replace(tzinfo=None),
                           uptime_hours=round((datetime.now(timezone.utc) - boot).total_seconds() / 3600, 2))
            row = await self.overview(node)
            self.assertEqual((row["last_boot"], float(row["uptime_days"])), (boot, 40.1), minutes)
        linux = await self.node("linux", "Ubuntu")
        await self.put("system_current", linux, last_boot_time=boot.replace(tzinfo=None))
        self.assertEqual((await self.overview(linux))["last_boot"], boot)

    async def test_an_old_inventory_does_not_stop_the_uptime_and_offline_has_none(self):
        boot = (NOW - timedelta(days=35)).replace(microsecond=0)
        reported = NOW - timedelta(days=10)
        for name, seen in (("on", "1 minute"), ("off", "1 day")):
            node = await self.node(name, seen=seen)
            await self.put("system_current", node, last_boot_time=boot.replace(tzinfo=None), updated_at=reported, uptime_hours=25 * 24.0)
        on, off = await self.query({"from": "node_overview", "orderBy": [{"field": "hostname", "direction": "desc"}]})
        self.assertEqual((float(on["uptime_days"]), off["uptime_days"], off["last_boot"]), (35.0, None, boot))
        found = await self.query({"from": "node_overview", "select": ["hostname"], "where": [{"field": "uptime_days", "op": ">", "value": "30"}]})
        self.assertEqual([r["hostname"] for r in found], ["on"])

    async def test_hardware(self):
        vm, pc, failed = await self.node("vm"), await self.node("pc"), await self.node("failed")
        await self.put("hardware_current", vm, ram={"totalGB": 8}, cpu={"name": "CPU X", "cores": 4},
                       bios={"smbiosVersion": "1.2", "version": "ACME - 1", "releaseDate": "2026-07-30", "serialNumber": "S1"},
                       virtualization={"isVirtual": True, "hypervisor": "Hyper-V", "manufacturer": "Maker", "model": "Virtual Machine", "error": None})
        await self.put("hardware_current", pc, virtualization={"isVirtual": False, "hypervisor": "Physical", "model": "PC 1"})
        await self.put("hardware_current", failed, virtualization={"isVirtual": False, "error": "WMI"})
        row = await self.overview(vm)
        self.assertEqual([str(row[c]) for c in ("memory_gb", "processor", "cpu_cores", "bios_version", "bios_date", "serial_number", "is_virtual",
                                                "hypervisor", "manufacturer", "model")],
                         ["8", "CPU X", "4", "1.2", "2026-07-30", "S1", "True", "Hyper-V", "Maker", "Virtual Machine"])
        row = await self.overview(pc)
        self.assertEqual((row["is_virtual"], row["hypervisor"], row["model"]), (False, None, "PC 1"))
        self.assertIsNone((await self.overview(failed))["is_virtual"])

    # ── virus protection ──

    async def test_only_the_active_virus_protection_counts(self):
        other = {"name": "Bitdefender Endpoint", "enabled": True}
        windows = {"name": "Windows Defender", "enabled": False}
        cases = {
            "server": (defender(), None, ("Microsoft Defender", True, "1.400.1.0", 2.0)),
            "iso": (defender(updated=(NOW - timedelta(days=9)).isoformat()), None, ("Microsoft Defender", True, "1.400.1.0", 9.0)),
            "nested": (None, {"windowsDefender": defender(), "products": []}, ("Microsoft Defender", True, "1.400.1.0", 2.0)),
            "other": (defender(on=False), {"products": [other, windows]}, ("Bitdefender Endpoint", True, None, None)),
            "other-off": (defender(), {"products": [{**other, "enabled": False}, {**windows, "enabled": True}]}, ("Microsoft Defender", True, "1.400.1.0", 2.0)),
            "off": (defender(on=False), None, (None, False, None, None)),
            "not-readable": (defender(on=False, error="access denied"), None, (None, None, None, None)),
        }
        for name, (status, antivirus, expected) in cases.items():
            node = await self.node(name)
            await self.put("security_current", node, defender=status, antivirus=antivirus)
            row = await self.overview(node)
            age = row["definition_age_days"]
            self.assertEqual((row["antivirus"], row["antivirus_on"], row["definition_version"], age and float(age)), expected, name)
        linux = await self.node("linux", "Ubuntu")
        await self.put("security_current", linux, antivirus={})
        row = await self.overview(linux)
        self.assertEqual((row["antivirus"], row["antivirus_on"]), (None, None))

    # ── missing updates ──

    async def tab(self, node):
        """The number on the node's Updates tab: page.tsx (pendingUpdates) and available-updates.tsx (relevantUpdateCount)"""
        linux = (await inventory.get_linux_data(str(node), self.pool))["data"]
        updates = (linux or {}).get("updates") or {}
        if updates.get("packageManager"):
            phased = [p for p in updates.get("updates") or [] if p.get("phased")]
            total = updates.get("totalUpdates")
            return max(0, (total if total is not None else len(updates.get("updates") or [])) - len(phased))
        original, patches.get_pool = patches.get_pool, lambda: self.pool
        try:
            rows = (await patches.get_available_updates(str(node)))["updates"]
        finally:
            patches.get_pool = original
        return len([u for u in rows if not u["definition"] and not u["superseded_by"] and not u["awaiting_restart"]])

    async def test_updates_that_only_wait_for_the_restart_are_counted_like_the_updates_tab(self):
        """Many made-up nodes, each with a random state of everything pending_restart reads: the same updates are left out"""
        rnd = random.Random(275)

        def ago(hours):
            return NOW - timedelta(hours=hours)

        cluster = await self.pool.fetchval("INSERT INTO failover_clusters (id, name, reported_at) VALUES (gen_random_uuid(), 'c', now()) RETURNING id")
        job = await self.pool.fetchval("INSERT INTO jobs (name, target_type, command_type, command_data) VALUES ('j', 'device', 'patch_install', '{}') RETURNING id")
        outputs = (None, "", "{}", '{"reboot_required": true, "x": 1}', '{"reboot_required": false}', 'log\n{"reboot_required" : true, "cut": "',
                   "done\nReboot required: yes", "Reboot required: no", '{"reboot_required": "true"}')
        found = 0
        for i in range(150):
            node = await self.node(f"n{i:03}")
            for kb in ("KB1", "kb2", "KB3", None):
                await self.update(node, kb)
            await self.put("node_patch_scans", node, status=rnd.choice(("succeeded", "succeeded", "partial")), scanned_at=ago(rnd.randint(1, 9)),
                           reboot_pending=rnd.choice((True, True, False, None)))
            if rnd.random() < .7:
                await self.put("system_current", node, last_boot_time=ago(rnd.randint(1, 60)).replace(tzinfo=None))
            if rnd.random() < .5:
                await self.put("hotfixes_current", node, kb_id=rnd.choice(("KB1", "KB2")), state=rnd.choice(("installPending", "installed", None)))
            for _ in range(rnd.randint(0, 4)):
                await self.put("patch_install_outcomes", node, kb_id=rnd.choice(("KB1", "KB2", "kb3")), recorded_at=ago(rnd.randint(1, 60)),
                               outcome=rnd.choice(("installed", "already_installed", "failed")))
            if rnd.random() < .5:
                await self.put("failover_cluster_nodes", node, cluster_id=cluster, local=rnd.choice((
                    None, {}, {"readAt": ago(rnd.randint(1, 9)).isoformat(), "restartPending": rnd.choice((True, False, None))},
                    {"readAt": ago(rnd.randint(1, 9)).isoformat(), "restartPending": True, "bootedAt": ago(rnd.randint(1, 60)).isoformat()})))
            if rnd.random() < .3:
                await self.pool.execute(
                    "INSERT INTO cluster_runs (cluster_id, mode, state, started_by, plan, settings, current_node_id, current_step, phase, step_started_at) "
                    "VALUES ((SELECT id FROM failover_clusters LIMIT 1), 'confirm', $1, 'x', $2, $3, $4, $5, 'execute', $6)", rnd.choice(("finished", "failed")),
                    json.dumps([{"nodeId": str(node), "name": f"n{i:03}"}]), json.dumps({"restartPending": {f"n{i:03}": rnd.choice((True, False))}}),
                    node, rnd.choice(("install", "drain")), ago(rnd.randint(1, 9)))
            for _ in range(rnd.randint(0, 2)):
                await self.pool.execute("INSERT INTO job_instances (job_id, node_id, status, run_kind, queued_at, completed_at, stdout) "
                                        "VALUES ($1, $2, 'success', 'patch_install', $3, $4, $5)", job, rnd.choice((str(node), f"n{i:03}")),
                                        ago(rnd.randint(1, 30)), rnd.choice((None, ago(rnd.randint(1, 9)))), rnd.choice(outputs))
        # only one run of a cluster may be active: some of them in turn
        states = await self.pool.fetch("SELECT id FROM cluster_runs")
        for run in [None, *(r["id"] for r in states[:15])]:
            await self.pool.execute("UPDATE cluster_runs SET state = 'finished'")
            await self.pool.execute("UPDATE cluster_runs SET state = 'running' WHERE id = $1", run)
            counts = {r["node_id"]: r["missing_updates"] for r in await self.query({"from": "node_overview", "select": ["node_id", "missing_updates"], "limit": 1000})}
            listed = {}
            for r in await self.query({"from": "missing_updates", "select": ["node_id", "kb_id"], "limit": 1000}):
                listed.setdefault(r["node_id"], set()).add(r["kb_id"])
            async with self.pool.acquire() as conn:
                for node, count in counts.items():
                    waiting = set(await pending_restart.installed_waiting(conn, node))
                    found += bool(waiting)
                    self.assertEqual(listed[node], {kb for kb in ("KB1", "kb2", "KB3", None) if (kb or "").upper() not in waiting}, node)
                    self.assertEqual(count, 4 - len(waiting), node)
        self.assertGreater(found, 300)
        for node in list(counts)[:25]:
            self.assertEqual(await self.tab(node), counts[node])

    async def test_the_number_is_the_one_on_the_updates_tab(self):
        win, clean = await self.node("win"), await self.node("clean")
        await self.update(win, "KB1", "Cumulative Update")
        await self.update(win, "KB0", "Cumulative Update, older", superseded_by="KB1")
        await self.update(win, "KB2267602", "Security Intelligence Update for Microsoft Defender")
        await self.update(win, "UPDATE-1a2b3c4d", "Security Intelligence Update without a KB")
        await self.update(win, "UPDATE-9f8e7d6c", "Vendor - Net", "driver", driver_model="NIC", driver_class="Net", driver_provider="Vendor")
        await self.update(win, None, "No KB")
        for node in (win, clean):
            await self.put("node_patch_scans", node, status="succeeded", reboot_pending=False)
        linux = await self.node("linux", "Ubuntu")
        await self.linux(linux, {"packageManager": "apt", "totalUpdates": 4, "rebootRequired": True, "lastCheckTime": NOW.isoformat(), "updates": [
            {"name": "curl", "newVersion": "2", "installedVersion": "1", "security": True},
            {"name": "linux-image-generic", "newVersion": "7", "installedVersion": "6"}, {"name": "libssl3t64", "newVersion": "3"},
            {"name": "snapd", "newVersion": "5", "phased": True}]})
        old = await self.node("old-agent", "Debian")
        await self.pool.execute("INSERT INTO linux_data_current (node_id, updates) VALUES ($1, $2)", str(old), json.dumps(
            {"packageManager": "apt", "totalUpdates": 7, "lastCheckTime": "2026-12-25T14:50:57+01:00", "updates": [{"name": "a", "phased": True}]}))
        for node, missing, drivers in ((win, 3, 1), (clean, 0, 0), (linux, 3, None), (old, 6, None)):
            row = await self.overview(node)
            self.assertEqual((row["missing_updates"], row["missing_driver_updates"]), (missing, drivers), row["hostname"])
            self.assertEqual(await self.tab(node), missing, row["hostname"])
        self.assertEqual(((await self.overview(win))["restart_pending"], (await self.overview(linux))["restart_pending"]), (False, True))
        # and the list has these rows
        listed = sorted(await self.query({"from": "missing_updates"}), key=lambda r: r["title"].lower())
        self.assertEqual([(r["node_id"], r["kb_id"], r["title"]) for r in listed],
                         [(win, "KB1", "Cumulative Update"), (linux, None, "curl"), (linux, None, "libssl3t64"),
                          (linux, None, "linux-image-generic"), (win, None, "No KB"), (win, None, "Vendor - Net")])
        curl, ssl, kernel = listed[1:4]
        self.assertEqual((curl["category"], curl["source"], curl["installed_version"], curl["available_version"], curl["restart"]),
                         ("security", "apt", "1", "2", "never"))
        self.assertEqual((ssl["restart"], kernel["restart"]), ("can", "always"))

    async def test_unknown_is_never_zero(self):
        for name, scan, expected in (("none", None, None), ("failed", "failed", None), ("blocked", "blocked", None),
                                     ("partial", "partial", 1), ("good", "succeeded", 1)):
            for os_name in ("Windows 11", "Ubuntu"):
                node = await self.node(f"{name}-{os_name}", os_name)
                if os_name == "Ubuntu":
                    if scan is None:
                        continue
                    await self.linux(node, {"packageManager": "apt", "totalUpdates": 1, "updates": [{"name": "curl", "newVersion": "2"}]})
                else:
                    await self.update(node, "KB1")
                if scan:
                    await self.put("node_patch_scans", node, status=scan)
                row = await self.overview(node)
                self.assertEqual((row["missing_updates"], row["update_scan_status"]), (expected, scan), row["hostname"])
        # never refreshed package lists: "0 updates" says nothing
        node = await self.node("no-lists", "Debian GNU/Linux")
        await self.linux(node, {"packageManager": "apt", "totalUpdates": 0, "updates": [], "lastCheckTime": ""})
        row = await self.overview(node)
        self.assertEqual((row["missing_updates"], row["last_update_scan"]), (None, None))
        # the last list of a failed search is still there, and says so
        rows = await self.query({"from": "missing_updates", "where": [{"field": "update_scan_status", "op": "=", "value": "failed"}]})
        self.assertEqual(len(rows), 2)

    async def test_missing_since_survives_the_next_search(self):
        node = await self.node("pc")
        first = NOW - timedelta(days=20)
        for _ in range(2):      # an import can leave two catalog entries of one KB
            entry = await self.pool.fetchval("INSERT INTO patch_catalog (kb_id, title) VALUES ('KB1', 'x') RETURNING id")
            await self.pool.execute("INSERT INTO patch_catalog_nodes (patch_id, node_id, status, detected_at) VALUES ($1, $2, 'detected', $3)",
                                    entry, str(node), first)
        await self.update(node, "KB1")
        rows = await self.query({"from": "missing_updates"})
        self.assertEqual([r["missing_since"] for r in rows], [first])

    def test_the_restart_estimate_is_the_one_of_the_updates_tab(self):
        # Python's \b is a backspace in PostgreSQL
        self.assertNotIn(r"\b", qs._REBOOT_CAN + qs._REBOOT_ALWAYS)

    async def test_restart_estimate_for_many_packages(self):
        names = ["linux-image-6.8.0-1-generic", "linux-generic-hwe-24.04", "linux-headers-6.8", "linux-libc-dev", "kernel", "kernel-core.x86_64",
                 "kernel-tools.x86_64", "linux", "linux-lts", "linux-cachyos-bore", "linux-firmware", "libc6", "libc6-dev", "glibc.x86_64", "systemd",
                 "systemd-resolved", "libsystemd0", "dbus", "dbusx", "openssl", "openssl-libs.x86_64", "libssl3", "libssl3t64", "libssl-dev", "curl"]
        for name in names:
            found = await self.pool.fetchval(f"SELECT CASE WHEN $1 ~ '{qs._REBOOT_ALWAYS}' THEN 'always' "
                                             f"WHEN $1 ~ '{qs._REBOOT_CAN}' THEN 'can' ELSE 'never' END", name)
            self.assertEqual(found, patches.linux_reboot_behavior(name), name)

    # ── what it may show ──

    def test_no_user_names_and_no_addresses(self):
        for table in ("node_overview", "missing_updates"):
            columns = " ".join(qs.ALLOWED_TABLES[table])
            self.assertIsNone(re.search(r"user|owner|logged|account|\bip|mac|address", columns), columns)
            self.assertNotIn("jsonb", qs.ALLOWED_TABLES[table].values())
            self.assertEqual(set(qs.COLUMN_DESCRIPTIONS[table]), set(qs.ALLOWED_TABLES[table]))

    async def test_joins_with_nodes_groups_and_tags(self):
        node = await self.node("pc")
        group = await self.pool.fetchval("INSERT INTO groups (name) VALUES ('g') RETURNING id")
        await self.pool.execute("INSERT INTO device_groups (node_id, group_id) VALUES ($1, $2)", node, group)
        await self.update(node, "KB1")
        for table in ("node_overview", "missing_updates"):
            for query in ({"joins": [{"table": "nodes"}], "where": [{"field": "nodes.hostname", "op": "=", "value": "pc"}]},
                          {"joins": [{"table": "device_groups"}], "where": [{"field": "device_groups.group_id", "op": "=", "value": str(group)}]}):
                self.assertEqual(len(await self.query({"from": table, **query})), 1)
        self.assertEqual(await self.query({"from": "missing_updates", "select": ["kb_id", "node_count"]}), [{"kb_id": "KB1", "node_count": 1}])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Examples(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, asyncTearDown = NodeOverview.asyncSetUp, NodeOverview.asyncTearDown

    async def names(self):
        return [r["name"] for r in await self.pool.fetch("SELECT name FROM saved_queries WHERE name LIKE 'Node overview%'")]

    async def test_the_node_overview_is_added_exactly_once(self):
        self.assertEqual(await self.names(), [])     # as on an existing install
        for _ in range(2):
            await query_schema.add_examples(self.pool)
        row = await self.pool.fetchrow("SELECT * FROM saved_queries WHERE name = 'Node overview'")
        self.assertTrue(row["is_public"])
        sql, params = _build_query(QueryRequest(**json.loads(row["query_dsl"])))
        await self.pool.fetch(sql, *params)
        await self.pool.execute("UPDATE saved_queries SET name = 'Node overview, mine' WHERE id = $1", row["id"])
        await query_schema.add_examples(self.pool)
        self.assertEqual(await self.names(), ["Node overview, mine"])
        await self.pool.execute("DELETE FROM saved_queries WHERE id = $1", row["id"])
        await query_schema.ensure_schema(self.pool)
        await query_schema.add_examples(self.pool)
        self.assertEqual(await self.names(), [])

    async def test_wrong_examples_are_corrected_only_when_unchanged(self):
        for name, old_text, old, text, new in query_schema.CORRECTED_EXAMPLES:
            # a new install has the corrected one
            row = await self.pool.fetchrow("SELECT description, query_dsl FROM saved_queries WHERE name = $1", name)
            self.assertEqual((row["description"], json.loads(row["query_dsl"])), (text, json.loads(new)))
            await self.pool.execute("DELETE FROM saved_queries WHERE name = $1", name)
            own = json.dumps({**json.loads(old), "limit": 7})
            await self.pool.executemany("INSERT INTO saved_queries (name, description, query_dsl) VALUES ($1, $2, $3)",
                                        [(name, old_text, old), (name, "mine", old), (name, old_text, own)])
            await query_schema.ensure_schema(self.pool)
            rows = await self.pool.fetch("SELECT description, query_dsl FROM saved_queries WHERE name = $1", name)
            self.assertCountEqual([(r["description"], json.loads(r["query_dsl"])) for r in rows],
                                  [(text, json.loads(new)), ("mine", json.loads(old)), (old_text, json.loads(own))])
