"""
Octofleet Provisioning API Router
E19: PXE Zero-Touch Provisioning
"""

import json
import re
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, validator

from auth import require_permission, require_user_permission
from provisioning_config import load_config
from provisioning_tokens import (
    require_provisioning_token,
    token_for_task,
    verify_provisioning_token,
)

router = APIRouter(prefix="/api/v1/provisioning", tags=["provisioning"])

# ============================================
# Models
# ============================================

class ProvisioningImageOut(BaseModel):
    id: str
    name: str
    display_name: str
    wim_path: str
    wim_index: int
    os_type: Optional[str]
    os_version: Optional[str]
    edition: Optional[str]
    architecture: str
    size_bytes: Optional[int]
    is_active: bool

class ProvisioningImageCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, description="Unique identifier (e.g., win2025-standard)")
    display_name: str = Field(..., min_length=1, max_length=255, description="Display name in UI")
    wim_path: str = Field(..., description="Path to WIM/vmlinuz (e.g., /images/win2025/install.wim)")
    wim_index: int = Field(1, ge=1, le=20, description="WIM image index (Windows only)")
    os_type: Optional[str] = Field(None, description="OS type: windows-server, windows, linux")
    os_version: Optional[str] = Field(None, description="OS version (e.g., 2025, 24.04)")
    edition: Optional[str] = Field(None, description="Edition (e.g., Standard, Datacenter)")
    architecture: str = Field("amd64", description="Architecture: amd64, arm64")
    is_active: bool = True

class ProvisioningImageUpdate(BaseModel):
    display_name: Optional[str] = None
    wim_path: Optional[str] = None
    wim_index: Optional[int] = None
    os_type: Optional[str] = None
    os_version: Optional[str] = None
    edition: Optional[str] = None
    architecture: Optional[str] = None
    is_active: Optional[bool] = None

class ProvisioningTemplateOut(BaseModel):
    platform: str
    display_name: str
    ipxe_template: str
    drivers: List[str]
    notes: Optional[str]
    is_active: bool

# The platforms of the iPXE templates and tasks (the VM creation uses hyperv-gen2 and kvm-libvirt). The
# database type platform_type was created by schema-full.sql with (windows, linux, macos), so every task and
# template create was a 500 ("invalid input value for enum platform_type"); ensure_schema adds these values.
PLATFORMS = ("hyperv-gen2", "kvm-libvirt", "vmware", "baremetal-uefi", "baremetal-bios")


def check_platform(platform: str) -> None:
    """400 with the allowed values for an unknown platform (before it reaches the enum: a 500 otherwise)"""
    if platform not in PLATFORMS:
        raise HTTPException(status_code=400, detail=f"Unknown platform '{platform}'. Allowed: {', '.join(PLATFORMS)}")


