"""Request-shape tests for the endpoints mapped from the Garmin Connect web app.

These tests stub the client so no network access happens; they pin the exact
path and query parameters each method sends, which is what matters for
compatibility with Garmin's undocumented API.
"""

from datetime import date, datetime, timedelta, timezone

import pytest
import requests

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectInvalidFileFormatError,
    GarminConnectTooManyRequestsError,
)


class _Recorder:
    def __init__(self, result=None):
        self.calls: list[tuple[str, str, dict]] = []
        self.result = result if result is not None else {}

    def connectapi(self, path, **kwargs):
        self.calls.append(("GET", path, kwargs))
        return self.result


@pytest.fixture
def api(monkeypatch) -> tuple[Garmin, _Recorder]:
    g = Garmin()
    g.display_name = "user-uuid"
    g.time_zone = "Europe/Amsterdam"
    rec = _Recorder()
    monkeypatch.setattr(g, "connectapi", rec.connectapi)
    monkeypatch.setattr(g, "today", lambda: date(2026, 10, 16))
    return g, rec


def _last(rec: _Recorder):
    return rec.calls[-1]


_PETS = "https://gcx.garmin.com/family-api/profile-service/profile/pets"
_PET_PHOTO = "https://gcx.garmin.com/family-api/profile-service/profile/pet/4242/photo"


def test_daily_stats_sends_type_and_current_date(api):
    g, rec = api
    g.get_daily_stats("2026-10-01", "2026-10-16", "calories")
    _, path, kw = _last(rec)
    assert path == "/usersummary-service/stats/daily/2026-10-01/2026-10-16"
    assert kw["params"] == {"statsType": "CALORIES", "currentDate": "2026-10-16"}


def test_daily_stats_rejects_unknown_type(api):
    g, _ = api
    with pytest.raises(ValueError):
        g.get_daily_stats("2026-10-01", "2026-10-16", "FLOORS")


def test_weekly_weight_uses_364_day_inclusive_window(api):
    g, rec = api
    g.get_weekly_weight("2026-10-16")
    assert _last(rec)[1] == "/weight-service/weight/weeklyRange/2025-10-18/2026-10-16"


def test_weekly_blood_pressure_defaults_to_today(api):
    g, rec = api
    g.get_weekly_blood_pressure()
    assert (
        _last(rec)[1]
        == "/bloodpressure-service/bloodpressure/weeklyRange/2025-10-18/2026-10-16"
    )


def test_calendar_week_uses_zero_based_month(api):
    g, rec = api
    g.get_calendar_week("2026-10-16", first_day_of_week=1)
    assert _last(rec)[1] == "/calendar-service/year/2026/month/9/day/16/start/1"


def test_calendar_week_rejects_bad_first_day(api):
    g, _ = api
    with pytest.raises(ValueError):
        g.get_calendar_week("2026-10-16", first_day_of_week=7)


def test_search_activities_lowercases_bools_and_validates_dates(api):
    g, rec = api
    g.search_activities(
        0, 5, activityType="running", favorite=True, startDate="2026-01-01"
    )
    _, path, kw = _last(rec)
    assert path == "/activitylist-service/activities/search/activities"
    assert kw["params"] == {
        "start": 0,
        "limit": 5,
        "activityType": "running",
        "favorite": "true",
        "startDate": "2026-01-01",
    }
    with pytest.raises(ValueError):
        g.search_activities(startDate="01-01-2026")
    with pytest.raises(ValueError):
        g.search_activities(**{"bad key": 1})


def test_max_metrics_range_aggregation_and_sport(api):
    g, rec = api
    g.get_max_metrics_range(
        "2026-09-01", "2026-10-16", aggregation="weekly", sport="Running"
    )
    _, path, kw = _last(rec)
    assert path == "/metrics-service/metrics/maxmet/weekly/2026-09-01/2026-10-16"
    assert kw["params"] == {"sport": "running"}
    g.get_max_metrics_range("2026-09-01", "2026-10-16")
    assert (
        _last(rec)[1] == "/metrics-service/metrics/maxmet/daily/2026-09-01/2026-10-16"
    )


def test_weekly_training_status_uses_display_name(api):
    g, rec = api
    g.get_weekly_training_status("2026-09-01", "2026-10-16")
    _, path, kw = _last(rec)
    assert path == "/metrics-service/metrics/trainingstatus/weekly/user-uuid"
    assert kw["params"] == {
        "fromCalendarDate": "2026-09-01",
        "toCalendarDate": "2026-10-16",
    }


def test_personal_record_optional_params(api):
    g, rec = api
    g.get_personal_record()
    assert _last(rec)[2]["params"] is None
    g.get_personal_record(include_history=True, months=6)
    assert _last(rec)[2]["params"] == {"includeHistory": "true", "months": "6"}


