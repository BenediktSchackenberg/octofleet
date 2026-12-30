"""What the query engine offers: tables, columns, joins, filter values and the ready-made templates.

Every column here must exist with this type: tests/test_query_engine_db.py runs all columns, joins and templates
against the schema. Security-critical: only what is listed here can be queried, `*` means the listed columns.
"""
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict

from node_status import ONLINE_MINUTES
from pending_restart import awaiting_sql
from routers.patches import _LINUX_REBOOT_ALWAYS, _LINUX_REBOOT_CAN, DEFINITION_SQL

TABLE_CATEGORIES: Dict[str, Dict[str, Dict[str, str]]] = {
    "Fleet": {
        "node_overview": {
            "hostname": "text", "node_id": "uuid", "is_online": "boolean", "last_seen": "timestamptz", "agent_version": "text",
            "os_name": "text", "os_version": "text", "os_build": "text", "domain": "text",
            "last_boot": "timestamptz", "uptime_days": "numeric",
            "memory_gb": "numeric", "processor": "text", "cpu_cores": "integer",
            "manufacturer": "text", "model": "text", "serial_number": "text", "bios_version": "text", "bios_date": "date",
            "is_virtual": "boolean", "hypervisor": "text",
            "antivirus": "text", "antivirus_on": "boolean",
            "definition_version": "text", "definition_date": "timestamptz", "definition_age_days": "numeric",
            "missing_updates": "integer", "missing_driver_updates": "integer", "restart_pending": "boolean",
            "last_update_scan": "timestamptz", "update_scan_status": "text",
            "critical_vulnerabilities": "integer", "high_vulnerabilities": "integer",
            "groups": "text", "tags": "text",
        },
        "nodes": {
            "id": "uuid", "node_id": "text", "hostname": "text",
            "os_name": "text", "os_version": "text", "os_build": "text",
            "first_seen": "timestamptz", "last_seen": "timestamptz",
            "is_online": "boolean", "agent_version": "text",
            "created_at": "timestamptz", "updated_at": "timestamptz",
        },
        "hardware_current": {
            "node_id": "uuid", "cpu": "jsonb", "ram": "jsonb",
            "gpu": "jsonb", "mainboard": "jsonb", "bios": "jsonb",
            "disks": "jsonb", "updated_at": "timestamptz",
        },
        "network_current": {
            "node_id": "uuid", "adapters": "jsonb", "connections": "jsonb",
            "listening_ports": "jsonb", "updated_at": "timestamptz",
        },
        "physical_disks": {
            "node_id": "uuid", "device_id": "text", "model": "text", "serial_number": "text",
            "media_type": "text", "bus_type": "text", "size_gb": "numeric", "health_status": "text",
            "updated_at": "timestamptz",
        },
        "disk_volumes": {
            "node_id": "uuid", "drive": "text", "label": "text", "file_system": "text",
            "size_gb": "numeric", "free_gb": "numeric", "used_percent": "numeric", "updated_at": "timestamptz",
        },
    },
    "Software": {
        "software_current": {
            "node_id": "uuid", "name": "text", "version": "text",
            "publisher": "text", "install_date": "date",
            "install_path": "text", "updated_at": "timestamptz",
        },
        "hotfixes_current": {
            "node_id": "uuid", "kb_id": "text", "title": "text", "kind": "text", "state": "text",
            "description": "text", "installed_on": "date", "updated_at": "timestamptz",
        },
        "missing_updates": {
            "node_id": "uuid", "kb_id": "text", "title": "text", "category": "text", "severity": "text", "source": "text",
            "restart": "text", "missing_since": "timestamptz", "installed_version": "text", "available_version": "text",
            "driver_model": "text", "driver_class": "text", "driver_provider": "text", "driver_date": "date",
            "update_scan_status": "text",
        },
    },
    "Security": {
        "node_vulnerabilities": {
            "node_id": "uuid", "cve_id": "text", "severity": "text", "cvss_score": "numeric",
            "software": "text", "software_version": "text", "description": "text",
        },
        "vulnerabilities": {
            "id": "integer", "cve_id": "text", "software_name": "text", "software_version": "text",
            "severity": "text", "cvss_score": "numeric", "description": "text", "fixed_version": "text",
            "published_date": "timestamptz", "discovered_at": "timestamptz",
        },
        "security_findings": {
            "id": "uuid", "node_id": "text", "finding_type": "text", "severity": "text", "risk_score": "numeric",
            "title": "text", "description": "text", "status": "text", "user_name": "text",
            "first_seen": "timestamptz", "last_seen": "timestamptz", "closed_at": "timestamptz",
        },
        "findings": {
            "id": "uuid", "node_id": "text", "type": "text", "severity": "text", "title": "text",
            "description": "text", "status": "text", "first_seen": "timestamptz", "last_seen": "timestamptz",
        },
        "security_current": {
            "node_id": "uuid", "antivirus": "jsonb", "firewall": "jsonb",
            "uac": "jsonb", "bitlocker": "jsonb", "updated_at": "timestamptz",
        },
    },
    "System": {
        "system_current": {
            "node_id": "uuid", "os_name": "text", "os_version": "text",
            "os_build": "text", "computer_name": "text",
            "domain": "text", "last_boot_time": "timestamptz",
            "uptime_hours": "numeric", "updated_at": "timestamptz",
        },
        "services": {
            "node_id": "uuid", "name": "text", "display_name": "text",
            "status": "text", "start_type": "text", "account": "text",
            "updated_at": "timestamptz",
        },
    },
    "Metrics": {
        "node_metrics": {
            "time": "timestamptz", "node_id": "uuid",
            "cpu_percent": "numeric", "ram_percent": "numeric",
            "disk_percent": "numeric", "network_in_mb": "numeric",
            "network_out_mb": "numeric",
        },
    },
    "Events": {
        "eventlog_entries": {
            "id": "bigint", "node_id": "text", "log_name": "text",
            "event_id": "integer", "level": "integer", "level_name": "text",
            "source": "text", "message": "text", "event_time": "timestamptz",
            "collected_at": "timestamptz",
        },
    },
    "Groups & Tags": {
        "groups": {
            "id": "uuid", "name": "text", "color": "text",
            "icon": "text", "created_at": "timestamptz",
        },
        "device_groups": {"node_id": "uuid", "group_id": "uuid"},
        "tags": {"id": "uuid", "name": "text", "color": "text"},
        "device_tags": {"node_id": "uuid", "tag_id": "uuid"},
    },
    "Jobs": {
        "jobs": {
            "id": "uuid", "name": "text", "description": "text",
            "target_type": "text", "command_type": "text",
            "priority": "integer", "created_by": "text",
            "created_at": "timestamptz",
        },
        "job_instances": {
            "id": "uuid", "job_id": "uuid", "node_id": "text",
            "status": "text", "exit_code": "integer",
            "duration_ms": "integer", "started_at": "timestamptz",
            "completed_at": "timestamptz",
        },
    },
    "Deployments": {
        "deployments": {
            "id": "uuid", "name": "text", "status": "text",
            "created_at": "timestamptz", "updated_at": "timestamptz",
        },
        "deployment_status": {
            "id": "uuid", "deployment_id": "uuid", "node_id": "uuid", "status": "text",
            "exit_code": "integer", "started_at": "timestamptz", "completed_at": "timestamptz",
        },
    },
    "Alerting": {
        "alerts": {
            "id": "uuid", "rule_id": "uuid", "rule_name": "text", "event_type": "text", "severity": "text",
            "title": "text", "message": "text", "node_id": "uuid", "node_name": "text", "status": "text",
            "fired_at": "timestamptz", "resolved_at": "timestamptz",
        },
        "alert_rules": {
            "id": "uuid", "name": "text", "severity": "text",
            "enabled": "boolean", "created_at": "timestamptz",
        },
        "alert_history": {
            "id": "uuid", "rule_id": "uuid", "event_type": "text", "status": "text",
            "error_message": "text", "created_at": "timestamptz",
        },
    },
}

