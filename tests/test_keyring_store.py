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
    with patch.object(api.client, "resume_login", return_value=(None, None)):
        api.resume_login({"domain": "garmin.com"}, "123456")
    backend.set_password.assert_not_called()


def test_inline_login_detaches_previous_keyring(api, backend):
    api.login(KeyringTokenStore("previous"))
    backend.set_password.reset_mock()
    api.login(json.dumps({"di_token": "unrelated"}))
    api.client._persist_tokens()
    backend.set_password.assert_not_called()