def test_get_workouts_filters(api):
    g, rec = api
    g.get_workouts(
        0,
        10,
        my_workouts_only=True,
        order_by="update_date",
        order_seq="desc",
        sport_type_keys=["Running", "cycling"],
    )
    assert _last(rec)[2]["params"] == {
        "start": 0,
        "limit": 10,
        "myWorkoutsOnly": "true",
        "orderBy": "UPDATE_DATE",
        "orderSeq": "DESC",
        "sportTypeKey": ["running", "cycling"],
    }
    with pytest.raises(ValueError):
        g.get_workouts(order_by="RANDOM")


def test_training_plans_params_only_when_given(api):
    g, rec = api
    g.get_training_plans()
    assert _last(rec)[2]["params"] is None
    g.get_training_plans(limit=50, start=0, status="Scheduled")
    assert _last(rec)[2]["params"] == {
        "limit": "50",
        "start": "0",
        "status": "Scheduled",
    }


def test_menstrual_dayview_sends_today_date(api):
    g, rec = api
    g.get_menstrual_data_for_date("2026-10-10")
    _, path, kw = _last(rec)
    assert path.endswith("/menstrualcycle/dayview/2026-10-10")
    assert kw["params"] == {"todayDate": "2026-10-16"}


def test_adjacent_activities_combines_prev_and_next(api, monkeypatch):
    g, _ = api
    answers = {"prev": {"activityId": 1}, "next": {"activityId": None}}
    monkeypatch.setattr(
        g, "connectapi", lambda path, **kw: answers[path.rsplit("/", 1)[1]]
    )
    assert g.get_adjacent_activities(42) == {"previous": 1, "next": None}


def test_ecg_uses_ghs_host(api):
    g, rec = api
    g.get_ecg_daily("2026-10-01", "2026-10-16")
    _, path, kw = _last(rec)
    assert path == "https://ghs.garmin.com/ghs/ecg/v1/ecg/daily"
    assert kw["params"] == {"firstDay": "2026-10-01", "lastDay": "2026-10-16"}
    with pytest.raises(ValueError):
        g.get_ecg("../etc")


def test_dog_reads(api):
    g, rec = api
    g.get_dogs()
    assert _last(rec)[1:] == (_PETS, {"params": {}})
    g.get_dogs("retired")
    assert _last(rec)[2] == {"params": {"status": "retired"}}
    g.get_dog("4242")
    assert _last(rec)[1] == f"{_PETS}/4242"
    g.get_dog_breeds()
    assert _last(rec)[1] == f"{_PETS}/dog/breeds"
    g.get_dog_lifetime_stats()
    _, path, kw = _last(rec)
    assert path == "/fitnessstats-service/activity-animal/dog/stats/lifetime"
    assert kw["params"] == {"metric": ["distance", "duration"]}
    g.get_dog_lifetime_stats(["duration", "duration"])
    assert _last(rec)[2]["params"] == {"metric": ["duration"]}
    g.get_dog_activities_enabled()
    assert _last(rec)[1] == (
        "/userprofile-service/userprofile/optional-feature/dog-activities"
    )
    for call, bad in (
        (g.get_dogs, "ACTIVE"),
        (g.get_dogs, {}),
        (g.get_dog, "../1"),
        (g.get_dog_lifetime_stats, ["steps"]),
        (g.get_dog_lifetime_stats, [["distance"]]),
    ):
        with pytest.raises(ValueError):
            call(bad)


def test_dog_urls_use_gcx_cn_host_for_china():
    g = Garmin(is_cn=True)
    assert g.garmin_connect_pet_profile_url == (
        "https://gcx.garmin.cn/family-api/profile-service/profile/pets"
    )
    assert g.garmin_connect_pet_photo_url == (
        "https://gcx.garmin.cn/family-api/profile-service/profile/pet"
    )


def test_client_accepts_only_garmin_hosts_for_absolute_urls():
    from garminconnect.client import Client

    c = Client(domain="garmin.com")
    seen = {}

    class _Sess:
        def request(self, method, url, headers=None, **kw):
            seen["url"] = url

            class R:
                status_code = 200
                content = b"{}"

                def json(self):
                    return {}

            return R()

    c._api_session = _Sess()
    c.get_api_headers = dict  # type: ignore[assignment]
    c._run_request("GET", "https://ghs.garmin.com/ghs/ecg/v1/ecg/daily")
    assert seen["url"] == "https://ghs.garmin.com/ghs/ecg/v1/ecg/daily"
    with pytest.raises(ValueError):
        c._run_request("GET", "https://evil.example.com/x")
    with pytest.raises(ValueError):
        c._run_request("GET", "https://ghs.garmin.com@evil.example.com/x")


# Synthetic gear object in the shape gear-service v2 returns.
_GEAR_UUID = "11111111-2222-4333-8444-555555555555"
_GEAR = {
    "uuid": _GEAR_UUID,
    "gearType": "SHOES",
    "status": "ACTIVE",
    "name": "Trail shoes",
    "brand": "Example",
    "model": "Runner 1",
    "usageType": "DISTANCE",
    "maxUsageDistanceMeters": 500000.0,
    "maxUsageDurationSeconds": 0,
    "firstUseDate": "2026-01-15",
    "numActivitiesLinked": 0,
    "notes": "Old note",
    "associatedActivityTypes": [
        {"activityTypeKey": "running", "defaultGear": True, "preferredGear": False}
    ],
    "images": [],
}


