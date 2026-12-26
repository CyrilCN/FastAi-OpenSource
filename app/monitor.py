from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path

import psutil

from .config import Settings
from .db import Database, utcnow
from .docker_manager import DockerManager, DockerUnavailable
from .gpu import GPUManager
from .quota import QuotaManager
from .utils import GIB, days_left, finite, human_bytes, is_expired

log = logging.getLogger("fastai.monitor")


class Monitor:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        gpu: GPUManager,
        docker: DockerManager,
        quota: QuotaManager,
    ):
        self.settings = settings
        self.db = db
        self.gpu = gpu
        self.docker = docker
        self.quota = quota
        self._lock = asyncio.Lock()
        self._latest: dict | None = None
        self._loop_task: asyncio.Task | None = None
        self._disk_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._disk_usage: dict[str, dict] = {}
        self._disk_at: dict[str, float] = {}
        self._last_persist = 0.0
        self._last_prune = 0.0
        self._last_expiry = 0.0
        self._host_prev_net: tuple[float, int, int] | None = None
        self._host_prev_time = time.time()
        self._status_cache: dict[str, str] = {}
        self._usage_last_ts: float | None = None
        self._usage_inst_dirty: dict[tuple[int, str], dict] = {}
        self._usage_gpu_dirty: dict[tuple[int, str, int], dict] = {}
        self._usage_gpu_all_dirty: dict[tuple[int, int], dict] = {}
        psutil.cpu_percent(interval=None)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        self._stop_event.clear()
        try:
            self.db.backfill_gpu_usage_from_metrics()
        except Exception as exc:  # noqa: BLE001
            log.warning("usage backfill failed: %s", exc)
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._loop(), name="fastai-monitor")
        if self._disk_task is None or self._disk_task.done():
            self._disk_task = asyncio.create_task(self._disk_loop(), name="fastai-disk")
        # Prime the first snapshot so the first HTTP request has data.
        try:
            await self.sample_once()
        except Exception as exc:  # noqa: BLE001
            log.warning("initial sample failed: %s", exc)

    async def stop(self) -> None:
        self._stop_event.set()
        try:
            self.flush_usage()
        except Exception as exc:  # noqa: BLE001
            log.warning("flush usage on stop failed: %s", exc)
        for task in (self._loop_task, self._disk_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        self._loop_task = None
        self._disk_task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            started = time.time()
            try:
                await self.sample_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("monitor sample failed: %s", exc)
            elapsed = time.time() - started
            await asyncio.sleep(max(0.5, 3.0 - elapsed))

    async def _disk_loop(self) -> None:
        while not self._stop_event.is_set():
            instances = self.db.active_instances()
            loop = asyncio.get_running_loop()
            for instance in instances:
                if self._stop_event.is_set():
                    break
                try:
                    usage = await loop.run_in_executor(
                        None,
                        self.quota.usage,
                        int(instance["project_id"]),
                        Path(instance["workspace_path"]),
                        int(instance["disk_gb"]),
                    )
                    self._disk_usage[instance["id"]] = usage
                    self._disk_at[instance["id"]] = time.time()
                except Exception as exc:  # noqa: BLE001
                    log.debug("disk usage failed for %s: %s", instance["id"], exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass

    # ------------------------------------------------------------------
    # Sampling
    # ------------------------------------------------------------------
    async def sample_once(self) -> dict:
        async with self._lock:
            loop = asyncio.get_running_loop()
            host = await loop.run_in_executor(None, self._host_snapshot)
            gpus = await loop.run_in_executor(None, self.gpu.snapshot)
            topology = await loop.run_in_executor(None, self.gpu.topology)
            driver = await loop.run_in_executor(None, self.gpu.driver_info)
            instances = self.db.active_instances()
            docker_ok = await loop.run_in_executor(None, self.docker.ping)
            statuses: dict[str, dict] = {}
            if docker_ok:
                statuses = await loop.run_in_executor(
                    None, self._sync_statuses, instances
                )
                # Status changes may have updated the DB.
                instances = self.db.active_instances()
            stats = await loop.run_in_executor(None, self.docker.stats_all, instances)
            allocations = await loop.run_in_executor(None, self.docker.gpu_allocations)
            overview = self._build_overview(
                host=host,
                gpus=gpus,
                topology=topology,
                driver=driver,
                instances=instances,
                statuses=statuses,
                stats=stats,
                allocations=allocations,
                docker_ok=docker_ok,
            )
            self._latest = overview
            self._accumulate_usage(overview)
            self._maybe_persist(overview)
            self._maybe_auto_stop(instances)
            return overview

    # ------------------------------------------------------------------
    # GPU / instance usage hourly accumulation
    # ------------------------------------------------------------------
    def _accumulate_usage(self, overview: dict) -> None:
        now = float(overview.get("timestamp") or time.time())
        if self._usage_last_ts is None:
            self._usage_last_ts = now
            return
        dt = now - self._usage_last_ts
        self._usage_last_ts = now
        if dt <= 0:
            return
        # Monitor samples every ~3s. Cap delayed samples so a paused service
        # or host suspend is not mis-counted as instance runtime.
        dt = min(dt, 15.0)
        bucket_ts = int(now // 3600 * 3600)
        util_by_index: dict[int, float] = {}
        for gpu in overview.get("gpus") or []:
            try:
                index = int(gpu.get("index"))
                util = max(0.0, min(100.0, float(gpu.get("util") or 0)))
            except (TypeError, ValueError):
                continue
            util_by_index[index] = util
            key = (bucket_ts, index)
            rec = self._usage_gpu_all_dirty.setdefault(
                key,
                {
                    "sample_seconds": 0.0,
                    "util_integral": 0.0,
                    "busy_seconds": 0.0,
                    "max_util": 0.0,
                },
            )
            rec["sample_seconds"] += dt
            rec["util_integral"] += util * dt
            rec["busy_seconds"] += (util / 100.0) * dt
            rec["max_util"] = max(rec["max_util"], util)
        for instance in overview.get("instances") or []:
            if instance.get("status") != "running":
                continue
            instance_id = str(instance.get("id") or "")
            if not instance_id:
                continue
            try:
                gpu_ids = sorted(
                    {int(value) for value in (instance.get("gpu_ids") or [])}
                )
            except (TypeError, ValueError):
                gpu_ids = []
            name = str(instance.get("name") or "")
            customer = str(instance.get("customer_name") or "")
            key = (bucket_ts, instance_id)
            rec = self._usage_inst_dirty.setdefault(
                key,
                {
                    "instance_name": name,
                    "customer_name": customer,
                    "gpu_ids": gpu_ids,
                    "running_seconds": 0.0,
                    "gpu_seconds": 0.0,
                },
            )
            rec["instance_name"] = name or rec["instance_name"]
            rec["customer_name"] = customer or rec["customer_name"]
            rec["gpu_ids"] = gpu_ids
            rec["running_seconds"] += dt
            rec["gpu_seconds"] += dt * len(gpu_ids)
            for gpu_index in gpu_ids:
                util = util_by_index.get(gpu_index, 0.0)
                gkey = (bucket_ts, instance_id, gpu_index)
                grec = self._usage_gpu_dirty.setdefault(
                    gkey,
                    {
                        "instance_name": name,
                        "customer_name": customer,
                        "running_seconds": 0.0,
                        "util_integral": 0.0,
                        "busy_seconds": 0.0,
                    },
                )
                grec["instance_name"] = name or grec["instance_name"]
                grec["customer_name"] = customer or grec["customer_name"]
                grec["running_seconds"] += dt
                grec["util_integral"] += util * dt
                grec["busy_seconds"] += (util / 100.0) * dt

    def flush_usage(self) -> None:
        if not (
            self._usage_inst_dirty
            or self._usage_gpu_dirty
            or self._usage_gpu_all_dirty
        ):
            return
        now = utcnow()
        inst_rows = [
            (
                bucket_ts,
                instance_id,
                rec["instance_name"],
                rec["customer_name"],
                json.dumps(rec["gpu_ids"], separators=(",", ":")),
                rec["running_seconds"],
                rec["gpu_seconds"],
                now,
            )
            for (bucket_ts, instance_id), rec in self._usage_inst_dirty.items()
        ]
        gpu_rows = [
            (
                bucket_ts,
                instance_id,
                gpu_index,
                rec["instance_name"],
                rec["customer_name"],
                rec["running_seconds"],
                rec["util_integral"],
                rec["busy_seconds"],
                now,
            )
            for (bucket_ts, instance_id, gpu_index), rec in self._usage_gpu_dirty.items()
        ]
        gpu_all_rows = [
            (
                bucket_ts,
                gpu_index,
                rec["sample_seconds"],
                rec["util_integral"],
                rec["busy_seconds"],
                rec["max_util"],
                now,
            )
            for (bucket_ts, gpu_index), rec in self._usage_gpu_all_dirty.items()
        ]
        self.db.add_usage_accumulators(inst_rows, gpu_rows, gpu_all_rows)
        self._usage_inst_dirty = {}
        self._usage_gpu_dirty = {}
        self._usage_gpu_all_dirty = {}

    def _sync_statuses(self, instances: list[dict]) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for instance in instances:
            try:
                status = self.docker.container_status(instance)
            except DockerUnavailable:
                continue
            except Exception:  # noqa: BLE001
                continue
            result[instance["id"]] = status
            current = instance.get("status")
            new = status["status"]
            if new == "missing" and current in {"creating", "deleted"}:
                continue
            if current in {"creating", "error"}:
                continue
            if new != current:
                self.db.update_instance(
                    instance["id"], status=new, status_message=status.get("detail", "")
                )
                if current and new in {"running", "stopped", "missing"}:
                    self.db.add_event(
                        "状态变更",
                        f"{instance['name']}: {current} → {new}",
                        instance_id=instance["id"],
                    )
        return result

    def _host_snapshot(self) -> dict:
        now = time.time()
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        net = psutil.net_io_counters()
        if self._host_prev_net is None:
            rx_rate = tx_rate = 0.0
        else:
            prev_time, prev_rx, prev_tx = self._host_prev_net
            delta = max(0.001, now - prev_time)
            rx_rate = max(0.0, (net.bytes_recv - prev_rx) / delta)
            tx_rate = max(0.0, (net.bytes_sent - prev_tx) / delta)
        self._host_prev_net = (now, net.bytes_recv, net.bytes_sent)
        self._host_prev_time = now
        load = psutil.getloadavg()
        disks = []
        for label, path in (
            ("系统盘 /", "/"),
            ("数据盘 /mnt/data", "/mnt/data"),
            ("租户数据盘", str(self.settings.data_root)),
        ):
            try:
                usage = psutil.disk_usage(path)
                mounted = (
                    self.settings.data_root_ready
                    if path == str(self.settings.data_root)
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
        mount_options = self._mount_options()
        return {
            "hostname": os.uname().nodename,
            "platform": " ".join(os.uname()),
            "cpu_percent": finite(psutil.cpu_percent(interval=None)),
            "cpu_count": psutil.cpu_count(logical=True) or 1,
            "cpu_physical": psutil.cpu_count(logical=False) or 0,
            "load": [round(value, 2) for value in load],
            "mem_total": mem.total,
            "mem_used": mem.used,
            "mem_available": mem.available,
            "mem_percent": mem.percent,
            "swap_total": swap.total,
            "swap_used": swap.used,
            "net_rx_rate": rx_rate,
            "net_tx_rate": tx_rate,
            "uptime": int(now - psutil.boot_time()),
            "disks": disks,
            "mount_options": mount_options,
            "data_root_ready": self.settings.data_root_ready,
        }

    def _mount_options(self) -> dict[str, str]:
        result: dict[str, str] = {}
        try:
            with open("/proc/mounts", encoding="utf-8") as handle:
                for line in handle:
                    parts = line.split()
                    if len(parts) >= 4:
                        result[parts[1]] = parts[3]
        except OSError:
            pass
        return result

    # ------------------------------------------------------------------
    # Overview
    # ------------------------------------------------------------------
    def _build_overview(
        self,
        host: dict,
        gpus: list[dict],
        topology: dict,
        driver: dict,
        instances: list[dict],
        statuses: dict[str, dict],
        stats: dict[str, dict],
        allocations: dict[int, dict],
        docker_ok: bool,
    ) -> dict:
        now = time.time()
        cpu_threads_allocated = sum(
            float(item.get("cpu_threads") or item["cpu_cores"])
            for item in instances
        )
        cpu_allocated = cpu_threads_allocated / max(
            1, self.settings.cpu_threads_per_core
        )
        mem_allocated = sum(int(item["memory_gb"]) for item in instances)
        disk_allocated = sum(int(item["disk_gb"]) for item in instances)
        gpu_used: set[int] = set()
        for instance in instances:
            gpu_used.update(int(value) for value in instance.get("gpu_ids", []))

        gpu_cards = []
        for gpu in gpus:
            index = int(gpu["index"])
            allocation = allocations.get(index, {"instances": [], "external": [], "processes": []})
            gpu_cards.append(
                {
                    **gpu,
                    "allocated": index in gpu_used,
                    "allocations": allocation.get("instances", []),
                    "external_processes": allocation.get("external", []),
                    "idle_processes": allocation.get("idle", []),
                    "stress_processes": allocation.get("stress", []),
                    "processes": allocation.get("processes", []),
                }
            )

        instance_cards = []
        alerts: list[dict] = []
        if not self.settings.data_root_ready:
            alerts.append(
                {
                    "level": "critical",
                    "title": "租户数据盘未挂载",
                    "detail": f"{self.settings.data_root} 不在独立挂载点上，创建实例已被禁用。",
                }
            )
        if not docker_ok:
            alerts.append(
                {
                    "level": "critical",
                    "title": "Docker 不可用",
                    "detail": self.docker.last_error or self.settings.docker_socket,
                }
            )
        if self.quota.mode != "xfs":
            alerts.append(
                {
                    "level": "warning",
                    "title": "未启用硬磁盘配额",
                    "detail": self.quota.last_error or "当前为软限制模式，面板只统计用量。",
                }
            )

        for instance in instances:
            status = statuses.get(instance["id"]) or {
                "status": instance.get("status", "unknown"),
                "detail": instance.get("status_message", ""),
                "health": "unknown",
            }
            stat = stats.get(instance["id"], {})
            disk = self._disk_usage.get(instance["id"], {})
            if not disk:
                disk = {
                    "used_bytes": 0,
                    "limit_bytes": int(instance["disk_gb"]) * GIB,
                    "used_pct": 0,
                    "source": "pending",
                    "hard": self.quota.mode == "xfs",
                }
            links = []
            gpu_ids = [int(value) for value in instance.get("gpu_ids", [])]
            for pos, gpu_a in enumerate(gpu_ids):
                for gpu_b in gpu_ids[pos + 1 :]:
                    link = self.gpu.link_between(gpu_a, gpu_b)
                    if link:
                        links.append(link)
            left = days_left(instance.get("expires_at"))
            expired = is_expired(instance.get("expires_at"))
            if left is not None and not expired and 0 <= left <= 3:
                alerts.append(
                    {
                        "level": "warning",
                        "title": "实例即将到期",
                        "detail": f"{instance['name']}（{instance['customer_name']}）还剩 {left} 天",
                    }
                )
            if expired:
                alerts.append(
                    {
                        "level": "critical",
                        "title": "实例已到期",
                        "detail": f"{instance['name']}（{instance['customer_name']}）已到期",
                    }
                )
            if disk.get("used_pct", 0) >= 90:
                alerts.append(
                    {
                        "level": "warning",
                        "title": "磁盘接近上限",
                        "detail": f"{instance['name']} 已使用 {disk['used_pct']:.0f}%",
                    }
                )
            safe_instance = {
                key: value for key, value in instance.items() if key != "secrets_path"
            }
            raw_threads = instance.get("cpu_threads")
            actual_threads = (
                float(raw_threads)
                if raw_threads is not None
                else float(instance["cpu_cores"])
            )
            safe_instance["cpu_threads"] = round(actual_threads, 2)
            safe_instance["cpu_physical"] = round(
                actual_threads / max(1, self.settings.cpu_threads_per_core), 2
            )
            safe_instance["cpu_legacy"] = raw_threads is None
            pool = self.settings.pool_for_path(instance.get("workspace_path") or "")
            safe_instance["storage_pool"] = pool["id"] if pool else ""
            instance_cards.append(
                {
                    **safe_instance,
                    "status": status.get("status", instance.get("status")),
                    "status_detail": status.get("detail", ""),
                    "health": status.get("health", "unknown"),
                    "started_at": status.get("started_at", ""),
                    "restart_count": status.get("restart_count", 0),
                    "stats": stat,
                    "disk": disk,
                    "gpu_links": links,
                    "days_left": left,
                    "expired": expired,
                }
            )

        for gpu in gpu_cards:
            if gpu.get("external_processes"):
                pids = ", ".join(str(proc["pid"]) for proc in gpu["external_processes"][:5])
                alerts.append(
                    {
                        "level": "warning",
                        "title": f"GPU{gpu['index']} 被外部进程占用",
                        "detail": f"PID: {pids}",
                    }
                )

        data_disk = next(
            (item for item in host["disks"] if item["path"] == str(self.settings.data_root)),
            None,
        )
        if data_disk and data_disk["percent"] >= 90:
            alerts.append(
                {
                    "level": "warning",
                    "title": "数据盘空间不足",
                    "detail": f"已使用 {data_disk['percent']:.0f}%",
                }
            )

        events = []
        for event in self.db.list_events(limit=10):
            events.append(
                {
                    **event,
                    "created_at": event["created_at"],
                }
            )

        return {
            "timestamp": now,
            "host": host,
            "docker": {
                "ok": docker_ok,
                "error": self.docker.last_error,
                "socket": self.settings.docker_socket,
            },
            "gpus": gpu_cards,
            "topology": topology,
            "driver": driver,
            "instances": instance_cards,
            "capacity": {
                "cpu_total": self.settings.cpu_total,
                "cpu_reserve": self.settings.cpu_reserve,
                "cpu_capacity": self.settings.cpu_capacity,
                "cpu_allocated": round(cpu_allocated, 2),
                "cpu_threads_per_core": self.settings.cpu_threads_per_core,
                "cpu_threads_total": self.settings.cpu_threads_total,
                "cpu_threads_capacity": self.settings.cpu_threads_capacity,
                "cpu_threads_allocated": round(cpu_threads_allocated, 2),
                "mem_total_gb": self.settings.mem_total_gb,
                "mem_reserve_gb": self.settings.mem_reserve_gb,
                "mem_capacity_gb": self.settings.mem_capacity_gb,
                "mem_allocated_gb": mem_allocated,
                "disk_allocated_gb": disk_allocated,
                "disk_reserve_gb": self.settings.disk_reserve_gb,
                "gpu_total": len(gpus),
                "gpu_used": len(gpu_used),
                "gpu_used_ids": sorted(gpu_used),
                "instance_count": len(instances),
                "running_count": sum(
                    1
                    for item in instance_cards
                    if item["status"] == "running"
                ),
            },
            "quota": self.quota.status(),
            "alerts": alerts,
            "events": events,
        }

    def overview(self) -> dict:
        return self._latest or {
            "timestamp": time.time(),
            "host": {},
            "docker": {"ok": False, "error": "监控尚未就绪"},
            "gpus": [],
            "topology": {"gpu_count": 0, "links": []},
            "driver": {},
            "instances": [],
            "capacity": {},
            "quota": self.quota.status(),
            "alerts": [{"level": "warning", "title": "正在采集数据", "detail": "请稍候"}],
            "events": [],
        }

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------
    def _maybe_persist(self, overview: dict) -> None:
        now = time.time()
        if now - self._last_persist < 30:
            return
        self._last_persist = now
        ts = int(now // 30 * 30)
        rows: list[tuple[int, str, str, dict]] = []
        host = overview.get("host") or {}
        rows.append(
            (
                ts,
                "host",
                "all",
                {
                    "cpu": host.get("cpu_percent", 0),
                    "mem": host.get("mem_percent", 0),
                    "load": (host.get("load") or [0])[0],
                    "rx": host.get("net_rx_rate", 0),
                    "tx": host.get("net_tx_rate", 0),
                },
            )
        )
        for gpu in overview.get("gpus", []):
            rows.append(
                (
                    ts,
                    "gpu",
                    str(gpu["index"]),
                    {
                        "util": gpu.get("util", 0),
                        "mem_used": gpu.get("memory_used_mb", 0),
                        "mem_total": gpu.get("memory_total_mb", 0),
                        "temp": gpu.get("temp", 0),
                        "power": gpu.get("power_w", 0),
                    },
                )
            )
        for instance in overview.get("instances", []):
            stat = instance.get("stats") or {}
            rows.append(
                (
                    ts,
                    "instance",
                    instance["id"],
                    {
                        "cpu": stat.get("cpu_percent", 0),
                        "mem": stat.get("mem_used", 0),
                        "disk": (instance.get("disk") or {}).get("used_bytes", 0),
                    },
                )
            )
        try:
            self.db.add_metrics(rows)
        except Exception as exc:  # noqa: BLE001
            log.debug("persist metrics failed: %s", exc)
        try:
            self.flush_usage()
        except Exception as exc:  # noqa: BLE001
            log.warning("persist usage failed: %s", exc)
        if now - self._last_prune > 3600:
            self._last_prune = now
            try:
                self.db.prune_metrics(int(now) - 7 * 86400)
            except Exception:  # noqa: BLE001
                pass

    def history(self, minutes: int = 60) -> dict:
        since = int(time.time()) - max(1, minutes) * 60
        host = self.db.metric_history("host", "all", since)
        gpus: dict[str, list[dict]] = {}
        for key in self.db.metric_keys("gpu", since):
            gpus[key] = self.db.metric_history("gpu", key, since)
        instances: dict[str, list[dict]] = {}
        for key in self.db.metric_keys("instance", since):
            instances[key] = self.db.metric_history("instance", key, since)
        return {"since": since, "host": host, "gpus": gpus, "instances": instances}

    # ------------------------------------------------------------------
    # Expiry
    # ------------------------------------------------------------------
    def _maybe_auto_stop(self, instances: list[dict]) -> None:
        if not self.settings.auto_stop_expired:
            return
        now = time.time()
        # Minute-precision expiry: re-check frequently enough to stop within
        # the same minute, without hammering the Docker API every sample.
        if now - self._last_expiry < 30:
            return
        self._last_expiry = now
        for instance in instances:
            if instance.get("status") != "running":
                continue
            if not is_expired(instance.get("expires_at")):
                continue
            try:
                self.docker.stop_instance(instance)
                self.db.update_instance(instance["id"], status="stopped", status_message="已到期自动停止")
                self.db.add_event(
                    "到期自动停止",
                    instance["name"],
                    instance_id=instance["id"],
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("auto stop failed for %s: %s", instance["id"], exc)

    # ------------------------------------------------------------------
    # Helpers used by API
    # ------------------------------------------------------------------
    def disk_usage(self, instance: dict, fresh: bool = False) -> dict:
        if not fresh:
            cached = self._disk_usage.get(instance["id"])
            if cached:
                return cached
        usage = self.quota.usage(
            int(instance["project_id"]),
            Path(instance["workspace_path"]),
            int(instance["disk_gb"]),
            max_age=0 if fresh else 30.0,
        )
        self._disk_usage[instance["id"]] = usage
        return usage

    def host_summary(self) -> dict:
        overview = self.overview()
        host = overview.get("host") or {}
        return {
            "cpu_percent": host.get("cpu_percent", 0),
            "mem_percent": host.get("mem_percent", 0),
            "uptime": host.get("uptime", 0),
            "disks": host.get("disks", []),
        }
