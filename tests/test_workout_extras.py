"""Request-shape tests for the workout schedule reads and strength benchmarks.

The client is stubbed, so nothing reaches Garmin. The bodies match what the
Garmin Connect web app's benchmark dialog sends.
"""

from typing import Any

import pytest

from garminconnect import Garmin

Api = tuple[Garmin, list[tuple[str, str, dict]], list[tuple[str, dict]]]

_W = "/workout-service"
_SAVED = {
    "id": 2361284,
    "benchmarkKey": "BARBELL_BENCH_PRESS",
    "benchmarkCategoryKey": "BENCH_PRESS",
    "reps": 5,
    "maxWeight": 60.0,
    "oneRepMax": 70.0,
    "weightUnit": {"unitId": 8, "unitKey": "kilogram", "factor": 1000.0},
}
_BENCHMARKS = [
    _SAVED,
    {"benchmarkKey": "BARBELL_SHRUG", "benchmarkCategoryKey": "SHRUG"},
]


class _Resp:
    status_code = 204
    content = b""

    def json(self) -> Any:
        return None


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    """Garmin whose reads return canned data and whose writes are recorded."""
    g = Garmin()
    calls: list[tuple[str, str, dict]] = []
    reads: list[tuple[str, dict]] = []

    def connectapi(path: str, **kw: Any) -> Any:
        reads.append((path, kw))
        if path == f"{_W}/benchmarks":
            return _BENCHMARKS
        return {"path": path}

    def rec(method: str) -> Any:
        def fn(kind: str, url: str, **kw: Any) -> Any:
            calls.append((method, url, kw))
            return 2361290 if kw.get("api") else _Resp()

        return fn

    monkeypatch.setattr(g, "connectapi", connectapi)
    monkeypatch.setattr(g.client, "post", rec("POST"))
    monkeypatch.setattr(g.client, "put", rec("PUT"))
    monkeypatch.setattr(g.client, "delete", rec("DELETE"))
    return g, calls, reads


def test_sport_reads(api: Api) -> None:
    g, _, reads = api
    g.get_workout_sports()
    g.get_workout_sport_type_counts()
    assert [path for path, _ in reads] == [
        f"{_W}/workout/types/sport",
        f"{_W}/workouts/sport-types/count",
    ]


def test_schedule_summary_params(api: Api) -> None:
    g, _, reads = api
    g.get_workout_schedule_summary()
    g.get_workout_schedule_summary("2026-12-01", "2026-12-31")
    assert reads[0] == (f"{_W}/schedule/summary", {"params": {}})
    assert reads[1][1] == {
        "params": {"startDate": "2026-12-01", "endDate": "2026-12-31"}
    }


@pytest.mark.parametrize(
    ("start", "end", "match"),
    [
        ("2026-12-01", None, "both"),
        (None, "2026-12-31", "both"),
        ("2026-12-31", "2026-12-01", "after"),
        ("12/01/2026", "2026-12-31", "start"),
    ],
)
def test_schedule_summary_rejects_bad_dates(
    api: Api, start: Any, end: Any, match: str
) -> None:
    g, _, reads = api
    with pytest.raises(ValueError, match=match):
        g.get_workout_schedule_summary(start, end)
    assert reads == []


def test_export_schedule_params(api: Api) -> None:
    g, _, reads = api
    g.export_workout_schedule()
    g.export_workout_schedule("2026-12-01")
    g.export_workout_schedule("2026-12-01", "2026-12-10")
    assert [kw["params"] for _, kw in reads] == [
        {},
        {"startDate": "2026-12-01"},
        {"startDate": "2026-12-01", "endDate": "2026-12-10"},
    ]
    assert reads[0][0] == f"{_W}/schedule/export/JSON"


def test_export_schedule_needs_start_with_end(api: Api) -> None:
    g, _, reads = api
    with pytest.raises(ValueError, match="start is required"):
        g.export_workout_schedule(end="2026-12-10")
    assert reads == []


