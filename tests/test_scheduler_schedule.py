from datetime import datetime
from zoneinfo import ZoneInfo

from api.main import _in_schedule_window, _next_schedule_slot

TZ = ZoneInfo("Asia/Shanghai")


def dt(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def test_schedule_window_is_08_to_20_every_ten_minutes():
    assert _in_schedule_window(dt("2026-12-30 07:59:59")) is False
    assert _in_schedule_window(dt("2026-12-30 08:00:00")) is True
    assert _in_schedule_window(dt("2026-12-30 20:00:00")) is True
    assert _in_schedule_window(dt("2026-12-30 20:00:01")) is False


def test_next_schedule_slot_rounds_to_next_ten_minutes_and_rolls_overnight():
    assert _next_schedule_slot(dt("2026-12-30 07:59:59")) == dt("2026-12-30 08:00:00")
    assert _next_schedule_slot(dt("2026-12-30 08:07:30")) == dt("2026-12-30 08:10:00")
    assert _next_schedule_slot(dt("2026-12-30 17:11:21")) == dt("2026-12-30 17:20:00")
    assert _next_schedule_slot(dt("2026-12-30 20:00:00")) == dt("2026-12-30 20:00:00")
    assert _next_schedule_slot(dt("2026-12-30 20:00:01")) == dt("2026-12-31 08:00:00")
