from __future__ import annotations

import os
import secrets
import socket
from dataclasses import dataclass, field
from pathlib import Path

import psutil
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)

GIB = 1024**3


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "y"}


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def detect_cpu_info() -> tuple[int, int, int, int]:
    """Return (physical_cores, logical_threads, threads_per_core, sockets).

    Works for single- and multi-socket hosts; explicit FASTAI_CPU_* env values
    override the detected numbers in Settings.load().
    """
    physical = (
        psutil.cpu_count(logical=False)
        or psutil.cpu_count(logical=True)
        or 1
    )
    logical = psutil.cpu_count(logical=True) or physical
    threads_per_core = max(1, int(round(logical / max(1, physical))))
    sockets: set[int] = set()
    try:
        for item in Path("/sys/devices/system/cpu").glob(
            "cpu[0-9]*/topology/physical_package_id"
        ):
            try:
                sockets.add(int(item.read_text().strip()))
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return physical, logical, threads_per_core, max(1, len(sockets))


def default_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def _ensure_secret(base_dir: Path) -> str:
    from_env = os.getenv("FASTAI_SECRET_KEY", "").strip()
    if from_env:
        return from_env
    secret_file = base_dir / "data" / "secret_key"
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    if secret_file.exists():
        return secret_file.read_text().strip()
    value = secrets.token_urlsafe(48)
    secret_file.write_text(value)
    secret_file.chmod(0o600)
    return value


def _ensure_node_token(data_dir: Path) -> str:
    from_env = os.getenv("FASTAI_NODE_TOKEN", "").strip()
    if from_env:
        return from_env
    token_file = data_dir / "node_token.txt"
    if token_file.exists():
        value = token_file.read_text().strip()
        if value:
            return value
    value = secrets.token_urlsafe(32)
    token_file.write_text(value + "\n")
    try:
        token_file.chmod(0o600)
    except OSError:
        pass
    return value


