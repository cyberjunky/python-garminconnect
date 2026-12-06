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
