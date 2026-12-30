"""One person's notices: the bell, the popup and the page Notifications (docs/NOTIFICATIONS.md).

Kinds: a cluster run the person started (cluster_run), a sent alert (alert), installations that wait for a host key approval
(host_key). None of them is copied: each is read from its own table, so it is always right, "waits for you" is gone the moment
somebody confirms, and nothing can be left over. Everybody sees only what they may see: own runs with inventory:read, alerts
with alerts:read, host keys with discovery:push.

Stored per person is only what they did with an entry:
- user_notice_marks: read or removed, for one version of the entry (a new occasion of a run is unread again);
- user_notice_read: "all read up to here", one row instead of one per alert.
Both go with the user, a mark also with its entry (foreign keys). What waits for the person has no mark: it counts until it is
done. Which version was shown as a popup is on the run (cluster_runs.notice_shown), so no tab and no reload shows it twice.

The answer's shape (id, kind, state, version, at, read, shown, data) knows nothing of a kind outside `data`: another kind joins
with its own rows and, in the marks, its own column.
"""
import uuid
from datetime import datetime
from typing import Optional

import alert_notify
import cluster_run as cr
from event_search import like_pattern

READ_PERMISSION = cr.READ_PERMISSION  # who may not see the cluster gets no notice about it
PERMISSIONS = {"cluster_run": READ_PERMISSION, "alert": "alerts:read", "host_key": "discovery:push"}
ENDED_DAYS = 7  # how long the end of a run stays in the bell once it is read; an unread one stays until it is read
MAX_NOTICES = 20
MAX_ALERTS = 10  # the newest alerts in the bell, and as many unread ones
COUNT_UP_TO = 100  # the bell says "9+": it never counts a hundred thousand rows
HOST_KEYS = "host-keys"

SCHEMA = """
CREATE INDEX IF NOT EXISTS idx_cluster_runs_starter ON cluster_runs (started_by_id, finished_at DESC) WHERE started_by_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_alert_history_run ON alert_history ((event_data->>'run_id')) WHERE event_data->>'run_id' IS NOT NULL;
CREATE TABLE IF NOT EXISTS user_notice_marks (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    run_id uuid REFERENCES cluster_runs(id) ON DELETE CASCADE,
    alert_id uuid REFERENCES alert_history(id) ON DELETE CASCADE,
    version text NOT NULL,
    removed boolean NOT NULL DEFAULT false,
    at timestamptz NOT NULL DEFAULT now(),
    CHECK (num_nonnulls(run_id, alert_id) = 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS user_notice_marks_run ON user_notice_marks (run_id, user_id) WHERE run_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS user_notice_marks_alert ON user_notice_marks (alert_id, user_id) WHERE alert_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS user_notice_marks_user ON user_notice_marks (user_id);
"""

# Before the server knew what somebody has read, the bell had the last 10 alerts and the runs of 7 days: only those can still
# be new to the people of an upgraded server (their browser tells which of them they had read)
FIRST_READ = f"""
CREATE TABLE user_notice_read (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    read_before timestamptz NOT NULL
);
INSERT INTO user_notice_read (user_id, read_before)
SELECT u.id, GREATEST(NOW() - INTERVAL '{ENDED_DAYS} days',
                      (SELECT h.created_at FROM alert_history h WHERE h.created_at IS NOT NULL
                        ORDER BY h.created_at DESC OFFSET {MAX_ALERTS} LIMIT 1))
  FROM users u;
"""


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            # two backends that start together: one creates, the other finds it done
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('user_notices'))")
            if not await conn.fetchval("""
                SELECT 1 FROM pg_attribute WHERE attrelid = 'cluster_runs'::regclass AND attname = 'notice_shown' AND NOT attisdropped
            """):
                await conn.execute("ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS notice_shown text")
                # runs that ended before there were notices: no popup about old news
                await conn.execute("UPDATE cluster_runs SET notice_shown = '*' WHERE finished_at IS NOT NULL")
            await conn.execute(SCHEMA)
            if not await conn.fetchval("SELECT to_regclass('user_notice_read')"):
                await conn.execute(FIRST_READ)


# Everything up to here is read: what the person marked with "all", for a new account the day it was made
READ_BEFORE = """COALESCE((SELECT read_before FROM user_notice_read WHERE user_id = $1),
                          (SELECT created_at FROM users WHERE id = $1), '-infinity'::timestamptz)"""

