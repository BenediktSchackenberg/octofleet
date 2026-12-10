#!/usr/bin/env python3
"""Simulated Octofleet agents for load tests: N agents that send what the real ones send.

Only against a throwaway stack (see tests/perf/README.md): it registers N nodes, pushes inventories and
creates jobs. Python 3.11, asyncio + aiohttp; several worker processes (--procs), one event loop each.

Per agent (40 % Windows, 60 % Linux, like fleet_updates_seed.sql), from linux-agent/agent.sh and
src/OctofleetAgent.Service/ - intervals in real seconds; --compress F divides the long ones (marked *):

  both     first an inventory push (POST /api/v1/inventory/full), then the long-poll
           GET /api/v1/agent/wait/<node>?kinds=...&timeout=55 in a loop; a "jobs" wake-up runs the job
           poll at once (GET /api/v1/jobs/pending/<node>); each job: POST .../start, 1-5 s "run",
           POST .../result
           inventory push* every 3600 s: the first 50-150 %, then 90-110 % of it
           agent update check* every 6 h
  Linux    POST /api/v1/live-data every 5 s (agent.sh sends it whether anyone watches or not)
           job and terminal polls every 600 s while the long-poll works (LONG_POLL_FALLBACK_INTERVAL)
  Windows  POST /api/v1/live-data at the interval the server answers (intervalSeconds, 300 s unwatched)
           every 60 s: deployments, remediation jobs, service assignments (not stretched by the long-poll)
           every 300 s: job, terminal, screen and shell polls (AgentWake.IdleInterval); event log push;
           sensor health report
           every 3600 s*: effective monitoring policy (5 sensors)

Output: <out>/sim.json (per endpoint: count, errors by status/exception, latency p50/p95/p99/max; a
10 s timeline; fan-out and burst timings) and <out>/sim.txt (summary).

  agent_sim.py --api http://backend:8080 --agents 500 --ramp 60 --duration 600 --compress 10 --out DIR
  agent_sim.py --dry-run          5 agents, every call once; exit 1 unless all answered 2xx
  --fanout-at S                   at S s: an admin creates a group of all agents and one `run` job for it
  --burst-at S --burst-window W   at S s: every agent pushes its inventory within W s
"""
import argparse
import asyncio
import json
import math
import multiprocessing as mp
import os
import random
import resource
import signal
import sys
import threading
import time
from collections import defaultdict

try:
    import aiohttp
except ImportError:  # pragma: no cover
    sys.exit("agent_sim.py needs aiohttp (pip install aiohttp)")

HOLD = 55                      # long-poll hold time both agents ask for
LINUX_LIVE = 5                 # agent.sh LIVE_DATA_INTERVAL
LINUX_FALLBACK = 600           # agent.sh LONG_POLL_FALLBACK_INTERVAL (job and terminal polls)
WIN_IDLE = 300                 # AgentWake.IdleInterval
WIN_MINUTE = 60                # DeploymentPoller, RemediationPoller, ServiceReconciliationPoller
PUSH_INTERVAL = 3600           # inventory, both agents (*)
POLICY_INTERVAL = 3600         # Windows sensors' effective policy (*)
UPDATE_CHECK = 6 * 3600        # agent update check, both (*)
FANOUT_NAME = "loadtest-fanout"

# ---------------------------------------------------------------------------------------------- payloads

_rng = random.Random(42)
_ARCH = ("amd64", "all", "amd64", "amd64", "i386")


def _pkg(i):
    return f"pkg-{i:04d}-" + "".join(_rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(6))