def test_update_gear_puts_full_object_with_changes(monkeypatch):
    g = Garmin()
    g.display_name = "user-uuid"
    g.time_zone = "Europe/Amsterdam"
    sent = {}
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: dict(_GEAR))

    def fake_put(kind, url, **kw):
        sent["url"] = url
        sent["json"] = kw["json"]

        class R:
            status_code = 204
            content = b""

        return R()

    monkeypatch.setattr(g.client, "put", fake_put)
    result = g.update_gear(_GEAR_UUID, notes="New note", max_usage_distance_km=700)
    assert sent["url"] == f"/gear-service/gear/v2/{_GEAR_UUID}"
    # Garmin requires the whole object: untouched fields are sent back as-is.
    assert sent["json"]["name"] == "Trail shoes"
    assert sent["json"]["numActivitiesLinked"] == 0
    assert sent["json"]["notes"] == "New note"
    assert sent["json"]["maxUsageDistanceMeters"] == 700000
    assert sent["json"]["associatedActivityTypes"] == _GEAR["associatedActivityTypes"]
    assert result["uuid"] == _GEAR_UUID  # re-read after the PUT
    with pytest.raises(ValueError):
        g.update_gear(_GEAR_UUID, name="   ")
    with pytest.raises(ValueError):
        g.update_gear("not-a-uuid", notes="x")


def test_delete_gear_uses_v2_endpoint(monkeypatch):
    g = Garmin()
    seen = {}

    def fake_delete(kind, url, **kw):
        seen["url"] = url

        class R:
            status_code = 204
            content = b""

        return R()

    monkeypatch.setattr(g.client, "delete", fake_delete)
    assert g.delete_gear(_GEAR_UUID) is None
    assert seen["url"] == f"/gear-service/gear/v2/{_GEAR_UUID}"


class _Resp:
    def __init__(self, body=None, status=200):
        self.status_code = status
        self.content = b"{}" if body is not None else b""
        self._body = body

    def json(self):
        return self._body


@pytest.fixture
def writer(monkeypatch):
    """Garmin instance whose client records PUT/POST/DELETE calls."""
    g = Garmin()
    g.display_name = "user-uuid"
    g.time_zone = "Europe/Amsterdam"
    g.profile_id = 4242
    calls: list[tuple[str, str, dict]] = []

    def rec(method):
        def fn(kind, url, **kw):
            calls.append((method, url, kw))
            return _Resp(kw.get("json"))

        return fn

    monkeypatch.setattr(g.client, "put", rec("PUT"))
    monkeypatch.setattr(g.client, "post", rec("POST"))
    monkeypatch.setattr(g.client, "delete", rec("DELETE"))
    monkeypatch.setattr(g, "today", lambda: date(2026, 10, 16))
    return g, calls


def test_update_blood_pressure_only_changes_notes(writer):
    g, calls = writer
    measurement = {"version": 17, "systolic": 120, "diastolic": 80, "notes": "old"}
    out = g.update_blood_pressure(measurement, notes="new")
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", "/bloodpressure-service/bloodpressure")
    assert kw["json"] == {
        "version": 17,
        "systolic": 120,
        "diastolic": 80,
        "notes": "new",
    }
    assert out["notes"] == "new"
    with pytest.raises(ValueError):
        g.update_blood_pressure({"systolic": 120}, notes="x")


def test_set_steps_goal_manual_and_auto(writer, monkeypatch):
    g, calls = writer
    current = {
        "deviceGoal": 7000,
        "userGoal": 0,
        "userGoalCategory": "my-auto",
        "goalType": "STEPS",
    }
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: dict(current))
    g.set_steps_goal(9000)
    _method, url, kw = calls[-1]
    assert (
        url == "/wellness-service/wellness/wellness-goals/consolidated/steps/2026-10-16"
    )
    assert kw["json"]["userGoal"] == 9000 and kw["json"]["userGoalCategory"] == "manual"
    assert kw["json"]["deviceGoal"] == 7000
    g.set_steps_goal(None)
    assert calls[-1][2]["json"]["userGoal"] == 0
    assert calls[-1][2]["json"]["userGoalCategory"] == "my-auto"


def test_set_daily_goal_builds_dashed_path_except_weight(writer):
    g, calls = writer
    g.set_daily_goal("floors_climbed", 12)
    assert calls[-1][1] == "/goal-service/goal/user/effective/floors-climbed/2026-10-16"
    assert calls[-1][2]["json"] == {"goalValue": 12, "goalType": "FLOORS_CLIMBED"}
    g.set_daily_goal("WEIGHT_GRAMS", 80000, "2026-10-01")
    assert calls[-1][1] == "/goal-service/goal/user/effective/WEIGHT_GRAMS/2026-10-01"
    with pytest.raises(ValueError):
        g.set_daily_goal("FLOORS_CLIMBED", 0)


