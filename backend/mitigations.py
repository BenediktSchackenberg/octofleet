"""Mitigations: CVEs a node has mitigated, from definitions (data) evaluated against the facts its agent reports.

A CVE without a fix - or before the fix is installed - is open on every node it applies to. Vendors publish
mitigations; admins put others in place. A definition says which CVEs a check mitigates; a node whose facts pass
the check has those CVEs mitigated (node_cve_mitigations): the findings view leaves them out
(msrc_products.NOT_MITIGATED), the node lists them apart with their evidence, and they are open again as soon as
the check fails (the next report). Installing the fix closes them as before.

Definitions come from:
- microsoft_em: Microsoft's Exchange Emergency Mitigation (EM) table, synced daily from Microsoft's page
  (https://learn.microsoft.com/exchange/exchange-emergency-mitigation-service: mitigation ID, CVEs, versions) -
  a new EM mitigation works without a code change;
- custom: checks an admin defines in the console (Vulnerabilities -> Mitigations) for what no feed covers.

Check kinds (`check.kind`), evaluated here against facts the agents already report:
- exchange_em {id}: the Exchange server reports the EM mitigation as applied (Get-ExchangeServer
  MitigationsApplied, e.g. "M2.1.0" for "M2") and not blocked. An IIS URL Rewrite mitigation also needs its
  effective EEMS rule; without the EM state, that rule counts by itself;
- iis_rewrite_rule {path, direction, fields, conditions}: an enabled URL Rewrite rule IIS applies to the Exchange
  site's application `path` does what the mitigation does - `fields` compared exactly (as Microsoft's EOMT does),
  each of `conditions` ({input, pattern, negate}) among the rule's or its precondition's conditions (without case);
  whoever applied it and whatever its name;
- service {name, startMode, state}: a Windows service (the services inventory) is in that start mode / state
  (e.g. the Print Spooler disabled). Evaluated in SQL, so a change reaches 10,000 nodes in one query.
"""
import asyncio
import html
import json
import logging
import os
import re
from typing import Iterable, Optional

import httpx

log = logging.getLogger(__name__)

EM_PAGE = ("https://learn.microsoft.com/en-us/exchange/plan-and-deploy/post-installation-tasks/"
           "security-best-practices/exchange-emergency-mitigation-service")
