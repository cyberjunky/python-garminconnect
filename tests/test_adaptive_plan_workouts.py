"""Request-shape tests for the adaptive-plan (Garmin Coach) workout reads.

The client is stubbed, so nothing reaches Garmin.
"""

from typing import Any

import pytest

from garminconnect import Garmin
from garminconnect.exceptions import GarminConnectConnectionError

_W = "/workout-service"
_WORKOUT_UUID = "0f8fad5b-d9cb-469f-a165-70867728950e"
_ADAPTIVE_ROW = {
    "scheduledWorkoutId": None,
    "workoutId": None,
    "workoutUuid": _WORKOUT_UUID,
    "workoutName": "Threshold Run",
    "scheduleDate": "2026-12-31",
    "tpType": None,
    "fbtAdaptivePlanId": 42,
}
_SELF_ROW = {
    "scheduledWorkoutId": 2361290,
    "workoutId": 2361290,
    "workoutUuid": None,
    "workoutName": "Easy Run",
    "scheduleDate": "2026-12-31",
    "tpType": None,
    "fbtAdaptivePlanId": None,
}


class _Resp:
    status_code = 200
    content = b"{}"

    def __init__(self, payload: Any) -> None:
        self._payload = payload

    def json(self) -> Any:
        return self._payload


@pytest.fixture
def garmin() -> Garmin:
    return Garmin()


def test_adaptive_plan_workouts_query_and_filter(
    garmin: Garmin, monkeypatch: pytest.MonkeyPatch
):
    calls: list[dict[str, Any]] = []
    response = {
        "data": {
            "workoutScheduleSummariesScalar": [
                _ADAPTIVE_ROW,
                _SELF_ROW,
                {**_ADAPTIVE_ROW, "isRestDay": True},
                "unexpected",
            ]
        }
    }

    def query(body: dict[str, Any]) -> dict[str, Any]:
        calls.append(body)
        return response

    monkeypatch.setattr(garmin, "query_garmin_graphql", query)

    workouts = garmin.get_scheduled_adaptive_plan_workouts("2026-12-28", "2027-01-03")

    assert calls == [
        {
            "query": 'query{workoutScheduleSummariesScalar(startDate:"2026-12-28", endDate:"2027-01-03")}'
        }
    ]
    assert workouts == [_ADAPTIVE_ROW, {**_ADAPTIVE_ROW, "isRestDay": True}]


def test_adaptive_plan_workouts_posts_to_graphql_gateway(
    garmin: Garmin, monkeypatch: pytest.MonkeyPatch
):
    posts: list[tuple[str, str, dict]] = []

    def post(kind: str, url: str, **kw: Any) -> _Resp:
        posts.append((kind, url, kw))
        return _Resp(
            {"data": {"workoutScheduleSummariesScalar": [_ADAPTIVE_ROW, _SELF_ROW]}}
        )

    monkeypatch.setattr(garmin.client, "post", post)

    assert garmin.get_scheduled_adaptive_plan_workouts("2026-12-28", "2027-01-03") == [
        _ADAPTIVE_ROW
    ]
    assert len(posts) == 1
    kind, url, kw = posts[0]
    assert kind == "connectapi"
    assert url == garmin.garmin_graphql_endpoint
    assert kw["json"]["query"].startswith("query{workoutScheduleSummariesScalar(")


@pytest.mark.parametrize(
    ("start", "end", "match"),
    [
        ("2027-01-03", "2026-12-28", "after"),
        ("12/28/2026", "2027-01-03", "start"),
        ("2026-12-28", "2027-01-03T00:00:00", "end"),
    ],
)
def test_adaptive_plan_workouts_rejects_bad_dates(
    garmin: Garmin,
    monkeypatch: pytest.MonkeyPatch,
    start: str,
    end: str,
    match: str,
):
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no request should be sent")

    monkeypatch.setattr(garmin, "query_garmin_graphql", fail)
    with pytest.raises(ValueError, match=match):
        garmin.get_scheduled_adaptive_plan_workouts(start, end)


def test_adaptive_plan_workouts_raises_on_graphql_errors(
    garmin: Garmin, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        garmin,
        "query_garmin_graphql",
        lambda query: {"errors": [{"message": "Unauthorized"}]},
    )
    with pytest.raises(GarminConnectConnectionError, match="Unauthorized"):
        garmin.get_scheduled_adaptive_plan_workouts("2026-12-28", "2027-01-03")


@pytest.mark.parametrize(
    "response",
    [
        None,
        {},
        {"data": None},
        {"data": [_ADAPTIVE_ROW]},
        {"data": "nope"},
        {"data": {"workoutScheduleSummariesScalar": None}},
        {"data": {"workoutScheduleSummariesScalar": "nope"}},
    ],
)
def test_adaptive_plan_workouts_raises_on_missing_data(
    garmin: Garmin, monkeypatch: pytest.MonkeyPatch, response: Any
):
    monkeypatch.setattr(garmin, "query_garmin_graphql", lambda query: response)
    with pytest.raises(
        GarminConnectConnectionError, match="No scheduled adaptive plan workouts"
    ):
        garmin.get_scheduled_adaptive_plan_workouts("2026-12-28", "2027-01-03")


def test_get_adaptive_workout_reads_by_uuid(
    garmin: Garmin, monkeypatch: pytest.MonkeyPatch
):
    reads: list[tuple[str, dict]] = []

    def connectapi(path: str, **kw: Any) -> Any:
        reads.append((path, kw))
        return {"workoutUuid": _WORKOUT_UUID, "workoutName": "Threshold Run"}

    monkeypatch.setattr(garmin, "connectapi", connectapi)

    assert garmin.get_adaptive_workout(_WORKOUT_UUID) == {
        "workoutUuid": _WORKOUT_UUID,
        "workoutName": "Threshold Run",
    }
    assert reads == [(f"{_W}/fbt-adaptive/{_WORKOUT_UUID}", {})]


@pytest.mark.parametrize(
    "workout_uuid",
    ["", "not-a-uuid", "0f8fad5b-d9cb-469f-a165-70867728950e-extra", 123],
)
def test_get_adaptive_workout_rejects_bad_uuid(
    garmin: Garmin,
    monkeypatch: pytest.MonkeyPatch,
    workout_uuid: Any,
):
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no request should be sent")

    monkeypatch.setattr(garmin, "connectapi", fail)
    with pytest.raises(ValueError, match="workout_uuid"):
        garmin.get_adaptive_workout(workout_uuid)
