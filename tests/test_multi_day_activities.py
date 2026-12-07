"""Request-shape tests for the multi-day activity reads.

The client is stubbed, so nothing reaches Garmin. The paths and params match
what the Garmin Connect web app's multi-day activity pages send.
"""

from typing import Any

import pytest

from garminconnect import Garmin, GarminConnectConnectionError

Api = tuple[Garmin, list[tuple[str, dict]]]

_UUID = "8000044d-fde3-4cdc-a296-9449a007ceda"
_M = "/multidayactivity-service/multi-day-activity"
_F = "/fitnessstats-service/activity/multi-day-activity"


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    """Garmin whose reads are recorded; lists and 204s come back empty."""
    g = Garmin()
    g.display_name = "user-uuid"
    reads: list[tuple[str, dict]] = []
    pages: dict[str, list[list[dict]]] = {}

    def connectapi(path: str, **kw: Any) -> Any:
        reads.append((path, kw))
        if path in pages:
            return pages[path].pop(0)
        if path == f"{_F}/lifetime-stats":
            return {"countOfActivities": 1, "stats": {"all": {}}}
        if path == f"{_M}/lifetime-stats":
            return {"count": 1, "days": 5}
        return None

    monkeypatch.setattr(g, "connectapi", connectapi)
    g._test_pages = pages  # type: ignore[attr-defined]
    return g, reads


def test_list_and_details(api: Api) -> None:
    g, reads = api
    assert g.get_multi_day_activities() == []
    g.get_multi_day_activities(start=5, limit=5)
    g.get_multi_day_activity(_UUID)
    assert reads[0] == (f"{_M}/list", {"params": {"start": 0, "limit": 20}})
    assert reads[1][1] == {"params": {"start": 5, "limit": 5}}
    assert reads[2][0] == f"{_M}/{_UUID}"


def test_activities_read_every_page(api: Api) -> None:
    g, reads = api
    path = f"/activitylist-service/activities/multi-day-activity/{_UUID}/user-uuid"
    g._test_pages[path] = [  # type: ignore[attr-defined]
        [{"activityId": i} for i in range(100)],
        [{"activityId": 100}],
    ]
    rows = g.get_multi_day_activity_activities(_UUID)
    assert len(rows) == 101
    assert [kw["params"] for _, kw in reads] == [
        {"start": 0, "limit": 100, "sortOrder": "asc"},
        {"start": 100, "limit": 100, "sortOrder": "asc"},
    ]


def test_map_elevation_and_activity_lookup(api: Api) -> None:
    g, reads = api
    assert g.get_multi_day_activity_map(_UUID) == []
    g.get_multi_day_activity_elevation(_UUID)
    assert g.get_multi_day_activity_for_activity("25291253480") == []
    assert reads[0] == (
        f"{_M}/{_UUID}/activities/mapdetails",
        {"params": {"start": 0, "limit": 100}},
    )
    assert reads[1][0] == f"{_M}/{_UUID}/activities/elevation"
    assert reads[2][0] == f"{_M}/activity/25291253480/user-uuid"


@pytest.mark.parametrize(
    "method", ["get_multi_day_activity_activities", "get_multi_day_activity_map"]
)
def test_paging_cap_raises_instead_of_cutting_off(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    g = Garmin()
    g.display_name = "user-uuid"
    full_page = [{"activityId": i} for i in range(100)]
    monkeypatch.setattr(g, "connectapi", lambda path, **kw: full_page)
    monkeypatch.setattr(
        "garminconnect.api.activities.MAX_PAGINATED_REQUESTS", 3, raising=True
    )
    with pytest.raises(GarminConnectConnectionError, match="full pages"):
        getattr(g, method)(_UUID)


def test_notes_params(api: Api) -> None:
    g, reads = api
    g.get_multi_day_activity_notes(_UUID)
    g.get_multi_day_activity_notes(_UUID, "2026-11-29", "2026-12-03")
    assert reads[0] == (f"{_M}/{_UUID}/daily-notes", {"params": {}})
    assert reads[1][1] == {
        "params": {"startDate": "2026-11-29", "endDate": "2026-12-03"}
    }


@pytest.mark.parametrize(
    ("start", "end", "match"),
    [
        ("2026-11-29", None, "both"),
        ("2026-12-03", "2026-11-29", "after"),
    ],
)
def test_notes_reject_bad_dates(api: Api, start: Any, end: Any, match: str) -> None:
    g, reads = api
    with pytest.raises(ValueError, match=match):
        g.get_multi_day_activity_notes(_UUID, start, end)
    assert reads == []


def test_totals_and_daily_stats_params(api: Api) -> None:
    g, reads = api
    g.get_multi_day_activity_totals(_UUID)
    g.get_multi_day_activity_daily_stats(_UUID, ["duration", "avgHr", "duration"])
    assert reads[0] == (
        f"{_F}/{_UUID}/lifetime-stats/user-uuid",
        {
            "params": {
                "groupByParentActivityType": "false",
                "metric": ["distance", "duration", "elevationGain"],
            }
        },
    )
    assert reads[1] == (
        f"{_F}/{_UUID}/stats/user-uuid",
        {
            "params": {
                "groupByParentActivityType": "true",
                "aggregation": "daily",
                "metric": ["duration", "avgHr"],
            }
        },
    )


def test_lifetime_stats_adds_counts(api: Api) -> None:
    g, reads = api
    stats = g.get_multi_day_activity_lifetime_stats(["calories"])
    assert stats["count"] == 1
    assert stats["days"] == 5
    assert stats["countOfActivities"] == 1
    assert reads[0] == (f"{_F}/lifetime-stats", {"params": {"metric": ["calories"]}})
    assert reads[1][0] == f"{_M}/lifetime-stats"


@pytest.mark.parametrize(
    ("metrics", "match"),
    [
        ([], "non-empty"),
        ("distance", "non-empty"),
        (["pace"], "unknown metrics"),
        ([{"metric": "distance"}], "unknown metrics"),
    ],
)
def test_bad_metrics_send_nothing(api: Api, metrics: Any, match: str) -> None:
    g, reads = api
    with pytest.raises(ValueError, match=match):
        g.get_multi_day_activity_totals(_UUID, metrics)
    with pytest.raises(ValueError, match=match):
        g.get_multi_day_activity_lifetime_stats(metrics)
    assert reads == []


@pytest.mark.parametrize("bad", ["", "not-a-uuid", "../list", None, 117670])
def test_bad_ids_send_nothing(api: Api, bad: Any) -> None:
    g, reads = api
    for method in (
        g.get_multi_day_activity,
        g.get_multi_day_activity_activities,
        g.get_multi_day_activity_map,
        g.get_multi_day_activity_elevation,
        g.get_multi_day_activity_notes,
        g.get_multi_day_activity_totals,
        g.get_multi_day_activity_daily_stats,
    ):
        with pytest.raises(ValueError, match="multi_day_activity_id"):
            method(bad)
    with pytest.raises(ValueError, match="activity_id"):
        g.get_multi_day_activity_for_activity(0)
    assert reads == []


def test_hyphenless_id_is_sent_hyphenated(api: Api) -> None:
    g, reads = api
    g.get_multi_day_activity(_UUID.replace("-", "").upper())
    assert reads[0][0] == f"{_M}/{_UUID}"
