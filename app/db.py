from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS instances (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    id              TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL,
    container_id    TEXT,
    container_name  TEXT NOT NULL,
    customer_name   TEXT NOT NULL,
    customer_contact TEXT NOT NULL DEFAULT '',
    image           TEXT NOT NULL,
    gpu_ids         TEXT NOT NULL DEFAULT '[]',
    cpu_cores       REAL NOT NULL,
    cpu_threads     REAL,
    memory_gb       INTEGER NOT NULL,
    disk_gb         INTEGER NOT NULL,
    shm_gb          INTEGER NOT NULL,
    extra_env       TEXT,
    command         TEXT,
    entrypoint      TEXT,
    ssh_port        INTEGER NOT NULL,
    jupyter_port    INTEGER NOT NULL,
    workspace_path  TEXT NOT NULL,
    secrets_path    TEXT NOT NULL,
    notes           TEXT NOT NULL DEFAULT '',
    price_monthly   REAL,
    expires_at      TEXT,
    status          TEXT NOT NULL DEFAULT 'creating',
    status_message  TEXT NOT NULL DEFAULT '',
    project_id      INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    deleted_at      TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_instances_name_active
    ON instances(name) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_instances_active
    ON instances(deleted_at, created_at DESC);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id TEXT,
    action      TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at DESC);

CREATE TABLE IF NOT EXISTS metrics (
    ts    INTEGER NOT NULL,
    scope TEXT NOT NULL,
    key   TEXT NOT NULL,
    data  TEXT NOT NULL,
    PRIMARY KEY (ts, scope, key)
);
CREATE INDEX IF NOT EXISTS idx_metrics_lookup ON metrics(scope, key, ts);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_instance_hourly (
    bucket_ts        INTEGER NOT NULL,
    instance_id      TEXT NOT NULL,
    instance_name    TEXT NOT NULL DEFAULT '',
    customer_name    TEXT NOT NULL DEFAULT '',
    gpu_ids          TEXT NOT NULL DEFAULT '[]',
    running_seconds  REAL NOT NULL DEFAULT 0,
    gpu_seconds      REAL NOT NULL DEFAULT 0,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (bucket_ts, instance_id)
);
CREATE INDEX IF NOT EXISTS idx_usage_instance_hourly_bucket
    ON usage_instance_hourly(bucket_ts);

CREATE TABLE IF NOT EXISTS usage_gpu_hourly (
    bucket_ts        INTEGER NOT NULL,
    instance_id      TEXT NOT NULL,
    gpu_index        INTEGER NOT NULL,
    instance_name    TEXT NOT NULL DEFAULT '',
    customer_name    TEXT NOT NULL DEFAULT '',
    running_seconds  REAL NOT NULL DEFAULT 0,
    util_integral    REAL NOT NULL DEFAULT 0,
    busy_seconds     REAL NOT NULL DEFAULT 0,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (bucket_ts, instance_id, gpu_index)
);
CREATE INDEX IF NOT EXISTS idx_usage_gpu_hourly_bucket
    ON usage_gpu_hourly(bucket_ts);

CREATE TABLE IF NOT EXISTS usage_gpu_overall_hourly (
    bucket_ts        INTEGER NOT NULL,
    gpu_index        INTEGER NOT NULL,
    sample_seconds   REAL NOT NULL DEFAULT 0,
    util_integral    REAL NOT NULL DEFAULT 0,
    busy_seconds     REAL NOT NULL DEFAULT 0,
    max_util         REAL NOT NULL DEFAULT 0,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (bucket_ts, gpu_index)
);
CREATE INDEX IF NOT EXISTS idx_usage_gpu_overall_bucket
    ON usage_gpu_overall_hourly(bucket_ts);

CREATE TABLE IF NOT EXISTS workspace_backups (
    id                    TEXT PRIMARY KEY,
    backup_dir            TEXT NOT NULL,
    backup_name           TEXT NOT NULL,
    backup_path           TEXT NOT NULL,
    original_path         TEXT NOT NULL,
    original_name         TEXT NOT NULL,
    instance_id           TEXT,
    project_id            INTEGER NOT NULL DEFAULT 0,
    disk_gb               INTEGER NOT NULL DEFAULT 0,
    size_bytes            INTEGER NOT NULL DEFAULT 0,
    status                TEXT NOT NULL DEFAULT 'stored',
    created_at            TEXT NOT NULL,
    restored_at           TEXT,
    restored_instance_id  TEXT,
    UNIQUE(backup_dir, backup_name)
);
CREATE INDEX IF NOT EXISTS idx_workspace_backups_status
    ON workspace_backups(status, created_at DESC);

