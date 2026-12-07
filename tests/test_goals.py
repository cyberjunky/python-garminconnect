"""Request-shape tests for the goal reads and writes.

The client is stubbed, so nothing reaches Garmin. The bodies match what the
Garmin Connect web app's goals and weight pages send.
"""

from datetime import date
from typing import Any

import pytest

from garminconnect import Garmin

Api = tuple[Garmin, list[tuple[str, str, dict]], list[tuple[str, dict]]]

_GOAL = {
    "id": 4242,
    "name": "Run 50 km",
    "activityType": "running",
    "period": "thirty_days",
    "type": "distance_accumulation",
    "distanceInMeters": 50000.0,
    "durationInSeconds": None,
    "caloriesInKiloCalories": None,
    "numberOfActivities": None,
    "startDate": "2026-12-01",
    "endDate": "2026-12-30",
    "privacy": "private",
}
_WEIGHT_GOAL = {
    "userGoalPk": 3404651201,
    "userGoalType": "WEIGHT_GRAMS",
    "goalValue": 70000.0,
    "startDate": "2026-12-07",
}
_BASE = "/goal-service/goal"


class _Resp:
    status_code = 204
    content = b""

    def json(self) -> Any:
        return None


@pytest.fixture
def state() -> dict[str, Any]:
    """What the stubbed weight-goal read returns."""
    return {"weight": _WEIGHT_GOAL}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]) -> Api:
    """Garmin whose reads return canned data and whose writes are recorded."""
    g = Garmin()
    g.display_name = "user-uuid"
    calls: list[tuple[str, str, dict]] = []
    reads: list[tuple[str, dict]] = []

    def connectapi(path: str, **kw: Any) -> Any:
        reads.append((path, kw))
        if path == f"{_BASE}/goals":
            status = kw["params"]["status"]
            first_page = kw["params"]["start"] == "1"
            return [_GOAL] if status == "past" and first_page else []
        if path == f"{_BASE}/user/WEIGHT_GRAMS/DAILY":
            return state["weight"]
        return {"path": path}

    def rec(method: str) -> Any:
        def fn(kind: str, url: str, **kw: Any) -> Any:
            calls.append((method, url, kw))
            return {"id": 1, **kw["json"]} if kw.get("api") else _Resp()

        return fn

    monkeypatch.setattr(g, "connectapi", connectapi)
    monkeypatch.setattr(g, "today", lambda: date(2026, 12, 7))
    monkeypatch.setattr(g.client, "post", rec("POST"))
    monkeypatch.setattr(g.client, "put", rec("PUT"))
    monkeypatch.setattr(g.client, "delete", rec("DELETE"))
    return g, calls, reads


def test_get_effective_goal_uses_the_dashed_type(api: Api) -> None:
    g, _, reads = api
    g.get_effective_goal("floors_climbed", "2026-12-01")
    g.get_effective_goal("WEIGHT_GRAMS")
    assert reads[0][0] == f"{_BASE}/user/effective/floors-climbed/2026-12-01"
    assert reads[1][0] == f"{_BASE}/user/effective/WEIGHT_GRAMS/2026-12-07"


def test_get_effective_goal_rejects_a_bad_date(api: Api) -> None:
    g, _, reads = api
    with pytest.raises(ValueError, match="cdate"):
        g.get_effective_goal("STEPS", "12/01/2026")
    assert reads == []


def test_get_user_goal_path(api: Api) -> None:
    g, _, reads = api
    g.get_user_goal("steps", "seven_days")
    assert reads[0][0] == f"{_BASE}/user/STEPS/SEVEN_DAYS"


def test_get_user_goal_rejects_an_unknown_period(api: Api) -> None:
    g, _, reads = api
    with pytest.raises(ValueError, match="tracking_period"):
        g.get_user_goal("STEPS", "MONTHLY")
    assert reads == []


def test_delete_weight_goal_deletes_the_current_goal(api: Api) -> None:
    g, calls, _ = api
    assert g.delete_weight_goal() is None
    assert calls == [("DELETE", f"{_BASE}/user/3404651201", {})]


def test_delete_weight_goal_without_a_goal_sends_nothing(
    api: Api, state: dict[str, Any]
) -> None:
    g, calls, _ = api
    state["weight"] = {}
    with pytest.raises(ValueError, match="no weight goal"):
        g.delete_weight_goal()
    assert calls == []


def test_create_goal_body(api: Api) -> None:
    g, calls, _ = api
    g.create_goal("  Run 50 km ", "DISTANCE_ACCUMULATION", 50000, "thirty_days")
    method, url, kw = calls[0]
    assert (method, url) == ("POST", f"{_BASE}/goal")
    assert kw["api"] is True
    assert kw["json"] == {
        "name": "Run 50 km",
        "activityType": "all",
        "period": "thirty_days",
        "type": "distance_accumulation",
        "startDate": "2026-12-07",
        "durationInSeconds": None,
        "distanceInMeters": 50000,
        "caloriesInKiloCalories": None,
        "numberOfActivities": None,
        "privacy": "public",
    }


