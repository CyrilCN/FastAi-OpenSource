from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import tarfile
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from .auth import (
    check_csrf,
    clear_login_failures,
    client_ip,
    csrf_token,
    ensure_admin,
    get_admin_username,
    is_logged_in,
    login_allowed,
    record_login_failure,
    require_api,
    set_admin_password,
    verify_password,
)
from .config import GIB, Settings, settings
from .db import Database
from .docker_manager import DockerManager, DockerUnavailable
from .gpu import GPUManager
from .idle import IdleManager
from .models import (
    BuildBase,
    IdleConfigUpdate,
    ImagePull,
    InstanceCreate,
    InstanceResize,
    InstanceUpdate,
    PasswordChange,
    PowerLimitUpdate,
    SecretReset,
    SettingsUpdate,
    WorkspaceBackupRequest,
)
from .monitor import Monitor
from .quota import QuotaManager
from .stress import StressManager
from .usage import build_usage_report, parse_local_datetime
from .tasks import TaskManager
from .utils import (
    days_left,
    find_free_port,
    generate_password,
    generate_token,
    human_bytes,
    is_expired,
    parse_date,
    parse_expiry_datetime,
    port_available,
    relative_time,
    run_cmd,
    short_id,
    slugify,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("fastai")

VERSION = "0.1.0"
BASE_DIR = settings.base_dir
DB = Database(settings.db_path)
GPU = GPUManager()
QUOTA = QuotaManager(settings)
DOCKER = DockerManager(settings, DB, GPU, QUOTA)
MONITOR = Monitor(settings, DB, GPU, DOCKER, QUOTA)
IDLE = IdleManager(settings, DB, DOCKER, GPU)
STRESS = StressManager(settings, DB, DOCKER, GPU, IDLE)
IDLE.stress = STRESS
TASKS = TaskManager()
CREATE_LOCK = threading.RLock()

templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))
templates.env.filters["human_bytes"] = human_bytes
templates.env.filters["relative_time"] = relative_time
templates.env.globals["version"] = VERSION


def apply_db_settings() -> None:
    mapping = {
        "panel_title": "panel_title",
        "public_host": "public_host",
        "default_image": "default_image",
        "currency": "currency",
    }
    for key, attribute in mapping.items():
        value = DB.get_setting(key)
        if value is not None and value != "":
            setattr(settings, attribute, value)
    value = DB.get_setting("auto_stop_expired")
    if value is not None:
        settings.auto_stop_expired = value == "1"


apply_db_settings()
INITIAL_PASSWORD = ensure_admin(DB, settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    apply_db_settings()
    if INITIAL_PASSWORD:
        log.warning("=" * 68)
        log.warning("FastAI 初始管理员密码: %s", INITIAL_PASSWORD)
        log.warning("已写入 %s", settings.data_dir / "initial_admin_password.txt")
        log.warning("=" * 68)
    await MONITOR.start()
    await IDLE.start_loop()
    try:
        yield
    finally:
        await IDLE.stop_loop()
        await MONITOR.stop()
        if DOCKER._client is not None:
            try:
                DOCKER._client.close()
            except Exception:  # noqa: BLE001
                pass


app = FastAPI(
    title="FastAI GPU Cloud",
    version=VERSION,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="fastai_session",
    max_age=settings.session_hours * 3600,
    same_site="lax",
    https_only=settings.tls,
)
app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "app" / "static")),
    name="static",
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    )
    return response


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def page_context(request: Request, **extra: Any) -> dict:
    context = {
        "request": request,
        "panel_title": settings.panel_title,
        "csrf_token": csrf_token(request),
        "version": VERSION,
        "public_host": settings.public_host,
        "username": get_admin_username(DB, settings),
        "public_url": public_url(),
        "read_only_ui": settings.readonly_ui,
    }
    context.update(extra)
    return context


def public_url() -> str:
    scheme = "https" if settings.tls else "http"
    return f"{scheme}://{settings.public_host}:{settings.panel_port}"


def get_instance_or_404(instance_id: str) -> dict:
    instance = DB.get_instance(instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="实例不存在")
    return instance


def _node_token_from_request(request: Request) -> str:
    supplied = request.headers.get("x-node-token", "").strip()
    if not supplied:
        authorization = request.headers.get("authorization", "").strip()
        if authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
    return supplied


def _node_token_valid(request: Request) -> bool:
    expected = (settings.node_token or "").strip()
    supplied = _node_token_from_request(request)
    if not expected or not supplied:
        return False
    return secrets.compare_digest(supplied, expected)


def verify_node_token(request: Request) -> None:
    if not _node_token_valid(request):
        raise HTTPException(
            status_code=401,
            detail="节点令牌无效，请在控制端填写该节点的接入 Token",
        )


def ensure_csrf(request: Request) -> None:
    # The control plane authenticates with the per-node token instead of a
    # browser session. It is allowed to call the same instance internals that
    # the admin UI routes use.
    if _node_token_valid(request):
        return
    if settings.readonly_ui and request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        allowed_paths = {"/api/settings", "/api/settings/password"}
        if not request.url.path.startswith("/api/node/") and request.url.path not in allowed_paths:
            raise HTTPException(
                status_code=403,
                detail="节点端为只读监控模式，实例与资源操作请通过控制端执行",
            )
    check_csrf(request, request.headers.get("x-csrf-token"))


def parse_expires_at(value: str | None) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    parsed = parse_expiry_datetime(value)
    if parsed is None:
        raise HTTPException(
            status_code=400, detail="到期时间格式应为 YYYY-MM-DDTHH:MM"
        )
    return parsed.strftime("%Y-%m-%dT%H:%M")


def capacity_snapshot() -> dict:
    instances = DB.active_instances()
    cpu_threads_allocated = sum(
        float(item.get("cpu_threads") or item["cpu_cores"]) for item in instances
    )
    cpu_allocated = cpu_threads_allocated / max(1, settings.cpu_threads_per_core)
    mem_allocated = sum(int(item["memory_gb"]) for item in instances)
    disk_allocated = sum(int(item["disk_gb"]) for item in instances)
    gpu_used: set[int] = set()
    for item in instances:
        gpu_used.update(int(value) for value in item.get("gpu_ids", []))
    data_disk = None
    storage_pools = settings.storage_pools
    pool_allocated: dict[str, float] = {pool["id"]: 0.0 for pool in storage_pools}
    for item in instances:
        pool = settings.pool_for_path(item.get("workspace_path") or "")
        if pool is not None and pool["id"] in pool_allocated:
            pool_allocated[pool["id"]] += float(item.get("disk_gb") or 0)
        elif storage_pools:
            pool_allocated[storage_pools[0]["id"]] += float(item.get("disk_gb") or 0)
    pool_cards = []
    disk_total_gb = 0.0
    disk_free_gb = 0.0
    disk_capacity_total = 0.0
    for pool in storage_pools:
        allocated = pool_allocated.get(pool["id"], 0.0)
        remaining = max(0.0, float(pool["capacity_gb"]) - allocated)
        disk_total_gb += float(pool["total_gb"])
        disk_free_gb += float(pool["free_gb"])
        disk_capacity_total += float(pool["capacity_gb"])
        pool_cards.append(
            {
                "id": pool["id"],
                "name": pool["name"],
                "root": str(pool["root"]),
                "mount": str(pool["mount"]),
                "total_gb": round(float(pool["total_gb"]), 2),
                "free_gb": round(float(pool["free_gb"]), 2),
                "reserve_gb": pool["reserve_gb"],
                "capacity_gb": round(float(pool["capacity_gb"]), 2),
                "allocated_gb": round(allocated, 2),
                "remaining_gb": round(remaining, 2),
                "ready": True,
            }
        )
    if storage_pools:
        primary = storage_pools[0]
        try:
            usage = psutil.disk_usage(str(primary["mount"]))
            data_disk = {
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": usage.percent,
            }
        except OSError:
            pass
    # Backwards-compatible totals are the sum of all ready pools. Per-pool
    # placement is enforced separately in select_storage_pool().
    disk_allocated_gb = sum(pool_allocated.values())
    return {
        "cpu_capacity": settings.cpu_capacity,
        "cpu_allocated": cpu_allocated,
        "cpu_threads_per_core": settings.cpu_threads_per_core,
        "cpu_threads_total": settings.cpu_threads_total,
        "cpu_threads_capacity": settings.cpu_threads_capacity,
        "cpu_threads_allocated": round(cpu_threads_allocated, 2),
        "mem_capacity_gb": settings.mem_capacity_gb,
        "mem_allocated_gb": mem_allocated,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "disk_reserve_gb": settings.disk_reserve_gb,
        "disk_workspace_capacity_gb": disk_capacity_total,
        "disk_allocated_gb": disk_allocated_gb,
        "pools": pool_cards,
        "gpu_used_ids": sorted(gpu_used),
        "instance_count": len(instances),
        "data_disk": data_disk,
    }


def instance_threads(instance: dict) -> float:
    raw = instance.get("cpu_threads")
    return float(raw) if raw is not None else float(instance["cpu_cores"])


def instance_physical_cpu(instance: dict) -> float:
    return instance_threads(instance) / max(1, settings.cpu_threads_per_core)


def capacity_without(instance_id: str) -> dict:
    others = [
        item for item in DB.active_instances() if item["id"] != instance_id
    ]
    cpu_threads = sum(instance_threads(item) for item in others)
    return {
        "cpu": cpu_threads / max(1, settings.cpu_threads_per_core),
        "cpu_threads": cpu_threads,
        "memory_gb": sum(int(item["memory_gb"]) for item in others),
        "disk_gb": sum(int(item["disk_gb"]) for item in others),
    }


def select_storage_pool(disk_gb: int, reuse_path: str | Path | None = None) -> dict:
    snapshot = capacity_snapshot()
    pools = snapshot.get("pools", [])
    if reuse_path is not None:
        pool = settings.pool_for_path(reuse_path)
        if pool is not None:
            card = next((item for item in pools if item["id"] == pool["id"]), None)
            if card is not None and float(card["remaining_gb"]) + 1e-6 >= float(disk_gb):
                return pool
        raise HTTPException(
            status_code=400,
            detail="源 workspace 所在存储池剩余配额不足",
        )
    feasible = [
        item
        for item in pools
        if item.get("ready") and float(item.get("remaining_gb", 0)) + 1e-6 >= float(disk_gb)
    ]
    if not feasible:
        if pools:
            largest = max(float(item.get("remaining_gb", 0)) for item in pools)
            detail = f"磁盘配额不足：单个存储池最大剩余约 {largest:.0f} GB，申请 {disk_gb} GB"
        else:
            detail = "没有可用的存储池"
        raise HTTPException(status_code=400, detail=detail)
    chosen = max(feasible, key=lambda item: float(item.get("remaining_gb", 0)))
    for pool in settings.storage_pools:
        if pool["id"] == chosen["id"]:
            return pool
    raise HTTPException(status_code=500, detail="存储池配置不一致")


