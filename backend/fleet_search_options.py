"""The options of a bulk update search (Operate -> Fleet updates -> Search for updates), applied per node.

The node page offers three options for one search; the bulk search offers the same ones for all ticked nodes,
and the server decides for each node whether an option applies - the way the node page enables its tick boxes:

- `ignore_access_policy`: only where "Turn off access to all Windows Update features" is set (the node's last
  search was blocked, pinned to WSUS or made despite it); elsewhere there is nothing to ignore and it is left out
  without a note. Needs an agent that honors it (agent_capabilities.can_search_microsoft_update).
- `include_drivers`: "Include drivers this time"; not while the policy blocks the search and is not ignored.
- `compare_microsoft_update`: "Also search Microsoft Update (ignores WSUS)"; only on a node whose last search went
  to WSUS, with a capable agent, and not while the policy keeps it off Microsoft Update.

A node where a ticked option does not apply is searched without it, and the answer says which option and why
(`limited`: not_windows, agent_too_old, not_wsus, policy) - nothing is left out silently.
"""
import agent_capabilities

OPTIONS = ("ignore_access_policy", "include_drivers", "compare_microsoft_update")
SEARCH_TIMEOUT = 1500    # the agent's limit for a search (s), as on the node page
COMPARE_TIMEOUT = 2700   # the search and the Microsoft Update comparison in what is left of 45 min

# the job's name, as the node page names it
_NAME_PARTS = {"ignore_access_policy": "despite the Windows Update policy", "include_drivers": "with drivers",
               "compare_microsoft_update": "also Microsoft Update"}


def wanted(data: dict) -> set[str]:
    """The options ticked in the request (true only, anything else: off)."""
    return {o for o in OPTIONS if isinstance(data, dict) and data.get(o) is True}


def with_blocked_status(policy, blocked_at) -> dict:
    """Use a later blocked automatic scan alongside the last successful scan's policy.

    A blocked automatic scan preserves the last useful scan and its policy. Its separate
    ``blocked_at`` field must still limit fleet search options until a search succeeds.
    """
    result = dict(policy) if isinstance(policy, dict) else {}
    if blocked_at is not None:
        result["blocked"] = True
    return result


def for_node(options: set[str], *, windows: bool, source: str | None, policy, capabilities) -> tuple[dict, list[dict]]:
    """The patch_scan payload for one node and the ticked options it does not get ({option, reason})."""
    payload: dict = {"timeout": SEARCH_TIMEOUT}
    if not options:
        return payload, []
    if not windows:
        return payload, [{"option": o, "reason": "not_windows"} for o in OPTIONS if o in options]
    policy = policy if isinstance(policy, dict) else {}
    capable = agent_capabilities.can_search_microsoft_update(capabilities)
    access = policy.get("blocked") is True or policy.get("online_blocked") is True or policy.get("policy_overridden") is True
    limited = []
    anyway = False
    if "ignore_access_policy" in options and access:
        if capable:
            anyway = True
            payload["ignore_access_policy"] = True
        else:
            limited.append({"option": "ignore_access_policy", "reason": "agent_too_old"})
    if "include_drivers" in options:
        if policy.get("blocked") is True and not anyway:
            limited.append({"option": "include_drivers", "reason": "policy"})
        else:
            payload["include_drivers"] = True
    if "compare_microsoft_update" in options:
        reason = ("not_wsus" if source != "wsus" else "agent_too_old" if not capable
                  else "policy" if access and not anyway else None)
        if reason:
            limited.append({"option": "compare_microsoft_update", "reason": reason})
        else:
            payload["compare_microsoft_update"] = True
            payload["timeout"] = COMPARE_TIMEOUT
    return payload, limited


def job_name(payload: dict) -> str:
    parts = [_NAME_PARTS[o] for o in OPTIONS if payload.get(o) is True]
    return f"Search for updates ({', '.join(parts)})" if parts else "Search for updates"