CREATE TABLE IF NOT EXISTS idle_gpus (
    gpu_index    INTEGER PRIMARY KEY,
    enabled      INTEGER NOT NULL DEFAULT 0,
    image        TEXT NOT NULL DEFAULT '',
    command      TEXT NOT NULL DEFAULT '',
    env          TEXT NOT NULL DEFAULT '{}',
    container_id TEXT,
    status       TEXT NOT NULL DEFAULT 'disabled',
    last_error   TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_claims (
    workspace_path TEXT PRIMARY KEY,
    instance_id    TEXT NOT NULL,
    claimed_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workspace_claims_instance
    ON workspace_claims(instance_id);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._write_lock = threading.RLock()
        self.init()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
        finally:
            conn.close()

    def init(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock, self.connect() as conn:
            conn.executescript(SCHEMA)
            # Lightweight schema migration for existing databases. NULL means
            # "compatibility: cpu_cores was the logical CPU/thread count".
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(instances)")
            }
            for column, ddl in (
                ("cpu_threads", "REAL"),
                ("extra_env", "TEXT"),
                ("command", "TEXT"),
                ("entrypoint", "TEXT"),
            ):
                if column not in columns:
                    conn.execute(
                        f"ALTER TABLE instances ADD COLUMN {column} {ddl}"
                    )
            conn.commit()

    # ------------------------------------------------------------------
    # Low level helpers
    # ------------------------------------------------------------------
    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._write_lock, self.connect() as conn:
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return cur.lastrowid or 0

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._write_lock, self.connect() as conn:
            conn.executemany(sql, rows)
            conn.commit()

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def get_settings(self) -> dict[str, str]:
        return {row["key"]: row["value"] for row in self.all("SELECT key,value FROM settings")}

    # ------------------------------------------------------------------
    # Instances
    # ------------------------------------------------------------------
    @staticmethod
    def _instance(row: dict | None) -> dict | None:
        if not row:
            return None
        row = dict(row)
        row["gpu_ids"] = parse_json(row.get("gpu_ids"), [])
        row["extra_env"] = parse_json(row.get("extra_env"), {})
        row["command"] = parse_json(row.get("command"), None)
        row["entrypoint"] = parse_json(row.get("entrypoint"), None)
        if row.get("cpu_threads") is not None:
            row["cpu_threads"] = float(row["cpu_threads"])
        for key in ("cpu_cores", "memory_gb", "disk_gb", "shm_gb", "ssh_port", "jupyter_port"):
            if row.get(key) is not None:
                row[key] = float(row[key]) if key == "cpu_cores" else int(row[key])
        return row

    def list_instances(self, include_deleted: bool = False) -> list[dict]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        rows = self.all(f"SELECT * FROM instances {where} ORDER BY created_at DESC")
        return [self._instance(row) for row in rows]  # type: ignore[list-item]

    def get_instance(self, instance_id: str) -> dict | None:
        return self._instance(
            self.one(
                "SELECT * FROM instances WHERE id=? AND deleted_at IS NULL",
                (instance_id,),
            )
        )

    def get_instance_any(self, instance_id: str) -> dict | None:
        return self._instance(self.one("SELECT * FROM instances WHERE id=?", (instance_id,)))

    def insert_instance(self, data: dict) -> dict:
        now = utcnow()
        payload = dict(data)
        payload.setdefault("created_at", now)
        payload.setdefault("updated_at", now)
        payload.setdefault("status", "creating")
        for key in ("gpu_ids", "extra_env", "command", "entrypoint"):
            value = payload.get(key)
            if isinstance(value, (list, dict)):
                payload[key] = json.dumps(value, ensure_ascii=False)
        columns = ", ".join(payload.keys())
        placeholders = ", ".join("?" for _ in payload)
        seq = self.execute(
            f"INSERT INTO instances({columns}) VALUES({placeholders})",
            payload.values(),
        )
        row = self.one("SELECT * FROM instances WHERE seq=?", (seq,))
        return self._instance(row)  # type: ignore[return-value]

    def update_instance(self, instance_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utcnow()
        if "gpu_ids" in fields and isinstance(fields["gpu_ids"], (list, tuple)):
            fields["gpu_ids"] = json.dumps(list(fields["gpu_ids"]))
        assignments = ", ".join(f"{key}=?" for key in fields)
        self.execute(
            f"UPDATE instances SET {assignments} WHERE id=?",
            (*fields.values(), instance_id),
        )

    def soft_delete_instance(self, instance_id: str) -> None:
        self.execute(
            "UPDATE instances SET deleted_at=?, updated_at=?, status='deleted' WHERE id=?",
            (utcnow(), utcnow(), instance_id),
        )

    def used_ports(self) -> set[int]:
        rows = self.all(
            "SELECT ssh_port, jupyter_port FROM instances WHERE deleted_at IS NULL"
        )
        ports: set[int] = set()
        for row in rows:
            for key in ("ssh_port", "jupyter_port"):
                if row.get(key):
                    ports.add(int(row[key]))
        return ports

    def active_instances(self) -> list[dict]:
        return self.list_instances(include_deleted=False)

    # ------------------------------------------------------------------
    # Reused / retained workspaces
    # ------------------------------------------------------------------
    def claim_workspace(self, workspace_path: str, instance_id: str) -> None:
        self.execute(
            "INSERT OR REPLACE INTO workspace_claims(workspace_path,instance_id,claimed_at) "
            "VALUES(?,?,?)",
            (workspace_path, instance_id, utcnow()),
        )

    def release_workspace_claim(self, workspace_path: str) -> None:
        self.execute(
            "DELETE FROM workspace_claims WHERE workspace_path=?", (workspace_path,)
        )

    def get_workspace_claim(self, workspace_path: str) -> dict | None:
        return self.one(
            "SELECT * FROM workspace_claims WHERE workspace_path=?", (workspace_path,)
        )

    def claimed_workspace_paths(self) -> set[str]:
        rows = self.all("SELECT workspace_path FROM workspace_claims")
        return {str(row["workspace_path"]) for row in rows}

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def add_event(
        self, action: str, detail: str = "", instance_id: str | None = None, ip: str = ""
    ) -> None:
        self.execute(
            "INSERT INTO events(instance_id,action,detail,ip,created_at) VALUES(?,?,?,?,?)",
            (instance_id, action, detail, ip, utcnow()),
        )

    def list_events(self, limit: int = 50) -> list[dict]:
        return self.all("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------
    def add_metric(self, ts: int, scope: str, key: str, data: dict) -> None:
        self.execute(
            "INSERT OR REPLACE INTO metrics(ts,scope,key,data) VALUES(?,?,?,?)",
            (ts, scope, key, json.dumps(data, separators=(",", ":"))),
        )

    def add_metrics(self, rows: Iterable[tuple[int, str, str, dict]]) -> None:
        self.executemany(
            "INSERT OR REPLACE INTO metrics(ts,scope,key,data) VALUES(?,?,?,?)",
            ((ts, scope, key, json.dumps(data, separators=(",", ":"))) for ts, scope, key, data in rows),
        )

    def prune_metrics(self, before_ts: int) -> None:
        self.execute("DELETE FROM metrics WHERE ts < ?", (before_ts,))

    def metric_history(self, scope: str, key: str, since_ts: int) -> list[dict]:
        rows = self.all(
            "SELECT ts,data FROM metrics WHERE scope=? AND key=? AND ts>=? ORDER BY ts",
            (scope, key, since_ts),
        )
        result = []
        for row in rows:
            payload = parse_json(row["data"], {})
            payload["ts"] = row["ts"]
            result.append(payload)
        return result

    def metric_keys(self, scope: str, since_ts: int) -> list[str]:
        rows = self.all(
            "SELECT DISTINCT key FROM metrics WHERE scope=? AND ts>=? ORDER BY key",
            (scope, since_ts),
        )
        return [row["key"] for row in rows]

    # ------------------------------------------------------------------
    # GPU / instance usage hourly rollups
    # ------------------------------------------------------------------
    def add_usage_accumulators(
        self,
        instance_rows: Iterable[tuple],
        gpu_rows: Iterable[tuple],
        gpu_all_rows: Iterable[tuple],
    ) -> None:
        inst = list(instance_rows)
        gpus = list(gpu_rows)
        overall = list(gpu_all_rows)
        if not inst and not gpus and not overall:
            return
        with self._write_lock, self.connect() as conn:
            if inst:
                conn.executemany(
                    """
                    INSERT INTO usage_instance_hourly(
                        bucket_ts, instance_id, instance_name, customer_name,
                        gpu_ids, running_seconds, gpu_seconds, updated_at
                    ) VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(bucket_ts, instance_id) DO UPDATE SET
                        instance_name=excluded.instance_name,
                        customer_name=excluded.customer_name,
                        gpu_ids=excluded.gpu_ids,
                        running_seconds=running_seconds + excluded.running_seconds,
                        gpu_seconds=gpu_seconds + excluded.gpu_seconds,
                        updated_at=excluded.updated_at
                    """,
                    inst,
                )
            if gpus:
                conn.executemany(
                    """
                    INSERT INTO usage_gpu_hourly(
                        bucket_ts, instance_id, gpu_index, instance_name,
                        customer_name, running_seconds, util_integral,
                        busy_seconds, updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(bucket_ts, instance_id, gpu_index) DO UPDATE SET
                        instance_name=excluded.instance_name,
                        customer_name=excluded.customer_name,
                        running_seconds=running_seconds + excluded.running_seconds,
                        util_integral=util_integral + excluded.util_integral,
                        busy_seconds=busy_seconds + excluded.busy_seconds,
                        updated_at=excluded.updated_at
                    """,
                    gpus,
                )
            if overall:
                conn.executemany(
                    """
                    INSERT INTO usage_gpu_overall_hourly(
                        bucket_ts, gpu_index, sample_seconds, util_integral,
                        busy_seconds, max_util, updated_at
                    ) VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(bucket_ts, gpu_index) DO UPDATE SET
                        sample_seconds=sample_seconds + excluded.sample_seconds,
                        util_integral=util_integral + excluded.util_integral,
                        busy_seconds=busy_seconds + excluded.busy_seconds,
                        max_util=MAX(max_util, excluded.max_util),
                        updated_at=excluded.updated_at
                    """,
                    overall,
                )
            conn.commit()

    def usage_hourly_rows(self, since_ts: int, until_ts: int) -> dict:
        return {
            "instances": self.all(
                "SELECT * FROM usage_instance_hourly "
                "WHERE bucket_ts>=? AND bucket_ts<=? ORDER BY bucket_ts, instance_id",
                (int(since_ts), int(until_ts)),
            ),
            "gpus": self.all(
                "SELECT * FROM usage_gpu_hourly "
                "WHERE bucket_ts>=? AND bucket_ts<=? ORDER BY bucket_ts, instance_id, gpu_index",
                (int(since_ts), int(until_ts)),
            ),
            "gpu_overall": self.all(
                "SELECT * FROM usage_gpu_overall_hourly "
                "WHERE bucket_ts>=? AND bucket_ts<=? ORDER BY bucket_ts, gpu_index",
                (int(since_ts), int(until_ts)),
            ),
        }

    def backfill_gpu_usage_from_metrics(self) -> int:
        """One-time backfill of node-wide GPU utilization from the 30s metrics
        table. Per-instance GPU usage starts recording from this release."""
        if self.one("SELECT 1 AS found FROM usage_gpu_overall_hourly LIMIT 1"):
            return 0
        rows = self.all(
            "SELECT ts, key, data FROM metrics WHERE scope='gpu' ORDER BY key, ts"
        )
        if not rows:
            return 0
        prev_ts: dict[int, int] = {}
        accum: dict[tuple[int, int], list[float]] = {}
        for row in rows:
            try:
                gpu_index = int(row["key"])
                ts = int(row["ts"])
            except (TypeError, ValueError):
                continue
            payload = parse_json(row.get("data"), {})
            previous = prev_ts.get(gpu_index)
            prev_ts[gpu_index] = ts
            if previous is None:
                continue
            dt = max(0.0, min(float(ts - previous), 60.0))
            if dt <= 0:
                continue
            util = float(payload.get("util") or 0)
            bucket = ts - (ts % 3600)
            rec = accum.setdefault((bucket, gpu_index), [0.0, 0.0, 0.0, 0.0])
            rec[0] += dt
            rec[1] += util * dt
            rec[2] += (util / 100.0) * dt
            rec[3] = max(rec[3], util)
        if not accum:
            return 0
        now = utcnow()
        payload_rows = [
            (bucket, gpu_index, rec[0], rec[1], rec[2], rec[3], now)
            for (bucket, gpu_index), rec in accum.items()
        ]
        with self._write_lock, self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO usage_gpu_overall_hourly(
                    bucket_ts, gpu_index, sample_seconds, util_integral,
                    busy_seconds, max_util, updated_at
                ) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(bucket_ts, gpu_index) DO UPDATE SET
                    sample_seconds=sample_seconds + excluded.sample_seconds,
                    util_integral=util_integral + excluded.util_integral,
                    busy_seconds=busy_seconds + excluded.busy_seconds,
                    max_util=MAX(max_util, excluded.max_util),
                    updated_at=excluded.updated_at
                """,
                payload_rows,
            )
            conn.commit()
        return len(payload_rows)

    # ------------------------------------------------------------------
    # Backed-up workspaces (moved off the workspace disks)
    # ------------------------------------------------------------------
    def insert_workspace_backup(self, data: dict) -> dict:
        payload = dict(data)
        payload.setdefault("status", "stored")
        payload.setdefault("created_at", utcnow())
        columns = ", ".join(payload.keys())
        placeholders = ", ".join("?" for _ in payload)
        self.execute(
            f"INSERT INTO workspace_backups({columns}) VALUES({placeholders})",
            list(payload.values()),
        )
        return self.get_workspace_backup(str(payload["id"]))  # type: ignore[return-value]

    def get_workspace_backup(self, backup_id: str) -> dict | None:
        return self.one("SELECT * FROM workspace_backups WHERE id=?", (backup_id,))

    def list_workspace_backups(
        self, backup_dir: str | None = None, status: str | None = "stored"
    ) -> list[dict]:
        clauses = []
        params: list = []
        if backup_dir is not None:
            clauses.append("backup_dir=?")
            params.append(backup_dir)
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return self.all(
            f"SELECT * FROM workspace_backups{where} ORDER BY created_at DESC, id DESC",
            params,
        )

    def update_workspace_backup(self, backup_id: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key}=?" for key in fields)
        self.execute(
            f"UPDATE workspace_backups SET {assignments} WHERE id=?",
            (*fields.values(), backup_id),
        )

    def delete_workspace_backup(self, backup_id: str) -> None:
        self.execute("DELETE FROM workspace_backups WHERE id=?", (backup_id,))

    def mark_workspace_backup_restored(
        self, backup_id: str, instance_id: str
    ) -> None:
        now = utcnow()
        self.execute(
            "UPDATE workspace_backups SET status='restored', restored_at=?, "
            "restored_instance_id=? WHERE id=?",
            (now, instance_id, backup_id),
        )

    # ------------------------------------------------------------------
    # Idle GPU workload (optional fallback workload, e.g. a batch job)
    # ------------------------------------------------------------------
    def ensure_idle_gpus(self, count: int) -> None:
        now = utcnow()
        with self._write_lock, self.connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO idle_gpus(gpu_index, updated_at) VALUES(?,?)",
                [(index, now) for index in range(max(0, count))],
            )
            conn.commit()

    @staticmethod
    def _idle_row(row: dict | None) -> dict | None:
        if not row:
            return None
        row = dict(row)
        row["enabled"] = bool(row.get("enabled"))
        row["env"] = parse_json(row.get("env"), {})
        return row

    def list_idle_gpus(self) -> list[dict]:
        rows = self.all("SELECT * FROM idle_gpus ORDER BY gpu_index")
        return [self._idle_row(row) for row in rows]  # type: ignore[list-item]

    def get_idle_gpu(self, gpu_index: int) -> dict | None:
        return self._idle_row(
            self.one("SELECT * FROM idle_gpus WHERE gpu_index=?", (gpu_index,))
        )

    def update_idle_gpu(self, gpu_index: int, **fields: Any) -> None:
        if not fields:
            return
        if "env" in fields and isinstance(fields["env"], dict):
            fields["env"] = json.dumps(fields["env"], ensure_ascii=False)
        if "enabled" in fields:
            fields["enabled"] = 1 if fields["enabled"] else 0
        fields["updated_at"] = utcnow()
        assignments = ", ".join(f"{key}=?" for key in fields)
        self.execute(
            f"UPDATE idle_gpus SET {assignments} WHERE gpu_index=?",
            (*fields.values(), gpu_index),
        )
