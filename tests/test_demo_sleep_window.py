"""demo.py's sleep window editor keeps the wake-up day of a night slept abroad."""

import datetime as dt
import sys
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.modules.setdefault("readchar", SimpleNamespace(readkey=lambda: "q"))  # type: ignore[arg-type]

import demo  # noqa: E402

_JST = dt.timezone(dt.timedelta(hours=9))
_START = dt.datetime(2026, 1, 14, 23, 0, tzinfo=_JST)
_END = dt.datetime(2026, 1, 15, 7, 0, tzinfo=_JST)


def _ms(value: dt.datetime) -> int:
    return int(value.timestamp() * 1000)


class _FakeAPI:
    """A night slept in Tokyo on an account whose profile is in Amsterdam."""

    def __init__(self):
        self.calls: list[tuple] = []

    def now(self):
        return dt.datetime(2026, 1, 20, 12, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))

    def get_daily_sleep(self, cdate):
        nine_hours = 9 * 3600 * 1000
        return {
            "dailySleepDTO": {
                "sleepStartTimestampGMT": _ms(_START),
                "sleepEndTimestampGMT": _ms(_END),
                "sleepStartTimestampLocal": _ms(_START) + nine_hours,
                "sleepEndTimestampLocal": _ms(_END) + nine_hours,
            }
        }

    def set_sleep_window(self, cdate, start, end):
        self.calls.append((cdate, start, end))


def test_kept_wake_time_stays_on_the_wake_up_day(monkeypatch):
    api = _FakeAPI()
    answers = iter(["2026-01-15", "2026-01-14 22:30+09:00", ""])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    monkeypatch.setattr(demo, "call_and_display", lambda fn, *args, **_: fn(*args))

    demo.set_sleep_window_data(api)

    [(cdate, start, end)] = api.calls
    assert cdate == "2026-01-15"
    assert start == dt.datetime(2026, 1, 14, 22, 30, tzinfo=_JST)
    # Same instant as recorded, and still dated the day you woke up.
    assert end == _END
    assert end.date().isoformat() == cdate


def test_doubled_local_offset_keeps_the_wake_up_day():
    # A UTC-8 night whose local timestamps carry the offset twice (-16 h).
    pst = dt.timezone(dt.timedelta(hours=-8))
    start = dt.datetime(2026, 1, 14, 23, 0, tzinfo=pst)
    end = dt.datetime(2026, 1, 15, 7, 0, tzinfo=pst)
    doubled = -16 * 3600 * 1000
    dto = {
        "sleepStartTimestampGMT": _ms(start),
        "sleepEndTimestampGMT": _ms(end),
        "sleepStartTimestampLocal": _ms(start) + doubled,
        "sleepEndTimestampLocal": _ms(end) + doubled,
    }
    window = demo._recorded_sleep_window(
        dto, "2026-01-15", ZoneInfo("Europe/Amsterdam")
    )
    assert window == {"Start": start, "End": end}
    assert window["End"].date().isoformat() == "2026-01-15"
    assert window["End"].utcoffset() == dt.timedelta(hours=-8)


def test_missing_local_timestamps_fall_back_to_the_profile_timezone():
    dto = {
        "sleepStartTimestampGMT": _ms(_START),
        "sleepEndTimestampGMT": _ms(_END),
    }
    tokyo = ZoneInfo("Asia/Tokyo")
    window = demo._recorded_sleep_window(dto, "2026-01-15", tokyo)
    assert window == {"Start": _START, "End": _END}
    assert window["End"].tzinfo is tokyo
