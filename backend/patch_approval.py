"""Approval before an installation: one check for every path that installs updates.

Approval works as before - this module only enforces it everywhere:

- Windows: an update (KB) is approved when an entry of the patch catalog with that KB is approved
  and not excluded (Operate -> Patches, `PATCH /patches/catalog/{id}/approve`).
- Linux: a package version is approved for a node by the Linux approval rules (`linux_rules`,
  Operate -> Linux approval rules), recomputed here per node, never taken from the request.
- One node, by hand: a user who may approve (`packages:write`, the permission behind the catalog
  and the Linux rules) can approve the updates of ONE node while installing them
  (`approveForNode: true` in the job's commandData). That is recorded in the audit log as an
  approval; groups, rings, the fleet and scheduled deployments still need the catalog or the rules.
  An excluded update stays excluded.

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


CATALOG_PAGE = "/patches"
LINUX_RULES_PAGE = "/patches/linux-rules"



# Reboot policies of a Windows/Linux install - only what the agents implement.
# user_choice is not offered: no agent implements it (Windows and Linux treated it as no_reboot - a
# deployment meant to restart never did); it comes with the restart experience (notify, postpone, deadline)
REBOOT_POLICIES = ("no_reboot", "schedule", "force")
REBOOT_POLICY_ERROR = "reboot_policy: no_reboot, schedule or force - user_choice (the user decides when to restart) is not supported yet: the agents would not restart at all; it comes with the restart experience"

def refuse(message: str, unapproved: Iterable[str], page: str = CATALOG_PAGE) -> HTTPException:
    """409 with a readable message, the updates that are not approved and the page where they are
    approved (the UI shows all three)."""
    items = list(unapproved)
    return HTTPException(status_code=409, detail={
        "error": "not_approved", "message": message, "unapproved": items[:50], "count": len(items),
        "approve_page": page})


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


def is_definition_update(kb_id, title) -> bool:
    """A Microsoft Defender signature update: offered several times a day and installed by Defender
    itself, so it does not make a node's updates pending in the UI."""
    return kb_id == "KB2267602" or "security intelligence update" in (title or "").lower()


WINDOWS_AVAILABLE_SQL = """
SELECT u.kb_id, u.title, u.update_id, u.category, u.superseded_by FROM node_available_updates u
 WHERE u.node_id = $1::uuid AND u.kb_id IS NOT NULL"""


async def windows_install_selection(conn, node_uuid: str, include_definitions: bool, include_drivers: bool) -> tuple:
    """What "Install updates" installs on a Windows node: (the available updates it wants, the approved KB IDs among
    them). Never automatically: a superseded update (the newer one is installed), a driver where the node's setting
    excludes them, a Defender signature update unless asked, an update that is installed and only waits for the node's
    restart (the search still offers it). Shared by the fleet install and the cluster run's plan."""
    import pending_restart  # it imports this module
    available = await conn.fetch(WINDOWS_AVAILABLE_SQL, node_uuid)
    if available:
        waiting = set(await pending_restart.installed_waiting(conn, node_uuid))
        available = [r for r in available if (r["kb_id"] or "").upper() not in waiting]
    wanted = [r for r in available if (include_definitions or not is_definition_update(r["kb_id"], r["title"]))
              and not r["superseded_by"] and (include_drivers or r["category"] != "driver")]
    # the shared approval check: only approved KBs go into the payload
    unapproved = set(await unapproved_kbs(conn, list(dict.fromkeys(r["kb_id"] for r in wanted))))
    return wanted, list(dict.fromkeys(r["kb_id"] for r in wanted if r["kb_id"] not in unapproved))


async def require_approved_kbs(conn, kb_ids: list) -> None:
    missing = await unapproved_kbs(conn, kb_ids)
    if missing:
        raise refuse(f"Not approved: {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}. "
                     "Approve them under Operate -> Patches first.", missing)


async def unapproved_catalog_ids(conn, patch_ids: list) -> list:
    """Like require_approved_catalog_ids, but returns what is not approved instead of refusing it
    (unknown entries are still 400)."""
    try:
        return await require_approved_catalog_ids(conn, patch_ids) and []
    except HTTPException as e:
        if e.status_code == 409:
            return list(e.detail["unapproved"])
        raise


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
                     "Approve them under Operate -> Patches first.", missing)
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


def _pending_versions(details: list) -> list:
    """Every pending, not excluded version of the node ({"name", "version"}, named like
    linux_rules.install_packages) - what one-node approval may install."""
    open_rows = [r for r in details if not r["excluded"]]
    per_name: dict = {}
    for r in open_rows:
        per_name.setdefault(r["package"], set()).add(r["arch"])
    out = []
    for r in open_rows:
        name = r["package"]
        if len(per_name[name]) > 1 and r["arch"] not in ("", "all") and ":" not in name and "." not in name:
            name = f"{name}:{r['arch']}"
        out.append({"name": name, "version": r["version"]})
    return out


async def package_manager(conn, node_uuid: str) -> Optional[str]:
    """The node's Linux package manager, as its last update list said (None when unknown)."""
    row = await conn.fetchrow(linux_rules.NODE_INFO, [node_uuid])
    return row["package_manager"] if row else None


