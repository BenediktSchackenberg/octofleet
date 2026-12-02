"""Task-scoped credentials for machines that have not enrolled an agent yet."""

import hashlib
import hmac

from fastapi import HTTPException, Request

from app.core.config import settings


def token_for_task(task_id) -> str:
    # A task UUID is random and the server secret is never returned to the boot client.
    message = f"octofleet-provisioning-v1:{task_id}".encode("ascii")
    return hmac.new(settings.JWT_SECRET.encode("utf-8"), message, hashlib.sha256).hexdigest()


def require_provisioning_token(request: Request) -> str:
    """Accept a header for callbacks and a URL token for iPXE/NoCloud."""
    token = (request.headers.get("X-Provisioning-Token")
             or request.query_params.get("token")
             or request.path_params.get("token"))
    if not token:
        raise HTTPException(401, "Provisioning task token required")
    return token


def verify_provisioning_token(task, token: str) -> None:
    if str(task["status"]) in {"completed", "failed"}:
        raise HTTPException(403, "Provisioning task is closed")
    if not hmac.compare_digest(token_for_task(task["id"]), token):
        raise HTTPException(403, "Invalid provisioning task token")