ALLOWED_TABLES: Dict[str, Dict[str, str]] = {t: c for tables in TABLE_CATEGORIES.values() for t, c in tables.items()}


def _elements(table: str, column: str, key: str) -> str:
    """The objects of a list inside a node's JSON inventory (agents without it send [] or nothing)"""
    path = f"{table}.{column}->'{key}'"
    return (f"{table} CROSS JOIN LATERAL jsonb_array_elements("
            f"CASE WHEN jsonb_typeof({path}) = 'array' THEN {path} ELSE '[]'::jsonb END) e")


def _number(key: str) -> str:
    return f"CASE WHEN jsonb_typeof(e->'{key}') = 'number' THEN (e->>'{key}')::numeric END"


# ─── The node overview and the missing updates ─────────────────────────────
# Agents of every version send this JSON: a value of another type or format is unknown (NULL), never an error.

def _json_text(value: str) -> str:
    """A text or number of the JSON inventory, NULL when empty"""
    return f"CASE WHEN jsonb_typeof({value}) IN ('string', 'number') THEN NULLIF(btrim({value} #>> '{{}}'), '') END"


def _json_number(value: str, most: int) -> str:
    return (f"CASE WHEN jsonb_typeof({value}) = 'number' AND ({value} #>> '{{}}')::numeric BETWEEN 0 AND {most} "
            f"THEN ({value} #>> '{{}}')::numeric END")


def _json_bool(value: str) -> str:
    return f"CASE WHEN jsonb_typeof({value}) = 'boolean' THEN ({value})::boolean END"


def _json_list(value: str) -> str:
    return f"jsonb_array_elements(CASE WHEN jsonb_typeof({value}) = 'array' THEN {value} ELSE '[]'::jsonb END)"


def _json_time(value: str) -> str:
    """`/Date(ms)/` (Windows agent) or ISO 8601, of this century: 1601, 0001 or 1970 stand for "never\""""
    text = f"({value} #>> '{{}}')"
    return (f"CASE WHEN {text} ~ '^/Date\\((9[5-9][0-9]{{10}}|[1-3][0-9]{{12}})([+-][0-9]{{4}})?\\)/$' "
            f"THEN to_timestamp(substring({text} from '[0-9]{{12,13}}')::numeric / 1000) "
            f"WHEN {text} ~ '^20[0-9]{{2}}-[0-9]{{2}}-[0-9]{{2}}' AND pg_input_is_valid({text}, 'timestamptz') "
            f"THEN {text}::timestamptz END")