def validate_capacity(
    payload: InstanceCreate,
    extra_instances: list[dict] | None = None,
    pool_id: str | None = None,
) -> None:
    snapshot = capacity_snapshot()
    if payload.cpu_cores + snapshot["cpu_allocated"] > settings.cpu_capacity + 1e-6:
        remaining = max(0.0, settings.cpu_capacity - snapshot["cpu_allocated"])
        raise HTTPException(
            status_code=400,
            detail=f"CPU 不足：剩余 {remaining:g} 核，申请 {payload.cpu_cores:g} 核",
        )
    if payload.memory_gb + snapshot["mem_allocated_gb"] > settings.mem_capacity_gb:
        remaining = max(0, settings.mem_capacity_gb - snapshot["mem_allocated_gb"])
        raise HTTPException(
            status_code=400,
            detail=f"内存不足：剩余 {remaining} GB，申请 {payload.memory_gb} GB",
        )
    if pool_id is not None:
        card = next(
            (item for item in snapshot.get("pools", []) if item["id"] == pool_id),
            None,
        )
        if card is None:
            raise HTTPException(status_code=400, detail=f"存储池不存在：{pool_id}")
        if float(card["allocated_gb"]) + float(payload.disk_gb) > float(card["capacity_gb"]) + 1e-6:
            remaining = max(0.0, float(card["capacity_gb"]) - float(card["allocated_gb"]))
            raise HTTPException(
                status_code=400,
                detail=f"存储池 {pool_id} 磁盘配额不足：剩余 {remaining:.0f} GB，申请 {payload.disk_gb} GB",
            )
        return
    if snapshot["disk_total_gb"] and (
        payload.disk_gb + snapshot["disk_allocated_gb"]
        > snapshot["disk_workspace_capacity_gb"]
    ):
        remaining = max(
            0.0, snapshot["disk_workspace_capacity_gb"] - snapshot["disk_allocated_gb"]
        )
        raise HTTPException(
            status_code=400,
            detail=f"磁盘配额不足：剩余 {remaining:.0f} GB，申请 {payload.disk_gb} GB",
        )


def _safe_workspace_path(value: str | None) -> Path | None:
    if not value:
        return None
    try:
        path = Path(value).resolve()
        roots = [root.resolve() for root in settings.workspace_roots]
    except OSError:
        return None
    if not any(path.is_relative_to(root) for root in roots):
        return None
    return path


def _active_workspace_paths() -> set[str]:
    result: set[str] = set()
    for item in DB.active_instances():
        try:
            path = Path(item["workspace_path"]).resolve()
        except OSError:
            continue
        result.add(str(path))
    return result


def _reuse_source(reuse_id: str, disk_gb: int) -> dict:
    source = DB.get_instance_any(reuse_id)
    if source is None or not source.get("deleted_at"):
        raise HTTPException(status_code=404, detail="保留的 workspace 不存在")
    path = _safe_workspace_path(source.get("workspace_path"))
    if path is None or not path.is_dir():
        raise HTTPException(status_code=400, detail="源 workspace 目录不存在")
    project_id = int(source.get("project_id") or 0)
    if project_id <= 0:
        raise HTTPException(status_code=400, detail="源 workspace 缺少有效的 project ID")
    if str(path) in _active_workspace_paths():
        raise HTTPException(status_code=409, detail="该 workspace 正被其他实例使用")
    claim = DB.get_workspace_claim(str(path))
    if claim is not None:
        raise HTTPException(status_code=409, detail="该 workspace 已被其他实例占用")
    if DOCKER.get_container(source) is not None:
        raise HTTPException(status_code=409, detail="源实例的容器仍存在，请先清理")
    usage = QUOTA.usage(project_id, path, int(source.get("disk_gb") or 0))
    used_bytes = int(usage.get("used_bytes", 0))
    if used_bytes > int(disk_gb) * GIB:
        raise HTTPException(
            status_code=400,
            detail=(
                f"源 workspace 已使用 {used_bytes / GIB:.1f} GB，"
                f"超过申请的 {disk_gb} GB 配额"
            ),
        )
    return {
        "source": source,
        "path": path,
        "project_id": project_id,
        "used_bytes": used_bytes,
    }


def _retained_workspace_items() -> list[dict]:
    rows = DB.all(
        "SELECT * FROM instances "
        "WHERE deleted_at IS NOT NULL AND workspace_path != '' "
        "ORDER BY deleted_at DESC, seq DESC"
    )
    active_paths = _active_workspace_paths()
    claimed = {str(Path(item).resolve()) for item in DB.claimed_workspace_paths()}
    seen: set[str] = set()
    result: list[dict] = []
    for row in rows:
        path = _safe_workspace_path(row.get("workspace_path"))
        if path is None or not path.is_dir():
            continue
        key = str(path)
        if key in seen or key in active_paths or key in claimed:
            continue
        seen.add(key)
        project_id = int(row.get("project_id") or 0)
        if project_id <= 0:
            continue
        if DOCKER.get_container(row) is not None:
            continue
        usage = QUOTA.usage(project_id, path, int(row.get("disk_gb") or 0))
        result.append(
            {
                "instance_id": row["id"],
                "name": row["name"],
                "customer_name": row["customer_name"],
                "seq": row["seq"],
                "workspace_path": key,
                "disk_gb": int(row.get("disk_gb") or 0),
                "used_bytes": int(usage.get("used_bytes", 0)),
                "used_gb": round(int(usage.get("used_bytes", 0)) / GIB, 2),
                "deleted_at": row.get("deleted_at") or "",
            }
        )
    return result


def _backup_dir_value(value: str | None) -> str:
    raw = (value or os.getenv("FASTAI_WORKSPACE_BACKUP_DIR", "") or "").strip()
    if not raw:
        return ""
    path = Path(raw)
    if not path.is_absolute():
        raise HTTPException(status_code=400, detail="备份目录必须是绝对路径")
    return str(path.resolve())


def _workspace_usage_bytes(path: Path, project_id: int, disk_gb: int) -> int:
    if project_id > 0:
        try:
            usage = QUOTA.usage(
                project_id,
                path,
                max(1, int(disk_gb or 1)),
                max_age=5.0,
            )
            return int(usage.get("used_bytes", 0) or 0)
        except Exception:  # noqa: BLE001
            pass
    try:
        proc = run_cmd(["du", "-sb", str(path)], timeout=20)
        if proc.returncode == 0 and proc.stdout.strip():
            return int(proc.stdout.split()[0])
    except Exception:  # noqa: BLE001
        pass
    return 0


def _workspace_items() -> list[dict]:
    """Inventory every workspace directory, including active/retained/orphan/missing."""
    rows = DB.list_instances(include_deleted=True)
    active_by_path: dict[str, dict] = {}
    deleted_by_path: dict[str, dict] = {}
    for row in rows:
        workspace = _safe_workspace_path(row.get("workspace_path"))
        if workspace is None:
            continue
        key = str(workspace)
        if row.get("deleted_at"):
            previous = deleted_by_path.get(key)
            if previous is None or (
                str(row.get("deleted_at") or ""),
                int(row.get("seq") or 0),
            ) > (
                str(previous.get("deleted_at") or ""),
                int(previous.get("seq") or 0),
            ):
                deleted_by_path[key] = row
        else:
            active_by_path.setdefault(key, row)

    claims: dict[str, dict] = {}
    for claim in DB.all("SELECT * FROM workspace_claims"):
        try:
            claims[str(Path(claim["workspace_path"]).resolve())] = claim
        except OSError:
            continue

    directories: dict[str, Path] = {}
    for pool in settings.storage_pools:
        root = pool["root"]
        if not root.is_dir():
            continue
        try:
            for entry in root.iterdir():
                try:
                    if entry.is_symlink() or not entry.is_dir():
                        continue
                    directories[str(entry.resolve())] = entry
                except OSError:
                    continue
        except OSError:
            continue

    items: list[dict] = []

    def add_item(
        key: str,
        status: str,
        row: dict | None = None,
        deleted_row: dict | None = None,
    ) -> None:
        path = Path(key)
        pool = settings.pool_for_path(path)
        source = row or deleted_row or {}
        project_id = int(source.get("project_id") or 0)
        disk_gb = int(source.get("disk_gb") or 0)
        used_bytes = (
            _workspace_usage_bytes(path, project_id, disk_gb)
            if status != "missing"
            else 0
        )
        claim = claims.get(key)
        can_delete = status in {"retained", "orphan"}
        reason = ""
        if status == "active":
            reason = "工作区正被实例使用，请先删除对应实例"
        elif status == "missing":
            reason = "工作区目录不存在"
        items.append(
            {
                "path": key,
                "name": path.name,
                "status": status,
                "instance_id": str(source.get("id") or ""),
                "instance_name": str(source.get("name") or ""),
                "customer_name": str(source.get("customer_name") or ""),
                "customer_contact": str(source.get("customer_contact") or ""),
                "instance_status": str((row or {}).get("status") or ""),
                "disk_gb": disk_gb,
                "used_bytes": used_bytes,
                "used_gb": round(used_bytes / GIB, 2),
                "project_id": project_id,
                "storage_pool": pool["id"] if pool else "",
                "storage_pool_name": pool["name"] if pool else "",
                "created_at": str(source.get("created_at") or ""),
                "deleted_at": str((deleted_row or {}).get("deleted_at") or ""),
                "claimed": bool(claim),
                "claimed_by": str((claim or {}).get("instance_id") or ""),
                "is_reused": bool(row and deleted_row),
                "can_delete": can_delete,
                "delete_block_reason": reason,
            }
        )

    for key in directories:
        if key in active_by_path:
            add_item(
                key,
                "active",
                row=active_by_path[key],
                deleted_row=deleted_by_path.get(key),
            )
        elif key in deleted_by_path:
            add_item(key, "retained", deleted_row=deleted_by_path[key])
        else:
            add_item(key, "orphan")
    for key, row in active_by_path.items():
        if key not in directories:
            add_item(key, "missing", row=row, deleted_row=deleted_by_path.get(key))

    status_order = {"active": 0, "retained": 1, "orphan": 2, "missing": 3}
    items.sort(
        key=lambda item: (
            status_order.get(item["status"], 9),
            item["name"].lower(),
            item["path"],
        )
    )
    return items


def resolve_port(
    value: int | None,
    start: int,
    end: int,
    used: set[int],
    label: str,
) -> int:
    if value is not None:
        if not (start <= int(value) <= end):
            raise HTTPException(
                status_code=400,
                detail=f"{label} 端口必须在 {start}-{end} 之间",
            )
        if int(value) in used:
            raise HTTPException(status_code=409, detail=f"{label} 端口 {value} 已被实例占用")
        if not port_available(int(value)):
            raise HTTPException(status_code=409, detail=f"{label} 端口 {value} 已被系统占用")
        return int(value)
    port = find_free_port(start, end, used)
    if port is None:
        raise HTTPException(status_code=400, detail=f"{label} 端口段已用尽")
    return port


def gpu_details_for(instance: dict) -> tuple[list[dict], str]:
    gpu_ids = [int(value) for value in instance.get("gpu_ids", [])]
    if not gpu_ids:
        return [], "无 GPU"
    links: list[dict] = []
    for position, gpu_a in enumerate(gpu_ids):
        for gpu_b in gpu_ids[position + 1 :]:
            link = GPU.link_between(gpu_a, gpu_b)
            if link:
                links.append(link)
    if len(gpu_ids) == 1:
        label = f"GPU{gpu_ids[0]}"
    else:
        nv = [link for link in links if link.get("nvlink")]
        if nv:
            label = f"GPU{', GPU'.join(str(value) for value in gpu_ids)}（NVLink）"
        else:
            label = f"GPU{', GPU'.join(str(value) for value in gpu_ids)}（PCIe）"
    return links, label


def connection_info(instance: dict, secrets: dict) -> dict:
    host = settings.public_host
    scheme = "https" if settings.tls else "http"
    token = secrets.get("jupyter_token", "")
    jupyter_url = f"{scheme}://{host}:{instance['jupyter_port']}/"
    if token:
        jupyter_url += f"?token={token}"
    return {
        "host": host,
        "ssh_user": "root",
        "ssh_port": int(instance["ssh_port"]),
        "ssh_command": f"ssh root@{host} -p {instance['ssh_port']}",
        "dev_ssh_command": f"ssh dev@{host} -p {instance['ssh_port']}",
        "jupyter_port": int(instance["jupyter_port"]),
        "jupyter_url": jupyter_url,
        "jupyter_token": token,
        "password": secrets.get("ssh_password", ""),
    }


