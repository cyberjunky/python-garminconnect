"""Request-shape tests for the course reads.

The client is stubbed, so nothing reaches Garmin. The paths and params match
what the Garmin Connect web app's course pages send.
"""

from typing import Any

import pytest

from garminconnect import Garmin

Api = tuple[Garmin, list[tuple[str, dict]]]

_C = "/course-service/course"
_BOX = {"north": 52.4, "south": 52.33, "east": 4.95, "west": 4.83}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    """Garmin whose reads are recorded; every read answers None (a 204)."""
    g = Garmin()
    reads: list[tuple[str, dict]] = []

    def connectapi(path: str, **kw: Any) -> Any:
        reads.append((path, kw))
        return None

    monkeypatch.setattr(g, "connectapi", connectapi)
    return g, reads


def test_course_paths(api: Api) -> None:
    g, reads = api
    assert g.get_course_lines("12") == []
    assert g.get_course_climbs(12.0) == []
    g.get_course_metadata(12)
    g.get_course_demands(12)
    assert [r[0] for r in reads] == [
        f"{_C}/12/lines",
        f"{_C}/climbs/onroute/12",
        f"{_C}/metadata/12",
        f"{_C}/12/demands",
    ]


def test_pace_band_and_power_guide_summaries(api: Api) -> None:
    g, reads = api
    assert g.get_pace_band_summaries(7) == []
    assert g.get_power_guides() == []
    assert g.get_power_guides("7") == []
    assert reads == [
        ("/course-service/pacebands/summaries", {"params": {"courseId": 7}}),
        ("/v1/powerguidances/summaries", {"params": None}),
        ("/v1/powerguidances/summaries", {"params": {"courseId": 7}}),
    ]


@pytest.mark.parametrize(
    "method",
    [
        "get_course_lines",
        "get_course_climbs",
        "get_course_metadata",
        "get_course_demands",
        "get_course_onroute_features",
        "get_pace_band_summaries",
    ],
)
@pytest.mark.parametrize("bad", [0, -1, 1.5, "x", True, None])
def test_bad_course_id_sends_nothing(api: Api, method: str, bad: Any) -> None:
    g, reads = api
    with pytest.raises(ValueError):
        getattr(g, method)(bad)
    assert reads == []


def test_bad_power_guide_course_id_sends_nothing(api: Api) -> None:
    g, reads = api
    with pytest.raises(ValueError):
        g.get_power_guides(0)
    assert reads == []


def test_onroute_features_flags(api: Api) -> None:
    g, reads = api
    g.get_course_onroute_features(5)
    g.get_course_onroute_features(5, climbs=False, high_traffic_sections=False)
    assert reads[0] == (
        f"{_C}/5/onroute-features",
        {
            "params": {
                "fetchClimbs": "true",
                "fetchHazards": "true",
                "fetchUnpavedSections": "true",
                "fetchHighTrafficSections": "true",
            }
        },
    )
    assert reads[1][1]["params"] == {
        "fetchClimbs": "false",
        "fetchHazards": "true",
        "fetchUnpavedSections": "true",
        "fetchHighTrafficSections": "false",
    }


@pytest.mark.parametrize(
    "kwargs",
    [
        {"climbs": 1},
        {"hazards": "yes"},
        {
            "climbs": False,
            "hazards": False,
            "unpaved_sections": False,
            "high_traffic_sections": False,
        },
    ],
)
def test_onroute_features_bad_flags_send_nothing(
    api: Api, kwargs: dict[str, Any]
) -> None:
    g, reads = api
    with pytest.raises(
        ValueError, match=next(iter(kwargs)) if len(kwargs) == 1 else "at least one"
    ):
        g.get_course_onroute_features(5, **kwargs)
    assert reads == []


def test_search_minimal(api: Api) -> None:
    g, reads = api
    g.search_courses(**_BOX)
    assert reads == [(f"{_C}/search", {"params": {**_BOX, "size": 20}})]


def test_search_with_every_filter(api: Api) -> None:
    g, reads = api
    g.search_courses(
        **_BOX,
        size=5,
        start=10,
        course_types=["running", "road_biking"],
        min_distance=10000,
        max_distance=50000.5,
        min_ascent=0,
        max_ascent=300,
        name="  park loop ",
    )
    assert reads[0][1]["params"] == {
        **_BOX,
        "size": 5,
        "start": 10,
        "minDistance": 1000000,
        "maxDistance": 5000050,
        "minAscent": 0,
        "maxAscent": 30000,
        "courseNameFilter": "park loop",
        "courseType": ["RUNNING", "ROAD_BIKING"],
    }


def test_search_leaves_out_start_zero_and_empty_types(api: Api) -> None:
    g, reads = api
    g.search_courses(**_BOX, start=0, course_types=[])
    assert reads[0][1]["params"] == {**_BOX, "size": 20}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"north": 91},
        {"south": float("nan")},
        {"east": 181},
        {"west": "4.8"},
        {"north": True},
        {"north": 52.0, "south": 52.0},
        {"north": 52.0, "south": 53.0},
        {"size": 0},
        {"size": 2.5},
        {"start": -1},
        {"min_distance": -1},
        {"max_ascent": float("inf")},
        {"min_distance": 2000, "max_distance": 1000},
        {"min_ascent": 300, "max_ascent": 100},
        {"name": ""},
        {"name": 5},
        {"course_types": "running"},
        {"course_types": ["running", "x-y"]},
        {"course_types": [3]},
    ],
)
def test_search_bad_input_sends_nothing(api: Api, kwargs: dict[str, Any]) -> None:
    g, reads = api
    with pytest.raises(ValueError):
        g.search_courses(**{**_BOX, **kwargs})
    assert reads == []
