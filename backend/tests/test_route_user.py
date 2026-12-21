"""Who did it: what a request creates records the signed-in user (auth.creator: the user name, "api" for an API key),
taken from the user the auth dependency returns - never from request.state and never from the request body.

Found 2026-12-21: eight routes read request.state.user, which nothing sets, so every patch deployment, fleet search
and install, explorer install, scan and verify and every Linux update rule said created_by "system"; seven more took
the creator from the body (createdBy / assignedBy / requestedBy / approvedBy / rejectedBy: services, service classes,
package deployments, packages, monitoring profiles, retention policies, legal holds, group members - the Add devices
dialog always sent "admin" -, content snapshots and promotion requests, their approvals and rejections: one user could
approve a promotion several times under different names), and the UI audit log took its actor from the body."""
import inspect
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
WHO_FROM_BODY = re.compile(
    r"""\.get\(["'](createdBy|created_by|assignedBy|assigned_by|approvedBy|approved_by|requestedBy|requested_by|rejectedBy|rejected_by|actor)["']""")


def _code_lines():
    for p in BACKEND.rglob("*.py"):
        if "tests" in p.parts:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            yield f"{p.relative_to(BACKEND)}:{n}", line


def test_no_code_reads_a_user_from_request_state():
    hits = [where for where, line in _code_lines() if "request.state" in line and "user" in line]
    assert hits == [], hits


def test_no_route_takes_who_from_the_request_body():
    hits = [where for where, line in _code_lines() if WHO_FROM_BODY.search(line)]
    assert hits == [], hits


def test_the_routes_that_record_who_take_it_from_the_signed_in_user():
    import main
    from auth import CurrentUser
    from routers import (
        content_lifecycle,
        deployments,
        groups,
        linux_rules,
        monitoring_mgmt,
        packages_mgmt,
        patch_explorer,
        patches,
        services_mgmt,
    )
    routes = (patches.create_patch_deployment, patches.fleet_search, patches.fleet_install,
              patch_explorer.explorer_deploy, patch_explorer.trigger_patch_scan, patch_explorer.verify_deployment,
              linux_rules.create_linux_rule, linux_rules.update_linux_rule,
              services_mgmt.create_service_class, services_mgmt.create_service, deployments.create_deployment,
              groups.add_device_groups, main.create_monitoring_profile, main.create_retention_policy,
              main.create_legal_hold, content_lifecycle.create_snapshot, content_lifecycle.request_promotion,
              content_lifecycle.approve_promotion_request, content_lifecycle.reject_promotion_request,
              packages_mgmt.create_package, monitoring_mgmt.create_monitoring_profile)
    for fn in routes:
        params = list(inspect.signature(fn).parameters)
        param = inspect.signature(fn).parameters.get("user")
        assert param is not None and param.annotation is CurrentUser, fn.__name__
        # FastAPI resolves the dependencies in this order: the permission first, then the database (else a
        # missing database answers 503 before a missing permission answers 403)
        assert "db" not in params or params.index("user") < params.index("db"), fn.__name__
        assert "creator(user)" in inspect.getsource(fn), fn.__name__
    # the UI audit log: the actor is the signed-in user's id
    src = inspect.getsource(main.create_ui_audit_event)
    assert inspect.signature(main.create_ui_audit_event).parameters["user"].annotation is CurrentUser
    assert '""", user.id, data.get("action")' in src


def test_the_creator_is_the_user_name_or_api_for_an_api_key():
    from auth import CurrentUser, creator
    assert creator(CurrentUser(id="1", username="anna", permissions=[])) == "anna"
    assert creator(CurrentUser(id="2", username="ci key", permissions=[], via_api_key=True)) == "api"