def test_zone_updates_send_lists(writer):
    g, calls = writer
    zones = [{"sport": "RUNNING", "trainingMethod": "HR_MAX", "zone1Floor": 100}]
    g.update_heart_rate_zones(zones)
    assert calls[-1][:2] == ("PUT", "/biometric-service/heartRateZones/")
    assert calls[-1][2]["json"] == zones
    g.update_power_zones([{"sport": "CYCLING", "functionalThresholdPower": 250}])
    assert calls[-1][1] == "/biometric-service/powerZones/all"
    with pytest.raises(ValueError):
        g.update_heart_rate_zones([])


def test_user_settings_merge_and_primary_device(writer, monkeypatch):
    g, calls = writer
    current = {
        "id": 1,
        "userData": {"measurementSystem": "statute_us", "handedness": "RIGHT"},
    }
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: dict(current))
    g.update_user_settings({"userData": {"measurementSystem": "metric"}})
    sent = calls[-1][2]["json"]
    assert sent["userData"] == {"measurementSystem": "metric", "handedness": "RIGHT"}
    assert sent["id"] == 1
    g.set_primary_training_device("123")
    assert calls[-1][1].endswith("/user-settings/primary-training-device")
    assert calls[-1][2]["json"] == {"deviceId": 123}


def test_primary_activity_tracker(writer):
    g, calls = writer
    g.set_primary_activity_tracker("123")
    assert calls[-1][:2] == (
        "PUT",
        "/device-service/deviceservice/device-info/123/primary-activity-tracker",
    )
    assert calls[-1][2] == {}  # no body of any kind
    for bad in (0, -1, "abc", 1.9, None):
        with pytest.raises(ValueError):
            g.set_primary_activity_tracker(bad)


def test_set_sleep_window(writer, monkeypatch):
    g, calls = writer
    record = {
        "id": 1000001,
        "calendarDate": "2026-01-15",
        "sleepStartTimestampGMT": 1768428900000,
        "sleepEndTimestampGMT": 1768455000000,
        "sleepStartTimestampLocal": 1768432500000,
        "sleepEndTimestampLocal": 1768458600000,
        "sleepTimeSeconds": 26100,
        "sleepWindowConfirmed": True,
        "sleepWindowConfirmationType": "enhanced_confirmed_final",
    }
    original = dict(record)
    reads = []

    def fake_get(path, **kw):
        reads.append((path, kw))
        return record if len(reads) == 1 else {"id": 1000001, "read": "back"}

    monkeypatch.setattr(g, "connectapi", fake_get)
    cet = timezone(timedelta(hours=1))
    out = g.set_sleep_window(
        "2026-01-15",
        datetime(2026, 1, 14, 23, 30, tzinfo=cet),
        datetime(2026, 1, 15, 7, 0, tzinfo=cet),
    )
    assert reads[0] == (
        "/sleep-service/sleep/dailySleep",
        {"params": {"date": "2026-01-15"}},
    )
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", "/sleep-service/sleep/dailySleep/1000001")
    assert kw["json"] == original | {
        "sleepStartTimestampGMT": 1768429800000,  # 22:30 UTC
        "sleepEndTimestampGMT": 1768456800000,  # 06:00 UTC
        "sleepStartTimestampLocal": 1768433400000,  # 23:30 wall clock
        "sleepEndTimestampLocal": 1768460400000,  # 07:00 wall clock
    }
    assert record == original  # the record that was read stays untouched
    assert reads[1] == reads[0]  # read back after the write
    assert out == {"id": 1000001, "read": "back"}


def test_set_sleep_window_rejects_bad_input(writer, monkeypatch):
    g, calls = writer
    cet = timezone(timedelta(hours=1))
    start = datetime(2026, 1, 14, 23, 30, tzinfo=cet)
    end = datetime(2026, 1, 15, 7, 0, tzinfo=cet)
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: {"id": 1})
    bad_calls = [
        ("15.01.2026", start, end),
        ("2026-01-15", start.replace(tzinfo=None), end),
        ("2026-01-15", start, end.replace(tzinfo=None)),
        ("2026-01-15", "2026-01-14T23:30:00+01:00", end),
        ("2026-01-15", end, start),
        ("2026-01-15", start, start),
    ]
    for args in bad_calls:
        with pytest.raises(ValueError):
            g.set_sleep_window(*args)
    for bad_record in (
        {},
        None,
        {"calendarDate": "2026-01-15"},
        {"id": 0},
        {"id": 1.9},
        {"id": "1/../2"},
    ):
        monkeypatch.setattr(g, "connectapi", lambda path, _r=bad_record, **kw: _r)
        with pytest.raises(ValueError):
            g.set_sleep_window("2026-01-15", start, end)
    assert calls == []


def test_calendar_notes(writer):
    g, calls = writer
    g.create_calendar_note("2026-10-20", "Race day", "Easy jog in the morning")
    assert calls[-1][:2] == ("POST", "/calendar-service/note")
    assert calls[-1][2]["json"] == {
        "noteName": "Race day",
        "content": "Easy jog in the morning",
        "date": "2026-10-20",
    }
    g.update_calendar_note(55, "2026-10-21", "Race day")
    assert calls[-1][:2] == ("PUT", "/calendar-service/note/55")
    assert calls[-1][2]["json"]["id"] == 55
    g.delete_calendar_note(55)
    assert calls[-1][:2] == ("DELETE", "/calendar-service/note/55")
    with pytest.raises(ValueError):
        g.create_calendar_note("2026-10-20", "")