def _json_date(value: str) -> str:
    text = f"left({value} #>> '{{}}', 10)"
    return (f"CASE WHEN {text} ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$' AND pg_input_is_valid({text}, 'date') "
            f"THEN {text}::date END")


def _days_since(time: str) -> str:
    return f"round((extract(epoch FROM now() - {time}) / 86400)::numeric, 1)"


_ONLINE = "COALESCE(n.last_seen > now() - interval '{} minutes', false)".format(ONLINE_MINUTES)
_IS_WINDOWS = "n.os_name ILIKE '%windows%'"
# The boot time has no time zone: the Linux agent sends UTC, the Windows agent the node's local time. The uptime of the
# same report says how far that is from UTC, in quarters of an hour. Without it a Windows node's boot time is unknown.
_BOOT_SHIFT = ("round(extract(epoch FROM s.last_boot_time - ((s.updated_at AT TIME ZONE 'UTC')"
               " - make_interval(secs => s.uptime_hours * 3600))) / 900) * 900")
_LAST_BOOT = f"""CASE WHEN NOT COALESCE({_IS_WINDOWS}, false) THEN s.last_boot_time AT TIME ZONE 'UTC'
            WHEN s.uptime_hours BETWEEN 0 AND 1000000 THEN
                CASE WHEN abs({_BOOT_SHIFT}) <= 50400
                     THEN (s.last_boot_time - make_interval(secs => {_BOOT_SHIFT}::float8)) AT TIME ZONE 'UTC' END END"""

# Which updates count as missing, as on the node's Updates tab (available-updates.tsx, relevantUpdateCount): not
# replaced by a newer one, not a Defender signature update. Linux: not held back by apt (phased). What is installed and only
# waits for the restart (pending_restart.awaiting_sql) is taken off where this is used.
MISSING_SQL = f"u.superseded_by IS NULL AND NOT {DEFINITION_SQL}"
# The Linux agent's list, without the entries that say nothing here (patches.linux_updates_for_list)
_LINUX_LIST = "COALESCE(l.updates_for_list, l.updates)"
_LINUX_PHASED = f"(SELECT count(*) FROM {_json_list(_LINUX_LIST + '->' + chr(39) + 'updates' + chr(39))} e WHERE e->'phased' = 'true')"
_LINUX_MISSING = f"""(SELECT GREATEST(0, listed.total - {_LINUX_PHASED}) FROM (SELECT
                COALESCE({_json_number(_LINUX_LIST + "->'totalUpdates'", 1000000)},
                CASE WHEN jsonb_typeof({_LINUX_LIST}->'updates') = 'array' THEN jsonb_array_length({_LINUX_LIST}->'updates') END)
                AS total) listed WHERE listed.total IS NOT NULL)"""
_IS_LINUX = f"COALESCE({_LINUX_LIST}->>'packageManager', '') <> ''"

# A Linux node without a search from Octofleet: known once the package lists were refreshed. Without lists there are "0" updates.
_LINUX_CHECKED = _json_time("l.updates->'lastCheckTime'")
_LINUX_KNOWN = f"CASE WHEN p.node_id IS NULL THEN {_LINUX_CHECKED} IS NOT NULL ELSE p.status IN ('succeeded', 'partial') END"


def _missing_count(windows_filter: str, linux: str) -> str:
    """Unknown (NULL) without a search that worked, never 0"""
    return f"""CASE WHEN {_IS_LINUX} THEN CASE WHEN {_LINUX_KNOWN} THEN {linux} END
            WHEN {_IS_WINDOWS} AND p.status IN ('succeeded', 'partial')
            THEN (SELECT count(*) FROM node_available_updates u WHERE u.node_id = n.id AND {MISSING_SQL}{windows_filter})
                - (SELECT count(*) FROM ({awaiting_sql("n.id")}) a JOIN node_available_updates u
                     ON u.node_id = n.id AND UPPER(u.kb_id) = a.kb AND {MISSING_SQL}{windows_filter}) END::integer"""


# Which virus protection is on. Windows Security Center (`products`, not on servers) knows other products: one that is on
# counts, not Defender. `|| '{}'` unpacks the JSON once instead of for every value read from it.
def _protection(value: str) -> str:
    """A value of the virus protection: from `other` (its name), `is_on` (Defender: true, false, NULL unknown) and `d.status`"""
    return f"""(SELECT {value}
          FROM (SELECT COALESCE(NULLIF(sec.defender, 'null'), sec.antivirus->'windowsDefender') || '{{}}' AS status OFFSET 0) d
          CROSS JOIN LATERAL (SELECT CASE d.status->>'antivirusEnabled'
                WHEN 'true' THEN COALESCE(d.status->>'realTimeProtectionEnabled', '') <> 'false'
                WHEN 'false' THEN CASE WHEN COALESCE(d.status->>'error', '') = '' THEN false END END AS is_on) defender
          CROSS JOIN LATERAL (SELECT string_agg(DISTINCT e->>'name', ', ') FILTER (WHERE e->'enabled' = 'true'
                    AND e->>'name' !~* '(windows|microsoft) defender') AS other, bool_or(e->'enabled' = 'true') AS any_on
                FROM jsonb_path_query(sec.antivirus, 'lax $.products[*]') e) products)"""


