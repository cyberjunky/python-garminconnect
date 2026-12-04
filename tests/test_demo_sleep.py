"""Tests for demo.py's interactive sleep and nap entries."""

import datetime as dt
import sys
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.modules.setdefault("readchar", SimpleNamespace(readkey=lambda: "q"))  # type: ignore[arg-type]

import demo  # noqa: E402

NY = ZoneInfo("America/New_York")
DAY = demo.config.today.isoformat()


class _FakeAPI:
    def __init__(self, naps=None):
        self.naps = naps or []
        self.calls: list[tuple] = []

    def now(self):
        return dt.datetime.now(NY)

    def get_naps(self, cdate):
        self.calls.append(("get_naps", cdate))
        return self.naps

    def add_nap(self, *args):
        self.calls.append(("add_nap", *args))

    def set_nap_window(self, *args):
        self.calls.append(("set_nap_window", *args))

    def delete_nap(self, *args):
        self.calls.append(("delete_nap", *args))

    def create_sleep_window(self, *args):
        self.calls.append(("create_sleep_window", *args))


def _typed(monkeypatch, *values):
    it = iter(values)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))


def test_parse_local_time(capsys):
    parsed = demo._parse_local_time("14:05", NY, "2026-01-15")
    assert parsed == dt.datetime(2026, 1, 15, 14, 5, tzinfo=NY)
    offset = demo._parse_local_time("2026-01-15 14:05+01:00", NY)
    assert offset is not None and offset.utcoffset() == dt.timedelta(hours=1)
    assert demo._parse_local_time("soon", NY) is None
    assert demo._parse_local_time("2026-03-08 02:30", NY) is None  # skipped hour
    assert demo._parse_local_time("2026-11-01 01:30", NY) is None  # repeated hour
    out = capsys.readouterr().out
    assert "Not a date and time" in out
    assert "does not exist" in out
    assert "occurs twice" in out


def test_add_nap_entry_sends_aware_times_on_yes(monkeypatch):
    api = _FakeAPI()
    _typed(monkeypatch, "13:00", "13:30", "y")
    demo.add_nap_entry(api)
    assert api.calls == [
        (
            "add_nap",
            dt.datetime.fromisoformat(f"{DAY} 13:00").replace(tzinfo=NY),
            dt.datetime.fromisoformat(f"{DAY} 13:30").replace(tzinfo=NY),
        )
    ]


def test_add_nap_entry_cancels(monkeypatch):
    api = _FakeAPI()
    _typed(monkeypatch, "13:00", "13:30", "n")
    demo.add_nap_entry(api)
    _typed(monkeypatch, "13:00", "")
    demo.add_nap_entry(api)
    assert api.calls == []


NAPS = [
    {"napStartTimestampGMT": "2026-01-15T18:00:00", "napEndTimestampGMT": "x"},
    {"napStartTimestampGMT": "2026-01-15T20:00:00", "napEndTimestampGMT": "y"},
]


def test_delete_nap_entry_deletes_the_picked_nap(monkeypatch):
    api = _FakeAPI(NAPS)
    _typed(monkeypatch, "2026-01-15", "2", "y")
    demo.delete_nap_entry(api)
    assert api.calls[-1] == ("delete_nap", "2026-01-15", "2026-01-15T20:00:00")


def test_nap_pick_rejects_bad_numbers(monkeypatch):
    for choice in ("0", "3", "-1", "x", ""):
        api = _FakeAPI(NAPS)
        _typed(monkeypatch, "2026-01-15", choice)
        demo.delete_nap_entry(api)
        assert api.calls == [("get_naps", "2026-01-15")]


def test_set_nap_window_entry_moves_the_picked_nap(monkeypatch):
    api = _FakeAPI(NAPS)
    _typed(monkeypatch, "2026-01-15", "1", "14:00", "14:40", "y")
    demo.set_nap_window_entry(api)
    assert api.calls[-1] == (
        "set_nap_window",
        "2026-01-15",
        "2026-01-15T18:00:00",
        dt.datetime(2026, 1, 15, 14, 0, tzinfo=NY),
        dt.datetime(2026, 1, 15, 14, 40, tzinfo=NY),
    )


def test_create_sleep_window_entry(monkeypatch):
    api = _FakeAPI()
    _typed(monkeypatch, "2026-01-15", "2026-01-14 23:00", "2026-01-15 07:00", " Y ")
    demo.create_sleep_window_entry(api)
    assert api.calls == [
        (
            "create_sleep_window",
            "2026-01-15",
            dt.datetime(2026, 1, 14, 23, 0, tzinfo=NY),
            dt.datetime(2026, 1, 15, 7, 0, tzinfo=NY),
        )
    ]
