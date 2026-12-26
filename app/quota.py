from __future__ import annotations

import json
import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .config import Settings
from .utils import gb_to_bytes, run_cmd

log = logging.getLogger("fastai.quota")


class QuotaManager:
    """XFS project quota with a graceful soft-limit fallback."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.RLock()
        self._mode = "soft"
        self._last_error = ""
        self._usage_cache: dict[str, tuple[float, dict]] = {}
        self._detect()

    def _detect(self) -> None:
        configured = (self.settings.quota_mode or "auto").lower()
        if configured == "soft":
            self._mode = "soft"
            return
        helper = Path(self.settings.quota_helper)
        if not helper.exists():
            self._mode = "soft"
            self._last_error = f"配额助手不存在: {helper}"
            return
        try:
            proc = run_cmd(["sudo", "-n", str(helper), "ping"], timeout=5)
            if proc.returncode == 0:
                self._mode = "xfs"
                self._last_error = ""
            else:
                self._mode = "soft"
                self._last_error = (proc.stderr or proc.stdout or "sudo 无权限").strip()
        except Exception as exc:  # noqa: BLE001
            self._mode = "soft"
            self._last_error = str(exc)
        if self._mode == "soft":
            log.warning("XFS quota unavailable, using soft limits: %s", self._last_error)

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def last_error(self) -> str:
        return self._last_error

    def status(self) -> dict:
        return {
            "mode": self._mode,
            "hard": self._mode == "xfs",
            "helper": self.settings.quota_helper,
            "mount": self.settings.quota_mount,
            "error": self._last_error,
        }

    def _helper(self, *args: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
        return run_cmd(
            ["sudo", "-n", self.settings.quota_helper, *args],
            timeout=timeout,
        )

    def set_limit(self, project_id: int, path: Path, size_gb: int) -> dict:
        path.mkdir(parents=True, exist_ok=True)
        if self._mode != "xfs":
            return {
                "ok": False,
                "hard": False,
                "message": self._last_error or "软配额模式",
            }
        with self._lock:
            try:
                proc = self._helper(
                    "set", str(project_id), str(path), str(int(size_gb))
                )
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                return {"ok": False, "hard": False, "message": str(exc)}
            if proc.returncode != 0:
                self._last_error = (proc.stderr or proc.stdout or "").strip()
                log.warning("quota set failed: %s", self._last_error)
                return {"ok": False, "hard": False, "message": self._last_error}
            self._usage_cache.pop(str(path), None)
            return {"ok": True, "hard": True, "message": ""}

    def clear(self, project_id: int, path: Path) -> None:
        if self._mode == "xfs":
            with self._lock:
                try:
                    proc = self._helper(
                        "clear", str(project_id), str(path), timeout=1800
                    )
                    if proc.returncode != 0:
                        log.warning(
                            "quota clear failed: %s",
                            (proc.stderr or proc.stdout or "").strip(),
                        )
                except Exception as exc:  # noqa: BLE001
                    log.warning("quota clear failed: %s", exc)
        self._usage_cache.pop(str(path), None)
        if path.exists() or path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)

    def remove(self, path: Path) -> bool:
        """Remove a workspace directory even when it contains root-owned files."""
        path = Path(path)
        if self._mode == "xfs":
            with self._lock:
                try:
                    proc = self._helper("remove", str(path), timeout=1800)
                    if proc.returncode != 0:
                        log.warning(
                            "workspace remove helper failed: %s",
                            (proc.stderr or proc.stdout or "").strip(),
                        )
                except Exception as exc:  # noqa: BLE001
                    log.warning("workspace remove helper failed: %s", exc)
        self._usage_cache.pop(str(path), None)
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.exists():
                shutil.rmtree(path, ignore_errors=True)
        except OSError as exc:
            log.warning("fallback workspace remove failed: %s", exc)
        return not path.exists() and not path.is_symlink()

    def usage(self, project_id: int, path: Path, limit_gb: int, max_age: float = 30.0) -> dict:
        key = str(path)
        now = time.time()
        with self._lock:
            cached = self._usage_cache.get(key)
            if cached and now - cached[0] < max_age:
                return cached[1]

        used = 0
        source = "du"
        limit_bytes = gb_to_bytes(limit_gb)
        if self._mode == "xfs":
            try:
                proc = self._helper(
                    "usage", str(project_id), str(path), str(int(limit_gb)), timeout=10
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    payload = json.loads(proc.stdout.strip().splitlines()[-1])
                    used = int(payload.get("used_bytes", 0))
                    limit_bytes = int(payload.get("limit_bytes", limit_bytes))
                    source = "xfs"
            except Exception as exc:  # noqa: BLE001
                log.debug("quota usage failed: %s", exc)

        if source != "xfs":
            if path.exists():
                try:
                    proc = run_cmd(["du", "-sb", str(path)], timeout=25)
                    if proc.returncode == 0 and proc.stdout.strip():
                        used = int(proc.stdout.split()[0])
                except Exception as exc:  # noqa: BLE001
                    log.debug("du failed: %s", exc)

        result = {
            "used_bytes": used,
            "limit_bytes": limit_bytes,
            "used_pct": (used / limit_bytes * 100.0) if limit_bytes else 0.0,
            "source": source,
            "hard": source == "xfs",
        }
        with self._lock:
            self._usage_cache[key] = (now, result)
        return result

    def backup_workspace(
        self, project_id: int, path: Path, backup_dir: str, backup_name: str
    ) -> dict:
        if self._mode != "xfs":
            return {
                "ok": False,
                "message": self._last_error or "配额助手不可用，无法移动工作区",
            }
        with self._lock:
            try:
                proc = self._helper(
                    "backup",
                    str(int(project_id or 0)),
                    str(path),
                    str(backup_dir),
                    backup_name,
                    timeout=14400,
                )
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": str(exc)}
            if proc.returncode != 0:
                message = (proc.stderr or proc.stdout or "备份移动失败").strip()
                return {"ok": False, "message": message}
            self._usage_cache.pop(str(path), None)
            return {"ok": True, "message": ""}

    def restore_workspace(
        self, backup_dir: str, backup_name: str, target_path: Path
    ) -> dict:
        if self._mode != "xfs":
            return {
                "ok": False,
                "message": self._last_error or "配额助手不可用，无法恢复工作区",
            }
        try:
            proc = self._helper(
                "restore",
                str(backup_dir),
                backup_name,
                str(target_path),
                timeout=14400,
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        if proc.returncode != 0:
            return {
                "ok": False,
                "message": (proc.stderr or proc.stdout or "恢复工作区失败").strip(),
            }
        self._usage_cache.pop(str(target_path), None)
        return {"ok": True, "message": ""}

    def remove_backup(self, backup_dir: str, backup_name: str) -> dict:
        if self._mode != "xfs":
            return {
                "ok": False,
                "message": self._last_error or "配额助手不可用，无法清理备份",
            }
        try:
            proc = self._helper(
                "remove-backup",
                str(backup_dir),
                backup_name,
                timeout=14400,
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        if proc.returncode != 0:
            return {
                "ok": False,
                "message": (proc.stderr or proc.stdout or "清理备份失败").strip(),
            }
        return {"ok": True, "message": ""}

    def invalidate(self, path: Path) -> None:
        with self._lock:
            self._usage_cache.pop(str(path), None)