@dataclass(slots=True)
class Settings:
    base_dir: Path = BASE_DIR
    data_dir: Path = field(default_factory=lambda: BASE_DIR / "data")
    db_path: Path = field(default_factory=lambda: BASE_DIR / "data" / "fastai.db")
    secret_key: str = ""
    admin_user: str = "admin"
    initial_password_hash: str = ""
    docker_socket: str = "unix:///run/fastai-docker.sock"
    data_root: Path = field(default_factory=lambda: Path("/mnt/fastai-data/fastai"))
    extra_workspace_roots: tuple[Path, ...] = ()
    node_id: str = field(default_factory=socket.gethostname)
    node_name: str = field(default_factory=socket.gethostname)
    node_token: str = ""
    readonly_ui: bool = True
    panel_host: str = "0.0.0.0"
    panel_port: int = 8787
    public_host: str = field(default_factory=default_lan_ip)
    tls: bool = False
    panel_title: str = "FastAI GPU Cloud"
    default_image: str = "fastai/base:latest"
    base_image_arg: str = "nvidia/cuda:13.0.0-base-ubuntu24.04"
    ssh_port_start: int = 20000
    ssh_port_end: int = 24999
    jupyter_port_start: int = 25000
    jupyter_port_end: int = 29999
    cpu_total: int = field(default_factory=lambda: detect_cpu_info()[0])
    cpu_reserve: int = 4
    cpu_threads_per_core: int = field(default_factory=lambda: detect_cpu_info()[2])
    cpu_sockets: int = field(default_factory=lambda: detect_cpu_info()[3])
    mem_total_gb: int = field(
        default_factory=lambda: max(1, int(psutil.virtual_memory().total / GIB))
    )
    mem_reserve_gb: int = 16
    disk_reserve_gb: int = 120
    rootfs_quota_gb: int = 50
    default_shm_gb: int = 16
    quota_helper: str = "/usr/local/sbin/fastai-quota"
    quota_mount: str = "/mnt/fastai-data"
    quota_mode: str = "auto"  # auto | xfs | soft
    # Generic GPU stress workload (see app/stress.py). The default base image
    # already contains PyTorch + CUDA; change this if you publish another one.
    stress_image: str = "fastai/base:latest"
    stress_matrix_size: int = 8192
    session_hours: int = 168
    auto_stop_expired: bool = False
    currency: str = "¥"
    max_instances: int = 50
    dev_mode: bool = False
    docker_timeout: int = 60

    @classmethod
    def load(cls) -> "Settings":
        base_dir = Path(os.getenv("FASTAI_BASE_DIR", str(BASE_DIR))).resolve()
        data_dir = Path(os.getenv("FASTAI_DATA_DIR", str(base_dir / "data"))).resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        data_root = Path(
            os.getenv("FASTAI_DATA_ROOT", "/mnt/fastai-data/fastai")
        ).resolve()
        quota_mount = Path(
            os.getenv("FASTAI_QUOTA_MOUNT", "/mnt/fastai-data")
        ).resolve()
        extra_roots = tuple(
            Path(item.strip()).resolve()
            for item in os.getenv("FASTAI_EXTRA_WORKSPACE_ROOTS", "").split(":")
            if item.strip()
        )
        host_name = socket.gethostname()
        node_id = os.getenv("FASTAI_NODE_ID", host_name).strip() or host_name
        node_name = os.getenv("FASTAI_NODE_NAME", host_name).strip() or host_name
        detected_cores, _logical, detected_tpc, detected_sockets = detect_cpu_info()
        cpu_total = env_int("FASTAI_CPU_TOTAL", detected_cores)
        cpu_threads_per_core = env_int(
            "FASTAI_CPU_THREADS_PER_CORE", detected_tpc
        )
        default_cpu_reserve = max(1, min(4, cpu_total // 8))
        cpu_reserve = env_int("FASTAI_CPU_RESERVE", default_cpu_reserve)
        cpu_sockets = env_int("FASTAI_CPU_SOCKETS", detected_sockets)
        return cls(
            base_dir=base_dir,
            data_dir=data_dir,
            db_path=Path(os.getenv("FASTAI_DB_PATH", str(data_dir / "fastai.db"))).resolve(),
            secret_key=_ensure_secret(base_dir),
            admin_user=os.getenv("FASTAI_ADMIN_USER", "admin"),
            initial_password_hash=os.getenv("FASTAI_ADMIN_PASSWORD_HASH", "").strip(),
            docker_socket=os.getenv("FASTAI_DOCKER_SOCKET", "unix:///run/fastai-docker.sock").strip(),
            data_root=data_root,
            extra_workspace_roots=extra_roots,
            node_id=node_id,
            node_name=node_name,
            node_token=_ensure_node_token(data_dir),
            readonly_ui=env_bool("FASTAI_READONLY_UI", True),
            panel_host=os.getenv("FASTAI_PANEL_HOST", "0.0.0.0"),
            panel_port=env_int("FASTAI_PANEL_PORT", 8787),
            public_host=os.getenv("FASTAI_PUBLIC_HOST", default_lan_ip()).strip(),
            tls=env_bool("FASTAI_TLS", False),
            panel_title=os.getenv("FASTAI_PANEL_TITLE", "FastAI GPU Cloud").strip(),
            default_image=os.getenv("FASTAI_DEFAULT_IMAGE", "fastai/base:latest").strip(),
            base_image_arg=os.getenv(
                "FASTAI_BASE_IMAGE_ARG",
                "nvidia/cuda:13.0.0-base-ubuntu24.04",
            ).strip(),
            ssh_port_start=env_int("FASTAI_SSH_PORT_START", 20000),
            ssh_port_end=env_int("FASTAI_SSH_PORT_END", 24999),
            jupyter_port_start=env_int("FASTAI_JUPYTER_PORT_START", 25000),
            jupyter_port_end=env_int("FASTAI_JUPYTER_PORT_END", 29999),
            cpu_total=cpu_total,
            cpu_reserve=cpu_reserve,
            cpu_threads_per_core=cpu_threads_per_core,
            cpu_sockets=cpu_sockets,
            mem_total_gb=env_int(
                "FASTAI_MEM_TOTAL_GB",
                max(1, int(psutil.virtual_memory().total / GIB)),
            ),
            mem_reserve_gb=env_int("FASTAI_MEM_RESERVE_GB", 16),
            disk_reserve_gb=env_int("FASTAI_DISK_RESERVE_GB", 120),
            rootfs_quota_gb=env_int("FASTAI_ROOTFS_QUOTA_GB", 50),
            default_shm_gb=env_int("FASTAI_DEFAULT_SHM_GB", 16),
            quota_helper=os.getenv("FASTAI_QUOTA_HELPER", "/usr/local/sbin/fastai-quota"),
            quota_mount=str(quota_mount),
            quota_mode=os.getenv("FASTAI_QUOTA_MODE", "auto").strip().lower(),
            stress_image=os.getenv("FASTAI_STRESS_IMAGE", "fastai/base:latest").strip(),
            stress_matrix_size=env_int("FASTAI_STRESS_MATRIX_SIZE", 8192),
            session_hours=env_int("FASTAI_SESSION_HOURS", 168),
            auto_stop_expired=env_bool("FASTAI_AUTO_STOP_EXPIRED", False),
            currency=os.getenv("FASTAI_CURRENCY", "¥").strip(),
            max_instances=env_int("FASTAI_MAX_INSTANCES", 50),
            dev_mode=env_bool("FASTAI_DEV_MODE", False),
            docker_timeout=env_int("FASTAI_DOCKER_TIMEOUT", 60),
        )

    # ------------------------------------------------------------------
    # Derived values
    # ------------------------------------------------------------------
    @property
    def cpu_capacity(self) -> float:
        return max(0.0, float(self.cpu_total - self.cpu_reserve))

    @property
    def cpu_threads_total(self) -> int:
        return max(0, self.cpu_total * self.cpu_threads_per_core)

    @property
    def cpu_threads_capacity(self) -> int:
        return max(0, self.cpu_total - self.cpu_reserve) * self.cpu_threads_per_core

    @property
    def mem_capacity_gb(self) -> int:
        return max(0, self.mem_total_gb - self.mem_reserve_gb)

    @property
    def workspace_dir(self) -> Path:
        return self.data_root / "workspaces"

    @property
    def workspace_roots(self) -> tuple[Path, ...]:
        return (self.workspace_dir, *self.extra_workspace_roots)

    @staticmethod
    def _mount_for(path: Path) -> Path:
        current = path.resolve()
        while not os.path.ismount(current):
            parent = current.parent
            if parent == current:
                break
            current = parent
        return current

    def pool_for_path(self, path: str | Path) -> dict | None:
        try:
            target = Path(path).resolve()
        except OSError:
            return None
        for pool in self.storage_pools:
            try:
                if target.is_relative_to(pool["root"]):
                    return pool
            except OSError:
                continue
        return None

    @property
    def storage_pools(self) -> list[dict]:
        """All configured workspace storage pools.

        Primary is the existing XFS mount; extra roots are only usable when
        their parent filesystem is actually mounted (never accidentally on /).
        """
        result: list[dict] = []
        seen: set[str] = set()

        def add(root: Path, mount: Path | None = None, primary: bool = False) -> None:
            root = root.resolve()
            if primary:
                mount = Path(mount or self.quota_mount).resolve()
                ready = self.data_root_ready
            else:
                if not root.exists():
                    return
                mount = self._mount_for(root)
                ready = self._mount_ready(root)
            if not ready or mount is None:
                return
            pool_id = mount.name or f"pool{len(result)}"
            if pool_id in seen:
                return
            seen.add(pool_id)
            try:
                usage = psutil.disk_usage(str(root if root.exists() else mount))
                total_gb = usage.total / GIB
                free_gb = usage.free / GIB
            except OSError:
                total_gb = 0.0
                free_gb = 0.0
            capacity_gb = max(0.0, total_gb - self.disk_reserve_gb)
            result.append(
                {
                    "id": pool_id,
                    "name": pool_id,
                    "root": root,
                    "mount": mount,
                    "total_gb": total_gb,
                    "free_gb": free_gb,
                    "reserve_gb": self.disk_reserve_gb,
                    "capacity_gb": capacity_gb,
                    "ready": True,
                }
            )

        add(self.workspace_dir, self.quota_mount, primary=True)
        for root in self.extra_workspace_roots:
            add(root)
        return result

    @property
    def secrets_dir(self) -> Path:
        return self.data_root / "secrets"

    @property
    def backups_dir(self) -> Path:
        return self.data_root / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_root / "logs"

    @property
    def docker_root(self) -> Path:
        return self.data_root / "docker"

    def _mount_ready(self, path: Path) -> bool:
        """Return True only when *path* lives on a real mount.

        This deliberately refuses to create files on the root filesystem when
        the configured workspace mount is missing: writing Docker data to the
        system disk is much worse than showing a setup warning.
        """
        try:
            if not path.exists():
                return False
            current = path.resolve()
            while True:
                if os.path.ismount(current):
                    return True
                if current == current.parent:
                    return False
                current = current.parent
        except OSError:
            return False

    @property
    def data_root_ready(self) -> bool:
        if self.dev_mode:
            return self.data_root.exists()
        return self._mount_ready(self.data_root)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.data_root_ready:
            for directory in (
                self.data_root,
                self.workspace_dir,
                self.secrets_dir,
                self.backups_dir,
                self.logs_dir,
            ):
                try:
                    directory.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
        for root in self.extra_workspace_roots:
            if self._mount_ready(root):
                try:
                    root.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass

    def as_public_dict(self) -> dict:
        return {
            "panel_title": self.panel_title,
            "node_id": self.node_id,
            "node_name": self.node_name,
            "read_only_ui": self.readonly_ui,
            "public_host": self.public_host,
            "panel_port": self.panel_port,
            "tls": self.tls,
            "default_image": self.default_image,
            "cpu_total": self.cpu_total,
            "cpu_reserve": self.cpu_reserve,
            "cpu_capacity": self.cpu_capacity,
            "cpu_threads_per_core": self.cpu_threads_per_core,
            "cpu_sockets": self.cpu_sockets,
            "cpu_threads_total": self.cpu_threads_total,
            "cpu_threads_capacity": self.cpu_threads_capacity,
            "mem_total_gb": self.mem_total_gb,
            "mem_reserve_gb": self.mem_reserve_gb,
            "mem_capacity_gb": self.mem_capacity_gb,
            "disk_reserve_gb": self.disk_reserve_gb,
            "ssh_port_start": self.ssh_port_start,
            "ssh_port_end": self.ssh_port_end,
            "jupyter_port_start": self.jupyter_port_start,
            "jupyter_port_end": self.jupyter_port_end,
            "currency": self.currency,
            "data_root": str(self.data_root),
            "data_root_ready": self.data_root_ready,
            "docker_socket": self.docker_socket,
            "dev_mode": self.dev_mode,
        }


settings = Settings.load()
settings.ensure_dirs()
