"""Tests for example.py's summary output."""

import datetime as dt
import logging

_logger = logging.getLogger("garminconnect")
_level = _logger.level
import example  # noqa: E402  (sets the library logger to CRITICAL on import)

_logger.setLevel(_level)  # keep the import from muting the rest of the tests


class _FakeAPI:
    def __init__(self, summary, heart_rates):
        self.summary = summary
        self.heart_rates = heart_rates
        self.dates: list[str] = []

    def today(self):
        return dt.date(2026, 1, 15)

    def get_user_summary(self, cdate):
        self.dates.append(cdate)
        return self.summary

    def get_heart_rates(self, cdate):
        self.dates.append(cdate)
        return self.heart_rates


def _run(monkeypatch, capsys, api):
    monkeypatch.setattr(example, "init_api", lambda: api)
    example.main()
    return capsys.readouterr().out


def test_day_without_data_prints_zeros(monkeypatch, capsys):
    # A day with no synced data: Garmin sends the keys with null values.
    api = _FakeAPI(
        {"totalSteps": None, "totalKilocalories": None, "totalDistanceMeters": None},
        {"restingHeartRate": None},
    )
    out = _run(monkeypatch, capsys, api)
    assert "Steps today : 0" in out
    assert "Calories    : 0 kcal" in out
    assert "Distance    : 0.00 km" in out
    assert "Resting HR  : n/a" in out
    # The day comes from the Garmin profile's timezone, not the machine's.
    assert api.dates == ["2026-01-15", "2026-01-15"]


def test_day_with_data(monkeypatch, capsys):
    api = _FakeAPI(
        {"totalSteps": 8042, "totalKilocalories": 2301.6, "totalDistanceMeters": 6120},
        {"restingHeartRate": 52},
    )
    out = _run(monkeypatch, capsys, api)
    assert "Steps today : 8042" in out
    assert "Calories    : 2302 kcal" in out
    assert "Distance    : 6.12 km" in out
    assert "Resting HR  : 52 bpm" in out
