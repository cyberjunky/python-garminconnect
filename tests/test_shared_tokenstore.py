"""Several clients sharing one tokenstore, as separate processes would.

A refresh returns a new refresh token. The fake Garmin here is strict: it accepts
only the newest one, so a client holding an older pair can no longer refresh.
"""

import base64
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from garminconnect import client as client_mod
from garminconnect.exceptions import GarminConnectConnectionError


def _jwt(
    serial: int, ttl: int = 86400, guid: str | None = "user-a", **claims: Any
) -> str:
    """Build a token; a higher ``serial`` was issued later."""

    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    now = int(time.time())
    claims = {"iat": now + serial, "exp": now + ttl, "garmin_guid": guid, **claims}
    return f"{part({'alg': 'RS256'})}.{part(claims)}.sig"


def _response(status: int, data: dict[str, Any] | None = None) -> MagicMock:
    resp = MagicMock(status_code=status, ok=status < 400, text="")
    resp.json.return_value = data or {}
    return resp


class FakeGarmin:
    """Accepts only the newest access and refresh token, and rotates both."""

    def __init__(self) -> None:
        self.serial = 0
        self.access = _jwt(0)
        self.refresh = "refresh-0"
        self.rejected = 0

    def token_post(
        self, _client_id: str, _accept: str, data: dict[str, str]
    ) -> MagicMock:
        if data["refresh_token"] != self.refresh:
            self.rejected += 1
            return _response(400)
        self.serial += 1
        self.access = _jwt(self.serial)
        self.refresh = f"refresh-{self.serial}"
        return _response(
            200, {"access_token": self.access, "refresh_token": self.refresh}
        )

    def api(
        self, _method: str, _url: str, headers: dict[str, str], **_kwargs: Any
    ) -> MagicMock:
        if headers["Authorization"] != f"Bearer {self.access}":
            return _response(401)
        return _response(200, {"ok": True})


@pytest.fixture
def garmin() -> FakeGarmin:
    return FakeGarmin()


@pytest.fixture
def store(tmp_path: Path, garmin: FakeGarmin) -> Path:
    _write(tmp_path, garmin.access, garmin.refresh)
    return tmp_path


@pytest.fixture
def new_client(
    store: Path, garmin: FakeGarmin, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., client_mod.Client]:
    def make(load: bool = True) -> client_mod.Client:
        c = client_mod.Client(verify_login=False)
        monkeypatch.setattr(c, "_di_token_post", garmin.token_post)
        c._api_session = MagicMock()
        c._api_session.request.side_effect = garmin.api
        if load:
            c.load(str(store))
        return c

    return make


def _write(store: Path, token: str | None, refresh_token: str | None) -> None:
    (store / "garmin_tokens.json").write_text(
        json.dumps(
            {
                "di_token": token,
                "di_refresh_token": refresh_token,
                "di_client_id": "client",
            }
        )
    )


def test_recovers_after_another_client_rotated_the_tokens(new_client, garmin):
    server, cron = new_client(), new_client()
    cron._refresh_session()

    assert server.connectapi("/x") == {"ok": True}
    assert server.di_refresh_token == "refresh-1"
    # It used the stored pair: no spent token sent, no second rotation.
    assert (garmin.serial, garmin.rejected) == (1, 0)


def test_clients_can_keep_taking_turns(new_client, garmin):
    a, b = new_client(), new_client()
    for client, other in ((a, b), (b, a), (a, b)):
        client._refresh_session()
        assert other.connectapi("/x") == {"ok": True}
    assert garmin.rejected == 0


def test_refreshes_when_the_store_has_nothing_newer(new_client, garmin, store):
    c = new_client()
    c._refresh_session()
    assert garmin.serial == 1
    saved = json.loads((store / "garmin_tokens.json").read_text())
    assert saved["di_refresh_token"] == "refresh-1"


def test_stored_tokens_about_to_expire_are_refreshed(new_client, garmin, store):
    c = new_client()
    garmin.refresh = "refresh-5"
    garmin.serial = 5
    _write(store, _jwt(5, ttl=60), "refresh-5")
    c._refresh_session()
    assert c.di_refresh_token == "refresh-6"


def test_lost_race_is_recovered(new_client, garmin, monkeypatch):
    """Another client refreshes after our store check, before our request."""
    loser, winner = new_client(), new_client()
    loser.di_token = _jwt(0, ttl=60)

    def post(*args: Any) -> MagicMock:
        winner._refresh_session()
        return garmin.token_post(*args)

    monkeypatch.setattr(loser, "_di_token_post", post)
    assert loser.connectapi("/x") == {"ok": True}
    assert garmin.rejected == 1


def test_older_store_is_not_adopted_during_a_credential_login(new_client):
    """login() sets the store path before the store has the new tokens."""
    c = new_client()
    path = c._tokenstore_path
    c._clear_auth_state()
    c._tokenstore_path = path
    c.di_token, c.di_refresh_token, c.di_client_id = _jwt(9), "fresh", "client"
    assert not c._adopt_stored_tokens()
    assert c.di_refresh_token == "fresh"


def test_old_tokens_saved_back_are_not_adopted(new_client, garmin, store):
    """Another process that never refreshed dumps the pair it loaded."""
    server, other = new_client(), new_client()
    server._refresh_session()
    other.dump(str(store))
    garmin.access = "server's access token expired"
    assert server.connectapi("/x") == {"ok": True}
    assert garmin.rejected == 0


@pytest.mark.parametrize("iat", [None, "soon", [], {}])
def test_tokens_without_a_usable_issue_time_are_not_adopted(new_client, store, iat):
    c = new_client()
    _write(store, _jwt(1, iat=iat), "refresh-unknown")
    assert not c._adopt_stored_tokens()
    assert c.di_refresh_token == "refresh-0"


def test_another_accounts_tokens_are_ignored(new_client, store):
    c = new_client()
    _write(store, _jwt(1, guid="user-b"), "refresh-b")
    assert not c._adopt_stored_tokens()
    assert c.di_refresh_token == "refresh-0"


@pytest.mark.parametrize(
    "content", ["", "{half", "[]", "{}", '{"di_token": "only-this"}']
)
def test_unusable_store_falls_back_to_a_refresh(new_client, garmin, store, content):
    c = new_client()
    (store / "garmin_tokens.json").write_text(content)
    c._refresh_session()
    assert garmin.serial == 1
    assert c.di_refresh_token == "refresh-1"


def test_deleted_store_falls_back_to_a_refresh(new_client, store):
    c = new_client()
    (store / "garmin_tokens.json").unlink()
    c._refresh_session()
    assert c.di_refresh_token == "refresh-1"


def test_still_reports_401_when_nothing_works(new_client, garmin):
    c = new_client()
    garmin.access, garmin.refresh = _jwt(7), "revoked-elsewhere"
    with pytest.raises(GarminConnectConnectionError, match="401"):
        c.connectapi("/x")
