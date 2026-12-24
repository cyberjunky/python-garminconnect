"""A refresh token Garmin refuses must surface as an authentication error.

Before, a refused refresh was only logged at debug level, so every later call
failed with ``API Error 401`` until the process restarted. All in-process: the
API session and the token endpoint are patched, nothing reaches Garmin.
"""

import json
import logging
from unittest.mock import patch

import pytest
from requests import Response

import garminconnect
from garminconnect import client as client_mod
from garminconnect.exceptions import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
)


class _TokenResp:
    def __init__(self, status, body="TOKEN-ENDPOINT-BODY-CANARY"):
        self.status_code = status
        self.ok = status < 400
        self.text = body

    def json(self):
        return {"access_token": "new-access", "refresh_token": "new-refresh"}


def _api_resp(status, payload=None):
    resp = Response()
    resp.status_code = status
    resp._content = json.dumps(payload or {}).encode()
    return resp


def _client():
    c = client_mod.Client(verify_login=False)
    c.di_token = "old-access"
    c.di_refresh_token = "old-refresh"
    c.di_client_id = "client"
    return c


@pytest.mark.parametrize("status", [400, 401, 403])
def test_401_with_rejected_refresh_raises_auth_error(status):
    c = _client()
    with (
        patch.object(c, "_token_expires_soon", return_value=False),
        patch.object(c, "_http_post", return_value=_TokenResp(status)),
        patch.object(c._api_session, "request", return_value=_api_resp(401)) as api,
        pytest.raises(GarminConnectAuthenticationError, match="rejected the token"),
    ):
        c.connectapi("/userprofile-service/socialProfile")
    assert api.call_count == 1  # no pointless retry with the dead token


def test_401_with_transient_refresh_failure_keeps_old_behavior():
    """A 5xx from the token endpoint may pass; the request is retried once."""
    c = _client()
    with (
        patch.object(c, "_token_expires_soon", return_value=False),
        patch.object(c, "_http_post", return_value=_TokenResp(503)),
        patch.object(c._api_session, "request", return_value=_api_resp(401)) as api,
        pytest.raises(GarminConnectConnectionError, match="API Error 401"),
    ):
        c.connectapi("/userprofile-service/socialProfile")
    assert api.call_count == 2


def test_rejected_refresh_ahead_of_expiry_keeps_the_working_token():
    """A refresh made because the token expires soon must not break a call
    the current token still answers.
    """
    c = _client()
    with (
        patch.object(c, "_token_expires_soon", return_value=True),
        patch.object(c, "_http_post", return_value=_TokenResp(400)),
        patch.object(c._api_session, "request", return_value=_api_resp(200, {"ok": 1})),
    ):
        assert c.connectapi("/userprofile-service/socialProfile") == {"ok": 1}
    assert c.di_token == "old-access"


def test_successful_refresh_after_401_retries_with_new_token():
    c = _client()
    with (
        patch.object(c, "_token_expires_soon", return_value=False),
        patch.object(c, "_http_post", return_value=_TokenResp(200)),
        patch.object(c, "_extract_client_id_from_jwt", return_value=None),
        patch.object(
            c._api_session,
            "request",
            side_effect=[_api_resp(401), _api_resp(200, {"ok": 1})],
        ) as api,
    ):
        assert c.connectapi("/userprofile-service/socialProfile") == {"ok": 1}
    assert c.di_token == "new-access"
    first, retry = (call.kwargs["headers"] for call in api.call_args_list)
    assert first["Authorization"] == "Bearer old-access"
    assert retry["Authorization"] == "Bearer new-access"


def test_refresh_failure_never_logs_the_response_body(caplog):
    c = _client()
    with (
        patch.object(c, "_http_post", return_value=_TokenResp(400)),
        caplog.at_level(logging.DEBUG, logger="garminconnect"),
    ):
        c._refresh_session()
    assert "TOKEN-ENDPOINT-BODY-CANARY" not in caplog.text
    assert "400" in caplog.text


