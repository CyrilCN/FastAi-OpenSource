from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
RANGE_DAYS = {"24h": 1, "1d": 1, "3d": 3, "7d": 7}
RANGE_DEFAULT = "24h"
DAY_SECONDS = 86400.0


def normalize_range(value: str | None) -> str:
    raw = (value or RANGE_DEFAULT).strip().lower()
    if raw not in RANGE_DAYS:
        return RANGE_DEFAULT
    return "24h" if raw == "1d" else raw


def parse_local_datetime(value: str | None) -> int | None:
    """Parse YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS] in Asia/Shanghai."""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:
            parsed = datetime.fromisoformat(text).replace(tzinfo=TZ)
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=TZ)
            else:
                parsed = parsed.astimezone(TZ)
        return int(parsed.timestamp())
    except ValueError as exc:
        raise ValueError("时间格式应为 YYYY-MM-DDTHH:MM") from exc


def _pct(numerator: float, denominator: float) -> float:
    """Average utilization: inputs are percent-seconds / seconds."""
    if denominator <= 0:
        return 0.0
    return round(max(0.0, min(100.0, numerator / denominator)), 2)


def _ratio_pct(numerator: float, denominator: float) -> float:
    if denominator <= 0:
        return 0.0
    return round(max(0.0, numerator / denominator * 100.0), 2)


def _date_str(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), TZ).date().isoformat()


def _empty_acc() -> dict[str, Any]:
    return {
        "running_seconds": 0.0,
        "instance_running_seconds": defaultdict(float),
        "gpu_seconds": 0.0,
        "assigned_running_seconds": 0.0,
        "assigned_util_integral": 0.0,
        "busy_gpu_seconds": 0.0,
        "overall_sample_seconds": 0.0,
        "overall_util_integral": 0.0,
        "overall_busy_seconds": 0.0,
    }


