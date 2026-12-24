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

TABLE_CATEGORIES: Dict[str, Dict[str, Dict[str, str]]] = {
    "Fleet": {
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


# Tables that are read from somewhere else than a database table of the same name
TABLE_SQL: Dict[str, str] = {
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
                "node_metrics", "device_groups", "device_tags", "deployment_status", "alerts")
_JOINS: Dict[tuple, str] = {
    **{("nodes", t): f"nodes.id = {t}.node_id" for t in _NODE_TABLES},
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
QUERY_TEMPLATES = [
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