_DEFINITION_DATE = _json_time("d.status->'signatureLastUpdated'")
# No aggregate in a join: PostgreSQL would compute it for every node before it sorts. In an expression, what is not sorted
# or filtered by is only computed for the rows of the result.
_NODE_OVERVIEW = f"""SELECT n.hostname::text AS hostname, n.id AS node_id, {_ONLINE} AS is_online, n.last_seen,
        n.agent_version, n.os_name::text AS os_name, n.os_version::text AS os_version, n.os_build::text AS os_build,
        NULLIF(s.domain, '') AS domain, boot.at AS last_boot,
        CASE WHEN {_ONLINE} THEN {_days_since("boot.at")} END AS uptime_days,
        {_json_number("h.ram->'totalGB'", 1000000)} AS memory_gb,
        {_json_text("h.cpu->'name'")} AS processor,
        ({_json_number("h.cpu->'cores'", 1000000)})::integer AS cpu_cores,
        {_json_text("h.virtualization->'manufacturer'")} AS manufacturer,
        {_json_text("h.virtualization->'model'")} AS model,
        {_json_text("h.bios->'serialNumber'")} AS serial_number,
        -- older Linux agents send the version of the SMBIOS standard as smbiosVersion
        COALESCE(CASE WHEN l.node_id IS NULL THEN {_json_text("h.bios->'smbiosVersion'")} END,
                 {_json_text("h.bios->'version'")}) AS bios_version,
        {_json_date("h.bios->'releaseDate'")} AS bios_date,
        virt.is_virtual,
        CASE WHEN virt.is_virtual THEN {_json_text("h.virtualization->'hypervisor'")} END AS hypervisor,
        {_protection("COALESCE(other, CASE WHEN is_on THEN 'Microsoft Defender' END)")} AS antivirus,
        {_protection("CASE WHEN other IS NOT NULL THEN true ELSE COALESCE(is_on, any_on) END")} AS antivirus_on,
        {_protection(f"""CASE WHEN is_on AND other IS NULL THEN {_json_text("d.status->'signatureVersion'")} END""")} AS definition_version,
        {_protection(f"CASE WHEN is_on AND other IS NULL THEN {_DEFINITION_DATE} END")} AS definition_date,
        {_protection(f"CASE WHEN is_on AND other IS NULL THEN {_days_since(_DEFINITION_DATE)} END")} AS definition_age_days,
        {_missing_count("", _LINUX_MISSING)} AS missing_updates,
        {_missing_count(" AND u.category = 'driver'", "NULL::bigint")} AS missing_driver_updates,
        CASE WHEN {_IS_LINUX} THEN {_json_bool(_LINUX_LIST + "->'rebootRequired'")} ELSE p.reboot_pending END AS restart_pending,
        CASE WHEN p.node_id IS NULL THEN {_LINUX_CHECKED} ELSE p.scanned_at END AS last_update_scan, p.status AS update_scan_status,
        v.critical AS critical_vulnerabilities, v.high AS high_vulnerabilities,
        (SELECT string_agg(g.name, ', ' ORDER BY g.name) FROM device_groups dg JOIN groups g ON g.id = dg.group_id
          WHERE dg.node_id = n.id) AS groups,
        (SELECT string_agg(t.name, ', ' ORDER BY t.name) FROM device_tags dt JOIN tags t ON t.id = dt.tag_id
          WHERE dt.node_id = n.id) AS tags
        FROM nodes n
        LEFT JOIN system_current s ON s.node_id = n.id
        LEFT JOIN hardware_current h ON h.node_id = n.id
        LEFT JOIN security_current sec ON sec.node_id = n.id
        LEFT JOIN node_patch_scans p ON p.node_id = n.id
        LEFT JOIN linux_data_current l ON l.node_id = n.id::text
        LEFT JOIN node_vulnerability_counts v ON v.node_id = n.id
        CROSS JOIN LATERAL (SELECT {_LAST_BOOT} AS at) boot
        -- a failed check reports isVirtual false and the error
        CROSS JOIN LATERAL (SELECT CASE WHEN COALESCE(h.virtualization->>'error', '') = ''
                                        THEN {_json_bool("h.virtualization->'isVirtual'")} END AS is_virtual) virt"""