async def _pacman_payload(conn, data: dict, node_uuid: str, requested: Optional[list], approve: bool) -> tuple:
    """pacman upgrades the whole system (`pacman -Syu`, Arch supports no partial upgrades; the agent
    refuses a package list): everything pending is installed or nothing. So the request becomes
    `{"all": true}` when every pending update is approved - by the rules, or for this node by the
    request - and is refused otherwise; an excluded package cannot be held back on Arch."""
    details = await linux_details(conn, node_uuid)
    pending = _pending_versions(details)
    excluded = [f"{r['package']} {r['version']}" for r in details if r["excluded"]]
    if not details:
        raise refuse("No pending update of this node is known - search for updates first.", [], LINUX_RULES_PAGE)
    if excluded:
        raise refuse(f"pacman upgrades the whole system at once, and {len(excluded)} pending update(s) are excluded "
                     f"by the Linux approval rules: {', '.join(excluded[:10])}{' ...' if len(excluded) > 10 else ''}.",
                     excluded, LINUX_RULES_PAGE)
    approved = {(a["name"], a["version"]) for a in linux_approved(details)}
    missing = [f"{a['name']} {a['version']}" for a in pending if (a["name"], a["version"]) not in approved]
    if requested is not None:
        # a list naming every pending package is the same as all; fewer cannot be installed
        asked = {item if isinstance(item, str) else item["name"] for item in requested}
        if not asked >= {a["name"] for a in pending} and not asked >= {_base(a["name"]) for a in pending}:
            raise HTTPException(status_code=400, detail=(
                "pacman upgrades the whole system at once (Arch supports no partial upgrades): "
                'install all pending updates ({"all": true})'))
    if missing and not approve:
        raise refuse(f"pacman upgrades the whole system at once: {len(missing)} of {len(pending)} pending updates "
                     "are not approved by the Linux approval rules (Operate -> Linux approval rules) - approve all "
                     "of them, or approve them for this node.", missing, LINUX_RULES_PAGE)
    data.pop("packages", None)
    data["all"] = True
    return data, (missing if approve else [])


async def checked_install_payload(conn, command_data: Any, node_uuid: Optional[str],
                                  can_approve: bool = False) -> tuple:
    """The patch_install payload of a job, with every update checked against its approval, and the
    updates approved for this node by the request (empty unless `approveForNode`).

    Windows (`kb_ids` and/or catalog entry IDs in `patches`): every one must be approved.
    Linux (`packages` or `{"all": true}`, one node only - approval rules are per node): the request
    is replaced by the approved versions it names (`all`: every approved version); 409 when one is
    not approved or nothing is.
    `approveForNode: true` (one node, a user with `can_approve`): what is not approved is approved for
    this node instead of refused - Linux: the pending versions (an excluded one stays excluded)."""
    if not isinstance(command_data, dict):
        raise HTTPException(status_code=400, detail="commandData: an object")
    data = dict(command_data)
    approve = data.pop("approveForNode", False)
    if approve not in (True, False):
        raise HTTPException(status_code=400, detail="approveForNode: true or false")
    if approve and node_uuid is None:
        raise HTTPException(status_code=400, detail="approveForNode: only for one node (targetType device)")
    if approve and not can_approve:
        raise HTTPException(status_code=403, detail="Approving updates for a node needs packages:write")
    if ("kb_ids" in data or "patches" in data) and ("packages" in data or "all" in data):
        raise HTTPException(status_code=400, detail="commandData: Windows and Linux update selections cannot be combined")
    approved_here: list = []
    if "kb_ids" in data or "patches" in data:
        if "kb_ids" in data:
            data["kb_ids"] = string_list(data["kb_ids"], "kb_ids")
            if approve:
                approved_here += await unapproved_kbs(conn, data["kb_ids"])
            else:
                await require_approved_kbs(conn, data["kb_ids"])
        if "patches" in data:
            data["patches"] = string_list(data["patches"], "patches")
            if approve:
                approved_here += await unapproved_catalog_ids(conn, data["patches"])
            else:
                await require_approved_catalog_ids(conn, data["patches"])
        return data, approved_here
    if "packages" in data or "all" in data:
        requested = _linux_request(data)
        if node_uuid is None:
            raise HTTPException(status_code=400, detail=(
                "Linux updates are approved per node: install them on one node, or on several with "
                "Operate -> Fleet updates"))
        if await package_manager(conn, node_uuid) == "pacman":
            return await _pacman_payload(conn, data, node_uuid, requested, approve)
        if approve:
            details = await linux_details(conn, node_uuid)
            approved, available = linux_approved(details), _pending_versions(details)
        else:
            approved = available = await approved_linux_packages(conn, node_uuid)
        if requested is None:
            if not available:
                raise refuse("No update of this node is approved by the Linux approval rules "
                             "(Operate -> Linux approval rules).", [], LINUX_RULES_PAGE)
            install = available
        else:
            install, missing = match_linux_request(requested, available)
            if missing:
                why = ("not pending or excluded" if approve
                       else "not approved by the Linux approval rules (Operate -> Linux approval rules)")
                raise refuse(f"{why[0].upper()}{why[1:]}: {', '.join(missing[:10])}"
                             f"{' ...' if len(missing) > 10 else ''}.", missing, LINUX_RULES_PAGE)
        if approve:
            already = {(a["name"], a["version"]) for a in approved}
            approved_here = [f"{a['name']} {a['version']}" for a in install if (a["name"], a["version"]) not in already]
        data.pop("all", None)
        data["packages"] = install
        return data, approved_here
    raise HTTPException(status_code=400, detail='commandData: "kb_ids" or "patches" (Windows), "packages" or "all" (Linux)')
