"""Tests for the user-timezone helpers and the defaults built on them."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import requests

from garminconnect import Garmin, GarminConnectConnectionError


class _FakeResp:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        return self._body


@pytest.fixture
def garmin(monkeypatch) -> Garmin:
    g = Garmin()
    g.display_name = "user-uuid"
    monkeypatch.setattr(
        g.client,
        "connectapi",
        lambda path, **kw: {"timeZone": "Pacific/Kiritimati", "locale": "en"},
    )
    return g


def test_not_logged_in_falls_back_to_machine_local_time():
    g = Garmin()
    assert g.get_user_timezone() is None
    assert g.now().utcoffset() == datetime.now().astimezone().utcoffset()
    # Bracket the call so a run across local midnight cannot fail.
    before = datetime.now().astimezone().date()
    result = g.today()
    assert result in {before, datetime.now().astimezone().date()}


def test_timezone_is_read_from_profile_and_cached(monkeypatch):
    g = Garmin()
    g.display_name = "user-uuid"
    calls: list[str] = []

    def fake_connectapi(path, **kw):
        calls.append(path)
        return {"timeZone": "Asia/Tokyo"}

    monkeypatch.setattr(g.client, "connectapi", fake_connectapi)
    assert g.get_user_timezone() == "Asia/Tokyo"
    assert g.get_user_timezone() == "Asia/Tokyo"
    assert calls == ["/userprofile-service/userprofile/personal-information/user-uuid"]


def test_today_and_now_use_profile_timezone(garmin: Garmin):
    # UTC+14 is the zone most likely to differ from the host's date.
    tz = ZoneInfo("Pacific/Kiritimati")
    assert garmin.now().tzinfo == tz
    before = datetime.now(tz).date()
    result = garmin.today()
    assert result in {before, datetime.now(tz).date()}


def test_failed_lookup_is_not_retried(monkeypatch):
    g = Garmin()
    g.display_name = "user-uuid"
    calls = 0

    def failing(path, **kw):
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    monkeypatch.setattr(g.client, "connectapi", failing)
    assert g.get_user_timezone() is None
    assert g.get_user_timezone() is None
    assert calls == 1
    # Falls back to machine local time instead of raising.
    # Bracket the call so a run across local midnight cannot fail.
    before = datetime.now().astimezone().date()
    result = g.today()
    assert result in {before, datetime.now().astimezone().date()}


def test_localize_keeps_aware_and_fixes_naive(garmin: Garmin):
    aware = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert garmin._localize(aware) is aware
    naive = datetime(2026, 1, 1, 12, 0)
    assert garmin._localize(naive).tzinfo == ZoneInfo("Pacific/Kiritimati")


def test_add_weigh_in_derives_gmt_from_profile_timezone(garmin: Garmin, monkeypatch):
    captured: dict = {}

    def fake_post(kind, url, **kw):
        captured.update(kw["json"])
        return _FakeResp(200, {"ok": True})

    monkeypatch.setattr(garmin.client, "post", fake_post)
    garmin.add_weigh_in(80.0, timestamp="2026-06-01T09:30:00")
    # Local wall time is kept; GMT is 14 hours earlier (UTC+14).
    assert captured["dateTimestamp"] == "2026-06-01T09:30:00.000"
    assert captured["gmtTimestamp"] == "2026-05-31T19:30:00.000"


@pytest.mark.parametrize("cdate", [None, "2026-06-02"])
def test_hydration_timestamp_with_offset_is_logged_in_profile_timezone(
    garmin: Garmin, monkeypatch, cdate
):
    captured: dict = {}

    def fake_put(kind, url, **kw):
        captured.update(kw["json"])
        return _FakeResp(200, {"ok": True})

    monkeypatch.setattr(garmin.client, "put", fake_put)
    garmin.add_hydration_data(250, timestamp="2026-06-01T20:00:00Z", cdate=cdate)
    # 20:00 UTC is already 10:00 the next day for this user (UTC+14).
    assert captured["timestampLocal"] == "2026-06-02T10:00:00.000"
    assert captured["calendarDate"] == "2026-06-02"


def test_hydration_timestamp_without_offset_is_kept(garmin: Garmin, monkeypatch):
    captured: dict = {}

    def fake_put(kind, url, **kw):
        captured.update(kw["json"])
        return _FakeResp(200, {"ok": True})

    monkeypatch.setattr(garmin.client, "put", fake_put)
    garmin.add_hydration_data(250, timestamp="2026-06-01T20:00:00")
    assert captured["timestampLocal"] == "2026-06-01T20:00:00.000"
    assert captured["calendarDate"] == "2026-06-01"


def test_logout_clears_timezone(garmin: Garmin, monkeypatch):
    assert garmin.get_user_timezone() == "Pacific/Kiritimati"
    monkeypatch.setattr(garmin.client, "_clear_auth_state", lambda: None)
    garmin.logout(tokenstore='{"inline": "json"}')
    assert garmin.time_zone is None
    assert garmin.get_user_timezone() is None


def _tz_calls(monkeypatch, g, answers):
    """Answer timezone lookups from a list; an exception in it is raised."""
    calls: list[str] = []
    queue = list(answers)

    def connectapi(path, **kw):
        calls.append(path)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(g.client, "connectapi", connectapi)
    return calls


def _clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("garminconnect.api.base.time.monotonic", lambda: now[0])
    return now


def test_dropped_connection_is_retried_at_once(monkeypatch):
    g = Garmin()
    g.display_name = "user-uuid"
    blip = requests.ConnectionError("down")
    calls = _tz_calls(monkeypatch, g, [blip, {"timeZone": "Asia/Tokyo"}])
    assert g.get_user_timezone() == "Asia/Tokyo"
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("error", "tries"),
    [
        (requests.ConnectionError("down"), 2),
        (requests.ReadTimeout("slow"), 1),
        (GarminConnectConnectionError("API Error 503"), 2),
        (GarminConnectConnectionError("API Error 429"), 1),
    ],
    ids=["connection", "timeout", "503", "429"],
)
def test_transient_failure_is_looked_up_again_after_a_minute(monkeypatch, error, tries):
    g = Garmin()
    g.display_name = "user-uuid"
    now = _clock(monkeypatch)
    calls = _tz_calls(monkeypatch, g, [error] * tries + [{"timeZone": "Asia/Tokyo"}])
    assert g.get_user_timezone() is None
    now[0] += 59
    assert g.get_user_timezone() is None
    assert len(calls) == tries  # an outage doesn't slow down every call
    now[0] += 2
    assert g.get_user_timezone() == "Asia/Tokyo"


def test_refused_lookup_is_final(monkeypatch):
    g = Garmin()
    g.display_name = "user-uuid"
    now = _clock(monkeypatch)
    calls = _tz_calls(monkeypatch, g, [GarminConnectConnectionError("API Error 403")])
    assert g.get_user_timezone() is None
    now[0] += 3600
    assert g.get_user_timezone() is None
    assert len(calls) == 1


def test_sleep_and_nap_writes_need_the_profile_timezone(monkeypatch):
    """The machine's timezone must not be saved as if it were the user's."""
    g = Garmin()
    g.display_name, g.profile_id = "user-uuid", 1
    sent: list = []

    def connectapi(path, **kw):
        if "personal-information" in path:
            raise requests.ConnectionError("down")
        return {"id": 1}

    monkeypatch.setattr(g.client, "connectapi", connectapi)
    for verb in ("put", "post"):
        monkeypatch.setattr(g.client, verb, lambda *a, **k: sent.append(a))
    start = datetime(2026, 1, 14, 14, tzinfo=UTC)
    with pytest.raises(GarminConnectConnectionError, match="nothing was sent"):
        g.set_sleep_window("2026-01-14", start, start + timedelta(hours=8))
    with pytest.raises(GarminConnectConnectionError, match="nothing was sent"):
        g.add_nap(start, start + timedelta(minutes=30))
    assert sent == []


def test_sleep_write_still_works_without_a_profile_timezone(monkeypatch):
    """No timezone in the profile is not an outage: machine time, as before."""
    g = Garmin()
    g.display_name = "user-uuid"
    sent: list = []
    monkeypatch.setattr(g.client, "connectapi", lambda path, **kw: {"id": 1})
    monkeypatch.setattr(g.client, "put", lambda *a, **k: sent.append(k["json"]))
    start = datetime(2026, 1, 14, 14, tzinfo=UTC)
    g.set_sleep_window("2026-01-14", start, start + timedelta(hours=8))
    assert len(sent) == 1


def test_writes_recover_when_the_retry_finds_no_profile_timezone(monkeypatch):
    """After an outage, a profile without a timezone is again not an outage."""
    g = Garmin()
    g.display_name = "user-uuid"
    sent: list = []
    answers: list = [GarminConnectConnectionError("API Error 429"), {"locale": "en"}]

    def connectapi(path, **kw):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    now = _clock(monkeypatch)
    monkeypatch.setattr(g.client, "connectapi", connectapi)
    monkeypatch.setattr(
        g.client, "put", lambda *a, **k: sent.append(k["json"]) or _FakeResp(200, {})
    )
    with pytest.raises(GarminConnectConnectionError, match="nothing was sent"):
        g.add_hydration_data(250, timestamp="2026-06-01T20:00:00Z")
    now[0] += 3600
    g.add_hydration_data(250, timestamp="2026-06-01T20:00:00Z")
    assert answers == []
    assert len(sent) == 1