def test_garmin_api_call_surfaces_the_auth_error():
    g = garminconnect.Garmin(retry_attempts=0)
    g.client.di_token = "old-access"
    g.client.di_refresh_token = "old-refresh"
    g.client.di_client_id = "client"
    with (
        patch.object(g.client, "_token_expires_soon", return_value=False),
        patch.object(g.client, "_http_post", return_value=_TokenResp(400)),
        patch.object(g.client._api_session, "request", return_value=_api_resp(401)),
        pytest.raises(GarminConnectAuthenticationError, match="rejected the token"),
    ):
        g.connectapi("/userprofile-service/socialProfile")


def test_profile_load_treats_rejected_refresh_as_rejection():
    """Not a transient error: no retries, and login() can fall back."""
    g = garminconnect.Garmin()
    err = GarminConnectAuthenticationError("Garmin rejected the token refresh")
    with (
        patch.object(g.client, "connectapi", side_effect=err) as api,
        pytest.raises(GarminConnectAuthenticationError),
    ):
        g._load_social_profile()
    assert api.call_count == 1


def test_login_with_rejected_refresh_falls_back_to_credentials(tmp_path):
    g = garminconnect.Garmin("e@x.com", "pw")
    err = GarminConnectAuthenticationError("Garmin rejected the token refresh")
    profile = {"displayName": "user", "fullName": "U", "profileId": 1}
    settings = {"userData": {"measurementSystem": "metric"}}
    with (
        patch.object(g.client, "load"),
        patch.object(g.client, "_token_expires_soon", return_value=False),
        patch.object(g.client, "connectapi", side_effect=[err, profile, settings]),
        patch.object(g.client, "login", return_value=(None, None)) as chain,
        patch.object(g.client, "dump"),
    ):
        g.login(str(tmp_path / "tokens"))
    chain.assert_called_once()
    assert g.display_name == "user"


def test_verify_token_counts_a_rejected_refresh_as_rejection():
    """Through the real helper: login must try the next strategy instead of
    accepting a token the API rejects and that cannot be refreshed."""
    c = _client()
    with (
        patch.object(c, "_token_expires_soon", return_value=False),
        patch.object(c, "_http_post", return_value=_TokenResp(400)),
        patch.object(c._api_session, "request", return_value=_api_resp(401)),
    ):
        assert c._verify_token() is False
    assert c._last_rejection_status == 401


def test_verify_token_keeps_token_when_refresh_fails_transiently():
    """A 401, then a 5xx from the token endpoint: not a rejection, so the
    request is retried and the token is kept when the retry works."""
    c = _client()
    with (
        patch.object(c, "_token_expires_soon", return_value=False),
        patch.object(c, "_http_post", return_value=_TokenResp(503)) as refresh,
        patch.object(
            c._api_session,
            "request",
            side_effect=[_api_resp(401), _api_resp(200, {"displayName": "x"})],
        ) as api,
    ):
        assert c._verify_token() is True
    assert refresh.call_count == 1
    assert api.call_count == 2
    assert c.di_token == "old-access"


def test_display_name_reload_keeps_the_auth_error():
    """A call that must reload the profile surfaces the rejected refresh as
    an authentication error, not a connection error."""
    g = garminconnect.Garmin()
    g.display_name = None
    err = GarminConnectAuthenticationError("Garmin rejected the token refresh")
    with (
        patch.object(g.client, "connectapi", side_effect=err),
        pytest.raises(GarminConnectAuthenticationError),
    ):
        g._require_display_name()


def test_late_401_retries_with_the_token_another_thread_refreshed():
    """A 401 for a token that was replaced meanwhile needs no refresh."""
    c = _client()
    sent = []

    def request(_method, _url, headers, **_kwargs):
        sent.append(headers["Authorization"])
        if len(sent) == 1:
            c.di_token = "other-thread-access"  # refreshed while in flight
            return _api_resp(401)
        return _api_resp(200, {"ok": 1})

    with (
        patch.object(c, "_token_expires_soon", return_value=False),
        patch.object(c, "_http_post", return_value=_TokenResp(400)) as refresh,
        patch.object(c._api_session, "request", side_effect=request),
    ):
        assert c.connectapi("/userprofile-service/socialProfile") == {"ok": 1}
    refresh.assert_not_called()
    assert sent == ["Bearer old-access", "Bearer other-thread-access"]
