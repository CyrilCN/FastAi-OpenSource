from __future__ import annotations

import logging
import threading

from docker.errors import DockerException, NotFound
from docker.types import DeviceRequest

from .config import Settings
from .db import Database
from .docker_manager import DockerManager
from .gpu import GPUManager
from .idle import IdleManager

log = logging.getLogger("fastai.stress")


# Generic CUDA stress workload: sustained FP16 Tensor Core GEMM loop. It uses
# only PyTorch + CUDA from the base image and requires no external scripts.
STRESS_SCRIPT = r"""
import os, time
import torch

torch.backends.cuda.matmul.allow_tf32 = True
try:
    torch.backends.cuda.matmul.allow_fp16_reduced_precision_reduction = True
except Exception:
    pass

requested = int(os.environ.get("STRESS_MATRIX_SIZE", "8192"))
mem_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
n = requested if mem_gb >= 16 else min(requested, 4096)
device = torch.device("cuda:0")
torch.cuda.set_device(device)
name = torch.cuda.get_device_name(device)
a = torch.randn((n, n), device=device, dtype=torch.float16)
b = torch.randn((n, n), device=device, dtype=torch.float16)
c = torch.empty((n, n), device=device, dtype=torch.float16)
torch.cuda.synchronize()
print(f"fastai stress: {name} matrix={n}x{n} dtype=fp16", flush=True)
start = time.time()
iterations = 0
while True:
    for _ in range(20):
        torch.mm(a, b, out=c)
    torch.cuda.synchronize()
    iterations += 20
    if iterations % 200 == 0:
        print(
            f"fastai stress: iterations={iterations} elapsed={time.time() - start:.1f}s",
            flush=True,
        )
"""


