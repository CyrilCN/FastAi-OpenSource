from __future__ import annotations

import math
import re
import secrets
import socket
import subprocess
import unicodedata
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Sequence

GIB = 1024**3
MIB = 1024**2


def short_id(length: int = 10) -> str:
    return secrets.token_hex((length + 1) // 2)[:length]


def generate_password(length: int = 16) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def generate_token() -> str:
    return secrets.token_urlsafe(24)


def slugify(value: str, fallback: str = "gpu") -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = value.encode("ascii", "ignore").decode("ascii")
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    value = re.sub(r"-{2,}", "-", value)
    return (value or fallback)[:32].strip("-") or fallback


def human_bytes(num: float | int | None, suffix: str = "B") -> str:
    if num is None:
        return "—"
    num = float(num)
    for unit in ("", "K", "M", "G", "T", "P"):
        if abs(num) < 1024.0 or unit == "P":
            return f"{num:.1f}{unit}{suffix}" if unit else f"{num:.0f}{suffix}"
        num /= 1024.0
    return f"{num:.1f}P{suffix}"


def gb_to_bytes(gb: float | int) -> int:
    return int(float(gb) * GIB)


def bytes_to_gb(num: float | int | None) -> float:
    if num is None:
        return 0.0
    return float(num) / GIB


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def port_available(port: int, host: str = "0.0.0.0") -> bool:
    if not (1 <= int(port) <= 65535):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def find_free_port(start: int, end: int, used: set[int] | None = None) -> int | None:
    used = used or set()
    for port in range(start, end + 1):
        if port in used:
            continue
        if port_available(port):
            return port
    return None


def run_cmd(
    cmd: Sequence[str],
    timeout: int = 15,
    check: bool = False,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
        env=env,
    )


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    # Accept both date and full ISO datetime from <input type="date">.
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


PANEL_TZ = ZoneInfo("Asia/Shanghai")


def parse_expiry_datetime(value: str | None) -> datetime | None:
    """Parse expiry as naive Beijing time.

    Date-only values mean "through the end of that day" (23:59:59).
    Minute-precision values use ``YYYY-MM-DDTHH:MM``. Timezone-aware ISO
    values are converted to Beijing time before storage/comparison.
    """
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        if len(raw) == 10:
            dt = datetime.fromisoformat(raw).replace(
                hour=23, minute=59, second=59, microsecond=0
            )
        else:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(PANEL_TZ).replace(tzinfo=None)
    return dt.replace(second=0 if len(raw) != 10 else 59, microsecond=0)


def expiry_to_input(value: str | None) -> str:
    dt = parse_expiry_datetime(value)
    return dt.strftime("%Y-%m-%dT%H:%M") if dt else ""


def days_left(expires_at: str | None) -> int | None:
    target = parse_expiry_datetime(expires_at)
    if target is None:
        return None
    return (target.date() - datetime.now(PANEL_TZ).date()).days


def is_expired(expires_at: str | None, now: datetime | None = None) -> bool:
    target = parse_expiry_datetime(expires_at)
    if target is None:
        return False
    current = now or datetime.now(PANEL_TZ).replace(tzinfo=None)
    if current.tzinfo is not None:
        current = current.astimezone(PANEL_TZ).replace(tzinfo=None)
    return current >= target


def mask_secret(value: str | None, visible: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= visible:
        return "*" * len(value)
    return "*" * max(4, len(value) - visible) + value[-visible:]


def safe_read(path: Path, default: str = "") -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return default


def safe_write(path: Path, value: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(value)
    tmp.chmod(mode)
    tmp.replace(path)
    path.chmod(mode)


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def relative_time(value: str | None) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        seconds = int((datetime.now(timezone.utc) - dt).total_seconds())
    except (ValueError, TypeError):
        return value
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 86400:
        return f"{seconds // 3600} 小时前"
    return f"{seconds // 86400} 天前"


def round_half(value: float) -> float:
    return round(float(value) * 2) / 2


def finite(value: float | None, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(value) or math.isinf(value):
        return default
    return value