def test_create_goal_count_target_is_a_whole_number(api: Api) -> None:
    g, calls, _ = api
    g.create_goal("Rides", "count_accumulation", 12.0, "annual", "2027-01-01")
    assert calls[0][2]["json"]["numberOfActivities"] == 12
    assert isinstance(calls[0][2]["json"]["numberOfActivities"], int)
    with pytest.raises(ValueError, match="whole number"):
        g.create_goal("Rides", "count_accumulation", 2.5, "annual")
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"name": ""}, "name"),
        ({"name": "x" * 50}, "at most 49"),
        ({"goal_type": "pace"}, "goal_type"),
        ({"target": 0}, "target"),
        ({"target": True}, "target"),
        ({"period": "weekly"}, "period"),
        ({"period": "one_month", "start_date": "2026-12-07"}, "1st"),
        ({"start_date": "07-12-2026"}, "start_date"),
        ({"activity_type": "run ning"}, "activity_type"),
        ({"activity_type": None}, "activity_type"),
    ],
)
def test_create_goal_rejects_bad_fields(
    api: Api, kwargs: dict[str, Any], match: str
) -> None:
    g, calls, _ = api
    args: dict[str, Any] = {
        "name": "Goal",
        "goal_type": "duration_accumulation",
        "target": 3600,
        "period": "seven_days",
    }
    args.update(kwargs)
    with pytest.raises(ValueError, match=match):
        g.create_goal(**args)
    assert calls == []


def test_create_goal_one_month_on_the_first(api: Api) -> None:
    g, calls, _ = api
    g.create_goal(
        "Cycling December",
        "energy_accumulation",
        5000,
        "one_month",
        "2026-12-01",
        activity_type="Cycling",
    )
    body = calls[0][2]["json"]
    assert body["activityType"] == "cycling"
    assert body["caloriesInKiloCalories"] == 5000
    assert body["startDate"] == "2026-12-01"


def test_update_goal_merges_the_stored_goal(api: Api) -> None:
    g, calls, reads = api
    assert g.update_goal("4242", target=60000) is None
    method, url, kw = calls[0]
    assert (method, url) == ("PUT", f"{_BASE}/goal/4242")
    assert "api" not in kw
    assert kw["json"] == {
        "name": "Run 50 km",
        "activityType": "running",
        "period": "thirty_days",
        "type": "distance_accumulation",
        "startDate": "2026-12-01",
        "durationInSeconds": None,
        "distanceInMeters": 60000,
        "caloriesInKiloCalories": None,
        "numberOfActivities": None,
        "id": 4242,
        "privacy": "private",
    }
    # The goal was found in the past goals, after active and future.
    statuses = [kw["params"]["status"] for _, kw in reads]
    assert statuses[0] == "active"
    assert "past" in statuses


def test_update_goal_changes_type_with_its_target(api: Api) -> None:
    g, calls, _ = api
    g.update_goal(4242, goal_type="duration_accumulation", target=7200)
    body = calls[0][2]["json"]
    assert body["type"] == "duration_accumulation"
    assert body["durationInSeconds"] == 7200
    assert body["distanceInMeters"] is None


def test_update_goal_type_without_target_sends_nothing(api: Api) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match="target is required"):
        g.update_goal(4242, goal_type="duration_accumulation")
    assert calls == []


def test_update_goal_same_type_keeps_the_stored_target(api: Api) -> None:
    g, calls, _ = api
    g.update_goal(4242, goal_type=" Distance_Accumulation ", name="New name")
    body = calls[0][2]["json"]
    assert body["name"] == "New name"
    assert body["type"] == "distance_accumulation"
    assert body["distanceInMeters"] == 50000.0


def test_update_goal_rejects_a_bad_start_date(api: Api) -> None:
    g, calls, reads = api
    with pytest.raises(ValueError, match="start_date"):
        g.update_goal(4242, start_date="tomorrow")
    assert calls == []
    assert reads == []


def test_update_unknown_goal_sends_nothing(api: Api) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match="goal 7 not found"):
        g.update_goal(7, name="New name")
    assert calls == []


def test_delete_goal(api: Api) -> None:
    g, calls, _ = api
    assert g.delete_goal(4242) is None
    assert calls == [("DELETE", f"{_BASE}/goal/4242", {})]


def test_delete_unknown_goal_sends_nothing(api: Api) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match="not found"):
        g.delete_goal(7)
    assert calls == []


@pytest.mark.parametrize("bad_id", [0, -1, "abc", True])
def test_goal_ids_are_validated(api: Api, bad_id: Any) -> None:
    g, calls, reads = api
    with pytest.raises(ValueError, match="goal_id"):
        g.delete_goal(bad_id)
    with pytest.raises(ValueError, match="goal_id"):
        g.update_goal(bad_id, name="x")
    assert calls == []
    assert reads == []


def test_set_daily_goal_still_uses_the_dashed_type(api: Api) -> None:
    g, calls, _ = api
    g.set_daily_goal("FLOORS_CLIMBED", 10, "2026-12-07")
    assert calls[0][1] == f"{_BASE}/user/effective/floors-climbed/2026-12-07"