def linux_inventory_template(software: int, updates: int) -> dict:
    """The shape of agent.sh collect_full_inventory with synthetic values; NODE is replaced per agent."""
    sw = [{"name": _pkg(i), "version": f"{i % 9}.{i % 13}.{i % 7}-1ubuntu{i % 3}", "architecture": _ARCH[i % 5],
           "sourcePackage": f"src-{i:04d}", "sourceVersion": f"{i % 9}.{i % 13}.{i % 7}-1"} for i in range(software)]
    services = [{"name": f"svc-{i:03d}", "loadState": "loaded", "activeState": "active" if i % 3 else "inactive",
                 "subState": "running" if i % 3 else "dead", "description": f"Synthetic service number {i} for load tests"}
                for i in range(200)]
    upd = [{"name": f"pkg-{i:04d}", "newVersion": f"{i % 9}.{i % 13}.{i % 7 + 1}-1", "repository": "stable-updates,stable-security",
            "security": i % 4 == 0, "arch": "amd64", "installedVersion": f"{i % 9}.{i % 13}.{i % 7}-1"} for i in range(updates)]
    disks = [{"mount": m, "device": f"/dev/sda{n}", "totalBytes": 130664861696, "usedBytes": 70447411200,
              "availableBytes": 54213074944, "usedPercent": 56.5} for n, m in enumerate(("/", "/boot", "/boot/efi"))]
    return {
        "nodeId": "NODE", "hostname": "NODE", "agentVersion": "0.9.7-linux", "collectedAt": "TS",
        "hardware": {
            "cpu": {"name": "Synthetic 16-Core Processor", "manufacturer": "GenuineSim", "architecture": "x86_64", "cores": 4,
                    "logicalProcessors": 8, "threads": 8, "maxClockSpeedMHz": None, "currentClockSpeedMHz": 3000,
                    "l2CacheKB": 4096, "l3CacheKB": 32768, "socketDesignation": ""},
            "ram": {"totalGB": 16, "totalBytes": 17179869184, "usableGB": 15.1, "usableBytes": 16225697792,
                    "availableBytes": 12614492160, "modules": [], "moduleCount": 0},
            "disks": {"physical": [{"deviceId": "/dev/sda", "model": "Virtual Disk", "manufacturer": "Sim", "sizeGB": 127,
                                    "interfaceType": "SCSI", "mediaType": None, "isSsd": None, "serialNumber": "NODE-disk"}],
                      "volumes": [{"volumeName": "/dev/sda1", "fileSystem": "ext4", "driveLetter": "/", "sizeGB": 121.7,
                                   "freeGB": 50.5, "usedPercent": 56.5}]},
            "gpu": [{"name": "Virtual VGA", "driverName": "virtio_gpu", "driverVersion": "6.8.0", "currentResolution": "1024x768"}],
            "mainboard": {"manufacturer": "Sim", "product": "Virtual Machine", "version": "1.0", "serialNumber": ""},
            "bios": {"name": "Sim BIOS", "manufacturer": "Sim", "version": "1.0", "releaseDate": "2025-01-01"},
            "virtualization": {"isVirtual": True, "hypervisor": "kvm"}},
        "software": {"count": software, "software": sw},
        "system": {"hostname": "NODE", "operatingSystem": {"name": "Ubuntu", "version": "24.04.3 LTS", "id": "ubuntu", "kernel": "6.8.0-90-generic"},
                   "os": {"name": "Ubuntu", "version": "24.04.3 LTS", "build": "6.8.0-90-generic", "computerName": "NODE",
                          "agentVersion": "0.9.7-linux", "lastBootTime": "2026-12-01T06:00:00", "uptimeHours": 170.2,
                          "uptimeFormatted": "7d 2h"},
                   "uptime": {"seconds": 612720, "bootTime": "2026-12-01T06:00:00+00:00"}, "timezone": "Etc/UTC",
                   "architecture": "x86_64", "platform": "linux"},
        "network": {"interfaces": [{"name": n, "mac": f"02:00:00:00:00:0{k}", "mtu": 1500, "state": "UP", "speedMbps": 10000,
                                    "addresses": [{"family": "inet", "address": f"10.{k}.0.10", "prefixlen": 24}]}
                                   for k, n in enumerate(("lo", "eth0", "eth1"))],
                    "defaultGateway": "10.1.0.1", "dnsServers": ["10.1.0.1"]},
        "security": {"loginUsers": ["root", "ops"], "sudoUsers": ["ops"], "ssh": {"port": "22", "permitRootLogin": "no",
                     "passwordAuthentication": "no"}, "firewall": {"type": "ufw", "status": "active"},
                     "mandatoryAccessControl": "apparmor:enabled"},
        "performance": {"loadAverage": {"load1": 0.3, "load5": 0.2, "load15": 0.1},
                        "cpuCores": [{"core": c, "usagePercent": 4.0} for c in range(8)],
                        "memory": {"totalBytes": 16225697792, "freeBytes": 959160320, "availableBytes": 12619636736,
                                   "buffersBytes": 829874176, "cachedBytes": 10976485376},
                        "swap": {"totalBytes": 4099928064, "usedBytes": 696320, "freeBytes": 4099231744},
                        "diskIo": [{"device": "sda", "readsCompleted": 175645, "writesCompleted": 2783907,
                                    "readBytes": 7120421376, "writeBytes": 99467756544}],
                        "diskSpace": disks, "networkIo": []},
        "services": {"services": services, "summary": {"total": 200, "active": 133, "failed": 0, "inactive": 67},
                     "enabledServices": [s["name"] for s in services[:60]]},
        "updates": {"packageManager": "apt", "totalUpdates": updates, "securityUpdates": len([u for u in upd if u["security"]]),
                    "phasedUpdates": 0, "lastCheckTime": "2026-12-08T06:00:00+00:00", "rebootRequired": False,
                    "rebootPackages": [], "securitySource": None,
                    "release": {"id": "ubuntu", "versionId": "24.04", "idLike": "debian", "name": "Ubuntu", "buildId": None},
                    "updates": upd},
        "diskHealth": {"smartctlAvailable": False, "disks": []},
    }


def windows_inventory_template(software: int) -> dict:
    """The shape of InventoryCollector's full push (hardware, software, hotfixes, system, security, network, browser)."""
    sw = [{"name": f"Program {i:04d} " + _pkg(i), "version": f"{i % 20}.{i % 11}.{i}", "publisher": f"Vendor {i % 37}",
           "installDate": "20250101", "installLocation": f"C:\\Program Files\\Program{i:04d}", "architecture": "x64"}
          for i in range(software)]
    hotfixes = [{"hotfixId": f"KB50{i:05d}", "description": "Security Update", "installedOn": "2026-11-12", "installedBy": "NT AUTHORITY\\SYSTEM"}
                for i in range(30)]
    history = [{"updateId": f"{i:08x}-0000-0000-0000-000000000000", "kbId": f"KB50{i:05d}", "title": f"2026-11 Cumulative Update (KB50{i:05d})",
                "installedOn": "2026-11-12T10:00:00Z", "operation": "Installation", "resultCode": "Succeeded", "categories": ["Security Updates"]}
               for i in range(50)]
    return {
        "nodeId": "NODE", "hostname": "NODE",
        "hardware": {"cpu": {"name": "Synthetic CPU", "cores": 8, "logicalProcessors": 16},
                     "ram": {"totalGB": 32, "modules": [{"capacityGB": 16, "speed": 3200}] * 2},
                     "disks": {"physical": [{"model": "Virtual NVMe", "sizeGB": 512}],
                               "volumes": [{"driveLetter": "C:", "sizeGB": 511, "freeGB": 200, "fileSystem": "NTFS"}]},
                     "mainboard": {"manufacturer": "Sim", "product": "Board"}, "bios": {"manufacturer": "Sim", "version": "1.0"},
                     "gpus": [{"name": "Virtual GPU"}], "nics": [{"name": "Ethernet", "mac": "02:00:00:00:00:01"}]},
        "software": {"software": sw},
        "hotfixes": {"hotfixes": hotfixes, "updateHistory": history},
        "system": {"os": {"name": "Microsoft Windows 11 Enterprise", "version": "10.0.26100", "build": "26100.4652",
                          "computerName": "NODE", "agentVersion": "0.9.7", "lastBootTime": "2026-12-01T06:00:00Z"},
                   "domain": "WORKGROUP"},
        "security": {"antivirus": {"name": "Defender", "enabled": True, "upToDate": True},
                     "firewall": {"domain": True, "private": True, "public": True},
                     "tpm": {"present": True, "enabled": True, "version": "2.0"}, "uac": {"enabled": True},
                     "bitlocker": {"volumes": [{"drive": "C:", "status": "FullyEncrypted"}]}},
        "network": {"networkInterfaces": [{"name": "Ethernet", "mac": "02:00:00:00:00:01", "ipAddresses": ["10.2.0.20"]}],
                    "openPorts": [{"port": 135, "protocol": "TCP"}, {"port": 445, "protocol": "TCP"}]},
        "browser": {"users": []},
    }


