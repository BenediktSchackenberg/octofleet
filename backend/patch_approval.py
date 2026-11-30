"""Approval before an installation: one check for every path that installs updates.

Approval works as before - this module only enforces it everywhere:

- Windows: an update (KB) is approved when an entry of the patch catalog with that KB is approved
  and not excluded (Patches -> Catalog, `PATCH /patches/catalog/{id}/approve`).
- Linux: a package version is approved for a node by the Linux approval rules (`linux_rules`),
  recomputed here per node, never taken from the request.

Used by `POST /patches/fleet/install` (which already installed only approved updates),
`POST /patches/deployments`, `POST /patches/explorer/deploy` and patch installations created with
`POST /jobs` (the node page). An unapproved update is refused with 409 and the list of what is not
approved - nothing is installed silently in its place.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from fastapi import HTTPException

import linux_rules

MAX_ITEMS = 500

APPROVED_KBS_SQL = """
    SELECT DISTINCT kb_id FROM patch_catalog
     WHERE kb_id = ANY($1::text[]) AND is_approved AND NOT COALESCE(is_excluded, false)
"""


def refuse(message: str, unapproved: Iterable[str]) -> HTTPException:
    """409 with a readable message and the updates that are not approved (the UI shows both)."""
    items = list(unapproved)
    return HTTPException(status_code=409, detail={
        "error": "not_approved", "message": message, "unapproved": items[:50], "count": len(items)})


def string_list(value: Any, field: str, limit: int = MAX_ITEMS) -> list:
    """A nonempty list of nonempty strings (duplicates removed, order kept); 400 otherwise."""
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
        raise HTTPException(status_code=400, detail=f"{field}: a nonempty list of strings")
    unique = list(dict.fromkeys(v.strip() for v in value))
    if len(unique) > limit:
        raise HTTPException(status_code=400, detail=f"{field}: at most {limit} entries")
    if any(len(v) > 200 for v in unique):
        raise HTTPException(status_code=400, detail=f"{field}: entries of at most 200 characters")
    return unique


async def unapproved_kbs(conn, kb_ids: list) -> list:
    """The KB IDs that have no approved, not excluded catalog entry (unknown KBs included)."""
    approved = {r["kb_id"] for r in await conn.fetch(APPROVED_KBS_SQL, kb_ids)}
    return [kb for kb in kb_ids if kb not in approved]


async def require_approved_kbs(conn, kb_ids: list) -> None:
    missing = await unapproved_kbs(conn, kb_ids)
    if missing:
        raise refuse(f"Not approved: {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}. "
                     "Approve the updates under Patches -> Catalog first.", missing)


async def require_approved_catalog_ids(conn, patch_ids: list) -> list:
    """Catalog entry IDs (UUIDs) that must all exist and be approved; returns their KB IDs."""
    try:
        ids = [str(uuid.UUID(p)) for p in patch_ids]
    except ValueError:
        raise HTTPException(status_code=400, detail="patches: catalog entry IDs (UUIDs)") from None
    rows = await conn.fetch("""
        SELECT id::text AS id, kb_id, title, is_approved AND NOT COALESCE(is_excluded, false) AS approved
          FROM patch_catalog WHERE id = ANY($1::uuid[])""", ids)
    found = {r["id"]: r for r in rows}
    unknown = [p for p in ids if p not in found]
    if unknown:
        raise HTTPException(status_code=400, detail=f"patches: unknown catalog entries: {', '.join(unknown[:5])}")
    missing = [found[p]["kb_id"] or found[p]["title"] or p for p in ids if not found[p]["approved"]]
    if missing:
        raise refuse(f"Not approved: {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}. "
                     "Approve the updates under Patches -> Catalog first.", missing)
    return [found[p]["kb_id"] for p in ids if found[p]["kb_id"]]


async def linux_details(conn, node_uuid: str) -> list:
    """The node's pending Linux updates with their approval (linux_rules.NODE_DETAIL)."""
    return await conn.fetch(linux_rules.NODE_DETAIL, None, None, [node_uuid])


