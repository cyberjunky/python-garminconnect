"""Offline tests for keyring-backed authentication, without real credentials."""

import json
import sys
from unittest.mock import Mock, patch

import pytest

from garminconnect import Garmin, GarminConnectAuthenticationError
from garminconnect.token_store import KeyringTokenStore


@pytest.fixture
def backend(monkeypatch, tmp_path):
    """Replace the OS keyring and point the fallback at a forbidden directory."""
    target = tmp_path / "forbidden"
    monkeypatch.setenv("GARMINTOKENS", str(target))
    native = Mock()
    native.get_password.return_value = None
    monkeypatch.setattr("garminconnect.token_store._native_keyring", lambda: native)
    yield native
    assert not target.exists()


@pytest.fixture
def api(monkeypatch):
    """Do not contact Garmin during either credential or cached login."""
    garmin = Garmin("user@example.org", "example")
    monkeypatch.setattr(garmin, "_load_profile_and_settings", Mock())

    def sign_in(*args, **kwargs):
        garmin.client.di_token = "initial"  # noqa: S105
        garmin.client.di_refresh_token = "first"  # noqa: S105
        return None, None

    monkeypatch.setattr(garmin.client, "login", Mock(side_effect=sign_in))
    return garmin


def test_keyring_login_resume_and_logout(api, backend):
    store = KeyringTokenStore("work")
    api.login(store)
    backend.set_password.assert_called_once_with(
        "garminconnect", "work", api.client.dumps()
    )
    saved = backend.set_password.call_args.args[2]
    assert json.loads(saved)["di_refresh_token"] == "first"  # noqa: S105
    assert "example" not in saved
    backend.get_password.return_value = saved

    other = Garmin()
    with (
        patch.object(other, "_load_profile_and_settings"),
        patch.object(other.client, "login") as login,
        patch.object(other.client, "_token_expires_soon", return_value=False),
    ):
        other.login(store)
        login.assert_not_called()
    assert other.client.dumps() == saved
    other.logout()
    backend.delete_password.assert_called_once_with("garminconnect", "work")
    assert not other.client.is_authenticated


def test_cached_refresh_rotates_keyring_entry(api, backend):
    def rotate():
        api.client.di_refresh_token = "second"  # noqa: S105

    backend.get_password.return_value = json.dumps(
        {"di_token": "old", "di_refresh_token": "first"}
    )
    with (
        patch.object(api.client, "_token_expires_soon", return_value=True),
        patch.object(api.client, "_refresh_di_token", side_effect=rotate),
    ):
        api.login(KeyringTokenStore("home", service="test"))
    backend.set_password.assert_called_once_with("test", "home", api.client.dumps())
    assert (
        json.loads(backend.set_password.call_args.args[2])["di_refresh_token"]  # noqa: S105
        == "second"
    )


def test_rejected_cache_replaced(api, backend):
    backend.get_password.return_value = json.dumps({"di_token": "stale"})
    api._load_profile_and_settings.side_effect = [
        GarminConnectAuthenticationError("rejected"),
        None,
    ]
    api.login(KeyringTokenStore("home"))
    backend.set_password.assert_called_once_with(
        "garminconnect", "home", api.client.dumps()
    )


def test_deferred_mfa_saves_only_after_success(api, backend):
    api.return_on_mfa = True
    finish = api.client.login.side_effect
    api.client.login.side_effect = None
    api.client.login.return_value = ("needs_mfa", {})
    api.login(KeyringTokenStore("home"))
    backend.set_password.assert_not_called()
    api.client._mfa_pending = True
    with pytest.raises(GarminConnectAuthenticationError, match="already in progress"):
        api.login(KeyringTokenStore("other"))
    with patch.object(api.client, "resume_login", side_effect=finish):
        api.resume_login({}, "123456")
    backend.set_password.assert_called_once_with(
        "garminconnect", "home", api.client.dumps()
    )


def test_no_keyring_dependency(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "keyring", None)
    with pytest.raises(ImportError, match=r"garminconnect\[keyring\]"):
        KeyringTokenStore("home")


def test_locked_keyring_does_not_trigger_login(api, backend):
    backend.get_password.side_effect = RuntimeError("locked")
    with pytest.raises(RuntimeError, match="locked"):
        api.login(KeyringTokenStore("home"))
    api.client.login.assert_not_called()


