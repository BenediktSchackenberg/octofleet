"""Settings -> Discovery -> Trusted host keys: every trust decision about SSH host keys in one list.

Two tables hold them: `client_push_host_keys`, the key pinned per target (approved by hand in the dialog, or by an
imported known_hosts line or a trusted host CA when a job ran), and `client_push_known_hosts`, the imported lines
(host keys, @cert-authority, @revoked). The list is their union, paged on the server: search by host or address,
fingerprint or who approved it; filters by source and key type; sorted by date or by last use. At 10,000 hosts a
search reads the two tables once (an ILIKE over some 10,000 short rows, a few milliseconds); paging and sorting use
the indexes on the dates.

- **Forget** removes the decision: the next push to that host asks again (or an imported line decides).
- **Revoke** refuses the key everywhere: it becomes an @revoked entry (hosts *), and its pins and host lines go.
  A job that meets the key stops with "was refused".
Both for one row or many (at most BULK_MAX), audited as client_push.forget_host_key / client_push.revoke_host_key
with the hosts and fingerprints - no user data beyond the acting user's id of the audit entry itself.
"""
from __future__ import annotations

import ipaddress
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Client push"], dependencies=[Depends(verify_api_key)])

BULK_MAX = 500
SOURCES = ("hand", "first_use", "sshfp", "imported", "ca", "revoked")
SORTS = {"date": "t.at DESC, t.key", "last_used": "t.last_used_at DESC NULLS LAST, t.at DESC, t.key",
         "host": "lower(t.hosts), t.key"}
MISMATCH_DAYS = 7


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        # a pinned key gets an id of its own (actions name rows by it) and both tables when a job last relied on them
        await conn.execute("""
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS id uuid NOT NULL DEFAULT gen_random_uuid();
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS last_used_at timestamptz;
            ALTER TABLE client_push_known_hosts ADD COLUMN IF NOT EXISTS last_used_at timestamptz;
            CREATE UNIQUE INDEX IF NOT EXISTS client_push_host_keys_id_idx ON client_push_host_keys (id);
            CREATE INDEX IF NOT EXISTS client_push_host_keys_approved_idx ON client_push_host_keys (approved_at DESC);
            CREATE INDEX IF NOT EXISTS client_push_known_hosts_created_idx ON client_push_known_hosts (created_at DESC);
        """)


# one row per decision; `pinned`: the key this server pins for one host (else an imported line)
TRUST = """
    SELECT 'pin:' || k.id AS key, true AS pinned,
           CASE WHEN k.approved_by = 'known_hosts' THEN 'imported' WHEN k.approved_by LIKE 'host CA%' THEN 'ca'
                WHEN k.approved_by LIKE 'SSHFP%' THEN 'sshfp' WHEN k.approved_by = 'first use' THEN 'first_use'
                ELSE 'hand' END AS source,
           k.hostname AS hosts, split_part(k.public_key, ' ', 1) AS key_type, k.fingerprint,
           CASE WHEN k.approved_by = 'known_hosts' OR k.approved_by LIKE 'host CA%' OR k.approved_by LIKE 'SSHFP%'
                     OR k.approved_by = 'first use' THEN NULL ELSE k.approved_by END AS by,
           k.approved_at AS at, k.last_used_at
      FROM client_push_host_keys k
    UNION ALL
    SELECT 'entry:' || e.id, false, CASE e.kind WHEN 'host' THEN 'imported' WHEN 'ca' THEN 'ca' ELSE 'revoked' END,
           e.hosts, e.key_type, e.fingerprint, e.created_by, e.created_at, e.last_used_at
      FROM client_push_known_hosts e"""


def search_text(search: str | None) -> str | None:
    """A whole IPv4/IPv6 address in the form hosts are stored in (compressed); anything else as typed"""
    text = (search or "").strip()
    if not text:
        return None
    try:
        return ipaddress.ip_address(text.strip("[]")).compressed
    except ValueError:
        return text


def row_out(row) -> dict:
    return {"key": row["key"], "pinned": row["pinned"], "source": row["source"], "hosts": row["hosts"],
            "keyType": row["key_type"], "fingerprint": row["fingerprint"], "by": row["by"], "at": row["at"],
            "lastUsedAt": row["last_used_at"]}