def test_set_new_benchmark_posts_the_web_body(api: Api) -> None:
    g, calls, _ = api
    assert g.set_strength_benchmark("barbell_shrug", 100.04, 90, reps=3) == 2361290
    method, url, kw = calls[0]
    assert (method, url, kw["api"]) == ("POST", f"{_W}/benchmarks", True)
    assert kw["json"] == {
        "benchmarkKey": "BARBELL_SHRUG",
        "benchmarkCategoryKey": "SHRUG",
        "maxWeight": 90.0,
        "reps": 3,
        "oneRepMax": 100.0,
        "weightUnit": {"unitKey": "kilogram"},
        "linkedBenchmarkExercises": [
            {"exerciseKey": "BARBELL_SHRUG", "categoryKey": "SHRUG"}
        ],
    }


def test_set_saved_benchmark_puts_to_its_id(api: Api) -> None:
    g, calls, _ = api
    assert g.set_strength_benchmark("BARBELL_BENCH_PRESS", 165, unit="Pound") is None
    method, url, kw = calls[0]
    assert (method, url) == ("PUT", f"{_W}/benchmarks/2361284")
    assert "api" not in kw
    assert kw["json"]["oneRepMax"] == 165.0
    assert kw["json"]["maxWeight"] == 165.0
    assert kw["json"]["reps"] == 1
    assert kw["json"]["weightUnit"] == {"unitKey": "pound"}


def test_saved_benchmark_keeps_its_unit(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    g, calls, _ = api
    pound = {**_SAVED, "weightUnit": {"unitKey": "pound"}}
    monkeypatch.setattr(g, "get_strength_benchmarks", lambda: [pound])
    g.set_strength_benchmark("BARBELL_BENCH_PRESS", 230)
    assert calls[0][2]["json"]["weightUnit"] == {"unitKey": "pound"}


@pytest.mark.parametrize(
    ("unit_system", "expected"),
    [
        ("statute_us", "pound"),
        ("statute_uk", "pound"),
        ("metric", "kilogram"),
        (None, "kilogram"),
    ],
)
def test_new_benchmark_unit_follows_the_account(
    api: Api, unit_system: Any, expected: str
) -> None:
    g, calls, _ = api
    g.unit_system = unit_system
    g.set_strength_benchmark("BARBELL_SHRUG", 100)
    assert calls[0][2]["json"]["weightUnit"] == {"unitKey": expected}


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"benchmark_key": "SQUAT_JUMP"}, "not a strength benchmark"),
        ({"benchmark_key": ""}, "benchmark_key"),
        ({"one_rep_max": 0}, "one_rep_max"),
        ({"one_rep_max": 0.04}, "between 0.1"),
        ({"one_rep_max": 454}, "453.5"),
        ({"one_rep_max": 1000, "unit": "pound"}, "999.9"),
        ({"one_rep_max": True}, "one_rep_max"),
        ({"max_weight": -1}, "max_weight"),
        ({"reps": 0}, "reps"),
        ({"reps": 5}, "max_weight with reps"),
        ({"unit": "stone"}, "unit"),
        ({"one_rep_max": 100, "max_weight": 100.2}, "more than one_rep_max"),
    ],
)
def test_set_benchmark_rejects_bad_input(
    api: Api, kwargs: dict[str, Any], match: str
) -> None:
    g, calls, _ = api
    args: dict[str, Any] = {"benchmark_key": "BARBELL_SHRUG", "one_rep_max": 100}
    args.update(kwargs)
    with pytest.raises(ValueError, match=match):
        g.set_strength_benchmark(**args)
    assert calls == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"one_rep_max": 0},
        {"one_rep_max": float("nan")},
        {"max_weight": -1},
        {"reps": 3},
    ],
)
def test_bad_benchmark_numbers_send_no_request_at_all(
    api: Api, kwargs: dict[str, Any]
) -> None:
    g, calls, reads = api
    args: dict[str, Any] = {"benchmark_key": "BARBELL_SHRUG", "one_rep_max": 100}
    args.update(kwargs)
    with pytest.raises(ValueError):
        g.set_strength_benchmark(**args)
    assert calls == [] and reads == []


def test_delete_saved_benchmark(api: Api) -> None:
    g, calls, _ = api
    assert g.delete_strength_benchmark("barbell_bench_press") is None
    assert calls == [("DELETE", f"{_W}/benchmarks/2361284", {})]


def test_delete_unsaved_benchmark_sends_nothing(api: Api) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match="no benchmark is saved"):
        g.delete_strength_benchmark("BARBELL_SHRUG")
    with pytest.raises(ValueError, match="not a strength benchmark"):
        g.delete_strength_benchmark("PLANK")
    assert calls == []