# One row per run the person started and that has something to say. The version names the occasion: each wait is an event of
# its own, a hold has its start. window: waits for the maintenance window, not for a person.
RUNS = """
SELECT r.id, r.cluster_id, r.cluster_name, r.mode, r.state, r.phase, r.position, r.current_step, r.plan, r.stop_detail, r.outcome,
       r.reason, r.reason_t, r.notice_shown, w.at, r.finished_at IS NULL AS waits,
       CASE WHEN r.finished_at IS NOT NULL THEN r.state
            WHEN r.phase = 'held' THEN 'held' ELSE 'waiting' END AS notice,
       CASE WHEN r.finished_at IS NOT NULL THEN 'end'
            WHEN r.phase = 'held' THEN 'held:' || EXTRACT(EPOCH FROM r.held_at)::bigint
            ELSE r.phase || ':' || COALESCE(w.id, 0) END AS version
  FROM cluster_runs r
  LEFT JOIN LATERAL (SELECT e.id, COALESCE(r.finished_at, CASE WHEN r.phase = 'held' THEN r.held_at END, e.at) AS at
                       FROM cluster_run_events e
                      WHERE e.run_id = r.id AND (r.finished_at IS NOT NULL OR r.phase = 'held'
                                                 OR (r.phase = 'confirm' AND e.kind = 'waiting')
                                                 OR (r.phase = 'restart_ok' AND e.kind = 'restart_ok' AND e.result = 'waiting'))
                      ORDER BY e.id DESC LIMIT 1) w ON true
 WHERE r.started_by_id = $1 AND r.mode <> 'pretend'
   AND (r.finished_at IS NOT NULL OR (r.state = 'waiting' AND r.phase IN ('confirm', 'restart_ok', 'held')))
"""
# with what the person did with it: a mark counts only for the version it was made for
MARKED_RUNS = f"""
SELECT n.*, NOT n.waits AND (m.run_id IS NOT NULL OR COALESCE(n.at <= {READ_BEFORE}, true)) AS read
  FROM ({RUNS}) n
  LEFT JOIN user_notice_marks m ON m.run_id = n.id AND m.user_id = $1 AND m.version = n.version AND NOT n.waits
 WHERE m.removed IS NOT TRUE
"""
MARKED_ALERTS = f"""
SELECT h.id, h.event_type, h.event_data, h.created_at AS at,
       m.alert_id IS NOT NULL OR h.created_at <= {READ_BEFORE} AS read
  FROM alert_history h
  LEFT JOIN user_notice_marks m ON m.alert_id = h.id AND m.user_id = $1
 WHERE m.removed IS NOT TRUE AND h.created_at IS NOT NULL
"""
ALERT_VERSION = "1"  # an alert is one occasion


def _run(row) -> dict:
    plan, stop = cr._json(row["plan"]) or [], cr._json(row["stop_detail"]) or {}
    ended = row["notice"] not in ("waiting", "held")
    step = stop.get("step") if ended else "restart_ok" if row["phase"] == "restart_ok" else row["current_step"]
    at = plan[row["position"] - 1].get("name") if row["position"] and row["position"] <= len(plan) else None
    if row["notice"] == "finished":
        step = node = None
    else:  # these wait for every node, not for the first of the plan
        node = stop.get("node") if ended else None if step in ("restart_ok", "stage_install_all", "stage_health_all") else at
    reason_t = cr._json(row["reason_t"])
    return {"id": str(row["id"]), "kind": "cluster_run", "state": row["notice"], "version": row["version"], "at": cr._when(row["at"]),
            "read": row["read"], "shown": row["notice_shown"] in (row["version"], "*"),
            "data": {"runId": str(row["id"]), "clusterId": str(row["cluster_id"]), "cluster": row["cluster_name"], "mode": row["mode"],
                     "node": node, "step": step, "outcome": row["outcome"],
                     "reason": row["reason"] if row["notice"] in ("stopped", "failed") else None,
                     "t": {"reason": reason_t} if reason_t and row["notice"] in ("stopped", "failed") else None}}


