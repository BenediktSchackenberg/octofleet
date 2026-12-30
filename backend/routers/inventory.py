import ipaddress
import json
import logging
import re
from datetime import date, datetime, timezone
from typing import Any, Dict

import asyncpg
from fastapi import APIRouter, Depends, Request

import agent_capabilities
import agent_installation
import au_options
import cluster_guard
import cluster_inventory
import hotfix_dates
import kb_titles
import linux_rules
import linux_updates
import mitigations
import msrc
import msrc_products
import node_ref
import security_hardening
import vulnerability_cache
import windows_error_codes
import wu_policy_catalog
from alerting import update_node_health
from app.db.nodes import os_build_from, update_dynamic_device_groupships, upsert_node
from auth import require_permission, require_user_permission
from cpu_inventory import normalize_cpu
from dependencies import get_db, not_found, parse_datetime, sanitize_for_postgres
from disk_inventory import distinct_volumes
from disk_inventory import physical_disks as real_disks
from json_columns import decode_json
from routers.patches import (
    linux_reboot_behavior,
    linux_updates_for_list,
    record_installed_from_history,
    record_scan,
    scan_info,
)
from secure_boot import secure_boot_issues
from virtualization import normalize_virtualization

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/inventory",
    tags=["inventory"],
)

# Read-only endpoints require auth
_auth = [Depends(require_user_permission("inventory:read"))]

