from __future__ import annotations

import asyncio
import logging
import threading
import time

from docker.errors import DockerException, NotFound
from docker.types import DeviceRequest

from .config import Settings
from .db import Database
from .docker_manager import DockerManager
from .gpu import GPUManager

log = logging.getLogger("fastai.idle")


class IdleManager:
    """Optional per-GPU fallback workload (for example batch jobs).

    The panel only orchestrates a user-supplied image/command. It starts the
    workload when the GPU has no tenant reservation and no external process,
    and stops it before a tenant is created/started/resized onto that GPU.
    """

    def __init__(
        self,
        settings: Settings,
        db: Database,
        docker: DockerManager,
        gpu: GPUManager,
    ):
        self.settings = settings
        self.db = db
        self.docker = docker
        self.gpu = gpu
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._cache: list[dict] | None = None
        self._cache_at = 0.0
        self._lock = threading.RLock()
        # Optional StressManager reference (set by main); tenant operations
        # must stop both idle and manual stress workloads on the GPU.
        self.stress = None
        # While a tenant is being created/started/resized the idle loop must
        # not race us and immediately re-launch a fallback workload.
        self._suspend_until = 0.0
        self.ensure_rows()

    # ------------------------------------------------------------------
    # DB / rows
    # ------------------------------------------------------------------
    def ensure_rows(self) -> None:
        try:
            count = len(self.gpu.snapshot())
        except Exception:  # noqa: BLE001
            count = 0
        if count:
            self.db.ensure_idle_gpus(count)

    def _row(self, index: int) -> dict | None:
        return self.db.get_idle_gpu(int(index))

    def _instance_occupies_gpu(self, instance: dict) -> bool:
        """Return true only when the tenant currently occupies the GPU.

        Stopped/exited instances keep their GPU *assignment* (so another
        tenant cannot take it), but they do not have a running container and
        therefore do not block the fallback workload. Starting/restarting a
        tenant still stops the idle task first via stop_for_gpus().
        """
        status = str(instance.get("status") or "").lower()
        if status in {"creating", "starting", "restarting", "running", "paused"}:
            return True
        if status in {"stopped", "exited", "missing", "error", "dead"}:
            container = self.docker.get_container(instance)
            if container is None:
                return False
            try:
                container.reload()
            except DockerException:
                # If we cannot inspect it, be conservative and reserve.
                return True
            return container.status in {"running", "restarting", "paused"}
        return True

    def assigned_to(self, index: int) -> list[dict]:
        result = []
        for instance in self.db.active_instances():
            if int(index) in {int(value) for value in instance.get("gpu_ids", [])}:
                result.append(
                    {
                        "id": instance["id"],
                        "name": instance["name"],
                        "customer_name": instance["customer_name"],
                        "status": instance["status"],
                        "occupying": self._instance_occupies_gpu(instance),
                    }
                )
        return result

    def is_reserved(self, index: int) -> list[dict]:
        return [item for item in self.assigned_to(index) if item["occupying"]]

    def _external_processes(self, index: int) -> list[dict]:
        return [
            proc
            for proc in self.docker.gpu_processes().get(int(index), [])
            if proc.get("external")
        ]

    def get_container(self, index: int):
        try:
            container = self.docker.client.containers.get(
                f"fastai-idle-gpu{int(index)}"
            )
        except NotFound:
            return None
        except DockerException:
            return None
        # Never remove or report a foreign container that happens to share
        # our naming scheme but does not carry the idle-workload label.
        if (container.labels or {}).get("fastai.idle") != "1":
            return None
        return container

    # ------------------------------------------------------------------
    # Snapshot / API
    # ------------------------------------------------------------------
    def snapshot(self, force: bool = False) -> list[dict]:
        now = time.time()
        if not force and self._cache is not None and now - self._cache_at < 2:
            return self._cache
        try:
            gpus = {int(item["index"]): item for item in self.gpu.snapshot()}
        except Exception:  # noqa: BLE001
            gpus = {}
        rows = self.db.list_idle_gpus()
        try:
            processes = self.docker.gpu_processes()
        except Exception:  # noqa: BLE001
            processes = {}
        result = []
        seen = set()
        for row in rows:
            index = int(row["gpu_index"])
            seen.add(index)
            assigned = self.assigned_to(index)
            reserved = [item for item in assigned if item["occupying"]]
            external = [
                proc for proc in processes.get(index, []) if proc.get("external")
            ]
            idle_procs = [
                proc
                for proc in processes.get(index, [])
                if proc.get("idle_gpu") is not None
            ]
            container = self.get_container(index)
            if container is not None:
                try:
                    container.reload()
                except DockerException:
                    pass
                status = (
                    "running" if container.status == "running" else "stopped"
                )
            elif not row["enabled"]:
                status = "disabled"
            elif row["status"] in {"error", "blocked"}:
                status = row["status"]
            elif reserved:
                status = "reserved"
            elif external:
                status = "blocked"
            else:
                status = "stopped"
            result.append(
                {
                    "gpu_index": index,
                    "gpu_name": gpus.get(index, {}).get("name", f"GPU{index}"),
                    "enabled": bool(row["enabled"]),
                    "image": row["image"],
                    "command": row["command"],
                    "env": row["env"],
                    "status": status,
                    "last_error": row["last_error"],
                    "container_id": container.id if container is not None else "",
                    "reserved": bool(reserved),
                    "reserved_by": reserved,
                    "assigned_by": assigned,
                    "external_processes": external,
                    "idle_processes": idle_procs,
                }
            )
        # Include newly discovered GPUs even if the row insert lagged.
        for index, gpu in sorted(gpus.items()):
            if index in seen:
                continue
            assigned = self.assigned_to(index)
            reserved = [item for item in assigned if item["occupying"]]
            result.append(
                {
                    "gpu_index": index,
                    "gpu_name": gpu.get("name", f"GPU{index}"),
                    "enabled": False,
                    "image": "",
                    "command": "",
                    "env": {},
                    "status": "disabled",
                    "last_error": "",
                    "container_id": "",
                    "reserved": bool(reserved),
                    "reserved_by": reserved,
                    "assigned_by": assigned,
                    "external_processes": [],
                    "idle_processes": [],
                }
            )
        result.sort(key=lambda item: item["gpu_index"])
        self._cache = result
        self._cache_at = now
        return result

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    def update_config(
        self,
        index: int,
        enabled: bool,
        image: str,
        command: str,
        env: dict[str, str],
    ) -> list[dict]:
        index = int(index)
        self.db.ensure_idle_gpus(index + 1)
        image = (image or "").strip()
        command = (command or "").strip()
        if enabled and (not image or not command):
            raise ValueError("启用空闲任务时必须填写镜像和启动命令")
        if enabled and image and not self.docker.image_exists(image):
            raise ValueError(
                f"镜像不存在：{image}，请先在镜像页面拉取"
            )
        self.db.update_idle_gpu(
            index,
            enabled=enabled,
            image=image,
            command=command,
            env=env,
            last_error="",
            status="enabled" if enabled else "disabled",
        )
        if not enabled:
            self.stop(index, disabled=True)
        else:
            try:
                self.reconcile_one(index)
            except Exception as exc:  # noqa: BLE001
                log.warning("idle start failed for GPU%s: %s", index, exc)
        return self.snapshot(force=True)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start_workload(self, index: int):
        with self._lock:
            return self._start_workload(index)

    def _start_workload(self, index: int):
        index = int(index)
        row = self._row(index)
        if row is None:
            raise ValueError(f"GPU{index} 不存在")
        if not row["enabled"]:
            raise ValueError("空闲任务未启用")
        if not row["image"] or not row["command"]:
            raise ValueError("空闲任务缺少镜像或启动命令")
        if time.time() < self._suspend_until:
            raise ValueError("租户操作进行中，请稍后再试")
        reserved = self.is_reserved(index)
        if reserved:
            self.db.update_idle_gpu(index, status="reserved", last_error="")
            raise ValueError(
                "GPU 已分配给租户：" + "、".join(item["name"] for item in reserved)
            )
        external = self._external_processes(index)
        if external:
            message = "GPU 上有外部进程：" + "、".join(
                f"PID {proc['pid']}" for proc in external[:5]
            )
            self.db.update_idle_gpu(index, status="blocked", last_error=message)
            raise ValueError(message)
        if self.stress is not None and self.stress.get_container(index) is not None:
            message = "GPU 正在压力测试中，请先停止压力测试"
            self.db.update_idle_gpu(index, status="blocked", last_error=message)
            raise ValueError(message)
        if not self.docker.image_exists(row["image"]):
            message = f"镜像不存在：{row['image']}，请先在镜像页面拉取"
            self.db.update_idle_gpu(index, status="error", last_error=message)
            raise ValueError(message)
        existing = self.get_container(index)
        if existing is not None:
            if existing.status == "running":
                self.db.update_idle_gpu(
                    index, container_id=existing.id, status="running", last_error=""
                )
                return existing
            try:
                existing.remove(force=True, v=True)
                self.docker.invalidate_idle_cache()
            except DockerException:
                pass
        try:
            container = self.docker.client.containers.run(
                image=row["image"],
                entrypoint=["/bin/sh", "-c"],
                command=[row["command"]],
                name=f"fastai-idle-gpu{index}",
                detach=True,
                environment={
                    str(key): str(value)
                    for key, value in (
                        row["env"] if isinstance(row.get("env"), dict) else {}
                    ).items()
                },
                labels={"fastai.idle": "1", "fastai.gpu": str(index)},
                device_requests=[
                    DeviceRequest(
                        device_ids=[str(index)], capabilities=[["gpu"]]
                    )
                ],
                runtime="nvidia",
                init=True,
                pids_limit=4096,
                healthcheck={"test": ["NONE"]},
                restart_policy={"Name": "no"},
                log_config={
                    "Type": "json-file",
                    "Config": {"max-size": "10m", "max-file": "3"},
                },
            )
            self.docker.invalidate_idle_cache()
            self.db.update_idle_gpu(
                index,
                container_id=container.id,
                status="running",
                last_error="",
            )
            self._cache = None
            return container
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            self.db.update_idle_gpu(index, status="error", last_error=message)
            raise

    def stop(self, index: int, disabled: bool = False) -> None:
        with self._lock:
            return self._stop(index, disabled=disabled)

    def _stop(self, index: int, disabled: bool = False) -> None:
        index = int(index)
        container = self.get_container(index)
        if container is not None:
            try:
                # Let the workload handle SIGTERM before falling back to SIGKILL.
                container.stop(timeout=10)
            except DockerException as exc:
                log.warning("idle container stop failed: %s", exc)
            try:
                container.remove(force=True, v=True)
            except DockerException as exc:
                log.warning("idle container remove failed: %s", exc)
            self.docker.invalidate_idle_cache()
        self.db.update_idle_gpu(
            index,
            container_id=None,
            status="disabled" if disabled else "stopped",
            last_error="",
        )
        self._cache = None

    def disable(self, index: int) -> list[dict]:
        """Stop a workload and keep it stopped (turn auto-start off)."""
        index = int(index)
        with self._lock:
            self.db.update_idle_gpu(
                index, enabled=False, status="disabled", last_error=""
            )
            self._stop(index, disabled=True)
        self._cache = None
        return self.snapshot(force=True)

    def stop_for_gpus(self, indices: list[int], reason: str = "") -> list[str]:
        self._suspend_until = max(self._suspend_until, time.time() + 60)
        errors = []
        for index in indices:
            try:
                self.stop(int(index))
                # Never let a tenant container share a GPU with a fallback
                # workload. If Docker refused to remove it, abort the rental.
                if self.get_container(int(index)) is not None:
                    errors.append(f"GPU{index}: 空闲任务容器未能停止")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"GPU{index}: {exc}")
        if self.stress is not None:
            errors.extend(self.stress.stop_for_gpus(indices))
        if indices:
            # Give Docker a moment to release GPU processes and ports.
            time.sleep(0.6)
        if reason:
            log.info("stopped idle/stress workloads on %s (%s)", indices, reason)
        return errors

    def reconcile_one(self, index: int) -> None:
        with self._lock:
            return self._reconcile_one(index)

    def _reconcile_one(self, index: int) -> None:
        index = int(index)
        row = self._row(index)
        if row is None:
            return
        container = self.get_container(index)
        if not row["enabled"]:
            if container is not None:
                try:
                    container.remove(force=True, v=True)
                    self.docker.invalidate_idle_cache()
                except DockerException:
                    pass
            self.db.update_idle_gpu(
                index, container_id=None, status="disabled", last_error=""
            )
            return
        reserved = self.is_reserved(index)
        if reserved:
            if container is not None:
                try:
                    container.remove(force=True, v=True)
                    self.docker.invalidate_idle_cache()
                except DockerException:
                    pass
            self.db.update_idle_gpu(
                index,
                container_id=None,
                status="reserved",
                last_error="",
            )
            return
        external = self._external_processes(index)
        if external:
            if container is not None:
                try:
                    container.remove(force=True, v=True)
                    self.docker.invalidate_idle_cache()
                except DockerException:
                    pass
            self.db.update_idle_gpu(
                index,
                container_id=None,
                status="blocked",
                last_error="GPU 上有外部进程，未启动空闲任务",
            )
            return
        if self.stress is not None and self.stress.get_container(index) is not None:
            if container is not None:
                try:
                    container.remove(force=True, v=True)
                    self.docker.invalidate_idle_cache()
                except DockerException:
                    pass
            self.db.update_idle_gpu(
                index,
                container_id=None,
                status="blocked",
                last_error="GPU 正在压力测试中，未启动空闲任务",
            )
            return
        if container is not None and container.status == "running":
            self.db.update_idle_gpu(
                index, container_id=container.id, status="running", last_error=""
            )
            return
        if container is not None:
            try:
                container.remove(force=True, v=True)
                self.docker.invalidate_idle_cache()
            except DockerException:
                pass
        if time.time() < self._suspend_until:
            return
        try:
            self.start_workload(index)
        except Exception as exc:  # noqa: BLE001
            log.debug("idle reconcile start failed for GPU%s: %s", index, exc)

    def reconcile(self) -> None:
        self.ensure_rows()
        for gpu in self.gpu.snapshot():
            try:
                self.reconcile_one(int(gpu["index"]))
            except Exception as exc:  # noqa: BLE001
                log.warning("idle reconcile GPU%s failed: %s", gpu["index"], exc)

    def logs(self, index: int, tail: int = 200) -> str:
        container = self.get_container(index)
        if container is None:
            return ""
        try:
            raw = container.logs(tail=tail, timestamps=False)
            return raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        except DockerException as exc:
            return f"读取日志失败：{exc}"

    # ------------------------------------------------------------------
    # Async loop
    # ------------------------------------------------------------------
    async def start_loop(self) -> None:
        self._stop_event.clear()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="fastai-idle")

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self.reconcile)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("idle loop failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass

    async def stop_loop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