def serialize_instance(
    instance: dict,
    *,
    secrets: dict | None = None,
    status: dict | None = None,
    stats: dict | None = None,
    disk: dict | None = None,
    container_size: dict | None = None,
) -> dict:
    data = {key: value for key, value in instance.items() if key != "secrets_path"}
    raw_threads = instance.get("cpu_threads")
    actual_threads = (
        float(raw_threads)
        if raw_threads is not None
        else float(instance["cpu_cores"])
    )
    data["cpu_threads"] = round(actual_threads, 2)
    data["cpu_physical"] = round(
        actual_threads / max(1, settings.cpu_threads_per_core), 2
    )
    data["cpu_legacy"] = raw_threads is None
    links, label = gpu_details_for(instance)
    data["gpu_links"] = links
    data["gpu_label"] = label
    data["days_left"] = days_left(instance.get("expires_at"))
    data["expired"] = is_expired(instance.get("expires_at"))
    pool = settings.pool_for_path(instance.get("workspace_path") or "")
    data["storage_pool"] = pool["id"] if pool else ""
    if status is not None:
        data["status"] = status.get("status", instance.get("status"))
        data["status_detail"] = status.get("detail", "")
        data["health"] = status.get("health", "unknown")
        data["started_at"] = status.get("started_at", "")
        data["restart_count"] = status.get("restart_count", 0)
    if stats is not None:
        data["stats"] = stats
    if disk is not None:
        data["disk"] = disk
    if container_size is not None:
        data["container_size"] = container_size
    if secrets is not None:
        data["secrets"] = secrets
        data["connection"] = connection_info(instance, secrets)
    return data


def overview_instance(instance_id: str) -> dict | None:
    for item in MONITOR.overview().get("instances", []):
        if item["id"] == instance_id:
            return item
    return None


# ----------------------------------------------------------------------
# Pages / auth
# ----------------------------------------------------------------------
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if is_logged_in(request):
        return RedirectResponse("/", status_code=303)
    token = csrf_token(request)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "request": request,
            "csrf_token": token,
            "panel_title": settings.panel_title,
            "version": VERSION,
            "error": None,
        },
    )


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    csrf_token_form: str = Form(..., alias="csrf_token"),
):
    ip = client_ip(request)
    context = {
        "request": request,
        "csrf_token": csrf_token(request),
        "panel_title": settings.panel_title,
        "version": VERSION,
    }
    try:
        check_csrf(request, csrf_token_form)
    except HTTPException:
        context["error"] = "页面已过期，请刷新后重试"
        return templates.TemplateResponse(
            request=request, name="login.html", context=context, status_code=403
        )
    if not login_allowed(ip):
        context["error"] = "尝试次数过多，请 5 分钟后再试"
        return templates.TemplateResponse(
            request=request, name="login.html", context=context, status_code=429
        )
    expected_user = get_admin_username(DB, settings)
    stored_hash = DB.get_setting("admin_password_hash")
    if username.strip() != expected_user or not verify_password(password, stored_hash):
        record_login_failure(ip)
        DB.add_event("登录失败", f"用户名: {username}", ip=ip)
        context["error"] = "用户名或密码错误"
        return templates.TemplateResponse(
            request=request, name="login.html", context=context, status_code=401
        )
    clear_login_failures(ip)
    request.session.clear()
    request.session["admin"] = expected_user
    request.session["login_at"] = int(time.time())
    request.session["csrf"] = generate_token()
    DB.add_event("登录成功", f"管理员 {expected_user}", ip=ip)
    return RedirectResponse("/", status_code=303)


@app.post("/logout")
def logout(
    request: Request,
    csrf_token_form: str = Form(..., alias="csrf_token"),
):
    check_csrf(request, csrf_token_form)
    DB.add_event("退出登录", "", ip=client_ip(request))
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    if not is_logged_in(request):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context=page_context(request),
    )


@app.get("/healthz")
def healthz():
    return {
        "ok": True,
        "version": VERSION,
        "time": time.time(),
        "docker": DOCKER.available,
        "data_root_ready": settings.data_root_ready,
    }


@app.get("/favicon.ico")
def favicon():
    return RedirectResponse("/static/favicon.svg", status_code=307)


# ----------------------------------------------------------------------
# API auth
# ----------------------------------------------------------------------
def api_auth(request: Request) -> None:
    require_api(request)


# ----------------------------------------------------------------------
# Overview / stream
# ----------------------------------------------------------------------
@app.get("/api/overview", dependencies=[Depends(api_auth)])
def api_overview():
    payload = MONITOR.overview()
    payload["meta"] = {
        **settings.as_public_dict(),
        "version": VERSION,
        "username": get_admin_username(DB, settings),
        "public_url": public_url(),
    }
    payload["capacity_now"] = capacity_snapshot()
    payload["idle"] = IDLE.snapshot()
    return payload


@app.get("/api/stream", dependencies=[Depends(api_auth)])
async def api_stream(request: Request):
    async def generator():
        while True:
            if await request.is_disconnected():
                break
            payload = MONITOR.overview()
            payload["meta"] = {
                **settings.as_public_dict(),
                "version": VERSION,
                "username": get_admin_username(DB, settings),
                "public_url": public_url(),
            }
            payload["capacity_now"] = capacity_snapshot()
            payload["idle"] = IDLE.snapshot()
            yield f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
            await asyncio.sleep(3)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ----------------------------------------------------------------------
# Instances
# ----------------------------------------------------------------------
@app.get("/api/instances", dependencies=[Depends(api_auth)])
def api_instances():
    active_ids = {item["id"] for item in DB.active_instances()}
    instance_cards = [
        item
        for item in MONITOR.overview().get("instances", [])
        if item.get("id") in active_ids
    ]
    return {
        "instances": instance_cards,
        "capacity": capacity_snapshot(),
    }


@app.get("/api/workspaces/retained", dependencies=[Depends(api_auth)])
def api_retained_workspaces():
    return {"workspaces": _retained_workspace_items()}


@app.get("/api/workspaces", dependencies=[Depends(api_auth)])
def api_workspaces():
    items = _workspace_items()
    counts = {
        key: sum(1 for item in items if item["status"] == key)
        for key in ("active", "retained", "orphan", "missing")
    }
    return {
        "workspaces": items,
        "summary": {
            "total": len(items),
            **counts,
            "used_bytes": sum(int(item.get("used_bytes") or 0) for item in items),
            "used_gb": round(
                sum(int(item.get("used_bytes") or 0) for item in items) / GIB, 2
            ),
        },
    }


@app.delete("/api/workspaces", dependencies=[Depends(api_auth)])
def api_delete_workspace(request: Request, path: str = Query(..., min_length=1)):
    ensure_csrf(request)
    workspace = _safe_workspace_path(path)
    if workspace is None:
        raise HTTPException(status_code=400, detail="无效的工作区路径")
    roots = {root.resolve() for root in settings.workspace_roots}
    if workspace.parent not in roots:
        raise HTTPException(status_code=400, detail="只能删除工作区根目录下的直接子目录")
    with CREATE_LOCK:
        items = _workspace_items()
        item = next(
            (entry for entry in items if entry["path"] == str(workspace)), None
        )
        if item is None:
            raise HTTPException(status_code=404, detail="工作区不存在")
        if item["status"] == "active":
            raise HTTPException(
                status_code=409,
                detail="该工作区正被实例使用，请先删除对应实例后再删除工作区",
            )
        if item["status"] == "missing" or not workspace.is_dir():
            raise HTTPException(status_code=409, detail="工作区目录不存在")
        if str(workspace) in _active_workspace_paths():
            raise HTTPException(
                status_code=409,
                detail="该工作区正被实例使用，请先删除对应实例后再删除工作区",
            )
        project_id = int(item.get("project_id") or 0)
        try:
            if project_id > 0:
                QUOTA.clear(project_id, workspace)
            else:
                QUOTA.remove(workspace)
            if workspace.exists() or workspace.is_symlink():
                QUOTA.remove(workspace)
            if workspace.exists() or workspace.is_symlink():
                raise HTTPException(status_code=500, detail="删除工作区失败：目录仍存在")
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("delete workspace failed: %s", workspace)
            raise HTTPException(
                status_code=500, detail=f"删除工作区失败：{exc}"
            ) from exc
        DB.release_workspace_claim(str(workspace))
        DB.add_event(
            "删除工作区",
            f"{item.get('instance_name') or item.get('name') or '-'} / "
            f"{item.get('customer_name') or '—'} / {workspace}",
            instance_id=item.get("instance_id") or None,
            ip=client_ip(request),
        )
    return {"ok": True, "path": str(workspace)}


@app.post("/api/instances", dependencies=[Depends(api_auth)])
def api_create_instance(request: Request, payload: InstanceCreate):
    ensure_csrf(request)
    if not settings.data_root_ready:
        raise HTTPException(
            status_code=400,
            detail=f"租户数据盘未挂载：{settings.data_root}。请先执行主机初始化脚本。",
        )
    if not DOCKER.ping():
        raise HTTPException(status_code=503, detail=f"Docker 不可用：{DOCKER.last_error}")
    with CREATE_LOCK:
        return _create_instance(request, payload)


