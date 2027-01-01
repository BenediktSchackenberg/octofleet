"""
RBAC Authentication & Authorization Module
"""
import hashlib
from datetime import datetime, timedelta
from typing import List, Optional
from uuid import UUID

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.core.config import settings

# Config - Use centralized settings
JWT_SECRET = settings.JWT_SECRET
JWT_ALGORITHM = settings.JWT_ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.ACCESS_TOKEN_EXPIRE_MINUTES
REFRESH_TOKEN_EXPIRE_DAYS = settings.REFRESH_TOKEN_EXPIRE_DAYS


# ============== Models ==============

class UserCreate(BaseModel):
    username: str
    email: Optional[str] = None
    password: str
    display_name: Optional[str] = None

class UserUpdate(BaseModel):
    email: Optional[str] = None
    display_name: Optional[str] = None
    is_active: Optional[bool] = None

class UserResponse(BaseModel):
    id: str
    username: str
    email: Optional[str]
    display_name: Optional[str]
    is_active: bool
    is_superuser: bool
    created_at: datetime
    last_login: Optional[datetime]
    roles: List[str] = []
    must_change_password: bool = False

class LoginRequest(BaseModel):
    username: str
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse

class RoleCreate(BaseModel):
    name: str
    description: Optional[str] = None
    permissions: List[str] = []

class RoleResponse(BaseModel):
    id: str
    name: str
    description: Optional[str]
    permissions: List[str]
    is_system: bool
    created_at: datetime

class APIKeyCreate(BaseModel):
    name: str
    expires_days: Optional[int] = None
    scopes: Optional[List[str]] = None  # Default to ["agent"] if not specified

class APIKeyResponse(BaseModel):
    id: str
    name: str
    key: Optional[str] = None  # Only shown on creation
    created_at: datetime
    expires_at: Optional[datetime]
    last_used: Optional[datetime]
    is_active: bool


# ============== Password Hashing ==============

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()

def verify_password(password: str, hashed: str) -> bool:
    # bcrypt 5 rejects inputs over 72 bytes; older versions truncated them.
    # New passwords are limited by the password policy, but legacy hashes must still verify.
    return bcrypt.checkpw(password.encode()[:72], hashed.encode())

def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


# ============== JWT ==============

def create_access_token(user_id: str, username: str, permissions: List[str], session_version: int = 0) -> str:
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": user_id,
        "username": username,
        "permissions": permissions,
        "session_version": session_version,
        "exp": expire,
        "type": "access"
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def create_refresh_token(user_id: str) -> str:
    expire = datetime.utcnow() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": user_id,
        "exp": expire,
        "type": "refresh"
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


# ============== Auth Dependencies ==============

security = HTTPBearer(auto_error=False)

class CurrentUser:
    def __init__(self, id: str, username: str, permissions: List[str], is_superuser: bool = False,
                 via_api_key: bool = False):
        self.id = id
        self.username = username
        self.permissions = permissions
        self.is_superuser = is_superuser
        # True when the request authenticated with an API key (X-API-Key): username is then the key's name
        self.via_api_key = via_api_key
    
    def has_permission(self, permission: str) -> bool:
        if self.is_superuser or "*" in self.permissions:
            return True
        # Check exact match or wildcard
        resource = permission.split(":")[0]
        return permission in self.permissions or f"{resource}:*" in self.permissions


async def revoke_user_sessions(conn, user_id: UUID):
    """Use in the same transaction as a role assignment change."""
    await conn.execute("UPDATE users SET session_version = session_version + 1 WHERE id = $1", user_id)


