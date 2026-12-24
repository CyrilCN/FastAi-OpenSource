from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from .utils import finite, run_cmd

log = logging.getLogger("fastai.gpu")

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MIB = 1024**2

LINK_LABELS = {
    "X": "自身",
    "SYS": "跨 NUMA (PCIe)",
    "NODE": "同 NUMA (PCIe)",
    "PHB": "PCIe Host Bridge",
    "PXB": "PCIe Switch",
    "PIX": "PCIe",
}


def _nvml_string(value) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def _proc_name(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


class GPUManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._nvml = None
        self._nvml_ok = False
        self._last_error = "NVML 未初始化"
        self._topology_cache: dict | None = None
        self._topology_at = 0.0
        self._last_init_attempt = 0.0
        self.init()

    # ------------------------------------------------------------------
    # NVML lifecycle
    # ------------------------------------------------------------------
    def init(self) -> None:
        with self._lock:
            if self._nvml_ok:
                return
            try:
                import pynvml

                pynvml.nvmlInit()
                self._nvml = pynvml
                self._nvml_ok = True
                self._last_error = ""
                log.info("NVML initialised")
            except Exception as exc:  # noqa: BLE001 - driver errors vary
                self._nvml = None
                self._nvml_ok = False
                self._last_error = str(exc)
                log.warning("NVML unavailable: %s", exc)
            finally:
                self._last_init_attempt = time.time()

    def _ensure(self) -> bool:
        if self._nvml_ok:
            return True
        if time.time() - self._last_init_attempt > 30:
            self.init()
        return self._nvml_ok

    @property
    def available(self) -> bool:
        return self._nvml_ok

    @property
    def last_error(self) -> str:
        return self._last_error

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------
    def snapshot(self) -> list[dict]:
        if not self._ensure():
            return []
        nvml = self._nvml
        assert nvml is not None
        gpus: list[dict] = []
        with self._lock:
            try:
                count = nvml.nvmlDeviceGetCount()
            except Exception as exc:  # noqa: BLE001
                self._nvml_ok = False
                self._last_error = str(exc)
                return []
            for index in range(count):
                try:
                    handle = nvml.nvmlDeviceGetHandleByIndex(index)
                    name = _nvml_string(nvml.nvmlDeviceGetName(handle))
                    uuid = _nvml_string(nvml.nvmlDeviceGetUUID(handle))
                    pci = nvml.nvmlDeviceGetPciInfo(handle)
                    mem = nvml.nvmlDeviceGetMemoryInfo(handle)
                    util = nvml.nvmlDeviceGetUtilizationRates(handle)
                    temp = nvml.nvmlDeviceGetTemperature(
                        handle, nvml.NVML_TEMPERATURE_GPU
                    )
                    power = finite(nvml.nvmlDeviceGetPowerUsage(handle) / 1000.0)
                    try:
                        power_limit = finite(
                            nvml.nvmlDeviceGetEnforcedPowerLimit(handle) / 1000.0
                        )
                    except Exception:  # noqa: BLE001
                        power_limit = 0.0
                    try:
                        min_mw, max_mw = nvml.nvmlDeviceGetPowerManagementLimitConstraints(handle)
                        power_min = round(min_mw / 1000.0, 1)
                        power_max = round(max_mw / 1000.0, 1)
                    except Exception:  # noqa: BLE001
                        power_min = 0.0
                        power_max = 0.0
                    try:
                        fan = int(nvml.nvmlDeviceGetFanSpeed(handle))
                    except Exception:  # noqa: BLE001
                        fan = None

                    processes: dict[int, dict] = {}
                    for getter in (
                        nvml.nvmlDeviceGetComputeRunningProcesses,
                        nvml.nvmlDeviceGetGraphicsRunningProcesses,
                    ):
                        try:
                            entries = getter(handle)
                        except Exception:  # noqa: BLE001
                            entries = []
                        for proc in entries:
                            used = int(getattr(proc, "usedGpuMemory", 0) or 0)
                            if used < 0 or used > mem.total:
                                used = 0
                            processes[proc.pid] = {
                                "pid": proc.pid,
                                "used_mb": used // MIB,
                                "name": _proc_name(proc.pid),
                            }

                    gpus.append(
                        {
                            "index": index,
                            "name": name,
                            "uuid": uuid,
                            "pci_bus": _nvml_string(pci.busId),
                            "memory_total_mb": mem.total // MIB,
                            "memory_used_mb": mem.used // MIB,
                            "memory_free_mb": mem.free // MIB,
                            "util": int(util.gpu),
                            "mem_util": int(util.memory),
                            "temp": int(temp),
                            "power_w": round(power, 1),
                            "power_limit_w": round(power_limit, 1),
                            "power_min_w": power_min,
                            "power_max_w": power_max,
                            "fan": fan,
                            "processes": sorted(processes.values(), key=lambda p: p["pid"]),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("NVML read failed for GPU %s: %s", index, exc)
        return gpus

    # ------------------------------------------------------------------
    # Topology
    # ------------------------------------------------------------------
    def topology(self, force: bool = False) -> dict:
        with self._lock:
            if (
                not force
                and self._topology_cache is not None
                and time.time() - self._topology_at < 60
            ):
                return self._topology_cache
        parsed = self._parse_topology()
        with self._lock:
            self._topology_cache = parsed
            self._topology_at = time.time()
        return parsed

    def _parse_topology(self) -> dict:
        try:
            proc = run_cmd(["nvidia-smi", "topo", "-m"], timeout=10)
            raw = ANSI_RE.sub("", proc.stdout)
        except Exception as exc:  # noqa: BLE001
            return {
                "available": False,
                "error": str(exc),
                "gpu_count": 0,
                "links": [],
                "matrix": [],
                "nvlink_pairs": [],
            }

        rows: dict[int, list[str]] = {}
        for line in raw.splitlines():
            line = line.strip()
            match = re.match(r"^GPU(\d+)\s+(.+)$", line)
            if not match:
                continue
            index = int(match.group(1))
            cells = match.group(2).split()
            rows[index] = cells

        count = (max(rows) + 1) if rows else 0
        if count == 0:
            return {
                "available": False,
                "error": "无法解析 nvidia-smi topo -m",
                "gpu_count": 0,
                "links": [],
                "matrix": [],
                "nvlink_pairs": [],
            }

        matrix: list[list[str]] = []
        for i in range(count):
            cells = rows.get(i, [])
            row = cells[:count]
            if len(row) < count:
                row += ["?"] * (count - len(row))
            matrix.append([cell.strip() for cell in row])

        links: list[dict] = []
        for a in range(count):
            for b in range(a + 1, count):
                link_type = matrix[a][b]
                nv_match = re.match(r"^NV(\d+)$", link_type)
                nvlink = bool(nv_match)
                links.append(
                    {
                        "a": a,
                        "b": b,
                        "type": link_type,
                        "label": (
                            f"NVLink x{nv_match.group(1)}"
                            if nvlink
                            else LINK_LABELS.get(link_type, link_type)
                        ),
                        "nvlink": nvlink,
                        "nvlinks": int(nv_match.group(1)) if nv_match else 0,
                    }
                )

        nvlink_pairs = [link for link in links if link["nvlink"]]
        nvlink_pairs.sort(key=lambda link: (-link["nvlinks"], link["a"], link["b"]))
        return {
            "available": True,
            "error": "",
            "gpu_count": count,
            "matrix": matrix,
            "links": links,
            "nvlink_pairs": nvlink_pairs,
        }

    def link_between(self, a: int, b: int) -> dict | None:
        if a == b:
            return {
                "a": a,
                "b": b,
                "type": "X",
                "label": "自身",
                "nvlink": False,
                "nvlinks": 0,
            }
        topo = self.topology()
        lo, hi = sorted((a, b))
        for link in topo.get("links", []):
            if link["a"] == lo and link["b"] == hi:
                return link
        return None

    def best_pair(self, available: list[int]) -> list[int]:
        available_set = set(available)
        topo = self.topology()
        for link in topo.get("nvlink_pairs", []):
            if link["a"] in available_set and link["b"] in available_set:
                return [link["a"], link["b"]]
        return available[:2]

    def recommended_pairs(self, available: list[int] | None = None) -> list[list[int]]:
        allowed = set(available) if available is not None else None
        topo = self.topology()
        pairs = []
        for link in topo.get("nvlink_pairs", []):
            if allowed is None or {link["a"], link["b"]} <= allowed:
                pairs.append([link["a"], link["b"]])
        return pairs

    # ------------------------------------------------------------------
    # Power limit
    # ------------------------------------------------------------------
    def set_power_limit(self, index: int, watts: int) -> dict:
        """Set a GPU power cap through the narrow root helper."""
        proc = run_cmd(
            [
                "sudo",
                "-n",
                "/usr/local/sbin/fastai-gpu-power",
                "set",
                str(int(index)),
                str(int(watts)),
            ],
            timeout=20,
        )
        if proc.returncode != 0:
            raise ValueError(
                (proc.stderr or proc.stdout or "设置功耗失败").strip()
            )
        lines = (proc.stdout or "").strip().splitlines()
        if not lines:
            return {}
        try:
            return json.loads(lines[-1])
        except (ValueError, TypeError):
            return {}

    # ------------------------------------------------------------------
    # Driver / version info
    # ------------------------------------------------------------------
    def driver_info(self) -> dict:
        result = {
            "driver_version": "",
            "cuda_version": "",
            "nvml_version": "",
            "available": self._nvml_ok,
            "error": self._last_error,
        }
        if self._ensure():
            nvml = self._nvml
            assert nvml is not None
            try:
                result["driver_version"] = _nvml_string(nvml.nvmlSystemGetDriverVersion())
            except Exception:  # noqa: BLE001
                pass
            try:
                version = int(nvml.nvmlSystemGetCudaDriverVersion_v2())
            except Exception:  # noqa: BLE001
                try:
                    version = int(nvml.nvmlSystemGetCudaDriverVersion())
                except Exception:  # noqa: BLE001
                    version = 0
            if version:
                result["cuda_version"] = f"{version // 1000}.{(version % 1000) // 10}"
            try:
                result["nvml_version"] = _nvml_string(nvml.nvmlSystemGetNVMLVersion())
            except Exception:  # noqa: BLE001
                pass
        if not result["driver_version"]:
            try:
                proc = run_cmd(
                    ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                    timeout=5,
                )
                result["driver_version"] = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ""
            except Exception:  # noqa: BLE001
                pass
        return result
