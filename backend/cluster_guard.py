"""Octofleet never restarts a failover cluster node.

Restarting a cluster node - above all one with Storage Spaces Direct (S2D) - without draining its roles and putting its
storage into maintenance mode can damage the cluster. Windows' Cluster-Aware Updating (CAU) and ConfigMgr's cluster-aware
updates do that themselves; until Octofleet has cluster-aware updates it stays out of cluster restarts (like ConfigMgr
keeps its hands off servers in maintenance). Not switchable.

What the server knows, per node, in `system_current.cluster` (stored with the system inventory, one column):
- the Windows agent's own report `cluster: {member, state, name, nodes, s2d, error}` (state member / unknown / none; the
  agent counts unknown - cluster service enabled, cluster not readable - as a member);
- the second signal for agents without that field (and against a report that says none): the cluster service `ClusSvc`
  running in the node's services list -> `unknown`.

`blocks()` is the one decision: a member or unknown is never restarted (POST /api/v1/nodes/reboot skips it with reason
`cluster_node`, a reboot job is not handed out, an installation's restart choice becomes "no reboot" with a note in the
job), and the console says so instead of showing a planned restart.
"""
import json
import re
from typing import Optional

SKIP_REASON = "cluster_node"
STATES = ("member", "unknown", "none")
SERVICE = "clussvc"
MAX_NODES = 64
MAX_NAME = 128
MAX_ERROR = 300
# the agent's report of a restart it refused (POST /api/v1/agent/restart/{node}, device_notifications)
REPORT_STATE = "blocked_cluster"
# the note in an installation job whose restart choice became "no reboot" on a cluster node
INSTALL_NOTE = "Restart not done: this node is a failover cluster node{name} - Octofleet does not restart cluster nodes; " \
               "the reboot choice was changed to no reboot. Restart it with your cluster procedure."


