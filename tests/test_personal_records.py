"""Request-shape tests for the personal-record writes and reads.

The client is stubbed, so nothing reaches Garmin. The bodies match what the
Garmin Connect web app's personal records page sends.
"""

from datetime import date
from typing import Any

import pytest

from garminconnect import Garmin

Api = tuple[Garmin, list[tuple[str, str, dict]], list[tuple[str, dict]]]

_TYPES = [
    {"id": 3, "key": "pr.label.5k.run", "visible": True, "sport": "RUNNING"},
    {"id": 12, "key": "pr.label.steps.best.day", "visible": True, "sport": "STEPS"},
    {
        "id": 27,
        "key": "pr.label.activeseconds.best.day",
        "visible": False,
        "sport": "STEPS",
    },
    {
        "id": 28,
        "key": "pr.label.max.rep.weight.bench_press",
        "visible": True,
        "sport": "TRAINING",
    },
]
_CANDIDATES = [
    {
        "id": 3091392314,
        "typeId": 28,
        "status": "CANDIDATE",
        "activityId": 25291253764,
        "value": 60000.0,
        "prStartTimeGmt": 1794852000000,
    }
]
_RECORDS = [{"id": 3091392064, "typeId": 9, "status": "ACCEPTED", "value": 32.4}]
_BASE = "/personalrecord-service"


class _Resp:
    status_code = 200

    def __init__(self, body: Any) -> None:
        self._body = body
        self.content = b"{}" if body is not None else b""

    def json(self) -> Any:
        return self._body


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    """Garmin whose reads return canned data and whose writes are recorded."""
    g = Garmin()
    g.display_name = "user-uuid"
    calls: list[tuple[str, str, dict]] = []
    reads: list[tuple[str, dict]] = []

    def connectapi(path: str, **kw: Any) -> Any:
        reads.append((path, kw))
        if "/personalrecordtype/prtypes/" in path:
            return _TYPES
        if "/personalrecordcandidate/" in path:
            return _CANDIDATES
        if "/personalrecord/prs/" in path:
            return _RECORDS
        return []

    def rec(method: str) -> Any:
        def fn(kind: str, url: str, **kw: Any) -> Any:
            calls.append((method, url, kw))
            return kw.get("json") if kw.get("api") else _Resp(None)

        return fn

    monkeypatch.setattr(g, "connectapi", connectapi)
    monkeypatch.setattr(g.client, "post", rec("POST"))
    monkeypatch.setattr(g.client, "put", rec("PUT"))
    monkeypatch.setattr(g.client, "delete", rec("DELETE"))
    monkeypatch.setattr(
        "garminconnect.api.achievements._utc_today", lambda: date(2026, 12, 7)
    )
    return g, calls, reads


def test_candidates_for_activity(api: Api) -> None:
    g, _, reads = api
    g.get_personal_record_candidates_for_activity("25291253764")
    assert reads[-1][0] == f"{_BASE}/personalrecordcandidate/activity/25291253764"
    with pytest.raises(ValueError):
        not_an_id: Any = 1.5
        g.get_personal_record_candidates_for_activity(not_an_id)


def test_add_personal_record(api: Api) -> None:
    g, calls, _ = api
    g.add_personal_record(3, 1500, "2026-12-01")
    method, url, kw = calls[-1]
    assert (method, url) == ("POST", f"{_BASE}/personalrecord")
    # Midnight UTC of the day, in milliseconds, as the web app sends it.
    assert kw["json"] == {"value": 1500, "typeId": 3, "prStartTimeGmt": 1796083200000}
    g.add_personal_record("28", 82500.5, "2026-12-07")
    assert calls[-1][2]["json"]["typeId"] == 28


@pytest.mark.parametrize(
    ("args", "match"),
    [
        ((3, 0, "2026-12-01"), "value"),
        ((3, -5, "2026-12-01"), "value"),
        ((3, True, "2026-12-01"), "value"),
        ((3, float("nan"), "2026-12-01"), "value"),
        ((3, 1500, "2026-12-08"), "today"),
        ((3, 1500, "1969-12-31"), "1970"),
        ((3, 1500, "2026-13-01"), "record_date"),
        ((99, 1500, "2026-12-01"), "not found"),
        ((12, 20000, "2026-12-01"), "can't be added by hand"),
        ((0, 1500, "2026-12-01"), "type_id"),
    ],
)
def test_add_personal_record_refuses_bad_input(
    api: Api, args: tuple, match: str
) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match=match):
        g.add_personal_record(*args)
    assert calls == []


def test_accept_candidate_sends_it_back_without_its_id(api: Api) -> None:
    g, calls, _ = api
    out = g.accept_personal_record_candidate(3091392314)
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", f"{_BASE}/personalrecord/")
    assert kw["json"] == {**_CANDIDATES[0], "id": None}
    assert out["id"] is None
    # The stored candidate is left as read.
    assert _CANDIDATES[0]["id"] == 3091392314


def test_delete_candidate(api: Api) -> None:
    g, calls, _ = api
    assert g.delete_personal_record_candidate("3091392314") is None
    assert calls[-1][:2] == (
        "DELETE",
        f"{_BASE}/personalrecordcandidate/v2/3091392314",
    )


@pytest.mark.parametrize(
    "method", ["accept_personal_record_candidate", "delete_personal_record_candidate"]
)
def test_unknown_candidate_sends_nothing(api: Api, method: str) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match="not found"):
        getattr(g, method)(1)
    with pytest.raises(ValueError):
        getattr(g, method)("x")
    assert calls == []


def test_delete_personal_record(api: Api) -> None:
    g, calls, reads = api
    assert g.delete_personal_record(3091392064) is None
    assert calls[-1][:2] == ("DELETE", f"{_BASE}/personalrecord/v2/3091392064")
    # The id is checked against current and earlier records.
    assert reads[-1][1]["params"] == {"includeHistory": "true"}


def test_delete_unknown_personal_record_sends_nothing(api: Api) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError, match="not found"):
        g.delete_personal_record(42)
    with pytest.raises(ValueError):
        g.delete_personal_record(-1)
    assert calls == []


def test_set_personal_record_type_visible(api: Api) -> None:
    g, calls, _ = api
    g.set_personal_record_type_visible(27, True)
    method, url, kw = calls[-1]
    assert (method, url) == ("PUT", f"{_BASE}/personalrecordtype/27")
    assert kw["json"] == {**_TYPES[2], "visible": True}
    g.set_personal_record_type_visible(3, False)
    assert calls[-1][2]["json"]["visible"] is False
    assert _TYPES[2]["visible"] is False


@pytest.mark.parametrize(("type_id", "visible"), [(27, "true"), (27, 1), (99, True)])
def test_set_personal_record_type_visible_refuses_bad_input(
    api: Api, type_id: int, visible: Any
) -> None:
    g, calls, _ = api
    with pytest.raises(ValueError):
        g.set_personal_record_type_visible(type_id, visible)
    assert calls == []