def test_update_activity_partial_put(writer):
    g, calls = writer
    g.update_activity(
        987654, {"activityName": "Evening run", "metadataDTO": {"favorite": True}}
    )
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", "/activity-service/activity/987654")
    assert kw["json"] == {
        "activityName": "Evening run",
        "metadataDTO": {"favorite": True},
        "activityId": "987654",
    }
    with pytest.raises(ValueError):
        g.update_activity(987654, {})


IMAGE_ID = "7f66cc3cb7214e4195097d5478e852ba"


def test_upload_activity_image_posts_multipart_file(writer, tmp_path):
    g, calls = writer
    jpg = tmp_path / "summit.JPG"
    jpg.write_bytes(b"\xff\xd8\xff jpeg")
    png = tmp_path / "card.png"
    png.write_bytes(b"\x89PNG png")

    g.upload_activity_image(987654, jpg)
    method, url, kw = calls[-1]
    assert (method, url) == ("POST", "/activity-service/activity/987654/image")
    assert kw["files"] == {"file": ("summit.JPG", b"\xff\xd8\xff jpeg", "image/jpeg")}
    assert kw["api"] is True

    g.upload_activity_image("987654", str(png))
    assert calls[-1][2]["files"]["file"] == ("card.png", b"\x89PNG png", "image/png")


def test_upload_activity_image_rejects_bad_input(writer, tmp_path):
    from garminconnect import GarminConnectInvalidFileFormatError

    g, calls = writer
    gif = tmp_path / "anim.gif"
    gif.write_bytes(b"GIF89a")
    with pytest.raises(GarminConnectInvalidFileFormatError):
        g.upload_activity_image(987654, gif)
    with pytest.raises(FileNotFoundError):
        g.upload_activity_image(987654, tmp_path / "missing.jpg")
    with pytest.raises(ValueError):
        g.upload_activity_image(987654, "")
    with pytest.raises(ValueError):
        g.upload_activity_image(1.5, tmp_path / "x.jpg")
    with pytest.raises(ValueError):
        g.upload_activity_image("../1", tmp_path / "x.jpg")
    assert calls == []


def test_delete_activity_image(writer):
    g, calls = writer
    assert g.delete_activity_image(987654, IMAGE_ID) is None
    assert calls[-1][:2] == (
        "DELETE",
        f"/activity-service/activity/987654/image/{IMAGE_ID}",
    )


@pytest.mark.parametrize("image_id", ["", "abc", "../x", f"{IMAGE_ID}/x", None])
def test_delete_activity_image_rejects_bad_image_id(writer, image_id):
    g, calls = writer
    with pytest.raises(ValueError):
        g.delete_activity_image(987654, image_id)
    assert calls == []


def test_set_sleep_window_dst_edge_cases(writer, monkeypatch):
    from zoneinfo import ZoneInfo

    g, calls = writer
    ny = ZoneInfo("America/New_York")
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: {"id": 1})
    # 02:30 does not exist on 2026-03-08 (clocks jump 02:00 -> 03:00).
    with pytest.raises(ValueError, match="DST gap"):
        g.set_sleep_window(
            "2026-03-08",
            datetime(2026, 3, 7, 23, 0, tzinfo=ny),
            datetime(2026, 3, 8, 2, 30, tzinfo=ny),
        )
    # 01:15 fold=1 (06:15 UTC) is after 01:45 fold=0 (05:45 UTC) in the
    # repeated hour on 2026-11-01: a reversed window despite the wall times.
    with pytest.raises(ValueError, match="after sleep_start"):
        g.set_sleep_window(
            "2026-11-01",
            datetime(2026, 11, 1, 1, 15, fold=1, tzinfo=ny),
            datetime(2026, 11, 1, 1, 45, fold=0, tzinfo=ny),
        )
    assert calls == []
    # The other way round is a valid 90-minute window across the change.
    g.set_sleep_window(
        "2026-11-01",
        datetime(2026, 11, 1, 1, 15, fold=0, tzinfo=ny),
        datetime(2026, 11, 1, 1, 45, fold=1, tzinfo=ny),
    )
    sent = calls[-1][2]["json"]
    assert sent["sleepEndTimestampGMT"] - sent["sleepStartTimestampGMT"] == 90 * 60000


def test_set_activity_dogs_partial_put(writer):
    g, calls = writer
    for bad in (11, [0], ["x"]):
        with pytest.raises(ValueError):
            g.set_activity_dogs(987654, bad)
    assert not calls
    g.set_activity_dogs(987654, [11, "12", 11])
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", "/activity-service/activity/987654")
    assert kw["json"] == {
        "activityId": "987654",
        "metadataDTO": {"hasDog": True, "dogProfileIds": [11, 12]},
    }
    g.set_activity_dogs(987654, [])
    assert calls[-1][2]["json"]["metadataDTO"] == {"hasDog": False, "dogProfileIds": []}