def linux_live(node: str) -> bytes:
    procs = [{"name": f"/usr/bin/proc{i}", "pid": 1000 + i, "cpuPercent": round(random.random() * 5, 1),
              "memoryMb": 50 + i, "userName": "root"} for i in range(20)]
    logs = [{"timestamp": "2026-12-08T00:00:00Z", "level": "Information", "source": "octofleet-agent",
             "message": "Inventory pushed successfully"} for _ in range(20)]
    net = [{"name": n, "linkUp": True, "speedMbps": 10000, "rxBytesPerSec": 1200, "txBytesPerSec": 800,
            "rxTotalMb": 120.5, "txTotalMb": 80.1} for n in ("eth0", "eth1")]
    return json.dumps({"nodeId": node, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "metrics": {"cpuPercent": round(random.random() * 30, 1), "memoryPercent": 42.0, "diskPercent": 56.5},
                       "processes": procs, "network": net, "agentLogs": logs, "loggedOnUsers": []}).encode()


def windows_live(node: str) -> bytes:
    # unwatched: performance data only (LiveDataPoller)
    return json.dumps({"nodeId": node, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "metrics": {"cpuPercent": round(random.random() * 30, 1), "memoryPercent": 55.0, "diskPercent": 40.0,
                                   "cpuMaxPercent": 60.0, "memoryMaxPercent": 70.0}}).encode()