# Python's \b is \y in PostgreSQL
_REBOOT_ALWAYS, _REBOOT_CAN = (r.pattern.replace(r"\b", r"\y") for r in (_LINUX_REBOOT_ALWAYS, _LINUX_REBOOT_CAN))
# The catalog is read above the UNION, so only for the rows of the result
_MISSING_UPDATES = f"""SELECT m.node_id, m.kb_id, m.title, m.category, m.severity, m.source, m.restart,
        -- every search writes the Windows list anew: the catalog keeps when the node was first offered the update
        COALESCE((SELECT min(e.detected_at) FROM patch_catalog c JOIN patch_catalog_nodes e ON e.patch_id = c.id
                   WHERE c.kb_id = m.key AND e.node_id = m.node_id::text), m.found_at) AS missing_since,
        m.installed_version, m.available_version, m.driver_model, m.driver_class, m.driver_provider, m.driver_date,
        p.status AS update_scan_status
        FROM (SELECT u.node_id, u.kb_id AS key, CASE WHEN u.kb_id !~* '^UPDATE-' THEN u.kb_id END AS kb_id, u.title,
        u.category, lower(u.severity) AS severity, u.source, u.reboot_behavior AS restart,
        u.discovered_at AS found_at, u.installed_version, u.available_version, u.driver_model, u.driver_class, u.driver_provider,
        u.driver_ver_date AS driver_date FROM node_available_updates u
        WHERE u.node_id IS NOT NULL AND {MISSING_SQL}
          AND (u.node_id, COALESCE(UPPER(u.kb_id), '')) NOT IN ({awaiting_sql()})
        UNION ALL
        SELECT u.node_id, NULL, NULL, u.package, CASE WHEN pv.security THEN 'security' ELSE 'update' END, lower(pv.severity),
        {_LINUX_LIST}->>'packageManager',
        CASE WHEN u.package ~ '{_REBOOT_ALWAYS}' THEN 'always' WHEN u.package ~ '{_REBOOT_CAN}' THEN 'can' ELSE 'never' END,
        u.first_seen_at, u.installed_version, pv.version, NULL, NULL, NULL, NULL
        FROM linux_node_updates u JOIN linux_package_versions pv ON pv.id = u.version_id
        LEFT JOIN linux_data_current l ON l.node_id = u.node_id::text
        WHERE NOT u.phased) m LEFT JOIN node_patch_scans p ON p.node_id = m.node_id"""

# Tables that are read from somewhere else than a database table of the same name
TABLE_SQL: Dict[str, str] = {
    "node_overview": _NODE_OVERVIEW,
    "missing_updates": _MISSING_UPDATES,
    "services": f"""SELECT system_current.node_id, e->>'name' AS name, e->>'displayName' AS display_name,
        e->>'state' AS status, e->>'startMode' AS start_type, e->>'startName' AS account, system_current.updated_at
        FROM {_elements('system_current', 'services', 'services')}""",
    "physical_disks": f"""SELECT hardware_current.node_id, e->>'deviceId' AS device_id, e->>'model' AS model,
        e->>'serialNumber' AS serial_number, e->>'mediaType' AS media_type, e->>'busType' AS bus_type,
        {_number('sizeGB')} AS size_gb, e->>'healthStatus' AS health_status, hardware_current.updated_at
        FROM {_elements('hardware_current', 'disks', 'physical')}""",
    "disk_volumes": f"""SELECT hardware_current.node_id, e->>'driveLetter' AS drive, e->>'volumeName' AS label,
        e->>'fileSystem' AS file_system, {_number('sizeGB')} AS size_gb, {_number('freeGB')} AS free_gb,
        {_number('usedPercent')} AS used_percent, hardware_current.updated_at
        FROM {_elements('hardware_current', 'disks', 'volumes')}""",
    # What the Vulnerabilities pages show (vulnerability_cache.py)
    "node_vulnerabilities": """SELECT c.node_id, u.cve_id,
        COALESCE((ARRAY['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'])[c.rank], 'UNKNOWN') AS severity, c.cvss_score,
        u.fix_unit AS software, u.fix_unit_version AS software_version, u.description
        FROM node_vulnerability_cache c JOIN fleet_vulnerability_unit_cves u ON u.id = c.unit_cve_id""",
}

# Columns that are computed. nodes.is_online in the database is not reset when a node goes away.
COLUMN_SQL: Dict[str, Dict[str, str]] = {
    "nodes": {"is_online": f"COALESCE(\"nodes\".\"last_seen\" > now() - interval '{ONLINE_MINUTES} minutes', false)"},
    "system_current": {"last_boot_time": '"system_current"."last_boot_time"::timestamptz'},
}

# Tables that may be joined, in both directions
_NODE_TABLES = ("hardware_current", "network_current", "physical_disks", "disk_volumes", "software_current",
                "hotfixes_current", "node_vulnerabilities", "security_current", "system_current", "services",
                "node_metrics", "device_groups", "device_tags", "deployment_status", "alerts", "node_overview",
                "missing_updates")