def linux_approved(details: list, now: Optional[datetime] = None) -> list:
    """The versions the Linux approval rules approve now ({"name", "version"}), as
    `POST /patches/fleet/install` installs them."""
    return linux_rules.install_packages(details, now or datetime.now(timezone.utc))


async def approved_linux_packages(conn, node_uuid: str) -> list:
    return linux_approved(await linux_details(conn, node_uuid))


def _base(name: str) -> str:
    """apt's name:arch -> name"""
    return name.split(":", 1)[0]


def match_linux_request(requested: list, approved: list) -> tuple:
    """(packages to install, not approved). A plain name stands for its approved version(s) - never a
    newer one that arrived after the approval; {"name", "version"} must be approved exactly."""
    install, missing = [], []
    for item in requested:
        if isinstance(item, str):
            hits = [a for a in approved if item in (a["name"], _base(a["name"]))]
            (install.extend(hits) if hits else missing.append(item))
        else:
            name, version = item["name"], item["version"]
            hits = [a for a in approved if name in (a["name"], _base(a["name"])) and a["version"] == version]
            (install.extend(hits) if hits else missing.append(f"{name} {version}"))
    unique = list({(a["name"], a["version"]): a for a in install}.values())
    return unique, missing


def _linux_request(data: dict) -> Optional[list]:
    """The packages asked for, None for {"all": true}; 400 for anything else (as the Linux agent:
    `all` and `packages` together are invalid)."""
    if data.get("all") not in (None, True, False) or (data.get("all") is True and "packages" in data):
        raise HTTPException(status_code=400, detail='commandData: {"all": true} or "packages", not both')
    if data.get("all") is True:
        return None
    packages = data.get("packages")
    if not isinstance(packages, list) or not packages or len(packages) > MAX_ITEMS:
        raise HTTPException(status_code=400, detail=f'commandData: {{"all": true}} or 1-{MAX_ITEMS} "packages"')
    for p in packages:
        ok = (isinstance(p, str) and 0 < len(p) <= 200) or (
            isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("version"), str)
            and 0 < len(p["name"]) <= 200 and 0 < len(p["version"]) <= 200)
        if not ok:
            raise HTTPException(status_code=400, detail='packages: names or {"name", "version"}')
    return packages


async def checked_install_payload(conn, command_data: Any, node_uuid: Optional[str]) -> dict:
    """The patch_install payload of a job, with every update checked against its approval.

    Windows (`kb_ids` and/or catalog entry IDs in `patches`): every one must be approved.
    Linux (`packages` or `{"all": true}`, one node only - approval rules are per node): the request
    is replaced by the approved versions it names (`all`: every approved version); 409 when one is
    not approved or nothing is."""
    if not isinstance(command_data, dict):
        raise HTTPException(status_code=400, detail="commandData: an object")
    data = dict(command_data)
    if "kb_ids" in data or "patches" in data:
        if "kb_ids" in data:
            data["kb_ids"] = string_list(data["kb_ids"], "kb_ids")
            await require_approved_kbs(conn, data["kb_ids"])
        if "patches" in data:
            data["patches"] = string_list(data["patches"], "patches")
            await require_approved_catalog_ids(conn, data["patches"])
        return data
    if "packages" in data or "all" in data:
        requested = _linux_request(data)
        if node_uuid is None:
            raise HTTPException(status_code=400, detail=(
                "Linux updates are approved per node: install them on one node, or on several with "
                "Patches -> Updates"))
        approved = await approved_linux_packages(conn, node_uuid)
        if requested is None:
            if not approved:
                raise refuse("No update of this node is approved by the Linux approval rules "
                             "(Patches -> Updates -> Approval rules).", [])
            install = approved
        else:
            install, missing = match_linux_request(requested, approved)
            if missing:
                raise refuse(f"Not approved by the Linux approval rules: {', '.join(missing[:10])}"
                             f"{' ...' if len(missing) > 10 else ''}.", missing)
        data.pop("all", None)
        data["packages"] = install
        return data
    raise HTTPException(status_code=400, detail='commandData: "kb_ids" or "patches" (Windows), "packages" or "all" (Linux)')