def build_usage_report(
    db,
    range_key: str = RANGE_DEFAULT,
    *,
    gpu_indices: list[int] | None = None,
    now: float | None = None,
    start_ts: int | None = None,
    end_ts: int | None = None,
) -> dict:
    """Build per-date / per-instance / per-GPU usage statistics.

    Data is recorded in hourly buckets, then aggregated into:
    - hourly buckets for the rolling 24h range / short custom ranges
    - daily buckets for 3d / 7d ranges / longer custom ranges
    - daily per-instance records with per-GPU breakdown
    """
    custom = start_ts is not None and end_ts is not None
    if custom:
        start_value = int(start_ts)
        end_value = int(end_ts)
        if end_value <= start_value:
            raise ValueError("结束时间必须晚于开始时间")
        if end_value - start_value > 366 * 86400:
            raise ValueError("自定义时间段最长支持 366 天")
        normalized = "custom"
        now_ts = float(end_value)
        range_seconds = float(end_value - start_value)
        mode_hourly = range_seconds <= 48 * 3600
        buckets: list[tuple[Any, str, str, int | None]] = []
        if mode_hourly:
            first_bucket = start_value - (start_value % 3600)
            last_bucket = (end_value - 1) - ((end_value - 1) % 3600)
            since_ts = first_bucket
            query_until = last_bucket
            for bucket in range(first_bucket, last_bucket + 1, 3600):
                local = datetime.fromtimestamp(bucket, TZ)
                buckets.append(
                    (bucket, local.strftime("%H:00"), local.date().isoformat(), local.hour)
                )
        else:
            start_date = datetime.fromtimestamp(start_value, TZ).date()
            end_date = datetime.fromtimestamp(end_value - 1, TZ).date()
            start_dt = datetime.combine(start_date, dt_time.min, tzinfo=TZ)
            since_ts = int(start_dt.timestamp())
            query_until = end_value
            day = start_date
            while day <= end_date:
                key = day.isoformat()
                buckets.append((key, key, key, None))
                day += timedelta(days=1)
        bucket_keys = {item[0] for item in buckets}
        date_keys = sorted({item[2] for item in buckets})
    else:
        normalized = normalize_range(range_key)
        days = RANGE_DAYS[normalized]
        now_ts = float(now if now is not None else time.time())
        start_value = None
        end_value = None
        if days == 1:
            last_bucket = int(now_ts // 3600 * 3600)
            first_bucket = last_bucket - 23 * 3600
            since_ts = first_bucket
            query_until = int(now_ts)
            buckets = []
            for index in range(24):
                bucket = first_bucket + index * 3600
                local = datetime.fromtimestamp(bucket, TZ)
                buckets.append(
                    (bucket, local.strftime("%H:00"), local.date().isoformat(), local.hour)
                )
            bucket_keys = {item[0] for item in buckets}
            date_keys = sorted({item[2] for item in buckets})
            mode_hourly = True
            range_seconds = 24 * 3600.0
        else:
            today = datetime.fromtimestamp(now_ts, TZ).date()
            start_date = today - timedelta(days=days - 1)
            start_dt = datetime.combine(start_date, dt_time.min, tzinfo=TZ)
            since_ts = int(start_dt.timestamp())
            query_until = int(now_ts)
            buckets = []
            for index in range(days):
                day = start_date + timedelta(days=index)
                key = day.isoformat()
                buckets.append((key, key, key, None))
            bucket_keys = {item[0] for item in buckets}
            date_keys = [item[2] for item in buckets]
            mode_hourly = False
            range_seconds = float(days * DAY_SECONDS)

    rows = db.usage_hourly_rows(int(since_ts), int(query_until))

    bucket_acc: dict[Any, dict[str, Any]] = {
        item[0]: _empty_acc() for item in buckets
    }
    date_acc: dict[str, dict[str, Any]] = {
        day: {
            **_empty_acc(),
            "active_instances": set(),
        }
        for day in date_keys
    }
    inst_names: dict[str, dict[str, str]] = {}
    inst_day: dict[tuple[str, str], dict[str, Any]] = {}
    gpu_day: dict[tuple[str, str], dict[int, dict[str, float]]] = defaultdict(dict)
    assigned_gpu: dict[int, dict[str, Any]] = defaultdict(
        lambda: {
            "running_seconds": 0.0,
            "util_integral": 0.0,
            "busy_seconds": 0.0,
            "instances": set(),
        }
    )
    overall_gpu: dict[int, dict[str, float]] = defaultdict(
        lambda: {
            "sample_seconds": 0.0,
            "util_integral": 0.0,
            "busy_seconds": 0.0,
            "max_util": 0.0,
        }
    )

    def bucket_key_for(bucket_ts: int) -> Any:
        return bucket_ts if mode_hourly else _date_str(bucket_ts)

    # Instance hourly rows
    for row in rows.get("instances", []):
        bucket_ts = int(row["bucket_ts"])
        key = bucket_key_for(bucket_ts)
        if key not in bucket_acc:
            continue
        day = _date_str(bucket_ts)
        instance_id = str(row["instance_id"])
        running = float(row.get("running_seconds") or 0)
        gpu_seconds = float(row.get("gpu_seconds") or 0)
        name = str(row.get("instance_name") or "")
        customer = str(row.get("customer_name") or "")
        inst_names[instance_id] = {
            "name": name,
            "customer_name": customer,
        }
        rec = bucket_acc[key]
        rec["running_seconds"] += running
        rec["gpu_seconds"] += gpu_seconds
        rec["instance_running_seconds"][instance_id] += running
        if day in date_acc:
            drec = date_acc[day]
            drec["running_seconds"] += running
            drec["gpu_seconds"] += gpu_seconds
            if running > 0:
                drec["active_instances"].add(instance_id)
        entry = inst_day.setdefault(
            (day, instance_id),
            {
                "running_seconds": 0.0,
                "gpu_seconds": 0.0,
                "gpu_ids": set(),
                "instance_name": name,
                "customer_name": customer,
            },
        )
        entry["running_seconds"] += running
        entry["gpu_seconds"] += gpu_seconds
        if name:
            entry["instance_name"] = name
        if customer:
            entry["customer_name"] = customer
        try:
            stored_ids = json.loads(row.get("gpu_ids") or "[]")
        except (TypeError, ValueError):
            stored_ids = []
        for gpu_id in stored_ids:
            try:
                entry["gpu_ids"].add(int(gpu_id))
            except (TypeError, ValueError):
                pass

    # Per-instance per-GPU hourly rows
    for row in rows.get("gpus", []):
        bucket_ts = int(row["bucket_ts"])
        key = bucket_key_for(bucket_ts)
        if key not in bucket_acc:
            continue
        day = _date_str(bucket_ts)
        instance_id = str(row["instance_id"])
        gpu_index = int(row["gpu_index"])
        running = float(row.get("running_seconds") or 0)
        util_integral = float(row.get("util_integral") or 0)
        busy = float(row.get("busy_seconds") or 0)
        name = str(row.get("instance_name") or "")
        customer = str(row.get("customer_name") or "")
        if instance_id not in inst_names:
            inst_names[instance_id] = {"name": name, "customer_name": customer}
        rec = bucket_acc[key]
        rec["assigned_running_seconds"] += running
        rec["assigned_util_integral"] += util_integral
        rec["busy_gpu_seconds"] += busy
        if day in date_acc:
            drec = date_acc[day]
            drec["assigned_running_seconds"] += running
            drec["assigned_util_integral"] += util_integral
            drec["busy_gpu_seconds"] += busy
        entry = inst_day.setdefault(
            (day, instance_id),
            {
                "running_seconds": 0.0,
                "gpu_seconds": 0.0,
                "gpu_ids": set(),
                "instance_name": name,
                "customer_name": customer,
            },
        )
        entry["gpu_ids"].add(gpu_index)
        if name:
            entry["instance_name"] = name
        if customer:
            entry["customer_name"] = customer
        gmap = gpu_day[(day, instance_id)]
        grec = gmap.setdefault(
            gpu_index,
            {
                "running_seconds": 0.0,
                "util_integral": 0.0,
                "busy_seconds": 0.0,
            },
        )
        grec["running_seconds"] += running
        grec["util_integral"] += util_integral
        grec["busy_seconds"] += busy
        ag = assigned_gpu[gpu_index]
        ag["running_seconds"] += running
        ag["util_integral"] += util_integral
        ag["busy_seconds"] += busy
        if name:
            ag["instances"].add(name)

    # Node-wide GPU hourly rows
    for row in rows.get("gpu_overall", []):
        bucket_ts = int(row["bucket_ts"])
        key = bucket_key_for(bucket_ts)
        if key not in bucket_acc:
            continue
        day = _date_str(bucket_ts)
        gpu_index = int(row["gpu_index"])
        sample_seconds = float(row.get("sample_seconds") or 0)
        util_integral = float(row.get("util_integral") or 0)
        busy = float(row.get("busy_seconds") or 0)
        max_util = float(row.get("max_util") or 0)
        rec = bucket_acc[key]
        rec["overall_sample_seconds"] += sample_seconds
        rec["overall_util_integral"] += util_integral
        rec["overall_busy_seconds"] += busy
        if day in date_acc:
            drec = date_acc[day]
            drec["overall_sample_seconds"] += sample_seconds
            drec["overall_util_integral"] += util_integral
            drec["overall_busy_seconds"] += busy
        og = overall_gpu[gpu_index]
        og["sample_seconds"] += sample_seconds
        og["util_integral"] += util_integral
        og["busy_seconds"] += busy
        og["max_util"] = max(og["max_util"], max_util)

    # Final GPU list (include all current physical GPUs, even if idle)
    indices: set[int] = set(int(item) for item in (gpu_indices or []))
    indices.update(assigned_gpu.keys())
    indices.update(overall_gpu.keys())
    gpus: list[dict[str, Any]] = []
    for gpu_index in sorted(indices):
        og = overall_gpu.get(gpu_index, {})
        ag = assigned_gpu.get(gpu_index, {})
        sample_seconds = float(og.get("sample_seconds") or 0)
        util_integral = float(og.get("util_integral") or 0)
        busy_seconds = float(og.get("busy_seconds") or 0)
        assigned_running = float(ag.get("running_seconds") or 0)
        assigned_util = float(ag.get("util_integral") or 0)
        assigned_busy = float(ag.get("busy_seconds") or 0)
        gpus.append(
            {
                "gpu_index": gpu_index,
                "label": f"GPU{gpu_index}",
                "sample_seconds": round(sample_seconds, 2),
                "avg_util_pct": _pct(util_integral, sample_seconds),
                "max_util_pct": round(float(og.get("max_util") or 0), 2),
                "busy_gpu_hours": round(busy_seconds / 3600.0, 4),
                "occupied_gpu_hours": round(busy_seconds / 3600.0, 4),
                "assigned_running_seconds": round(assigned_running, 2),
                "assigned_gpu_hours": round(assigned_running / 3600.0, 4),
                "assigned_avg_util_pct": _pct(assigned_util, assigned_running),
                "assigned_busy_gpu_hours": round(assigned_busy / 3600.0, 4),
                "assigned_instances": sorted(ag.get("instances") or []),
            }
        )
    gpu_count = len(gpus)

    # Series by hour (24h) or by date (3d/7d)
    series: list[dict[str, Any]] = []
    for key, label, day, hour in buckets:
        rec = bucket_acc[key]
        instance_gpu_seconds: dict[str, dict[str, Any]] = {}
        for instance_id, seconds in rec["instance_running_seconds"].items():
            meta = inst_names.get(instance_id, {})
            instance_gpu_seconds[instance_id] = {
                "name": meta.get("name", ""),
                "customer_name": meta.get("customer_name", ""),
                "running_seconds": round(float(seconds), 2),
                "gpu_seconds": 0.0,
            }
        # Fill GPU-seconds per instance from persisted hourly rows for this bucket
        for row in rows.get("instances", []):
            bucket_ts = int(row["bucket_ts"])
            if bucket_key_for(bucket_ts) != key:
                continue
            instance_id = str(row["instance_id"])
            meta = inst_names.get(instance_id, {})
            item = instance_gpu_seconds.setdefault(
                instance_id,
                {
                    "name": meta.get("name", ""),
                    "customer_name": meta.get("customer_name", ""),
                    "running_seconds": 0.0,
                    "gpu_seconds": 0.0,
                },
            )
            item["gpu_seconds"] += float(row.get("gpu_seconds") or 0)
        for item in instance_gpu_seconds.values():
            item["running_seconds"] = round(float(item["running_seconds"]), 2)
            item["gpu_seconds"] = round(float(item["gpu_seconds"]), 2)
            item["gpu_hours"] = round(float(item["gpu_seconds"]) / 3600.0, 4)
        assigned_running = rec["assigned_running_seconds"]
        series.append(
            {
                "bucket": key,
                "label": label,
                "date": day,
                "hour": hour,
                "running_seconds": round(rec["running_seconds"], 2),
                "running_hours": round(rec["running_seconds"] / 3600.0, 4),
                "gpu_seconds": round(rec["gpu_seconds"], 2),
                "gpu_hours": round(rec["gpu_seconds"] / 3600.0, 4),
                "assigned_running_seconds": round(assigned_running, 2),
                "assigned_util_integral": round(rec["assigned_util_integral"], 4),
                "busy_gpu_seconds": round(rec["busy_gpu_seconds"], 2),
                "busy_gpu_hours": round(rec["busy_gpu_seconds"] / 3600.0, 4),
                "occupied_gpu_seconds": round(rec["overall_busy_seconds"], 2),
                "occupied_gpu_hours": round(rec["overall_busy_seconds"] / 3600.0, 4),
                "avg_gpu_util_pct": _pct(
                    rec["assigned_util_integral"], assigned_running
                ),
                "overall_sample_seconds": round(rec["overall_sample_seconds"], 2),
                "overall_util_integral": round(rec["overall_util_integral"], 4),
                "overall_gpu_util_pct": _pct(
                    rec["overall_util_integral"], rec["overall_sample_seconds"]
                ),
                "instances": instance_gpu_seconds,
            }
        )

    # Daily aggregates
    daily: list[dict[str, Any]] = []
    for day in sorted(date_acc.keys()):
        drec = date_acc[day]
        assigned_running = drec["assigned_running_seconds"]
        busy_seconds = drec["busy_gpu_seconds"]
        daily.append(
            {
                "date": day,
                "day_seconds": DAY_SECONDS,
                "running_seconds": round(drec["running_seconds"], 2),
                "running_hours": round(drec["running_seconds"] / 3600.0, 4),
                "gpu_seconds": round(drec["gpu_seconds"], 2),
                "gpu_hours": round(drec["gpu_seconds"] / 3600.0, 4),
                "busy_gpu_seconds": round(busy_seconds, 2),
                "busy_gpu_hours": round(busy_seconds / 3600.0, 4),
                "occupied_gpu_seconds": round(drec["overall_busy_seconds"], 2),
                "occupied_gpu_hours": round(drec["overall_busy_seconds"] / 3600.0, 4),
                "assigned_running_seconds": round(assigned_running, 2),
                "assigned_util_integral": round(drec["assigned_util_integral"], 4),
                "avg_gpu_util_pct": _pct(
                    drec["assigned_util_integral"], assigned_running
                ),
                "overall_sample_seconds": round(drec["overall_sample_seconds"], 2),
                "overall_util_integral": round(drec["overall_util_integral"], 4),
                "overall_gpu_util_pct": _pct(
                    drec["overall_util_integral"], drec["overall_sample_seconds"]
                ),
                "occupied_capacity_pct": _ratio_pct(
                    drec["overall_busy_seconds"], DAY_SECONDS * gpu_count
                )
                if gpu_count
                else 0.0,
                "active_instances": len(drec["active_instances"]),
                "gpu_count": gpu_count,
            }
        )

    # Daily per-instance records with per-GPU breakdown
    records: list[dict[str, Any]] = []
    for (day, instance_id), entry in inst_day.items():
        if entry["running_seconds"] <= 0 and entry["gpu_seconds"] <= 0:
            continue
        gmap = gpu_day.get((day, instance_id), {})
        gpu_ids = sorted(set(entry["gpu_ids"]) | set(gmap.keys()))
        gpu_items: list[dict[str, Any]] = []
        assigned_running = 0.0
        assigned_util = 0.0
        busy_seconds = 0.0
        for gpu_index in gpu_ids:
            g = gmap.get(gpu_index, {})
            running = float(g.get("running_seconds") or 0)
            util = float(g.get("util_integral") or 0)
            busy = float(g.get("busy_seconds") or 0)
            assigned_running += running
            assigned_util += util
            busy_seconds += busy
            gpu_items.append(
                {
                    "gpu_index": gpu_index,
                    "running_seconds": round(running, 2),
                    "running_hours": round(running / 3600.0, 4),
                    "gpu_hours": round(running / 3600.0, 4),
                    "avg_util_pct": _pct(util, running),
                    "busy_gpu_hours": round(busy / 3600.0, 4),
                }
            )
        running_seconds = float(entry["running_seconds"])
        gpu_seconds = float(entry["gpu_seconds"]) if entry["gpu_seconds"] > 0 else assigned_running
        gpu_count_instance = len(gpu_ids)
        records.append(
            {
                "date": day,
                "instance_id": instance_id,
                "instance_name": entry.get("instance_name") or instance_id,
                "customer_name": entry.get("customer_name") or "",
                "gpu_ids": gpu_ids,
                "gpu_count": gpu_count_instance,
                "running_seconds": round(running_seconds, 2),
                "running_hours": round(running_seconds / 3600.0, 4),
                "day_seconds": DAY_SECONDS,
                "runtime_share_pct": _ratio_pct(running_seconds, DAY_SECONDS),
                "gpu_seconds": round(gpu_seconds, 2),
                "gpu_hours": round(gpu_seconds / 3600.0, 4),
                "busy_gpu_seconds": round(busy_seconds, 2),
                "busy_gpu_hours": round(busy_seconds / 3600.0, 4),
                "avg_gpu_util_pct": _pct(assigned_util, assigned_running),
                "occupied_share_pct": _ratio_pct(
                    busy_seconds, DAY_SECONDS * gpu_count_instance
                )
                if gpu_count_instance
                else 0.0,
                "gpus": gpu_items,
            }
        )
    records.sort(key=lambda item: (item["date"], item["instance_name"]), reverse=True)

    # Range summary
    total_running_seconds = sum(
        float(item.get("running_seconds") or 0) for item in rows.get("instances", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_gpu_seconds = sum(
        float(item.get("gpu_seconds") or 0) for item in rows.get("instances", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_assigned_running = sum(
        float(item.get("running_seconds") or 0) for item in rows.get("gpus", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_assigned_util = sum(
        float(item.get("util_integral") or 0) for item in rows.get("gpus", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_busy_seconds = sum(
        float(item.get("busy_seconds") or 0) for item in rows.get("gpus", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_overall_sample = sum(
        float(item.get("sample_seconds") or 0)
        for item in rows.get("gpu_overall", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_overall_util = sum(
        float(item.get("util_integral") or 0)
        for item in rows.get("gpu_overall", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    total_overall_busy = sum(
        float(item.get("busy_seconds") or 0)
        for item in rows.get("gpu_overall", [])
        if bucket_key_for(int(item["bucket_ts"])) in bucket_keys
    )
    active_instance_ids = {item["instance_id"] for item in records}
    summary = {
        "gpu_count": gpu_count,
        "running_seconds": round(total_running_seconds, 2),
        "running_hours": round(total_running_seconds / 3600.0, 4),
        "gpu_seconds": round(total_gpu_seconds, 2),
        "gpu_hours": round(total_gpu_seconds / 3600.0, 4),
        "assigned_running_seconds": round(total_assigned_running, 2),
        "assigned_util_integral": round(total_assigned_util, 4),
        "busy_gpu_seconds": round(total_busy_seconds, 2),
        "busy_gpu_hours": round(total_busy_seconds / 3600.0, 4),
        "occupied_gpu_seconds": round(total_overall_busy, 2),
        "occupied_gpu_hours": round(total_overall_busy / 3600.0, 4),
        "overall_sample_seconds": round(total_overall_sample, 2),
        "overall_util_integral": round(total_overall_util, 4),
        "avg_gpu_util_pct": _pct(total_assigned_util, total_assigned_running),
        "overall_gpu_util_pct": _pct(total_overall_util, total_overall_sample),
        "occupied_capacity_pct": _ratio_pct(
            total_overall_busy, range_seconds * gpu_count
        )
        if gpu_count
        else 0.0,
        "active_instances": len(active_instance_ids),
        "records_count": len(records),
        "range_seconds": round(range_seconds, 2),
        "range_hours": round(range_seconds / 3600.0, 2),
    }
    return {
        "ok": True,
        "range": normalized,
        "custom": custom,
        "range_hours": round(range_seconds / 3600.0, 2),
        "timezone": "Asia/Shanghai",
        "start_ts": int(start_value if custom else since_ts),
        "end_ts": int(end_value if custom else now_ts),
        "start_date": buckets[0][2] if buckets else None,
        "end_date": buckets[-1][2] if buckets else None,
        "series_granularity": "hour" if mode_hourly else "day",
        "summary": summary,
        "series": series,
        "daily": daily,
        "gpus": gpus,
        "records": records,
        "generated_at": datetime.fromtimestamp(now_ts, TZ).isoformat(timespec="seconds"),
    }