def _check_task_id(task_id: str) -> None:
    """A task ID that is no UUID is no task (404) - the database refused it with a 500"""
    try:
        uuid.UUID(task_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Task not found")


def _check_image_id(image_id: str) -> None:
    """An image ID that is no UUID is no image (404) - the database refused it with a 500"""
    try:
        uuid.UUID(image_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Image not found")


async def ensure_schema(pool) -> None:
    """platform_type gets the platforms the code uses (existing installations created it with windows/linux/
    macos, which no code sends; those stay, enum values cannot be dropped, the API refuses them)."""
    async with pool.acquire() as conn:
        if await conn.fetchval("SELECT to_regclass('public.provisioning_images') IS NOT NULL"):
            # image update and the soft delete set updated_at; the image table never had it (both were a 500).
            # A default of now() is stored once, not written into every row: no rewrite.
            await conn.execute("ALTER TABLE provisioning_images ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW()")
        if not await conn.fetchval("SELECT 1 FROM pg_type WHERE typname = 'platform_type'"):
            return
        for platform in PLATFORMS:
            # one statement each, outside a transaction block (ALTER TYPE ... ADD VALUE)
            await conn.execute(f"ALTER TYPE platform_type ADD VALUE IF NOT EXISTS '{platform}'")
        if await conn.fetchval("SELECT to_regclass('public.provisioning_tasks') IS NOT NULL"):
            # what the task routes read and write; schema-full.sql's table lacked them (every task read was a
            # KeyError) and had no provisioning_events (the create's event insert). Nullable/defaults: no rewrite.
            await conn.execute(TASK_COLUMNS_DDL)


TASK_COLUMNS_DDL = """
    ALTER TABLE provisioning_tasks ADD COLUMN IF NOT EXISTS status_message TEXT;
    ALTER TABLE provisioning_tasks ADD COLUMN IF NOT EXISTS current_step INT DEFAULT 0;
    ALTER TABLE provisioning_tasks ADD COLUMN IF NOT EXISTS total_steps INT DEFAULT 7;
    ALTER TABLE provisioning_tasks ADD COLUMN IF NOT EXISTS progress_percent INT DEFAULT 0;
    CREATE TABLE IF NOT EXISTS provisioning_events (
        id SERIAL PRIMARY KEY,
        task_id UUID REFERENCES provisioning_tasks(id) ON DELETE CASCADE,
        event_type VARCHAR(50) NOT NULL,
        step_number INT,
        message TEXT,
        details JSONB,
        timestamp TIMESTAMPTZ DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_prov_events_task ON provisioning_events(task_id);
"""


class ProvisioningTemplateCreate(BaseModel):
    platform: str = Field(..., min_length=1, max_length=50, description="Platform ID (e.g., hyperv-gen2)")
    display_name: str = Field(..., min_length=1, max_length=100)
    ipxe_template: str = Field(..., description="iPXE script template")
    drivers: List[str] = Field(default_factory=list, description="Required driver files")
    notes: Optional[str] = None
    is_active: bool = True

class ProvisioningTemplateUpdate(BaseModel):
    display_name: Optional[str] = None
    ipxe_template: Optional[str] = None
    drivers: Optional[List[str]] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None

class ProvisioningTaskCreate(BaseModel):
    mac_address: str = Field(..., description="MAC address in format XX:XX:XX:XX:XX:XX")
    hostname: Optional[str] = Field(None, max_length=63)
    platform: str = Field(..., description="Platform: hyperv-gen2, kvm-libvirt, vmware, baremetal-uefi, baremetal-bios")
    image_name: str = Field(..., description="Image name from provisioning_images")
    use_dhcp: bool = True
    static_ip: Optional[str] = None
    dns_servers: Optional[List[str]] = None
    domain_name: Optional[str] = None
    domain_user: Optional[str] = None
    domain_password: Optional[str] = None
    admin_password: Optional[str] = None
    install_octofleet_agent: bool = True
    enable_rdp: bool = True
    
    @validator('mac_address')
    def validate_mac(cls, v):
        # Normalize MAC address
        v = v.upper().replace('-', ':')
        if not re.match(r'^([0-9A-F]{2}:){5}[0-9A-F]{2}$', v):
            raise ValueError('Invalid MAC address format')
        return v

class ProvisioningTaskOut(BaseModel):
    id: str
    mac_address: str
    hostname: Optional[str]
    platform: str
    image_name: Optional[str]
    image_display_name: Optional[str]
    use_dhcp: bool
    dns_servers: List[str]
    domain_name: Optional[str]
    status: str
    status_message: Optional[str]
    current_step: int
    total_steps: int
    progress_percent: int
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]

class ProvisioningStatusUpdate(BaseModel):
    status: str
    message: Optional[str] = None
    step: Optional[int] = None
    total_steps: Optional[int] = None

# ============================================
# Dependency: Database connection
# ============================================

async def get_db():
    """Get database connection from pool"""
    from dependencies import db_pool
    if db_pool is None:
        raise RuntimeError("Database pool not initialized")
    async with db_pool.acquire() as conn:
        yield conn

# ============================================
# API Endpoints
# ============================================

@router.get("/images", response_model=List[ProvisioningImageOut], dependencies=[Depends(require_permission("settings:read"))])
async def list_images(active_only: bool = True, conn = Depends(get_db)):
    """List available OS images for provisioning"""
    query = """
        SELECT id::text, name, display_name, wim_path, wim_index, 
               os_type, os_version, edition, architecture, size_bytes, is_active
        FROM provisioning_images
    """
    if active_only:
        query += " WHERE is_active = true"
    query += " ORDER BY display_name"
    
    rows = await conn.fetch(query)
    return [dict(row) for row in rows]


@router.post("/images", response_model=ProvisioningImageOut, dependencies=[Depends(require_user_permission("settings:write"))])
async def create_image(image: ProvisioningImageCreate, conn = Depends(get_db)):
    """Create a new OS image entry"""
    # Check for duplicate name
    existing = await conn.fetchrow(
        "SELECT id FROM provisioning_images WHERE name = $1", image.name
    )
    if existing:
        raise HTTPException(status_code=400, detail=f"Image with name '{image.name}' already exists")
    
    row = await conn.fetchrow("""
        INSERT INTO provisioning_images (name, display_name, wim_path, wim_index, os_type, os_version, edition, architecture, is_active)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        RETURNING id::text, name, display_name, wim_path, wim_index, os_type, os_version, edition, architecture, size_bytes, is_active
    """, image.name, image.display_name, image.wim_path, image.wim_index, 
        image.os_type, image.os_version, image.edition, image.architecture, image.is_active)
    
    return dict(row)


@router.put("/images/{image_id}", response_model=ProvisioningImageOut, dependencies=[Depends(require_user_permission("settings:write"))])
async def update_image(image_id: str, image: ProvisioningImageUpdate, conn = Depends(get_db)):
    """Update an OS image entry"""
    _check_image_id(image_id)
    # Build dynamic update query
    updates = []
    values = []
    param_num = 1
    
    for field, value in image.dict(exclude_unset=True).items():
        if value is not None:
            updates.append(f"{field} = ${param_num}")
            values.append(value)
            param_num += 1
    
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    
    values.append(image_id)
    query = f"""
        UPDATE provisioning_images 
        SET {', '.join(updates)}, updated_at = NOW()
        WHERE id = ${param_num}
        RETURNING id::text, name, display_name, wim_path, wim_index, os_type, os_version, edition, architecture, size_bytes, is_active
    """
    
    row = await conn.fetchrow(query, *values)
    if not row:
        raise HTTPException(status_code=404, detail="Image not found")
    
    return dict(row)


@router.delete("/images/{image_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_image(image_id: str, conn = Depends(get_db)):
    """Delete an OS image entry (or deactivate if in use)"""
    _check_image_id(image_id)
    # Tasks point to their image by image_id (the foreign key); the count asked for image_name, a column
    # the task table does not have, so every delete was a 500
    in_use = await conn.fetchval("SELECT COUNT(*) FROM provisioning_tasks WHERE image_id = $1", image_id)
    
    if in_use and in_use > 0:
        # Soft delete - just deactivate
        await conn.execute(
            "UPDATE provisioning_images SET is_active = false, updated_at = NOW() WHERE id = $1",
            image_id
        )
        return {"status": "deactivated", "message": f"Image deactivated (referenced by {in_use} tasks)"}
    
    result = await conn.execute("DELETE FROM provisioning_images WHERE id = $1", image_id)
    if result == "DELETE 0":
        raise HTTPException(status_code=404, detail="Image not found")
    
    return {"status": "deleted"}


@router.get("/templates", response_model=List[ProvisioningTemplateOut], dependencies=[Depends(require_permission("settings:read"))])
async def list_templates(conn = Depends(get_db)):
    """List available platform templates"""
    rows = await conn.fetch("""
        SELECT platform, display_name, ipxe_template, drivers, notes, is_active
        FROM provisioning_templates
        WHERE is_active = true
        ORDER BY display_name
    """)
    result = []
    for row in rows:
        d = dict(row)
        # Parse drivers JSON string to list
        if isinstance(d.get('drivers'), str):
            try:
                d['drivers'] = json.loads(d['drivers'])
            except:
                d['drivers'] = []
        result.append(d)
    return result


@router.post("/templates", response_model=ProvisioningTemplateOut, dependencies=[Depends(require_user_permission("settings:write"))])
async def create_template(template: ProvisioningTemplateCreate, conn = Depends(get_db)):
    """Create a new platform template (400 for an unknown platform, with the allowed values)"""
    check_platform(template.platform)
    existing = await conn.fetchrow(
        "SELECT platform FROM provisioning_templates WHERE platform = $1", template.platform
    )
    if existing:
        raise HTTPException(status_code=400, detail=f"Template '{template.platform}' already exists")
    
    drivers_json = json.dumps(template.drivers)
    
    row = await conn.fetchrow("""
        INSERT INTO provisioning_templates (platform, display_name, ipxe_template, drivers, notes, is_active)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING platform, display_name, ipxe_template, drivers, notes, is_active
    """, template.platform, template.display_name, template.ipxe_template, 
        drivers_json, template.notes, template.is_active)
    
    d = dict(row)
    d['drivers'] = template.drivers
    return d


@router.put("/templates/{platform}", response_model=ProvisioningTemplateOut, dependencies=[Depends(require_user_permission("settings:write"))])
async def update_template(platform: str, template: ProvisioningTemplateUpdate, conn = Depends(get_db)):
    """Update a platform template"""
    check_platform(platform)
    updates = []
    values = []
    param_num = 1
    
    for field, value in template.dict(exclude_unset=True).items():
        if value is not None:
            if field == 'drivers':
                updates.append(f"{field} = ${param_num}")
                values.append(json.dumps(value))
            else:
                updates.append(f"{field} = ${param_num}")
                values.append(value)
            param_num += 1
    
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    
    values.append(platform)
    query = f"""
        UPDATE provisioning_templates 
        SET {', '.join(updates)}, updated_at = NOW()
        WHERE platform = ${param_num}
        RETURNING platform, display_name, ipxe_template, drivers, notes, is_active
    """
    
    row = await conn.fetchrow(query, *values)
    if not row:
        raise HTTPException(status_code=404, detail="Template not found")
    
    d = dict(row)
    if isinstance(d.get('drivers'), str):
        d['drivers'] = json.loads(d['drivers'])
    return d


@router.delete("/templates/{platform}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_template(platform: str, conn = Depends(get_db)):
    """Delete a platform template"""
    check_platform(platform)
    result = await conn.execute("DELETE FROM provisioning_templates WHERE platform = $1", platform)
    if result == "DELETE 0":
        raise HTTPException(status_code=404, detail="Template not found")
    return {"status": "deleted"}


@router.get("/tasks", response_model=List[ProvisioningTaskOut], dependencies=[Depends(require_permission("nodes:read"))])
async def list_tasks(
    status: Optional[str] = None,
    limit: int = 50,
    conn = Depends(get_db)
):
    """List provisioning tasks"""
    query = """
        SELECT t.*, i.name as image_name, i.display_name as image_display_name
        FROM provisioning_tasks t
        LEFT JOIN provisioning_images i ON t.image_id = i.id
    """
    params = []
    
    if status:
        query += " WHERE t.status = $1"
        params.append(status)
    
    query += " ORDER BY t.created_at DESC LIMIT $" + str(len(params) + 1)
    params.append(limit)
    
    rows = await conn.fetch(query, *params)
    return [_task_to_dict(row) for row in rows]

@router.post("/tasks", response_model=ProvisioningTaskOut, dependencies=[Depends(require_user_permission("nodes:write"))])
async def create_task(task: ProvisioningTaskCreate, conn = Depends(get_db)):
    """Create a new provisioning task (400 for an unknown platform, with the allowed values)"""
    check_platform(task.platform)
    
    config = await load_config(conn)
    dns_servers = task.dns_servers if task.dns_servers is not None else config.dns_servers

    # Get image ID
    image = await conn.fetchrow(
        "SELECT id FROM provisioning_images WHERE name = $1",
        task.image_name
    )
    if not image:
        raise HTTPException(404, f"Image not found: {task.image_name}")
    
    # Validate platform
    template = await conn.fetchrow(
        "SELECT platform FROM provisioning_templates WHERE platform = $1",
        task.platform
    )
    if not template:
        raise HTTPException(404, f"Platform not found: {task.platform}")
    
    # Check for duplicate MAC
    existing = await conn.fetchrow(
        "SELECT id FROM provisioning_tasks WHERE mac_address = $1 AND status NOT IN ('completed', 'failed')",
        task.mac_address
    )
    if existing:
        raise HTTPException(409, f"Active task already exists for MAC {task.mac_address}")
    
    # Generate hostname if not provided
    hostname = task.hostname or f"SRV-{task.mac_address[-8:].replace(':', '')}"
    
    # Create task
    task_id = str(uuid.uuid4())
    
    await conn.execute("""
        INSERT INTO provisioning_tasks (
            id, mac_address, hostname, platform, image_id,
            use_dhcp, dns_servers, domain_name, domain_user,
            install_octofleet_agent, enable_rdp
        ) VALUES ($1, $2, $3, $4::platform_type, $5, $6, $7::inet[], $8, $9, $10, $11)
    """, task_id, task.mac_address, hostname, task.platform, image['id'],
         task.use_dhcp, dns_servers, task.domain_name, task.domain_user,
         task.install_octofleet_agent, task.enable_rdp)
    
    # Log event
    await conn.execute("""
        INSERT INTO provisioning_events (task_id, event_type, message)
        VALUES ($1, 'created', 'Provisioning task created')
    """, task_id)
    
    # Fetch and return
    row = await conn.fetchrow("""
        SELECT t.*, i.name as image_name, i.display_name as image_display_name
        FROM provisioning_tasks t
        LEFT JOIN provisioning_images i ON t.image_id = i.id
        WHERE t.id = $1
    """, task_id)
    
    return _task_to_dict(row)

@router.get("/tasks/{task_id}", response_model=ProvisioningTaskOut, dependencies=[Depends(require_permission("nodes:read"))])
async def get_task(task_id: str, conn = Depends(get_db)):
    """Get provisioning task details (404 for an unknown or malformed ID)"""
    _check_task_id(task_id)
    row = await conn.fetchrow("""
        SELECT t.*, i.name as image_name, i.display_name as image_display_name
        FROM provisioning_tasks t
        LEFT JOIN provisioning_images i ON t.image_id = i.id
        WHERE t.id = $1
    """, task_id)
    
    if not row:
        raise HTTPException(404, "Task not found")
    
    return _task_to_dict(row)

@router.delete("/tasks/{task_id}", dependencies=[Depends(require_user_permission("nodes:write"))])
async def delete_task(task_id: str, conn = Depends(get_db)):
    """Delete a provisioning task (404 for an unknown or malformed ID)"""
    _check_task_id(task_id)
    result = await conn.execute(
        "DELETE FROM provisioning_tasks WHERE id = $1",
        task_id
    )
    if result == "DELETE 0":
        raise HTTPException(404, "Task not found")
    return {"status": "deleted"}


@router.get("/tasks/{task_id}/bootstrap", dependencies=[Depends(require_user_permission("nodes:write"))])
async def get_task_bootstrap(task_id: str, response: Response, conn = Depends(get_db)):
    """Return the boot credential only to an authorized operator."""
    task = await conn.fetchrow(
        "SELECT id, mac_address, status FROM provisioning_tasks WHERE id = $1", task_id
    )
    if not task:
        raise HTTPException(404, "Task not found")
    if str(task["status"]) in {"completed", "failed"}:
        raise HTTPException(403, "Provisioning task is closed")
    config = await load_config(conn)
    config.require("pxe_server_url")
    token = token_for_task(task["id"])
    mac = task["mac_address"].lower().replace(":", "-")
    response.headers["Cache-Control"] = "no-store"
    return {
        "token": token,
        "boot_url": f"{config.pxe_server_url}/api/v1/pxe/{mac}?token={token}",
    }

@router.post("/tasks/{mac}/status")
async def update_task_status(mac: str, update: ProvisioningStatusUpdate,
                             token: str = Depends(require_provisioning_token), conn = Depends(get_db)):
    """Update provisioning task status (called by WinPE during deployment)"""
    
    # Normalize MAC
    mac = mac.upper().replace('-', ':')
    
    # Find task
    task = await conn.fetchrow(
        "SELECT id, status FROM provisioning_tasks WHERE mac_address = $1",
        mac
    )
    if not task:
        raise HTTPException(404, f"No task found for MAC {mac}")
    verify_provisioning_token(task, token)
    
    # Update status
    progress = 0
    if update.step and update.total_steps:
        progress = int((update.step / update.total_steps) * 100)
    
    now = datetime.utcnow()
    started_at = now if update.status == 'booting' else None
    completed_at = now if update.status in ('completed', 'failed') else None
    
    await conn.execute("""
        UPDATE provisioning_tasks SET
            status = $1,
            status_message = $2,
            current_step = COALESCE($3, current_step),
            total_steps = COALESCE($4, total_steps),
            progress_percent = $5,
            started_at = COALESCE($6, started_at),
            completed_at = COALESCE($7, completed_at),
            updated_at = NOW()
        WHERE mac_address = $8
    """, update.status, update.message, update.step, update.total_steps,
         progress, started_at, completed_at, mac)
    
    # Log event
    await conn.execute("""
        INSERT INTO provisioning_events (task_id, event_type, step_number, message)
        VALUES ($1, 'status_update', $2, $3)
    """, task['id'], update.step, update.message or update.status)
    
    return {"status": "updated"}

# ============================================
# PXE API - Dynamic iPXE Script Generation
# ============================================

pxe_router = APIRouter(prefix="/api/v1/pxe", tags=["pxe"])

@pxe_router.get("/{mac}")
async def get_pxe_script(mac: str, token: str = Depends(require_provisioning_token), conn = Depends(get_db)):
    """
    Generate iPXE script for a specific MAC address.
    Called by boot.ipxe to get machine-specific boot config.
    """
    # Normalize MAC
    mac = mac.upper().replace('-', ':')
    
    # Find task
    task = await conn.fetchrow("""
        SELECT t.*, 
               i.wim_path, i.wim_index, i.name as image_name, i.os_type, i.os_version,
               p.ipxe_template, p.drivers
        FROM provisioning_tasks t
        JOIN provisioning_images i ON t.image_id = i.id
        JOIN provisioning_templates p ON t.platform::text = p.platform::text
        WHERE t.mac_address = $1 AND t.status IN ('pending', 'booting')
    """, mac)
    
    if not task:
        # No task - return local boot
        return Response(
            content="#!ipxe\necho No provisioning task for ${mac}\nexit\n",
            media_type="text/plain"
        )
    verify_provisioning_token(task, token)
    
    config = await load_config(conn)
    config.require('pxe_server_url')
    if task.get('os_type') == 'linux':
        config.require('nfs_server')
        version = task.get('os_version') or '24.04'
        nfs_path = config.nfs_path(version)
    else:
        for placeholder, field in [('${API_SERVER}', 'api_server_url'), ('${NFS_SERVER}', 'nfs_server')]:
            if placeholder in task['ipxe_template']:
                config.require(field)

    # Update status to booting
    await conn.execute("""
        UPDATE provisioning_tasks SET 
            status = 'booting', 
            started_at = NOW(),
            updated_at = NOW()
        WHERE mac_address = $1
    """, mac)
    
    pxe_server = config.pxe_server_url
    mac_safe = mac.lower().replace(':', '-')
    os_type = task.get('os_type', 'windows')
    
    # Check if Linux - generate different boot script
    if os_type == 'linux':
        hostname = task.get('hostname', 'ubuntu-server')
        
        # Log event
        await conn.execute("""
            INSERT INTO provisioning_events (task_id, event_type, message)
            VALUES ($1, 'ipxe_fetch', 'iPXE script fetched - booting Ubuntu installer')
        """, task['id'])
        
        # Generate Ubuntu autoinstall iPXE script
        # Use NFS to mount live filesystem - casper handles NFS mount
        # DON'T set root= - casper handles that via overlay
        script = f"""#!ipxe
# Octofleet Ubuntu {version} Deployment via NFS
set pxe-server {pxe_server}
set nfs-server {config.nfs_host}
set live-url ${{pxe-server}}/ubuntu-live/{version}

echo =============================================
echo    Octofleet Linux Deployment  
echo    Image: Ubuntu {version} LTS
echo    Hostname: {hostname}
echo =============================================
echo

echo Loading kernel...
kernel ${{live-url}}/casper/vmlinuz || goto failed

echo Loading initrd...  
initrd ${{live-url}}/casper/initrd || goto failed

echo
echo Starting Ubuntu Live with NFS root...
echo NFS: ${{nfs-server}}:{nfs_path}
echo

imgargs vmlinuz initrd=initrd boot=casper netboot=nfs nfsroot=${{nfs-server}}:{nfs_path},tcp,vers=3 ip=dhcp autoinstall "ds=nocloud-net;s=${{pxe-server}}/autoinstall/{mac_safe}/{token}/" ---

boot

:failed
echo Boot failed!
shell
"""
        return Response(content=script, media_type="text/plain")
    
    # Windows - use template
    # Log event
    await conn.execute("""
        INSERT INTO provisioning_events (task_id, event_type, message)
        VALUES ($1, 'ipxe_fetch', 'iPXE script fetched - booting WinPE')
    """, task['id'])
    
    # Generate iPXE script from template
    script = task['ipxe_template']
    script = script.replace('${PXE_SERVER}', pxe_server)
    script = script.replace('${API_SERVER}', config.api_server_url)
    script = script.replace('${NFS_SERVER}', config.nfs_host)
    script = script.replace('${MAC}', mac_safe)
    script = script.replace('${IMAGE_PATH}', task['wim_path'])
    script = script.replace('${IMAGE_INDEX}', str(task['wim_index']))
    script = script.replace('${PROVISIONING_TOKEN}', token)
    
    return Response(content=script, media_type="text/plain")

# Helper function
def _task_to_dict(row) -> dict:
    """Convert database row to API response dict"""
    dns = row.get('dns_servers') or []
    if isinstance(dns, str):
        dns = [dns]
    
    return {
        "id": str(row['id']),
        "mac_address": row['mac_address'],
        "hostname": row['hostname'],
        "platform": str(row['platform']),
        "image_name": row.get('image_name'),
        "image_display_name": row.get('image_display_name'),
        "use_dhcp": row['use_dhcp'],
        "dns_servers": [str(d) for d in dns] if dns else [],
        "domain_name": row['domain_name'],
        "status": str(row['status']),
        "status_message": row['status_message'],
        "current_step": row['current_step'] or 0,
        "total_steps": row['total_steps'] or 7,
        "progress_percent": row['progress_percent'] or 0,
        "created_at": row['created_at'],
        "started_at": row['started_at'],
        "completed_at": row['completed_at'],
    }


# ============================================
# PXE Callback - Status Updates from WinPE
# ============================================

class PXECallbackRequest(BaseModel):
    mac: Optional[str] = None
    hostname: Optional[str] = None
    step: str  # winpe_started, image_downloaded, installing, completed, failed
    message: Optional[str] = None
    details: Optional[dict] = None

# Step to progress mapping
STEP_PROGRESS = {
    "winpe_started": 10,
    "drivers_loaded": 15,
    "network_ready": 20,
    "partitioning": 30,
    "image_downloading": 40,
    "image_downloaded": 50,
    "image_applying": 60,
    "drivers_injected": 70,
    "unattend_downloaded": 75,
    "bootloader_configured": 85,
    "rebooting": 90,
    "oobe_started": 92,
    "oobe_complete": 95,
    "agent_installed": 98,
    "completed": 100,
    "failed": -1
}

@pxe_router.post("/callback")
async def pxe_callback(request: PXECallbackRequest,
                       token: str = Depends(require_provisioning_token), conn = Depends(get_db)):
    """
    Callback endpoint for WinPE/Windows to report deployment progress.
    Called from startnet.cmd and SetupComplete.cmd
    """
    
    # Find task by MAC or hostname
    task = None
    if request.mac:
        mac = request.mac.upper().replace('-', ':')
        task = await conn.fetchrow("""
            SELECT id, hostname, status FROM provisioning_tasks 
            WHERE mac_address = $1 AND status NOT IN ('completed', 'failed')
        """, mac)
    elif request.hostname:
        task = await conn.fetchrow("""
            SELECT id, hostname, status FROM provisioning_tasks 
            WHERE hostname = $1 AND status NOT IN ('completed', 'failed')
        """, request.hostname)
    
    if not task:
        return {"status": "ignored", "message": "No active task found"}
    verify_provisioning_token(task, token)
    
    # Calculate progress
    progress = STEP_PROGRESS.get(request.step, 0)
    
    # Determine new status
    status_map = {
        "winpe_started": "installing",
        "image_applying": "installing",
        "oobe_started": "configuring",
        "oobe_complete": "configuring",
        "agent_installed": "configuring",
        "completed": "completed",
        "failed": "failed"
    }
    new_status = status_map.get(request.step, task['status'])
    
    # Update task
    if request.step == "completed":
        await conn.execute("""
            UPDATE provisioning_tasks 
            SET status = 'completed',
                progress_percent = 100,
                status_message = $2,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE id = $1
        """, task['id'], request.message or "Deployment completed")
    elif request.step == "failed":
        await conn.execute("""
            UPDATE provisioning_tasks 
            SET status = 'failed',
                status_message = $2,
                updated_at = NOW()
            WHERE id = $1
        """, task['id'], request.message or "Deployment failed")
    else:
        await conn.execute("""
            UPDATE provisioning_tasks 
            SET status = $2,
                progress_percent = $3,
                status_message = $4,
                current_step = $5,
                updated_at = NOW()
            WHERE id = $1
        """, task['id'], new_status, progress if progress > 0 else task.get('progress_percent', 0), 
           request.message, STEP_PROGRESS.get(request.step, 0))
    
    # Log event
    await conn.execute("""
        INSERT INTO provisioning_events (task_id, event_type, message, details)
        VALUES ($1, $2, $3, $4)
    """, task['id'], request.step, request.message or request.step, 
       json.dumps(request.details) if request.details else None)
    
    return {
        "status": "ok",
        "task_id": str(task['id']),
        "hostname": task['hostname'],
        "new_status": new_status,
        "progress": progress
    }


@pxe_router.get("/autoinstall/{mac}/{token}/user-data")
async def get_autoinstall_userdata(mac: str, token: str,
                                   credential: str = Depends(require_provisioning_token),
                                   conn = Depends(get_db)):
    """
    Generate cloud-init user-data for Ubuntu autoinstall.
    """
    mac = mac.upper().replace('-', ':')
    
    task = await conn.fetchrow("""
        SELECT t.*, i.os_version
        FROM provisioning_tasks t
        JOIN provisioning_images i ON t.image_id = i.id
        WHERE t.mac_address = $1
    """, mac)
    
    if not task:
        raise HTTPException(404, "Task not found")
    verify_provisioning_token(task, credential)
    
    hostname = task.get('hostname', 'ubuntu-server')
    config = await load_config(conn)
    ssh_keys = config.ubuntu_ssh_authorized_keys
    ssh_keys_yaml = "\n" + "\n".join(f"      - {json.dumps(key)}" for key in ssh_keys) if ssh_keys else "[]"
    sudo_late_command = (
        "    - curtin in-target --target=/target -- sh -c 'echo \"octofleet ALL=(ALL) NOPASSWD:ALL\" > /etc/sudoers.d/90-octofleet && chmod 0440 /etc/sudoers.d/90-octofleet'\n"
        if ssh_keys else ""
    )
    # Generate autoinstall config
    userdata = f"""#cloud-config
autoinstall:
  version: 1
  locale: en_US.UTF-8
  keyboard:
    layout: de
    variant: ""
  refresh-installer:
    update: false
  identity:
    hostname: {hostname}
    username: octofleet
    password: "!"
  ssh:
    install-server: {str(bool(ssh_keys)).lower()}
    authorized-keys: {ssh_keys_yaml}
    allow-pw: false
  storage:
    layout:
      name: lvm
      sizing-policy: all
  packages:
    - curl
    - wget
    - htop
    - vim
  late-commands:
    - curtin in-target --target=/target -- passwd -l octofleet
{sudo_late_command}
"""
    
    return Response(content=userdata, media_type="text/yaml")


@pxe_router.get("/autoinstall/{mac}/{token}/meta-data")
async def get_autoinstall_metadata(mac: str, token: str,
                                   credential: str = Depends(require_provisioning_token),
                                   conn = Depends(get_db)):
    """
    Generate cloud-init meta-data for Ubuntu autoinstall.
    """
    mac = mac.upper().replace('-', ':')
    
    task = await conn.fetchrow("""
        SELECT id, hostname, status FROM provisioning_tasks WHERE mac_address = $1
    """, mac)
    
    if not task:
        raise HTTPException(404, "Task not found")
    verify_provisioning_token(task, credential)
    hostname = task['hostname'] or 'ubuntu-server'
    
    metadata = f"""instance-id: {mac.replace(':', '')}
local-hostname: {hostname}
"""
    
    return Response(content=metadata, media_type="text/yaml")