SYNC_ENABLED = os.environ.get("MSRC_SYNC", "on").strip().lower() not in ("off", "0", "false", "no")
SYNC_INTERVAL_SECONDS = 24 * 3600
RETRY_SECONDS = 3600
START_DELAY_SECONDS = 90
KINDS = ("exchange_em", "iis_rewrite_rule", "service")
CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,}\b")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS mitigation_definitions (
        id SERIAL PRIMARY KEY, key TEXT NOT NULL UNIQUE, source TEXT NOT NULL, title TEXT NOT NULL,
        cves TEXT[] NOT NULL, "check" JSONB NOT NULL, note TEXT, source_url TEXT, versions TEXT,
        enabled BOOLEAN NOT NULL DEFAULT TRUE, created_by TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # the Exchange server's last report (shown on the node page; the checks read it)
    """CREATE TABLE IF NOT EXISTS node_exchange_facts (
        node_id UUID PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE, build TEXT, mitigation_service TEXT,
        em JSONB, rewrite JSONB, rewrite_error TEXT, reported_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # CVEs a node has mitigated, with the evidence (definition, what was found)
    """CREATE TABLE IF NOT EXISTS node_cve_mitigations (
        node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE, cve_id TEXT NOT NULL,
        definition_key TEXT NOT NULL, evidence JSONB NOT NULL, since TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (node_id, cve_id))""",
    "CREATE INDEX IF NOT EXISTS idx_node_cve_mitigations_definition ON node_cve_mitigations (definition_key)",
    """CREATE TABLE IF NOT EXISTS mitigation_sync_state (
        source TEXT PRIMARY KEY, checked_at TIMESTAMPTZ, ok BOOLEAN, error TEXT, definitions INT)""",
]


async def ensure_schema(conn) -> None:
    for statement in SCHEMA:
        await conn.execute(statement)


# --- checks --------------------------------------------------------------------------------------

def _id_matches(entry: str, mitigation_id: str) -> bool:
    """"M2.1.0" is a version of "M2"; "M21" is not."""
    entry, mitigation_id = entry.strip().upper(), mitigation_id.strip().upper()
    return entry == mitigation_id or entry.startswith(mitigation_id + ".")


def check_exchange_em(check: dict, facts: dict) -> Optional[dict]:
    mid = str(check.get("id") or "")
    if not mid:
        return None
    em = facts.get("em") or {}
    blocked = [b for b in em.get("blocked") or [] if isinstance(b, str) and _id_matches(b, mid)]
    if blocked:
        return None
    rule_evidence = _em_rewrite_rule(facts, mid)
    applied = em.get("applied")
    if isinstance(applied, list):
        hit = next((a for a in applied if isinstance(a, str) and _id_matches(a, mid)), None)
        if not hit or (check.get("implementation") == "iis_rewrite" and not rule_evidence):
            return None
        return {"applied": hit, "read_at": em.get("read_at"), **(rule_evidence or {})}
    # The EM state was not read: use the effective rule the EM service wrote for it.
    return rule_evidence


def _em_rewrite_rule(facts: dict, mid: str) -> Optional[dict]:
    for path in facts.get("rewrite") or []:
        if not isinstance(path, dict):
            continue
        preconditions = {p.get("name") for p in path.get("preConditions") or [] if isinstance(p, dict)}
        for direction in ("inbound", "outbound"):
            for rule in (path or {}).get(direction) or []:
                if not isinstance(rule, dict):
                    continue
                name = str((rule or {}).get("name") or "")
                parts = name.split(" ")
                if len(parts) < 2 or parts[0] != "EEMS" or not _id_matches(parts[1], mid) or rule.get("enabled") is False:
                    continue
                action = rule.get("actionType") or RULE_DEFAULTS[direction]["actionType"]
                if action == "None" or (action == "Rewrite" and not (rule.get("actionValue") or rule.get("actionUrl"))):
                    continue
                if rule.get("preCondition") and rule["preCondition"] not in preconditions:
                    continue
                return {"rule": name, "path": path.get("path")}
    return None


# IIS's schema defaults of attributes the agent reports as written
RULE_DEFAULTS = {"outbound": {"actionType": "Rewrite"}, "inbound": {"actionType": "None"}}


def check_iis_rewrite_rule(check: dict, facts: dict) -> Optional[dict]:
    direction = check.get("direction") if check.get("direction") in ("inbound", "outbound") else "outbound"
    want_path = str(check.get("path") or "/").lower()
    fields = check.get("fields") if isinstance(check.get("fields"), dict) else {}
    wanted = [(str(c.get("input") or "").lower(), str(c.get("pattern") or "").lower(), bool(c.get("negate")))
              for c in check.get("conditions") or [] if isinstance(c, dict)]
    for path in facts.get("rewrite") or []:
        if not isinstance(path, dict) or str(path.get("path") or "").lower() != want_path:
            continue
        pre = {p.get("name"): p for p in path.get("preConditions") or [] if isinstance(p, dict)}
        for rule in path.get(direction) or []:
            if not isinstance(rule, dict) or rule.get("enabled") is False:
                continue
            values = {**RULE_DEFAULTS[direction], **{k: v for k, v in rule.items() if v is not None}}
            if any(values.get(k) != v for k, v in fields.items()):
                continue
            have = rule.get("conditions") or []
            if rule.get("preCondition"):
                if rule["preCondition"] not in pre:
                    continue
                have = have + (pre[rule["preCondition"]].get("conditions") or [])
            have = {(str(c.get("input") or "").lower(), str(c.get("pattern") or "").lower(), bool(c.get("negate")))
                    for c in have if isinstance(c, dict)}
            if all(w in have for w in wanted):
                return {"rule": rule.get("name"), "path": path.get("path")}
    return None


FACT_CHECKS = {"exchange_em": check_exchange_em, "iis_rewrite_rule": check_iis_rewrite_rule}


def validate(definition: dict) -> Optional[str]:
    """Why a custom definition cannot be stored (None: it can)."""
    cves = definition.get("cves")
    if not isinstance(cves, list) or not cves or not all(isinstance(c, str) and CVE_RE.fullmatch(c.strip()) for c in cves):
        return "cves: one or more CVE IDs"
    if not str(definition.get("title") or "").strip():
        return "title missing"
    check = definition.get("check")
    if not isinstance(check, dict) or check.get("kind") not in KINDS:
        return f"check.kind: one of {', '.join(KINDS)}"
    kind = check["kind"]
    if kind == "exchange_em" and (not isinstance(check.get("id"), str) or not check["id"].strip()):
        return "check.id: the EM mitigation ID (e.g. M2)"
    if kind == "service":
        if not isinstance(check.get("name"), str) or not check["name"].strip():
            return "check.name: the service name"
        if any(value is not None and (not isinstance(value, str) or not value.strip())
               for value in (check.get("startMode"), check.get("state"))):
            return "check.startMode and check.state: text values"
        if not (check.get("startMode") or check.get("state")):
            return "check.startMode or check.state"
    if kind == "iis_rewrite_rule":
        if not isinstance(check.get("path"), str) or not check["path"].startswith("/"):
            return "check.path: the application path (/owa)"
        if check.get("direction") not in ("inbound", "outbound"):
            return "check.direction: inbound or outbound"
        fields, conditions = check.get("fields", {}), check.get("conditions", [])
        allowed_fields = {"name", "matchUrl", "serverVariable", "actionType", "actionValue", "actionUrl",
                          "statusCode", "preCondition"}
        if not isinstance(fields, dict) or any(k not in allowed_fields or not isinstance(v, str) or not v
                                                   for k, v in fields.items()):
            return "check.fields: rule fields with nonempty text values"
        if not isinstance(conditions, list) or any(
            not isinstance(c, dict) or not isinstance(c.get("input"), str) or not c["input"] or
            not isinstance(c.get("pattern"), str) or not c["pattern"] or
            ("negate" in c and not isinstance(c["negate"], bool)) for c in conditions
        ):
            return "check.conditions: conditions with input and pattern"
        if not fields and not conditions:
            return "check.fields or check.conditions"
    return None


# --- evaluation ----------------------------------------------------------------------------------

DEFINITIONS_SQL = """SELECT key, source, title, cves, "check", source_url FROM mitigation_definitions
    WHERE enabled ORDER BY (source = 'microsoft_em') DESC, id"""

# Nodes whose services inventory passes a service check ($1 name, $2 start mode, $3 state; $4 nodes or NULL)
SERVICE_NODES_SQL = """
    SELECT sc.node_id FROM system_current sc
    WHERE ($4::uuid[] IS NULL OR sc.node_id = ANY($4::uuid[])) AND jsonb_typeof(sc.services -> 'services') = 'array'
      AND EXISTS (SELECT 1 FROM jsonb_array_elements(sc.services -> 'services') s
                  WHERE lower(s ->> 'name') = lower($1)
                    AND ($2::text IS NULL OR lower(s ->> 'startMode') = lower($2))
                    AND ($3::text IS NULL OR lower(s ->> 'state') = lower($3)))"""


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def desired(conn, node_ids: Optional[list]) -> dict:
    """{node_id: {cve: (definition_key, evidence)}} for the given nodes (None: all), first definition wins."""
    result: dict = {}
    definitions = [dict(r) for r in await conn.fetch(DEFINITIONS_SQL)]
    if not definitions:
        return result
    def put(node, definition, detail):
        evidence = {"definition": definition["key"], "source": definition["source"], "title": definition["title"],
                    "kind": _json(definition["check"]).get("kind"), "source_url": definition["source_url"], **detail}
        for cve in definition["cves"]:
            result.setdefault(node, {}).setdefault(cve, (definition["key"], evidence))
    fact_defs = [d for d in definitions if _json(d["check"]).get("kind") in FACT_CHECKS]
    if fact_defs:
        rows = await conn.fetch("""SELECT node_id, em, rewrite FROM node_exchange_facts
            WHERE $1::uuid[] IS NULL OR node_id = ANY($1::uuid[])""", node_ids)
        for row in rows:
            facts = {"em": _json(row["em"]), "rewrite": _json(row["rewrite"])}
            for d in fact_defs:
                check = _json(d["check"])
                detail = FACT_CHECKS[check["kind"]](check, facts)
                if detail:
                    put(row["node_id"], d, detail)
    for d in definitions:
        check = _json(d["check"])
        if check.get("kind") != "service":
            continue
        for row in await conn.fetch(SERVICE_NODES_SQL, check.get("name"), check.get("startMode") or None,
                                    check.get("state") or None, node_ids):
            put(row["node_id"], d, {"service": check.get("name"), "startMode": check.get("startMode"), "state": check.get("state")})
    return result


async def recompute(conn, node_ids: Optional[Iterable] = None) -> list:
    """Bring node_cve_mitigations up to date for the nodes (None: all); returns the nodes whose rows changed (the
    caller marks them for the vulnerability cache, or `apply` does)."""
    ids = None if node_ids is None else list(node_ids)
    want = await desired(conn, ids)
    have: dict = {}
    for r in await conn.fetch("""SELECT node_id, cve_id, definition_key, evidence FROM node_cve_mitigations
            WHERE $1::uuid[] IS NULL OR node_id = ANY($1::uuid[])""", ids):
        have.setdefault(r["node_id"], {})[r["cve_id"]] = (r["definition_key"], _json(r["evidence"]))
    changed = []
    for node in set(want) | set(have):
        new, old = want.get(node, {}), have.get(node, {})
        if new == old:
            continue
        changed.append(node)
        gone = [c for c in old if c not in new]
        if gone:
            await conn.execute("DELETE FROM node_cve_mitigations WHERE node_id = $1 AND cve_id = ANY($2::text[])", node, gone)
        added = [(node, c, k, json.dumps(e)) for c, (k, e) in new.items() if c not in old or old[c] != new[c]]
        if added:
            await conn.executemany("""INSERT INTO node_cve_mitigations (node_id, cve_id, definition_key, evidence)
                VALUES ($1, $2, $3, $4::jsonb)
                ON CONFLICT (node_id, cve_id) DO UPDATE SET definition_key = EXCLUDED.definition_key,
                    evidence = EXCLUDED.evidence""", added)
    return changed


async def apply(conn, node_ids: Optional[Iterable] = None) -> int:
    """recompute and mark the changed nodes for the vulnerability cache (their counts)."""
    import vulnerability_cache
    changed = await recompute(conn, node_ids)
    if changed:
        await vulnerability_cache.mark_nodes(conn, changed)
    return len(changed)


async def service_checks_exist(conn) -> bool:
    return await conn.fetchval("""SELECT EXISTS (SELECT 1 FROM mitigation_definitions
        WHERE enabled AND "check" ->> 'kind' = 'service')""")


# --- the agent's report ----------------------------------------------------------------------------

def _limited_rewrite(rewrite) -> Optional[list]:
    if not isinstance(rewrite, list):
        return None
    paths = []
    for path in rewrite[:100]:
        if isinstance(path, dict) and isinstance(path.get("path"), str):
            paths.append({"path": path["path"][:300],
                          **{k: [x for x in path.get(k) or [] if isinstance(x, dict)][:200]
                             for k in ("inbound", "outbound", "preConditions")}})
    return paths


async def store_exchange(conn, node_id, facts) -> bool:
    """Store an Exchange server's reported facts and update its mitigations; returns whether they changed. `facts`
    None: the agent reported no Exchange (uninstalled)."""
    if not isinstance(facts, dict):
        await conn.execute("DELETE FROM node_exchange_facts WHERE node_id = $1", node_id)
        return bool(await recompute(conn, [node_id]))
    def text(key, limit=200):
        value = facts.get(key)
        return value[:limit] if isinstance(value, str) else None
    em = None
    if any(k in facts for k in ("mitigationsApplied", "mitigationsBlocked", "mitigationsError")):
        em = {"enabled": facts.get("mitigationsEnabled"),
              "applied": [a for a in facts.get("mitigationsApplied") or [] if isinstance(a, str)][:100]
              if isinstance(facts.get("mitigationsApplied"), list) else None,
              "blocked": [b for b in facts.get("mitigationsBlocked") or [] if isinstance(b, str)][:100],
              "read_at": text("mitigationsReadAt", 40), "error": text("mitigationsError", 300)}
    await conn.execute("""INSERT INTO node_exchange_facts AS f (node_id, build, mitigation_service, em, rewrite,
            rewrite_error, reported_at) VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6, NOW())
        ON CONFLICT (node_id) DO UPDATE SET build = EXCLUDED.build, mitigation_service = EXCLUDED.mitigation_service,
            em = EXCLUDED.em, rewrite = EXCLUDED.rewrite, rewrite_error = EXCLUDED.rewrite_error, reported_at = NOW()""",
        node_id, text("build", 50), text("mitigationService", 50), json.dumps(em) if em else None,
        json.dumps(_limited_rewrite(facts.get("rewrite"))), text("rewriteError", 300))
    return bool(await recompute(conn, [node_id]))


# --- Microsoft's EM table --------------------------------------------------------------------------

def _table_cell(row: list[str], columns: dict, name: str) -> str:
    index = columns[name]
    return row[index] if index is not None and index < len(row) else ""


def parse_em_table(page: str) -> list[dict]:
    """Microsoft's EM page -> the mitigations with CVEs: [{id, cves, description, lowest, highest}] (PING1 and
    other rows without a CVE are left out). The table is the one whose header names "Mitigation ID"."""
    found = []
    for table in re.findall(r"<table.*?</table>", page, re.S | re.I):
        rows = [[html.unescape(re.sub(r"<[^>]+>", " ", c)).split() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S | re.I)]
                for r in re.findall(r"<tr.*?</tr>", table, re.S | re.I)]
        rows = [[" ".join(words) for words in row] for row in rows]
        if not rows or not any("mitigation id" in h.lower() for h in rows[0]):
            continue
        head = [h.lower() for h in rows[0]]
        col = {name: next((i for i, h in enumerate(head) if name in h), None)
               for name in ("mitigation id", "description", "lowest", "highest")}
        for row in rows[1:]:
            mid = _table_cell(row, col, "mitigation id").strip()
            description = _table_cell(row, col, "description")
            cves = sorted(set(CVE_RE.findall(description)))
            if mid and cves:
                found.append({"id": mid, "cves": cves, "description": description,
                              "lowest": _table_cell(row, col, "lowest"),
                              "highest": _table_cell(row, col, "highest")})
    return found


async def store_em(conn, mitigations: list[dict]) -> int:
    """Replace the microsoft_em definitions with the table's (kept when the table comes back empty: a page that
    changed its layout must not drop them silently - the sync state says so)."""
    if not mitigations:
        return 0
    keys = []
    for m in mitigations:
        key = f"em:{m['id']}"
        keys.append(key)
        await conn.execute("""INSERT INTO mitigation_definitions (key, source, title, cves, "check", source_url, versions, created_by)
            VALUES ($1, 'microsoft_em', $2, $3, $4::jsonb, $5, $6, 'Microsoft')
            ON CONFLICT (key) DO UPDATE SET title = EXCLUDED.title, cves = EXCLUDED.cves, "check" = EXCLUDED."check",
                source_url = EXCLUDED.source_url, versions = EXCLUDED.versions, updated_at = NOW()
            WHERE (mitigation_definitions.title, mitigation_definitions.cves, mitigation_definitions."check",
                   mitigation_definitions.versions) IS DISTINCT FROM (EXCLUDED.title, EXCLUDED.cves, EXCLUDED."check", EXCLUDED.versions)""",
            key, f"Exchange EM {m['id']}: {m['description']}"[:500], m["cves"],
            json.dumps({"kind": "exchange_em", "id": m["id"],
                        **({"implementation": "iis_rewrite"} if "url rewrite" in m["description"].lower() else {})}), EM_PAGE,
            f"from {m['lowest']} to {m['highest']}"[:500])
    await conn.execute("DELETE FROM mitigation_definitions WHERE source = 'microsoft_em' AND NOT (key = ANY($1::text[]))", keys)
    return len(keys)


async def import_em_page(pool, page: str) -> dict:
    mitigations = parse_em_table(page)
    async with pool.acquire() as conn, conn.transaction():
        count = await store_em(conn, mitigations)
        error = None if mitigations else "No mitigation table with CVEs found on Microsoft's page"
        await conn.execute("""INSERT INTO mitigation_sync_state (source, checked_at, ok, error, definitions)
            VALUES ('microsoft_em', NOW(), $1, $2, $3) ON CONFLICT (source) DO UPDATE SET checked_at = NOW(),
            ok = EXCLUDED.ok, error = EXCLUDED.error, definitions = EXCLUDED.definitions""", bool(mitigations), error, count)
        changed = await apply(conn, None) if mitigations else 0
    return {"definitions": count, "nodes_changed": changed, "error": error}


async def sync_em(pool) -> dict:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0), follow_redirects=True,
                                     headers={"User-Agent": "Octofleet"}) as client:
            response = await client.get(EM_PAGE)
            response.raise_for_status()
            return await import_em_page(pool, response.text)
    except Exception as error:
        async with pool.acquire() as conn:
            await conn.execute("""INSERT INTO mitigation_sync_state (source, checked_at, ok, error)
                VALUES ('microsoft_em', NOW(), FALSE, $1) ON CONFLICT (source) DO UPDATE SET checked_at = NOW(),
                ok = FALSE, error = EXCLUDED.error""", str(error)[:300])
        raise


async def worker(pool) -> None:
    """Daily sync of Microsoft's EM table (off with MSRC_SYNC=off, like the MSRC sync)."""
    if not SYNC_ENABLED:
        log.info("Exchange EM mitigation sync disabled (MSRC_SYNC=off)")
        return
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        delay = SYNC_INTERVAL_SECONDS
        try:
            result = await sync_em(pool)
            log.info("Exchange EM mitigations: %s definitions, %s nodes changed", result["definitions"], result["nodes_changed"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Exchange EM mitigation sync failed")
            delay = RETRY_SECONDS
        await asyncio.sleep(delay)


# --- reading -------------------------------------------------------------------------------------

async def node_mitigated(conn, node_id) -> list[dict]:
    """The node's mitigated CVEs that would be open without the mitigation (the fix not installed), worst first."""
    import msrc_products
    if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM node_cve_mitigations WHERE node_id = $1)", node_id):
        return []
    rows = await conn.fetch(f"""
        SELECT m.cve_id, m.evidence, m.since, f.severity, f.cvss_score, f.description, f.product, f.node_build
        FROM node_cve_mitigations m
        JOIN LATERAL (SELECT * FROM ({msrc_products.FINDINGS_WITH_MITIGATED_SQL}) f
                      WHERE f.node_id = m.node_id AND f.cve_id = m.cve_id
                      ORDER BY f.cvss_score DESC NULLS LAST LIMIT 1) f ON TRUE
        WHERE m.node_id = $1 ORDER BY f.cvss_score DESC NULLS LAST, m.cve_id""", node_id)
    return [{"cve_id": r["cve_id"], "severity": r["severity"],
             "cvss_score": float(r["cvss_score"]) if r["cvss_score"] is not None else None,
             "description": r["description"], "product": r["product"], "node_build": r["node_build"],
             "evidence": _json(r["evidence"]), "since": r["since"].isoformat() if r["since"] else None} for r in rows]


async def list_definitions(conn) -> dict:
    rows = await conn.fetch("""SELECT d.*, (SELECT COUNT(*) FROM node_cve_mitigations m WHERE m.definition_key = d.key) AS findings,
            (SELECT COUNT(DISTINCT m.node_id) FROM node_cve_mitigations m WHERE m.definition_key = d.key) AS nodes
        FROM mitigation_definitions d ORDER BY (d.source = 'microsoft_em') DESC, d.id""")
    state = await conn.fetchrow("SELECT * FROM mitigation_sync_state WHERE source = 'microsoft_em'")
    return {"definitions": [{"id": r["id"], "key": r["key"], "source": r["source"], "title": r["title"], "cves": list(r["cves"]),
                             "check": _json(r["check"]), "note": r["note"], "source_url": r["source_url"], "versions": r["versions"],
                             "enabled": r["enabled"], "created_by": r["created_by"],
                             "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
                             "nodes": r["nodes"]} for r in rows],
            "microsoft_em": {"checked_at": state["checked_at"].isoformat() if state and state["checked_at"] else None,
                             "ok": state["ok"] if state else None, "error": state["error"] if state else None,
                             "definitions": state["definitions"] if state else None, "sync_enabled": SYNC_ENABLED}}
