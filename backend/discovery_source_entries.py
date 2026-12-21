"""What deleting a discovery source does to the entries it found (both AD modes, the shared delete endpoint).

An AD entry (one row per objectGUID) keeps the IDs of every AD source that saw it (`discovery_hosts.source_ids`).
Deleting a source removes the entries only it found; an entry another AD source also saw, or one another method
found too (a neighbor or probe entry with the same MAC, IP or host name - the same link the Without agent list
shows), stays and only loses the link to the deleted source. The confirmation shows both counts first
(`delete_impact`); the audit records the counts, never names.
"""

# The AD entries of source $1, and whether something else knows them too.
_CLASSIFIED = """
    SELECT h.id,
           cardinality(array_remove(COALESCE(h.source_ids, '{}'::uuid[]), $1)) > 0
           OR (h.mac IS NOT NULL AND EXISTS (SELECT 1 FROM discovery_hosts o WHERE o.source <> 'ad' AND o.mac = h.mac))
           OR (h.ip IS NOT NULL AND EXISTS (SELECT 1 FROM discovery_hosts o WHERE o.source <> 'ad' AND o.ip = h.ip))
           OR (h.hostname IS NOT NULL AND EXISTS (SELECT 1 FROM discovery_hosts o WHERE o.source <> 'ad'
                                                   AND lower(o.hostname) = lower(h.hostname))) AS shared
      FROM discovery_hosts h
     WHERE h.source = 'ad' AND (h.source_id = $1 OR $1 = ANY(h.source_ids))
"""


async def delete_impact(conn, source_id) -> dict:
    """How many entries deleting the source removes, and how many stay because something else found them too."""
    row = await conn.fetchrow(f"""
        SELECT count(*) FILTER (WHERE NOT shared) AS remove, count(*) FILTER (WHERE shared) AS keep
          FROM ({_CLASSIFIED}) c
    """, source_id)
    return {"remove": row["remove"], "keep": row["keep"]}


async def remove_source_entries(conn, source_id) -> dict:
    """Removes the entries only this source found and unlinks the others; one statement, in the caller's
    transaction (before the source row itself is deleted)."""
    row = await conn.fetchrow(f"""
        WITH classified AS ({_CLASSIFIED}),
        removed AS (
            DELETE FROM discovery_hosts h USING classified c WHERE h.id = c.id AND NOT c.shared RETURNING 1
        ),
        kept AS (
            UPDATE discovery_hosts h SET source_ids = array_remove(h.source_ids, $1),
                   source_id = CASE WHEN h.source_id = $1 THEN (array_remove(h.source_ids, $1))[1] ELSE h.source_id END
              FROM classified c WHERE h.id = c.id AND c.shared RETURNING 1
        )
        SELECT (SELECT count(*) FROM removed) AS removed, (SELECT count(*) FROM kept) AS kept
    """, source_id)
    return {"removed": row["removed"], "kept": row["kept"]}