@router.get("/client-push/host-keys")
async def list_host_keys(search: str | None = None, source: str | None = None, key_type: str | None = None,
                         sort: str = "date", limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                         db: asyncpg.Pool = Depends(get_db),
                         _user: CurrentUser = Depends(require_user_permission("settings:read"))):
    if source and source not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    if sort not in SORTS:
        raise HTTPException(400, f"sort: one of {', '.join(SORTS)}")
    conditions, args = [], []
    text = search_text(search)
    if text:
        args.append(text)
        conditions.append(f"(t.hosts ILIKE '%' || ${len(args)} || '%' OR t.fingerprint ILIKE '%' || ${len(args)} || '%'"
                          f" OR t.by ILIKE '%' || ${len(args)} || '%')")
    if source:
        args.append(source)
        conditions.append(f"t.source = ${len(args)}")
    if key_type:
        args.append(key_type)
        conditions.append(f"t.key_type = ${len(args)}")
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    args += [limit, offset]
    async with db.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT t.*, count(*) OVER () AS total FROM ({TRUST}) t {where}
             ORDER BY {SORTS[sort]} LIMIT ${len(args) - 1} OFFSET ${len(args)}""", *args)
        total = rows[0]["total"] if rows else await conn.fetchval(f"SELECT count(*) FROM ({TRUST}) t {where}", *args[:-2])
        types = [r["key_type"] for r in await conn.fetch(f"SELECT DISTINCT key_type FROM ({TRUST}) t ORDER BY 1")]
    return {"total": total, "rows": [row_out(row) for row in rows], "keyTypes": types}


@router.get("/client-push/host-keys/summary")
async def host_keys_summary(db: asyncpg.Pool = Depends(get_db),
                            _user: CurrentUser = Depends(require_user_permission("settings:read"))):
    """The card on Settings -> Discovery and the line on the Client push page: counts per source, and the jobs a
    key mismatch stopped in the last MISMATCH_DAYS days"""
    async with db.acquire() as conn:
        counts = dict(await conn.fetch(f"SELECT t.source, count(*) FROM ({TRUST}) t GROUP BY t.source"))
        stopped = await conn.fetchval(f"""
            SELECT count(*) FROM client_push_jobs
             WHERE step = 'host_key_mismatch' AND updated_at > now() - interval '{MISMATCH_DAYS} days'""")
    return {"counts": {source: counts.get(source, 0) for source in SOURCES}, "total": sum(counts.values()),
            "mismatchJobs": stopped, "mismatchDays": MISMATCH_DAYS}


class HostKeyAction(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=BULK_MAX)


def split_keys(keys: list[str]) -> tuple[list[UUID], list[UUID]]:
    pins, entries = [], []
    for key in keys:
        kind, _, value = key.partition(":")
        try:
            (pins if kind == "pin" else entries if kind == "entry" else None).append(UUID(value))
        except (AttributeError, ValueError):
            raise HTTPException(400, f"not a host key row: {key[:80]}") from None
    return pins, entries


async def chosen(conn, pins: list[UUID], entries: list[UUID]) -> list[dict]:
    rows = await conn.fetch("""
        SELECT 'pin' AS table_name, id, hostname AS hosts, split_part(public_key, ' ', 1) AS key_type,
               split_part(public_key, ' ', 2) AS key_base64, fingerprint, NULL AS kind
          FROM client_push_host_keys WHERE id = ANY($1::uuid[])
        UNION ALL
        SELECT 'entry', id, hosts, key_type, key_base64, fingerprint, kind FROM client_push_known_hosts WHERE id = ANY($2::uuid[])
    """, pins, entries)
    return [dict(row) for row in rows]


def audit_details(rows: list[dict]) -> dict:
    return {"count": len(rows), "hosts": [r["hosts"] for r in rows[:50]],
            "fingerprints": sorted({r["fingerprint"] for r in rows})[:50]}


@router.post("/client-push/host-keys/forget")
async def forget_host_keys(body: HostKeyAction, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("nodes:push"))):
    """Forget decisions: the next push to such a host asks again (unless another imported line decides). Forgetting
    an @revoked entry takes the refusal back."""
    pins, entries = split_keys(body.keys)
    async with db.acquire() as conn, conn.transaction():
        rows = await chosen(conn, pins, entries)
        await conn.execute("DELETE FROM client_push_host_keys WHERE id = ANY($1::uuid[])", pins)
        await conn.execute("DELETE FROM client_push_known_hosts WHERE id = ANY($1::uuid[])", entries)
        await log_audit(conn, user.id, "client_push.forget_host_key", "client_push_host_key", None, audit_details(rows))
    return {"forgotten": len(rows)}


@router.post("/client-push/host-keys/revoke")
async def revoke_host_keys(body: HostKeyAction, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("nodes:push"))):
    """Refuse keys everywhere: each becomes an @revoked entry; the pins and host lines with that key, and a revoked
    host CA's entry, are removed. A job that meets the key stops ("was refused"), it never asks for a click."""
    pins, entries = split_keys(body.keys)
    async with db.acquire() as conn, conn.transaction():
        rows = [r for r in await chosen(conn, pins, entries) if r["kind"] != "revoked"]
        keys = sorted({r["key_base64"] for r in rows})
        for row in {r["key_base64"]: r for r in rows}.values():
            await conn.execute("""
                INSERT INTO client_push_known_hosts (kind, hosts, key_type, key_base64, fingerprint, created_by)
                VALUES ('revoked', '*', $1, $2, $3, $4) ON CONFLICT (kind, hosts, key_base64) DO NOTHING
            """, row["key_type"], row["key_base64"], row["fingerprint"], user.username)
        await conn.execute("DELETE FROM client_push_host_keys WHERE split_part(public_key, ' ', 2) = ANY($1::text[])", keys)
        await conn.execute("DELETE FROM client_push_known_hosts WHERE kind IN ('host', 'ca') AND key_base64 = ANY($1::text[])", keys)
        await log_audit(conn, user.id, "client_push.revoke_host_key", "client_push_host_key", None, audit_details(rows))
    return {"revoked": len(keys)}


async def mark_used(conn, target: str, via: str | None = None, key_base64: str | None = None) -> None:
    """A job relied on the pin of `target` (and, when an imported line or a host CA approved it, on that entry)"""
    await conn.execute("UPDATE client_push_host_keys SET last_used_at = now() WHERE hostname = $1", target)
    if via == "known_hosts" and key_base64:
        await conn.execute("UPDATE client_push_known_hosts SET last_used_at = now() WHERE kind = 'host' AND key_base64 = $1",
                           key_base64)
    elif via and via.startswith("host CA"):
        await conn.execute("UPDATE client_push_known_hosts SET last_used_at = now() WHERE kind = 'ca' AND position(fingerprint in $1) > 0",
                           via)
