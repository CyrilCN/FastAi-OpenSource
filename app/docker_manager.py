from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import docker
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from docker.types import DeviceRequest, Mount, Ulimit

from .config import Settings
from .db import Database
from .gpu import GPUManager
from .quota import QuotaManager
from .utils import MIB, generate_password, generate_token, safe_write, short_id

log = logging.getLogger("fastai.docker")

CONTAINER_LABEL = "fastai.rental"
STATUS_MAP = {
    "running": "running",
    "exited": "stopped",
    "dead": "stopped",
    "created": "created",
    "paused": "paused",
    "restarting": "restarting",
    "removing": "stopping",
}


class DockerUnavailable(RuntimeError):
    pass


class DockerManager:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        gpu: GPUManager,
        quota: QuotaManager,
    ):
        self.settings = settings
        self.db = db
        self.gpu = gpu
        self.quota = quota
        self._lock = threading.RLock()
        self._client: docker.DockerClient | None = None
        self._last_error = ""
        self._last_ping = 0.0
        self._ping_ok = False
        self._stats_cache: dict[str, tuple[float, dict]] = {}
        self._pid_map_cache: tuple[float, dict[int, str]] = (0.0, {})
        self._idle_map_cache: tuple[float, dict[str, int]] = (0.0, {})
        self._stress_map_cache: tuple[float, dict[str, int]] = (0.0, {})

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _connect(self) -> docker.DockerClient | None:
        with self._lock:
            if self._client is not None:
                return self._client
            try:
                client = docker.DockerClient(
                    base_url=self.settings.docker_socket,
                    timeout=self.settings.docker_timeout,
                )
                client.ping()
                self._client = client
                self._last_error = ""
                self._ping_ok = True
                self._last_ping = time.time()
                log.info("Connected to Docker at %s", self.settings.docker_socket)
                return client
            except Exception as exc:  # noqa: BLE001
                self._client = None
                self._last_error = str(exc)
                self._ping_ok = False
                log.debug("Docker connect failed: %s", exc)
                return None

    @property
    def client(self) -> docker.DockerClient:
        client = self._connect()
        if client is None:
            raise DockerUnavailable("无法连接 Docker: " + (self._last_error or "unknown"))
        return client

    def ping(self, force: bool = False) -> bool:
        now = time.time()
        if not force and now - self._last_ping < 5 and self._client is not None:
            return self._ping_ok
        try:
            client = self._connect()
            if client is None:
                return False
            client.ping()
            self._ping_ok = True
            self._last_error = ""
        except Exception as exc:  # noqa: BLE001
            self._ping_ok = False
            self._last_error = str(exc)
            self._client = None
        finally:
            self._last_ping = time.time()
        return self._ping_ok

    @property
    def available(self) -> bool:
        return self.ping()

    @property
    def last_error(self) -> str:
        return self._last_error

    # ------------------------------------------------------------------
    # Images
    # ------------------------------------------------------------------
    def image_exists(self, image: str) -> bool:
        if not image:
            return False
        try:
            self.client.images.get(image)
            return True
        except ImageNotFound:
            return False
        except DockerException:
            return False

    def list_images(self) -> list[dict]:
        try:
            images = self.client.images.list()
        except DockerException:
            return []
        result: list[dict] = []
        seen: set[str] = set()
        for image in images:
            tags = image.tags or []
            if not tags:
                tags = [f"{image.short_id}"]
            for tag in tags:
                if tag in seen:
                    continue
                seen.add(tag)
                repo, _, version = tag.partition(":")
                if not version:
                    version = "latest"
                result.append(
                    {
                        "id": image.short_id,
                        "tag": tag,
                        "repo": repo or tag,
                        "version": version,
                        "size": int(image.attrs.get("Size", 0) or 0),
                        "created": image.attrs.get("Created", ""),
                        "labels": image.labels or {},
                    }
                )
        result.sort(key=lambda item: item["created"], reverse=True)
        return result

    def pull_image(self, task, image: str) -> None:
        from docker.utils import parse_repository_tag

        task.log(f"开始拉取镜像 {image}")
        try:
            repository, tag = parse_repository_tag(image)
            tag = tag or "latest"
            stream = self.client.api.pull(
                repository, tag=tag, stream=True, decode=True
            )
            for event in stream:
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    task.fail(str(event["error"]))
                    return
                status = event.get("status", "")
                layer = event.get("id", "")
                progress = event.get("progress", "")
                line = " ".join(part for part in (status, layer, progress) if part).strip()
                if line:
                    task.log(line)
                detail = event.get("progressDetail") or {}
                if detail.get("total"):
                    task.progress(
                        int(detail.get("current", 0)),
                        int(detail.get("total", 0)),
                    )
            task.done("镜像拉取完成")
        except Exception as exc:  # noqa: BLE001
            task.fail(f"拉取失败: {exc}")

    def build_base_image(self, task, tag: str, base_image: str) -> None:
        context = self.settings.base_dir / "docker" / "base"
        if not (context / "Dockerfile").exists():
            task.fail(f"找不到 Dockerfile: {context}")
            return
        task.log(f"构建 {tag}，基础镜像 {base_image}")
        try:
            stream = self.client.api.build(
                path=str(context),
                tag=tag,
                buildargs={"BASE_IMAGE": base_image},
                rm=True,
                pull=False,
                decode=True,
            )
            for chunk in stream:
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    task.fail(str(chunk["error"]))
                    return
                if chunk.get("stream"):
                    for line in str(chunk["stream"]).splitlines():
                        if line.strip():
                            task.log(line.strip())
                if chunk.get("aux") and chunk["aux"].get("ID"):
                    task.log(f"镜像 ID: {chunk['aux']['ID']}")
            task.done("基础镜像构建完成")
        except Exception as exc:  # noqa: BLE001
            task.fail(f"构建失败: {exc}")

    # ------------------------------------------------------------------
    # Ports / workspace / secrets
    # ------------------------------------------------------------------
    def allocate_ports(self) -> tuple[int, int]:
        used = self.db.used_ports()
        from .utils import port_available

        ssh_port = None
        for port in range(self.settings.ssh_port_start, self.settings.ssh_port_end + 1):
            if port not in used and port_available(port):
                ssh_port = port
                break
        if ssh_port is None:
            raise ValueError("SSH 端口段已用尽")
        used.add(ssh_port)
        jupyter_port = None
        for port in range(
            self.settings.jupyter_port_start, self.settings.jupyter_port_end + 1
        ):
            if port not in used and port_available(port):
                jupyter_port = port
                break
        if jupyter_port is None:
            raise ValueError("Jupyter 端口段已用尽")
        return ssh_port, jupyter_port

    def prepare_workspace(
        self,
        seq: int,
        slug: str,
        disk_gb: int,
        workspace_root: Path | None = None,
    ) -> tuple[Path, Path, int, dict]:
        # Keep workspace project IDs far away from the low IDs Docker's
        # overlay2 quota allocator uses on the same filesystem.
        project_id = 50000 + int(seq)
        root = (workspace_root or self.settings.workspace_dir).resolve()
        workspace = root / f"{seq:04d}-{slug}"
        secrets = self.settings.secrets_dir / f"{seq:04d}"
        workspace.mkdir(parents=True, exist_ok=True)
        secrets.mkdir(parents=True, exist_ok=True)
        try:
            workspace.chmod(0o2775)
        except OSError:
            pass
        try:
            secrets.chmod(0o700)
        except OSError:
            pass
        quota_result = self.quota.set_limit(project_id, workspace, disk_gb)
        return workspace, secrets, project_id, quota_result

    def write_secrets(
        self,
        secrets_path: Path,
        password: str,
        token: str,
        authorized_keys: str = "",
    ) -> None:
        safe_write(secrets_path / "ssh_password", password + "\n", 0o600)
        safe_write(secrets_path / "jupyter_token", token + "\n", 0o600)
        if authorized_keys.strip():
            safe_write(secrets_path / "authorized_keys", authorized_keys.strip() + "\n", 0o600)
        else:
            try:
                (secrets_path / "authorized_keys").unlink()
            except OSError:
                pass

    def read_secrets(self, instance: dict) -> dict:
        path = Path(instance["secrets_path"])
        return {
            "ssh_password": (path / "ssh_password").read_text().strip()
            if (path / "ssh_password").exists()
            else "",
            "jupyter_token": (path / "jupyter_token").read_text().strip()
            if (path / "jupyter_token").exists()
            else "",
        }

    def reset_secrets(self, instance: dict) -> dict:
        password = generate_password()
        token = generate_token()
        self.write_secrets(Path(instance["secrets_path"]), password, token)
        container = self.get_container(instance)
        if container is not None and container.status == "running":
            container.restart(timeout=15)
        return {"password": password, "token": token}

    # ------------------------------------------------------------------
    # Container lifecycle
    # ------------------------------------------------------------------
    def get_container(self, instance: dict):
        container_id = instance.get("container_id")
        if not container_id:
            return None
        try:
            return self.client.containers.get(container_id)
        except NotFound:
            return None
        except DockerException:
            return None

    def container_status(self, instance: dict) -> dict:
        container = self.get_container(instance)
        if container is None:
            return {"status": "missing", "detail": "容器不存在", "health": "unknown"}
        try:
            container.reload()
        except DockerException:
            pass
        state = container.attrs.get("State", {})
        status = STATUS_MAP.get(container.status, container.status)
        health = state.get("Health", {}).get("Status", "unknown")
        return {
            "status": status,
            "detail": state.get("Error", "") or container.status,
            "health": health,
            "started_at": state.get("StartedAt", ""),
            "finished_at": state.get("FinishedAt", ""),
            "restart_count": int(container.attrs.get("RestartCount", 0) or 0),
        }

    def create_container(
        self,
        instance: dict,
        password: str,
        token: str,
        authorized_keys: str = "",
        extra_env: dict[str, str] | None = None,
        command: list[str] | None = None,
        entrypoint: list[str] | None = None,
    ):
        if not self.image_exists(instance["image"]):
            raise ValueError(
                f"镜像不存在: {instance['image']}。请先在“镜像”页面拉取或构建基础镜像。"
            )
        workspace = Path(instance["workspace_path"])
        secrets = Path(instance["secrets_path"])
        workspace.mkdir(parents=True, exist_ok=True)
        secrets.mkdir(parents=True, exist_ok=True)
        self.write_secrets(secrets, password, token, authorized_keys)

        gpu_ids = [int(value) for value in instance.get("gpu_ids", [])]
        env = {
            "FASTAI_INSTANCE_ID": instance["id"],
            "FASTAI_CUSTOMER": instance.get("customer_name", ""),
            "PYTHONUNBUFFERED": "1",
            "TZ": "Asia/Shanghai",
            "NVIDIA_DRIVER_CAPABILITIES": "compute,utility",
            # Keep framework/tool caches inside the quota-controlled workspace.
            "HF_HOME": "/workspace/.cache/huggingface",
            "HF_DATASETS_CACHE": "/workspace/.cache/huggingface/datasets",
            "TRANSFORMERS_CACHE": "/workspace/.cache/huggingface",
            "TORCH_HOME": "/workspace/.cache/torch",
            "XDG_CACHE_HOME": "/workspace/.cache",
            "PIP_CACHE_DIR": "/workspace/.cache/pip",
        }
        if not gpu_ids:
            env["NVIDIA_VISIBLE_DEVICES"] = "void"
            env["CUDA_VISIBLE_DEVICES"] = ""
        if extra_env:
            env.update({str(key): str(value) for key, value in extra_env.items()})

        labels = {
            CONTAINER_LABEL: "1",
            "fastai.instance": instance["id"],
            "fastai.seq": str(instance["seq"]),
            "fastai.customer": instance.get("customer_name", ""),
            "fastai.gpus": ",".join(str(value) for value in gpu_ids),
            "fastai.cpu": str(instance["cpu_cores"]),
            "fastai.cpu_threads": str(
                int(float(instance["cpu_cores"]) * self.settings.cpu_threads_per_core)
            ),
            "fastai.memory_gb": str(instance["memory_gb"]),
            "fastai.disk_gb": str(instance["disk_gb"]),
            "fastai.ssh_port": str(instance["ssh_port"]),
            "fastai.jupyter_port": str(instance["jupyter_port"]),
            "fastai.expires_at": instance.get("expires_at") or "",
        }

        kwargs: dict[str, Any] = {
            "image": instance["image"],
            "name": instance["container_name"],
            "hostname": f"fastai-{instance['seq']}",
            "detach": True,
            "tty": False,
            "stdin_open": False,
            "init": True,
            "working_dir": "/workspace",
            "environment": env,
            "labels": labels,
            "ports": {
                "22/tcp": ("0.0.0.0", int(instance["ssh_port"])),
                "8888/tcp": ("0.0.0.0", int(instance["jupyter_port"])),
            },
            "mounts": [
                Mount(target="/workspace", source=str(workspace), type="bind", read_only=False),
                Mount(
                    target="/run/secrets/fastai",
                    source=str(secrets),
                    type="bind",
                    read_only=True,
                ),
            ],
            "nano_cpus": int(
                float(instance["cpu_cores"])
                * self.settings.cpu_threads_per_core
                * 1e9
            ),
            "mem_limit": f"{int(instance['memory_gb'])}g",
            "memswap_limit": f"{int(instance['memory_gb'])}g",
            "shm_size": f"{int(instance.get('shm_gb') or self.settings.default_shm_gb)}g",
            "pids_limit": 16384,
            "ulimits": [
                Ulimit(name="memlock", soft=-1, hard=-1),
                Ulimit(name="stack", soft=67108864, hard=67108864),
            ],
            "restart_policy": {"Name": "unless-stopped"},
            "stop_signal": "SIGTERM",
            "healthcheck": {
                "test": ["CMD-SHELL", "pgrep -x sshd >/dev/null || exit 1"],
                "interval": 30_000_000_000,
                "timeout": 5_000_000_000,
                "start_period": 60_000_000_000,
                "retries": 3,
            },
        }
        if gpu_ids:
            kwargs["device_requests"] = [
                DeviceRequest(device_ids=[str(value) for value in gpu_ids], capabilities=[["gpu"]])
            ]
            kwargs["runtime"] = "nvidia"
        if command:
            kwargs["command"] = command
        if entrypoint:
            kwargs["entrypoint"] = entrypoint
        if self.settings.rootfs_quota_gb > 0:
            kwargs["storage_opt"] = {"size": f"{int(self.settings.rootfs_quota_gb)}G"}

        try:
            return self.client.containers.run(**kwargs)
        except APIError as exc:
            message = str(exc)
            if "storage-opt" in message or "storage_opt" in message:
                kwargs.pop("storage_opt", None)
                log.warning("Rootfs quota unsupported, retrying without storage_opt")
                return self.client.containers.run(**kwargs)
            raise

    def recreate_for_resize(
        self,
        instance: dict,
        password: str,
        token: str,
        authorized_keys: str = "",
        extra_env: dict[str, str] | None = None,
        command: list[str] | None = None,
        entrypoint: list[str] | None = None,
    ):
        """Remove and recreate a container while keeping workspace/secrets.

        CPU quota (NanoCPUs) cannot be changed on an existing Docker
        container, so a resize needs a new container. Ports and the container
        name are reused after the old container is removed.
        """
        old = self.get_container(instance)
        if old is not None:
            try:
                old.remove(force=True, v=True)
            except DockerException as exc:
                log.warning("remove container for resize failed: %s", exc)
        time.sleep(0.7)
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                return self.create_container(
                    instance,
                    password=password,
                    token=token,
                    authorized_keys=authorized_keys,
                    extra_env=extra_env,
                    command=command,
                    entrypoint=entrypoint,
                )
            except APIError as exc:
                last_exc = exc
                message = str(exc)
                if attempt < 2 and (
                    "already in use" in message
                    or "already allocated" in message
                    or "address already in use" in message
                ):
                    time.sleep(1.0)
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("failed to recreate container")

    def start_instance(self, instance: dict) -> dict:
        conflicts = self.gpu_conflicts(instance.get("gpu_ids", []), exclude_instance_id=instance["id"])
        if conflicts["conflicts"]:
            detail = "；".join(item["reason"] for item in conflicts["conflicts"])
            raise ValueError(f"GPU 当前被占用，无法启动: {detail}")
        container = self.get_container(instance)
        if container is None:
            raise ValueError("容器不存在，请删除后重建")
        container.start()
        return self.container_status(instance)

    def stop_instance(self, instance: dict) -> dict:
        container = self.get_container(instance)
        if container is None:
            raise ValueError("容器不存在")
        container.stop(timeout=15)
        return self.container_status(instance)

    def restart_instance(self, instance: dict) -> dict:
        conflicts = self.gpu_conflicts(instance.get("gpu_ids", []), exclude_instance_id=instance["id"])
        if conflicts["conflicts"]:
            detail = "；".join(item["reason"] for item in conflicts["conflicts"])
            raise ValueError(f"GPU 当前被占用，无法重启: {detail}")
        container = self.get_container(instance)
        if container is None:
            raise ValueError("容器不存在，请删除后重建")
        container.restart(timeout=15)
        return self.container_status(instance)

    def remove_instance(self, instance: dict, keep_data: bool = False) -> None:
        container = self.get_container(instance)
        if container is not None:
            try:
                container.remove(force=True, v=True)
            except DockerException as exc:
                log.warning("remove container failed: %s", exc)
        if keep_data:
            try:
                import shutil

                shutil.rmtree(Path(instance["secrets_path"]), ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
        else:
            self.quota.clear(
                int(instance["project_id"]),
                Path(instance["workspace_path"]),
            )
            import shutil

            shutil.rmtree(Path(instance["secrets_path"]), ignore_errors=True)

    def update_resources(self, instance: dict, cpu_cores: float, memory_gb: int) -> dict:
        container = self.get_container(instance)
        if container is None:
            raise ValueError("容器不存在")
        # Docker's update API uses CFS quota, not NanoCPUs. The period is
        # already fixed by the original NanoCPUs setting and cannot be
        # changed on an existing container.
        container.update(
            cpu_quota=max(
                1,
                int(
                    float(cpu_cores)
                    * self.settings.cpu_threads_per_core
                    * 100_000
                ),
            ),
            mem_limit=f"{int(memory_gb)}g",
            memswap_limit=f"{int(memory_gb)}g",
        )
        return self.container_status(instance)

    def logs(self, instance: dict, tail: int = 200) -> str:
        container = self.get_container(instance)
        if container is None:
            return ""
        try:
            raw = container.logs(tail=tail, timestamps=False)
            return raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        except DockerException as exc:
            return f"读取日志失败: {exc}"

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------
    @staticmethod
    def _cpu_percent(stats: dict) -> float:
        try:
            cpu = stats["cpu_stats"]
            pre = stats.get("precpu_stats") or {}
            cpu_delta = cpu["cpu_usage"]["total_usage"] - pre["cpu_usage"]["total_usage"]
            system_delta = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
            if system_delta <= 0 or cpu_delta <= 0:
                return 0.0
            online = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or []) or 1
            return round((cpu_delta / system_delta) * online * 100.0, 2)
        except (KeyError, TypeError, ZeroDivisionError):
            return 0.0

    @staticmethod
    def _mem_used(stats: dict) -> int:
        mem = stats.get("memory_stats") or {}
        usage = int(mem.get("usage", 0) or 0)
        detail = mem.get("stats") or {}
        cache = int(detail.get("inactive_file", detail.get("cache", 0)) or 0)
        return max(0, usage - cache)

    def instance_stats(self, instance: dict) -> dict:
        container = self.get_container(instance)
        if container is None or container.status != "running":
            return {
                "cpu_percent": 0.0,
                "mem_used": 0,
                "mem_limit": int(instance["memory_gb"]) * 1024**3,
                "net_rx": 0,
                "net_tx": 0,
                "blk_read": 0,
                "blk_write": 0,
                "pids": 0,
                "running": False,
            }
        try:
            stats = container.stats(stream=False)
        except DockerException:
            return {
                "cpu_percent": 0.0,
                "mem_used": 0,
                "mem_limit": int(instance["memory_gb"]) * 1024**3,
                "net_rx": 0,
                "net_tx": 0,
                "blk_read": 0,
                "blk_write": 0,
                "pids": 0,
                "running": container.status == "running",
            }
        mem = stats.get("memory_stats") or {}
        networks = stats.get("networks") or {}
        net_rx = sum(int(value.get("rx_bytes", 0) or 0) for value in networks.values())
        net_tx = sum(int(value.get("tx_bytes", 0) or 0) for value in networks.values())
        blk_read = blk_write = 0
        for entry in (stats.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []:
            operation = str(entry.get("op", "")).lower()
            value = int(entry.get("value", 0) or 0)
            if operation == "read":
                blk_read += value
            elif operation == "write":
                blk_write += value
        return {
            "cpu_percent": self._cpu_percent(stats),
            "mem_used": self._mem_used(stats),
            "mem_limit": int(mem.get("limit", 0) or int(instance["memory_gb"]) * 1024**3),
            "net_rx": net_rx,
            "net_tx": net_tx,
            "blk_read": blk_read,
            "blk_write": blk_write,
            "pids": int((stats.get("pids_stats") or {}).get("current", 0) or 0),
            "running": True,
        }

    def stats_all(self, instances: list[dict], max_age: float = 4.0) -> dict[str, dict]:
        now = time.time()
        result: dict[str, dict] = {}
        to_fetch: list[dict] = []
        for instance in instances:
            cached = self._stats_cache.get(instance["id"])
            if cached and now - cached[0] < max_age:
                result[instance["id"]] = cached[1]
            elif instance.get("status") == "running" or instance.get("container_id"):
                to_fetch.append(instance)
        if to_fetch:
            with ThreadPoolExecutor(max_workers=min(8, len(to_fetch))) as pool:
                futures = {pool.submit(self.instance_stats, inst): inst for inst in to_fetch}
                for future in as_completed(futures, timeout=15):
                    inst = futures[future]
                    try:
                        value = future.result()
                    except Exception:  # noqa: BLE001
                        value = {
                            "cpu_percent": 0.0,
                            "mem_used": 0,
                            "mem_limit": int(inst["memory_gb"]) * 1024**3,
                            "net_rx": 0,
                            "net_tx": 0,
                            "blk_read": 0,
                            "blk_write": 0,
                            "pids": 0,
                            "running": False,
                        }
                    self._stats_cache[inst["id"]] = (now, value)
                    result[inst["id"]] = value
        return result

    def container_size(self, instance: dict) -> dict:
        container = self.get_container(instance)
        if container is None:
            return {"rootfs_bytes": 0, "rw_bytes": 0}
        try:
            url = self.client.api._url("/containers/{0}/json", container.id)
            info = self.client.api._result(
                self.client.api._get(url, params={"size": 1}), True
            )
            return {
                "rootfs_bytes": int(info.get("SizeRootFs", 0) or 0),
                "rw_bytes": int(info.get("SizeRw", 0) or 0),
            }
        except Exception:  # noqa: BLE001
            return {"rootfs_bytes": 0, "rw_bytes": 0}

    # ------------------------------------------------------------------
    # GPU allocation / conflict detection
    # ------------------------------------------------------------------
    def _pid_container_map(self) -> dict[int, str]:
        now = time.time()
        if now - self._pid_map_cache[0] < 10:
            return self._pid_map_cache[1]
        mapping: dict[int, str] = {}
        try:
            containers = self.client.containers.list(
                all=False, filters={"label": CONTAINER_LABEL}
            )
        except DockerException:
            containers = []
        for container in containers:
            try:
                top = container.top(ps_args="")
                titles = [str(value).lower() for value in top.get("Titles", [])]
                try:
                    pid_index = titles.index("pid")
                except ValueError:
                    pid_index = 1
                for row in top.get("Processes", []) or []:
                    try:
                        mapping[int(row[pid_index])] = container.id
                    except (ValueError, IndexError):
                        continue
            except Exception:  # noqa: BLE001
                continue
        self._pid_map_cache = (now, mapping)
        return mapping

    def invalidate_idle_cache(self) -> None:
        self._idle_map_cache = (0.0, {})

    def invalidate_stress_cache(self) -> None:
        self._stress_map_cache = (0.0, {})

    def _stress_container_map(self) -> dict[str, int]:
        now = time.time()
        if now - self._stress_map_cache[0] < 10:
            return self._stress_map_cache[1]
        mapping: dict[str, int] = {}
        try:
            containers = self.client.containers.list(
                all=False, filters={"label": "fastai.stress=1"}
            )
        except DockerException:
            containers = []
        for container in containers:
            try:
                gpu_index = int((container.labels or {}).get("fastai.gpu", "-1"))
            except (TypeError, ValueError):
                continue
            if gpu_index >= 0:
                mapping[container.id] = gpu_index
        self._stress_map_cache = (now, mapping)
        return mapping

    def _idle_container_map(self) -> dict[str, int]:
        now = time.time()
        if now - self._idle_map_cache[0] < 10:
            return self._idle_map_cache[1]
        mapping: dict[str, int] = {}
        try:
            containers = self.client.containers.list(
                all=False, filters={"label": "fastai.idle=1"}
            )
        except DockerException:
            containers = []
        for container in containers:
            try:
                gpu_index = int(container.labels.get("fastai.gpu", "-1"))
            except (TypeError, ValueError):
                continue
            if gpu_index >= 0:
                mapping[container.id] = gpu_index
        self._idle_map_cache = (now, mapping)
        return mapping

    def pid_owner(self, pid: int) -> dict:
        container_id = None
        try:
            cgroup = Path(f"/proc/{pid}/cgroup").read_text()
            match = re.search(r"([0-9a-f]{64})", cgroup)
            if match:
                container_id = match.group(1)
        except OSError:
            pass
        if container_id is None:
            container_id = self._pid_container_map().get(pid)
        if container_id is None:
            return {"instance_id": None, "idle_gpu": None, "stress_gpu": None}
        for instance in self.db.active_instances():
            existing = instance.get("container_id") or ""
            if existing and (
                container_id == existing or container_id.startswith(existing[:12])
            ):
                return {"instance_id": instance["id"], "idle_gpu": None, "stress_gpu": None}
        for idle_id, gpu_index in self._idle_container_map().items():
            if container_id == idle_id or container_id.startswith(idle_id[:12]):
                return {"instance_id": None, "idle_gpu": gpu_index, "stress_gpu": None}
        for stress_id, gpu_index in self._stress_container_map().items():
            if container_id == stress_id or container_id.startswith(stress_id[:12]):
                return {"instance_id": None, "idle_gpu": None, "stress_gpu": gpu_index}
        return {"instance_id": None, "idle_gpu": None, "stress_gpu": None}

    def pid_instance_id(self, pid: int) -> str | None:
        return self.pid_owner(pid).get("instance_id")

    def gpu_processes(self) -> dict[int, list[dict]]:
        result: dict[int, list[dict]] = {}
        for gpu in self.gpu.snapshot():
            entries = []
            for proc in gpu.get("processes", []):
                owner = self.pid_owner(proc["pid"])
                instance_id = owner.get("instance_id")
                idle_gpu = owner.get("idle_gpu")
                stress_gpu = owner.get("stress_gpu")
                entries.append(
                    {
                        **proc,
                        "instance_id": instance_id,
                        "idle_gpu": idle_gpu,
                        "stress_gpu": stress_gpu,
                        "external": (
                            instance_id is None
                            and idle_gpu is None
                            and stress_gpu is None
                        ),
                    }
                )
            result[int(gpu["index"])] = entries
        return result

    def gpu_conflicts(
        self, gpu_ids: list[int], exclude_instance_id: str | None = None
    ) -> dict:
        wanted = {int(value) for value in gpu_ids}
        conflicts: list[dict] = []
        for instance in self.db.active_instances():
            if exclude_instance_id and instance["id"] == exclude_instance_id:
                continue
            overlap = wanted & {int(value) for value in instance.get("gpu_ids", [])}
            for gpu_id in sorted(overlap):
                conflicts.append(
                    {
                        "gpu": gpu_id,
                        "reason": f"GPU{gpu_id} 已分配给 {instance['name']} ({instance['customer_name']})",
                        "instance_id": instance["id"],
                    }
                )
        processes = self.gpu_processes()
        for gpu_id in sorted(wanted):
            for proc in processes.get(gpu_id, []):
                if proc.get("external"):
                    conflicts.append(
                        {
                            "gpu": gpu_id,
                            "reason": f"GPU{gpu_id} 上有外部进程 PID {proc['pid']} ({proc.get('name') or 'unknown'})",
                            "instance_id": None,
                        }
                    )
                elif proc.get("stress_gpu") is not None:
                    conflicts.append(
                        {
                            "gpu": gpu_id,
                            "reason": f"GPU{gpu_id} 上有压力测试任务，请先停止压力测试",
                            "instance_id": None,
                        }
                    )
                elif proc.get("idle_gpu") is not None:
                    conflicts.append(
                        {
                            "gpu": gpu_id,
                            "reason": f"GPU{gpu_id} 上有空闲任务进程，请先停止空闲任务",
                            "instance_id": None,
                        }
                    )
        return {"ok": not conflicts, "conflicts": conflicts, "processes": processes}

    def gpu_allocations(self) -> dict[int, dict]:
        processes = self.gpu_processes()
        allocations: dict[int, dict] = {}
        for gpu in self.gpu.snapshot():
            index = int(gpu["index"])
            allocations[index] = {
                "instances": [],
                "external": [],
                "idle": [],
                "stress": [],
                "processes": processes.get(index, []),
            }
        for instance in self.db.active_instances():
            for gpu_id in instance.get("gpu_ids", []):
                gpu_id = int(gpu_id)
                allocations.setdefault(
                    gpu_id,
                    {
                        "instances": [],
                        "external": [],
                        "idle": [],
                        "stress": [],
                        "processes": [],
                    },
                )
                allocations[gpu_id]["instances"].append(
                    {
                        "id": instance["id"],
                        "name": instance["name"],
                        "customer_name": instance["customer_name"],
                        "status": instance["status"],
                    }
                )
        for gpu_id, procs in processes.items():
            allocations.setdefault(
                gpu_id,
                {
                    "instances": [],
                    "external": [],
                    "idle": [],
                    "stress": [],
                    "processes": [],
                },
            )
            allocations[gpu_id]["processes"] = procs
            allocations[gpu_id]["external"] = [
                proc for proc in procs if proc.get("external")
            ]
            allocations[gpu_id]["idle"] = [
                proc for proc in procs if proc.get("idle_gpu") is not None
            ]
            allocations[gpu_id]["stress"] = [
                proc for proc in procs if proc.get("stress_gpu") is not None
            ]
        return allocations

    def check_gpu_free_for_create(self, gpu_ids: list[int]) -> None:
        if not gpu_ids:
            return
        result = self.gpu_conflicts(gpu_ids)
        if result["conflicts"]:
            raise ValueError("；".join(item["reason"] for item in result["conflicts"]))

    # ------------------------------------------------------------------
    # System info
    # ------------------------------------------------------------------
    def info(self) -> dict:
        try:
            info = self.client.info()
            version = self.client.version()
            return {
                "ok": True,
                "version": version.get("Version", ""),
                "api_version": version.get("ApiVersion", ""),
                "root_dir": info.get("DockerRootDir", ""),
                "storage_driver": info.get("Driver", ""),
                "containers": info.get("Containers", 0),
                "running": info.get("ContainersRunning", 0),
                "images": info.get("Images", 0),
                "cgroup_version": info.get("CgroupVersion", ""),
                "nvidia_runtime": "nvidia" in (info.get("Runtimes") or {}),
                "socket": self.settings.docker_socket,
                "error": "",
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": str(exc),
                "socket": self.settings.docker_socket,
            }