def test_get_dog_stats_posts_ids(writer):
    g, calls = writer
    for ids, start in (([], "2026-10-01"), ([1.5], "2026-10-01"), ([11], "2026-10-17")):
        with pytest.raises(ValueError):
            g.get_dog_stats(ids, start, "2026-10-16")
    assert not calls
    g.get_dog_stats([11, "12"], "2026-10-01", "2026-10-16")
    method, url, kw = calls[-1]
    assert (method, url) == (
        "POST",
        "/fitnessstats-service/activity-animal/dog/stats/bulk",
    )
    assert kw["params"] == {"startDate": "2026-10-01", "endDate": "2026-10-16"}
    assert kw["json"] == [11, 12]


def test_create_dog_sends_every_field(writer):
    g, calls = writer
    for kwargs in (
        {"name": " "},
        {"name": "Rex", "gender": "MALE"},
        {"name": "Rex", "is_neutered": "yes"},
        {"name": "Rex", "weight_grams": 0},
        {"name": "Rex", "birthdate": "2020-02-30"},
        {"name": "Rex", "secondary_breed_ids": [1.5]},
    ):
        with pytest.raises(ValueError):
            g.create_dog(**kwargs)
    assert not calls
    g.create_dog("Rex", primary_breed_id="177", weight_grams=9979.03)
    method, url, kw = calls[-1]
    assert (method, url) == ("POST", _PETS)
    assert kw["json"] == {
        "name": "Rex",
        "primaryBreedId": 177,
        "secondaryBreedIds": None,
        "gender": None,
        "isNeutered": None,
        "weight": 9979.03,
        "birthdate": None,
        "birthdatePrecision": None,
    }


def test_update_dog_sends_whole_dog(writer, monkeypatch):
    g, calls = writer
    dog = {"primaryBreed": {"id": 177}, "secondaryBreeds": [{"id": 12}]}
    monkeypatch.setattr(g, "get_dog", lambda dog_id: dog)
    with pytest.raises(ValueError, match="no fields to update"):
        g.update_dog(4242)
    with pytest.raises(ValueError):
        g.update_dog(0, name="Rex")
    with pytest.raises(ValueError):
        g.update_dog(4242, name="")
    dog["status"] = "retired"
    with pytest.raises(ValueError, match="unretire"):
        g.update_dog(4242, name="Rex")
    assert not calls
    dog["status"] = "active"
    g.update_dog(4242, gender="female", birthdate="2020-05-01")
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", f"{_PETS}/4242")
    assert kw["json"]["primaryBreedId"] == 177
    assert kw["json"]["secondaryBreedIds"] == [12]
    assert kw["json"]["gender"] == "female"
    assert kw["json"]["birthdatePrecision"] == "day"


def test_set_dog_status_and_delete_dog(writer):
    g, calls = writer
    for bad in ("RETIRED", None):
        with pytest.raises(ValueError):
            g.set_dog_status(4242, bad)
    for bad in (0, "../1"):
        with pytest.raises(ValueError):
            g.delete_dog(bad)
    assert not calls
    g.set_dog_status("4242", "retired")
    assert calls[-1] == ("PUT", f"{_PETS}/4242/status", {"json": {"status": "retired"}})
    g.delete_dog(4242)
    assert calls[-1][:2] == ("DELETE", f"{_PETS}/4242")


def test_upload_dog_photo_sends_photo_part(writer, monkeypatch, tmp_path):
    g, calls = writer
    photo = tmp_path / "my-dog.JPG"
    photo.write_bytes(b"fake")
    (tmp_path / "dog.bmp").write_bytes(b"BM")
    with pytest.raises(GarminConnectInvalidFileFormatError):
        g.upload_dog_photo(4242, str(tmp_path / "dog.bmp"))
    with pytest.raises(FileNotFoundError, match=r"File not found: missing\.png$"):
        g.upload_dog_photo(4242, str(tmp_path / "missing.png"))
    with pytest.raises(ValueError):
        g.upload_dog_photo(0, str(photo))
    assert not calls
    g.upload_dog_photo(4242, str(photo))
    method, url, kw = calls[-1]
    assert (method, url) == ("POST", _PET_PHOTO)
    assert kw["files"]["photo"] == ("pet-profile-photo.jpg", b"fake", "image/jpeg")

    def fail(*args, **kwargs):
        raise requests.ConnectionError("connection reset")

    # A network error is not reported as a file read error.
    monkeypatch.setattr(g.client, "post", fail)
    with pytest.raises(requests.ConnectionError):
        g.upload_dog_photo(4242, str(photo))


def test_lifestyle_reads(api):
    g, rec = api
    g.get_lifestyle_behaviors("2026-10-16")
    assert _last(rec)[1] == "/lifestylelogging-service/behaviours/2026-10-16"
    g.get_lifestyle_auto_logging()
    assert _last(rec)[1] == "/userpreference-service/lifestyle.auto-logging.enabled"
    with pytest.raises(ValueError):
        g.get_lifestyle_behaviors("16-10-2026")