@router.get("/hardware/fleet", dependencies=_auth)
async def get_hardware_fleet(db: asyncpg.Pool = Depends(get_db)):
    """Get aggregated hardware stats across all nodes"""
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT n.node_id, n.hostname, h.cpu, h.ram, h.disks, h.updated_at
            FROM nodes n
            JOIN hardware_current h ON n.id = h.node_id
        """)
        
        cpu_types = {}
        ram_distribution = {"8GB": 0, "16GB": 0, "32GB": 0, "64GB+": 0}
        total_storage_tb = 0
        total_free_storage_tb = 0
        disk_health = {"healthy": 0, "warning": 0, "critical": 0}
        physical_disk_health = {"healthy": 0, "warning": 0, "unhealthy": 0, "unknown": 0}
        disk_types = {"ssd": 0, "hdd": 0, "unknown": 0}
        bus_types = {}
        nodes_with_issues = []
        physical_disks = []
        
        for row in rows:
            # CPU aggregation
            if row['cpu']:
                cpu = json.loads(row['cpu'])
                name = cpu.get('name', 'Unknown')
                cpu_types[name] = cpu_types.get(name, 0) + 1
            
            # RAM aggregation
            if row['ram']:
                ram = json.loads(row['ram'])
                total_gb = ram.get('totalGB', 0)
                if total_gb >= 64:
                    ram_distribution["64GB+"] += 1
                elif total_gb >= 32:
                    ram_distribution["32GB"] += 1
                elif total_gb >= 16:
                    ram_distribution["16GB"] += 1
                else:
                    ram_distribution["8GB"] += 1
            
            # Storage aggregation
            if row['disks']:
                disks = json.loads(row['disks'])
                volumes = []
                physical = []
                if isinstance(disks, dict):
                    volumes = disks.get('volumes', [])
                    physical = disks.get('physical', [])
                elif isinstance(disks, list):
                    volumes = disks
                
                for pdisk in real_disks({"physical": physical}):
                    if not isinstance(pdisk, dict): continue
                    health = (pdisk.get('healthStatus') or 'unknown').lower()
                    if health == 'healthy': physical_disk_health['healthy'] += 1
                    elif health == 'warning':
                        physical_disk_health['warning'] += 1
                        nodes_with_issues.append({"nodeId": row['node_id'], "hostname": row['hostname'], "issue": f"Disk {pdisk.get('model', '?')} health warning", "severity": "warning"})
                    elif health == 'unhealthy':
                        physical_disk_health['unhealthy'] += 1
                        nodes_with_issues.append({"nodeId": row['node_id'], "hostname": row['hostname'], "issue": f"Disk {pdisk.get('model', '?')} UNHEALTHY!", "severity": "critical"})
                    else: physical_disk_health['unknown'] += 1
                    
                    is_ssd = pdisk.get('isSsd')
                    if is_ssd is True: disk_types['ssd'] += 1
                    elif is_ssd is False: disk_types['hdd'] += 1
                    else: disk_types['unknown'] += 1
                    
                    bus = pdisk.get('busType', 'Unknown')
                    bus_types[bus] = bus_types.get(bus, 0) + 1
                    
                    physical_disks.append({
                        "nodeId": row['node_id'], "hostname": row['hostname'], "model": pdisk.get('model'),
                        "sizeGB": pdisk.get('sizeGB', 0), "busType": bus, "isSsd": is_ssd,
                        "healthStatus": pdisk.get('healthStatus', 'Unknown'), "temperature": pdisk.get('temperature'), "wearLevel": pdisk.get('wearLevel')
                    })
                
                for vol in distinct_volumes(volumes):
                    size_gb = vol.get('sizeGB', 0)
                    free_gb = vol.get('freeGB', 0)
                    total_storage_tb += size_gb / 1024
                    total_free_storage_tb += free_gb / 1024
                    
                    used_percent = vol.get('usedPercent', 0)
                    if used_percent > 95:
                        disk_health["critical"] += 1
                        nodes_with_issues.append({"nodeId": row['node_id'], "hostname": row['hostname'], "issue": f"Disk {vol.get('driveLetter', '?')} at {used_percent:.0f}% full", "severity": "critical"})
                    elif used_percent > 85:
                        disk_health["warning"] += 1
                        nodes_with_issues.append({"nodeId": row['node_id'], "hostname": row['hostname'], "issue": f"Disk {vol.get('driveLetter', '?')} at {used_percent:.0f}% full", "severity": "warning"})
                    else: disk_health["healthy"] += 1
        
        top_cpus = sorted(cpu_types.items(), key=lambda x: x[1], reverse=True)[:10]
        top_bus_types = sorted(bus_types.items(), key=lambda x: x[1], reverse=True)
        physical_disks.sort(key=lambda d: (0 if d['healthStatus'] == 'Unhealthy' else 1 if d['healthStatus'] == 'Warning' else 2, d['hostname']))
        
        return {
            "nodeCount": len(rows),
            "cpuTypes": [{"name": name, "count": count} for name, count in top_cpus],
            "ramDistribution": ram_distribution,
            "storage": {
                "totalTB": round(total_storage_tb, 2), "freeTB": round(total_free_storage_tb, 2),
                "usedTB": round(total_storage_tb - total_free_storage_tb, 2),
                "usedPercent": round((total_storage_tb - total_free_storage_tb) / total_storage_tb * 100, 1) if total_storage_tb > 0 else 0
            },
            "diskHealth": disk_health, "physicalDiskHealth": physical_disk_health, "diskTypes": disk_types,
            "busTypes": [{"name": name, "count": count} for name, count in top_bus_types],
            "physicalDisks": physical_disks[:50], "issues": nodes_with_issues[:20]
        }

@router.get("/hardware/{node_id}", dependencies=_auth)
async def get_hardware(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get hardware data for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        # with the node's disks in its failover cluster's storage pool (S2D), which Win32_DiskDrive does not list
        row = await conn.fetchrow(
            "SELECT h.cpu, h.ram, h.disks, h.mainboard, h.bios, h.gpu, h.nics, h.virtualization, h.updated_at, "
            f"{cluster_inventory.POOL_DISKS_SQL.format(node='h.node_id')} AS pool_disks "
            "FROM hardware_current h WHERE h.node_id = $1", node['id'])
        if not row: return {"data": None}
        return {"data": {
            "cpu": normalize_cpu(row['cpu']) if row['cpu'] else {},
            "ram": json.loads(row['ram']) if row['ram'] else {},
            "disks": json.loads(row['disks']) if row['disks'] else {},
            "mainboard": json.loads(row['mainboard']) if row['mainboard'] else {},
            "bios": json.loads(row['bios']) if row['bios'] else {},
            "gpu": json.loads(row['gpu']) if row['gpu'] else [],
            "nics": json.loads(row['nics']) if row['nics'] else [],
            "virtualization": normalize_virtualization(row['virtualization']) if row['virtualization'] else None,
            "poolDisks": cluster_inventory.pool_disks(row.get('pool_disks')),
            "updatedAt": row['updated_at'].isoformat() if row['updated_at'] else None
        }}

_INSTALL_DATE = re.compile(r"^(\d{4})-?(\d{2})-?(\d{2})$")


def install_date_from(value: Any) -> date | None:
    """The install date the Windows agent reports (YYYY-MM-DD, or the registry's YYYYMMDD)."""
    match = _INSTALL_DATE.match(str(value or "").strip())
    if not match:
        return None
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError:
        return None


# What the name says decides first: "Notepad++ (32-bit x86)", "Wireshark 4.4.0 x64",
# "Microsoft Visual C++ 2015 Redistributable (x64)".
_NAME_64 = re.compile(r"(?<![a-z0-9])(x64|x86[-_]64|amd64|win64|64[- ]?bit)(?![a-z0-9])", re.I)
_NAME_32 = re.compile(r"(?<![a-z0-9])(x86|win32|32[- ]?bit)(?![a-z0-9])", re.I)


def software_architecture(prog: Dict[str, Any]) -> str | None:
    """'x86' for a 32-bit installation on 64-bit Windows; remediation updates those with
    winget --architecture x86. In this order:
    1. the name: "x64" / "64-bit" is 64-bit, "x86" / "32-bit" is 32-bit;
    2. where it is installed: the install path or the uninstall command under "Program Files (x86)"
       is 32-bit, under "Program Files" 64-bit - a 64-bit program from a 32-bit installer (NSIS,
       e.g. Wireshark x64) has its uninstall entry under WOW6432Node all the same;
    3. the uninstall entry's registry key under WOW6432Node: 32-bit.
    None: 64-bit or unknown (and every Linux package)."""
    name = str(prog.get("name") or "")
    if _NAME_64.search(name):
        return None
    if _NAME_32.search(name):
        return "x86"
    # each with a backslash after it, so a bare "C:\\Program Files (x86)" counts as well
    places = "|".join(str(prog.get(k) or "").strip().strip('"').replace("/", "\\") + "\\"
                      for k in ("installLocation", "installPath", "uninstallString")).lower()
    if "\\program files (x86)\\" in places:
        return "x86"
    if "\\program files\\" in places:
        return None
    if "\\wow6432node\\" in str(prog.get("registryKey") or "").lower():
        return "x86"
    return None


@router.get("/software/{node_id}", dependencies=_auth)
async def get_software(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get software data for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        rows = await conn.fetch("SELECT name, version, publisher, install_date, install_path FROM software_current WHERE node_id = $1 ORDER BY name", node['id'])
        return {"data": {"installedPrograms": [dict(r) | {"installDate": r["install_date"]} for r in rows]}}

@router.get("/hotfixes/{node_id}", dependencies=_auth)
async def get_hotfixes(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get hotfix data for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        # The title of a hotfix (Win32_QuickFixEngineering has only "Update" / "Security Update"): this
        # node's Windows Update history for the same KB, else the name of its servicing package the agent
        # read (servicing stack, enablement package), else any node's history (a KB installed with a
        # cumulative update or offline has no history entry here, but often on another node), else the
        # patch catalog; null when none knows it. Each fallback is one index lookup (idx_update_history_kb,
        # idx_patch_catalog_kb), only for hotfixes without a title on this node. `kind` and `state` (installed,
        # installPending, ... as DISM shows it; null from older agents) from the package.
        hotfix_rows = await conn.fetch("""
            SELECT h.kb_id AS "hotfixId", h.description, h.installed_on AS "installedOn", h.installed_by AS "installedBy",
                   h.kind, h.state,
                   COALESCE(t.title, h.title,
                     (SELECT u.title FROM update_history u
                      WHERE u.kb_id = h.kb_id AND u.title IS NOT NULL AND u.title <> '' LIMIT 1),
                     (SELECT c.title FROM patch_catalog c
                      WHERE c.kb_id = h.kb_id AND c.title IS NOT NULL AND c.title <> '' LIMIT 1)) AS title
            FROM hotfixes_current h
            LEFT JOIN LATERAL (
                SELECT u.title FROM update_history u
                WHERE u.node_id = h.node_id AND u.kb_id = h.kb_id AND u.title IS NOT NULL AND u.title <> ''
                ORDER BY u.installed_on DESC NULLS LAST LIMIT 1) t ON true
            WHERE h.node_id = $1 ORDER BY h.installed_on DESC NULLS LAST, h.kb_id
        """, node['id'])
        # The history has no classification for most entries (drivers come with no category at all):
        # an entry the agent listed as available before carries the catalog's category (driver,
        # feature) by its key ("UPDATE-" and the first 8 characters of its update ID, or its KB). A
        # history entry has no KB when its title has none, while the agent lists such an update by the
        # KB Windows Update gives for it (feature updates like "Windows 11, version 26H2"): then the
        # catalog entry with the same title - only for entries without a key match, so the indexed
        # kb_id lookup stays the rule.
        update_rows = await conn.fetch("""
            SELECT split_part(u.update_id, chr(64), 1) AS "updateId", u.kb_id AS "kbId", u.title, u.description,
                   u.installed_on AS "installedOn", u.operation, u.result_code AS "resultCode",
                   u.hresult, u.hresult_text AS "hresultText",
                   u.support_url AS "supportUrl", u.categories,
                   COALESCE(c.category, t.category) AS category
            FROM update_history u
            LEFT JOIN LATERAL (
                SELECT pc.category FROM patch_catalog pc
                WHERE pc.kb_id = COALESCE(u.kb_id, 'UPDATE-' || left(split_part(u.update_id, chr(64), 1), 8))
                  AND pc.category IN ('driver', 'feature')
                LIMIT 1) c ON true
            LEFT JOIN LATERAL (
                SELECT pc.category FROM patch_catalog pc
                WHERE c.category IS NULL AND u.kb_id IS NULL AND u.title IS NOT NULL AND u.title <> ''
                  AND pc.title = u.title AND pc.category IN ('driver', 'feature')
                LIMIT 1) t ON true
            WHERE u.node_id = $1 ORDER BY u.installed_on DESC
        """, node['id'])
        
        update_history = []
        for row in update_rows:
            entry = dict(row)
            if entry.get('categories'): entry['categories'] = json.loads(entry['categories'])
            update_history.append(entry)
            
        # A hotfix no source names ("Update" only): its month, release and CVEs from Microsoft's Security
        # Update Guide (msrc), where MSRC knows the KB - one statement for all of them
        hotfixes = [dict(r) for r in hotfix_rows]
        facts = await msrc.kb_facts(conn, [h["hotfixId"] for h in hotfixes if not h.get("title")])
        for h in hotfixes:
            if not h.get("title") and h["hotfixId"] in facts:
                h["msrc"] = facts[h["hotfixId"]]
        # The rest: the name looked up at Microsoft (kb_titles.py) - the Update Catalog's row for the node's build and
        # processor architecture, else the catalog's common form or the support article's heading - with its source
        unnamed = [h["hotfixId"] for h in hotfixes if not h.get("title") and "msrc" not in h]
        if unnamed:
            arch_build = await conn.fetchrow("""
                SELECT n.windows_build[1] AS build,
                       CASE jsonb_typeof(hw.cpu) WHEN 'array' THEN hw.cpu->0->>'architecture' ELSE hw.cpu->>'architecture' END AS arch
                FROM nodes n LEFT JOIN hardware_current hw ON hw.node_id = n.id WHERE n.id = $1""", node['id'])
            looked_up = await kb_titles.titles_for(conn, unnamed, arch_build["build"] if arch_build else None,
                                                   kb_titles.node_arch(arch_build["arch"]) if arch_build else None)
            for h in hotfixes:
                if h["hotfixId"] in looked_up and not h.get("title") and "msrc" not in h:
                    h["title"] = looked_up[h["hotfixId"]]["title"]
                    h["titleSource"] = looked_up[h["hotfixId"]]["source"]
        # Updates of products with their own setup (SQL Server, Exchange, Visual Studio): not Windows packages, so
        # neither Win32_QuickFixEngineering nor DISM lists them - their installed program does ("Hotfix 3525 for SQL
        # Server 2017 (KB5084818) (64-bit)", with its version). Update names only (not "Report Viewer ... (KB...)"),
        # each KB once, without the KBs Windows lists already; newest first.
        product_rows = await conn.fetch("""
            SELECT DISTINCT ON (kb) kb, name, version, install_date FROM (
                SELECT upper(substring(s.name from '\\((KB[0-9]{6,8})\\)')) AS kb, s.name, s.version, s.install_date
                FROM software_current s
                WHERE s.node_id = $1 AND s.name ~* $2) p
            WHERE NOT EXISTS (SELECT 1 FROM hotfixes_current h WHERE h.node_id = $1 AND upper(h.kb_id) = p.kb)
            ORDER BY kb, install_date DESC NULLS LAST
        """, node['id'], PRODUCT_UPDATE_NAME)
        product_updates = sorted(({"kbId": r["kb"], "title": r["name"], "version": r["version"],
                                   "installedOn": r["install_date"].isoformat() if r["install_date"] else None}
                                  for r in product_rows), key=lambda u: (u["installedOn"] or "", u["version"] or ""), reverse=True)
        return {"data": {"hotfixes": hotfixes, "updateHistory": update_history, "productUpdates": product_updates,
                         "hotfixCount": len(hotfix_rows), "updateHistoryCount": len(update_history)}}

@router.get("/system/{node_id}", dependencies=_auth)
async def get_system(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get system data for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id, os_name, os_version, os_build FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        row = await conn.fetchrow("SELECT users, services, startup_items, scheduled_tasks, computer_name, domain, workgroup, domain_role, is_domain_joined, uptime_hours, uptime_formatted, last_boot_time, agent_installation, cluster, updated_at FROM system_current WHERE node_id = $1", node['id'])
        installation = row['agent_installation'] if row else None
        if isinstance(installation, str):
            installation = json.loads(installation)
        return {"data": {
            "osName": node['os_name'], "osVersion": node['os_version'], "osBuild": node['os_build'],
            "computerName": row['computer_name'] if row else None, "domain": row['domain'] if row else None,
            "workgroup": row['workgroup'] if row else None, "domainRole": row['domain_role'] if row else None,
            "isDomainJoined": row['is_domain_joined'] if row else None, "uptimeHours": row['uptime_hours'] if row else None,
            "uptimeFormatted": row['uptime_formatted'] if row else None, "lastBootTime": row['last_boot_time'].isoformat() if row and row['last_boot_time'] else None,
            # when the server stored the report (with offset): the page counts the uptime on from it
            "reportedAt": row['updated_at'].isoformat() if row and row['updated_at'] else None,
            "users": json.loads(row['users']) if row and row['users'] else [], "services": json.loads(row['services']) if row and row['services'] else [],
            "startupItems": json.loads(row['startup_items']) if row and row['startup_items'] else [], "scheduledTasks": json.loads(row['scheduled_tasks']) if row and row['scheduled_tasks'] else [],
            "agentInstallation": installation,
            # a failover cluster node (or one whose cluster state is unknown): Octofleet does not restart it; null otherwise
            "cluster": cluster_guard.view(row['cluster']) if row else None,
        }}

@router.get("/security/{node_id}", dependencies=_auth)
async def get_security(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get security data for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        row = await conn.fetchrow("""
            SELECT antivirus, defender, firewall, tpm, uac, bitlocker, secure_boot, local_admins, linux,
                   app_control, applocker, vbs, audit, secure_boot_certs, laps, updated_at
            FROM security_current WHERE node_id = $1
        """, node['id'])
        if not row: return {"data": None}

        def section(column):
            return json.loads(row[column]) if row[column] else None

        antivirus = section("antivirus") or {}
        return {"data": {
            "defender": section("defender"), "antivirusProducts": antivirus.get("products") or [],
            "firewall": section("firewall"), "tpm": section("tpm"), "uac": section("uac"),
            "bitlocker": section("bitlocker"), "secureBoot": row["secure_boot"], "localAdmins": section("local_admins"),
            "linux": section("linux"),
            "appControl": section("app_control"), "appLocker": section("applocker"), "vbs": section("vbs"),
            "audit": section("audit"),
            "laps": section("laps"),
            "secureBootCertificates": section("secure_boot_certs"),
            "secureBootIssues": secure_boot_issues(row["secure_boot"], section("secure_boot_certs")),
            "updatedAt": row["updated_at"].isoformat() if row["updated_at"] else None,
        }}

@router.get("/update-client/{node_id}", dependencies=_auth)
async def get_update_client(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """How the node's Windows Update client is configured (the Updates tab's *Update client* section): where it
    searches, warnings, every policy value with its Group Policy / CSP name, meaning and origin, the state.
    `available: false` with `requiredAgent` when the agent does not report it yet (wu_policy_catalog)."""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id, os_name, os_build FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        stored = await conn.fetchval("SELECT update_client FROM security_current WHERE node_id = $1", node["id"])
        # the policies the agent's last update search applied (drivers excluded, online blocked)
        scan = await conn.fetchrow("SELECT policy, scanned_at FROM node_patch_scans WHERE node_id = $1", node["id"])
    data = wu_policy_catalog.translate(json.loads(stored) if stored else None, node["os_name"], node["os_build"])
    policy = decode_json(scan["policy"]) if scan and scan["policy"] else None
    # only when an agent reported the client policies: the view stays as it was otherwise
    if isinstance(policy, dict) and "drivers_excluded" in policy:
        data["searchPolicy"] = {**policy, "scannedAt": scan["scanned_at"].isoformat()}
    return {"data": data}

@router.get("/network/{node_id}", dependencies=_auth)
async def get_network(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get network data for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        row = await conn.fetchrow("SELECT adapters, connections, listening_ports, updated_at FROM network_current WHERE node_id = $1", node['id'])
        if not row: return {"data": None}
        return {"data": {
            "adapters": json.loads(row['adapters']) if row['adapters'] else [], "connections": json.loads(row['connections']) if row['connections'] else [],
            "listeningPorts": json.loads(row['listening_ports']) if row['listening_ports'] else []
        }}

@router.get("/linux/{node_id}", dependencies=_auth)
async def get_linux_data(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get Linux-specific data for a node (UUID, agent ID or hostname). Each pending update carries
    its reboot estimate and `first_seen_at`: when the node first reported that version (null when
    unknown - stored before Octofleet recorded it, or not stored as a row: an agent without a release)."""
    async with db.acquire() as conn:
        node = await node_ref.find_node(conn, node_id)
        if not node: raise not_found("Node", node_id)
        row = await conn.fetchrow("SELECT performance, services, updates, disk_health, updated_at FROM linux_data_current WHERE node_id = $1", str(node['id']))
        if not row: return {"data": None}
        updates = json.loads(row['updates']) if row['updates'] else None
        if isinstance(updates, dict) and isinstance(updates.get("updates"), list):
            # one indexed read for the whole list (the node's rows by primary key)
            first_seen = await linux_updates.first_seen(conn, node["id"])
            for update in updates["updates"]:
                if isinstance(update, dict):
                    # its reboot estimate (the same one the fleet view uses)
                    update["reboot_behavior"] = linux_reboot_behavior(str(update.get("name") or ""))
                    name, version = update.get("name"), update.get("newVersion")
                    seen = first_seen.get((name, version)) if isinstance(name, str) and isinstance(version, str) else None
                    update["first_seen_at"] = seen.isoformat() if seen else None
        return {"data": {
            "performance": json.loads(row['performance']) if row['performance'] else None, "services": json.loads(row['services']) if row['services'] else None,
            "updates": updates, "diskHealth": json.loads(row['disk_health']) if row['disk_health'] else None,
            "updatedAt": row['updated_at'].isoformat() if row['updated_at'] else None
        }}

@router.get("/browser/{node_id}", dependencies=_auth)
async def get_browser_inventory(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get browser inventory for a node"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node: raise not_found("Node", node_id)
        rows = await conn.fetch("""
            SELECT browser, profile, username, history_count, bookmark_count, cookies_count, logins_count, extensions
            FROM browser_current WHERE node_id = $1 ORDER BY username, browser, profile
        """, node['id'])
        users: Dict[str, Any] = {}
        for row in rows:
            browser = users.setdefault(row["username"] or "unknown", {}).setdefault(
                row["browser"], {"profiles": [], "extensionCount": 0})
            extensions = json.loads(row["extensions"]) if row["extensions"] else []
            browser["profiles"].append({
                "name": row["profile"], "historyCount": row["history_count"], "bookmarkCount": row["bookmark_count"],
                "cookiesCount": row["cookies_count"], "loginsCount": row["logins_count"], "extensions": extensions,
            })
            browser["extensionCount"] += len(extensions)
        cookie_rows = await conn.fetch("""
            SELECT username, browser, profile, domain, COUNT(*) AS count FROM browser_cookies WHERE node_id = $1
            GROUP BY username, browser, profile, domain ORDER BY username, browser, profile, count DESC
        """, node['id'])
        cookies: Dict[str, list] = {}
        for row in cookie_rows:
            cookies.setdefault(row["username"], []).append(
                {"browser": row["browser"], "profile": row["profile"], "domain": row["domain"], "count": row["count"]})
        return {"data": {"users": users, "cookies": cookies}}

@router.post("/hardware", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_hardware(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit hardware inventory"""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    hostname = data.get("hostname", "unknown")
    node_id_str = data.get("nodeId", hostname)
    uuid = await upsert_node(db, node_id_str, hostname)
    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO hardware_current (node_id, cpu, ram, disks, mainboard, bios, gpu, nics, virtualization, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW())
            ON CONFLICT (node_id) DO UPDATE SET
                cpu = $2, ram = $3, disks = $4, mainboard = $5, bios = $6, gpu = $7, nics = $8, virtualization = $9, updated_at = NOW()
        """, uuid, json.dumps(normalize_cpu(data.get("cpu", {}))), json.dumps(data.get("ram") or data.get("memory", {})), json.dumps(data.get("disks", {})), json.dumps(data.get("mainboard", {})), json.dumps(data.get("bios", {})), json.dumps(data.get("gpu") or data.get("gpus", [])), json.dumps(data.get("nics") or data.get("networkAdapters", [])), json.dumps(normalize_virtualization(data.get("virtualization"))) if data.get("virtualization") else None)
    return {"status": "ok", "node_id": str(uuid), "type": "hardware"}

@router.post("/software", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_software(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit software inventory"""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    hostname = data.get("hostname", "unknown")
    node_id_str = data.get("nodeId", hostname)
    programs = data.get("programs", [])
    uuid = await upsert_node(db, node_id_str, hostname)
    async with db.acquire() as conn, conn.transaction():
        # Replaced in one transaction (readers never see a half-written list); if the packages
        # changed, the node (and nodes whose findings depend on its packages) are marked for the
        # vulnerability cache.
        before = await vulnerability_cache.software_state(conn, uuid)
        await conn.execute("DELETE FROM software_current WHERE node_id = $1", uuid)
        # One executemany (one pipelined round of messages) instead of one awaited statement per
        # program: a push carries hundreds of them, and each round trip cost the event loop and the DB
        await conn.executemany("""
            INSERT INTO software_current (node_id, name, version, publisher, source_package, source_version, install_date, install_path, architecture, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW())
        """, [(uuid, prog.get("name", "Unknown")[:500], prog.get("version", "")[:100] if prog.get("version") else None, prog.get("publisher", "")[:255] if prog.get("publisher") else None, (prog.get("sourcePackage") or None), (prog.get("sourceVersion") or None), install_date_from(prog.get("installDate")), prog.get("installLocation"), software_architecture(prog))
              for prog in programs])
        await vulnerability_cache.mark_software_change(conn, uuid, before, await vulnerability_cache.software_state(conn, uuid))
        # patch levels the program list does not show (.NET Framework, SharePoint; agents that report them): the
        # node's Microsoft findings depend on them
        if isinstance(data.get("components"), list) and await msrc_products.store_components(conn, uuid, data["components"]):
            await vulnerability_cache.mark_nodes(conn, [uuid])
        # Exchange servers (agents that report it): the facts mitigation checks read (mitigations.py)
        if "exchange" in data and await mitigations.store_exchange(conn, uuid, data["exchange"]):
            await vulnerability_cache.mark_nodes(conn, [uuid])
    return {"status": "ok", "node_id": str(uuid), "type": "software", "count": len(programs)}

# Kinds of an installed KB the Windows agent reads from its servicing package
HOTFIX_KINDS = ("servicingStack", "enablement", "cumulative", "dotnet")
# Servicing states of an installed KB's package, as DISM shows them: installPending/uninstallPending wait for the restart
HOTFIX_STATES = ("installed", "installPending", "partiallyInstalled", "uninstallPending", "permanent")
# An installed program that is an update of a product with its own setup: its name says so and names the KB
PRODUCT_UPDATE_NAME = r"^(hotfix|gdr|service pack|cumulative update|security update|update rollup|update)\y.*\(KB[0-9]{6,8}\)"

@router.post("/hotfixes", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_hotfixes(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit hotfix inventory"""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    hostname = data.get("hostname", "unknown")
    node_id_str = data.get("nodeId", hostname)
    hotfixes = data.get("hotfixes", [])
    update_history = data.get("updateHistory", [])
    uuid = await upsert_node(db, node_id_str, hostname)
    async with db.acquire() as conn:
        await conn.execute("DELETE FROM hotfixes_current WHERE node_id = $1", uuid)
        for hf in hotfixes:
            if isinstance(hf, dict):
                kb_id = hf.get("kbId") or hf.get("hotfixId") or ""
                if not kb_id: continue
                # title/kind: from the KB's servicing package (agent 0.9.52+), e.g. "Servicing Stack 10.0.26100.9971"
                title = hf.get("title") if isinstance(hf.get("title"), str) and hf.get("title").strip() else None
                kind = hf.get("kind") if hf.get("kind") in HOTFIX_KINDS else None
                state = hf.get("state") if hf.get("state") in HOTFIX_STATES else None
                await conn.execute("INSERT INTO hotfixes_current (node_id, kb_id, description, installed_on, installed_by, title, kind, state, updated_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW()) ON CONFLICT (node_id, kb_id) DO UPDATE SET description = EXCLUDED.description, installed_on = EXCLUDED.installed_on, installed_by = EXCLUDED.installed_by, title = EXCLUDED.title, kind = EXCLUDED.kind, state = EXCLUDED.state, updated_at = NOW()", uuid, kb_id, hf.get("description"), hotfix_dates.installed_on(hf.get("installedOn")), hf.get("installedBy"), title[:300] if title else None, kind, state)
            elif isinstance(hf, str) and hf:
                await conn.execute("INSERT INTO hotfixes_current (node_id, kb_id, description, installed_on, installed_by, updated_at) VALUES ($1, $2, $3, $4, $5, NOW()) ON CONFLICT (node_id, kb_id) DO UPDATE SET updated_at = NOW()", uuid, hf, None, None, None)
        # a KB without a package title the name lookup has not seen yet wakes it (in memory, no query; kb_titles.py)
        kb_titles.notice_untitled([hf.get("kbId") or hf.get("hotfixId") for hf in hotfixes
                                   if isinstance(hf, dict) and not (isinstance(hf.get("title"), str) and hf["title"].strip())]
                                  + [hf for hf in hotfixes if isinstance(hf, str)])
        # .NET Framework findings (MSRC) depend on the installed .NET updates: the node's newest one per
        # .NET product, and the node's findings when that changed
        if await msrc_products.refresh_node_dotnet(conn, uuid):
            await vulnerability_cache.mark_nodes(conn, [uuid])
        await conn.execute("DELETE FROM update_history WHERE node_id = $1", uuid)
        for upd in update_history:
            update_id = upd.get("updateId") or upd.get("title", "")[:100]
            if not update_id: continue
            # One row per update and result, the newest of each: an update installed again (e.g. a cumulative
            # update after its servicing stack) has the same update ID - keyed by the ID alone, the older failed
            # attempt overwrote the success. Repeated successes (Store apps update almost daily) stay one row.
            if upd.get("resultCode"):
                update_id = f"{update_id}@{upd.get('resultCode')}"
            # Windows' code of the entry ("0x8024000B"; none for 0) and its message in the node's language
            hresult = windows_error_codes.hex_code(upd.get("hresult"))
            hresult_text = upd.get("hresultText").strip()[:300] if hresult and isinstance(upd.get("hresultText"), str) and upd.get("hresultText").strip() else None
            await conn.execute("INSERT INTO update_history (node_id, update_id, kb_id, title, description, installed_on, operation, result_code, support_url, categories, hresult, hresult_text, updated_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, NOW()) ON CONFLICT (node_id, update_id) DO UPDATE SET kb_id = EXCLUDED.kb_id, title = EXCLUDED.title, description = EXCLUDED.description, installed_on = EXCLUDED.installed_on, operation = EXCLUDED.operation, result_code = EXCLUDED.result_code, support_url = EXCLUDED.support_url, categories = EXCLUDED.categories, hresult = EXCLUDED.hresult, hresult_text = EXCLUDED.hresult_text, updated_at = NOW() WHERE update_history.installed_on IS NULL OR EXCLUDED.installed_on > update_history.installed_on", uuid, update_id, upd.get("kbId"), upd.get("title", "Unknown Update")[:500], upd.get("description"), parse_datetime(upd.get("installedOn")), upd.get("operation"), upd.get("resultCode"), upd.get("supportUrl"), json.dumps(upd.get("categories", [])), hresult, hresult_text)
        if update_history:
            # catalog entries the history shows installed (the search after an installation comes first)
            await record_installed_from_history(conn, str(uuid))
    return {"status": "ok", "node_id": str(uuid), "type": "hotfixes", "hotfixCount": len(hotfixes), "updateHistoryCount": len(update_history)}

def last_boot_from(value) -> datetime | None:
    """os.lastBootTime for system_current.last_boot_time (timestamp without time zone): the Windows
    agent sends the node's local time without offset, the Linux agent UTC without offset; a value
    with an offset is stored in UTC (asyncpg rejects an aware datetime for this column, which failed
    the whole system section). None when missing or not a date."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


@router.post("/system", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_system(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit system inventory"""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    hostname = data.get("hostname", "unknown")
    node_id_str = data.get("nodeId", hostname)
    os_info = data.get("os", {})
    os_build = os_build_from(os_info)
    uuid = await upsert_node(db, node_id_str, hostname, os_name=os_info.get("name"), os_version=os_info.get("version"), os_build=os_build)
    last_boot_time = last_boot_from(os_info.get("lastBootTime"))
    installation = agent_installation.normalize(data.get("agentInstallation"))
    # failover cluster membership (cluster_guard): the agent's report, else ClusSvc running in the services list; a
    # report with neither (a partial one) keeps what was stored - a cluster node never loses the guard by a gap
    cluster_known = "cluster" in data or "services" in data
    cluster = cluster_guard.from_inventory(data.get("cluster"), data.get("services"))
    async with db.acquire() as conn:
        # the cluster's inventory (cluster_inventory: nodes, roles, CSVs, S2D health; read-only), stored per cluster; the
        # node's cluster line links to it. A problem there never fails the system inventory.
        if cluster and cluster.get("source") == "agent":
            try:
                async with conn.transaction():
                    cluster_id = await cluster_inventory.store(conn, str(uuid), hostname, data.get("cluster"))
                if cluster_id:
                    cluster["clusterId"] = cluster_id
            except (asyncpg.PostgresError, ValueError, TypeError) as exc:
                logger.warning("Failover cluster inventory of %s not stored: %s", hostname, exc)
        agent_version = os_info.get("agentVersion")
        # agent_installation: kept as it is when a report has none (an older agent, a partial report)
        await conn.execute("""
            INSERT INTO system_current (node_id, users, services, startup_items, scheduled_tasks, os_name, os_version, os_build, computer_name, domain, workgroup, domain_role, is_domain_joined, uptime_hours, uptime_formatted, last_boot_time, agent_version, agent_installation, cluster, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18::jsonb, $19::jsonb, NOW())
            ON CONFLICT (node_id) DO UPDATE SET users = $2, services = $3, startup_items = $4, scheduled_tasks = $5, os_name = $6, os_version = $7, os_build = $8, computer_name = $9, domain = $10, workgroup = $11, domain_role = $12, is_domain_joined = $13, uptime_hours = $14, uptime_formatted = $15, last_boot_time = $16, agent_version = $17, agent_installation = COALESCE($18::jsonb, system_current.agent_installation),
                cluster = CASE WHEN $20 THEN $19::jsonb ELSE system_current.cluster END, updated_at = NOW()
        """, uuid, json.dumps(data.get("users", [])), json.dumps(data.get("services", [])), json.dumps(data.get("startupItems", [])), json.dumps(data.get("scheduledTasks", [])), os_info.get("name"), os_info.get("version"), os_build, os_info.get("computerName"), os_info.get("domain"), os_info.get("workgroup"), os_info.get("domainRole"), os_info.get("isDomainJoined"), os_info.get("uptimeHours"), os_info.get("uptimeFormatted"), last_boot_time, agent_version, json.dumps(installation) if installation else None,
            json.dumps(cluster) if cluster else None, cluster_known)
        # mitigation checks on Windows services (e.g. a service disabled): evaluated again with the new list
        if data.get("services") and await mitigations.service_checks_exist(conn):
            await mitigations.apply(conn, [uuid])
        if agent_version:
            # what the agent can do comes with its version: a report without the list (an older agent) clears it
            await conn.execute("UPDATE nodes SET agent_version = $1, agent_capabilities = $3 WHERE id = $2",
                               agent_version, uuid, agent_capabilities.normalize(os_info.get("agentCapabilities")))
    await update_dynamic_device_groupships(db, uuid, {"hostname": hostname, "os_name": os_info.get("name", ""), "os_version": os_info.get("version", ""), "os_build": os_build or "", "agent_version": agent_version or "", "domain": os_info.get("domain", ""), "is_domain_joined": os_info.get("isDomainJoined", False)})
    return {"status": "ok", "node_id": str(uuid), "type": "system"}

def _dict(value):
    return value if isinstance(value, dict) else {}


# Fields only the Linux agent's security section has (collect_security in linux-agent/agent.sh)
LINUX_SECURITY_KEYS = ("ssh", "sudoUsers", "loginUsers", "mandatoryAccessControl")


HISTORY_KB_INDEX = "idx_update_history_kb"


# The agents' routes find their node by any name it is known by: UPPER(hostname) = UPPER($1) OR
# UPPER(node_id) = UPPER($1) OR id::text = $1 (job, remediation and long-poll routes, live data). Without an
# index per branch PostgreSQL scans all nodes for every agent request - at 10,000 nodes 6-10 ms per long-poll
# under load (tests/perf/README.md). With these three the OR becomes a BitmapOr of index scans.
NODE_LOOKUP_INDEXES = (
    ("idx_nodes_upper_hostname", "nodes (UPPER(hostname))"),
    ("idx_nodes_upper_node_id", "nodes (UPPER(node_id))"),
    ("idx_nodes_id_text", "nodes ((id::text))"),
)


async def ensure_indexes(pool: asyncpg.Pool) -> None:
    """Indexes built in the background after startup without blocking the agents' writes (CONCURRENTLY;
    an index left invalid by an interrupted build is dropped and built again). Until then the lookups work,
    only slower: the Updates tab's title lookup by KB over all nodes' history, and the node lookups of the
    agents' routes (NODE_LOOKUP_INDEXES), and the distinct KBs the update name lookup reads (kb_titles.py)."""
    indexes = ((HISTORY_KB_INDEX, "update_history (kb_id) WHERE kb_id IS NOT NULL"), *NODE_LOOKUP_INDEXES,
               kb_titles.HOTFIX_KB_INDEX)
    for name, target in indexes:
        try:
            async with pool.acquire() as conn:
                await conn.execute("SET max_parallel_maintenance_workers = 0")
                valid = await conn.fetchval(
                    "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = $1",
                    name)
                if valid:
                    continue
                if valid is False:
                    await conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
                await conn.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {target}")
        except Exception as exc:  # pragma: no cover - the lookups work without them, only slower
            logging.getLogger(__name__).error("inventory: creating %s failed: %s", name, exc)


async def ensure_schema(pool: asyncpg.Pool) -> None:
    """Columns added after the initial schema (existing installations)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("ALTER TABLE security_current ADD COLUMN IF NOT EXISTS linux jsonb")
            for column in ("app_control", "applocker", "vbs", "audit", "secure_boot_certs", "laps", "update_client"):
                await conn.execute(f"ALTER TABLE security_current ADD COLUMN IF NOT EXISTS {column} jsonb")
            # 'x86' for 32-bit Windows programs (remediation: winget --architecture x86)
            await conn.execute("ALTER TABLE software_current ADD COLUMN IF NOT EXISTS architecture text")
            # how the Windows agent was installed (MSI or script) and what deploys it (agent_installation.py)
            await conn.execute("ALTER TABLE system_current ADD COLUMN IF NOT EXISTS agent_installation jsonb")
            # failover cluster membership: Octofleet never restarts a cluster node (cluster_guard)
            await cluster_guard.ensure_schema(conn)
            # the failover clusters' inventory, per cluster (cluster_inventory)
            await cluster_inventory.ensure_schema(conn)
            # what the Windows agent reports it can do (agent_capabilities.py); NULL: an agent without the list
            await conn.execute("ALTER TABLE nodes ADD COLUMN IF NOT EXISTS agent_capabilities text[]")
            # the name and kind of an installed KB from its servicing package (Windows agent 0.9.52+)
            await conn.execute("ALTER TABLE hotfixes_current ADD COLUMN IF NOT EXISTS title text")
            await conn.execute("ALTER TABLE hotfixes_current ADD COLUMN IF NOT EXISTS kind text")
            # Windows' code of a history entry and its message in the node's language (agents with error texts)
            await conn.execute("ALTER TABLE update_history ADD COLUMN IF NOT EXISTS hresult text")
            await conn.execute("ALTER TABLE update_history ADD COLUMN IF NOT EXISTS hresult_text text")
            # the servicing state of the KB's package, as DISM shows it (HOTFIX_STATES; Windows agent with package states)
            await conn.execute("ALTER TABLE hotfixes_current ADD COLUMN IF NOT EXISTS state text")

            await linux_updates.ensure_schema(conn)
            await linux_rules.ensure_schema(conn)
            # hotfix dates stored with month and day swapped by agents before 0.9.50
            await hotfix_dates.repair(conn)
            browser_pk = await conn.fetchval("""
                SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid = 'browser_current'::regclass AND contype = 'p'
            """)
            if browser_pk and "username" not in browser_pk:
                await conn.execute("UPDATE browser_current SET username = '' WHERE username IS NULL")
                await conn.execute("ALTER TABLE browser_current ALTER COLUMN username SET NOT NULL")
                await conn.execute("ALTER TABLE browser_current DROP CONSTRAINT browser_current_pkey")
                await conn.execute("""
                    ALTER TABLE browser_current ADD CONSTRAINT browser_current_pkey
                    PRIMARY KEY (node_id, browser, profile, username)
                """)


async def store_security(db: asyncpg.Pool, node_id_str: str, hostname: str, sec: Dict[str, Any]):
    """Store the security section of an agent's inventory (Windows: SecurityCollector; Linux: collect_security,
    kept as sent in the `linux` column). App Control (WDAC), AppLocker and VBS are stored normalised
    (security_hardening)."""
    uuid = await upsert_node(db, node_id_str, hostname)
    antivirus, uac, secure_boot = _dict(sec.get("antivirus")), _dict(sec.get("uac")), _dict(sec.get("secureBoot"))
    linux = sec if any(key in sec for key in LINUX_SECURITY_KEYS) else None

    def as_json(value):
        return json.dumps(value) if value is not None else None

    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO security_current (node_id, antivirus, defender, firewall, tpm, uac, uac_enabled, bitlocker,
                                          secure_boot, local_admins, linux, app_control, applocker, vbs, audit,
                                          secure_boot_certs, laps, update_client, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, NOW())
            ON CONFLICT (node_id) DO UPDATE SET
                antivirus = EXCLUDED.antivirus, defender = EXCLUDED.defender, firewall = EXCLUDED.firewall,
                tpm = EXCLUDED.tpm, uac = EXCLUDED.uac, uac_enabled = EXCLUDED.uac_enabled,
                bitlocker = EXCLUDED.bitlocker, secure_boot = EXCLUDED.secure_boot,
                local_admins = EXCLUDED.local_admins, linux = EXCLUDED.linux, app_control = EXCLUDED.app_control,
                applocker = EXCLUDED.applocker, vbs = EXCLUDED.vbs, audit = EXCLUDED.audit,
                secure_boot_certs = EXCLUDED.secure_boot_certs, laps = EXCLUDED.laps,
                update_client = EXCLUDED.update_client, updated_at = NOW()
        """, uuid, as_json(antivirus), as_json(antivirus.get("windowsDefender")), as_json(sec.get("firewall")),
            as_json(sec.get("tpm")), as_json(uac or None), uac.get("enabled") if uac else None,
            as_json(sec.get("bitlocker")), secure_boot.get("enabled") if secure_boot else None,
            as_json(sec.get("localAdmins")), as_json(linux), as_json(security_hardening.app_control(sec)),
            as_json(security_hardening.applocker(sec)), as_json(security_hardening.vbs(sec)),
            as_json(security_hardening.audit(sec)),
            as_json(_dict(secure_boot.get("certificates")) or None) if secure_boot else None,
            as_json(security_hardening.laps(sec)), as_json(update_client := wu_policy_catalog.normalize(sec)))
        await au_options.store(conn, uuid, update_client)
    return uuid


# interfaces of the Linux agent that are not network adapters: loopback and the host ends of container links
_LINUX_SKIP_INTERFACES = ("lo",)
_LINUX_SKIP_PREFIXES = ("veth",)


def linux_network_adapters(net: Dict[str, Any]) -> list:
    """The Linux agent's network section (collect_network: `ip -j addr` interfaces with their link
    speed, the default gateway, the name servers) as adapters in the Windows agent's NetworkCollector format,
    so network_current holds one format. The gateway and DNS servers go to the adapter whose IPv4
    network holds the gateway (the first adapter with an IPv4 address if none does)."""
    gateway = (net.get("defaultGateway") or "").strip()
    dns = [d for d in (net.get("dnsServers") or []) if isinstance(d, str) and d]
    adapters = []
    for iface in net.get("interfaces") or []:
        name = iface.get("name") if isinstance(iface, dict) else None
        if not name or name in _LINUX_SKIP_INTERFACES or name.startswith(_LINUX_SKIP_PREFIXES):
            continue
        addresses = [a for a in iface.get("addresses") or [] if isinstance(a, dict) and a.get("address")]
        state = str(iface.get("state") or "").upper()
        adapters.append({
            "name": name,
            "status": {"UP": "Up", "DOWN": "Down", "LOWERLAYERDOWN": "Down"}.get(state, state.title() or None),
            "macAddress": iface.get("mac"),
            "mtu": iface.get("mtu"),
            "speedMbps": iface["speedMbps"] if isinstance(iface.get("speedMbps"), int) and iface["speedMbps"] > 0 else None,
            "ipv4Addresses": [{"address": a["address"], "prefixLength": a.get("prefixlen")}
                              for a in addresses if a.get("family") == "inet"],
            "ipv6Addresses": [a["address"] for a in addresses if a.get("family") == "inet6"],
            "gateways": [],
            "dnsServers": [],
        })
    if gateway or dns:
        target = next((a for a in adapters if _holds(a, gateway)), None) \
            or next((a for a in adapters if a["ipv4Addresses"]), None)
        if target:
            target["gateways"] = [gateway] if gateway else []
            target["dnsServers"] = dns
    return adapters


def _holds(adapter: Dict[str, Any], gateway: str) -> bool:
    """Whether one of the adapter's IPv4 networks holds the gateway."""
    try:
        gw = ipaddress.ip_address(gateway)
    except ValueError:
        return False
    for a in adapter["ipv4Addresses"]:
        try:
            if gw in ipaddress.ip_interface(f"{a['address']}/{a['prefixLength']}").network:
                return True
        except ValueError:
            continue
    return False


async def store_network(db: asyncpg.Pool, node_id_str: str, hostname: str, net: Dict[str, Any]):
    """Store the network section of an agent's inventory: the Windows agent's NetworkCollector format,
    or the Linux agent's interfaces (turned into the same adapter format)."""
    uuid = await upsert_node(db, node_id_str, hostname)
    adapters = net.get("networkInterfaces")
    if adapters is None and "interfaces" in net:
        adapters = linux_network_adapters(net)
    conns = net.get("connections")
    connections = conns.get("connections", []) if isinstance(conns, dict) else (conns or [])
    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO network_current (node_id, adapters, connections, listening_ports, updated_at)
            VALUES ($1, $2, $3, $4, NOW())
            ON CONFLICT (node_id) DO UPDATE SET adapters = EXCLUDED.adapters, connections = EXCLUDED.connections,
                listening_ports = EXCLUDED.listening_ports, updated_at = NOW()
        """, uuid, json.dumps(adapters or []), json.dumps(connections),
            json.dumps(net.get("openPorts") or []))
    return uuid


def _cut(value, length):
    """Text cut to the column length (browser data from agents can be longer, e.g. cookie names)."""
    return None if value is None else str(value)[:length]


def _cookie_expiry(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


async def store_browser(db: asyncpg.Pool, node_id_str: str, hostname: str, browser: Dict[str, Any]):
    """Store the browser section (BrowserCollector: users -> chrome/edge/firefox -> profiles).

    Profiles with their counts and extensions go to browser_current; cookie names and domains (never
    values – the agent does not send them) to browser_cookies, for the cookie and critical-cookie views.
    """
    uuid = await upsert_node(db, node_id_str, hostname)
    profiles, cookies = [], []
    for user in browser.get("users") or []:
        username = user.get("username") or "unknown"
        for key in ("chrome", "edge", "firefox"):
            data = user.get(key)
            if not isinstance(data, dict) or not data.get("installed"):
                continue
            name = key.title()
            for profile in data.get("profiles") or []:
                profile_name = _cut(profile.get("name") or "Default", 255)
                profiles.append((uuid, name, profile_name, _cut(username, 255), profile.get("historyCount"),
                                 profile.get("bookmarksCount"), profile.get("cookiesCount"), profile.get("loginsCount"),
                                 json.dumps(profile.get("extensions") or [])))
                for cookie in profile.get("cookies") or []:
                    if cookie.get("domain") == "ERROR":
                        continue
                    cookies.append((uuid, _cut(username, 255), name, profile_name, _cut(cookie.get("domain", ""), 255),
                                    _cut(cookie.get("name", ""), 255), _cut(cookie.get("path", "/"), 512),
                                    _cookie_expiry(cookie.get("expiresUtc")),
                                    bool(cookie.get("isSecure")), bool(cookie.get("isHttpOnly")), _cut(cookie.get("sameSite"), 20),
                                    bool(cookie.get("isSession")), bool(cookie.get("isExpired"))))
    async with db.acquire() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM browser_current WHERE node_id = $1", uuid)
            await conn.execute("DELETE FROM browser_cookies WHERE node_id = $1", uuid)
            if profiles:
                await conn.executemany("""
                    INSERT INTO browser_current (node_id, browser, profile, username, history_count, bookmark_count,
                                                 cookies_count, logins_count, extensions, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW())
                    ON CONFLICT (node_id, browser, profile, username) DO UPDATE SET
                        history_count = EXCLUDED.history_count, bookmark_count = EXCLUDED.bookmark_count,
                        cookies_count = EXCLUDED.cookies_count, logins_count = EXCLUDED.logins_count,
                        extensions = EXCLUDED.extensions, updated_at = NOW()
                """, profiles)
            if cookies:
                await conn.executemany("""
                    INSERT INTO browser_cookies (node_id, username, browser, profile, domain, name, path, expires_utc,
                                                 is_secure, is_http_only, same_site, is_session, is_expired, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, NOW())
                    ON CONFLICT (node_id, username, browser, profile, domain, name) DO UPDATE SET
                        path = EXCLUDED.path, expires_utc = EXCLUDED.expires_utc, is_secure = EXCLUDED.is_secure,
                        is_http_only = EXCLUDED.is_http_only, same_site = EXCLUDED.same_site,
                        is_session = EXCLUDED.is_session, is_expired = EXCLUDED.is_expired, updated_at = NOW()
                """, cookies)
    return uuid


@router.post("/network", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_network(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit network inventory"""
    data = sanitize_for_postgres(data)
    hostname = data.get("hostname", "unknown")
    uuid = await store_network(db, data.get("nodeId", hostname), hostname, data)
    return {"status": "ok", "node_id": str(uuid), "type": "network"}


@router.post("/browser", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_browser(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit browser inventory"""
    data = sanitize_for_postgres(data)
    hostname = data.get("hostname", "unknown")
    uuid = await store_browser(db, data.get("nodeId", hostname), hostname, data)
    return {"status": "ok", "node_id": str(uuid), "type": "browser"}


@router.post("/security", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_security(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit security inventory"""
    data = sanitize_for_postgres(data)
    hostname = data.get("hostname", "unknown")
    uuid = await store_security(db, data.get("nodeId", hostname), hostname, data)
    return {"status": "ok", "node_id": str(uuid), "type": "security"}


@router.post("/full", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_full(request: Request, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Submit full inventory (all types at once)"""
    request.state.agent_node = data.get("nodeId") or data.get("hostname")  # for the agent monitor
    data = sanitize_for_postgres(data)
    hostname = data.get("hostname", "unknown")
    results = {"hostname": hostname, "submitted": []}
    hw_data = data.get("hardware", {})
    if hw_data.get("cpu") or hw_data.get("ram"):
        await submit_hardware({"hostname": hostname, "nodeId": data.get("nodeId", hostname), **hw_data}, db)
        results["submitted"].append("hardware")
    sw_obj = data.get("software", {})
    sw_data = sw_obj.get("software", []) if isinstance(sw_obj, dict) else sw_obj
    if sw_data:
        await submit_software({"hostname": hostname, "nodeId": data.get("nodeId", hostname), "programs": sw_data,
                               **{k: sw_obj[k] for k in ("components", "exchange") if isinstance(sw_obj, dict) and k in sw_obj}}, db)
        results["submitted"].append("software")
    hf_obj = data.get("hotfixes", {})
    hf_data = hf_obj.get("hotfixes", []) if isinstance(hf_obj, dict) else hf_obj
    update_history_data = hf_obj.get("updateHistory", []) if isinstance(hf_obj, dict) else []
    if hf_data or update_history_data:
        await submit_hotfixes({"hostname": hostname, "nodeId": data.get("nodeId", hostname), "hotfixes": hf_data, "updateHistory": update_history_data}, db)
        results["submitted"].append("hotfixes")
    sys_data = data.get("system", {})
    if sys_data.get("os") or sys_data.get("services"):
        await submit_system({"hostname": hostname, "nodeId": data.get("nodeId", hostname), **sys_data}, db)
        results["submitted"].append("system")
    # Security, network and browser are stored on their own: a problem in one section must not fail
    # the whole push (the agent would then report nothing at all)
    sections = (
        ("security", store_security, ("antivirus", "firewall", "tpm", "uac", "bitlocker", "localAdmins", "secureBoot", "deviceGuard", "appControl", "appLocker", "laps", "updateClient", *LINUX_SECURITY_KEYS)),
        ("network", store_network, ("networkInterfaces", "connections", "openPorts", "interfaces")),
        ("browser", store_browser, ("users",)),
    )
    for name, store, keys in sections:
        section = data.get(name)
        if not (isinstance(section, dict) and any(k in section for k in keys)):
            continue
        try:
            await store(db, data.get("nodeId", hostname), hostname, section)
            results["submitted"].append(name)
        except Exception:
            logger.exception("Storing the %s section of %s failed", name, hostname)
            results.setdefault("failed", []).append(name)
    linux_keys = ("performance", "services", "updates", "diskHealth")
    if any(isinstance(data.get(k), dict) for k in linux_keys):
        await submit_linux_data(hostname, data.get("nodeId", hostname), data, db)
        results["submitted"].append("linux")
    # The pending ID survives in the agent config. Apply the token's group to the node that
    # reported inventory, never by hostname alone.
    pending_id = data.get("enrollmentPendingId")
    if isinstance(pending_id, str) and pending_id and len(pending_id) <= 64:
        import enrollment_tokens
        async with db.acquire() as conn, conn.transaction():
            await enrollment_tokens.assign_target_group(conn, pending_id, hostname, data.get("nodeId", hostname))
    try: await update_node_health(db, data.get("nodeId", hostname))
    except: pass
    return {"status": "ok", **results}


async def store_linux_package_updates(conn, node_uuid: str, updates: Dict[str, Any]) -> None:
    """The pending updates as rows per package version (approval rules, #271). In a savepoint: a
    failure (e.g. a deadlock with another node's push) is logged and leaves the rest of the inventory
    stored; the unchanged hash makes the next push try again."""
    try:
        async with conn.transaction():
            await linux_updates.store_node_updates(conn, node_uuid, updates)
    except (asyncpg.PostgresError, ValueError, TypeError) as exc:
        logger.warning("Linux package updates of node %s not stored: %s", node_uuid, exc)


async def submit_linux_data(hostname: str, node_id_str: str, data: Dict[str, Any], db: asyncpg.Pool):
    """Store the Linux agent's performance/services/updates/diskHealth for the Linux tab"""
    uuid = await upsert_node(db, node_id_str, hostname)

    # A patch_scan job sends its result with the update list: it becomes the node's last update
    # search (as for the Windows agent) and is not stored with the list
    updates = data.get("updates")
    scan = None
    if isinstance(updates, dict) and "scan" in updates:
        scan = scan_info(updates)
        updates = {k: v for k, v in updates.items() if k != "scan"}
        data = {**data, "updates": updates}

    def as_json(key: str):
        value = data.get(key)
        return json.dumps(value) if isinstance(value, dict) else None

    # /inventory/full accepts partial payloads: a key that is absent (NULL here) keeps the
    # previously stored value instead of erasing it
    async with db.acquire() as conn:
        # one transaction: the stored list and its rows per package version stay in step
        async with conn.transaction():
            # updates_for_list: what the fleet list reads of it (patches.linux_updates_for_list)
            await conn.execute("""
                INSERT INTO linux_data_current (node_id, performance, services, updates, disk_health, updated_at,
                                                updates_for_list)
                VALUES ($1, $2, $3, $4, $5, NOW(), $6)
                ON CONFLICT (node_id) DO UPDATE SET
                    performance = COALESCE(EXCLUDED.performance, linux_data_current.performance),
                    services = COALESCE(EXCLUDED.services, linux_data_current.services),
                    updates = COALESCE(EXCLUDED.updates, linux_data_current.updates),
                    disk_health = COALESCE(EXCLUDED.disk_health, linux_data_current.disk_health),
                    updates_for_list = CASE WHEN EXCLUDED.updates IS NULL THEN linux_data_current.updates_for_list
                                            ELSE EXCLUDED.updates_for_list END,
                    updated_at = NOW()
            """, str(uuid), as_json("performance"), as_json("services"), as_json("updates"), as_json("diskHealth"),
                json.dumps(linux_updates_for_list(updates)) if isinstance(updates, dict) else None)
            if isinstance(updates, dict):
                await store_linux_package_updates(conn, str(uuid), updates)
        if scan is not None:
            total = updates.get("totalUpdates")
            await record_scan(conn, str(uuid), scan, total if isinstance(total, int) else None)