class StressManager:
    """Manual per-GPU stress workload (generic PyTorch CUDA burn-in).

    Separate from IdleManager's auto-start configuration: switches are not
    persisted as enabled idle tasks, containers are named
    ``fastai-stress-gpu<N>``, and they are never launched automatically on
    panel startup or host reboot. Tenant operations still stop them before a
    GPU is handed to a tenant.
    """

    LABEL = "fastai.stress"
    NAME_PREFIX = "fastai-stress-gpu"

    def __init__(
        self,
        settings: Settings,
        db: Database,
        docker: DockerManager,
        gpu: GPUManager,
        idle: IdleManager,
    ):
        self.settings = settings
        self.db = db
        self.docker = docker
        self.gpu = gpu
        self.idle = idle
        self._lock = threading.RLock()
        self._errors: dict[int, str] = {}

    @property
    def image(self) -> str:
        return self.settings.stress_image

    # ------------------------------------------------------------------
    # Container helpers
    # ------------------------------------------------------------------
    @classmethod
    def container_name(cls, index: int) -> str:
        return f"{cls.NAME_PREFIX}{int(index)}"

    def _raw_container(self, index: int):
        try:
            return self.docker.client.containers.get(self.container_name(index))
        except NotFound:
            return None
        except DockerException as exc:
            raise ValueError(f"Docker 不可用：{exc}") from exc

    def get_container(self, index: int):
        try:
            container = self._raw_container(int(index))
        except ValueError:
            return None
        if container is None:
            return None
        if (container.labels or {}).get(self.LABEL) != "1":
            return None
        return container

    @staticmethod
    def _is_running(container) -> bool:
        if container is None:
            return False
        try:
            container.reload()
        except DockerException:
            pass
        return getattr(container, "status", "") == "running"

    def _prereq_error(self) -> str:
        try:
            if not self.docker.image_exists(self.image):
                return f"镜像不存在：{self.image}，请先在镜像页面拉取或构建"
        except Exception as exc:  # noqa: BLE001
            return f"Docker 不可用：{exc}"
        return ""

    def _external_processes(self, index: int) -> list[dict]:
        try:
            processes = self.docker.gpu_processes().get(int(index), [])
        except Exception:  # noqa: BLE001
            return []
        return [proc for proc in processes if proc.get("external")]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def _start_one(self, index: int) -> None:
        index = int(index)
        gpu = next(
            (item for item in self.gpu.snapshot() if int(item["index"]) == index),
            None,
        )
        if gpu is None:
            raise ValueError(f"GPU{index} 不存在或已失联")

        existing = self._raw_container(index)
        if existing is not None:
            if (existing.labels or {}).get(self.LABEL) != "1":
                raise ValueError(
                    f"容器名 {self.container_name(index)} 已被其他容器占用"
                )
            if self._is_running(existing):
                self._errors.pop(index, None)
                self.docker.invalidate_stress_cache()
                return
            try:
                existing.remove(force=True, v=True)
                self.docker.invalidate_stress_cache()
            except DockerException as exc:
                raise ValueError(f"清理旧压力测试容器失败：{exc}") from exc

        reserved = self.idle.is_reserved(index)
        if reserved:
            names = "、".join(
                str(item.get("name") or item.get("id")) for item in reserved
            )
            raise ValueError(f"GPU 已分配给运行中的租户实例：{names}")
        idle_container = self.idle.get_container(index)
        if idle_container is not None and self._is_running(idle_container):
            raise ValueError("该 GPU 正在运行空闲任务，请先在 GPU 页停止空闲任务")
        external = self._external_processes(index)
        if external:
            pids = "、".join(str(proc.get("pid")) for proc in external[:5])
            raise ValueError(f"GPU 上有外部进程：PID {pids}")

        prereq = self._prereq_error()
        if prereq:
            raise ValueError(prereq)
        try:
            container = self.docker.client.containers.run(
                image=self.image,
                entrypoint=["python3"],
                command=["-u", "-c", STRESS_SCRIPT],
                name=self.container_name(index),
                detach=True,
                environment={
                    "PYTHONUNBUFFERED": "1",
                    "STRESS_MATRIX_SIZE": str(int(self.settings.stress_matrix_size)),
                },
                labels={
                    self.LABEL: "1",
                    "fastai.gpu": str(index),
                    "fastai.kind": "stress",
                },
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
        except Exception as exc:  # noqa: BLE001
            self._errors[index] = str(exc)
            try:
                self.docker.invalidate_stress_cache()
            except Exception:  # noqa: BLE001
                pass
            raise ValueError(str(exc)) from exc

        self.docker.invalidate_stress_cache()
        self._errors.pop(index, None)
        log.info("started GPU stress on GPU%s (%s)", index, container.id[:12])

    def _stop_one(self, index: int) -> None:
        index = int(index)
        container = self.get_container(index)
        if container is not None:
            errors: list[str] = []
            try:
                container.stop(timeout=10)
            except DockerException as exc:
                errors.append(f"停止失败：{exc}")
            try:
                container.remove(force=True, v=True)
            except DockerException as exc:
                errors.append(f"移除失败：{exc}")
            if errors:
                raise ValueError("；".join(errors))
        self.docker.invalidate_stress_cache()
        self._errors.pop(index, None)

    def start_one(self, index: int) -> dict:
        with self._lock:
            try:
                self._start_one(index)
            except ValueError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._errors[int(index)] = str(exc)
                raise ValueError(str(exc)) from exc
        return self.payload(started=[int(index)])

    def stop_one(self, index: int) -> dict:
        with self._lock:
            self._stop_one(index)
        return self.payload()

    def start_all(self) -> dict:
        started: list[int] = []
        errors: list[str] = []
        with self._lock:
            for gpu in self.gpu.snapshot():
                index = int(gpu["index"])
                if self._is_running(self.get_container(index)):
                    continue
                try:
                    self._start_one(index)
                    started.append(index)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"GPU{index}: {exc}")
            return self.payload(errors=errors, started=started)

    def stop_all(self) -> dict:
        errors: list[str] = []
        with self._lock:
            containers = []
            try:
                containers = self.docker.client.containers.list(
                    all=True, filters={"label": f"{self.LABEL}=1"}
                )
            except DockerException:
                containers = []
            for container in containers:
                if (container.labels or {}).get(self.LABEL) != "1":
                    continue
                label = (container.labels or {}).get("fastai.gpu", "?")
                try:
                    container.stop(timeout=10)
                except DockerException as exc:
                    errors.append(f"GPU{label} 停止失败：{exc}")
                try:
                    container.remove(force=True, v=True)
                except DockerException as exc:
                    errors.append(f"GPU{label} 移除失败：{exc}")
            for gpu in self.gpu.snapshot():
                index = int(gpu["index"])
                if self.get_container(index) is not None:
                    try:
                        self._stop_one(index)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"GPU{index}: {exc}")
            self._errors.clear()
            self.docker.invalidate_stress_cache()
        return self.payload(errors=errors)

    def stop_for_gpus(self, indices: list[int]) -> list[str]:
        errors: list[str] = []
        with self._lock:
            for index in indices:
                try:
                    self._stop_one(int(index))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"GPU{index}: 压力测试停止失败：{exc}")
        return errors

    # ------------------------------------------------------------------
    # Snapshot / API payload
    # ------------------------------------------------------------------
    def snapshot(self, force: bool = False) -> list[dict]:
        gpus = self.gpu.snapshot()
        try:
            processes = self.docker.gpu_processes()
        except Exception:  # noqa: BLE001
            processes = {}
        prereq = self._prereq_error()
        result: list[dict] = []
        for gpu in gpus:
            index = int(gpu["index"])
            try:
                container = self.get_container(index)
                running = self._is_running(container)
            except Exception:  # noqa: BLE001
                container = None
                running = False
            assigned = self.idle.assigned_to(index)
            reserved = [item for item in assigned if item.get("occupying")]
            try:
                idle_container = self.idle.get_container(index)
                idle_running = self._is_running(idle_container)
            except Exception:  # noqa: BLE001
                idle_running = False
            external = [
                proc
                for proc in processes.get(index, [])
                if proc.get("external")
            ]
            last_error = prereq or self._errors.get(index, "")
            if running:
                status = "running"
                last_error = ""
            elif reserved:
                status = "reserved"
            elif idle_running:
                status = "idle"
            elif external:
                status = "blocked"
            elif last_error:
                status = "error"
            else:
                status = "stopped"
            blocked_reason = ""
            if status == "reserved":
                blocked_reason = "GPU 已分配给运行中的租户实例"
            elif status == "idle":
                blocked_reason = "GPU 正在运行空闲任务，请先停止空闲任务"
            elif status == "blocked":
                blocked_reason = "GPU 上有外部进程占用"
            can_start = bool(
                not reserved
                and not idle_running
                and not external
                and not prereq
            )
            result.append(
                {
                    "gpu_index": index,
                    "gpu_name": gpu.get("name") or f"GPU{index}",
                    "pci_bus": gpu.get("pci_bus") or "",
                    "running": running,
                    "status": status,
                    "can_start": can_start,
                    "blocked_reason": blocked_reason,
                    "error": last_error,
                    "container_name": self.container_name(index),
                    "workload": "PyTorch FP16 GEMM",
                    "image": self.image,
                    "tenant": reserved,
                    "assigned": assigned,
                    "external_processes": external,
                    "temp": gpu.get("temp"),
                    "util": gpu.get("util"),
                    "power_w": gpu.get("power_w"),
                    "power_limit_w": gpu.get("power_limit_w"),
                    "memory_used_mb": gpu.get("memory_used_mb"),
                    "memory_total_mb": gpu.get("memory_total_mb"),
                }
            )
        result.sort(key=lambda item: int(item["gpu_index"]))
        return result

    def payload(
        self,
        errors: list[str] | None = None,
        started: list[int] | None = None,
    ) -> dict:
        gpus = self.snapshot()
        return {
            "gpus": gpus,
            "summary": {
                "total": len(gpus),
                "running": sum(1 for item in gpus if item["running"]),
                "eligible": sum(
                    1
                    for item in gpus
                    if not item["running"] and item["can_start"]
                ),
            },
            "errors": list(errors or []),
            "started": list(started or []),
        }