def test_lifestyle_logging_stats(api):
    g, rec = api
    rec.result = {"completionStats": []}
    assert g.get_lifestyle_logging_stats("2026-09-15", "2026-10-16") == {
        "completionStats": []
    }
    assert _last(rec)[1] == (
        "/lifestylelogging-service/behaviours/stats/2026-09-15/2026-10-16"
    )
    g.get_lifestyle_logging_stats("2026-10-16", "2026-10-16")
    assert _last(rec)[1].endswith("/stats/2026-10-16/2026-10-16")


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-09-14", "2026-10-16"),
        ("2026-10-16", "2026-10-15"),
        ("16-10-2026", "2026-10-16"),
        ("2026-10-01", "../x"),
        ("2026-10-01", None),
    ],
)
def test_lifestyle_logging_stats_rejects_bad_ranges(api, start, end):
    g, rec = api
    with pytest.raises(ValueError):
        g.get_lifestyle_logging_stats(start, end)
    assert rec.calls == []


def test_set_tracked_lifestyle_behaviors(writer, monkeypatch):
    g, calls = writer
    g.set_tracked_lifestyle_behaviors([3, "7", 3])
    assert calls[-1][:2] == ("PUT", "/lifestylelogging-service/trackedBehaviours")
    assert calls[-1][2]["json"] == {
        "trackedBehaviours": [3, 7],
        "calendarDate": "2026-10-16",
        "userProfilePk": 4242,
    }
    g.set_tracked_lifestyle_behaviors([], "2026-10-01")
    assert calls[-1][2]["json"]["trackedBehaviours"] == []
    assert calls[-1][2]["json"]["calendarDate"] == "2026-10-01"
    sent = len(calls)
    for bad in ("3", [0], [1.5], [True]):
        with pytest.raises(ValueError):
            g.set_tracked_lifestyle_behaviors(bad)
    g.profile_id = None
    monkeypatch.setattr(g, "_load_social_profile", lambda: None)
    with pytest.raises(GarminConnectConnectionError):
        g.set_tracked_lifestyle_behaviors([3])
    assert len(calls) == sent


@pytest.mark.parametrize(
    "error",
    [
        GarminConnectAuthenticationError("token rejected"),
        GarminConnectTooManyRequestsError("rate limited"),
    ],
)
def test_profile_reload_keeps_auth_and_rate_limit_errors(writer, monkeypatch, error):
    g, calls = writer
    g.profile_id = None

    def fail():
        raise error

    monkeypatch.setattr(g, "_load_social_profile", fail)
    with pytest.raises(type(error)) as exc_info:
        g.set_tracked_lifestyle_behaviors([3])
    assert exc_info.value is error
    assert calls == []


def test_log_lifestyle_behavior(writer, monkeypatch):
    g, calls = writer
    monkeypatch.setattr(g, "now", lambda: datetime(2026, 10, 16, 8, 5, 9, 678900))
    g.log_lifestyle_behavior(12, "2026-10-16")
    assert calls[-1][:2] == ("PUT", "/lifestylelogging-service/dailyLog/12/2026-10-16")
    assert calls[-1][2]["json"] == {
        "logStatus": "YES",
        "updateTimestamp": "2026-10-16T08:05:09.6",
    }
    g.log_lifestyle_behavior(12, "2026-10-16", logged=False)
    assert calls[-1][2]["json"]["logStatus"] == "NO"
    assert "details" not in calls[-1][2]["json"]
    g.log_lifestyle_behavior(12, "2026-10-16", amount=3)
    assert calls[-1][2]["json"]["details"] == [{"amount": 3}]
    g.log_lifestyle_behavior(1, "2026-10-16", sub_type_amounts={1: 2, 3: 25})
    assert calls[-1][2]["json"]["details"] == [
        {"subTypeId": 1, "subTypeName": "", "amount": 2},
        {"subTypeId": 3, "subTypeName": "", "amount": 25},
    ]
    sent = len(calls)
    bad_calls = [
        {"amount": 0},
        {"amount": 26},
        {"amount": 2.0},
        {"amount": True},
        {"sub_type_amounts": {1: 100}},
        {"sub_type_amounts": {}},
        {"sub_type_amounts": {0: 1}},
        {"sub_type_amounts": {1: 1, "1": 2}},
        {"amount": 1, "sub_type_amounts": {1: 1}},
        {"logged": False, "amount": 1},
        {"logged": "yes"},
    ]
    for kwargs in bad_calls:
        with pytest.raises(ValueError):
            g.log_lifestyle_behavior(12, "2026-10-16", **kwargs)
    with pytest.raises(ValueError):
        g.log_lifestyle_behavior(12, "2026/10/16")
    assert len(calls) == sent