_JOINS: Dict[tuple, str] = {
    **{("nodes", t): f"nodes.id = {t}.node_id" for t in _NODE_TABLES},
    ("node_overview", "missing_updates"): "node_overview.node_id = missing_updates.node_id",
    **{(t, m): f"{t}.node_id = {m}.node_id" for t in ("node_overview", "missing_updates") for m in ("device_groups", "device_tags")},
    ("nodes", "eventlog_entries"): "nodes.node_id = eventlog_entries.node_id",
    ("nodes", "job_instances"): "nodes.id::text = job_instances.node_id",
    ("groups", "device_groups"): "device_groups.group_id = groups.id",
    ("tags", "device_tags"): "device_tags.tag_id = tags.id",
    ("jobs", "job_instances"): "job_instances.job_id = jobs.id",
    ("deployments", "deployment_status"): "deployment_status.deployment_id = deployments.id",
    ("alert_rules", "alert_history"): "alert_history.rule_id = alert_rules.id",
    ("alert_rules", "alerts"): "alerts.rule_id = alert_rules.id",
}
ALLOWED_JOINS: Dict[str, Dict[str, str]] = {}
for (_a, _b), _on in _JOINS.items():
    ALLOWED_JOINS.setdefault(_a, {})[_b] = _on
    ALLOWED_JOINS.setdefault(_b, {})[_a] = _on

# Counts: selected like a column; the other selected columns are what is counted by
AGGREGATES = {"count": "Number of rows", "node_count": "Number of different nodes"}


def node_column(table: str) -> str | None:
    return "id" if table == "nodes" else "node_id" if "node_id" in ALLOWED_TABLES[table] else None


def aggregates(table: str) -> Dict[str, str]:
    return {name: text for name, text in AGGREGATES.items() if name == "count" or node_column(table)}


COLUMN_DESCRIPTIONS: Dict[str, Dict[str, str]] = {
    "node_overview": {
        "hostname": "Computer name", "node_id": "Internal ID of the node",
        "is_online": f"Reported in the last {ONLINE_MINUTES} minutes", "last_seen": "Last contact of the agent",
        "agent_version": "Octofleet agent version", "os_name": "Operating system", "os_version": "Version of the operating system",
        "os_build": "Windows build or Linux kernel", "domain": "Active Directory domain (Windows)",
        "last_boot": "Last start of the operating system", "uptime_days": "Days since the last start, only while the node is online",
        "memory_gb": "Installed memory in GB", "processor": "Processor name", "cpu_cores": "Processor cores",
        "manufacturer": "Manufacturer of the computer", "model": "Model of the computer",
        "serial_number": "Serial number from the BIOS", "bios_version": "BIOS or UEFI version", "bios_date": "Date of the BIOS or UEFI version",
        "is_virtual": "Virtual machine", "hypervisor": "What the virtual machine runs on, for example Hyper-V",
        "antivirus": "The virus protection that is on (Windows)", "antivirus_on": "A virus protection is on. Empty: not reported",
        "definition_version": "Version of the virus definitions, only if Microsoft Defender is the active protection",
        "definition_date": "Date of these virus definitions", "definition_age_days": "Age of these virus definitions in days",
        "missing_updates": "Number of missing updates, as on the node's Updates tab. Empty: no successful search",
        "missing_driver_updates": "How many of them are drivers (Windows)", "restart_pending": "The node waits for a restart",
        "last_update_scan": "Last search for updates", "update_scan_status": "Result of this search: succeeded, partial, failed or blocked",
        "critical_vulnerabilities": "Open critical vulnerabilities", "high_vulnerabilities": "Open high vulnerabilities",
        "groups": "Names of its groups", "tags": "Names of its tags",
    },
    "missing_updates": {
        "node_id": "Internal ID of the node", "kb_id": "KB number. Empty: an update without one, or Linux",
        "title": "Title of the update, on Linux the package", "category": "security, feature, driver or update",
        "severity": "critical, important, moderate or low. Empty: the vendor gives none",
        "source": "Where the search found it: wsus, windows_update or the package manager",
        "restart": "always, can or never needs a restart. Empty: not reported",
        "missing_since": "When Octofleet first saw it missing on this node",
        "installed_version": "Installed version (Linux)", "available_version": "New version (Linux)",
        "driver_model": "Device of the driver", "driver_class": "Kind of device", "driver_provider": "Vendor of the driver",
        "driver_date": "Date of the driver", "update_scan_status": "Result of the node's last search. failed: the list is older",
    },
    "nodes": {
        "id": "Internal UUID", "node_id": "Agent-assigned node identifier",
        "hostname": "Computer hostname", "os_name": "Operating system name",
        "os_version": "OS version string", "os_build": "OS build number",
        "first_seen": "First time agent contacted server",
        "last_seen": "Last agent contact", "is_online": f"Reported in the last {ONLINE_MINUTES} minutes",
        "agent_version": "Octofleet agent version",
    },
    "software_current": {
        "name": "Software display name", "version": "Installed version",
        "publisher": "Software publisher", "install_date": "Date installed (Windows)",
    },
    "node_vulnerabilities": {
        "cve_id": "CVE identifier", "severity": "CRITICAL, HIGH, MEDIUM, LOW or UNKNOWN",
        "cvss_score": "CVSS score (0-10)", "software": "Software to update",
    },
    "vulnerabilities": {
        "cve_id": "CVE identifier", "severity": "CRITICAL, HIGH, MEDIUM, LOW or UNKNOWN",
        "cvss_score": "CVSS score (0-10)",
    },
    "services": {"status": "Running, Stopped, ...", "start_type": "Auto, Manual or Disabled"},
    "eventlog_entries": {"level": "1 = critical or error, 2 = warning"},
    "node_metrics": {
        "cpu_percent": "CPU utilisation %", "ram_percent": "RAM utilisation %",
        "disk_percent": "Disk utilisation %",
    },
}