async def revoke_role_sessions(conn, role_id: UUID):
    """Invalidate permission snapshots before changing or deleting a role."""
    await conn.execute("""UPDATE users SET session_version = session_version + 1
                          WHERE id IN (SELECT user_id FROM user_roles WHERE role_id = $1)""", role_id)


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security)
) -> Optional[CurrentUser]:
    """
    Get current user from JWT token or API key.
    Returns None if no auth provided (for backwards compatibility).
    """
    # Check for API key header first (backwards compatible)
    api_key = request.headers.get("X-API-Key")
    if api_key and not credentials:
        # Import centralized API key
        from dependencies import API_KEY
        # Check against centralized key
        if api_key == API_KEY:
            # The agent key: every managed machine stores it, so it gets the agent's permissions
            # only (inventory, job polls and results), never administrative ones.
            from dependencies import _permissions_for_scopes
            return CurrentUser(
                id="system",
                username="system",
                permissions=_permissions_for_scopes(["agent"]),
                is_superuser=False,
                via_api_key=True,
            )
        # Check api_keys table in DB
        try:
            from dependencies import _permissions_for_scopes, get_pool
            pool = get_pool()
            if pool:
                key_hash = hash_api_key(api_key)
                async with pool.acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT id, user_id, name, scopes FROM api_keys WHERE key_hash = $1 AND is_active = true AND (expires_at IS NULL OR expires_at > NOW())",
                        key_hash
                    )
                    if row:
                        scopes = list(row["scopes"]) if row["scopes"] else ["agent"]
                        scoped_permissions = _permissions_for_scopes(scopes)
                        if row["user_id"]:
                            owner = await conn.fetchrow(
                                "SELECT is_active, is_superuser FROM users WHERE id = $1", row["user_id"]
                            )
                            if not owner or not owner["is_active"]:
                                return None
                            roles = await conn.fetch("""
                                SELECT r.name, r.permissions FROM roles r
                                JOIN user_roles ur ON ur.role_id = r.id WHERE ur.user_id = $1
                            """, row["user_id"])
                            role_names = [role["name"] for role in roles]
                            db_permissions = {role["name"]: list(role["permissions"])
                                              for role in roles if role["permissions"]}
                            owner_permissions = (["*"] if owner["is_superuser"] else
                                                 get_permissions_for_roles(role_names, db_permissions))
                            owner_user = CurrentUser(str(row["user_id"]), row["name"],
                                                     owner_permissions, owner["is_superuser"])
                            if "*" in scoped_permissions:
                                permissions = owner_permissions
                            else:
                                permissions = [p for p in scoped_permissions if owner_user.has_permission(p)]
                        else:
                            # Legacy unowned keys may only act as agents.
                            if set(scopes) != {"agent"}:
                                return None
                            permissions = _permissions_for_scopes(["agent"])
                        if not permissions:
                            return None
                        return CurrentUser(
                            id=str(row["user_id"]) if row["user_id"] else "system",
                            username=row["name"],
                            permissions=permissions,
                            is_superuser="*" in permissions,
                            via_api_key=True,
                        )
        except Exception:
            pass
        return None
    
    # Check JWT
    if credentials:
        payload = decode_token(credentials.credentials)
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        try:
            user_id = UUID(payload["sub"])
        except (KeyError, ValueError, TypeError):
            raise HTTPException(status_code=401, detail="Invalid token subject")
        from dependencies import get_pool
        pool = get_pool()
        if pool is None:
            raise HTTPException(status_code=503, detail="Database unavailable")
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT session_version, is_active, must_change_password, password_changed_at FROM users WHERE id = $1", user_id
            )
            if row and row["is_active"]:
                from password_policy import load_policy, password_expired
                forced = row["must_change_password"] or password_expired(row["password_changed_at"], await load_policy(conn))
                if forced and request.url.path not in (
                    "/api/v1/auth/me", "/api/v1/auth/me/password", "/api/v1/auth/logout",
                    "/api/v1/auth/password-rules",
                ):
                    raise HTTPException(status_code=403, detail="Password change required")
        if not row or not row["is_active"] or row["session_version"] != payload.get("session_version", 0):
            raise HTTPException(status_code=401, detail="Session expired")
        return CurrentUser(
            id=str(user_id),
            username=payload["username"],
            permissions=payload.get("permissions", []),
            is_superuser="*" in payload.get("permissions", [])
        )
    
    return None