def _uuid(value) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _alerts(conn, rows) -> list[dict]:
    """shown: an alert has no popup"""
    alerts = [{**dict(r), "event_data": cr._json(r["event_data"])} for r in rows]
    out = []
    for alert in await alert_notify.with_nodes(conn, alerts):
        data = alert["event_data"] if isinstance(alert["event_data"], dict) else {}
        run, cluster = _uuid(data.get("run_id")), _uuid(data.get("cluster_id"))
        about_run = bool(run and cluster)
        out.append({"id": str(alert["id"]), "kind": "alert", "state": "alert", "version": ALERT_VERSION, "at": cr._when(alert["at"]),
                    "read": alert["read"], "shown": True,
                    "data": {"event": alert["event_type"], "message": str(data["message"]) if data.get("message") else None,
                             "nodeId": alert["node_uuid"], "node": alert["node_name"] or data.get("hostname"),
                             "runId": str(run) if about_run else None, "clusterId": str(cluster) if about_run else None}})
    return out


async def _host_keys(conn) -> Optional[dict]:
    """One entry for all installations that wait for an approval"""
    row = await conn.fetchrow("""
        SELECT count(*) AS n, min(updated_at) AS at, (array_agg(id ORDER BY updated_at))[1] AS first
          FROM client_push_jobs WHERE status = 'awaiting_host_key'
    """)
    if not row["n"]:
        return None
    return {"id": HOST_KEYS, "kind": "host_key", "state": "waiting", "version": str(row["first"]), "at": cr._when(row["at"]),
            "read": False, "shown": True, "data": {"count": row["n"], "jobId": str(row["first"])}}


async def _until(conn, user_id: uuid.UUID, kinds: set) -> Optional[str]:
    """The time of the newest entry of this answer, to the microsecond: "all read" means up to here, so nothing that came
    after it is read unseen"""
    newest = await conn.fetchval("""
        SELECT GREATEST(CASE WHEN $2 THEN (SELECT max(created_at) FROM alert_history) END,
                        CASE WHEN $3 THEN (SELECT max(finished_at) FROM cluster_runs WHERE started_by_id = $1) END)
    """, user_id, "alert" in kinds, "cluster_run" in kinds)
    return newest.isoformat() if newest else None


async def listed(conn, user_id: uuid.UUID, kinds: set) -> dict:
    """The bell: what waits, then the newest entries, and with them the unread ones they would hide - so a count above 0
    always has an entry to click. active: a run of this person is on its way (the page asks more often then)"""
    until = await _until(conn, user_id, kinds)  # first: an alert that comes in between is not covered by it
    waiting, entries, unread, active = [], [], 0, False
    if "host_key" in kinds:
        entry = await _host_keys(conn)
        waiting += [entry] if entry else []
        unread += entry["data"]["count"] if entry else 0
    if "cluster_run" in kinds:
        rows = await conn.fetch(f"""
            SELECT * FROM (
                SELECT x.*, count(*) FILTER (WHERE NOT read) OVER () AS unread, row_number() OVER (ORDER BY waits DESC, at DESC) AS nth,
                       row_number() OVER (PARTITION BY read ORDER BY waits DESC, at DESC) AS nth_unread
                  FROM ({MARKED_RUNS}) x WHERE waits OR NOT read OR at > NOW() - make_interval(days => $2)) y
             WHERE nth <= $3 OR (NOT read AND nth_unread <= $3) ORDER BY nth
        """, user_id, ENDED_DAYS, MAX_NOTICES)
        waiting += [_run(r) for r in rows if r["waits"]]
        entries += [(r["at"], _run(r)) for r in rows if not r["waits"]]
        unread += rows[0]["unread"] if rows else 0
        active = any(r["waits"] for r in rows) or await conn.fetchval("""
            SELECT EXISTS (SELECT 1 FROM cluster_runs WHERE started_by_id = $1 AND finished_at IS NULL AND mode <> 'pretend')
        """, user_id)
    if "alert" in kinds:
        rows = await conn.fetch(f"SELECT * FROM ({MARKED_ALERTS}) a ORDER BY at DESC LIMIT $2", user_id, MAX_ALERTS)
        seen = {r["id"] for r in rows}
        new = await conn.fetch(f"""
            SELECT a.*, count(*) OVER () AS n FROM (
                SELECT * FROM ({MARKED_ALERTS}) x WHERE x.at > {READ_BEFORE} AND NOT x.read ORDER BY x.at DESC LIMIT $2) a
             ORDER BY at DESC LIMIT $3
        """, user_id, COUNT_UP_TO, MAX_ALERTS)
        rows = [*rows, *(r for r in new if r["id"] not in seen)]
        entries += zip((r["at"] for r in rows), await _alerts(conn, rows))
        unread += new[0]["n"] if new else 0
    entries.sort(key=lambda e: e[0].timestamp() if e[0] else 0, reverse=True)
    return {"active": bool(active), "unread": min(unread, COUNT_UP_TO), "until": until, "notices": waiting + [n for _, n in entries]}