def _create_instance(request: Request, payload: InstanceCreate) -> dict:
    image = (payload.image or settings.default_image).strip()
    if not image:
        raise HTTPException(status_code=400, detail="请选择镜像")
    if not DOCKER.image_exists(image):
        raise HTTPException(
            status_code=400,
            detail=f"镜像不存在：{image}。请先在“镜像”页面拉取，或构建 fastai/base:latest。",
        )
    instances = DB.active_instances()
    if len(instances) >= settings.max_instances:
        raise HTTPException(status_code=400, detail="实例数量已达到上限")
    if DB.one(
        "SELECT id FROM instances WHERE name=? AND deleted_at IS NULL", (payload.name,)
    ):
        raise HTTPException(status_code=409, detail=f"实例名称已存在：{payload.name}")

    gpu_snapshot = GPU.snapshot()
    gpu_count = len(gpu_snapshot)
    bad_gpus = [value for value in payload.gpu_ids if value >= gpu_count]
    if bad_gpus:
        raise HTTPException(
            status_code=400,
            detail=f"GPU 编号超出范围：{bad_gpus}（当前 {gpu_count} 张 GPU）",
        )
    if payload.shm_gb and payload.shm_gb > payload.memory_gb:
        raise HTTPException(status_code=400, detail="共享内存不能大于内存上限")
    if payload.reuse_instance_id and payload.restore_backup_id:
        raise HTTPException(
            status_code=400, detail="不能同时复用本地 workspace 和恢复备份 workspace"
        )
    restore_backup: dict | None = None
    if payload.restore_backup_id:
        restore_backup = DB.get_workspace_backup(payload.restore_backup_id)
        if restore_backup is None or restore_backup.get("status") != "stored":
            raise HTTPException(status_code=404, detail="备份 workspace 不存在或已恢复")
        backup_path = Path(str(restore_backup.get("backup_path") or ""))
        if not backup_path.is_dir():
            raise HTTPException(status_code=400, detail="备份目录中的 workspace 不存在")
        backup_used = int(restore_backup.get("size_bytes") or 0)
        if backup_used <= 0:
            try:
                proc = run_cmd(["du", "-sb", str(backup_path)], timeout=30)
                if proc.returncode == 0 and proc.stdout.strip():
                    backup_used = int(proc.stdout.split()[0])
            except Exception:  # noqa: BLE001
                pass
        if backup_used > int(payload.disk_gb) * GIB:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"备份 workspace 已使用 {backup_used / GIB:.2f} GB，"
                    f"超过申请配额 {payload.disk_gb} GB"
                ),
            )
    reuse = (
        _reuse_source(payload.reuse_instance_id, payload.disk_gb)
        if payload.reuse_instance_id
        else None
    )
    if reuse is not None:
        pool = settings.pool_for_path(reuse["path"])
        if pool is None:
            raise HTTPException(status_code=400, detail="源 workspace 所在存储池不可用")
    else:
        pool = select_storage_pool(payload.disk_gb)
    validate_capacity(payload, pool_id=pool["id"])
    expires_at = parse_expires_at(payload.expires_at)
    used_ports = DB.used_ports()
    ssh_port = resolve_port(
        payload.ssh_port,
        settings.ssh_port_start,
        settings.ssh_port_end,
        used_ports,
        "SSH",
    )
    used_ports.add(ssh_port)
    jupyter_port = resolve_port(
        payload.jupyter_port,
        settings.jupyter_port_start,
        settings.jupyter_port_end,
        used_ports,
        "Jupyter",
    )
    if ssh_port == jupyter_port:
        raise HTTPException(status_code=400, detail="SSH 与 Jupyter 端口不能相同")

    if payload.gpu_ids:
        idle_errors = IDLE.stop_for_gpus(payload.gpu_ids, reason="tenant create")
        if idle_errors:
            raise HTTPException(
                status_code=409,
                detail="停止 GPU 空闲任务失败：" + "；".join(idle_errors),
            )
        try:
            DOCKER.check_gpu_free_for_create(payload.gpu_ids)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    password = payload.password or generate_password()
    jupyter_token = generate_token()
    instance_id = short_id()
    temporary_name = f"fastai-tmp-{instance_id}"
    insert_data = {
        "id": instance_id,
        "name": payload.name,
        "container_name": temporary_name,
        "customer_name": payload.customer_name,
        "customer_contact": payload.customer_contact,
        "image": image,
        "gpu_ids": payload.gpu_ids,
        "cpu_cores": payload.cpu_cores,
        "cpu_threads": round(
            float(payload.cpu_cores) * settings.cpu_threads_per_core, 2
        ),
        "memory_gb": payload.memory_gb,
        "disk_gb": payload.disk_gb,
        "shm_gb": payload.shm_gb or min(settings.default_shm_gb, payload.memory_gb),
        "extra_env": payload.extra_env,
        "command": payload.command,
        "entrypoint": payload.entrypoint,
        "ssh_port": ssh_port,
        "jupyter_port": jupyter_port,
        "workspace_path": "",
        "secrets_path": "",
        "notes": payload.notes,
        "price_monthly": payload.price_monthly,
        "expires_at": expires_at,
        "status": "creating",
        "status_message": "",
        "project_id": 0,
    }
    try:
        instance = DB.insert_instance(insert_data)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail=f"实例名称已存在：{payload.name}") from exc

    seq = int(instance["seq"])
    slug = slugify(payload.name, f"gpu{seq}")
    container_name = f"fastai-{seq:03d}-{slug}"
    workspace = secrets_path = None
    container = None
    try:
        if reuse is not None:
            # Attach the retained directory in place: no copy, no rename.
            # The old path/project ID remain the source of truth for quota.
            workspace = reuse["path"]
            secrets_path = settings.secrets_dir / f"{seq:04d}"
            project_id = int(reuse["project_id"])
            quota_result = QUOTA.set_limit(
                project_id, workspace, payload.disk_gb
            )
            if settings.quota_mode == "xfs" and not quota_result.get("ok"):
                raise HTTPException(
                    status_code=500,
                    detail=(
                        "复用 workspace 的磁盘配额设置失败："
                        f"{quota_result.get('message', '')}"
                    ),
                )
        else:
            workspace, secrets_path, project_id, quota_result = (
                DOCKER.prepare_workspace(
                    seq, slug, payload.disk_gb, workspace_root=pool["root"]
                )
            )
            if restore_backup is not None:
                restored = QUOTA.restore_workspace(
                    str(restore_backup["backup_dir"]),
                    str(restore_backup["backup_name"]),
                    workspace,
                )
                if not restored.get("ok"):
                    raise HTTPException(
                        status_code=500,
                        detail="恢复 workspace 备份失败："
                        + str(restored.get("message") or ""),
                    )
                quota_result = QUOTA.set_limit(
                    project_id, workspace, payload.disk_gb
                )
                if settings.quota_mode == "xfs" and not quota_result.get("ok"):
                    raise HTTPException(
                        status_code=500,
                        detail="恢复 workspace 后的磁盘配额设置失败："
                        + str(quota_result.get("message") or ""),
                    )
        DB.update_instance(
            instance_id,
            workspace_path=str(workspace),
            secrets_path=str(secrets_path),
            project_id=project_id,
            container_name=container_name,
        )
        instance = get_instance_or_404(instance_id)
        container = DOCKER.create_container(
            instance,
            password=password,
            token=jupyter_token,
            authorized_keys=payload.authorized_keys,
            extra_env=payload.extra_env,
            command=payload.command,
            entrypoint=payload.entrypoint,
        )
        DB.update_instance(instance_id, container_id=container.id)
        instance = get_instance_or_404(instance_id)
        status = DOCKER.container_status(instance)
        DB.update_instance(
            instance_id,
            status=status.get("status", "created"),
            status_message=status.get("detail", ""),
        )
        DB.add_event(
            "创建实例",
            f"{payload.name} / {payload.customer_name} / {image} / GPU {','.join(map(str, payload.gpu_ids)) or '无'}",
            instance_id=instance_id,
            ip=client_ip(request),
        )
        instance = get_instance_or_404(instance_id)
        data = serialize_instance(
            instance,
            secrets={"ssh_password": password, "jupyter_token": jupyter_token},
            status=status,
            stats={},
            disk=MONITOR.disk_usage(instance) if settings.data_root_ready else {},
        )
        if reuse is not None:
            try:
                DB.claim_workspace(str(workspace), instance_id)
            except Exception as exc:  # noqa: BLE001
                # The active-path check still protects the workspace; the
                # claim is only for the retained-workspace picker.
                log.warning("claim reused workspace failed: %s", exc)
        warnings = (
            []
            if quota_result.get("hard")
            else [quota_result.get("message", "软配额模式")]
        )
        if restore_backup is not None:
            removal = QUOTA.remove_backup(
                str(restore_backup["backup_dir"]),
                str(restore_backup["backup_name"]),
            )
            if removal.get("ok"):
                DB.mark_workspace_backup_restored(
                    str(restore_backup["id"]), instance_id
                )
                DB.add_event(
                    "恢复工作区备份",
                    f"{restore_backup.get('original_name', '')} -> {workspace}",
                    instance_id=instance_id,
                    ip=client_ip(request),
                )
            else:
                warnings.append(
                    "实例已创建，但清理备份源失败：" + str(removal.get("message") or "")
                )
        return {
            "ok": True,
            "instance": data,
            "quota": quota_result,
            "warnings": warnings,
        }
    except HTTPException:
        _cleanup_failed_create(
            instance_id, container, workspace, secrets_path, reuse_source=reuse
        )
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("create instance failed")
        _cleanup_failed_create(
            instance_id, container, workspace, secrets_path, reuse_source=reuse
        )
        raise HTTPException(status_code=500, detail=f"创建失败：{exc}") from exc