def _text(value, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    return text[:limit] or None


def normalize(value) -> Optional[dict]:
    """The agent's `cluster` object, cleaned and bounded; None when it is not one. A state the server does not know, or
    `member` without a state, counts as `unknown` when the agent says member, else `none`."""
    if not isinstance(value, dict):
        return None
    state = value.get("state")
    member = value.get("member") is True
    if state not in STATES:
        state = "unknown" if member else "none"
    if state != "none":
        member = True
    nodes = value.get("nodes") if isinstance(value.get("nodes"), list) else []
    names = []
    for n in nodes:
        name = _text(n, MAX_NAME)
        if name and name.lower() not in (x.lower() for x in names):
            names.append(name)
        if len(names) >= MAX_NODES:
            break
    s2d = value.get("s2d")
    return {
        "member": member,
        "state": state,
        "name": _text(value.get("name"), MAX_NAME),
        "nodes": names,
        "s2d": s2d if isinstance(s2d, bool) else None,
        "error": _text(value.get("error"), MAX_ERROR),
        "source": "agent",
        # the cluster run protocol the agent knows (cluster_run: a run starts only when every node's agent knows it)
        "runVersion": run if isinstance(run := value.get("runVersion"), int) and not isinstance(run, bool) and 0 <= run < 1000 else None,
        # C8-18: the agent knows the cluster logs job (cluster_run_logs: never sent to an agent without it)
        "logsVersion": logs if isinstance(logs := value.get("logsVersion"), int) and not isinstance(logs, bool) and 0 <= logs < 1000 else None,
    }


def _service_list(services) -> list:
    """The services of a system inventory: the Windows agent sends {total, running, services: [...]}, older data a list"""
    if isinstance(services, str):
        try:
            services = json.loads(services)
        except ValueError:
            return []
    if isinstance(services, dict):
        services = services.get("services")
    return services if isinstance(services, list) else []


def service_running(services) -> bool:
    """The cluster service ClusSvc runs on the node (the services inventory)"""
    for s in _service_list(services):
        if isinstance(s, dict) and str(s.get("name") or "").lower() == SERVICE \
                and str(s.get("state") or "").lower() == "running":
            return True
    return False


def from_inventory(cluster, services) -> Optional[dict]:
    """What is stored for the node: the agent's report; without one (an older agent) or when it says none while ClusSvc
    runs, `unknown` from the services list; None when neither says anything about a cluster."""
    report = normalize(cluster)
    if service_running(services) and (report is None or report["state"] == "none"):
        return {"member": True, "state": "unknown", "name": None, "nodes": [], "s2d": None,
                "error": "the cluster service (ClusSvc) runs"
                         + ("" if report else "; the agent does not report cluster membership"),
                "source": "services"}
    return report


def as_dict(value) -> Optional[dict]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def blocks(value) -> bool:
    """A cluster node (member) or one whose state is unknown: Octofleet does not restart it"""
    cluster = as_dict(value)
    return bool(cluster) and (cluster.get("member") is True or cluster.get("state") in ("member", "unknown"))


def view(value) -> Optional[dict]:
    """For the console (node page, fleet views): None for a node Octofleet may restart, else
    {state, name, nodes, s2d, error, source, clusterId}"""
    cluster = as_dict(value)
    if not blocks(cluster):
        return None
    return {"state": "member" if cluster.get("state") == "member" else "unknown",
            "name": cluster.get("name"), "nodes": cluster.get("nodes") or [], "s2d": cluster.get("s2d"),
            "error": cluster.get("error"), "source": cluster.get("source"),
            # the cluster's page (cluster_inventory), when the agent reported the cluster's inventory
            "clusterId": cluster.get("clusterId")}


def install_note(value) -> str:
    cluster = as_dict(value) or {}
    name = cluster.get("name")
    return INSTALL_NOTE.format(name=f" ({name})" if name else "")


def hold_installation(installation: Optional[dict], value) -> Optional[dict]:
    """An installation's planned restart that will not happen on a cluster node: `awaiting_restart` with
    `restart_blocked: cluster_node` instead of `restarting` at a time"""
    if not installation or not blocks(value) or installation.get("state") != "restarting":
        return installation
    return {"state": "awaiting_restart", "job_id": installation.get("job_id"), "restart_blocked": SKIP_REASON}


# The SQL expression for "this node is not restarted" over `system_current sc` (one column, no JSON list per node)
BLOCKS_SQL = "COALESCE((sc.cluster->>'member')::boolean OR sc.cluster->>'state' IN ('member', 'unknown'), false)"

# system_current.cluster: added after the table; filled for existing rows from the services list once, when it is added
# (agents send their own report with the next system inventory)
SCHEMA_COLUMN = "ALTER TABLE system_current ADD COLUMN IF NOT EXISTS cluster jsonb"
BACKFILL_SQL = """
    UPDATE system_current SET cluster = jsonb_build_object(
        'member', true, 'state', 'unknown', 'name', NULL, 'nodes', '[]'::jsonb, 's2d', NULL,
        'error', 'the cluster service (ClusSvc) runs; the agent does not report cluster membership', 'source', 'services')
     WHERE cluster IS NULL
       AND (services->'services' @> '[{"name": "ClusSvc", "state": "Running"}]'::jsonb
            OR services @> '[{"name": "ClusSvc", "state": "Running"}]'::jsonb)
"""


async def ensure_schema(conn) -> None:
    """The column, and once (when it is new) the services signal for the rows that exist"""
    exists = await conn.fetchval("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'system_current' AND column_name = 'cluster'""")
    if exists:
        return
    await conn.execute(SCHEMA_COLUMN)
    await conn.execute(BACKFILL_SQL)

# The agent reported a refused restart (blocked_cluster): the node counts as a cluster node until its next system
# inventory says what it is (an agent report that already blocks stays as it is). $1 node UUID, $2 the refusal.
MARK_FROM_REPORT_SQL = """
    UPDATE system_current SET cluster = jsonb_build_object(
        'member', true, 'state', 'unknown', 'name', NULL, 'nodes', '[]'::jsonb, 's2d', NULL,
        'error', left($2::text, 300), 'source', 'restart_report')
     WHERE node_id = $1::uuid
       AND NOT COALESCE((cluster->>'member')::boolean OR cluster->>'state' IN ('member', 'unknown'), false)
"""
