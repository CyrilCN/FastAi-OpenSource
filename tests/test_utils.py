from datetime import date, datetime, timedelta

from app.utils import (
    PANEL_TZ,
    clamp,
    days_left,
    human_bytes,
    is_expired,
    parse_date,
    parse_expiry_datetime,
    slugify,
)


def test_slugify_ascii_and_chinese():
    assert slugify("Alice A100") == "alice-a100"
    assert slugify("张三的实例") == "gpu"
    assert slugify("GPU_01 // test") == "gpu-01-test"
    assert slugify("", "fallback") == "fallback"


def test_days_left():
    today = datetime.now(PANEL_TZ).date()
    assert days_left((today + timedelta(days=3)).isoformat()) == 3
    assert days_left((today - timedelta(days=1)).isoformat()) == -1
    assert days_left(None) is None
    assert days_left("not-a-date") is None


def test_expiry_minute_precision_beijing():
    assert parse_expiry_datetime("2026-12-18") == datetime(2026, 12, 18, 23, 59, 59)
    assert parse_expiry_datetime("2026-12-18T14:35") == datetime(2026, 12, 18, 14, 35)
    assert parse_expiry_datetime("2026-12-18T06:35:00Z") == datetime(2026, 12, 18, 14, 35)
    assert parse_expiry_datetime("bad") is None
    exact = datetime(2026, 12, 18, 14, 35)
    assert is_expired("2026-12-18T14:35", now=exact) is True
    assert is_expired("2026-12-18T14:35", now=exact - timedelta(minutes=1)) is False
    assert is_expired("2026-12-18", now=datetime(2026, 12, 18, 23, 59, 58)) is False
    assert is_expired("2026-12-18", now=datetime(2026, 12, 18, 23, 59, 59)) is True


def test_parse_date():
    assert parse_date("2026-12-31") == date(2026, 12, 31)
    assert parse_date("2026-12-31T12:00:00+00:00") == date(2026, 12, 31)
    assert parse_date("") is None


def test_human_bytes_and_clamp():
    assert human_bytes(1024) == "1.0KB"
    assert human_bytes(1024**3) == "1.0GB"
    assert clamp(12, 0, 10) == 10
    assert clamp(-1, 0, 10) == 0