def _cleanup_failed_create(
    instance_id: str,
    container,
    workspace: Path | None,
    secrets_path: Path | None,
    reuse_source: dict | None = None,
) -> None:
    try:
        if container is not None:
            container.remove(force=True, v=True)
    except Exception:  # noqa: BLE001
        pass
    instance = DB.get_instance_any(instance_id)
    if instance:
        if reuse_source:
            # NEVER clear/delete the retained source directory after a failed
            # restore. Only remove the new instance's secrets and restore the
            # quota limit it had before this attempt.
            try:
                QUOTA.set_limit(
                    int(reuse_source["project_id"]),
                    Path(reuse_source["path"]),
                    max(1, int(reuse_source["source"].get("disk_gb") or 1)),
                )
            except Exception:  # noqa: BLE001
                pass
        else:
            workspace_value = instance.get("workspace_path") or ""
            if workspace_value:
                try:
                    QUOTA.clear(
                        int(instance["project_id"]),
                        Path(workspace_value),
                    )
                except Exception:  # noqa: BLE001
                    pass
        secrets_value = instance.get("secrets_path") or ""
        if secrets_value:
            try:
                shutil.rmtree(Path(secrets_value), ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
    try:
        DB.execute("DELETE FROM instances WHERE id=?", (instance_id,))
    except Exception:  # noqa: BLE001
        pass


@app.get("/api/instances/{instance_id}", dependencies=[Depends(api_auth)])
def api_instance(instance_id: str):
    instance = get_instance_or_404(instance_id)
    status = DOCKER.container_status(instance) if DOCKER.ping() else {
        "status": instance.get("status"),
        "detail": DOCKER.last_error,
        "health": "unknown",
    }
    try:
        secrets = DOCKER.read_secrets(instance)
    except Exception:  # noqa: BLE001
        secrets = {"ssh_password": "", "jupyter_token": ""}
    # Use the 3-second monitor cache for the first paint. A live Docker
    # stats() call blocks for ~1s, which made the detail modal feel slow.
    card = overview_instance(instance_id) or {}
    stats = card.get("stats") or DOCKER.instance_stats(instance)
    disk = MONITOR.disk_usage(instance, fresh=True) if settings.data_root_ready else {}
    data = serialize_instance(
        instance,
        secrets=secrets,
        status=status,
        stats=stats,
        disk=disk,
    )
    events = DB.all(
        "SELECT * FROM events WHERE instance_id=? ORDER BY id DESC LIMIT 30",
        (instance_id,),
    )
    return {"instance": data, "events": events}


@app.post("/api/instances/{instance_id}/resize", dependencies=[Depends(api_auth)])
def api_resize_instance(
    request: Request, instance_id: str, payload: InstanceResize
):
    ensure_csrf(request)
    if not settings.data_root_ready:
        raise HTTPException(
            status_code=400,
            detail=f"租户数据盘未挂载：{settings.data_root}",
        )
    if not DOCKER.ping():
        raise HTTPException(
            status_code=503, detail=f"Docker 不可用：{DOCKER.last_error}"
        )
    with CREATE_LOCK:
        return _resize_instance(request, instance_id, payload)


def _resize_instance(
    request: Request, instance_id: str, payload: InstanceResize
) -> dict:
    instance = get_instance_or_404(instance_id)
    old_threads = instance_threads(instance)
    old_cpu = old_threads / max(1, settings.cpu_threads_per_core)
    old_mem = int(instance["memory_gb"])
    old_disk = int(instance["disk_gb"])
    old_shm = int(instance["shm_gb"])
    old_gpus = sorted(int(value) for value in instance.get("gpu_ids", []))

    new_cpu = (
        float(payload.cpu_cores)
        if payload.cpu_cores is not None
        else float(old_cpu)
    )
    new_mem = (
        int(payload.memory_gb) if payload.memory_gb is not None else old_mem
    )
    new_disk = (
        int(payload.disk_gb) if payload.disk_gb is not None else old_disk
    )
    new_shm = (
        int(payload.shm_gb) if payload.shm_gb is not None else old_shm
    )
    new_gpus = (
        sorted(int(value) for value in payload.gpu_ids)
        if payload.gpu_ids is not None
        else old_gpus
    )

    cpu_changed = abs(new_cpu - old_cpu) > 1e-6
    mem_changed = new_mem != old_mem
    disk_changed = new_disk != old_disk
    shm_changed = new_shm != old_shm
    gpu_changed = new_gpus != old_gpus

    if new_shm > new_mem:
        raise HTTPException(status_code=400, detail="共享内存不能大于内存上限")

    # A stopped instance may have a GPU task running. Any operation that rebuilds
    # the tenant container must stop the idle workload first, not just the
    # operations that change the GPU set.
    if cpu_changed or mem_changed or shm_changed or gpu_changed:
        idle_targets = new_gpus if gpu_changed else old_gpus
        if idle_targets:
            idle_errors = IDLE.stop_for_gpus(
                idle_targets, reason="tenant resize"
            )
            if idle_errors:
                raise HTTPException(
                    status_code=409,
                    detail="停止 GPU 空闲任务失败：" + "；".join(idle_errors),
                )

    if gpu_changed:
        gpu_count = len(GPU.snapshot())
        bad_gpus = [value for value in new_gpus if value >= gpu_count]
        if bad_gpus:
            raise HTTPException(
                status_code=400,
                detail=f"GPU 编号超出范围：{bad_gpus}（当前 {gpu_count} 张）",
            )
        if new_gpus:
            conflict = DOCKER.gpu_conflicts(
                new_gpus, exclude_instance_id=instance_id
            )
            if conflict["conflicts"]:
                raise HTTPException(
                    status_code=409,
                    detail="；".join(
                        item["reason"] for item in conflict["conflicts"]
                    ),
                )

    others = capacity_without(instance_id)
    if cpu_changed and others["cpu"] + new_cpu > settings.cpu_capacity + 1e-6:
        remaining = max(0.0, settings.cpu_capacity - others["cpu"])
        raise HTTPException(
            status_code=400,
            detail=f"CPU 不足：其他实例已占用 {others['cpu']:g} 核，剩余 {remaining:g} 核",
        )
    if mem_changed and others["memory_gb"] + new_mem > settings.mem_capacity_gb:
        remaining = max(0, settings.mem_capacity_gb - others["memory_gb"])
        raise HTTPException(
            status_code=400,
            detail=f"内存不足：其他实例已占用 {others['memory_gb']} GB，剩余 {remaining} GB",
        )

    project_id = int(instance["project_id"])
    workspace = Path(instance["workspace_path"])
    quota_result = {
        "ok": True,
        "hard": settings.quota_mode == "xfs",
        "message": "",
    }
    if disk_changed:
        pool = settings.pool_for_path(instance["workspace_path"])
        snapshot = capacity_snapshot()
        pool_card = next(
            (
                item
                for item in snapshot.get("pools", [])
                if pool is not None and item["id"] == pool["id"]
            ),
            None,
        )
        if pool_card is not None:
            workspace_capacity = float(pool_card["capacity_gb"])
            other_disk = max(0.0, float(pool_card["allocated_gb"]) - old_disk)
        else:
            try:
                data_usage = psutil.disk_usage(str(settings.data_root))
                workspace_capacity = data_usage.total / GIB - settings.disk_reserve_gb
            except OSError:
                workspace_capacity = 0
            other_disk = float(others["disk_gb"])
        if workspace_capacity and other_disk + new_disk > workspace_capacity:
            remaining = max(0.0, workspace_capacity - other_disk)
            raise HTTPException(
                status_code=400,
                detail=f"磁盘配额不足：其他实例已占用 {other_disk:.0f} GB，剩余 {remaining:.0f} GB",
            )
        usage = MONITOR.disk_usage(instance, fresh=True)
        used_gb = usage.get("used_bytes", 0) / GIB
        if new_disk < used_gb - 0.05:
            raise HTTPException(
                status_code=400,
                detail=f"当前 /workspace 已使用 {used_gb:.1f} GB，不能把配额降到 {new_disk} GB",
            )
        quota_result = QUOTA.set_limit(project_id, workspace, new_disk)
        if settings.quota_mode == "xfs" and not quota_result.get("ok"):
            raise HTTPException(
                status_code=500,
                detail=f"磁盘配额设置失败：{quota_result.get('message')}",
            )

    needs_restart = cpu_changed or mem_changed or shm_changed or gpu_changed

    if not (cpu_changed or mem_changed or disk_changed or shm_changed or gpu_changed):
        try:
            secrets = DOCKER.read_secrets(instance)
        except Exception:  # noqa: BLE001
            secrets = {"ssh_password": "", "jupyter_token": ""}
        data = serialize_instance(
            instance,
            secrets=secrets,
            status=DOCKER.container_status(instance)
            if DOCKER.ping()
            else {"status": instance.get("status")},
            stats={},
            disk=MONITOR.disk_usage(instance, fresh=True),
        )
        return {
            "ok": True,
            "restarted": False,
            "instance": data,
            "quota": quota_result,
        }

    if not needs_restart:
        DB.update_instance(instance_id, disk_gb=new_disk)
        DB.add_event(
            "调整磁盘配额",
            f"{instance['name']}: {old_disk}GB → {new_disk}GB",
            instance_id=instance_id,
            ip=client_ip(request),
        )
        instance = get_instance_or_404(instance_id)
        try:
            secrets = DOCKER.read_secrets(instance)
        except Exception:  # noqa: BLE001
            secrets = {"ssh_password": "", "jupyter_token": ""}
        data = serialize_instance(
            instance,
            secrets=secrets,
            status=DOCKER.container_status(instance)
            if DOCKER.ping()
            else {"status": instance.get("status")},
            stats={},
            disk=MONITOR.disk_usage(instance, fresh=True),
        )
        return {
            "ok": True,
            "restarted": False,
            "instance": data,
            "quota": quota_result,
        }

    try:
        secrets = DOCKER.read_secrets(instance)
    except Exception:  # noqa: BLE001
        secrets = {"ssh_password": "", "jupyter_token": ""}
    password = secrets.get("ssh_password") or generate_password()
    token = secrets.get("jupyter_token") or generate_token()
    keys_path = Path(instance["secrets_path"]) / "authorized_keys"
    try:
        authorized_keys = keys_path.read_text().strip()
    except OSError:
        authorized_keys = ""

    new_instance = dict(instance)
    new_instance.update(
        {
            "cpu_cores": new_cpu,
            "cpu_threads": round(
                new_cpu * settings.cpu_threads_per_core, 2
            ),
            "memory_gb": new_mem,
            "disk_gb": new_disk,
            "shm_gb": new_shm,
            "gpu_ids": new_gpus,
        }
    )
    new_container = None
    try:
        new_container = DOCKER.recreate_for_resize(
            new_instance,
            password=password,
            token=token,
            authorized_keys=authorized_keys,
            extra_env=new_instance.get("extra_env") or {},
            command=new_instance.get("command"),
            entrypoint=new_instance.get("entrypoint"),
        )
        created = dict(new_instance, container_id=new_container.id)
        status = DOCKER.container_status(created)
        DB.update_instance(
            instance_id,
            cpu_cores=new_cpu,
            cpu_threads=round(
                new_cpu * settings.cpu_threads_per_core, 2
            ),
            memory_gb=new_mem,
            disk_gb=new_disk,
            shm_gb=new_shm,
            gpu_ids=new_gpus,
            container_id=new_container.id,
            status=status.get("status", "running"),
            status_message=status.get("detail", ""),
        )
        DB.add_event(
            "调整资源",
            f"{instance['name']}: CPU {old_cpu:g}→{new_cpu:g}核, "
            f"内存 {old_mem}→{new_mem}GB, 磁盘 {old_disk}→{new_disk}GB, "
            f"GPU {old_gpus}→{new_gpus}, 共享内存 {old_shm}→{new_shm}GB；容器已重建",
            instance_id=instance_id,
            ip=client_ip(request),
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("resize failed")
        if new_container is not None:
            try:
                new_container.remove(force=True, v=True)
            except Exception:  # noqa: BLE001
                pass
        QUOTA.set_limit(project_id, workspace, old_disk)
        rollback_ok = False
        try:
            rollback = DOCKER.create_container(
                instance,
                password=password,
                token=token,
                authorized_keys=authorized_keys,
                extra_env=instance.get("extra_env") or {},
                command=instance.get("command"),
                entrypoint=instance.get("entrypoint"),
            )
            rollback_status = DOCKER.container_status(
                dict(instance, container_id=rollback.id)
            )
            DB.update_instance(
                instance_id,
                container_id=rollback.id,
                status=rollback_status.get("status", "running"),
                status_message="资源调整失败，已回滚",
            )
            rollback_ok = True
        except Exception as rollback_exc:  # noqa: BLE001
            log.exception("resize rollback failed")
            DB.update_instance(
                instance_id,
                status="error",
                status_message=f"资源调整失败且回滚失败：{rollback_exc}",
            )
        detail = f"调整资源失败：{exc}"
        if rollback_ok:
            detail += "；已回滚到原配置"
        raise HTTPException(status_code=500, detail=detail) from exc

    instance = get_instance_or_404(instance_id)
    try:
        secrets = DOCKER.read_secrets(instance)
    except Exception:  # noqa: BLE001
        secrets = {"ssh_password": password, "jupyter_token": token}
    card = overview_instance(instance_id) or {}
    status = DOCKER.container_status(instance) if DOCKER.ping() else {
        "status": instance.get("status"),
        "detail": "",
        "health": "unknown",
    }
    data = serialize_instance(
        instance,
        secrets=secrets,
        status=status,
        stats=card.get("stats") or {},
        disk=MONITOR.disk_usage(instance, fresh=True),
    )
    return {
        "ok": True,
        "restarted": True,
        "instance": data,
        "quota": quota_result,
    }


@app.patch("/api/instances/{instance_id}", dependencies=[Depends(api_auth)])
def api_update_instance(request: Request, instance_id: str, payload: InstanceUpdate):
    ensure_csrf(request)
    instance = get_instance_or_404(instance_id)
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        return {"ok": True, "instance": serialize_instance(instance)}
    if "cpu_cores" in fields or "memory_gb" in fields:
        raise HTTPException(
            status_code=400,
            detail="CPU / 内存变更需要删除实例后重建；如需保留数据，删除时勾选“保留工作区数据”。",
        )
    update_fields: dict[str, Any] = {}
    for key in ("customer_name", "customer_contact", "notes", "price_monthly"):
        if key in fields:
            update_fields[key] = fields[key]
    if "expires_at" in fields:
        update_fields["expires_at"] = parse_expires_at(fields["expires_at"])
    DB.update_instance(instance_id, **update_fields)
    DB.add_event(
        "编辑实例",
        f"{instance['name']}: " + ", ".join(update_fields.keys()),
        instance_id=instance_id,
        ip=client_ip(request),
    )
    instance = get_instance_or_404(instance_id)
    return {"ok": True, "instance": serialize_instance(instance)}


@app.post("/api/instances/{instance_id}/start", dependencies=[Depends(api_auth)])
def api_start_instance(request: Request, instance_id: str):
    ensure_csrf(request)
    instance = get_instance_or_404(instance_id)
    if instance.get("gpu_ids"):
        idle_errors = IDLE.stop_for_gpus(
            [int(value) for value in instance["gpu_ids"]],
            reason="tenant start",
        )
        if idle_errors:
            raise HTTPException(
                status_code=409,
                detail="停止 GPU 空闲任务失败：" + "；".join(idle_errors),
            )
    try:
        status = DOCKER.start_instance(instance)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.update_instance(
        instance_id, status=status.get("status", "running"), status_message=status.get("detail", "")
    )
    DB.add_event("启动实例", instance["name"], instance_id=instance_id, ip=client_ip(request))
    return {"ok": True, "status": status}


@app.post("/api/instances/{instance_id}/stop", dependencies=[Depends(api_auth)])
def api_stop_instance(request: Request, instance_id: str):
    ensure_csrf(request)
    instance = get_instance_or_404(instance_id)
    try:
        status = DOCKER.stop_instance(instance)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.update_instance(
        instance_id, status=status.get("status", "stopped"), status_message=status.get("detail", "")
    )
    DB.add_event("停止实例", instance["name"], instance_id=instance_id, ip=client_ip(request))
    return {"ok": True, "status": status}


@app.post("/api/instances/{instance_id}/restart", dependencies=[Depends(api_auth)])
def api_restart_instance(request: Request, instance_id: str):
    ensure_csrf(request)
    instance = get_instance_or_404(instance_id)
    if instance.get("gpu_ids"):
        idle_errors = IDLE.stop_for_gpus(
            [int(value) for value in instance["gpu_ids"]],
            reason="tenant restart",
        )
        if idle_errors:
            raise HTTPException(
                status_code=409,
                detail="停止 GPU 空闲任务失败：" + "；".join(idle_errors),
            )
    try:
        status = DOCKER.restart_instance(instance)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.update_instance(
        instance_id, status=status.get("status", "running"), status_message=status.get("detail", "")
    )
    DB.add_event("重启实例", instance["name"], instance_id=instance_id, ip=client_ip(request))
    return {"ok": True, "status": status}


@app.delete("/api/instances/{instance_id}", dependencies=[Depends(api_auth)])
def api_delete_instance(
    request: Request,
    instance_id: str,
    keep_data: bool = Query(False),
):
    ensure_csrf(request)
    instance = get_instance_or_404(instance_id)
    with CREATE_LOCK:
        DOCKER.remove_instance(instance, keep_data=keep_data)
        DB.soft_delete_instance(instance_id)
        workspace = _safe_workspace_path(instance.get("workspace_path"))
        if workspace is not None:
            DB.release_workspace_claim(str(workspace))
    DB.add_event(
        "删除实例",
        f"{instance['name']} / {'保留数据' if keep_data else '删除数据'}",
        instance_id=instance_id,
        ip=client_ip(request),
    )
    return {"ok": True}


@app.post("/api/instances/{instance_id}/reset-secret", dependencies=[Depends(api_auth)])
def api_reset_secret(
    request: Request, instance_id: str, payload: SecretReset | None = None
):
    ensure_csrf(request)
    instance = get_instance_or_404(instance_id)
    payload = payload or SecretReset()
    password = payload.password or generate_password()
    token = generate_token()
    authorized_keys = payload.authorized_keys or ""
    DOCKER.write_secrets(
        Path(instance["secrets_path"]), password, token, authorized_keys
    )
    container = DOCKER.get_container(instance)
    if container is not None and container.status == "running":
        try:
            container.restart(timeout=15)
        except Exception as exc:  # noqa: BLE001
            log.warning("restart after secret reset failed: %s", exc)
    DB.add_event("重置密码", instance["name"], instance_id=instance_id, ip=client_ip(request))
    secrets = {"ssh_password": password, "jupyter_token": token}
    return {
        "ok": True,
        "secrets": secrets,
        "connection": connection_info(instance, secrets),
    }


@app.get("/api/instances/{instance_id}/logs", dependencies=[Depends(api_auth)])
def api_instance_logs(
    instance_id: str, tail: int = Query(200, ge=1, le=5000)
):
    instance = get_instance_or_404(instance_id)
    return {"logs": DOCKER.logs(instance, tail=tail)}


@app.get("/api/instances/{instance_id}/stats", dependencies=[Depends(api_auth)])
def api_instance_stats(instance_id: str):
    instance = get_instance_or_404(instance_id)
    status = DOCKER.container_status(instance) if DOCKER.ping() else {"status": instance.get("status")}
    stats = DOCKER.instance_stats(instance)
    disk = MONITOR.disk_usage(instance, fresh=True) if settings.data_root_ready else {}
    return {
        "status": status,
        "stats": stats,
        "disk": disk,
        "container_size": DOCKER.container_size(instance),
    }


# ----------------------------------------------------------------------
# GPU
# ----------------------------------------------------------------------
@app.get("/api/gpu/topology", dependencies=[Depends(api_auth)])
def api_gpu_topology():
    overview = MONITOR.overview()
    return {
        "gpus": overview.get("gpus", []),
        "topology": overview.get("topology", {}),
        "driver": overview.get("driver", {}),
        "allocations": DOCKER.gpu_allocations(),
    }


@app.post("/api/gpu/{gpu_index}/power", dependencies=[Depends(api_auth)])
def api_set_gpu_power(
    request: Request, gpu_index: int, payload: PowerLimitUpdate
):
    ensure_csrf(request)
    gpus = GPU.snapshot()
    gpu = next((item for item in gpus if int(item["index"]) == gpu_index), None)
    if gpu is None:
        raise HTTPException(status_code=404, detail=f"GPU{gpu_index} 不存在")
    min_w = float(gpu.get("power_min_w") or 0)
    max_w = float(gpu.get("power_max_w") or 0)
    if min_w > 0 and max_w > 0 and not (min_w <= payload.watts <= max_w):
        raise HTTPException(
            status_code=400,
            detail=f"GPU{gpu_index} 功耗上限必须在 {min_w:g}-{max_w:g} W 之间",
        )
    try:
        result = GPU.set_power_limit(gpu_index, payload.watts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    DB.add_event(
        "设置功耗",
        f"GPU{gpu_index}: {payload.watts}W",
        ip=client_ip(request),
    )
    updated = dict(
        next(
            (item for item in GPU.snapshot() if int(item["index"]) == gpu_index),
            gpu,
        )
    )
    if result:
        for key in ("power_limit_w", "power_min_w", "power_max_w"):
            if key in result:
                updated[key] = result[key]
    return {"ok": True, "gpu": updated, "result": result}


# ----------------------------------------------------------------------
# Idle GPU workload (optional fallback, e.g. a batch job)
# ----------------------------------------------------------------------
def _ensure_gpu_index(gpu_index: int) -> None:
    if gpu_index not in {int(item["index"]) for item in GPU.snapshot()}:
        raise HTTPException(status_code=404, detail=f"GPU{gpu_index} 不存在")


@app.get("/api/idle", dependencies=[Depends(api_auth)])
def api_idle():
    return {"gpus": IDLE.snapshot(force=True)}


@app.put("/api/idle/{gpu_index}", dependencies=[Depends(api_auth)])
def api_idle_config(
    request: Request, gpu_index: int, payload: IdleConfigUpdate
):
    ensure_csrf(request)
    _ensure_gpu_index(gpu_index)
    try:
        gpus = IDLE.update_config(
            gpu_index,
            enabled=payload.enabled,
            image=payload.image,
            command=payload.command,
            env=payload.env,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    DB.add_event(
        "配置空闲任务",
        f"GPU{gpu_index}: {'启用' if payload.enabled else '停用'}",
        ip=client_ip(request),
    )
    return {"ok": True, "gpus": gpus}


@app.post("/api/idle/{gpu_index}/start", dependencies=[Depends(api_auth)])
def api_idle_start(request: Request, gpu_index: int):
    ensure_csrf(request)
    _ensure_gpu_index(gpu_index)
    row = DB.get_idle_gpu(gpu_index)
    if row is None:
        raise HTTPException(status_code=404, detail=f"GPU{gpu_index} 不存在")
    try:
        if not row["enabled"]:
            IDLE.update_config(
                gpu_index,
                enabled=True,
                image=row["image"],
                command=row["command"],
                env=row["env"],
            )
        else:
            IDLE.start_workload(gpu_index)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.add_event(
        "启动空闲任务",
        f"GPU{gpu_index}",
        ip=client_ip(request),
    )
    return {"ok": True, "gpus": IDLE.snapshot(force=True)}


@app.post("/api/idle/{gpu_index}/stop", dependencies=[Depends(api_auth)])
def api_idle_stop(request: Request, gpu_index: int):
    ensure_csrf(request)
    _ensure_gpu_index(gpu_index)
    IDLE.disable(gpu_index)
    DB.add_event(
        "停止空闲任务",
        f"GPU{gpu_index}（已关闭自动启动）",
        ip=client_ip(request),
    )
    return {"ok": True, "gpus": IDLE.snapshot(force=True)}


@app.get("/api/idle/{gpu_index}/logs", dependencies=[Depends(api_auth)])
def api_idle_logs(
    gpu_index: int, tail: int = Query(200, ge=1, le=5000)
):
    _ensure_gpu_index(gpu_index)
    return {"logs": IDLE.logs(gpu_index, tail=tail)}


# ----------------------------------------------------------------------
# Manual GPU stress test (separate from auto-start idle workload config)
# ----------------------------------------------------------------------
@app.get("/api/stress", dependencies=[Depends(api_auth)])
def api_stress():
    return STRESS.payload()


@app.post("/api/stress/start-all", dependencies=[Depends(api_auth)])
def api_stress_start_all(request: Request):
    ensure_csrf(request)
    if not DOCKER.ping():
        raise HTTPException(status_code=503, detail=f"Docker 不可用：{DOCKER.last_error}")
    with CREATE_LOCK:
        try:
            payload = STRESS.start_all()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    started = payload.get("started") or []
    if started:
        DB.add_event(
            "启动压力测试",
            f"全部 GPU：已启动 {','.join(f'GPU{value}' for value in started)}",
            ip=client_ip(request),
        )
    return payload


@app.post("/api/stress/stop-all", dependencies=[Depends(api_auth)])
def api_stress_stop_all(request: Request):
    ensure_csrf(request)
    with CREATE_LOCK:
        try:
            payload = STRESS.stop_all()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.add_event("停止压力测试", "全部 GPU", ip=client_ip(request))
    return payload


@app.post("/api/stress/{gpu_index}/start", dependencies=[Depends(api_auth)])
def api_stress_start(request: Request, gpu_index: int):
    ensure_csrf(request)
    _ensure_gpu_index(gpu_index)
    if not DOCKER.ping():
        raise HTTPException(status_code=503, detail=f"Docker 不可用：{DOCKER.last_error}")
    with CREATE_LOCK:
        try:
            payload = STRESS.start_one(gpu_index)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.add_event("启动压力测试", f"GPU{gpu_index}", ip=client_ip(request))
    return payload


@app.post("/api/stress/{gpu_index}/stop", dependencies=[Depends(api_auth)])
def api_stress_stop(request: Request, gpu_index: int):
    ensure_csrf(request)
    _ensure_gpu_index(gpu_index)
    with CREATE_LOCK:
        try:
            payload = STRESS.stop_one(gpu_index)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    DB.add_event("停止压力测试", f"GPU{gpu_index}", ip=client_ip(request))
    return payload


# ----------------------------------------------------------------------
# Images / tasks
# ----------------------------------------------------------------------
@app.get("/api/images", dependencies=[Depends(api_auth)])
def api_images():
    return {
        "images": DOCKER.list_images(),
        "base_image": settings.default_image,
        "base_image_ready": DOCKER.image_exists(settings.default_image),
    }


@app.post("/api/images/pull", dependencies=[Depends(api_auth)])
def api_pull_image(request: Request, payload: ImagePull):
    ensure_csrf(request)
    if not DOCKER.ping():
        raise HTTPException(status_code=503, detail=f"Docker 不可用：{DOCKER.last_error}")
    task = TASKS.run("pull", f"拉取镜像 {payload.image}", DOCKER.pull_image, payload.image)
    return task.as_dict()


@app.get("/api/tasks", dependencies=[Depends(api_auth)])
def api_tasks():
    return {"tasks": TASKS.list()}


@app.get("/api/tasks/{task_id}", dependencies=[Depends(api_auth)])
def api_task(task_id: str):
    task = TASKS.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task.as_dict()


# ----------------------------------------------------------------------
# System
# ----------------------------------------------------------------------
@app.get("/api/system", dependencies=[Depends(api_auth)])
def api_system():
    docker_info = DOCKER.info()
    driver = GPU.driver_info()
    disks = []
    for label, path in (
        ("系统盘 /", "/"),
        ("现有数据盘 /mnt/data", "/mnt/data"),
        ("租户数据盘", str(settings.data_root)),
    ):
        try:
            usage = psutil.disk_usage(path)
            mounted = (
                settings.data_root_ready
                if path == str(settings.data_root)
                else os.path.ismount(path)
            )
            disks.append(
                {
                    "label": label,
                    "path": path,
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "percent": usage.percent,
                    "mounted": mounted,
                }
            )
        except OSError:
            disks.append(
                {
                    "label": label,
                    "path": path,
                    "total": 0,
                    "used": 0,
                    "free": 0,
                    "percent": 0,
                    "mounted": False,
                }
            )
    service_status = {}
    for unit in ("fastai-panel", "fastai-docker", "docker", "containerd"):
        try:
            import subprocess

            proc = subprocess.run(
                ["systemctl", "is-active", unit],
                capture_output=True,
                text=True,
                timeout=3,
            )
            service_status[unit] = proc.stdout.strip() or "unknown"
        except Exception:  # noqa: BLE001
            service_status[unit] = "unknown"
    db_size = 0
    try:
        db_size = Path(settings.db_path).stat().st_size
    except OSError:
        pass
    return {
        "host": {
            "hostname": os.uname().nodename,
            "kernel": os.uname().release,
            "platform": " ".join(os.uname()),
            "uptime": int(time.time() - psutil.boot_time()),
            "cpu_count": psutil.cpu_count(logical=True),
            "cpu_physical": psutil.cpu_count(logical=False),
            "cpu_sockets": settings.cpu_sockets,
            "cpu_threads_per_core": settings.cpu_threads_per_core,
            "mem_total": psutil.virtual_memory().total,
        },
        "docker": docker_info,
        "gpu": driver,
        "quota": QUOTA.status(),
        "disks": disks,
        "mount_options": MONITOR.overview().get("host", {}).get("mount_options", {}),
        "services": service_status,
        "data_root": str(settings.data_root),
        "data_root_ready": settings.data_root_ready,
        "db_path": str(settings.db_path),
        "db_size": db_size,
        "base_image": settings.default_image,
        "base_image_ready": DOCKER.image_exists(settings.default_image),
        "capacity": capacity_snapshot(),
        "settings": settings.as_public_dict(),
        "version": VERSION,
    }


@app.get("/api/system/logs", dependencies=[Depends(api_auth)])
def api_system_logs(
    unit: str = Query("fastai-panel"),
    lines: int = Query(200, ge=1, le=2000),
):
    allowed = {"fastai-panel", "fastai-docker", "docker", "containerd"}
    if unit not in allowed:
        raise HTTPException(status_code=400, detail="不允许读取该服务日志")
    try:
        import subprocess

        proc = subprocess.run(
            ["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return {
            "unit": unit,
            "lines": proc.stdout.splitlines(),
            "error": (proc.stderr or "").strip(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"unit": unit, "lines": [], "error": str(exc)}


@app.post("/api/system/build-base", dependencies=[Depends(api_auth)])
def api_build_base(request: Request, payload: BuildBase):
    ensure_csrf(request)
    if not DOCKER.ping():
        raise HTTPException(status_code=503, detail=f"Docker 不可用：{DOCKER.last_error}")
    task = TASKS.run(
        "build",
        f"构建 {payload.tag}",
        DOCKER.build_base_image,
        payload.tag,
        payload.base_image,
    )
    return task.as_dict()


@app.post("/api/system/backup", dependencies=[Depends(api_auth)])
def api_backup(request: Request):
    ensure_csrf(request)
    backup_dir = (
        settings.backups_dir
        if settings.data_root_ready
        else settings.data_dir / "backups"
    )
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"fastai-backup-{stamp}.tar.gz"
    try:
        with tarfile.open(target, "w:gz") as archive:
            db_path = Path(settings.db_path)
            if db_path.exists():
                archive.add(db_path, arcname="fastai.db")
            env_path = BASE_DIR / ".env"
            if env_path.exists():
                archive.add(env_path, arcname=".env")
            secrets_dir = settings.secrets_dir
            if secrets_dir.exists():
                archive.add(secrets_dir, arcname="secrets")
            dockerfile = BASE_DIR / "docker" / "base" / "Dockerfile"
            if dockerfile.exists():
                archive.add(dockerfile, arcname="Dockerfile")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"备份失败：{exc}") from exc
    DB.add_event("创建备份", str(target), ip=client_ip(request))
    return {
        "ok": True,
        "path": str(target),
        "size": target.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


# ----------------------------------------------------------------------
# Events / metrics / settings
# ----------------------------------------------------------------------
@app.get("/api/events", dependencies=[Depends(api_auth)])
def api_events(limit: int = Query(50, ge=1, le=500)):
    return {"events": DB.list_events(limit=limit)}


@app.get("/api/metrics/history", dependencies=[Depends(api_auth)])
def api_history(minutes: int = Query(60, ge=5, le=10080)):
    return MONITOR.history(minutes)


@app.get("/api/me", dependencies=[Depends(api_auth)])
def api_me():
    return {
        "username": get_admin_username(DB, settings),
        "version": VERSION,
        "settings": settings.as_public_dict(),
    }


@app.get("/api/settings", dependencies=[Depends(api_auth)])
def api_settings():
    return {
        "settings": settings.as_public_dict(),
        "editable": {
            "panel_title": settings.panel_title,
            "public_host": settings.public_host,
            "default_image": settings.default_image,
            "currency": settings.currency,
            "auto_stop_expired": settings.auto_stop_expired,
        },
        "admin_username": get_admin_username(DB, settings),
    }


@app.post("/api/settings", dependencies=[Depends(api_auth)])
def api_update_settings(request: Request, payload: SettingsUpdate):
    ensure_csrf(request)
    fields = payload.model_dump(exclude_unset=True)
    for key in ("panel_title", "public_host", "default_image", "currency"):
        if key in fields and fields[key] is not None:
            value = str(fields[key]).strip()
            if not value:
                continue
            setattr(settings, key, value)
            DB.set_setting(key, value)
    if "auto_stop_expired" in fields and fields["auto_stop_expired"] is not None:
        settings.auto_stop_expired = bool(fields["auto_stop_expired"])
        DB.set_setting("auto_stop_expired", "1" if settings.auto_stop_expired else "0")
    DB.add_event("修改设置", ", ".join(fields.keys()), ip=client_ip(request))
    return {"ok": True, "settings": settings.as_public_dict()}


@app.post("/api/settings/password", dependencies=[Depends(api_auth)])
def api_change_password(request: Request, payload: PasswordChange):
    ensure_csrf(request)
    stored = DB.get_setting("admin_password_hash")
    if not verify_password(payload.current_password, stored):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    set_admin_password(DB, payload.new_password)
    # Keep the recovery hash in .env in sync and remove the one-time password
    # note. The database remains the authoritative login source.
    try:
        new_hash = DB.get_setting("admin_password_hash") or ""
        env_path = BASE_DIR / ".env"
        text = env_path.read_text()
        text = re.sub(
            r"^FASTAI_ADMIN_PASSWORD_HASH=.*$",
            f"FASTAI_ADMIN_PASSWORD_HASH='{new_hash}'",
            text,
            flags=re.MULTILINE,
        )
        env_path.write_text(text)
        env_path.chmod(0o600)
        (settings.data_dir / "initial_admin_password.txt").unlink(missing_ok=True)
    except OSError as exc:  # noqa: BLE001
        log.warning("could not update .env after password change: %s", exc)
    DB.add_event("修改管理员密码", "", ip=client_ip(request))
    return {"ok": True}


# ----------------------------------------------------------------------
# GPU / instance hourly usage report
# ----------------------------------------------------------------------
def usage_report_for(
    range_key: str, start: str | None = None, end: str | None = None
) -> dict:
    overview = MONITOR.overview()
    gpu_indices: list[int] = []
    for gpu in overview.get("gpus") or []:
        try:
            gpu_indices.append(int(gpu.get("index")))
        except (TypeError, ValueError):
            continue
    if start or end:
        if not start or not end:
            raise HTTPException(status_code=400, detail="自定义时间段需要同时提供开始和结束时间")
        try:
            start_ts = parse_local_datetime(start)
            end_ts = parse_local_datetime(end)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if start_ts is None or end_ts is None or end_ts <= start_ts:
            raise HTTPException(status_code=400, detail="结束时间必须晚于开始时间")
        if end_ts - start_ts > 366 * 86400:
            raise HTTPException(status_code=400, detail="自定义时间段最长支持 366 天")
        return build_usage_report(
            DB,
            "custom",
            gpu_indices=gpu_indices,
            start_ts=start_ts,
            end_ts=end_ts,
        )
    return build_usage_report(DB, range_key, gpu_indices=gpu_indices)


@app.get("/api/usage", dependencies=[Depends(api_auth)])
def api_usage(
    range_key: str = Query("24h", alias="range"),
    start: str | None = Query(None),
    end: str | None = Query(None),
):
    return usage_report_for(range_key, start, end)


# ----------------------------------------------------------------------
# Rental history / revenue report
# ----------------------------------------------------------------------
def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def rental_report() -> dict:
    """Build rental history and prorated revenue from local instance rows.

    Revenue is intentionally an estimate: price_monthly / 30 * rental_days.
    Active rentals are calculated up to now; completed rentals stop at
    deleted_at. This keeps the report useful with the existing schema.
    """
    now = datetime.now(timezone.utc)
    records: list[dict] = []
    for item in DB.list_instances(include_deleted=True):
        created = _parse_iso_utc(item.get("created_at")) or now
        deleted = _parse_iso_utc(item.get("deleted_at"))
        end = deleted or now
        if end < created:
            end = created
        days = (end - created).total_seconds() / 86400.0
        monthly = float(item.get("price_monthly") or 0)
        revenue = monthly * days / 30.0
        is_active = item.get("deleted_at") is None
        gpu_ids = [int(value) for value in (item.get("gpu_ids") or [])]
        pool = settings.pool_for_path(item.get("workspace_path") or "")
        records.append(
            {
                "id": item.get("id"),
                "name": item.get("name") or "",
                "customer_name": item.get("customer_name") or "",
                "customer_contact": item.get("customer_contact") or "",
                "status": item.get("status") or ("deleted" if not is_active else "unknown"),
                "rental_state": "active" if is_active else "completed",
                "gpu_ids": gpu_ids,
                "gpu_label": (
                    "无 GPU"
                    if not gpu_ids
                    else f"GPU{', GPU'.join(str(value) for value in gpu_ids)}"
                ),
                "cpu_cores": item.get("cpu_cores"),
                "memory_gb": item.get("memory_gb"),
                "disk_gb": item.get("disk_gb"),
                "image": item.get("image") or "",
                "price_monthly": round(monthly, 2),
                "created_at": item.get("created_at"),
                "deleted_at": item.get("deleted_at"),
                "expires_at": item.get("expires_at"),
                "rental_days": round(days, 2),
                "estimated_revenue": round(revenue, 2),
                "expired": is_expired(item.get("expires_at")),
                "days_left": days_left(item.get("expires_at")),
                "storage_pool": pool["id"] if pool else "",
                "notes": item.get("notes") or "",
            }
        )
    records.sort(key=lambda row: row.get("created_at") or "", reverse=True)
    active_records = [row for row in records if row["rental_state"] == "active"]
    completed_records = [row for row in records if row["rental_state"] == "completed"]
    summary = {
        "currency": settings.currency,
        "total_records": len(records),
        "active_rentals": len(active_records),
        "completed_rentals": len(completed_records),
        "active_monthly_revenue": round(
            sum(float(row["price_monthly"]) for row in active_records), 2
        ),
        "active_estimated_revenue": round(
            sum(float(row["estimated_revenue"]) for row in active_records), 2
        ),
        "completed_revenue": round(
            sum(float(row["estimated_revenue"]) for row in completed_records), 2
        ),
        "total_estimated_revenue": round(
            sum(float(row["estimated_revenue"]) for row in records), 2
        ),
        "as_of": now.isoformat(timespec="seconds"),
        "revenue_method": "按 price_monthly / 30 天 × 租赁天数估算；进行中实例计算至当前时间，已删除实例计算至删除时间。",
    }
    return {"summary": summary, "records": records}


@app.get("/api/rentals", dependencies=[Depends(api_auth)])
def api_rentals():
    return rental_report()


@app.get("/api/node/connection", dependencies=[Depends(api_auth)])
def api_node_connection():
    scheme = "https" if settings.tls else "http"
    api_url = f"{scheme}://{settings.public_host}:{settings.panel_port}"
    return {
        "node_id": settings.node_id,
        "node_name": settings.node_name,
        "node_token": settings.node_token,
        "api_url": api_url,
        "panel_url": api_url,
        "public_host": settings.public_host,
        "panel_port": settings.panel_port,
        "read_only_ui": settings.readonly_ui,
        "readonly": settings.readonly_ui,
        "auth_header": "X-Node-Token",
        "message": "在控制端添加节点时填写此地址与 Token。请像密码一样保管 Token。",
    }


# ----------------------------------------------------------------------
# Control-plane node API (machine-to-machine, per-node token)
# ----------------------------------------------------------------------
@app.get("/api/node/info", dependencies=[Depends(verify_node_token)])
def node_info():
    overview = MONITOR.overview()
    report = rental_report()
    return {
        "ok": True,
        "node_id": settings.node_id,
        "node_name": settings.node_name,
        "version": VERSION,
        "panel_title": settings.panel_title,
        "public_host": settings.public_host,
        "panel_port": settings.panel_port,
        "ssh_port_start": settings.ssh_port_start,
        "ssh_port_end": settings.ssh_port_end,
        "jupyter_port_start": settings.jupyter_port_start,
        "jupyter_port_end": settings.jupyter_port_end,
        "tls": settings.tls,
        "read_only_ui": settings.readonly_ui,
        "currency": settings.currency,
        "default_image": settings.default_image,
        "host": overview.get("host") or {},
        "gpus": overview.get("gpus") or [],
        "topology": overview.get("topology") or {},
        "driver": overview.get("driver") or {},
        "docker": overview.get("docker") or {},
        "capacity": capacity_snapshot(),
        "quota": overview.get("quota") or {},
        "alerts": overview.get("alerts") or [],
        "rental_summary": report["summary"],
        "timestamp": overview.get("timestamp") or time.time(),
    }


@app.get("/api/node/images", dependencies=[Depends(verify_node_token)])
def node_images():
    return {
        "images": DOCKER.list_images(),
        "base_image": settings.default_image,
        "base_image_ready": DOCKER.image_exists(settings.default_image),
    }


@app.get("/api/node/instances", dependencies=[Depends(verify_node_token)])
def node_instances():
    return api_instances()


@app.post("/api/node/instances", dependencies=[Depends(verify_node_token)])
def node_create_instance(request: Request, payload: InstanceCreate):
    return api_create_instance(request, payload)


@app.get("/api/node/instances/{instance_id}", dependencies=[Depends(verify_node_token)])
def node_instance(instance_id: str):
    return api_instance(instance_id)


@app.patch("/api/node/instances/{instance_id}", dependencies=[Depends(verify_node_token)])
def node_update_instance(
    request: Request, instance_id: str, payload: InstanceUpdate
):
    return api_update_instance(request, instance_id, payload)


@app.post(
    "/api/node/instances/{instance_id}/resize",
    dependencies=[Depends(verify_node_token)],
)
def node_resize_instance(
    request: Request, instance_id: str, payload: InstanceResize
):
    return api_resize_instance(request, instance_id, payload)


@app.post(
    "/api/node/instances/{instance_id}/start",
    dependencies=[Depends(verify_node_token)],
)
def node_start_instance(request: Request, instance_id: str):
    return api_start_instance(request, instance_id)


@app.post(
    "/api/node/instances/{instance_id}/stop",
    dependencies=[Depends(verify_node_token)],
)
def node_stop_instance(request: Request, instance_id: str):
    return api_stop_instance(request, instance_id)


@app.post(
    "/api/node/instances/{instance_id}/restart",
    dependencies=[Depends(verify_node_token)],
)
def node_restart_instance(request: Request, instance_id: str):
    return api_restart_instance(request, instance_id)


@app.delete("/api/node/instances/{instance_id}", dependencies=[Depends(verify_node_token)])
def node_delete_instance(
    request: Request, instance_id: str, keep_data: bool = Query(False)
):
    return api_delete_instance(request, instance_id, keep_data)


@app.post(
    "/api/node/instances/{instance_id}/reset-secret",
    dependencies=[Depends(verify_node_token)],
)
def node_reset_secret(
    request: Request, instance_id: str, payload: SecretReset | None = None
):
    return api_reset_secret(request, instance_id, payload)


@app.get(
    "/api/node/instances/{instance_id}/logs",
    dependencies=[Depends(verify_node_token)],
)
def node_instance_logs(
    instance_id: str, tail: int = Query(200, ge=1, le=5000)
):
    return api_instance_logs(instance_id, tail)


@app.get("/api/node/workspaces", dependencies=[Depends(verify_node_token)])
def node_workspaces():
    return api_workspaces()


@app.delete("/api/node/workspaces", dependencies=[Depends(verify_node_token)])
def node_delete_workspace(
    request: Request, path: str = Query(..., min_length=1)
):
    return api_delete_workspace(request, path)


@app.get("/api/node/workspaces/backups", dependencies=[Depends(verify_node_token)])
def node_workspace_backups(backup_dir: str = Query("")):
    resolved = _backup_dir_value(backup_dir)
    if not resolved:
        return {
            "configured": False,
            "backup_dir": "",
            "backups": [],
            "message": "未绑定工作区备份目录",
        }
    records = DB.list_workspace_backups(resolved)
    backups = []
    for record in records:
        path = Path(str(record.get("backup_path") or ""))
        item = dict(record)
        item["exists"] = path.is_dir()
        item["used_gb"] = round(int(record.get("size_bytes") or 0) / GIB, 2)
        backups.append(item)
    base = Path(resolved)
    return {
        "configured": True,
        "backup_dir": resolved,
        "backup_dir_exists": base.is_dir(),
        "backup_dir_parent_exists": base.parent.is_dir(),
        "backups": backups,
    }


@app.post("/api/node/workspaces/backup", dependencies=[Depends(verify_node_token)])
def node_backup_workspace(request: Request, payload: WorkspaceBackupRequest):
    backup_dir = _backup_dir_value(payload.backup_dir)
    if not backup_dir:
        raise HTTPException(
            status_code=400,
            detail="未绑定工作区备份目录，请先在控制端编辑节点并设置备份目录",
        )
    path = _safe_workspace_path(payload.path)
    if path is None:
        raise HTTPException(status_code=400, detail="无效的工作区路径")
    with CREATE_LOCK:
        items = _workspace_items()
        item = next((entry for entry in items if entry["path"] == str(path)), None)
        if item is None:
            raise HTTPException(status_code=404, detail="工作区不存在")
        if item["status"] not in {"retained", "orphan"} or not item.get("can_delete"):
            raise HTTPException(
                status_code=409,
                detail=item.get("delete_block_reason")
                or "只有已保留或孤立的工作区可以移动到备份目录",
            )
        if str(path) in _active_workspace_paths():
            raise HTTPException(
                status_code=409, detail="工作区正被实例使用，不能移动到备份目录"
            )
        base_path = Path(backup_dir)
        base_name = item["name"] or path.name
        backup_name = base_name
        attempt = 1
        while (base_path / backup_name).exists() or DB.one(
            "SELECT id FROM workspace_backups WHERE backup_dir=? AND backup_name=? AND status='stored'",
            (backup_dir, backup_name),
        ):
            backup_name = f"{base_name}-{short_id()}"
            attempt += 1
            if attempt > 20:
                raise HTTPException(status_code=500, detail="无法生成唯一备份名称")
        backup_id = short_id()
        record_data = {
            "id": backup_id,
            "backup_dir": backup_dir,
            "backup_name": backup_name,
            "backup_path": str(base_path / backup_name),
            "original_path": str(path),
            "original_name": item["name"],
            "instance_id": item.get("instance_id") or None,
            "project_id": int(item.get("project_id") or 0),
            "disk_gb": int(item.get("disk_gb") or 0),
            "size_bytes": int(item.get("used_bytes") or 0),
            "status": "pending",
        }
        DB.insert_workspace_backup(record_data)
        result = QUOTA.backup_workspace(
            int(item.get("project_id") or 0),
            path,
            backup_dir,
            backup_name,
        )
        if not result.get("ok"):
            DB.delete_workspace_backup(backup_id)
            raise HTTPException(
                status_code=500,
                detail="移动到备份目录失败：" + str(result.get("message") or ""),
            )
        DB.update_workspace_backup(backup_id, status="stored")
        DB.add_event(
            "移动工作区到备份",
            f"{item['name']} -> {backup_dir} ({backup_name})",
            instance_id=item.get("instance_id") or None,
            ip=client_ip(request),
        )
        record = DB.get_workspace_backup(backup_id)
        if record:
            record["exists"] = Path(str(record["backup_path"])).is_dir()
            record["used_gb"] = round(int(record.get("size_bytes") or 0) / GIB, 2)
        return {"ok": True, "backup": record}


@app.get("/api/node/rentals", dependencies=[Depends(verify_node_token)])
def node_rentals():
    return rental_report()


@app.get("/api/node/usage", dependencies=[Depends(verify_node_token)])
def node_usage(
    range_key: str = Query("24h", alias="range"),
    start: str | None = Query(None),
    end: str | None = Query(None),
):
    return usage_report_for(range_key, start, end)


# ----------------------------------------------------------------------
# Exception handlers
# ----------------------------------------------------------------------
@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    if errors:
        first = errors[0]
        location = ".".join(str(item) for item in first.get("loc", []) if item != "body")
        detail = f"{location}: {first.get('msg', '参数不合法')}" if location else first.get("msg", "参数不合法")
    else:
        detail = "参数不合法"
    return JSONResponse(
        status_code=422,
        content={"detail": detail, "errors": json.loads(json.dumps(errors, default=str))},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code in (301, 302, 303, 307, 308) and exc.headers:
        location = exc.headers.get("Location") or exc.headers.get("location")
        if location:
            return RedirectResponse(location, status_code=303)
    if request.url.path.startswith("/api") or request.url.path == "/healthz":
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        )
    if exc.status_code == 401:
        return RedirectResponse("/login", status_code=303)
    return HTMLResponse(
        f"<html><body style='font-family:sans-serif;background:#0b0f17;color:#e5e7eb;padding:40px'>"
        f"<h1>{exc.status_code}</h1><p>{exc.detail}</p><a href='/'>返回首页</a></body></html>",
        status_code=exc.status_code,
    )


@app.exception_handler(DockerUnavailable)
async def docker_unavailable_handler(request: Request, exc: DockerUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    if request.url.path.startswith("/api"):
        return JSONResponse(status_code=500, content={"detail": f"服务器内部错误：{exc}"})
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;background:#0b0f17;color:#e5e7eb;padding:40px'>"
        "<h1>500</h1><p>服务器内部错误，请查看服务日志。</p><a href='/'>返回首页</a></body></html>",
        status_code=500,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.panel_host,
        port=settings.panel_port,
        reload=False,
        proxy_headers=True,
    )