async def require_auth(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Require authentication."""
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"}
        )
    return user


def require_permission(permission: str):
    """Decorator to require specific permission."""
    async def permission_checker(user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if not user.has_permission(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission}"
            )
        return user
    return permission_checker



def creator(user: CurrentUser) -> str:
    """Who created something a request makes (created_by, assigned_by): the signed-in user's name, "api" for an API key.
    Always from the user the auth dependency returns, never from the request body."""
    return "api" if user.via_api_key else user.username


def require_user_permission(permission: str):
    """Require a user identity with a permission, rejecting the shared agent key."""
    async def permission_checker(user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.id == "system":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="This action requires a user account")
        if not user.has_permission(permission):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Permission denied: {permission}")
        return user
    return permission_checker


def require_admin():
    """Require an admin: a user account (not the shared agent key) that is a superuser or holds every permission (the
    admin role). For the few overrides only an admin may use, e.g. an install on a cluster node outside its
    maintenance window (cluster_window.force)."""
    async def admin_checker(user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.id == "system":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="This action requires a user account")
        if not (user.is_superuser or "*" in (user.permissions or [])):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only")
        return user
    return admin_checker


def require_user_permissions(*permissions: str):
    """Require a user identity with every one of the permissions, rejecting the shared agent key.

    For routes that need two rights at once, e.g. settings that make nodes run commands
    (settings:write to change the setting, jobs:create because the nodes then run it)."""
    async def permission_checker(user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.id == "system":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="This action requires a user account")
        for permission in permissions:
            if not user.has_permission(permission):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                    detail=f"Permission denied: {permission}")
        return user
    return permission_checker


def require_any_user_permission(*permissions: str):
    """Require a user identity with at least one of the permissions, rejecting the shared agent key: for a list of several
    kinds where each kind has its own permission (the bell)."""
    async def permission_checker(user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.id == "system":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="This action requires a user account")
        if not any(user.has_permission(p) for p in permissions):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Permission denied: requires one of {permissions}")
        return user
    return permission_checker


def require_any_permission(*permissions: str):
    """Decorator to require any of the specified permissions."""
    async def permission_checker(user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        for perm in permissions:
            if user.has_permission(perm):
                return user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission denied: requires one of {permissions}"
        )
    return permission_checker


# ============== Role Permissions Lookup ==============

ROLE_PERMISSIONS = {
    "admin": ["*"],
    "operator": [
        "nodes:read", "nodes:write", "nodes:assign", "nodes:reboot", "discovery:read",
        "inventory:read", "hardware:read", "vulnerabilities:read",
        "groups:read", "groups:write",
        "jobs:read", "jobs:create", "jobs:execute", "jobs:cancel",
        "packages:read", "packages:write", "packages:deploy",
        "deployments:read", "deployments:write",
        "alerts:read", "alerts:write",
        "eventlog:read", "compliance:read",
        "settings:read",
        "reports:read", "reports:write", "query:execute"
    ],
    "viewer": [
        "nodes:read", "discovery:read", "groups:read", "jobs:read", "packages:read",
        "inventory:read", "hardware:read", "vulnerabilities:read",
        "deployments:read", "alerts:read", "eventlog:read",
        "compliance:read", "settings:read"
    ],
    "auditor": [
        "eventlog:read", "compliance:read", "nodes:read", "discovery:read",
        "inventory:read", "hardware:read", "vulnerabilities:read",
        "reports:read", "alerts:read", "jobs:read", "audit:read"
    ]
}

def get_permissions_for_roles(roles: List[str], db_permissions: dict = None) -> List[str]:
    """Combine permissions from multiple roles.
    
    If db_permissions is provided (dict mapping role_name -> list of perms),
    use those. Fall back to ROLE_PERMISSIONS for roles not in db_permissions.
    """
    permissions = set()
    for role in roles:
        if db_permissions and role in db_permissions:
            perms = db_permissions[role]
        else:
            perms = ROLE_PERMISSIONS.get(role, [])
        if "*" in perms:
            return ["*"]
        permissions.update(perms)
    return list(permissions)