def test_keyring_data_cannot_redirect_to_file(api, backend):
    backend.get_password.return_value = "/some/path"
    with pytest.raises(GarminConnectAuthenticationError):
        api.login(KeyringTokenStore("home"))
    api.client.login.assert_not_called()


def test_initial_write_failure_is_visible(api, backend):
    backend.set_password.side_effect = RuntimeError("locked")
    with pytest.raises(RuntimeError, match="locked"):
        api.login(KeyringTokenStore("home"))
    assert api.password is None


def test_refresh_write_failure_warns_without_secrets(api, backend, caplog):
    api.login(KeyringTokenStore("home"))
    backend.set_password.side_effect = RuntimeError("sensitive details")
    with patch.object(api.client, "_refresh_di_token"):
        api.client._refresh_session()
    assert "Could not save refreshed tokens" in caplog.text
    assert "sensitive details" not in caplog.text


def test_logout_missing_entry(api, backend):
    api.logout(KeyringTokenStore("missing"))
    backend.delete_password.assert_not_called()


def test_restored_mfa_cannot_replace_previous_entry(api, backend):
    api.login(KeyringTokenStore("previous"))
    backend.set_password.reset_mock()
    state = {
        "domain": "garmin.com",
        "flow": "ios",
        "method": "email",
        "login_params": {},
        "post_headers": {},
        "service_url": None,
        "csrf_token": None,
        "impersonate": None,
        "cookies": [],
    }
    with (
        patch.object(api.client, "_complete_mfa"),
        patch.object(api.client, "_verify_token", return_value=True),
    ):
        api.resume_login(state, "123456")
    api.client._persist_tokens()
    backend.set_password.assert_not_called()


def test_inline_login_detaches_previous_keyring(api, backend):
    api.login(KeyringTokenStore("previous"))
    backend.set_password.reset_mock()
    api.login(json.dumps({"di_token": "unrelated"}))
    api.client._persist_tokens()
    backend.set_password.assert_not_called()


def test_invalid_mfa_state_preserves_active_store(api, backend):
    api.login(KeyringTokenStore("previous"))
    backend.set_password.reset_mock()
    with pytest.raises(GarminConnectAuthenticationError, match="same is_cn"):
        api.resume_login({"domain": "garmin.cn"}, "123456")
    assert api.client.is_authenticated
    api.client._persist_tokens()
    backend.set_password.assert_called_once_with(
        "garminconnect", "previous", api.client.dumps()
    )


@pytest.mark.parametrize("explicit", [False, True])
def test_logout_can_retry_locked_store(api, backend, explicit):
    store = KeyringTokenStore("personal")
    api.login(store)
    backend.get_password.return_value = api.client.dumps()
    backend.delete_password.side_effect = [RuntimeError("locked"), None]
    with pytest.raises(RuntimeError, match="locked"):
        api.logout(store if explicit else None)
    assert not api.client.is_authenticated
    api.logout()
    assert backend.delete_password.call_count == 2
    backend.delete_password.assert_called_with("garminconnect", "personal")
    assert api.client._tokenstore_path is None


def test_windows_rejected_before_login(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="unsupported on Windows"):
        KeyringTokenStore("home")


def test_large_session_round_trip(api, backend):
    api.login(KeyringTokenStore("home"))
    api.client.di_token = "a" * 3000
    api.client.di_refresh_token = "b" * 1500
    api.client._persist_tokens()
    backend.get_password.return_value = backend.set_password.call_args.args[2]
    assert KeyringTokenStore("home").load() == api.client.dumps()


@pytest.mark.parametrize("stage", ["login", "mfa", "refresh"])
def test_web_only_session_preserves_store(api, backend, caplog, stage):
    def web_only(*args, **kwargs):
        api.client.jwt_web = "private-cookie"
        api.client.di_token = None
        api.client.di_refresh_token = None
        return None, None

    store = KeyringTokenStore("home")
    if stage == "login":
        api.client.login.side_effect = web_only
        api.login(store)
    else:
        api.client._tokenstore_path = store
        if stage == "mfa":
            api.client._mfa_pending = True
            with patch.object(api.client, "resume_login", side_effect=web_only):
                api.resume_login({}, "123456")
        else:
            web_only()
            api.client._persist_tokens()
    assert api.client.is_authenticated
    backend.set_password.assert_not_called()
    assert "no DI token" in caplog.text
    assert "private-cookie" not in caplog.text