async def page(conn, user_id: uuid.UUID, kinds: set, q: str = "", names: tuple = (), unread: bool = False, kind: Optional[str] = None,
               limit: int = 50, offset: int = 0) -> dict:
    """Everything the bell knows, also what is too old for it: what waits first, then the newest. names: the titles that match the
    search in the reader's language, as events ("agent_lost"), "run.<state>" or "host_key" - the server knows no translations"""
    until = await _until(conn, user_id, kinds)
    kinds = kinds & {kind} if kind else kinds
    text = q.replace("\0", "").strip()
    args: list = [user_id, like_pattern(text), list(names)]
    parts = []
    if "cluster_run" in kinds:
        where = """WHERE concat_ws(' ', x.cluster_name, x.reason, x.stop_detail->>'node',
                                   CASE WHEN x.waits THEN x.plan->(x.position - 1)->>'name' END) ILIKE $2
                      OR 'run.' || x.notice = ANY($3::text[])""" if text else ""
        parts.append(f"SELECT 'cluster_run' AS kind, x.id, x.at, x.waits, x.read FROM ({MARKED_RUNS}) x {where}")
    if "alert" in kinds:
        where = ""
        if text:
            # the nodes first: an alert names its node by its UUID or its agent node ID, not by today's hostname
            nodes = await conn.fetch("SELECT id::text AS id, node_id FROM nodes WHERE hostname ILIKE $1", like_pattern(text))
            args.append([name for n in nodes for name in (n["id"], n["node_id"])])
            where = f"""WHERE x.event_type = ANY($3::text[]) OR replace(x.event_type, '_', ' ') ILIKE $2 OR x.event_data->>'message' ILIKE $2
                           OR x.event_data->>'hostname' ILIKE $2 OR x.event_data->>'node' = ANY(${len(args)}::text[])
                           OR x.event_data->>'node_id' = ANY(${len(args)}::text[])"""
        parts.append(f"SELECT 'alert', x.id, x.at, false, x.read FROM ({MARKED_ALERTS}) x {where}")
    host_keys = await _host_keys(conn) if "host_key" in kinds and (not text or "host_key" in names) else None
    total = new = waiting = 0
    keys = []
    if parts:
        every = " UNION ALL ".join(parts)
        used = "AND ($2::text IS NULL OR true) AND ($3::text[] IS NULL OR true)"  # the same arguments with and without a search
        row = await conn.fetchrow(f"""
            SELECT count(*) AS total, count(*) FILTER (WHERE NOT read) AS new, count(*) FILTER (WHERE waits) AS waiting
              FROM ({every}) e(kind, id, at, waits, read) WHERE true {used}
        """, *args)
        total, new, waiting = row["total"], row["new"], row["waiting"]
        skip = max(0, offset - 1) if host_keys else offset
        take = limit - 1 if host_keys and offset == 0 else limit
        keys = await conn.fetch(f"""
            SELECT kind, id FROM ({every}) e(kind, id, at, waits, read) WHERE {"NOT read" if unread else "true"} {used}
             ORDER BY waits DESC, at DESC NULLS LAST, id LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}
        """, *args, take, skip)
    found = {}
    for name, sql in (("cluster_run", MARKED_RUNS), ("alert", MARKED_ALERTS)):
        ids = [k["id"] for k in keys if k["kind"] == name]
        if ids:
            rows = await conn.fetch(f"SELECT * FROM ({sql}) x WHERE x.id = ANY($2::uuid[])", user_id, ids)
            found.update({(name, n["id"]): n for n in ([_run(r) for r in rows] if name == "cluster_run" else await _alerts(conn, rows))})
    if host_keys:
        total, new, waiting = total + 1, new + 1, waiting + 1
    # an entry removed in another tab between the two queries is left out
    notices = ([host_keys] if host_keys and offset == 0 else []) + [found[key] for k in keys if (key := (k["kind"], str(k["id"]))) in found]
    return {"total": new if unread else total, "all": total, "unread": new, "waiting": waiting, "until": until, "notices": notices}