def eventlog(node: str) -> bytes:
    ev = [{"logName": "System", "eventId": 7036, "level": 4, "levelName": "Information", "recordId": random.randint(1, 10**9),
           "source": "Service Control Manager",
           "message": f"The service {i} entered the running state.", "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
          for i in range(10)]
    return json.dumps({"nodeId": node, "events": ev}).encode()


# ---------------------------------------------------------------------------------------------- stats

BUCKET = math.log(1.02)


def bucket(ms: float) -> int:
    return int(math.log(max(ms, 0.1) / 0.1) / BUCKET)


def from_bucket(b: int) -> float:
    return 0.1 * math.exp((b + 0.5) * BUCKET)


class Stats:
    """Per endpoint: count, errors, latency histogram (2 % buckets); a 10 s timeline."""

    def __init__(self):
        self.ep = defaultdict(lambda: {"count": 0, "errors": defaultdict(int), "hist": defaultdict(int), "max": 0.0, "sum": 0.0})
        self.timeline = defaultdict(lambda: defaultdict(lambda: {"n": 0, "err": 0, "hist": defaultdict(int)}))
        self.events = defaultdict(list)     # fan-out / burst: (label, wall time)
        self.counters = defaultdict(int)
        self.limit = []

    def add(self, name, ms, error=None):
        e = self.ep[name]
        e["count"] += 1
        e["sum"] += ms
        e["max"] = max(e["max"], ms)
        b = bucket(ms)
        e["hist"][b] += 1
        if error:
            e["errors"][error] += 1
        t = self.timeline[int(time.time() // 10 * 10)][name]
        t["n"] += 1
        t["hist"][b] += 1
        if error:
            t["err"] += 1

    def dump(self):
        return {"ep": {k: {**v, "errors": dict(v["errors"]), "hist": dict(v["hist"])} for k, v in self.ep.items()},
                "timeline": {t: {k: {**v, "hist": dict(v["hist"])} for k, v in d.items()} for t, d in self.timeline.items()},
                "events": dict(self.events), "counters": dict(self.counters), "limit": self.limit}


def percentile(hist: dict, p: float) -> float:
    total = sum(hist.values())
    if not total:
        return 0.0
    want = p * total
    seen = 0
    for b in sorted(hist, key=int):
        seen += hist[b]
        if seen >= want:
            return from_bucket(int(b))
    return 0.0


def merge(dumps):
    ep = defaultdict(lambda: {"count": 0, "errors": defaultdict(int), "hist": defaultdict(int), "max": 0.0, "sum": 0.0})
    tl = defaultdict(lambda: defaultdict(lambda: {"n": 0, "err": 0, "hist": defaultdict(int)}))
    events, counters = defaultdict(list), defaultdict(int)
    limits = []
    for d in dumps:
        limits += d.get("limit", [])
        for k, v in d["ep"].items():
            e = ep[k]
            e["count"] += v["count"]; e["sum"] += v["sum"]; e["max"] = max(e["max"], v["max"])
            for x, n in v["errors"].items(): e["errors"][x] += n
            for b, n in v["hist"].items(): e["hist"][int(b)] += n
        for t, eps in d["timeline"].items():
            for k, v in eps.items():
                x = tl[int(t)][k]
                x["n"] += v["n"]; x["err"] += v["err"]
                for b, n in v["hist"].items(): x["hist"][int(b)] += n
        for k, v in d["events"].items(): events[k] += v
        for k, v in d["counters"].items(): counters[k] += v
    events["limit"] = limits
    return ep, tl, events, counters


# ---------------------------------------------------------------------------------------------- agents

class Sim:
    def __init__(self, args, worker: int, stats: Stats, t0: float):
        self.a = args
        self.worker = worker
        self.stats = stats
        self.t0 = t0                     # wall time the run started (all workers)
        self.stop = asyncio.Event()
        self.key = os.environ.get("AGENT_KEY", "")
        self.api = args.api.rstrip("/")
        self.lin_tpl = json.dumps(linux_inventory_template(args.software, args.updates))
        self.win_tpl = json.dumps(windows_inventory_template(args.software))
        self.register_gate = asyncio.Semaphore(max(1, args.register_concurrency // args.procs)) if args.register_concurrency else None
        self.n_agents = 0

    def long(self, seconds: float) -> float:
        return seconds / self.a.compress

    def elapsed(self) -> float:
        return time.time() - self.t0

    async def sleep(self, seconds: float) -> bool:
        """Sleeps; False when the run is over."""
        try:
            await asyncio.wait_for(self.stop.wait(), max(0.0, seconds))
            return False
        except asyncio.TimeoutError:
            return not self.stop.is_set()

    async def call(self, s, name, method, path, body=None, timeout=60.0, ok=(200, 201, 202, 204)):
        started = time.perf_counter()
        status, data = None, None
        try:
            headers = {"X-API-Key": self.key}
            if body is not None:
                headers["Content-Type"] = "application/json"
            async with s.request(method, self.api + path, data=body, headers=headers,
                                 timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                status = r.status
                raw = await r.read()
                if status == 200 and raw[:1] in (b"{", b"["):
                    try:
                        data = json.loads(raw)
                    except ValueError:
                        data = None
            err = None if status in ok else f"HTTP {status}"
        except asyncio.TimeoutError:
            err = "timeout"
        except aiohttp.ClientError as exc:
            err = type(exc).__name__
        except OSError as exc:
            err = f"OSError {exc.errno}"
        ms = (time.perf_counter() - started) * 1000
        self.stats.add(name, ms, err)
        return status, data, ms

    async def push_inventory(self, s, ag, reason):
        tpl = self.win_tpl if ag["win"] else self.lin_tpl
        body = tpl.replace('"NODE"', json.dumps(ag["node"])).replace('"TS"', json.dumps(time.strftime("%Y-%m-%dT%H:%M:%SZ"))).encode()
        status, _, _ = await self.call(s, "inventory_full", "POST", "/api/v1/inventory/full", body, timeout=120)
        if reason == "burst":
            self.stats.events["burst_done"].append(time.time())
        return status == 200

    async def run_jobs(self, s, ag, trigger):
        status, data, _ = await self.call(s, "jobs_pending", "GET", f"/api/v1/jobs/pending/{ag['node']}", timeout=60)
        jobs = (data or {}).get("jobs") or []
        for job in jobs:
            fan = str(job.get("jobName", "")).startswith(FANOUT_NAME)
            if fan:
                self.stats.events["fanout_fetched"].append(time.time())
                self.stats.counters[f"fanout_fetch_by_{trigger}"] += 1
            iid = job.get("instanceId")
            await self.call(s, "job_start", "POST", f"/api/v1/jobs/instances/{iid}/start")
            await self.sleep(random.uniform(1, 5))
            res = json.dumps({"success": True, "status": "success", "exitCode": 0, "stdout": "ok\n", "stderr": ""}).encode()
            st, _, _ = await self.call(s, "job_result", "POST", f"/api/v1/jobs/instances/{iid}/result", res)
            if fan:
                self.stats.events["fanout_reported" if st in (200, 201) else "fanout_report_failed"].append(time.time())

    async def job_loop(self, s, ag):
        fallback = WIN_IDLE if ag["win"] else LINUX_FALLBACK
        while not self.stop.is_set():
            woke = False
            try:
                await asyncio.wait_for(ag["wake"].wait(), fallback * random.uniform(0.9, 1.1))
                woke = True
            except asyncio.TimeoutError:
                pass
            ag["wake"].clear()
            if self.stop.is_set():
                return
            await self.run_jobs(s, ag, "wake" if woke else "fallback")

    async def wait_loop(self, s, ag):
        kinds = ",".join(("jobs", "remediation", "terminal", "screen", "shell", "deployments", "live")) if ag["win"] else "jobs,terminal"
        failures = 0
        while not self.stop.is_set():
            status, data, ms = await self.call(s, "wait", "GET", f"/api/v1/agent/wait/{ag['node']}?kinds={kinds}&timeout={HOLD}",
                                               timeout=HOLD + 20)
            if status == 200 and isinstance(data, dict):
                failures = 0
                wake = data.get("wake") or []
                if wake:
                    self.stats.add("wait_woken", ms)
                else:
                    # an empty answer beyond the hold time: how late the server answered
                    self.stats.add("wait_overrun", max(0.0, ms - HOLD * 1000) + 0.1)
                if "jobs" in wake:
                    ag["wake"].set()
                    if ag["win"]:
                        await asyncio.sleep(0)
                    else:
                        # agent.sh waits until the main loop ran the poll (it ticks every second)
                        await self.sleep(1)
                if ms < 1000 and not await self.sleep(1):
                    return
            else:
                failures += 1
                delay = 30 if ag["win"] else min(300, 15 * 2 ** (failures - 1))
                if not await self.sleep(delay / 2 + random.random() * delay if not ag["win"] else delay):
                    return

    async def linux_main(self, s, ag):
        # agent.sh's first live push gets a 404 for a new node and pushes the inventory first; here the live
        # loop simply starts after the first push (no 404 per new agent in the numbers)
        await ag["known"].wait()
        live_paused = False
        while not self.stop.is_set():
            if not live_paused:
                status, _, _ = await self.call(s, "live_data", "POST", "/api/v1/live-data", linux_live(ag["node"]), ok=(200,))
                if status == 404:
                    live_paused = True
            if not await self.sleep(LINUX_LIVE + random.uniform(0, 1)):
                return
            if live_paused and ag["pushed"]:
                live_paused = False

    async def push_loop(self, s, ag):
        # the first push at start (a new agent: the server must know the node); then 50-150 % of the interval
        # (FirstDelay / agent.sh push_first), then 90-110 %
        first = True
        while not self.stop.is_set():
            if first and self.register_gate is not None:
                # setup only (--register-concurrency): the first push of a new node waits for a free slot
                async with self.register_gate:
                    ok = await self.push_inventory(s, ag, "register")
            else:
                ok = await self.push_inventory(s, ag, "scheduled")
            if first and ok:
                self.stats.counters["registered"] += 1
                if self.stats.counters["registered"] == self.n_agents:
                    self.stats.events["registered_all"].append(time.time())
            ag["pushed"] = ag["pushed"] or ok
            if ok:
                ag["known"].set()
            if not ok:
                delay = 60 * random.uniform(1, 1.5)
            elif first:
                delay = self.long(PUSH_INTERVAL) * random.uniform(0.5, 1.5)
            else:
                delay = self.long(PUSH_INTERVAL) * random.uniform(0.9, 1.1)
            first = False
            if not await self.sleep(delay):
                return

    async def every(self, seconds, fn, first=None):
        if first is None:
            first = random.uniform(0, min(seconds, 5) if self.a.dry_run else seconds)
        if not await self.sleep(first):
            return
        while not self.stop.is_set():
            await fn()
            if not await self.sleep(seconds * random.uniform(0.95, 1.05)):
                return

    async def windows_live(self, s, ag):
        await ag["known"].wait()
        interval = 10
        while not self.stop.is_set():
            if not await self.sleep(interval):
                return
            status, data, _ = await self.call(s, "live_data", "POST", "/api/v1/live-data", windows_live(ag["node"]), ok=(200,))
            if status == 200 and isinstance(data, dict) and isinstance(data.get("intervalSeconds"), int):
                interval = max(5, min(3600, data["intervalSeconds"]))
            elif status == 404:
                interval = 300
            else:
                interval = 60

    async def agent(self, s, ag):
        n = ag["node"]
        if not await self.sleep(ag["start"] - self.elapsed()):
            return
        self.stats.counters["started"] += 1
        tasks = [self.push_loop(s, ag), self.wait_loop(s, ag), self.job_loop(s, ag),
                 self.every(self.long(UPDATE_CHECK), lambda: self.call(
                     s, "release_check", "GET", "/api/v1/agent/releases/latest" if ag["win"] else "/api/v1/agent/releases/linux/latest",
                     ok=(200, 404)), first=self.long(120) + random.uniform(0, 10))]
        if ag["win"]:
            tasks += [self._after_known(ag, [
                self.windows_live(s, ag),
                self.every(WIN_MINUTE, lambda: self.call(s, "deployments", "GET", f"/api/v1/nodes/{n}/deployments")),
                self.every(WIN_MINUTE, lambda: self.call(s, "remediation_pending", "GET", f"/api/v1/remediation/jobs/pending/{n}")),
                self.every(WIN_MINUTE, lambda: self.call(s, "service_assignments", "GET", f"/api/v1/nodes/{n}/service-assignments")),
                self.every(WIN_IDLE, lambda: self.call(s, "terminal_pending", "GET", f"/api/v1/terminal/pending/{n}")),
                self.every(WIN_IDLE, lambda: self.call(s, "screen_pending", "GET", f"/api/v1/screen/pending/{n}")),
                self.every(WIN_IDLE, lambda: self.call(s, "shell_pending", "GET", f"/api/v1/shell/pending/{n}")),
                self.every(WIN_IDLE, lambda: self.call(s, "eventlog", "POST", f"/api/v1/nodes/{n}/eventlog", eventlog(n))),
                self.every(WIN_IDLE, lambda: self.call(s, "agent_health", "POST", f"/api/v1/agents/{n}/health",
                                                      json.dumps({"queue_depth": 0, "drop_count": 0, "cpu_percent": 0.1}).encode())),
                self.every(self.long(POLICY_INTERVAL), self._policy(s, n)),
            ])]
        else:
            tasks += [self.linux_main(s, ag),
                      self.every(LINUX_FALLBACK, lambda: self.call(s, "terminal_pending", "GET", f"/api/v1/terminal/pending/{n}"))]
        if self.a.burst_at:
            tasks.append(self._burst(s, ag))
        await asyncio.gather(*tasks)

    async def _after_known(self, ag, coros):
        # the Windows pollers of a new node start after its first inventory (the server knows it then)
        try:
            await ag["known"].wait()
        except asyncio.CancelledError:
            for c in coros:
                c.close()
            raise
        await asyncio.gather(*coros)

    def _policy(self, s, n):
        async def run():
            for _ in range(5):  # one fetch per sensor
                await self.call(s, "effective_policy", "GET", f"/api/v1/monitoring/nodes/{n}/effective-policy")
        return run

    async def _burst(self, s, ag):
        if await self.sleep(self.a.burst_at + random.uniform(0, self.a.burst_window) - self.elapsed()):
            self.stats.events["burst_start"].append(time.time())
            await self.push_inventory(s, ag, "burst")

    async def run(self, agents):
        self.n_agents = len(agents)
        conn = aiohttp.TCPConnector(limit=0, keepalive_timeout=90, ttl_dns_cache=3600)
        async with aiohttp.ClientSession(connector=conn) as s:
            stopper = asyncio.create_task(self._stop_after())
            tasks = [asyncio.create_task(self.agent(s, ag)) for ag in agents]
            await self.stop.wait()
            # requests still open at the end (held long-polls, a job's sleep) are dropped, not waited for
            done, pending = await asyncio.wait(tasks, timeout=3)
            for t in pending:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            stopper.cancel()

    async def _stop_after(self):
        await asyncio.sleep(max(0, self.t0 + self.a.duration - time.time()))
        self.stop.set()


def node_name(i: int, win: bool) -> str:
    return f"SIM-{i:06d}" if win else f"sim-{i:06d}"


def plan(args):
    agents = []
    for i in range(1, args.agents + 1):
        win = (i % 5) < 2 if not args.only else args.only == "windows"
        agents.append({"i": i, "win": win, "node": node_name(i, win), "start": random.uniform(0, args.ramp)})
    return agents


def worker_main(args, worker, t0, agents, q, stop_flag):
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
    except (ValueError, OSError):
        pass
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    stats = Stats()

    async def main():
        sim = Sim(args, worker, stats, t0)
        for ag in agents:
            ag["wake"], ag["known"], ag["pushed"] = asyncio.Event(), asyncio.Event(), False

        async def watch_flag():
            # every agent subset is a random sample of the fleet: each worker checks the limit criteria on its
            # own numbers and stops all workers through the shared flag
            last = 0
            while not sim.stop.is_set():
                if stop_flag.value:
                    sim.stop.set()
                now = time.time()
                if now - last >= 10:
                    last = now
                    reasons = limit_hit(stats.timeline, int(now // 10 * 10))
                    if worker == 0:
                        cur = stats.timeline.get(int(now // 10 * 10) - 10, {})
                        print(f"[{now - t0:6.0f}s] started {stats.counters['started']}/{len(agents)} (worker 0) last 10 s: " +
                              " ".join(f"{k}={v['n']}/{percentile(v['hist'], .95):.0f}ms" + (f"/err{v['err']}" if v['err'] else "")
                                       for k, v in sorted(cur.items())), flush=True)
                    registered = stats.counters["registered"] >= len(agents) or not args.register_concurrency
                    checked = registered and args.ramp < now - t0 < (args.burst_at or float("inf"))
                    if reasons and args.stop_on_limit and checked:
                        stats.limit.append(f"{now - t0:.0f}s: " + ", ".join(reasons))
                        print("LIMIT:", stats.limit[-1], flush=True)
                        stop_flag.value = 1
                        sim.stop.set()
                await asyncio.sleep(1)
        w = asyncio.create_task(watch_flag())
        await sim.run(agents)
        w.cancel()
    c0 = os.times()
    asyncio.run(main())
    c1 = os.times()
    stats.counters["cpu_seconds"] = round((c1.user - c0.user) + (c1.system - c0.system), 1)
    q.put(stats.dump())


# ---------------------------------------------------------------------------------------------- admin side

async def admin_fanout(args, t0, stats_events):
    """At --fanout-at: a group of all simulated nodes and one `run` job for it, as an admin through the API."""
    await asyncio.sleep(max(0, t0 + args.fanout_at - time.time()))
    api = args.api.rstrip("/") + "/api/v1"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as s:
        async with s.post(f"{api}/auth/login", json={"username": "admin", "password": os.environ.get("ADMIN_PASSWORD", "")}) as r:
            token = (await r.json())["access_token"]
        h = {"Authorization": f"Bearer {token}"}
        async with s.post(f"{api}/groups", json={"name": f"loadtest-{int(time.time())}"}, headers=h) as r:
            g = await r.json()
            gid = (g.get("group") or {}).get("id") or g.get("id")
        names = [node_name(i, (i % 5) < 2 if not args.only else args.only == "windows") for i in range(1, args.agents + 1)]
        g0 = time.time()
        for k in range(0, len(names), 1000):
            async with s.post(f"{api}/groups/{gid}/members", json={"nodeIds": names[k:k + 1000]}, headers=h) as r:
                if r.status >= 300:
                    print("group members:", r.status, (await r.text())[:300], flush=True)
        stats_events["group_seconds"] = time.time() - g0
        body = {"name": f"{FANOUT_NAME}-{args.agents}", "targetType": "group", "targetId": gid,
                "commandType": "run", "commandData": {"command": "echo ok"}}
        c0 = time.time()
        async with s.post(f"{api}/jobs", json=body, headers=h) as r:
            res = await r.json()
        stats_events["create_start"] = c0
        stats_events["create_done"] = time.time()
        stats_events["instances"] = res.get("instances")
        print(f"fan-out job created: {res.get('instances')} instances in {time.time() - c0:.1f} s", flush=True)


async def admin_reads(args, t0, out):
    """--reads-at: UI reads under load (node list, dashboard, jobs list, fleet updates), 5 each."""
    await asyncio.sleep(max(0, t0 + args.reads_at - time.time()))
    api = args.api.rstrip("/") + "/api/v1"
    paths = ["/nodes", "/dashboard/summary", "/jobs?range=24h", "/patches/fleet?limit=100", "/patches/fleet?limit=100&offset=9900",
             "/patches/fleet?os=windows&security=1&limit=100", "/health"]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as s:
        async with s.post(f"{api}/auth/login", json={"username": "admin", "password": os.environ.get("ADMIN_PASSWORD", "")}) as r:
            token = (await r.json())["access_token"]
        h = {"Authorization": f"Bearer {token}"}
        for p in paths:
            times, codes = [], []
            for _ in range(5):
                c = time.perf_counter()
                url = (args.api.rstrip("/") + "/health") if p == "/health" else api + p
                async with s.get(url, headers=h) as r:
                    await r.read()
                    codes.append(r.status)
                times.append(round(time.perf_counter() - c, 3))
            out[p] = {"seconds": times, "median": sorted(times)[2], "codes": sorted(set(codes))}
            print(f"read {p}: median {sorted(times)[2]:.3f}s {times} {sorted(set(codes))}", flush=True)


# ---------------------------------------------------------------------------------------------- report

def summarize(args, ep, tl, events, counters, admin, reads, wall):
    dur = max(1.0, wall)
    out = {"args": vars(args), "wall_seconds": round(wall, 1), "counters": counters, "endpoints": {}, "reads": reads}
    for k in sorted(ep, key=lambda k: -ep[k]["count"]):
        v = ep[k]
        errs = sum(v["errors"].values())
        out["endpoints"][k] = {
            "count": v["count"], "per_second": round(v["count"] / dur, 2), "errors": dict(v["errors"]),
            "error_rate": round(errs / v["count"], 4) if v["count"] else 0,
            "p50_ms": round(percentile(v["hist"], .5), 1), "p95_ms": round(percentile(v["hist"], .95), 1),
            "p99_ms": round(percentile(v["hist"], .99), 1), "max_ms": round(v["max"], 1)}
    out["timeline"] = [
        {"t": t - int(out["args"]["t0"]), **{k: {"n": v["n"], "err": v["err"], "p95_ms": round(percentile(v["hist"], .95), 1)}
                                            for k, v in tl[t].items()}} for t in sorted(tl)]
    if admin.get("create_start"):
        c = admin["create_start"]
        f, r = sorted(events.get("fanout_fetched", [])), sorted(events.get("fanout_reported", []))
        out["fanout"] = {
            "instances": admin.get("instances"), "group_add_seconds": round(admin.get("group_seconds", 0), 1),
            "create_seconds": round(admin["create_done"] - c, 2),
            "fetched": len(f), "reported": len(r), "report_failed": len(events.get("fanout_report_failed", [])),
            "fetch_by_wake": counters.get("fanout_fetch_by_wake", 0), "fetch_by_fallback": counters.get("fanout_fetch_by_fallback", 0),
            "all_fetched_s": round(f[-1] - c, 1) if f else None, "p50_fetched_s": round(f[len(f) // 2] - c, 1) if f else None,
            "all_reported_s": round(r[-1] - c, 1) if r else None, "p50_reported_s": round(r[len(r) // 2] - c, 1) if r else None}
    # per phase: setup (until all nodes are registered), steady (until the fan-out), fan-out (60 s), burst (to the end)
    t0 = out["args"]["t0"]
    reg = max(events.get("registered_all") or [t0 + args.ramp]) - t0
    marks = [("setup", 0, reg), ("steady", reg + 30, args.fanout_at or args.burst_at or wall),
             ("fanout", args.fanout_at, args.fanout_at + 60 if args.fanout_at else 0), ("burst", args.burst_at, wall if args.burst_at else 0)]
    out["setup_seconds"] = round(reg, 1)
    out["phases"] = {}
    for name, a, b in marks:
        if b <= a:
            continue
        agg = defaultdict(lambda: {"n": 0, "err": 0, "hist": defaultdict(int)})
        for t in tl:
            if a <= t - t0 < b:
                for k, v in tl[t].items():
                    agg[k]["n"] += v["n"]; agg[k]["err"] += v["err"]
                    for x, c in v["hist"].items(): agg[k]["hist"][int(x)] += c
        out["phases"][name] = {"from_s": round(a), "to_s": round(b), "endpoints": {
            k: {"count": v["n"], "per_second": round(v["n"] / max(1, b - a), 2), "errors": v["err"],
                "p50_ms": round(percentile(v["hist"], .5), 1), "p95_ms": round(percentile(v["hist"], .95), 1),
                "p99_ms": round(percentile(v["hist"], .99), 1)} for k, v in sorted(agg.items(), key=lambda kv: -kv[1]["n"])}}
    if events.get("burst_done"):
        b, d = sorted(events["burst_start"]), sorted(events["burst_done"])
        out["burst"] = {"pushes": len(d), "first_start_to_last_done_s": round(d[-1] - b[0], 1)}
    return out


def text_summary(res):
    a = res["args"]
    lines = [f"agents {a['agents']} ramp {a['ramp']} s duration {a['duration']} s compress {a['compress']} procs {a['procs']}"
             f" wall {res['wall_seconds']} s, simulator CPU {res['counters'].get('cpu_seconds', 0)} s"
             f" ({res['counters'].get('cpu_seconds', 0) / max(1, res['wall_seconds']):.2f} cores)",
             f"{'endpoint':22} {'count':>8} {'/s':>8} {'err%':>6} {'p50':>9} {'p95':>9} {'p99':>9} {'max':>9}  errors"]
    for k, v in res["endpoints"].items():
        lines.append(f"{k:22} {v['count']:8d} {v['per_second']:8.2f} {v['error_rate'] * 100:6.2f} {v['p50_ms']:9.1f} "
                     f"{v['p95_ms']:9.1f} {v['p99_ms']:9.1f} {v['max_ms']:9.1f}  {v['errors'] or ''}")
    for ph, v in (res.get("phases") or {}).items():
        lines.append(f"phase {ph} {v['from_s']}-{v['to_s']} s: " + ", ".join(
            f"{k} {e['per_second']}/s p95 {e['p95_ms']:.0f}" + (f" err {e['errors']}" if e["errors"] else "")
            for k, e in v["endpoints"].items() if k not in ("wait",)))
    if "fanout" in res:
        lines.append("fan-out: " + json.dumps(res["fanout"]))
    if "burst" in res:
        lines.append("burst: " + json.dumps(res["burst"]))
    for p, r in (res.get("reads") or {}).items():
        lines.append(f"read {p}: median {r['median']} s {r['codes']}")
    return "\n".join(lines)


def limit_hit(tl, now_bucket):
    """True when the last 30 s show p95 > 5 s for the job fetch or the long-poll's lateness, or > 1 % errors."""
    hist, n, err = defaultdict(lambda: defaultdict(int)), 0, 0
    for t in (now_bucket - 10, now_bucket - 20, now_bucket - 30):
        for k, v in tl.get(t, {}).items():
            n += v["n"]; err += v["err"]
            for b, c in v["hist"].items():
                hist[k][int(b)] += c
    reasons = []
    for k in ("jobs_pending", "wait_overrun", "live_data"):
        if sum(hist[k].values()) >= 5 and percentile(hist[k], .95) > 5000:
            reasons.append(f"{k} p95 {percentile(hist[k], .95) / 1000:.1f} s")
    if n >= 100 and err / n > 0.01:
        reasons.append(f"errors {err / n:.1%}")
    return reasons


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--api", default=os.environ.get("API_URL", "http://backend:8080"))
    p.add_argument("--agents", type=int, default=500)
    p.add_argument("--ramp", type=float, default=60, help="start-up spread in seconds")
    p.add_argument("--duration", type=float, default=600, help="run length in seconds (from the start of the ramp)")
    p.add_argument("--compress", type=float, default=1, help="divides the inventory, policy and update-check intervals")
    p.add_argument("--procs", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)))
    p.add_argument("--software", type=int, default=300, help="software entries per inventory")
    p.add_argument("--updates", type=int, default=20, help="pending Linux updates per inventory")
    p.add_argument("--only", choices=("linux", "windows"), help="only this kind of agent (default: 40 %% Windows)")
    p.add_argument("--fanout-at", type=float, default=0, help="seconds into the run: create one job for all agents")
    p.add_argument("--burst-at", type=float, default=0, help="seconds into the run: every agent pushes its inventory")
    p.add_argument("--burst-window", type=float, default=60)
    p.add_argument("--reads-at", type=float, default=0, help="seconds into the run: time some UI reads")
    p.add_argument("--stop-on-limit", action="store_true",
                   help="end the run when the limit criteria hold for 30 s (checked after the ramp, before the burst)")
    p.add_argument("--register-concurrency", type=int, default=0,
                   help="setup: at most this many first pushes (new nodes) at a time; the steady state is measured after")
    p.add_argument("--dry-run", action="store_true", help="5 agents, every call once, all must answer 2xx")
    p.add_argument("--out", default="sim-out")
    args = p.parse_args()
    if not os.environ.get("AGENT_KEY"):
        sys.exit("AGENT_KEY (the stack's agent key) is not set")
    if args.dry_run:
        args.agents, args.ramp, args.procs, args.compress = 5, 1, 1, 400
        args.duration = max(args.duration if args.duration != 600 else 0, 70)
        args.fanout_at = args.fanout_at or 20
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time() + 2
    args.t0 = t0
    agents = plan(args)
    q = mp.Queue()
    stop_flag = mp.Value("i", 0)
    procs = []
    for w in range(args.procs):
        mine = [ag for ag in agents if ag["i"] % args.procs == w]
        pr = mp.Process(target=worker_main, args=(args, w, t0, mine, q, stop_flag), daemon=True)
        pr.start()
        procs.append(pr)
    admin, reads = {}, {}

    async def admin_side():
        tasks = []
        if args.fanout_at:
            tasks.append(admin_fanout(args, t0, admin))
        if args.reads_at:
            tasks.append(admin_reads(args, t0, reads))
        if tasks:
            for r in await asyncio.gather(*tasks, return_exceptions=True):
                if isinstance(r, Exception):
                    print("admin side failed:", repr(r), flush=True)

    th = threading.Thread(target=lambda: asyncio.run(admin_side()), daemon=True)
    th.start()
    dumps = []
    deadline = t0 + args.duration + 120
    while len(dumps) < args.procs and time.time() < deadline:
        try:
            dumps.append(q.get(timeout=5))
        except Exception:
            pass
    stop_flag.value = 1
    for pr in procs:
        pr.join(timeout=10)
    th.join(timeout=1)
    ep, tl, events, counters = merge(dumps)
    wall = min(time.time(), t0 + args.duration) - t0
    if events.get("limit"):
        wall = min(wall, min(float(x.split("s:")[0]) for x in events["limit"]))
    res = summarize(args, ep, tl, events, counters, admin, reads, wall)
    res["stopped_early"] = events.get("limit") or None
    with open(os.path.join(args.out, "sim.json"), "w") as f:
        json.dump(res, f, indent=1)
    txt = text_summary(res)
    with open(os.path.join(args.out, "sim.txt"), "w") as f:
        f.write(txt + "\n")
    print(txt, flush=True)
    if args.dry_run:
        bad = {k: v["errors"] for k, v in res["endpoints"].items() if v["errors"]}
        missing = [k for k in ("inventory_full", "wait", "jobs_pending", "live_data", "job_start", "job_result", "deployments",
                               "remediation_pending", "service_assignments", "terminal_pending", "screen_pending", "shell_pending",
                               "eventlog", "agent_health", "effective_policy") if k not in res["endpoints"]]
        print("DRY RUN:", "OK" if not bad and not missing else f"errors {bad} missing {missing}")
        sys.exit(0 if not bad and not missing else 1)


if __name__ == "__main__":
    main()