# ─── Filter values ─────────────────────────────────────────────────────────

_RELATIVE = re.compile(r"^-\s*(\d{1,5})\s*([mhdw])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def _time(value: Any) -> datetime:
    text = str(value).strip()
    if text.lower() == "now":
        return datetime.now(timezone.utc)
    if m := _RELATIVE.match(text.lower()):
        return datetime.now(timezone.utc) - timedelta(**{_UNITS[m[2]]: int(m[1])})
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _boolean(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return {"true": True, "false": False}[str(value).strip().lower()]


def _integer(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError
    return int(str(value).strip())


def _numeric(value: Any) -> Decimal:
    number = Decimal(str(value).strip())
    if isinstance(value, bool) or not number.is_finite():
        raise ValueError
    return number


def _date(value: Any) -> date:
    return _time(value).date()


_TYPES = {
    "text": (str, "a text"),
    "integer": (_integer, "a whole number"),
    "bigint": (_integer, "a whole number"),
    "numeric": (_numeric, "a number"),
    "boolean": (_boolean, "true or false"),
    "uuid": (lambda v: uuid.UUID(str(v).strip()), "an ID (UUID)"),
    "timestamptz": (_time, "a time such as 2026-01-31, 2026-01-31T08:00:00Z, -24h or -7d"),
    "date": (_date, "a date such as 2026-01-31 or -7d"),
}


def typed_value(column: str, column_type: str, value: Any) -> Any:
    """The filter value in the column's type (the UI sends text). ValueError with a message for the user."""
    if column_type not in _TYPES:
        raise ValueError(f"{column} holds JSON: filter it with is_null or is_not_null only")
    convert, expected = _TYPES[column_type]
    try:
        if value is None:
            raise ValueError
        return convert(value)
    except (ValueError, KeyError, OverflowError, InvalidOperation):
        raise ValueError(f"{column} needs {expected}") from None


# ─── Templates ─────────────────────────────────────────────────────────────

def _template(id: str, category: str, name: str, description: str, table: str, select: list, where: list = (),
              order: str = "", direction: str = "asc", limit: int = 500, join: str = "") -> dict:
    query: dict = {"from": table, "select": list(select), "limit": limit}
    if join:
        query["joins"] = [{"table": join, "type": "inner"}]
    if where:
        query["where"] = [{"field": f, "op": op, "value": v} for f, op, v in where]
    if order:
        query["orderBy"] = [{"field": order, "direction": direction}]
    return {"id": id, "name": name, "description": description, "category": category, "query": query}


HOST = "nodes.hostname"
NODE_OVERVIEW_COLUMNS = [
    "hostname", "is_online", "last_seen", "agent_version", "os_name", "os_version", "os_build", "uptime_days",
    "restart_pending", "missing_updates", "missing_driver_updates", "last_update_scan", "update_scan_status",
    "antivirus", "definition_version", "definition_age_days", "memory_gb", "processor", "manufacturer", "model",
    "is_virtual", "node_id"]
QUERY_TEMPLATES = [
    _template("node-overview", "Fleet", "Node overview",
              "One row per node: agent, system, hardware, uptime, virus definitions and missing updates",
              "node_overview", NODE_OVERVIEW_COLUMNS, order="hostname"),
    _template("virtual-physical", "Fleet", "Virtual and physical machines",
              "Every node with its manufacturer and model, and the hypervisor of virtual machines",
              "node_overview", ["hostname", "is_virtual", "hypervisor", "manufacturer", "model", "processor", "cpu_cores",
                                "memory_gb", "node_id"], order="is_virtual"),
    _template("uptime-30d", "Fleet", "Nodes not restarted for more than 30 days",
              "Online nodes whose last start is more than 30 days ago",
              "node_overview", ["hostname", "uptime_days", "last_boot", "restart_pending", "os_name", "node_id"],
              [("uptime_days", ">", 30)], "uptime_days", "desc"),
    _template("offline-nodes-24h", "Fleet", "Nodes offline for more than 24 hours",
              "Nodes that have not reported in the last 24 hours",
              "nodes", ["hostname", "os_name", "last_seen", "agent_version"],
              [("last_seen", "<", "-24h")], "last_seen", "desc"),
    _template("all-windows-servers", "Fleet", "All nodes running Windows Server",
              "Every node with a Windows Server operating system",
              "nodes", ["hostname", "os_name", "os_version", "last_seen", "is_online"],
              [("os_name", "ilike", "%Windows Server%")], "hostname"),
    _template("nodes-by-os", "Fleet", "Node count by OS", "How many nodes run each operating system",
              "nodes", ["os_name", "count"], order="count", direction="desc", limit=100),
    _template("agents-outdated", "Fleet", "Nodes per agent version",
              "How many nodes run each agent version, to find outdated agents",
              "nodes", ["agent_version", "count"], order="agent_version", direction="desc", limit=100),
    _template("disk-usage-high", "Metrics", "Volumes more than 90% full",
              "Volumes with more than 90% used space, from the last hardware inventory",
              "disk_volumes", [HOST, "drive", "label", "size_gb", "free_gb", "used_percent"],
              [("used_percent", ">", 90)], "used_percent", "desc", join="nodes"),
    _template("high-cpu-nodes", "Metrics", "Nodes with high CPU usage (last hour)",
              "Measurements with more than 80% CPU usage in the last hour",
              "node_metrics", [HOST, "cpu_percent", "ram_percent", "time"],
              [("cpu_percent", ">", 80), ("time", ">=", "-1h")], "cpu_percent", "desc", limit=100, join="nodes"),
    _template("recent-software-7d", "Software", "Recently installed software (last 7 days)",
              "Software with an install date in the last 7 days (Windows; Linux packages have no install date)",
              "software_current", [HOST, "name", "version", "publisher", "install_date"],
              [("install_date", ">=", "-7d")], "install_date", "desc", join="nodes"),
    _template("software-by-count", "Software", "Software installed on more than N nodes",
              "The most widely installed software (change the number in the filter)",
              "software_current", ["name", "publisher", "node_count"],
              [("node_count", ">", 1)], "node_count", "desc"),
    _template("software-specific-version", "Software", "Nodes with specific software version",
              "Nodes with a certain software and its version (change the name in the filter)",
              "software_current", [HOST, "name", "version", "publisher", "install_date"],
              [("name", "ilike", "%Chrome%")], "version", "desc", join="nodes"),
    _template("hotfixes-installed", "Software", "Hotfixes per node", "The installed Windows updates of every node",
              "hotfixes_current", [HOST, "kb_id", "title", "installed_on"],
              order="installed_on", direction="desc", join="nodes"),
    _template("missing-updates", "Software", "Missing updates per node",
              "Every missing update of every node, on Windows and Linux",
              "missing_updates", [HOST, "kb_id", "title", "category", "severity", "restart", "missing_since",
                                  "update_scan_status", "node_id"], order=HOST, join="nodes"),
    _template("missing-drivers", "Software", "Missing driver updates", "Drivers that Windows Update or WSUS offers",
              "missing_updates", [HOST, "title", "driver_model", "driver_class", "driver_provider", "driver_date",
                                  "missing_since", "node_id"], [("category", "=", "driver")], HOST, join="nodes"),
    _template("old-virus-definitions", "Security", "Nodes with outdated virus definitions",
              "Nodes with Microsoft Defender definitions older than 7 days (other products do not report their date)",
              "node_overview", ["hostname", "definition_age_days", "definition_version", "definition_date", "antivirus",
                                "is_online", "last_seen", "node_id"],
              [("definition_age_days", ">", 7)], "definition_age_days", "desc"),
    _template("vuln-summary-severity", "Security", "Vulnerability summary by severity",
              "Open vulnerabilities and affected nodes per severity",
              "node_vulnerabilities", ["severity", "count", "node_count"], order="count", direction="desc", limit=100),
    _template("critical-vulns", "Security", "Critical vulnerabilities",
              "Vulnerabilities with a CVSS score of 9 or higher and the number of affected nodes",
              "node_vulnerabilities", ["cve_id", "software", "cvss_score", "node_count"],
              [("cvss_score", ">=", 9)], "node_count", "desc", limit=100),
    _template("unresolved-vulns-per-node", "Security", "Open vulnerabilities per node",
              "How many vulnerabilities are open on each node",
              "node_vulnerabilities", [HOST, "count"], order="count", direction="desc", join="nodes"),
    _template("open-findings", "Security", "Open security findings", "Findings of the Security Center that are not closed",
              "security_findings", ["title", "severity", "finding_type", "status", "node_id", "first_seen"],
              [("status", "!=", "closed")], "first_seen", "desc"),
    _template("failed-jobs", "Jobs", "Failed job instances", "Jobs that failed, newest first",
              "job_instances", [HOST, "job_id", "status", "exit_code", "duration_ms", "completed_at"],
              [("status", "=", "failed")], "completed_at", "desc", limit=100, join="nodes"),
    _template("critical-eventlog", "Events", "Critical & error events (last 24h)",
              "Critical events and errors from the Windows event log",
              "eventlog_entries", [HOST, "log_name", "event_id", "level_name", "source", "message", "event_time"],
              [("level", "=", 1), ("event_time", ">=", "-24h")], "event_time", "desc", limit=250, join="nodes"),
    _template("services-stopped", "System", "Stopped services across fleet",
              "Windows services that start automatically but are stopped",
              "services", [HOST, "name", "display_name", "status", "start_type"],
              [("status", "=", "Stopped"), ("start_type", "=", "Auto")], "name", join="nodes"),
    _template("nodes-domain-overview", "System", "Nodes by domain", "How many nodes are in each domain",
              "system_current", ["domain", "count"], order="count", direction="desc", limit=100),
]