async def mark(conn, user_id: uuid.UUID, kinds: set, items: list[tuple[str, uuid.UUID, str]], remove: bool = False) -> None:
    """Read, or removed from this person's bell. An entry that is not theirs, is gone, waits for them or has moved on to another
    version is left alone: a tab that is behind marks nothing it has not shown."""
    alerts = sorted({i for kind, i, _ in items if kind == "alert"}) if "alert" in kinds else []
    if alerts:
        await conn.execute(f"""
            INSERT INTO user_notice_marks AS m (user_id, alert_id, version, removed)
            SELECT $1, x.id, '{ALERT_VERSION}', $3 FROM ({MARKED_ALERTS}) x WHERE x.id = ANY($2::uuid[]) AND ($3 OR NOT x.read) ORDER BY x.id
            ON CONFLICT (alert_id, user_id) WHERE alert_id IS NOT NULL DO UPDATE SET removed = m.removed OR EXCLUDED.removed, at = NOW()
        """, user_id, alerts, remove)
    runs = sorted({(i, version) for kind, i, version in items if kind == "cluster_run"}) if "cluster_run" in kinds else []
    if runs:
        await conn.execute(f"""
            INSERT INTO user_notice_marks AS m (user_id, run_id, version, removed)
            SELECT $1, x.id, x.version, $4 FROM ({MARKED_RUNS}) x
             WHERE NOT x.waits AND ($4 OR NOT x.read) AND (x.id, x.version) IN (SELECT * FROM unnest($2::uuid[], $3::text[])) ORDER BY x.id
            ON CONFLICT (run_id, user_id) WHERE run_id IS NOT NULL DO UPDATE
               SET version = EXCLUDED.version, at = NOW(), removed = EXCLUDED.removed OR (m.removed AND m.version = EXCLUDED.version)
        """, user_id, [i for i, _ in runs], [v for _, v in runs], remove)


async def opened(conn, user_id: uuid.UUID, kinds: set, run_id: uuid.UUID) -> None:
    """The person has a run's own page open: its end and the alerts about it are read"""
    alerts = await conn.fetch("SELECT id FROM alert_history WHERE event_data->>'run_id' = $1", str(run_id)) if "alert" in kinds else []
    await mark(conn, user_id, kinds, [("cluster_run", run_id, "end"), *(("alert", a["id"], ALERT_VERSION) for a in alerts)])


async def mark_all(conn, user_id: uuid.UUID, until: datetime) -> None:
    """Everything up to this time is read, whatever its number: one row. The single marks it covers are no longer needed"""
    async with conn.transaction():
        before = await conn.fetchval("""
            INSERT INTO user_notice_read AS r (user_id, read_before) VALUES ($1, LEAST($2::timestamptz, NOW()))
            ON CONFLICT (user_id) DO UPDATE SET read_before = GREATEST(r.read_before, EXCLUDED.read_before) RETURNING read_before
        """, user_id, until)
        await conn.execute("""
            DELETE FROM user_notice_marks m USING alert_history h
             WHERE m.user_id = $1 AND NOT m.removed AND h.id = m.alert_id AND h.created_at <= $2
        """, user_id, before)
        await conn.execute("""
            DELETE FROM user_notice_marks m USING cluster_runs r
             WHERE m.user_id = $1 AND NOT m.removed AND r.id = m.run_id AND r.finished_at <= $2
        """, user_id, before)


async def shown(conn, user_id: uuid.UUID, run_id: uuid.UUID, version: str) -> bool:
    """The popup of this version is on screen; False: another tab had it, or it is no longer true"""
    return await conn.fetchval(f"""
        UPDATE cluster_runs SET notice_shown = $3
         WHERE id = $2 AND notice_shown IS DISTINCT FROM $3 AND notice_shown IS DISTINCT FROM '*'
           AND id IN (SELECT n.id FROM ({RUNS}) n WHERE n.version = $3 AND n.id = $2)
        RETURNING true
    """, user_id, run_id, version) is True