def test_clear_lifestyle_behavior_log(writer):
    g, calls = writer
    assert g.clear_lifestyle_behavior_log(12, "2026-10-16") is None
    assert calls[-1][:2] == (
        "DELETE",
        "/lifestylelogging-service/dailyLog/12/2026-10-16",
    )
    with pytest.raises(ValueError):
        g.clear_lifestyle_behavior_log(-1, "2026-10-16")
    assert len(calls) == 1


def test_create_lifestyle_behaviors(writer):
    g, calls = writer
    g.create_lifestyle_behaviors(
        [
            {"name": " Stretching "},
            {"name": "Glasses", "measurement_type": "QUANTITY", "sleep_related": True},
        ]
    )
    assert calls[-1][:2] == ("POST", "/lifestylelogging-service/behaviours/batch")
    assert calls[-1][2]["json"] == [
        {"name": "Stretching", "measurementType": "NONE", "sleepRelated": False},
        {"name": "Glasses", "measurementType": "QUANTITY", "sleepRelated": True},
    ]
    bad_inputs = [
        [],
        {"name": "x"},
        ["x"],
        [{"name": " "}],
        [{"name": "x", "measurement_type": "COUNT"}],
        [{"name": "x", "sleep_related": "no"}],
        [{"name": "x", "measurementType": "NONE"}],
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            g.create_lifestyle_behaviors(bad)
    assert len(calls) == 1


_BEHAVIORS = [
    {
        "behaviourId": 101,
        "name": "Stretching",
        "category": "CUSTOM",
        "measurementType": "NONE",
        "sleepRelated": False,
    },
    {
        "behaviourId": 1,
        "name": "Alcohol",
        "category": "LIFESTYLE",
        "measurementType": "QUANTITY",
        "sleepRelated": False,
    },
]


def test_update_lifestyle_behavior(writer, monkeypatch):
    g, calls = writer
    reads = []

    def fake_get(path, **kw):
        reads.append(path)
        return [dict(b) for b in _BEHAVIORS]

    monkeypatch.setattr(g, "connectapi", fake_get)
    g.update_lifestyle_behavior("101", name="Yoga")
    assert reads == ["/lifestylelogging-service/behaviours/2026-10-16"]
    assert calls[-1][:2] == ("PUT", "/lifestylelogging-service/behaviours/101")
    assert calls[-1][2]["json"] == {
        "name": "Yoga",
        "measurementType": "NONE",
        "sleepRelated": False,
    }
    g.update_lifestyle_behavior(101, measurement_type="QUANTITY", sleep_related=True)
    assert calls[-1][2]["json"] == {
        "name": "Stretching",
        "measurementType": "QUANTITY",
        "sleepRelated": True,
    }
    sent = len(calls)
    with pytest.raises(ValueError):
        g.update_lifestyle_behavior(101)
    with pytest.raises(ValueError, match="not found"):
        g.update_lifestyle_behavior(999, name="x")
    with pytest.raises(ValueError, match="not a custom"):
        g.update_lifestyle_behavior(1, name="x")
    with pytest.raises(ValueError):
        g.update_lifestyle_behavior(101, measurement_type="COUNT")
    with pytest.raises(ValueError, match="name"):
        g.update_lifestyle_behavior(101, name="  ")
    assert len(calls) == sent


def test_update_lifestyle_behavior_keeps_unknown_stored_values(writer, monkeypatch):
    g, calls = writer
    stored = [{**b, "measurementType": "DURATION"} for b in _BEHAVIORS]
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: stored)
    g.update_lifestyle_behavior(101, name="Yoga")
    assert calls[-1][2]["json"] == {
        "name": "Yoga",
        "measurementType": "DURATION",
        "sleepRelated": False,
    }


def test_delete_lifestyle_behaviors(writer, monkeypatch):
    g, calls = writer
    behaviors = [*_BEHAVIORS, {**_BEHAVIORS[0], "behaviourId": 102}]
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: behaviors)
    g.delete_lifestyle_behaviors([101, "102", 101])
    assert calls[-1][:2] == (
        "DELETE",
        "/lifestylelogging-service/behaviours/batchDelete",
    )
    assert calls[-1][2]["json"] == {"ids": [101, 102]}
    for bad in ([], 101, ["x"]):
        with pytest.raises(ValueError):
            g.delete_lifestyle_behaviors(bad)
    # A built-in or unknown id stops the whole call before anything is sent.
    with pytest.raises(ValueError, match="not a custom"):
        g.delete_lifestyle_behaviors([101, 1])
    with pytest.raises(ValueError, match="not found"):
        g.delete_lifestyle_behaviors([999])
    assert len(calls) == 1


def test_set_lifestyle_auto_logging(writer):
    g, calls = writer
    g.set_lifestyle_auto_logging(True)
    assert calls[-1][:2] == (
        "PUT",
        "/userpreference-service/lifestyle.auto-logging.enabled",
    )
    assert calls[-1][2]["json"] == {
        "key": "lifestyle.auto-logging.enabled",
        "value": "true",
    }
    g.set_lifestyle_auto_logging(False)
    assert calls[-1][2]["json"]["value"] == "false"
    with pytest.raises(ValueError):
        g.set_lifestyle_auto_logging("true")
    assert len(calls) == 2
