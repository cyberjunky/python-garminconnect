"""Mock-based unit tests for Garmin Connect API wrapper.

Unlike ``tests/test_garmin.py`` — which uses ``pytest-vcr`` cassettes recorded
against a real Garmin account — these tests mock ``Garmin.connectapi`` directly.
That lets us verify parameter validation, URL construction, and response
handling on the Python side without any network access, credentials, or
cassette maintenance.

Each test focuses on one of the following:
    * date / numeric parameter validation (``_validate_*`` helpers)
    * URL path or query parameter construction
    * response pass-through / transformation

Run with:

    python -m pytest tests/test_garmin_unit.py -v
"""

import base64
import io
import json
import logging
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import call, patch

import pytest
import requests
from requests import Response, Session
from requests.cookies import create_cookie

import garminconnect
from garminconnect import client as client_mod

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def garmin() -> garminconnect.Garmin:
    """Return a Garmin instance with no network access.

    A display name is pre-populated so methods that interpolate it into URLs
    (``get_user_summary``, ``get_personal_record``, ...) can be exercised
    without calling ``login()``.
    """
    g = garminconnect.Garmin("test@example.com", "password")
    g.display_name = "test-display"
    g.full_name = "Test User"
    g.unit_system = "metric"
    return g


# ---------------------------------------------------------------------------
# Client construction / domain validation
# ---------------------------------------------------------------------------


class TestClientConstruction:
    """Constructor should reject unsafe configuration values."""

    def test_rejects_arbitrary_domain(self):
        """Arbitrary domains would redirect credentials to attacker-controlled hosts."""
        with pytest.raises(ValueError, match="Invalid domain"):
            client_mod.Client(domain="evil.com")

    @pytest.mark.parametrize("domain", ["garmin.com", "garmin.cn"])
    def test_accepts_official_domains(self, domain: str):
        c = client_mod.Client(domain=domain, verify_login=False)
        assert c.domain == domain
        assert c._sso == f"https://sso.{domain}"


# ---------------------------------------------------------------------------
# Date validation tests (rejects bad input on many methods)
# ---------------------------------------------------------------------------


class TestDateValidation:
    """``_validate_date_format`` should reject non-strings and malformed dates."""

    @pytest.mark.parametrize(
        "method_name",
        [
            "get_hrv_data",
            "get_training_readiness",
            "get_morning_training_readiness",
            "get_stress_data",
            "get_max_metrics",
            "get_fitnessage_data",
            "get_training_status",
            "get_respiration_data",
            "get_spo2_data",
            "get_intensity_minutes_data",
            "get_user_summary",
        ],
    )
    def test_rejects_malformed_date_string(
        self, garmin: garminconnect.Garmin, method_name: str
    ):
        method = getattr(garmin, method_name)
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            method("not-a-date")

    @pytest.mark.parametrize(
        "method_name",
        [
            "get_hrv_data",
            "get_training_readiness",
            "get_stress_data",
            "get_max_metrics",
            "get_fitnessage_data",
            "get_training_status",
        ],
    )
    def test_rejects_non_string_date(
        self, garmin: garminconnect.Garmin, method_name: str
    ):
        method = getattr(garmin, method_name)
        with pytest.raises(ValueError, match="must be a string"):
            method(20260315)

    def test_rejects_impossible_calendar_date(self, garmin: garminconnect.Garmin):
        # Format matches YYYY-MM-DD regex but Feb 30 is not a real date.
        with pytest.raises(ValueError, match="invalid cdate"):
            garmin.get_hrv_data("2026-02-30")


# ---------------------------------------------------------------------------
# URL construction tests
# ---------------------------------------------------------------------------


class TestUrlConstruction:
    """Verify path / query params are threaded through to connectapi correctly."""

    def test_get_hrv_data_builds_url_with_date(self, garmin: garminconnect.Garmin):
        payload = {"hrvSummary": {"weeklyAvg": 42}}
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_hrv_data("2026-03-15")

        mock.assert_called_once()
        url = mock.call_args[0][0]
        assert url.endswith("/hrv-service/hrv/2026-03-15")
        assert result == payload

    def test_get_training_readiness_builds_url_with_date(
        self, garmin: garminconnect.Garmin
    ):
        payload = [{"score": 88, "inputContext": "AFTER_WAKEUP_RESET"}]
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_training_readiness("2026-03-15")

        url = mock.call_args[0][0]
        assert "/metrics-service/metrics/trainingreadiness/2026-03-15" in url
        assert result == payload

    def test_get_heart_rate_zones_builds_url(self, garmin: garminconnect.Garmin):
        payload = [{"sport": "RUNNING", "zone1Floor": 120}]
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_heart_rate_zones()

        mock.assert_called_once_with("/biometric-service/heartRateZones")
        assert result == payload

    def test_get_power_zones_builds_all_sports_url(self, garmin: garminconnect.Garmin):
        payload = [{"sport": "CYCLING", "zone1Floor": 100}]
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_power_zones()

        mock.assert_called_once_with("/biometric-service/powerZones/sports/all")
        assert result == payload

    def test_get_power_zones_for_sport_normalizes_sport_key(
        self, garmin: garminconnect.Garmin
    ):
        payload = {"sport": "CROSS_COUNTRY_SKIING", "zone1Floor": 100}
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_power_zones_for_sport(" cross_country_skiing ")

        mock.assert_called_once_with(
            "/biometric-service/powerZones/sport/CROSS_COUNTRY_SKIING"
        )
        assert result == payload

    @pytest.mark.parametrize("sport", ["", "   ", "cycling/running", 123, None])
    def test_get_power_zones_for_sport_rejects_invalid_keys(
        self, garmin: garminconnect.Garmin, sport: object
    ):
        with pytest.raises(ValueError, match="sport must"):
            garmin.get_power_zones_for_sport(sport)  # type: ignore[arg-type]

    def test_get_stress_data_builds_url_with_date(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value={"avgStress": 25}) as mock:
            garmin.get_stress_data("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/wellness-service/wellness/dailyStress/2026-03-15")

    def test_get_max_metrics_repeats_date_in_path(self, garmin: garminconnect.Garmin):
        # get_max_metrics uses the same date twice: /{cdate}/{cdate}
        with patch.object(garmin, "connectapi", return_value={"vo2Max": 55}) as mock:
            garmin.get_max_metrics("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith(
            "/metrics-service/metrics/maxmet/daily/2026-03-15/2026-03-15"
        )

    def test_get_functional_threshold_power_range_builds_cycling_url(
        self, garmin: garminconnect.Garmin
    ):
        payload = [{"series": "cycling", "value": 255}]
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_functional_threshold_power_range(
                "2025-06-01", "2025-06-30", sport=" cycling "
            )

        mock.assert_called_once_with(
            "/biometric-service/stats/functionalThresholdPower/range/2025-06-01/2025-06-30",
            params={
                "sport": "CYCLING",
                "aggregation": "daily",
                "aggregationStrategy": "LATEST",
            },
        )
        assert result == payload

    def test_get_functional_threshold_power_range_builds_url_with_weekly_aggregation(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            garmin.get_functional_threshold_power_range(
                "2025-06-01",
                "2025-06-30",
                sport="RUNNING",
                aggregation="weekly",
            )

        assert mock.call_args.kwargs["params"]["sport"] == "RUNNING"
        assert mock.call_args.kwargs["params"]["aggregation"] == "weekly"

    @pytest.mark.parametrize(
        ("start", "end", "sport", "aggregation", "message"),
        [
            (
                "2025-06-30",
                "2025-06-01",
                "CYCLING",
                "daily",
                "start date cannot be after end date",
            ),
            ("2025-06-01", "2025-06-30", "cycling/running", "daily", "sport must"),
            ("2025-06-01", "2025-06-30", "CYCLING", "hourly", "aggregation"),
        ],
    )
    def test_get_functional_threshold_power_range_validates_parameters(
        self,
        garmin: garminconnect.Garmin,
        start: str,
        end: str,
        sport: str,
        aggregation: str,
        message: str,
    ):
        with pytest.raises(ValueError, match=message):
            garmin.get_functional_threshold_power_range(
                start, end, sport=sport, aggregation=aggregation
            )

    def test_get_lactate_threshold_rejects_inverted_range(
        self, garmin: garminconnect.Garmin
    ):
        with (
            patch.object(garmin, "connectapi") as mock_connectapi,
            patch.object(
                garmin,
                "get_functional_threshold_power_range",
                side_effect=ValueError("start date cannot be after end date"),
            ) as mock_ftp,
            pytest.raises(ValueError, match="start date cannot be after end date"),
        ):
            garmin.get_lactate_threshold(
                latest=False,
                start_date="2025-06-30",
                end_date="2025-06-01",
            )

        mock_ftp.assert_called_once_with(
            "2025-06-30",
            "2025-06-01",
            sport="RUNNING",
            aggregation="daily",
        )
        mock_connectapi.assert_not_called()

    def test_get_fitnessage_data_builds_url_with_date(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"chronologicalAge": 30}
        ) as mock:
            garmin.get_fitnessage_data("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/fitnessage-service/fitnessage/2026-03-15")

    def test_get_training_status_builds_url_with_date(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"status": "productive"}
        ) as mock:
            garmin.get_training_status("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith(
            "/metrics-service/metrics/trainingstatus/aggregated/2026-03-15"
        )

    def test_get_respiration_data_builds_url_with_date(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"avgSleepRespirationValue": 13.5}
        ) as mock:
            garmin.get_respiration_data("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/wellness-service/wellness/daily/respiration/2026-03-15")

    def test_get_spo2_data_builds_url_with_date(self, garmin: garminconnect.Garmin):
        with patch.object(
            garmin, "connectapi", return_value={"averageSpO2": 96}
        ) as mock:
            garmin.get_spo2_data("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/wellness-service/wellness/daily/spo2/2026-03-15")

    def test_get_spo2_data_normalizes_last_seven_days_avg(
        self, garmin: garminconnect.Garmin
    ):
        payload = {"lastSevenDaysAvgSpO2": "94.42857142857143"}
        with patch.object(garmin, "connectapi", return_value=payload):
            result = garmin.get_spo2_data("2026-03-15")

        assert result["lastSevenDaysAvgSpO2"] == 94.42857142857143
        assert isinstance(result["lastSevenDaysAvgSpO2"], float)

    def test_get_intensity_minutes_builds_url_with_date(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"weeklyGoal": 150}
        ) as mock:
            garmin.get_intensity_minutes_data("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/wellness-service/wellness/daily/im/2026-03-15")

    def test_get_user_summary_uses_display_name_and_calendar_date(
        self, garmin: garminconnect.Garmin
    ):
        payload = {"totalKilocalories": 2500, "activeKilocalories": 600}
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_user_summary("2026-03-15")

        url = mock.call_args[0][0]
        params = mock.call_args.kwargs["params"]
        assert url.endswith(
            f"/usersummary-service/usersummary/daily/{garmin.display_name}"
        )
        assert params == {"calendarDate": "2026-03-15"}
        assert result == payload

    def test_get_personal_record_uses_display_name(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value=[{"id": 1}]) as mock:
            garmin.get_personal_record()

        url = mock.call_args[0][0]
        assert url.endswith(
            f"/personalrecord-service/personalrecord/prs/{garmin.display_name}"
        )

    def test_get_device_settings_builds_url_with_device_id(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value={"alarms": []}) as mock:
            garmin.get_device_settings("3271234567")

        url = mock.call_args[0][0]
        assert url.endswith(
            "/device-service/deviceservice/device-info/settings/3271234567"
        )

    def test_get_gear_builds_url_with_profile_number(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value=[{"gearId": 1}]) as mock:
            garmin.get_gear("98765")

        url = mock.call_args[0][0]
        assert url.endswith("/gear-service/gear/filterGear")
        assert mock.call_args.kwargs["params"] == {"userProfilePk": "98765"}

    def test_get_lactate_threshold_latest_passes_power_sport_in_params(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin,
            "connectapi",
            side_effect=[
                [{"value": 250}],
                [
                    {
                        "speed": 12,
                        "heartRate": 160,
                        "userProfilePK": 12345,
                        "version": 1,
                        "calendarDate": "2026-03-15",
                        "sequence": 1,
                    }
                ],
            ],
        ) as mock:
            garmin.get_lactate_threshold(latest=True)

        assert mock.call_count == 2
        power_call = mock.call_args_list[0]
        assert "/powerToWeight/latest/" in power_call[0][0]
        assert "?sport" not in power_call[0][0]
        assert power_call.kwargs["params"] == {"sport": "Running"}

    def test_get_all_day_events_builds_url_with_params(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"calendarEvents": []}
        ) as mock:
            garmin.get_all_day_events("2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/wellness-service/wellness/dailyEvents")
        assert mock.call_args.kwargs["params"] == {"calendarDate": "2026-03-15"}

    def test_require_display_name_url_encodes_special_chars(
        self, garmin: garminconnect.Garmin
    ):
        garmin.display_name = "../admin?user#x"
        encoded = garmin._require_display_name()
        assert "../" not in encoded
        assert "%2F" in encoded
        assert "%3F" in encoded
        assert "%23" in encoded

    def test_require_display_name_raises_when_reload_fails(
        self, garmin: garminconnect.Garmin
    ):
        garmin.display_name = None
        with (
            patch.object(garmin.client, "connectapi", side_effect=Exception("boom")),
            patch("garminconnect.time.sleep"),
            pytest.raises(
                garminconnect.GarminConnectConnectionError, match="social profile"
            ),
        ):
            garmin._require_display_name()

    def test_require_display_name_reloads_profile_when_not_set(
        self, garmin: garminconnect.Garmin
    ):
        garmin.display_name = None
        with patch.object(
            garmin.client, "connectapi", return_value={"displayName": "a b"}
        ):
            assert garmin._require_display_name() == "a%20b"
        assert garmin.display_name == "a b"

    def test_load_social_profile_retries_when_display_name_missing(
        self, garmin: garminconnect.Garmin
    ):
        with (
            patch.object(
                garmin.client, "connectapi", side_effect=[{}, {"displayName": "x"}]
            ) as mock,
            patch("garminconnect.time.sleep"),
        ):
            garmin._load_social_profile()
        assert garmin.display_name == "x"
        assert garmin.profile_id is None
        assert mock.call_count == 2

    def test_load_social_profile_falls_back_to_username_after_retries(
        self, garmin: garminconnect.Garmin
    ):
        garmin.display_name = None
        with (
            patch.object(
                garmin.client,
                "connectapi",
                side_effect=[{}, {"displayName": 123}, {"displayName": " "}],
            ) as mock,
            patch("garminconnect.time.sleep"),
        ):
            garmin._load_social_profile()
        assert garmin.display_name == "test@example.com"
        assert mock.call_count == 3

    def test_load_social_profile_stores_integer_profile_id(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin.client,
            "connectapi",
            return_value={
                "displayName": "x",
                "fullName": "X",
                "profileId": 99,
            },
        ):
            garmin._load_social_profile()
        assert garmin.profile_id == 99
        assert garmin.full_name == "X"

    def test_load_social_profile_raises_without_dict_response(
        self, garmin: garminconnect.Garmin
    ):
        garmin.display_name = None
        with (
            patch.object(garmin.client, "connectapi", side_effect=[None, "x", []]),
            patch("garminconnect.time.sleep"),
            pytest.raises(garminconnect.GarminConnectAuthenticationError),
        ):
            garmin._load_social_profile()
        assert garmin.display_name is None

    def test_require_display_name_raises_when_profile_has_none(
        self, garmin: garminconnect.Garmin
    ):
        garmin.username = None
        garmin.display_name = None
        with (
            patch.object(garmin.client, "connectapi", return_value={}),
            patch("garminconnect.time.sleep"),
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="Display name is not set",
            ),
        ):
            garmin._require_display_name()

    @pytest.mark.parametrize(
        "method_name,args,expected_suffix",
        [
            (
                "get_heart_rates",
                ("2026-03-15",),
                "/wellness-service/wellness/dailyHeartRate",
            ),
            (
                "get_sleep_data",
                ("2026-03-15",),
                "/wellness-service/wellness/dailySleepData",
            ),
        ],
    )
    def test_display_name_is_url_encoded_in_path(
        self,
        garmin: garminconnect.Garmin,
        method_name: str,
        args: tuple[Any, ...],
        expected_suffix: str,
    ):
        garmin.display_name = "name with space"
        with patch.object(garmin, "connectapi", return_value={}) as mock:
            getattr(garmin, method_name)(*args)

        url = mock.call_args[0][0]
        assert url.endswith(f"{expected_suffix}/name%20with%20space")

    def test_get_weigh_ins_builds_url_with_date_range(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"dailyWeightSummaries": []}
        ) as mock:
            garmin.get_weigh_ins("2026-01-01", "2026-01-31")

        url = mock.call_args[0][0]
        assert url.endswith("/weight-service/weight/range/2026-01-01/2026-01-31")
        assert mock.call_args.kwargs["params"] == {"includeAll": True}

    def test_get_weekly_steps_builds_url_with_end_and_weeks(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value=[{"totalSteps": 50000}]
        ) as mock:
            garmin.get_weekly_steps("2026-03-15", weeks=12)

        url = mock.call_args[0][0]
        assert url.endswith("/usersummary-service/stats/steps/weekly/2026-03-15/12")

    def test_get_golf_shot_data_omits_hole_numbers_by_default(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value={"holes": []}) as mock:
            garmin.get_golf_shot_data(12345)

        url = mock.call_args[0][0]
        assert url.endswith("/hole")
        assert mock.call_args.kwargs["params"] is None

    def test_get_golf_shot_data_normalizes_commas_to_dashes(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value={"holes": []}) as mock:
            garmin.get_golf_shot_data(12345, hole_numbers="1,2,3")

        assert mock.call_args.kwargs["params"] == "hole-numbers=1-2-3"

    def test_get_golf_shot_data_accepts_dash_separated_holes(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value={"holes": []}) as mock:
            garmin.get_golf_shot_data(12345, hole_numbers="1-9")

        assert mock.call_args.kwargs["params"] == "hole-numbers=1-9"

    def test_get_golf_shot_data_falls_back_to_all_holes_for_double_digits(
        self, garmin: garminconnect.Garmin
    ):
        """Garmin's endpoint drops double-digit holes from hole-numbers queries.

        The only reliable way to retrieve holes 10-18 is to omit the parameter
        and receive every hole.
        """
        with patch.object(garmin, "connectapi", return_value={"holes": []}) as mock:
            garmin.get_golf_shot_data(12345, hole_numbers="4-10-11-13")

        assert mock.call_args.kwargs["params"] is None

    def test_get_golf_shot_data_rejects_out_of_range_hole(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="hole_numbers"):
            garmin.get_golf_shot_data(12345, hole_numbers="19")

    def test_get_golf_shot_data_rejects_injected_query_syntax(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="hole_numbers"):
            garmin.get_golf_shot_data(12345, hole_numbers="1,2&foo=bar")


# ---------------------------------------------------------------------------
# Credential lifecycle
# ---------------------------------------------------------------------------


class TestCredentialLifecycle:
    """Plaintext credentials should not outlive successful authentication."""

    def test_password_cleared_after_successful_credential_login(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        with (
            patch.object(g.client, "login", return_value=(None, None)),
            patch.object(g, "_load_profile_and_settings"),
        ):
            g.login()

        assert g.password is None
        assert g.username == "user@example.com"

    def test_password_cleared_after_successful_tokenstore_login(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        g.client.di_refresh_token = "refresh"
        with (
            patch.object(g.client, "load") as mock_load,
            patch.object(g.client, "_token_expires_soon", return_value=False),
            patch.object(g, "_load_profile_and_settings"),
        ):
            g.login("/tmp/tokens")

        mock_load.assert_called_once()
        assert g.password is None

    def test_password_retained_when_login_returns_for_mfa(self):
        g = garminconnect.Garmin("user@example.com", "secret", return_on_mfa=True)
        with patch.object(
            g.client, "login", return_value=("mfa_status", "legacy_token")
        ):
            status, token = g.login()

        assert status == "mfa_status"
        assert g.password == "secret"


# ---------------------------------------------------------------------------
# MFA resume_login
# ---------------------------------------------------------------------------


def _widget_mfa_state(impersonate: str | None) -> dict[str, Any]:
    """Client state as login(return_on_mfa=True) returns it for the widget flow."""
    return {
        "domain": "garmin.com",
        "flow": "widget",
        "method": "email",
        "login_params": {"id": "gauth-widget"},
        "post_headers": {"Referer": "https://sso.garmin.com/sso/signin"},
        "service_url": None,
        "csrf_token": "tok123",
        "impersonate": impersonate,
        "cookies": [
            {
                "name": "SESSIONID",
                "value": "s1",
                "domain": "sso.garmin.com",
                "path": "/sso",
                "secure": False,
                "expires": None,
                "domain_specified": True,
            }
        ],
    }


class TestResumeLogin:
    """Two-step MFA resume_login must verify the token and propagate failures."""

    def test_client_resume_login_verifies_token_when_verify_login_enabled(self):
        c = client_mod.Client(verify_login=True)
        with (
            patch.object(c, "_complete_mfa") as mock_complete,
            patch.object(c, "_verify_token", return_value=True) as mock_verify,
            patch.object(c, "_clear_auth_state") as mock_clear,
        ):
            assert c.resume_login({}, "123456") == (None, None)

        mock_complete.assert_called_once_with("123456")
        mock_verify.assert_called_once()
        mock_clear.assert_not_called()

    def test_client_resume_login_clears_auth_when_token_rejected(self):
        c = client_mod.Client(verify_login=True)
        with (
            patch.object(c, "_complete_mfa"),
            patch.object(c, "_verify_token", return_value=False),
            patch.object(c, "_clear_auth_state") as mock_clear,
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="token rejected by API tier after MFA",
            ),
        ):
            c.resume_login({}, "123456")

        mock_clear.assert_called_once()

    @pytest.mark.parametrize(
        ("status", "hinted"), [("API Error 403", True), ("API Error 401", False)]
    )
    def test_client_resume_login_rejection_hint_only_on_403(
        self, status: str, hinted: bool
    ):
        """A 403 can be Garmin blocking the client/network, not the token;
        a 401 really is the token being refused, so it gets no such hint.
        """
        c = client_mod.Client(verify_login=True)
        with (
            patch.object(c, "_complete_mfa"),
            patch.object(
                c,
                "connectapi",
                side_effect=garminconnect.GarminConnectConnectionError(status),
            ),
            patch.object(c, "_clear_auth_state"),
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="token rejected by API tier after MFA",
            ) as exc_info,
        ):
            c.resume_login({}, "123456")
        assert ("blocking this client or network" in str(exc_info.value)) is hinted

    @pytest.mark.parametrize(
        ("status", "hinted"),
        [
            ("API Error 403", True),
            ("API Error 401", False),
            # The status comes from the prefix, not from numbers in the detail.
            ("API Error 401 - see help article 403", False),
        ],
    )
    def test_verify_token_warning_hints_block_only_on_403(
        self, caplog, status: str, hinted: bool
    ):
        c = client_mod.Client(verify_login=True)
        with (
            patch.object(
                c,
                "connectapi",
                side_effect=garminconnect.GarminConnectConnectionError(status),
            ),
            caplog.at_level(logging.WARNING, logger="garminconnect"),
        ):
            assert c._verify_token() is False
        assert ("blocking this client or network" in caplog.text) is hinted

    def test_verify_token_ignores_status_numbers_in_error_detail(self):
        """A 5xx whose detail mentions 403 is inconclusive, not a rejection."""
        c = client_mod.Client(verify_login=True)
        with patch.object(
            c,
            "connectapi",
            side_effect=garminconnect.GarminConnectConnectionError(
                "API Error 500 - upstream returned 403"
            ),
        ):
            assert c._verify_token() is True
        assert c._last_rejection_status is None

    def test_client_resume_login_skips_verify_when_verify_login_disabled(self):
        c = client_mod.Client(verify_login=False)
        with (
            patch.object(c, "_complete_mfa") as mock_complete,
            patch.object(c, "_verify_token") as mock_verify,
        ):
            assert c.resume_login({}, "123456") == (None, None)

        mock_complete.assert_called_once_with("123456")
        mock_verify.assert_not_called()

    def test_client_resume_login_keeps_session_on_wrong_code_for_retry(self):
        """A failed verification code must not wipe the pending MFA session —
        otherwise a retry with the correct code can never succeed (issue 416).
        """
        c = client_mod.Client(verify_login=False)
        c._mfa_pending = True
        c._mfa_session = object()
        c._mfa_flow = "portal"
        c._mfa_method = "email"

        with (
            patch.object(
                c,
                "_complete_mfa",
                side_effect=garminconnect.GarminConnectAuthenticationError("bad code"),
            ),
            pytest.raises(garminconnect.GarminConnectAuthenticationError),
        ):
            c.resume_login({}, "000000")

        assert c._mfa_pending is True
        assert c._mfa_session is not None
        assert c._mfa_flow == "portal"
        assert c._mfa_method == "email"

        # Retry with the correct code on the same instance now succeeds.
        with patch.object(c, "_complete_mfa") as mock_complete:
            assert c.resume_login({}, "123456") == (None, None)
        mock_complete.assert_called_once_with("123456")
        assert c._mfa_pending is False

    @pytest.mark.parametrize(
        "impersonate", ["safari15_5", None], ids=["curl_cffi", "requests"]
    )
    def test_client_resume_login_rebuilds_pending_login_from_state(
        self, impersonate: str | None
    ):
        """A new instance (e.g. in another process) finishes the login."""
        state = _widget_mfa_state(impersonate)
        c = client_mod.Client(verify_login=False)
        seen: dict[str, Any] = {}

        def fake_complete(code):
            sess = c._mfa_session
            seen["impersonate"] = getattr(sess, "impersonate", None)
            seen["cookies"] = {
                (k.name, k.value, k.domain, k.path)
                for k in getattr(sess.cookies, "jar", sess.cookies)
            }
            seen["csrf_token"] = c._widget_csrf_token
            seen["flow"] = c._mfa_flow
            seen["login_params"] = c._mfa_login_params
            seen["post_headers"] = c._mfa_post_headers

        with patch.object(
            c, "_complete_mfa", side_effect=fake_complete
        ) as mock_complete:
            assert c.resume_login(json.loads(json.dumps(state)), "123456") == (
                None,
                None,
            )

        mock_complete.assert_called_once_with("123456")
        assert seen == {
            "impersonate": impersonate,
            "cookies": {("SESSIONID", "s1", "sso.garmin.com", "/sso")},
            "csrf_token": "tok123",
            "flow": "widget",
            "login_params": {"id": "gauth-widget"},
            "post_headers": {"Referer": "https://sso.garmin.com/sso/signin"},
        }
        assert c._mfa_pending is False
        assert c._mfa_session is None

    @pytest.mark.parametrize(
        "make_session",
        [lambda: client_mod.cffi_requests.Session(impersonate="chrome"), Session],
        ids=["curl_cffi", "requests"],
    )
    def test_mfa_state_keeps_cookie_attributes(self, make_session: Any):
        """Restored cookies keep their Secure flag, expiry and host-only scope."""
        src = client_mod.Client(verify_login=False)
        src._mfa_session = make_session()
        src_jar = getattr(src._mfa_session.cookies, "jar", src._mfa_session.cookies)
        host_only = create_cookie(
            "__Host-sso", "h", domain="sso.garmin.com", path="/", secure=True
        )
        host_only.domain_specified = False
        src_jar.set_cookie(host_only)
        src_jar.set_cookie(
            create_cookie(
                "GARMIN-SSO",
                "d",
                domain=".garmin.com",
                path="/",
                expires=int(time.time()) + 3600,
            )
        )
        src._mfa_flow = "widget"
        src._mfa_login_params = {}
        src._mfa_post_headers = {}
        src._widget_csrf_token = "tok123"  # noqa: S105

        dst = client_mod.Client(verify_login=False)
        dst._restore_mfa_state(json.loads(json.dumps(src._mfa_client_state())))
        dst_jar = getattr(dst._mfa_session.cookies, "jar", dst._mfa_session.cookies)

        def attrs(jar):
            return {
                (
                    c.name,
                    c.value,
                    c.domain,
                    c.path,
                    c.secure,
                    c.expires,
                    c.domain_specified,
                )
                for c in jar
            }

        assert attrs(dst_jar) == attrs(src_jar)

    def test_client_resume_login_prefers_the_live_pending_session(self):
        """The instance that started the login ignores the passed state."""
        c = client_mod.Client(verify_login=False)
        live = object()
        c._mfa_pending = True
        c._mfa_session = live
        seen = []
        with patch.object(
            c, "_complete_mfa", side_effect=lambda _code: seen.append(c._mfa_session)
        ):
            c.resume_login({"flow": "portal", "impersonate": None}, "123456")
        assert seen == [live]

    @pytest.mark.parametrize(
        "service_url",
        [
            None,
            "https://connect.garmin.com/app",
            "https://mobile.integration.garmin.com/gcm/ios",
            "https://sso.garmin.com/sso/embed",
        ],
    )
    def test_client_resume_login_accepts_garmin_service_urls(self, service_url):
        """Every service URL the login flows set itself is accepted."""
        state = _widget_mfa_state(None)
        state["service_url"] = service_url
        c = client_mod.Client(verify_login=False)
        c._restore_mfa_state(state)
        assert c._mfa_service_url == service_url
        assert c._mfa_pending is True

    def test_client_resume_login_rejects_state_from_the_other_region(self):
        """A garmin.com state must not be sent to sso.garmin.cn, or vice versa."""
        c = client_mod.Client(domain="garmin.cn", verify_login=False)
        with (
            patch.object(c, "_complete_mfa") as mock_complete,
            pytest.raises(
                garminconnect.GarminConnectAuthenticationError,
                match="same is_cn setting",
            ),
        ):
            c.resume_login(_widget_mfa_state(None), "123456")
        mock_complete.assert_not_called()
        assert c._mfa_pending is False

    @pytest.mark.parametrize(
        "change",
        [
            # Missing a field read after the others have been restored.
            lambda s: s.pop("csrf_token"),
            lambda s: s.update(flow=123),
            lambda s: s["cookies"][0].update(domain=123),
            # The service ticket must never be sent to a host from the state.
            lambda s: s.update(service_url="https://attacker.example/steal"),
            lambda s: s.update(service_url="https://connect.garmin.cn/app"),
            lambda s: s.update(login_params={"service": 1}),
            lambda s: s.update(post_headers=["Referer"]),
            lambda s: s.update(csrf_token=None),
        ],
        ids=[
            "missing-field",
            "unknown-flow",
            "bad-cookie",
            "foreign-service-url",
            "other-region-service-url",
            "non-string-login-param",
            "non-dict-post-headers",
            "widget-without-csrf-token",
        ],
    )
    def test_client_resume_login_rejects_invalid_state(self, change: Any):
        """A bad state raises a clear error and leaves no partial login."""
        state = _widget_mfa_state(None)
        change(state)
        c = client_mod.Client(verify_login=False)
        with (
            patch.object(c, "_complete_mfa") as mock_complete,
            pytest.raises(
                garminconnect.GarminConnectAuthenticationError,
                match="start the login again",
            ),
        ):
            c.resume_login(state, "123456")
        mock_complete.assert_not_called()
        assert c._mfa_pending is False
        assert c._mfa_flow is None

    def test_garmin_resume_login_propagates_profile_load_failure(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        with (
            patch.object(g.client, "resume_login", return_value=(None, None)),
            patch.object(
                g,
                "_load_profile_and_settings",
                side_effect=garminconnect.GarminConnectAuthenticationError("bad token"),
            ) as mock_load,
            pytest.raises(
                garminconnect.GarminConnectAuthenticationError, match="bad token"
            ),
        ):
            g.resume_login({}, "123456")

        mock_load.assert_called_once()


# ---------------------------------------------------------------------------
# MFA resolution in login()
# ---------------------------------------------------------------------------


class TestLoginMFA:
    """A strategy that raises _MFARequired must be resolved immediately.

    The historical "shelving" fallback for uncertain widget-MFA delivery was
    dead code (the trigger flag was never set in production); these tests cover
    the actual current behavior.
    """

    def test_mfa_resolved_immediately_with_prompt_mfa(self):
        c = client_mod.Client(verify_login=False)

        def mfa_strategy(_email, _password):
            c._mfa_flow = "widget"
            raise client_mod._MFARequired()

        def fake_complete(code):
            c.di_token = f"{c._mfa_flow}-{code}"

        with (
            patch.object(c, "_widget_web_login", side_effect=mfa_strategy),
            patch.object(c, "_complete_mfa", side_effect=fake_complete),
        ):
            c.login("e@x.com", "pw", prompt_mfa=lambda: "654321")

        assert c.di_token == "widget-654321"  # noqa: S105

    def test_mfa_returns_immediately_with_return_on_mfa(self):
        c = client_mod.Client(verify_login=False)

        def mfa_strategy(_email, _password):
            raise client_mod._MFARequired()

        with patch.object(c, "_widget_web_login", side_effect=mfa_strategy):
            status, _ = c.login("e@x.com", "pw", return_on_mfa=True)

        assert status == "needs_mfa"

    @pytest.mark.parametrize(
        ("make_session", "impersonate"),
        [
            (
                lambda: client_mod.cffi_requests.Session(impersonate="safari15_5"),
                "safari15_5",
            ),
            (Session, None),
        ],
        ids=["curl_cffi", "requests"],
    )
    def test_return_on_mfa_returns_json_serializable_state(
        self, make_session: Any, impersonate: str | None
    ):
        """login() returns everything resume_login() needs, as plain JSON."""
        c = client_mod.Client(verify_login=False)
        sess = make_session()
        sess.cookies.set("SESSIONID", "s1", domain="sso.garmin.com", path="/sso")

        def mfa_strategy(_email, _password):
            c._mfa_session = sess
            c._mfa_login_params = {"id": "gauth-widget"}
            c._mfa_post_headers = {"Referer": "https://sso.garmin.com/sso/signin"}
            c._mfa_flow = "widget"
            c._mfa_method = "email"
            c._widget_csrf_token = "tok123"  # noqa: S105
            raise client_mod._MFARequired()

        with patch.object(c, "_widget_web_login", side_effect=mfa_strategy):
            status, state = c.login("e@x.com", "pw", return_on_mfa=True)

        assert status == "needs_mfa"
        assert json.loads(json.dumps(state)) == _widget_mfa_state(impersonate)

    def test_mfa_without_prompt_raises(self):
        c = client_mod.Client(verify_login=False)

        def mfa_strategy(_email, _password):
            raise client_mod._MFARequired()

        with (
            patch.object(c, "_widget_web_login", side_effect=mfa_strategy),
            pytest.raises(
                garminconnect.GarminConnectAuthenticationError,
                match="MFA Required but no prompt_mfa mechanism supplied",
            ),
        ):
            c.login("e@x.com", "pw")

    def test_mfa_token_rejection_falls_through_to_next_strategy(self):
        c = client_mod.Client(verify_login=True)
        c._tokenstore_path = "/tmp/tokenstore.json"  # noqa: S108

        def mfa_strategy(_email, _password):
            c._mfa_flow = "widget"
            raise client_mod._MFARequired()

        def portal_strategy(_email, _password):
            c.di_token = "portal-token"  # noqa: S105

        with (
            patch.object(c, "_widget_web_login", side_effect=mfa_strategy),
            patch.object(c, "_portal_web_login_cffi", side_effect=portal_strategy),
            patch.object(c, "_complete_mfa"),
            patch.object(c, "_verify_token", side_effect=[False, True]),
            patch.object(c, "_clear_auth_state") as mock_clear,
        ):
            c.login("e@x.com", "pw", prompt_mfa=lambda: "000000")

        assert c.di_token == "portal-token"  # noqa: S105
        # One clear on login entry (fresh slate), one on the MFA token
        # rejection before falling through to the portal strategy. Both must
        # keep the tokenstore path so the successful strategy's tokens still
        # persist to the configured store.
        assert mock_clear.mock_calls == [
            call(keep_tokenstore_path=True),
            call(keep_tokenstore_path=True),
        ]

    def test_rejected_strategy_then_success_keeps_tokenstore_path(self):
        # Real (unmocked) clears: a strategy whose token the API rejects
        # followed by a successful strategy must retain the tokenstore path
        # set before login, so refreshed tokens keep persisting to it.
        c = client_mod.Client(verify_login=True)
        c._tokenstore_path = "/tmp/tokenstore.json"  # noqa: S108

        def rejected_strategy(_email, _password):
            c.di_token = "widget-token"  # noqa: S105

        def portal_strategy(_email, _password):
            c.di_token = "portal-token"  # noqa: S105

        with (
            patch.object(c, "_widget_web_login", side_effect=rejected_strategy),
            patch.object(c, "_portal_web_login_cffi", side_effect=portal_strategy),
            patch.object(c, "_verify_token", side_effect=[False, True]),
        ):
            c.login("e@x.com", "pw")

        assert c.di_token == "portal-token"  # noqa: S105
        assert c._tokenstore_path == "/tmp/tokenstore.json"  # noqa: S108

    def test_sanitize_exception_text_redacts_query_values(self):
        err = Exception("Max retries exceeded with url: /x?ticket=ST-1&foo=bar ok")
        out = client_mod._sanitize_exception_text(err)
        assert "ST-1" not in out
        assert "bar" not in out
        assert "ticket=<redacted>" in out
        assert "foo=<redacted>" in out
        assert out.startswith("Exception: ")

    def test_failed_login_redacts_ticket_from_log_and_error(self, caplog):
        # requests embeds the full URL — query string included — in exception
        # text; the ticket-consumption fallback URL carries ?ticket=ST-...,
        # which must reach neither the log nor the raised error.
        c = client_mod.Client(verify_login=False)
        boom = Exception(
            "Max retries exceeded with url: /gcm/ios?ticket=ST-CANARY-123 "
            "(Caused by ConnectTimeoutError)"
        )
        with (
            patch.object(c, "_mobile_login_cffi", side_effect=boom),
            patch.object(c, "_mobile_login_requests", side_effect=boom),
            patch.object(c, "_widget_web_login", side_effect=boom),
            patch.object(c, "_portal_web_login_cffi", side_effect=boom),
            patch.object(c, "_portal_web_login_requests", side_effect=boom),
            caplog.at_level(logging.WARNING, logger="garminconnect"),
            pytest.raises(
                garminconnect.GarminConnectConnectionError, match="exhausted"
            ) as exc_info,
        ):
            c.login("e@x.com", "pw")
        assert "ST-CANARY-123" not in caplog.text
        assert "ST-CANARY-123" not in str(exc_info.value)
        assert "ticket=<redacted>" in caplog.text

    @staticmethod
    def _rendered_chain(err: BaseException) -> str:
        """Text of every exception a traceback would print for ``err``.

        Follows the same chaining rules as ``traceback`` (``__cause__``, else
        ``__context__`` unless suppressed) without rendering source lines,
        which would contain the test's own canary literals.
        """
        parts = []
        seen: set[int] = set()
        cur: BaseException | None = err
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            parts.append(f"{type(cur).__name__}: {cur}")
            if cur.__cause__ is not None:
                cur = cur.__cause__
            elif not cur.__suppress_context__:
                cur = cur.__context__
            else:
                cur = None
        return "\n".join(parts)

    @staticmethod
    def _ticket_leaking_session(ticket: str) -> Any:
        """A session whose GET fails the way requests does: URL in the text."""

        class _Sess:
            def __init__(self) -> None:
                self.cookies: dict[str, str] = {}

            def get(self, url, params=None, **_kwargs):
                raise requests.exceptions.ConnectionError(
                    f"HTTPSConnectionPool(host='mobile.integration.garmin.com'): "
                    f"Max retries exceeded with url: /gcm/ios?ticket={params['ticket']}"
                    " (Caused by ConnectTimeoutError)"
                )

        return _Sess()

    def test_establish_session_fallback_failure_redacts_ticket(self, caplog):
        # When the DI exchange fails, the JWT_WEB fallback GET carries the
        # ticket in its URL. A connection failure there must not surface the
        # ticket in the raised error, its traceback chain, or the log.
        c = client_mod.Client(verify_login=False)
        with (
            patch.object(c, "_exchange_service_ticket", side_effect=Exception("di")),
            caplog.at_level(logging.DEBUG, logger="garminconnect"),
            pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info,
        ):
            c._establish_session(
                "ST-CANARY-456", sess=self._ticket_leaking_session("ST-CANARY-456")
            )

        err = exc_info.value
        assert "ST-CANARY-456" not in str(err)
        assert "ST-CANARY-456" not in self._rendered_chain(err)
        assert "ST-CANARY-456" not in caplog.text
        assert "ticket=<redacted>" in str(err)
        assert err.__cause__ is None

    def test_mfa_login_fallback_failure_redacts_ticket(self, caplog):
        # End to end through Garmin.login with prompt_mfa: the MFA completion
        # path calls _establish_session outside the strategy loop's own
        # sanitizing handlers, so the redaction must happen at the source.
        g = garminconnect.Garmin("user@example.com", "secret", prompt_mfa=lambda: "1")
        c = g.client
        boom = Exception("strategy failed")

        def mfa_strategy(_email, _password):
            c._mfa_flow = "widget"
            raise client_mod._MFARequired()

        def complete(_code):
            c._establish_session(
                "ST-CANARY-789", sess=self._ticket_leaking_session("ST-CANARY-789")
            )

        with (
            patch.object(c, "_mobile_login_cffi", side_effect=boom),
            patch.object(c, "_mobile_login_requests", side_effect=boom),
            patch.object(c, "_widget_web_login", side_effect=mfa_strategy),
            patch.object(c, "_portal_web_login_cffi", side_effect=boom),
            patch.object(c, "_portal_web_login_requests", side_effect=boom),
            patch.object(c, "_complete_mfa", side_effect=complete),
            patch.object(c, "_exchange_service_ticket", side_effect=Exception("di")),
            caplog.at_level(logging.DEBUG, logger="garminconnect"),
            pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info,
        ):
            g.login()

        err = exc_info.value
        assert "ST-CANARY-789" not in str(err)
        assert "ST-CANARY-789" not in self._rendered_chain(err)
        assert "ST-CANARY-789" not in caplog.text

    def test_return_on_mfa_sets_pending_flag(self):
        c = client_mod.Client(verify_login=False)

        def mfa_strategy(_email, _password):
            c._mfa_flow = "widget"
            raise client_mod._MFARequired()

        with patch.object(c, "_widget_web_login", side_effect=mfa_strategy):
            status, _ = c.login("e@x.com", "pw", return_on_mfa=True)

        assert status == "needs_mfa"
        assert c._mfa_pending is True

    def test_login_rejects_interleaved_mfa_attempt(self):
        """A second login while MFA is pending must be rejected to avoid
        overwriting the first attempt's MFA state.
        """
        c = client_mod.Client(verify_login=False)

        def mfa_strategy(_email, _password):
            c._mfa_flow = "widget"
            raise client_mod._MFARequired()

        with patch.object(c, "_widget_web_login", side_effect=mfa_strategy):
            c.login("a@x.com", "pw", return_on_mfa=True)

        with (
            patch.object(c, "_widget_web_login", side_effect=mfa_strategy),
            pytest.raises(
                garminconnect.GarminConnectAuthenticationError,
                match="MFA login already in progress",
            ),
        ):
            c.login("b@x.com", "pw", return_on_mfa=True)

    def test_resume_login_clears_pending_flag(self):
        c = client_mod.Client(verify_login=False)

        def mfa_strategy(_email, _password):
            c._mfa_flow = "widget"
            raise client_mod._MFARequired()

        def fake_complete(code):
            c.di_token = f"widget-{code}"  # noqa: S105

        with patch.object(c, "_widget_web_login", side_effect=mfa_strategy):
            c.login("e@x.com", "pw", return_on_mfa=True)

        assert c._mfa_pending is True

        with patch.object(c, "_complete_mfa", side_effect=fake_complete):
            c.resume_login({}, "654321")

        assert c._mfa_pending is False
        assert c._mfa_flow is None


class TestLoginClearsStaleAuth:
    """login() must start from a clean auth slate."""

    ALL_STRATEGIES = (
        "_mobile_login_cffi",
        "_mobile_login_requests",
        "_widget_web_login",
        "_portal_web_login_cffi",
        "_portal_web_login_requests",
    )

    def test_failed_login_clears_stale_token(self):
        c = client_mod.Client(verify_login=False)
        c.di_token = "STALE_DI_TOKEN_USER_A"  # noqa: S105

        def fail(_email, _password):
            raise garminconnect.GarminConnectConnectionError("skip")

        with ExitStack() as stack:
            for name in self.ALL_STRATEGIES:
                stack.enter_context(patch.object(c, name, side_effect=fail))
            with pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="All login strategies exhausted",
            ):
                c.login("userB@x.com", "pw")

        assert c.is_authenticated is False
        with pytest.raises(garminconnect.GarminConnectAuthenticationError):
            c.get_api_headers()

    def test_web_login_uses_fresh_jwt_not_stale_di_token(self):
        c = client_mod.Client(verify_login=False)
        c.di_token = "STALE_DI_TOKEN_USER_A"  # noqa: S105
        c.skip_strategies = {
            "mobile+cffi",
            "mobile+requests",
            "portal+cffi",
            "portal+requests",
        }

        def web_login(_email, _password):
            c.jwt_web = "FRESH_JWT_USER_B"  # noqa: S105

        with patch.object(c, "_widget_web_login", side_effect=web_login):
            c.login("userB@x.com", "pw")

        assert not c.di_token
        headers = c.get_api_headers()
        assert headers["Cookie"] == "JWT_WEB=FRESH_JWT_USER_B"

    def test_login_preserves_tokenstore_path(self):
        c = client_mod.Client(verify_login=False)
        c._tokenstore_path = "~/.garminconnect"
        c.di_token = "STALE"  # noqa: S105
        c.skip_strategies = {
            "mobile+cffi",
            "mobile+requests",
            "portal+cffi",
            "portal+requests",
        }

        def web_login(_email, _password):
            c.di_token = "FRESH"  # noqa: S105

        with patch.object(c, "_widget_web_login", side_effect=web_login):
            c.login("userB@x.com", "pw")

        assert c._tokenstore_path == "~/.garminconnect"
        assert c.di_token == "FRESH"  # noqa: S105


# ---------------------------------------------------------------------------
# Token refresh concurrency
# ---------------------------------------------------------------------------


class TestTokenRefreshConcurrency:
    """Token refresh and state mutation must be serialized across threads."""

    def test_refresh_session_blocks_on_token_lock(self):
        """`_refresh_session()` must acquire the instance token lock; a second
        thread should block while the lock is held elsewhere."""
        c = client_mod.Client(verify_login=False)
        c.di_token = "token"
        c.di_refresh_token = "refresh"
        c.di_client_id = "client"

        hold_lock = threading.Event()
        release_lock = threading.Event()

        def lock_holder():
            with c._token_lock:
                hold_lock.set()
                release_lock.wait(timeout=5)

        t1 = threading.Thread(target=lock_holder)
        t1.start()
        hold_lock.wait(timeout=1)

        t2 = threading.Thread(target=c._refresh_session)
        t2.start()
        t2.join(timeout=0.3)
        assert t2.is_alive(), "_refresh_session did not block on token lock"

        release_lock.set()
        t1.join(timeout=5)
        t2.join(timeout=5)


# ---------------------------------------------------------------------------
# Sanitized login error messages
# ---------------------------------------------------------------------------


class TestSanitizedLoginErrors:
    """Authentication error messages must not embed full server responses
    containing session metadata such as serviceTicketId, customerGuid, or
    internal endpoint URLs.
    """

    @staticmethod
    def _json_response(status_code, json_data):
        resp = type(
            "Resp",
            (),
            {
                "status_code": status_code,
                "ok": 200 <= status_code < 400,
                "text": str(json_data),
                "json": lambda self: json_data,
            },
        )()
        return resp

    def test_mobile_login_error_does_not_embed_full_response(self):
        sensitive = {
            "responseStatus": {"type": "LOCKED"},
            "serviceTicketId": "ST-LEAK-123",
            "customerGuid": "guid-123",
            "serviceUrl": "https://internal-sso.garmin.com/secret",
        }
        sess = type(
            "Sess",
            (),
            {
                "get": lambda *a, **k: self._json_response(200, {}),
                "post": lambda *a, **k: self._json_response(200, sensitive),
            },
        )()
        c = client_mod.Client(verify_login=False)
        with (
            patch("garminconnect.client.sso.time.sleep"),
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="responseStatus=LOCKED",
            ) as exc,
        ):
            c._do_mobile_login(sess, "e@x.com", "pw")

        msg = str(exc.value)
        assert "ST-LEAK-123" not in msg
        assert "guid-123" not in msg
        assert "internal-sso" not in msg

    def test_portal_login_error_does_not_embed_full_response(self):
        sensitive = {
            "responseStatus": {"type": "MAINTENANCE"},
            "serviceTicketId": "ST-LEAK-456",
            "customerGuid": "guid-456",
            "serviceUrl": "https://internal-sso.garmin.com/secret",
        }
        sess = type(
            "Sess",
            (),
            {
                "get": lambda *a, **k: self._json_response(200, {}),
                "post": lambda *a, **k: self._json_response(200, sensitive),
            },
        )()
        c = client_mod.Client(verify_login=False)
        with (
            patch.object(client_mod.time, "sleep"),
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="responseStatus=MAINTENANCE",
            ) as exc,
        ):
            c._do_portal_web_login(sess, "e@x.com", "pw")

        msg = str(exc.value)
        assert "ST-LEAK-456" not in msg
        assert "guid-456" not in msg
        assert "internal-sso" not in msg

    def test_mfa_failure_does_not_embed_full_response(self):
        sensitive = {
            "responseStatus": {"type": "INVALID_OTP"},
            "serviceTicketId": "ST-MFA-LEAK",
            "customerGuid": "mfa-guid",
        }
        sess = type(
            "Sess",
            (),
            {
                "post": lambda *a, **k: self._json_response(200, sensitive),
                "cookies": type("Jar", (), {"jar": []})(),
            },
        )()
        c = client_mod.Client(verify_login=False)
        c._mfa_flow = "portal"
        c._mfa_session = sess
        c._mfa_login_params = {}
        c._mfa_post_headers = {}
        c._mfa_service_url = c._portal_service_url
        with pytest.raises(
            garminconnect.GarminConnectAuthenticationError, match="INVALID_OTP"
        ) as exc:
            c._complete_mfa("000000")

        msg = str(exc.value)
        assert "ST-MFA-LEAK" not in msg
        assert "mfa-guid" not in msg


# ---------------------------------------------------------------------------
# Logout cleanup
# ---------------------------------------------------------------------------


class TestLogout:
    """logout() must clear session cookies and user-facing state."""

    def test_logout_clears_client_auth_tokens_and_cookies(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        g.client.di_token = "token"
        g.client.cs.cookies.set("CASTGT", "ticket", domain="garmin.com")

        g.logout()

        assert g.client.di_token is None
        assert len(g.client.cs.cookies) == 0

    def test_logout_clears_mfa_state(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        g.client._mfa_session = object()
        g.client._mfa_login_params = {"x": 1}
        g.client._widget_csrf_token = "tok"

        g.logout()

        assert g.client._mfa_session is None
        assert g.client._mfa_login_params is None
        assert g.client._widget_csrf_token is None

    def test_logout_clears_garmin_wrapper_state(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        g.display_name = "test-user"
        g.full_name = "Test User"
        g.unit_system = "metric"
        g.profile_id = 12345

        g.logout()

        assert g.username is None
        assert g.password is None
        assert g.display_name is None
        assert g.full_name is None
        assert g.unit_system is None
        assert g.profile_id is None

    def test_logout_skips_unlinking_inline_token_json(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        token_json = '{"di_token": "x"}'
        with patch.object(Path, "unlink") as mock_unlink:
            g.logout(token_json)
        mock_unlink.assert_not_called()

    def test_logout_does_not_delete_through_symlinked_directory(
        self, tmp_path, make_symlink
    ):
        """A symlinked tokenstore directory must not let logout() delete a file
        outside the intended location.
        """
        target_dir = tmp_path / "attacker_dir"
        target_dir.mkdir()
        victim_file = target_dir / "garmin_tokens.json"
        victim_file.write_text('{"di_token": "x"}')
        link_dir = tmp_path / "garminconnect"
        make_symlink(target_dir, link_dir)

        g = garminconnect.Garmin("user@example.com", "secret")
        g.logout(str(link_dir))

        assert victim_file.exists()


# ---------------------------------------------------------------------------
# Token file path
# ---------------------------------------------------------------------------


class TestTokenFilePath:
    """token_file_path must stay within the current user's scope."""

    def test_bare_tilde_expands_to_current_user(self):
        path = client_mod.token_file_path("~/.garminconnect")
        assert path.name == "garmin_tokens.json"

    def test_rejects_other_user_home_expansion(self):
        with pytest.raises(ValueError, match="another user's home"):
            client_mod.token_file_path("~otheruser/.garminconnect")

    def test_rejects_other_user_home_at_root(self):
        with pytest.raises(ValueError, match="another user's home"):
            client_mod.token_file_path("~root")

    def test_absolute_path_outside_home_still_allowed(self):
        # Absolute paths are explicit configuration, not a cross-user trick.
        path = client_mod.token_file_path("/var/lib/garmin/tokens.json")
        assert path == Path("/var/lib/garmin/tokens.json")

    def test_rejects_symlinked_directory_tokenstore(self, tmp_path, make_symlink):
        target_dir = tmp_path / "attacker_dir"
        target_dir.mkdir()
        link_dir = tmp_path / "garminconnect"
        make_symlink(target_dir, link_dir)

        with pytest.raises(ValueError, match="must not be a symlink"):
            client_mod.token_file_path(str(link_dir))

    def test_rejects_symlinked_parent_of_json_tokenstore(self, tmp_path, make_symlink):
        target_dir = tmp_path / "attacker_dir"
        target_dir.mkdir()
        link_dir = tmp_path / "garminconnect"
        make_symlink(target_dir, link_dir)

        with pytest.raises(ValueError, match="must not be a symlink"):
            client_mod.token_file_path(str(link_dir / "garmin_tokens.json"))

    def test_rejects_symlink_two_levels_up(self, tmp_path, make_symlink):
        # O_NOFOLLOW only covers the final path component; a symlink planted
        # higher in the ancestry must also be rejected.
        real = tmp_path / "real"
        real.mkdir()
        (tmp_path / "cfg").mkdir()
        make_symlink(real, tmp_path / "cfg" / "store")

        target = tmp_path / "cfg" / "store" / "sub" / ".garminconnect"
        with pytest.raises(ValueError, match="must not be a symlink"):
            client_mod.token_file_path(str(target))


# ---------------------------------------------------------------------------
# Tokenstore path-vs-data detection
# ---------------------------------------------------------------------------


class TestTokenstoreDetection:
    """tokenstore may be a path or inline JSON; detection must not rely on length."""

    @contextmanager
    def _tokenstore_mocks(self, g: garminconnect.Garmin):
        with (
            patch.object(g.client, "load") as mock_load,
            patch.object(g.client, "loads") as mock_loads,
            patch.object(g.client, "_token_expires_soon", return_value=False),
            patch.object(g, "_load_profile_and_settings"),
        ):
            yield mock_load, mock_loads

    def test_long_path_uses_file_load_not_json_loads(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        long_path = "/home/" + "a" * 600 + "/tokens"
        with self._tokenstore_mocks(g) as (mock_load, mock_loads):
            g.login(tokenstore=long_path)

        mock_load.assert_called_once()
        mock_loads.assert_not_called()

    def test_short_json_uses_inline_loads(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        token_json = '{"di_token": "x"}'
        with self._tokenstore_mocks(g) as (mock_load, mock_loads):
            g.login(tokenstore=token_json)

        mock_loads.assert_called_once()
        mock_load.assert_not_called()

    def test_long_json_uses_inline_loads(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        token_json = '{"di_token": "' + "A" * 600 + '"}'
        with self._tokenstore_mocks(g) as (mock_load, mock_loads):
            g.login(tokenstore=token_json)

        mock_loads.assert_called_once()
        mock_load.assert_not_called()

    def test_json_array_uses_inline_loads(self):
        g = garminconnect.Garmin("user@example.com", "secret")
        token_json = '[{"di_token": "x"}]'
        with self._tokenstore_mocks(g) as (mock_load, mock_loads):
            g.login(tokenstore=token_json)

        mock_loads.assert_called_once()
        mock_load.assert_not_called()

    def test_failed_inline_token_load_does_not_log_refresh_token(self):
        """A malformed inline token blob must not be written to the debug log."""
        g = garminconnect.Garmin("user@example.com", "secret")
        canary = "REFRESH-TOKEN-CANARY-9d1f7c2a"
        blob = '{"padding": "' + "P" * 559 + '", "refresh_token": "' + canary + '"}'

        log_stream = io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger = logging.getLogger("garminconnect")
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
        try:
            with self._tokenstore_mocks(g) as (mock_load, mock_loads):
                mock_loads.side_effect = Exception("parse error")
                with patch.object(
                    g.client, "login", side_effect=Exception("skip login")
                ):
                    with pytest.raises(Exception, match="skip login"):
                        g.login(tokenstore=blob)
        finally:
            logger.removeHandler(handler)

        logged = log_stream.getvalue()
        assert "Failed to cleanly load tokens" in logged
        assert canary not in logged
        assert blob not in logged


# ---------------------------------------------------------------------------
# Date-range wellness method tests (max metrics, RHR, calories, sleep, HRV)
# ---------------------------------------------------------------------------


class TestWellnessDailyRangeMethods:
    """URL/param construction and chunking for the *_daily / *_range wellness methods."""

    def test_get_max_metrics_range_builds_url_with_distinct_dates(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value={"vo2Max": 55}) as mock:
            result = garmin.get_max_metrics_range("2026-03-01", "2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith(
            "/metrics-service/metrics/maxmet/daily/2026-03-01/2026-03-15"
        )
        assert result == {"vo2Max": 55}

    def test_get_max_metrics_range_rejects_malformed_date(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            garmin.get_max_metrics_range("not-a-date", "2026-03-15")

    def test_get_hrv_data_range_builds_url_with_distinct_dates(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"hrvSummaries": []}
        ) as mock:
            result = garmin.get_hrv_data_range("2026-03-01", "2026-03-15")

        url = mock.call_args[0][0]
        assert url.endswith("/hrv-service/hrv/daily/2026-03-01/2026-03-15")
        assert result == {"hrvSummaries": []}

    def test_get_rhr_daily_builds_url_and_filters_metric_map(
        self, garmin: garminconnect.Garmin
    ):
        payload = {
            "allMetrics": {
                "metricsMap": {
                    "WELLNESS_RESTING_HEART_RATE": [
                        {"calendarDate": "2026-03-01", "value": 52},
                        {"calendarDate": "2026-03-02", "value": None},
                    ]
                }
            }
        }
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_rhr_daily("2026-03-01", "2026-03-02")

        url, kwargs = mock.call_args[0][0], mock.call_args[1]
        assert url.endswith("/userstats-service/wellness/daily/test-display")
        assert kwargs["params"] == {
            "fromDate": "2026-03-01",
            "untilDate": "2026-03-02",
            "metricId": 60,
        }
        # Rows with a null value are dropped.
        assert result == [{"calendarDate": "2026-03-01", "value": 52}]

    def test_get_rhr_daily_rejects_malformed_date(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            garmin.get_rhr_daily("not-a-date", "2026-03-02")

    def test_get_calories_daily_merges_active_and_resting(
        self, garmin: garminconnect.Garmin
    ):
        payload = {
            "allMetrics": {
                "metricsMap": {
                    "WELLNESS_ACTIVE_CALORIES": [
                        {"calendarDate": "2026-03-01", "value": 400},
                    ],
                    "WELLNESS_BMR_CALORIES": [
                        {"calendarDate": "2026-03-01", "value": 1600},
                        {"calendarDate": "2026-03-02", "value": 1500},
                    ],
                }
            }
        }
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_calories_daily("2026-03-01", "2026-03-02")

        kwargs = mock.call_args[1]
        assert kwargs["params"]["metricId"] == [22, 23]
        assert result == [
            {
                "calendarDate": "2026-03-01",
                "active": 400,
                "resting": 1600,
                "total": 2000,
            },
            {
                "calendarDate": "2026-03-02",
                "active": None,
                "resting": 1500,
                "total": 1500,
            },
        ]

    def test_get_sleep_daily_single_chunk_dedupes_and_sorts(
        self, garmin: garminconnect.Garmin
    ):
        payload = {
            "individualStats": [
                {"calendarDate": "2026-03-02", "overallSleepScore": 80},
                {"calendarDate": "2026-03-01", "overallSleepScore": 75},
                {"calendarDate": "2026-03-01", "overallSleepScore": 75},
            ]
        }
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_sleep_daily("2026-03-01", "2026-03-02")

        mock.assert_called_once()
        url = mock.call_args[0][0]
        assert url.endswith("/sleep-service/stats/sleep/daily/2026-03-01/2026-03-02")
        assert [row["calendarDate"] for row in result] == ["2026-03-01", "2026-03-02"]

    def test_get_sleep_daily_chunks_ranges_over_28_days(
        self, garmin: garminconnect.Garmin
    ):
        # 30-day range should be split into two requests (28 days + 2 days).
        with patch.object(
            garmin, "connectapi", return_value={"individualStats": []}
        ) as mock:
            garmin.get_sleep_daily("2026-01-01", "2026-01-30")

        assert mock.call_count == 2
        first_url = mock.call_args_list[0][0][0]
        second_url = mock.call_args_list[1][0][0]
        assert first_url.endswith(
            "/sleep-service/stats/sleep/daily/2026-01-01/2026-01-28"
        )
        assert second_url.endswith(
            "/sleep-service/stats/sleep/daily/2026-01-29/2026-01-30"
        )

    def test_get_sleep_daily_rejects_start_after_end(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="start date cannot be after end date"):
            garmin.get_sleep_daily("2026-03-15", "2026-03-01")

    @pytest.mark.parametrize(
        "method_name",
        [
            "get_max_metrics_range",
            "get_hrv_data_range",
            "get_rhr_daily",
            "get_calories_daily",
            "get_sleep_daily",
        ],
    )
    def test_range_methods_reject_inverted_range_without_api_call(
        self, garmin: garminconnect.Garmin, method_name: str
    ):
        """All *_range/*_daily methods must reject start > end before calling the API."""
        method = getattr(garmin, method_name)
        with (
            patch.object(garmin, "connectapi") as mock,
            pytest.raises(ValueError, match="start date cannot be after end date"),
        ):
            method("2026-03-15", "2026-03-01")
        mock.assert_not_called()


# ---------------------------------------------------------------------------
# Parameter limit tests
# ---------------------------------------------------------------------------


class TestParameterLimits:
    """Enforce MAX_ACTIVITY_LIMIT, MAX_HYDRATION_ML, and related bounds."""

    def test_get_activities_rejects_limit_above_max(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="limit cannot exceed"):
            garmin.get_activities(start=0, limit=garminconnect.MAX_ACTIVITY_LIMIT + 1)

    def test_get_activities_accepts_limit_at_max(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            garmin.get_activities(start=0, limit=garminconnect.MAX_ACTIVITY_LIMIT)

        # Ensure the API was actually called (no exception before dispatch)
        mock.assert_called_once()
        params = mock.call_args.kwargs["params"]
        assert params["limit"] == str(garminconnect.MAX_ACTIVITY_LIMIT)
        assert params["start"] == "0"

    def test_get_activities_rejects_negative_start(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="non-negative"):
            garmin.get_activities(start=-1, limit=10)

    def test_get_activities_rejects_zero_limit(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="positive integer"):
            garmin.get_activities(start=0, limit=0)

    def test_get_activities_passes_activitytype(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            garmin.get_activities(start=0, limit=5, activitytype="running")

        params = mock.call_args.kwargs["params"]
        assert params["activityType"] == "running"

    def test_get_activities_passes_activitysubtype(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            garmin.get_activities(
                start=0,
                limit=5,
                activitytype="fitness_equipment",
                activitysubtype="strength_training",
            )

            params = mock.call_args.kwargs["params"]
            assert params["activityType"] == "fitness_equipment"
            assert params["activitySubType"] == "strength_training"

    def test_get_activities_returns_empty_list_when_api_returns_none(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value=None):
            result = garmin.get_activities(start=0, limit=5)

        assert result == []

    def test_add_hydration_data_rejects_excessive_amount(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="unreasonably high"):
            garmin.add_hydration_data(garminconnect.MAX_HYDRATION_ML + 1)

    def test_add_hydration_data_rejects_non_number(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="must be a number"):
            garmin.add_hydration_data("500")  # type: ignore[arg-type]

    def test_add_hydration_data_rejects_excessive_negative_amount(
        self, garmin: garminconnect.Garmin
    ):
        # Negative amounts (subtractions) are allowed but still bounded by abs().
        with pytest.raises(ValueError, match="unreasonably high"):
            garmin.add_hydration_data(-(garminconnect.MAX_HYDRATION_ML + 1))

    def test_get_adhoc_challenges_rejects_negative_start(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="non-negative"):
            garmin.get_adhoc_challenges(start=-1, limit=5)

    def test_get_adhoc_challenges_rejects_zero_limit(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="positive integer"):
            garmin.get_adhoc_challenges(start=0, limit=0)

    def test_get_adhoc_challenges_passes_params_as_strings(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"challenges": []}
        ) as mock:
            garmin.get_adhoc_challenges(start=0, limit=10)

        params = mock.call_args.kwargs["params"]
        assert params == {"start": "0", "limit": "10"}

    def test_get_weekly_steps_rejects_non_positive_weeks(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="positive integer"):
            garmin.get_weekly_steps("2026-03-15", weeks=0)


# ---------------------------------------------------------------------------
# Response pass-through / transformation tests
# ---------------------------------------------------------------------------


class TestResponseHandling:
    """Verify methods return payloads unchanged or transform them correctly."""

    def test_get_hrv_data_returns_none_on_204(self, garmin: garminconnect.Garmin):
        # Garmin returns 204 No Content when there is no HRV data for a date.
        with patch.object(garmin, "connectapi", return_value=None):
            assert garmin.get_hrv_data("2026-03-15") is None

    def test_get_devices_returns_list_unchanged(self, garmin: garminconnect.Garmin):
        payload = [
            {"deviceId": 1, "displayName": "Fenix"},
            {"deviceId": 2, "displayName": "Edge"},
        ]
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_devices()

        mock.assert_called_once_with("/device-service/deviceregistration/devices")
        assert result == payload

    def test_get_earned_badges_passes_through(self, garmin: garminconnect.Garmin):
        payload = [{"badgeId": 100, "badgeName": "5K"}]
        with patch.object(garmin, "connectapi", return_value=payload) as mock:
            result = garmin.get_earned_badges()

        mock.assert_called_once_with("/badge-service/badge/earned")
        assert result == payload

    def test_get_available_badges_sets_exclusive_badge_flag(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            garmin.get_available_badges()

        mock.assert_called_once()
        params = mock.call_args.kwargs["params"]
        assert params == {"showExclusiveBadge": "true"}

    def test_get_activity_images_returns_images_from_metadata(
        self, garmin: garminconnect.Garmin
    ):
        images = [
            {"imageId": "img-1", "url": "https://s3.example/1.jpg", "photoDate": None},
            {"imageId": "img-2", "url": "https://s3.example/2.jpg", "photoDate": None},
        ]
        payload = {"activityId": 12345, "metadataDTO": {"activityImages": images}}
        with patch.object(garmin, "get_activity", return_value=payload) as mock:
            result = garmin.get_activity_images(12345)

        mock.assert_called_once_with("12345")
        assert result == images

    def test_get_activity_images_returns_empty_without_metadata(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "get_activity", return_value={"activityId": 1}):
            assert garmin.get_activity_images(1) == []

        with patch.object(garmin, "get_activity", return_value={"metadataDTO": None}):
            assert garmin.get_activity_images(1) == []

        with patch.object(
            garmin,
            "get_activity",
            return_value={"metadataDTO": {"activityImages": None}},
        ):
            assert garmin.get_activity_images(1) == []

    def test_get_activity_images_returns_empty_on_none_response(
        self, garmin: garminconnect.Garmin
    ):
        # A successful response with a JSON null body parses to None.
        with patch.object(garmin, "get_activity", return_value=None):
            assert garmin.get_activity_images(1) == []

    def test_get_morning_training_readiness_picks_after_wakeup_entry(
        self, garmin: garminconnect.Garmin
    ):
        payload = [
            {"inputContext": "MANUAL", "score": 50},
            {"inputContext": "AFTER_WAKEUP_RESET", "score": 85},
            {"inputContext": "MANUAL", "score": 60},
        ]
        with patch.object(garmin, "get_training_readiness", return_value=payload):
            result = garmin.get_morning_training_readiness("2026-03-15")

        assert result == {"inputContext": "AFTER_WAKEUP_RESET", "score": 85}

    def test_get_morning_training_readiness_falls_back_to_first_entry(
        self, garmin: garminconnect.Garmin
    ):
        payload = [
            {"inputContext": None, "score": 75},
            {"inputContext": None, "score": 70},
        ]
        with patch.object(garmin, "get_training_readiness", return_value=payload):
            result = garmin.get_morning_training_readiness("2026-03-15")

        assert result == {"inputContext": None, "score": 75}

    def test_get_morning_training_readiness_returns_none_for_empty_data(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "get_training_readiness", return_value=None):
            assert garmin.get_morning_training_readiness("2026-03-15") is None

        with patch.object(garmin, "get_training_readiness", return_value=[]):
            assert garmin.get_morning_training_readiness("2026-03-15") is None

    def test_get_morning_training_readiness_passes_through_dict(
        self, garmin: garminconnect.Garmin
    ):
        payload = {"score": 90, "inputContext": "AFTER_WAKEUP_RESET"}
        with patch.object(garmin, "get_training_readiness", return_value=payload):
            assert garmin.get_morning_training_readiness("2026-03-15") == payload

    def test_get_user_summary_raises_when_response_empty(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin, "connectapi", return_value=None):
            with pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="No data received",
            ):
                garmin.get_user_summary("2026-03-15")

    def test_get_user_summary_raises_on_privacy_protected(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"privacyProtected": True}
        ):
            with pytest.raises(
                garminconnect.GarminConnectAuthenticationError,
                match="Authentication error",
            ):
                garmin.get_user_summary("2026-03-15")

    def test_get_body_composition_single_day_uses_start_as_end(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(
            garmin, "connectapi", return_value={"totalAverage": {}}
        ) as mock:
            garmin.get_body_composition("2026-03-15")

        params = mock.call_args.kwargs["params"]
        assert params == {"startDate": "2026-03-15", "endDate": "2026-03-15"}

    def test_get_body_composition_rejects_start_after_end(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="startdate cannot be after enddate"):
            garmin.get_body_composition("2026-03-31", "2026-03-01")

    def test_get_activities_by_date_validates_both_dates(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            garmin.get_activities_by_date("2026-03-01", "not-a-date")

        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            garmin.get_activities_by_date("bad-start", "2026-03-31")

    def test_get_activities_by_date_paginates_until_empty(
        self, garmin: garminconnect.Garmin
    ):
        # Simulate two non-empty pages followed by an empty page.
        pages = [
            [{"activityId": i} for i in range(20)],
            [{"activityId": i + 20} for i in range(5)],
            [],
        ]
        with patch.object(garmin, "connectapi", side_effect=pages) as mock:
            result = garmin.get_activities_by_date("2026-03-01", "2026-03-31")

        assert len(result) == 25
        assert mock.call_count == 3
        # Third call should request start=40
        last_params = mock.call_args_list[-1].kwargs["params"]
        assert last_params["start"] == "40"
        assert last_params["startDate"] == "2026-03-01"
        assert last_params["endDate"] == "2026-03-31"

    def test_get_activities_by_date_pagination_is_capped(
        self, garmin: garminconnect.Garmin
    ):
        # A hostile server that never returns an empty page must not be able
        # to loop the client forever.
        with (
            patch.object(garmin, "connectapi", return_value=[{}]) as mock,
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="Pagination exceeded",
            ),
        ):
            garmin.get_activities_by_date("2026-03-01", "2026-03-31")

        assert mock.call_count == garminconnect.MAX_PAGINATED_REQUESTS

    def test_get_goals_pagination_is_capped(self, garmin: garminconnect.Garmin):
        with (
            patch.object(garmin, "connectapi", return_value=[{}]) as mock,
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="Pagination exceeded",
            ),
        ):
            garmin.get_goals()

        assert mock.call_count == garminconnect.MAX_PAGINATED_REQUESTS

    def test_get_goals_paginates_until_empty(self, garmin: garminconnect.Garmin):
        # Normal termination: two non-empty pages followed by an empty page
        # must complete successfully and advance start by limit each page.
        # (params is mutated between calls, so snapshot start at call time.)
        starts: list[str] = []
        pages = [
            [{"goalId": i} for i in range(30)],
            [{"goalId": i + 30} for i in range(10)],
            [],
        ]

        def fake_connectapi(url, params=None, headers=None):
            starts.append(params["start"])
            return pages.pop(0)

        with patch.object(garmin, "connectapi", side_effect=fake_connectapi) as mock:
            result = garmin.get_goals()

        assert len(result) == 40
        assert mock.call_count == 3
        assert starts == ["1", "31", "61"]

    def test_get_goals_rejects_zero_start(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="positive integer"):
            garmin.get_goals(start=0)

    @pytest.mark.parametrize(
        "method",
        [
            "get_badge_challenges",
            "get_available_badge_challenges",
            "get_non_completed_badge_challenges",
            "get_inprogress_virtual_challenges",
        ],
    )
    def test_badge_challenges_reject_zero_start(
        self, garmin: garminconnect.Garmin, method: str
    ):
        with pytest.raises(ValueError, match="positive integer"):
            getattr(garmin, method)(0, 10)

    def test_get_goals_sends_sec_fetch_site_header(self, garmin: garminconnect.Garmin):
        """goal-service silently returns [] without this header (#431)."""
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            garmin.get_goals()

        assert mock.call_args.kwargs["headers"] == {"Sec-Fetch-Site": "same-origin"}


# ---------------------------------------------------------------------------
# _run_request: HTTP status -> exception mapping
# ---------------------------------------------------------------------------


class _FakeResp:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class _NotJSONResp(_FakeResp):
    def json(self):
        raise ValueError("not JSON")


# 412 bodies Garmin returns when upload consent is missing.
_CONSENT_NEVER_ANSWERED = {
    "message": "The user is from EU location, but upload consent is not yet "
    "granted or revoked",
    "reasonCode": 2,
    "error": "PreconditionFailedException",
}
# Garmin's reply misspells "explicitly"; it is corrected here for codespell.
_CONSENT_DECLINED = {
    "message": " User explicitly revoked consent for uploading files",
    "reasonCode": 1,
    "error": "PreconditionFailedException",
}


# The file upload endpoint wraps the same refusal in an import result (the
# account's ids are replaced with placeholders).
_UPLOAD_CONSENT_DECLINED = {
    "detailedImportResult": {
        "uploadId": "",
        "uploadUuid": None,
        "owner": 12345,
        "fileSize": "",
        "processingTime": 1,
        "creationDate": "2026-12-04 17:26:13.468 GMT",
        "ipAddress": None,
        "fileName": None,
        "report": None,
        "successes": [],
        "failures": [
            {
                "internalId": None,
                "externalId": None,
                "messages": [
                    {
                        "code": 1,
                        "content": " User explicitly revoked consent for "
                        "uploading files",
                    }
                ],
            }
        ],
    }
}


class TestGearActivityHttpResponses:
    """Exercise gear retrieval through the native HTTP error handling path."""

    gear_uuid = "c3f494a1-2d18-4df2-9b42-26efc8cc9158"

    def _garmin_response(self, status, payload):
        g = garminconnect.Garmin(retry_attempts=0)
        g.client.di_token = "offline-test-token"
        response = Response()
        response.status_code = status
        response._content = json.dumps(payload).encode()
        return g, response

    def test_gear_activities_404_returns_empty(self):
        g, response = self._garmin_response(404, {"message": "Not Found"})
        with patch.object(
            g.client._api_session, "request", return_value=response
        ) as req:
            assert g.get_gear_activities(self.gear_uuid) == []
        assert req.call_count == 1

    def test_gear_stats_404_returns_empty(self):
        g, response = self._garmin_response(404, {"message": "Not Found"})
        with patch.object(g.client._api_session, "request", return_value=response):
            assert g.get_gear_stats(self.gear_uuid) == {}

    @pytest.mark.parametrize(
        "activities",
        [
            [],
            [{"activityId": 2, "distance": 0.0}, {"activityId": 1, "distance": 5000.0}],
        ],
    )
    def test_gear_activities_success_preserves_data(self, activities):
        g, response = self._garmin_response(200, activities)
        with patch.object(
            g.client._api_session, "request", return_value=response
        ) as req:
            assert g.get_gear_activities(self.gear_uuid, limit=10) == activities
        assert req.call_count == 1
        assert req.call_args.args == (
            "GET",
            f"https://connectapi.garmin.com/activitylist-service/activities/{self.gear_uuid}/gear",
        )
        assert req.call_args.kwargs["params"] == {"start": 0, "limit": 10}

    @pytest.mark.parametrize("status", [403, 500])
    def test_gear_activities_other_errors_preserve_response(self, status):
        g, response = self._garmin_response(status, {"message": "Request failed"})
        with (
            patch.object(g.client._api_session, "request", return_value=response),
            pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info,
        ):
            g.get_gear_activities(self.gear_uuid)
        assert type(exc_info.value) is garminconnect.GarminConnectConnectionError
        assert exc_info.value.response is response

    def test_connectapi_404_preserves_response_and_exception_type(self):
        g, response = self._garmin_response(404, {"message": "Not Found"})
        with (
            patch.object(g.client._api_session, "request", return_value=response),
            pytest.raises(garminconnect.GarminConnectNotFoundError) as exc_info,
        ):
            g.connectapi(f"/activitylist-service/activities/{self.gear_uuid}/gear")
        assert exc_info.value.response is response

    def test_import_activity_409_reports_duplicate(self, tmp_path):
        fit = tmp_path / "ride.fit"
        fit.write_bytes(b".FIT")
        body = {
            "detailedImportResult": {
                "failures": [
                    {"messages": [{"code": 202, "content": "Duplicate Activity."}]}
                ]
            }
        }
        g, response = self._garmin_response(409, body)
        with (
            patch.object(g.client._api_session, "request", return_value=response),
            pytest.raises(
                garminconnect.GarminConnectConnectionError,
                match="already exists \\(duplicate\\): ride.fit",
            ),
        ):
            g.import_activity(str(fit))

    def test_import_activity_412_keeps_consent_error(self, tmp_path):
        fit = tmp_path / "ride.fit"
        fit.write_bytes(b".FIT")
        g, response = self._garmin_response(412, _CONSENT_NEVER_ANSWERED)
        with (
            patch.object(g.client._api_session, "request", return_value=response),
            pytest.raises(garminconnect.GarminConnectConsentRequiredError) as exc_info,
        ):
            g.import_activity(str(fit))
        assert exc_info.value.response is response
        assert exc_info.value.reason_code == 2

    def test_upload_activity_412_has_reason_code(self, tmp_path):
        tcx = tmp_path / "run.tcx"
        tcx.write_text("<TrainingCenterDatabase/>", encoding="utf-8")
        g, response = self._garmin_response(412, _UPLOAD_CONSENT_DECLINED)
        with (
            patch.object(g.client._api_session, "request", return_value=response),
            pytest.raises(garminconnect.GarminConnectConsentRequiredError) as exc_info,
        ):
            g.upload_activity(str(tcx))
        assert exc_info.value.reason_code == 1
        assert "revoked consent" in str(exc_info.value)

    @pytest.mark.parametrize(
        ("body", "consent"),
        [(_UPLOAD_CONSENT_DECLINED, True), ({"message": "precondition"}, False)],
        ids=["consent", "other"],
    )
    @pytest.mark.parametrize("method", ["upload_activity", "import_activity"])
    def test_raw_http_error_412_on_upload(self, tmp_path, body, consent, method):
        from requests import HTTPError

        tcx = tmp_path / "run.tcx"
        tcx.write_text("<TrainingCenterDatabase/>", encoding="utf-8")
        g = garminconnect.Garmin()
        resp = _FakeResp(412, body)
        with (
            patch.object(
                g.client,
                "post",
                side_effect=HTTPError("412 Precondition Failed", response=resp),
            ),
            pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info,
        ):
            getattr(g, method)(str(tcx))
        assert (
            isinstance(exc_info.value, garminconnect.GarminConnectConsentRequiredError)
            is consent
        )
        assert "Failed to read file" not in str(exc_info.value)
        if consent:
            assert exc_info.value.reason_code == 1
            assert exc_info.value.response is resp

    @pytest.mark.parametrize(
        ("body", "reason_code"),
        [(_CONSENT_NEVER_ANSWERED, 2), (_CONSENT_DECLINED, 1)],
    )
    def test_create_manual_activity_412_has_reason_code(self, body, reason_code):
        g, response = self._garmin_response(412, body)
        with (
            patch.object(g.client._api_session, "request", return_value=response),
            pytest.raises(garminconnect.GarminConnectConsentRequiredError) as exc_info,
        ):
            g.create_manual_activity(
                "2026-01-01T10:00:00.000", "Europe/Paris", "running", 5.0, 30, "Run"
            )
        assert exc_info.value.reason_code == reason_code
        assert str(exc_info.value) == f"API Error 412 - {body['message']}"


class TestHttpErrorMapping:
    """A 404 raises GarminConnectNotFoundError and a 412 with a reason code
    GarminConnectConsentRequiredError; other >=400 stay ConnectionError."""

    def _client(self, monkeypatch, resp):
        g = garminconnect.Garmin()
        c = g.client
        monkeypatch.setattr(c, "get_api_headers", dict)
        monkeypatch.setattr(c._api_session, "request", lambda *a, **k: resp)
        return c

    def test_404_raises_not_found(self, monkeypatch):
        c = self._client(monkeypatch, _FakeResp(404, {"error": "NotFoundException"}))
        with pytest.raises(garminconnect.GarminConnectNotFoundError):
            c._run_request("DELETE", "workout-service/workout/1")

    def test_not_found_is_backwards_compatible(self, monkeypatch):
        # Existing handlers catching GarminConnectConnectionError must still work.
        c = self._client(monkeypatch, _FakeResp(404, {"error": "NotFoundException"}))
        with pytest.raises(garminconnect.GarminConnectConnectionError):
            c._run_request("GET", "workout-service/workout/1")

    def test_500_stays_connection_error_not_not_found(self, monkeypatch):
        c = self._client(monkeypatch, _FakeResp(500, {"message": "boom"}))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("GET", "x")
        assert not isinstance(exc_info.value, garminconnect.GarminConnectNotFoundError)

    def test_412_without_reason_code_stays_connection_error(self, monkeypatch):
        body = {"message": "precondition failed"}
        c = self._client(monkeypatch, _FakeResp(412, body))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("POST", "upload-service/upload")
        assert str(exc_info.value) == "API Error 412 - precondition failed"
        assert not isinstance(
            exc_info.value, garminconnect.GarminConnectConsentRequiredError
        )

    @pytest.mark.parametrize(
        ("body", "reason_code"),
        [
            (_CONSENT_NEVER_ANSWERED, 2),
            (_CONSENT_DECLINED, 1),
            (_UPLOAD_CONSENT_DECLINED, 1),
        ],
        ids=["never-answered", "declined", "upload-declined"],
    )
    def test_412_reason_code_is_parsed(self, monkeypatch, body, reason_code):
        c = self._client(monkeypatch, _FakeResp(412, body))
        with pytest.raises(garminconnect.GarminConnectConsentRequiredError) as exc_info:
            c._run_request("POST", "activity-service/activity")
        assert exc_info.value.reason_code == reason_code

    @pytest.mark.parametrize(
        "resp",
        [
            _NotJSONResp(412, "<html>Precondition Failed</html>"),
            _FakeResp(412, ["not", "a", "dict"]),
            _FakeResp(412, {"message": "precondition failed"}),
            _FakeResp(412, {"reasonCode": "2"}),
            _FakeResp(412, {"reasonCode": 2.0}),
            _FakeResp(412, {"reasonCode": None}),
            _FakeResp(412, {"reasonCode": True}),
            _FakeResp(412, {"detailedImportResult": {"failures": []}}),
            _FakeResp(412, {"detailedImportResult": {"failures": "x"}}),
            _FakeResp(
                412,
                {"detailedImportResult": {"failures": [{"messages": [{"code": "1"}]}]}},
            ),
        ],
        ids=[
            "not-json",
            "list",
            "missing",
            "str",
            "float",
            "null",
            "bool",
            "upload-no-failures",
            "upload-bad-failures",
            "upload-str-code",
        ],
    )
    def test_412_without_usable_reason_code_is_not_consent(self, monkeypatch, resp):
        c = self._client(monkeypatch, resp)
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("POST", "activity-service/activity")
        assert not isinstance(
            exc_info.value, garminconnect.GarminConnectConsentRequiredError
        )
        assert exc_info.value.response is resp

    def test_consent_required_reason_code_defaults_to_none(self):
        # The constructor is unchanged; reason_code is set after creation.
        assert garminconnect.GarminConnectConsentRequiredError("x").reason_code is None

    def test_consent_required_is_backwards_compatible(self, monkeypatch):
        # Existing handlers catching GarminConnectConnectionError must still work.
        c = self._client(monkeypatch, _FakeResp(412, _CONSENT_DECLINED))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("POST", "upload-service/upload")
        assert isinstance(
            exc_info.value, garminconnect.GarminConnectConsentRequiredError
        )
        assert exc_info.value.reason_code == 1

    def test_upload_failure_message_text_is_used(self, monkeypatch):
        body = {
            "detailedImportResult": {
                "failures": [
                    {"messages": [{"code": 202, "content": "Duplicate Activity."}]}
                ]
            }
        }
        c = self._client(monkeypatch, _FakeResp(409, body))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("POST", "upload-service/upload")
        assert str(exc_info.value) == "API Error 409 - Duplicate Activity."

    def test_non_text_error_detail_is_left_out(self, monkeypatch):
        c = self._client(monkeypatch, _FakeResp(400, {"message": {"user": 123}}))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("GET", "x")
        assert str(exc_info.value) == "API Error 400"

    def _garmin(self, monkeypatch, resp):
        g = garminconnect.Garmin()
        monkeypatch.setattr(g.client, "get_api_headers", dict)
        monkeypatch.setattr(g.client._api_session, "request", lambda *a, **k: resp)
        monkeypatch.setattr(type(g.client), "is_authenticated", False)
        return g

    def test_connectapi_404_raises_not_found(self, monkeypatch):
        # Garmin.connectapi is wrapped by _handle_api_errors, which must not
        # downgrade GarminConnectNotFoundError back to a plain
        # GarminConnectConnectionError the way it does for other 4xx codes.
        g = self._garmin(monkeypatch, _FakeResp(404, {"error": "NotFoundException"}))
        with pytest.raises(garminconnect.GarminConnectNotFoundError):
            g.connectapi("some/path")

    def test_connectapi_412_raises_consent_required(self, monkeypatch):
        resp = _FakeResp(412, _CONSENT_NEVER_ANSWERED)
        g = self._garmin(monkeypatch, resp)
        with pytest.raises(garminconnect.GarminConnectConsentRequiredError) as exc_info:
            g.connectapi("some/path")
        assert exc_info.value.response is resp
        assert exc_info.value.reason_code == 2

    def test_connectapi_412_without_reason_code(self, monkeypatch):
        resp = _NotJSONResp(412, "Precondition Failed")
        g = self._garmin(monkeypatch, resp)
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            g.connectapi("some/path")
        assert not isinstance(
            exc_info.value, garminconnect.GarminConnectConsentRequiredError
        )
        assert exc_info.value.response is resp

    @pytest.mark.parametrize(
        ("resp", "consent"),
        [
            (_FakeResp(412, _CONSENT_DECLINED), True),
            (_FakeResp(412, {"message": "precondition failed"}), False),
        ],
        ids=["with-reason-code", "without"],
    )
    def test_raw_http_error_412_is_mapped_by_reason_code(self, resp, consent):
        from requests import HTTPError

        from garminconnect.api._common import _handle_api_errors

        class _Api:
            retry_attempts = 0

            @_handle_api_errors("Test call")
            def call(self, path):
                raise HTTPError("412 Precondition Failed", response=resp)

        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            _Api().call("x")
        assert (
            isinstance(exc_info.value, garminconnect.GarminConnectConsentRequiredError)
            is consent
        )
        assert exc_info.value.response is resp

    def test_connectapi_400_stays_connection_error_not_not_found(self, monkeypatch):
        g = self._garmin(monkeypatch, _FakeResp(400, {"message": "bad request"}))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            g.connectapi("some/path")
        assert not isinstance(exc_info.value, garminconnect.GarminConnectNotFoundError)

    def test_error_message_includes_safe_message_field(self, monkeypatch):
        c = self._client(monkeypatch, _FakeResp(500, {"message": "server error"}))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("GET", "x")
        assert "server error" in str(exc_info.value)

    def test_error_message_omits_raw_response_body(self, monkeypatch):
        body = "<html><body>internal hostname: db01.garmin.internal</body></html>"
        c = self._client(monkeypatch, _FakeResp(500, body))
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c._run_request("GET", "x")
        assert "db01.garmin.internal" not in str(exc_info.value)
        assert "API Error 500" in str(exc_info.value)

    def test_debug_log_omits_raw_response_body(self, monkeypatch, caplog):
        body = "<html><body>internal hostname: db01.garmin.internal</body></html>"
        c = self._client(monkeypatch, _FakeResp(500, body))
        with (
            caplog.at_level(logging.DEBUG, logger="garminconnect"),
            pytest.raises(garminconnect.GarminConnectConnectionError),
        ):
            c._run_request("GET", "x")
        assert "db01.garmin.internal" not in caplog.text
        assert "status=500" in caplog.text

    def test_di_exchange_failure_log_omits_response_body(self, caplog):
        """A failed DI exchange logs the status, never the token endpoint body."""
        c = client_mod.Client(verify_login=False)
        failed = type(
            "Resp", (), {"ok": False, "status_code": 400, "text": "ST-CANARY detail"}
        )()
        with (
            patch.object(c, "_http_post", return_value=failed),
            caplog.at_level(logging.DEBUG, logger="garminconnect"),
            pytest.raises(garminconnect.GarminConnectAuthenticationError),
        ):
            c._exchange_service_ticket("ST-CANARY")
        assert "HTTP 400" in caplog.text
        assert "ST-CANARY" not in caplog.text

    @pytest.mark.parametrize(
        "bad_path",
        [
            "foo/../bar",
            "foo?bar=1",
            "foo#fragment",
            # Percent-encoded variants: requests' requote_uri() decodes
            # unreserved characters (%2e -> .) after the guard would see a
            # literal-only match, so validation must run on the decoded path.
            "foo/%2e%2e/bar",
            "foo/%2E%2E/bar",
            "foo/%2e%2e%2fbar",
            "foo/%2e%2e;/bar",
            "foo/%3fbar=1",
            "foo\\..\\bar",
        ],
    )
    def test_rejects_path_with_traversal_or_query(self, monkeypatch, bad_path: str):
        c = self._client(monkeypatch, _FakeResp(200, {}))
        with pytest.raises(ValueError, match="Invalid API path"):
            c._run_request("GET", bad_path)

    @pytest.mark.parametrize(
        "path",
        [
            # A run of dots that doesn't form a ".." path segment (e.g. a
            # quoted display name like "first..last") must not be rejected
            # as traversal.
            "userprofile-service/first..last",
            "userprofile-service/foo...bar",
        ],
    )
    def test_accepts_path_with_dots_not_forming_traversal_segment(
        self, monkeypatch, path: str
    ):
        c = self._client(monkeypatch, _FakeResp(200, {"ok": True}))
        resp = c._run_request("GET", path)
        assert resp.status_code == 200

    def test_accepts_legitimate_path(self, monkeypatch):
        c = self._client(monkeypatch, _FakeResp(200, {"ok": True}))
        resp = c._run_request("GET", "/userprofile-service/socialProfile")
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# _run_request: 401 retry must rewind file bodies and keep custom headers
# ---------------------------------------------------------------------------


class Test401RetryFileRewind:
    """A 401 retry must not re-send a consumed file handle (empty upload)."""

    def _client(self, monkeypatch, request_fn):
        g = garminconnect.Garmin()
        c = g.client
        monkeypatch.setattr(c, "get_api_headers", dict)
        monkeypatch.setattr(c, "_refresh_session", lambda **_: None)
        monkeypatch.setattr(c._api_session, "request", request_fn)
        return c

    def _consuming_request(self, responses, read_sizes):
        """Fake session.request that drains file bodies like requests does."""

        def request(method, url, **kwargs):
            files = kwargs.get("files") or {}
            for value in files.values():
                fileobj = value[1] if isinstance(value, tuple) else value
                read_sizes.append(len(fileobj.read()))
            return responses.pop(0)

        return request

    def test_retry_rewinds_file_body(self, monkeypatch):
        read_sizes: list[int] = []
        responses = [_FakeResp(401, {}), _FakeResp(200, {"ok": True})]
        c = self._client(monkeypatch, self._consuming_request(responses, read_sizes))
        payload = b"FITDATA" * 100
        resp = c._run_request(
            "POST", "upload", files={"file": ("a.fit", io.BytesIO(payload))}
        )
        assert resp.status_code == 200
        # Attempt #1 and the retry must both read the full payload.
        assert read_sizes == [len(payload), len(payload)]

    def test_retry_restores_initial_position_not_zero(self, monkeypatch):
        read_sizes: list[int] = []
        responses = [_FakeResp(401, {}), _FakeResp(200, {"ok": True})]
        c = self._client(monkeypatch, self._consuming_request(responses, read_sizes))
        stream = io.BytesIO(b"HEADER" + b"BODY" * 10)
        stream.seek(6)  # caller intentionally skips a prefix
        c._run_request("POST", "upload", files={"file": ("a.fit", stream)})
        assert read_sizes[0] == read_sizes[1] == 40

    def test_unseekable_body_skips_retry_and_raises(self, monkeypatch):
        class UnseekableStream(io.BytesIO):
            def seekable(self):
                return False

        calls = []

        def request(method, url, **kwargs):
            calls.append(url)
            return _FakeResp(401, {})

        c = self._client(monkeypatch, request)
        with pytest.raises(garminconnect.GarminConnectConnectionError):
            c._run_request(
                "POST",
                "upload",
                files={"file": ("a.fit", UnseekableStream(b"DATA"))},
            )
        # No blind retry that would have sent an empty body.
        assert len(calls) == 1

    def test_retry_rewinds_mapping_files(self, monkeypatch):
        # requests accepts any Mapping for files (via to_key_val_list), so
        # position capture must not be limited to plain dicts.
        from types import MappingProxyType

        read_sizes: list[int] = []
        responses = [_FakeResp(401, {}), _FakeResp(200, {"ok": True})]
        c = self._client(monkeypatch, self._consuming_request(responses, read_sizes))
        payload = b"FITDATA" * 100
        files = MappingProxyType({"file": ("a.fit", io.BytesIO(payload))})
        resp = c._run_request("POST", "upload", files=files)
        assert resp.status_code == 200
        assert read_sizes == [len(payload), len(payload)]

    def test_generator_data_skips_retry_and_raises(self, monkeypatch):
        # A streamed (generator) body is consumed by attempt #1 and cannot be
        # rewound; the 401 must raise instead of resending the remainder.
        calls = []

        def request(method, url, **kwargs):
            calls.append(url)
            # Drain the streamed body like requests does.
            for _ in kwargs.get("data") or ():
                pass
            return _FakeResp(401, {})

        c = self._client(monkeypatch, request)

        def body():
            yield b"chunk1"
            yield b"chunk2"

        with pytest.raises(garminconnect.GarminConnectConnectionError):
            c._run_request("POST", "upload", data=body())
        assert len(calls) == 1

    def test_restore_file_positions_false_when_seek_missing(self):
        # A duck-typed stream with seekable()/tell() but no seek() must make
        # restoration fail (AttributeError caught) rather than raise.
        class NoSeekStream:
            def read(self, n: int = -1) -> bytes:
                return b""

            def seekable(self) -> bool:
                return True

            def tell(self) -> int:
                return 0

        assert client_mod._restore_file_positions([(NoSeekStream(), 0)]) is False

    def test_retry_keeps_custom_headers(self, monkeypatch):
        seen_headers = []
        responses = [_FakeResp(401, {}), _FakeResp(200, {"ok": True})]

        def request(method, url, **kwargs):
            seen_headers.append(kwargs.get("headers") or {})
            return responses.pop(0)

        c = self._client(monkeypatch, request)
        c._run_request(
            "POST",
            "upload",
            headers={"NK": "NT", "User-Agent": "GCM-iOS-5.7.2.1"},
        )
        assert seen_headers[1].get("NK") == "NT"
        assert seen_headers[1].get("User-Agent") == "GCM-iOS-5.7.2.1"


# ---------------------------------------------------------------------------
# Error-message sanitization
# ---------------------------------------------------------------------------


class TestErrorMessageSanitization:
    """Exception messages must not embed raw server responses or token content."""

    def test_di_refresh_error_omits_response_body(self):
        c = client_mod.Client(verify_login=False)
        c.di_refresh_token = "refresh"
        c.di_client_id = "client"

        class FakeResp:
            ok = False
            status_code = 500
            text = "internal stack trace: db01.garmin.internal"

        with patch.object(c, "_http_post", return_value=FakeResp()):
            with pytest.raises(
                garminconnect.GarminConnectAuthenticationError
            ) as exc_info:
                c._refresh_di_token()

        assert "db01.garmin.internal" not in str(exc_info.value)
        assert "500" in str(exc_info.value)

    def test_loads_error_omits_token_content(self):
        c = client_mod.Client(verify_login=False)
        with pytest.raises(garminconnect.GarminConnectConnectionError) as exc_info:
            c.loads('{"di_token": "SECRET_TOKEN_VALUE"')
        assert "SECRET_TOKEN_VALUE" not in str(exc_info.value)


# ---------------------------------------------------------------------------
# JWT handling
# ---------------------------------------------------------------------------


def _b64url(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def _make_jwt(header: dict[str, Any], payload: dict[str, Any]) -> str:
    return f"{_b64url(header)}.{_b64url(payload)}.signature"


class TestJwtHandling:
    """JWT payload decoding should reject unsigned tokens and parse known claims."""

    def test_extract_client_id_rejects_alg_none(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "none"}, {"client_id": "12345"})
        assert c._extract_client_id_from_jwt(token) is None

    def test_extract_client_id_parses_valid_claim(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "RS256"}, {"client_id": 12345})
        assert c._extract_client_id_from_jwt(token) == "12345"

    def test_extract_client_id_returns_none_when_claim_missing(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "RS256"}, {"sub": "user"})
        assert c._extract_client_id_from_jwt(token) is None

    def test_token_expires_soon_rejects_alg_none(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "none"}, {"exp": int(time.time()) + 60})
        c.di_token = token
        assert c._token_expires_soon() is False

    def test_token_expires_soon_true_when_close_to_expiry(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "RS256"}, {"exp": int(time.time()) + 60})
        c.di_token = token
        assert c._token_expires_soon() is True

    def test_token_expires_soon_false_when_far_from_expiry(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "RS256"}, {"exp": int(time.time()) + 3600})
        c.di_token = token
        assert c._token_expires_soon() is False

    def test_token_expires_soon_falls_back_to_jwt_web(self):
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "RS256"}, {"exp": int(time.time()) + 60})
        c.jwt_web = token
        assert c._token_expires_soon() is True

    def test_token_expires_soon_accepts_numeric_string_exp(self):
        # Some tokens encode 'exp' as a numeric string; it must still parse.
        c = client_mod.Client(verify_login=False)
        token = _make_jwt({"alg": "RS256"}, {"exp": str(int(time.time()) + 60)})
        c.di_token = token
        assert c._token_expires_soon() is True

    @pytest.mark.parametrize(
        "exp",
        [
            "not-a-number",  # non-numeric string -> would raise ValueError
            {"a": 1},  # non-empty dict     -> would raise TypeError
            [1],  # non-empty list     -> would raise TypeError
            None,  # missing / null
            "",  # empty string
            {},  # empty dict
            [],  # empty list
            True,  # bool is an int subclass; must be rejected
            False,
            "inf",  # non-finite string  -> parses, must be rejected
            "-inf",
            "nan",
            10**400,  # huge JSON int      -> would raise OverflowError
        ],
    )
    def test_token_expires_soon_survives_malformed_exp(self, exp: Any):
        # A hostile/MITM server can return an access token whose unverified
        # 'exp' claim is non-numeric, boolean, non-finite or overflowing.
        # int()/float() coercion must not raise and take down every
        # subsequent request. Malformed 'exp' is treated as "not expiring
        # soon" so the client stays usable.
        c = client_mod.Client(verify_login=False)
        c.di_token = _make_jwt({"alg": "RS256"}, {"exp": exp})
        assert c._token_expires_soon() is False


# ---------------------------------------------------------------------------
# update_workout (in-place PUT)
# ---------------------------------------------------------------------------


class TestUpdateWorkout:
    """``update_workout`` PUTs the full workout to /workout-service/workout/<id>."""

    def test_puts_to_workout_url_with_injected_id(self, garmin: garminconnect.Garmin):
        workout = {"workoutName": "Edited", "sportType": {"sportTypeId": 1}}
        with patch.object(garmin, "client") as client:
            client.put.return_value = {"workoutId": 123, "workoutName": "Edited"}
            result = garmin.update_workout(123, workout)

        args, kwargs = client.put.call_args
        assert args[0] == "connectapi"
        assert args[1] == "/workout-service/workout/123"
        assert kwargs["api"] is True
        assert kwargs["json"]["workoutId"] == 123
        assert kwargs["json"]["workoutName"] == "Edited"
        assert result == {"workoutId": 123, "workoutName": "Edited"}

    def test_injected_id_overrides_stray_workout_id(self, garmin: garminconnect.Garmin):
        workout = {"workoutId": 999, "workoutName": "Edited"}
        with patch.object(garmin, "client") as client:
            garmin.update_workout(123, workout)

        assert client.put.call_args.kwargs["json"]["workoutId"] == 123
        # caller dict is not mutated
        assert workout["workoutId"] == 999

    def test_accepts_json_string(self, garmin: garminconnect.Garmin):
        import json as _json

        with patch.object(garmin, "client") as client:
            garmin.update_workout(123, _json.dumps({"workoutName": "Edited"}))

        assert client.put.call_args.kwargs["json"]["workoutId"] == 123

    def test_rejects_non_positive_id(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="positive integer"):
                garmin.update_workout(0, {"workoutName": "Edited"})
        client.put.assert_not_called()

    def test_rejects_non_dict_payload(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="must be a JSON object"):
                garmin.update_workout(123, [1, 2, 3])  # type: ignore[arg-type]
        client.put.assert_not_called()

    def test_rejects_invalid_json_string(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="invalid workout_json string"):
                garmin.update_workout(123, "{not json")
        client.put.assert_not_called()


# ---------------------------------------------------------------------------
# push_workout_to_device
# ---------------------------------------------------------------------------


class TestPushWorkoutToDevice:
    """``push_workout_to_device`` POSTs a device message for a workout."""

    def test_pushes_with_explicit_ids(self, garmin: garminconnect.Garmin):
        with (
            patch.object(garmin, "get_workout_by_id") as get_workout_by_id,
            patch.object(garmin, "client") as client,
        ):
            get_workout_by_id.return_value = {"workoutName": "Easy Run"}
            client.post.return_value = {"result": "ok"}

            result = garmin.push_workout_to_device(123, 456)

        get_workout_by_id.assert_called_once_with(123)
        args, kwargs = client.post.call_args
        assert args[0] == "connectapi"
        assert args[1] == "/device-service/devicemessage/messages"
        assert kwargs["api"] is True
        payload = kwargs["json"][0]
        assert payload["deviceId"] == 456
        assert payload["metaDataId"] == 123
        assert payload["messageUrl"] == "workout-service/workout/FIT/123"
        assert payload["messageName"] == "Easy Run"
        assert result == {"result": "ok"}

    def test_defaults_to_last_used_device(self, garmin: garminconnect.Garmin):
        with (
            patch.object(garmin, "get_device_last_used") as get_device_last_used,
            patch.object(garmin, "get_workout_by_id") as get_workout_by_id,
            patch.object(garmin, "client") as client,
        ):
            get_device_last_used.return_value = {"userDeviceId": 789}
            get_workout_by_id.return_value = {"workoutName": "Easy Run"}

            garmin.push_workout_to_device(workout_id=123)

        get_device_last_used.assert_called_once()
        assert client.post.call_args.kwargs["json"][0]["deviceId"] == 789

    def test_defaults_to_last_workout(self, garmin: garminconnect.Garmin):
        with (
            patch.object(garmin, "get_workouts") as get_workouts,
            patch.object(garmin, "get_workout_by_id") as get_workout_by_id,
            patch.object(garmin, "client") as client,
        ):
            get_workouts.return_value = [{"workoutId": 555, "workoutName": "Last"}]
            get_workout_by_id.return_value = {"workoutName": "Last"}

            garmin.push_workout_to_device(device_id=456)

        get_workouts.assert_called_once_with(start=0, limit=1)
        get_workout_by_id.assert_called_once_with(555)
        assert client.post.call_args.kwargs["json"][0]["metaDataId"] == 555

    def test_raises_when_no_workouts_found(self, garmin: garminconnect.Garmin):
        with (
            patch.object(garmin, "get_workouts") as get_workouts,
            patch.object(garmin, "client") as client,
        ):
            get_workouts.return_value = []
            with pytest.raises(ValueError, match="No workouts found"):
                garmin.push_workout_to_device(device_id=456)
        client.post.assert_not_called()

    def test_rejects_non_positive_workout_id(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="positive integer"):
                garmin.push_workout_to_device(workout_id=0, device_id=456)
        client.post.assert_not_called()

    def test_rejects_non_positive_device_id(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="positive integer"):
                garmin.push_workout_to_device(workout_id=123, device_id=0)
        client.post.assert_not_called()


# ---------------------------------------------------------------------------
# Identifier validation on mutating/download/gear endpoints
# ---------------------------------------------------------------------------


class TestIdentifierValidation:
    """Methods that interpolate identifiers into URLs must validate them."""

    MALICIOUS = "123/../../userprofile-service/socialProfile"
    UUID = "3c814e7a-0db1-41a4-bdb8-4944db6fb8b3"

    @pytest.mark.parametrize(
        "method_name,args",
        [
            ("set_activity_name", (MALICIOUS, "title")),
            ("set_activity_type", (MALICIOUS, 2, "RUNNING", 1)),
            ("set_activity_privacy", (MALICIOUS, "private")),
            ("set_activity_description", (MALICIOUS, "desc")),
            ("download_activity", (MALICIOUS,)),
            ("get_gear_defaults", (MALICIOUS,)),
            ("delete_weigh_in", (MALICIOUS, "2026-01-01")),
            ("delete_blood_pressure", (MALICIOUS, "2026-01-01")),
        ],
    )
    def test_rejects_path_traversal_in_numeric_id(
        self, garmin: garminconnect.Garmin, method_name: str, args: tuple[Any, ...]
    ):
        method = getattr(garmin, method_name)
        with pytest.raises(ValueError):
            method(*args)

    def test_rejects_path_traversal_in_gear_uuid(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError):
            garmin.get_gear_stats(self.MALICIOUS)

    def test_rejects_path_traversal_in_add_gear(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError):
            garmin.add_gear_to_activity(self.MALICIOUS, 1)

    def test_rejects_invalid_activity_type(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError):
            garmin.set_gear_default("invalid!", self.UUID)

    def test_accepts_valid_gear_uuid(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value={}) as api:
            garmin.get_gear_stats(self.UUID)
        assert self.UUID in api.call_args[0][0]

    def test_delete_blood_pressure_validates_date(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            garmin.delete_blood_pressure("1", "not-a-date")


# ---------------------------------------------------------------------------
# get_next_scheduled_workout: earliest upcoming workout across this + next month
# ---------------------------------------------------------------------------


class TestGetNextScheduledWorkout:
    def test_returns_earliest_upcoming_workout_in_current_month(
        self, garmin: garminconnect.Garmin
    ):
        today = date.today()
        today_str = today.isoformat()
        later_str = (today + timedelta(days=10)).isoformat()

        garmin.get_scheduled_workouts = lambda year, month: {  # type: ignore[method-assign]
            "calendarItems": [
                {"itemType": "weight", "date": today_str},
                {"itemType": "workout", "date": later_str, "title": "Long run"},
            ]
        }

        result = garmin.get_next_scheduled_workout()
        assert result["title"] == "Long run"
        assert result["date"] == later_str

    def test_falls_back_to_next_month_when_current_month_has_none(
        self, garmin: garminconnect.Garmin
    ):
        """Current month has no eligible workout, so the result must come
        from next month, not just whichever month happens first in the
        merged list (issue: both months previously used the same date,
        so a stable sort could pick the wrong month's item for the wrong
        reason and the test wouldn't catch it).
        """
        today = date.today()
        next_month = today.month + 1 if today.month < 12 else 1
        next_month_year = today.year if today.month < 12 else today.year + 1
        next_month_date = date(next_month_year, next_month, 15).isoformat()

        requested_months: list[tuple[int, int]] = []

        def fake_get_scheduled_workouts(year, month):
            requested_months.append((year, month))
            if (year, month) == (today.year, today.month):
                return {"calendarItems": []}
            return {
                "calendarItems": [
                    {
                        "itemType": "workout",
                        "date": next_month_date,
                        "title": "Next month's run",
                    }
                ]
            }

        garmin.get_scheduled_workouts = fake_get_scheduled_workouts  # type: ignore[method-assign]

        result = garmin.get_next_scheduled_workout()

        assert requested_months == [
            (today.year, today.month),
            (next_month_year, next_month),
        ]
        assert result["title"] == "Next month's run"
        assert result["date"] == next_month_date

    def test_ignores_past_workouts(self, garmin: garminconnect.Garmin):
        today = date.today()
        past_str = (today - timedelta(days=1)).isoformat()

        garmin.get_scheduled_workouts = lambda year, month: {  # type: ignore[method-assign]
            "calendarItems": [{"itemType": "workout", "date": past_str}]
        }

        assert garmin.get_next_scheduled_workout() == {}

    def test_returns_empty_dict_when_nothing_scheduled(
        self, garmin: garminconnect.Garmin
    ):
        garmin.get_scheduled_workouts = lambda year, month: {"calendarItems": []}  # type: ignore[method-assign]

        assert garmin.get_next_scheduled_workout() == {}


# ---------------------------------------------------------------------------
# set_blood_pressure: pulse is optional, matching Garmin Connect's own UI (#426)
# ---------------------------------------------------------------------------


class TestSetBloodPressure:
    def test_includes_pulse_when_given(self, garmin: garminconnect.Garmin):
        with patch.object(garmin.client, "post") as mock_post:
            mock_post.return_value.json.return_value = {"success": True}
            garmin.set_blood_pressure(120, 80, pulse=65)

        payload = mock_post.call_args.kwargs["json"]
        assert payload["systolic"] == 120
        assert payload["diastolic"] == 80
        assert payload["pulse"] == 65

    def test_omits_pulse_when_not_given(self, garmin: garminconnect.Garmin):
        with patch.object(garmin.client, "post") as mock_post:
            mock_post.return_value.json.return_value = {"success": True}
            result = garmin.set_blood_pressure(120, 80)

        assert result == {"success": True}
        payload = mock_post.call_args.kwargs["json"]
        assert "pulse" not in payload

    def test_rejects_out_of_range_pulse(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="pulse"):
            garmin.set_blood_pressure(120, 80, pulse=300)


# ---------------------------------------------------------------------------
# ID validation: never truncate (int(1.9) == 1 would target another resource)
# ---------------------------------------------------------------------------


class TestCoercePositiveId:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(123, 123), ("123", 123), (" 123 ", 123), (123.0, 123)],
    )
    def test_accepts_integral_values(self, value: Any, expected: int):
        assert garminconnect._coerce_positive_id(value, "x") == expected

    @pytest.mark.parametrize(
        "value", [1.9, "1.9", "abc", "", None, True, [1], 0, -5, "0", 0.0]
    )
    def test_rejects_non_integral_or_non_positive(self, value: Any):
        with pytest.raises(ValueError, match="x must be"):
            garminconnect._coerce_positive_id(value, "x")

    def test_delete_activity_rejects_fractional_id_without_request(
        self, garmin: garminconnect.Garmin
    ):
        with (
            patch.object(garmin, "client") as client,
            pytest.raises(ValueError, match="whole number"),
        ):
            garmin.delete_activity(1.9)  # type: ignore[arg-type]
        client.request.assert_not_called()

    def test_delete_jetlag_trip_rejects_fractional_id_without_request(
        self, garmin: garminconnect.Garmin
    ):
        with (
            patch.object(garmin, "client") as client,
            pytest.raises(ValueError, match="whole number"),
        ):
            garmin.delete_jetlag_trip(1.9)  # type: ignore[arg-type]
        client.delete.assert_not_called()

    @pytest.mark.parametrize("workout_id", [42, "42", 42.0])
    def test_get_workout_by_id_still_accepts_existing_id_forms(
        self, garmin: garminconnect.Garmin, workout_id: Any
    ):
        with patch.object(garmin, "connectapi", return_value={}) as api:
            garmin.get_workout_by_id(workout_id)
        assert api.call_args[0][0].endswith("/workout/42")


# ---------------------------------------------------------------------------
# create_gear: matches the payload captured from Garmin Connect's "Add Gear"
# ---------------------------------------------------------------------------


class TestCreateGear:
    def test_builds_payload_matching_captured_request(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin.client, "post") as mock_post:
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                usage_type="DISTANCE",
                max_usage_distance_km=650,
                notes="My notes",
                activity_type_keys=["running"],
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload == {
            "uuid": None,
            "gearType": "SHOES",
            "brand": "Anta",
            "model": "A-Flash",
            "name": "Test",
            "firstUseDate": "2026-09-06",
            "maxUsageDate": None,
            "maxUsageDistanceMeters": 650000,
            "maxUsageDurationSeconds": 0,
            "usageType": "DISTANCE",
            "notes": "My notes",
            "associatedActivityTypes": [
                {
                    "activityTypeKey": "running",
                    "defaultGear": True,
                    "preferredGear": False,
                }
            ],
        }
        url = mock_post.call_args[0][1]
        assert url.endswith("/gear-service/gear/v2")

    def test_normalizes_lowercase_gear_and_usage_type(
        self, garmin: garminconnect.Garmin
    ):
        with patch.object(garmin.client, "post") as mock_post:
            garmin.create_gear(
                gear_type="shoes",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                usage_type="distance",
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload["gearType"] == "SHOES"
        assert payload["usageType"] == "DISTANCE"

    def test_does_not_uppercase_activity_type_key(self, garmin: garminconnect.Garmin):
        """activityTypeKey is lowercase in the confirmed payload — unlike
        set_gear_default()'s uppercase activityType convention.
        """
        with patch.object(garmin.client, "post") as mock_post:
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                activity_type_keys=["running"],
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload["associatedActivityTypes"][0]["activityTypeKey"] == "running"

    def test_rejects_invalid_first_use_date(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="not-a-date",
            )

    def test_rejects_empty_brand(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="brand"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
            )

    def test_omits_activity_types_by_default(self, garmin: garminconnect.Garmin):
        with patch.object(garmin.client, "post") as mock_post:
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload["associatedActivityTypes"] == []
        assert payload["maxUsageDistanceMeters"] == 0
        assert payload["maxUsageDurationSeconds"] == 0

    @pytest.mark.parametrize("kwargs", [{}, {"notes": ""}])
    def test_sends_null_without_notes(
        self, garmin: garminconnect.Garmin, kwargs: dict[str, str]
    ):
        """Garmin answers 400 to an empty string; the web form sends null."""
        with patch.object(garmin.client, "post") as mock_post:
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                **kwargs,
            )

        assert mock_post.call_args.kwargs["json"]["notes"] is None

    def test_rejects_non_finite_max_usage_distance(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="finite"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                max_usage_distance_km=float("inf"),
            )

    def test_rejects_non_finite_max_usage_duration(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="finite"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                max_usage_duration_min=float("nan"),
            )

    def test_rejects_sub_meter_max_usage_distance(self, garmin: garminconnect.Garmin):
        """A positive value that rounds to 0 meters would silently collide
        with the 'no threshold' sentinel instead of applying a threshold.
        """
        with pytest.raises(ValueError, match="max_usage_distance_km"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                max_usage_distance_km=0.0001,
            )

    def test_rejects_sub_second_max_usage_duration(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="max_usage_duration_min"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                max_usage_duration_min=0.001,
            )

    def test_rejects_string_activity_type_keys(self, garmin: garminconnect.Garmin):
        """A bare string is iterable — without a container-type check this
        would silently create one bogus association per character.
        """
        with pytest.raises(ValueError, match="activity_type_keys"):
            garmin.create_gear(
                gear_type="SHOES",
                brand="Anta",
                model="A-Flash",
                name="Test",
                first_use_date="2026-09-06",
                activity_type_keys="running",
            )


# ---------------------------------------------------------------------------
# Menstrual cycle writes / supporting reads
# ---------------------------------------------------------------------------

MENSTRUAL_TS = "2026-09-16T12:00:00.000"


class TestMenstrualCycle:
    def test_daily_log_posts_cleaned_snapshot(self, garmin: garminconnect.Garmin):
        garmin.profile_id = 99
        with (
            patch.object(
                garmin.client,
                "post",
                return_value={"calendarDate": "2026-09-01"},
            ) as mock_post,
            patch(
                "garminconnect.api.womens_health._fmt_ts_utc", return_value=MENSTRUAL_TS
            ),
        ):
            garmin.update_menstrual_daily_log(
                "2026-09-01",
                symptoms=["cramps", "FATIGUE"],
                moods=["FINE"],
                flow="medium",
                discharge=["CREAMY"],
                sex_drive="low",
                sexual_activity="protected",
                notes="hello",
                ovulation_day=True,
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload == {
            "calendarDate": "2026-09-01",
            "symptoms": ["CRAMPS", "FATIGUE"],
            "moods": ["FINE"],
            "flow": "MEDIUM",
            "discharge": ["CREAMY"],
            "sexDrive": "LOW",
            "sexualActivity": "PROTECTED",
            "notes": "hello",
            "ovulationDay": True,
            "reportTimestamp": MENSTRUAL_TS,
            "userProfilePk": 99,
        }
        url = mock_post.call_args[0][1]
        assert url.endswith(
            "/periodichealth-service/menstrualcycle/dailylog/2026-09-01"
        )
        assert mock_post.call_args.kwargs["api"] is True

    def test_daily_log_omits_empty_lists_and_keeps_empty_notes(
        self, garmin: garminconnect.Garmin
    ):
        with (
            patch.object(garmin.client, "post", return_value={}) as mock_post,
            patch(
                "garminconnect.api.womens_health._fmt_ts_utc", return_value=MENSTRUAL_TS
            ),
        ):
            garmin.update_menstrual_daily_log(
                "2026-09-01",
                symptoms=[],
                moods=[],
                discharge=[],
                notes="",
            )

        payload = mock_post.call_args.kwargs["json"]
        assert "symptoms" not in payload
        assert "moods" not in payload
        assert "discharge" not in payload
        assert "flow" not in payload
        assert payload["notes"] == ""
        assert payload["ovulationDay"] is False
        assert "userProfilePk" not in payload

    def test_daily_log_rejects_call_with_no_fields(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="at least one daily-log field"):
            garmin.update_menstrual_daily_log("2026-09-01")

    def test_daily_log_rejects_unknown_flow(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="flow must be one of"):
            garmin.update_menstrual_daily_log("2026-09-01", flow="SPOTTING")

    def test_daily_log_rejects_no_discharge_with_other_values(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="NO_DISCHARGE"):
            garmin.update_menstrual_daily_log(
                "2026-09-01", discharge=["NO_DISCHARGE", "CREAMY"]
            )

    def test_daily_log_rejects_pregnancy_symptom(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="symptoms\\[0\\]"):
            garmin.update_menstrual_daily_log("2026-09-01", symptoms=["HEARTBURN"])

    def test_calendar_posts_cycle_dates_lists(self, garmin: garminconnect.Garmin):
        garmin.profile_id = 99
        with (
            patch.object(garmin.client, "post", return_value={}) as mock_post,
            patch(
                "garminconnect.api.womens_health._fmt_ts_utc", return_value=MENSTRUAL_TS
            ),
        ):
            garmin.update_menstrual_calendar(
                "2026-09-01",
                "2026-09-10",
                [["2026-09-01", "2026-09-02"], ["2026-09-08"]],
                today_calendar_date="2026-09-16",
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload == {
            "userProfilePk": 99,
            "todayCalendarDate": "2026-09-16",
            "startDate": "2026-09-01",
            "endDate": "2026-09-10",
            "reportTimestamp": MENSTRUAL_TS,
            "cycleDatesLists": [
                ["2026-09-01", "2026-09-02"],
                ["2026-09-08"],
            ],
            "futureEditsByFE": True,
        }
        url = mock_post.call_args[0][1]
        assert url.endswith("/periodichealth-service/menstrualcycle/calendarupdates")
        assert "arrayOfCycles" not in payload

    def test_calendar_rejects_nonconsecutive_group(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="consecutive"):
            garmin.update_menstrual_calendar(
                "2026-09-01",
                "2026-09-10",
                [["2026-09-01", "2026-09-03"]],
            )

    def test_calendar_rejects_dates_outside_range(self, garmin: garminconnect.Garmin):
        with pytest.raises(ValueError, match="within startdate and enddate"):
            garmin.update_menstrual_calendar(
                "2026-09-01",
                "2026-09-05",
                [["2026-09-08"]],
            )

    def test_init_cycle_setup_posts_frontend_shape(self, garmin: garminconnect.Garmin):
        garmin.profile_id = 99
        with (
            patch.object(garmin.client, "post", return_value={}) as mock_post,
            patch(
                "garminconnect.api.womens_health._fmt_ts_utc", return_value=MENSTRUAL_TS
            ),
        ):
            garmin.init_menstrual_cycle_setup("2026-08-01", 5, 28)

        payload = mock_post.call_args.kwargs["json"]
        assert payload == {
            "userProfilePk": 99,
            "periodStartDate": "2026-08-01",
            "periodLength": 5,
            "cycleLength": 28,
            "reportTimestamp": MENSTRUAL_TS,
        }
        url = mock_post.call_args[0][1]
        assert url.endswith("/periodichealth-service/menstrualcycle/initCycleSetup")

    def test_confirm_period_start_posts_to_period_date(
        self, garmin: garminconnect.Garmin
    ):
        with (
            patch.object(garmin.client, "post", return_value={}) as mock_post,
            patch(
                "garminconnect.api.womens_health._fmt_ts_utc", return_value=MENSTRUAL_TS
            ),
        ):
            garmin.confirm_menstrual_period_start(
                "2026-09-08",
                4,
                28,
                predicted_cycle=True,
            )

        payload = mock_post.call_args.kwargs["json"]
        assert payload["periodStartDate"] == "2026-09-08"
        assert payload["predictedCycle"] is True
        assert payload["hasSpecifiedPeriodLength"] is True
        assert payload["hasSpecifiedCycleLength"] is True
        url = mock_post.call_args[0][1]
        assert url.endswith("/periodichealth-service/menstrualcycle/2026-09-08")

    def test_update_settings_merges_with_current_profile(
        self, garmin: garminconnect.Garmin
    ):
        current = {
            "id": 99,
            "userMenstrualCycleSettings": {
                "menstrualCycleType": "REGULAR",
                "flowTracking": True,
                "physicalSymptomsTracking": True,
            },
        }
        with (
            patch.object(garmin, "get_user_profile", return_value=current),
            patch.object(garmin.client, "put", return_value={}) as mock_put,
        ):
            garmin.update_menstrual_settings({"flowTracking": False})

        assert mock_put.call_args.kwargs["json"] == {
            "id": 99,
            "userMenstrualCycleSettings": {
                "menstrualCycleType": "REGULAR",
                "flowTracking": False,
                "physicalSymptomsTracking": True,
            },
        }
        url = mock_put.call_args[0][1]
        assert url.endswith("/userprofile-service/userprofile/user-settings")
        assert mock_put.call_args.kwargs["api"] is True

    def test_update_settings_keeps_explicit_user_settings_id(
        self, garmin: garminconnect.Garmin
    ):
        current = {
            "id": 11,
            "userMenstrualCycleSettings": {"flowTracking": True},
        }
        with (
            patch.object(garmin, "get_user_profile", return_value=current),
            patch.object(garmin.client, "put", return_value={}) as mock_put,
        ):
            garmin.update_menstrual_settings(
                {"moodTracking": True}, user_settings_id=99
            )

        payload = mock_put.call_args.kwargs["json"]
        assert payload["id"] == 99
        assert payload["userMenstrualCycleSettings"] == {
            "flowTracking": True,
            "moodTracking": True,
        }

    def test_last_confirmed_and_summary_urls(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value={}) as mock:
            garmin.get_menstrual_last_confirmed("2026-09-16")
        assert mock.call_args[0][0].endswith(
            "/periodichealth-service/menstrualcycle/lastconfirmed/2026-09-16"
        )
        with patch.object(garmin, "connectapi", return_value={}) as mock:
            garmin.get_menstrual_cycle_summary("2026-09-16")
        assert mock.call_args[0][0].endswith(
            "/periodichealth-service/menstrualcycle/summary/2026-09-16"
        )

    def test_reports_rejects_unsupported_cycle_count(
        self, garmin: garminconnect.Garmin
    ):
        with pytest.raises(ValueError, match="number_of_cycles"):
            garmin.get_menstrual_reports("2026-09-16", 2)

    def test_reports_builds_query(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value={}) as mock:
            garmin.get_menstrual_reports(
                "2026-09-16",
                6,
                next_report=True,
                today_calendar_date="2026-09-16",
            )
        url = mock.call_args[0][0]
        assert url.endswith(
            "/periodichealth-service/reports/menstrualcycle/6/2026-09-16"
        )
        assert mock.call_args.kwargs["params"] == {
            "next": "true",
            "reportType": "CYCLE",
            "todayCalendarDate": "2026-09-16",
        }


# ---------------------------------------------------------------------------
# Jet Lag Adviser trips
# ---------------------------------------------------------------------------


def _jetlag_flight(**overrides: Any) -> dict[str, Any]:
    return {
        "originLocation": "Portland, OR, United States",
        "originTimezone": "-07:00",
        "originTimestamp": "2026-10-04T15:20:00.00",
        "destinationLocation": "Melbourne, VIC 3004, Australia",
        "destinationTimezone": "+11:00",
        "destinationTimestamp": "2026-10-06T06:45:00.00",
    } | overrides


class TestJetLagTrips:
    """Jet Lag Adviser trips live under /jetlag-service/jetlag/trip."""

    def test_get_trips_requests_all(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "connectapi", return_value=[]) as mock:
            assert garmin.get_jetlag_trips() == []
        mock.assert_called_once_with("/jetlag-service/jetlag/trip/all")

    def test_add_posts_trip_with_user_id(self, garmin: garminconnect.Garmin):
        garmin.profile_id = 99
        flight = _jetlag_flight()
        with patch.object(garmin, "client") as client:
            client.post.return_value = {"tripId": 7}
            result = garmin.add_jetlag_trip("2026-10-04", "2026-10-09", [flight])

        args, kwargs = client.post.call_args
        assert args == ("connectapi", "/jetlag-service/jetlag/trip")
        assert kwargs["api"] is True
        assert kwargs["json"] == {
            "startDate": "2026-10-04",
            "endDate": "2026-10-09",
            "flights": [flight],
            "userId": 99,
        }
        assert result == {"tripId": 7}

    @pytest.mark.parametrize("offset", ["-12:00", "+05:45", "+14:00"])
    def test_add_accepts_real_offsets(self, garmin: garminconnect.Garmin, offset: str):
        flight = _jetlag_flight(destinationTimezone=offset)
        with patch.object(garmin, "client") as client:
            garmin.add_jetlag_trip("2026-10-04", "2026-10-09", [flight])
        assert client.post.call_args.kwargs["json"]["flights"] == [flight]

    def test_add_omits_user_id_without_profile(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            garmin.add_jetlag_trip("2026-10-04", "2026-10-09", [_jetlag_flight()])
        assert "userId" not in client.post.call_args.kwargs["json"]

    def test_update_puts_trip_id_on_trip_and_flights(
        self, garmin: garminconnect.Garmin
    ):
        flight = _jetlag_flight(flightId=5, tripId=999)
        with patch.object(garmin, "client") as client:
            garmin.update_jetlag_trip("7", "2026-10-04", "2026-10-12", [flight])

        args, kwargs = client.put.call_args
        assert args == ("connectapi", "/jetlag-service/jetlag/trip")
        assert kwargs["api"] is True
        assert kwargs["json"]["tripId"] == 7
        assert kwargs["json"]["endDate"] == "2026-10-12"
        assert kwargs["json"]["flights"] == [flight | {"tripId": 7}]
        # caller dict is not mutated
        assert flight["tripId"] == 999

    def test_delete_uses_trip_id_in_path(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            garmin.delete_jetlag_trip(7)
        client.delete.assert_called_once_with(
            "connectapi", "/jetlag-service/jetlag/trip/7", api=True
        )

    @pytest.mark.parametrize("method", ["update_jetlag_trip", "delete_jetlag_trip"])
    def test_rejects_non_positive_trip_id(
        self, garmin: garminconnect.Garmin, method: str
    ):
        args: tuple[Any, ...] = (0,)
        if method == "update_jetlag_trip":
            args += ("2026-10-04", "2026-10-09", [_jetlag_flight()])
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="positive integer"):
                getattr(garmin, method)(*args)
        assert not client.method_calls

    def test_rejects_end_before_start(self, garmin: garminconnect.Garmin):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match="start date cannot be after"):
                garmin.add_jetlag_trip("2026-10-09", "2026-10-04", [_jetlag_flight()])
        client.post.assert_not_called()

    @pytest.mark.parametrize(
        ("flights", "message"),
        [
            ([], "non-empty list"),
            (["flight"], r"flights\[0\] must be a dictionary"),
            (
                [_jetlag_flight(originLocation="")],
                r"flights\[0\] is missing originLocation",
            ),
            (
                [_jetlag_flight(destinationTimezone="Australia/Melbourne")],
                "destinationTimezone must be a UTC offset",
            ),
            (
                [_jetlag_flight(originTimezone="+99:99")],
                "originTimezone must be a UTC offset",
            ),
            (
                [_jetlag_flight(originTimezone="+15:00")],
                "originTimezone must be a UTC offset",
            ),
            # Format-valid but outside the real -12:00..+14:00 range.
            (
                [_jetlag_flight(originTimezone="-13:00")],
                "originTimezone must be a UTC offset",
            ),
            (
                [_jetlag_flight(destinationTimezone="+14:30")],
                "destinationTimezone must be a UTC offset",
            ),
            (
                [_jetlag_flight(originTimestamp="2026-10-04 3:20pm")],
                r"invalid flights\[0\]\.originTimestamp",
            ),
            (
                [_jetlag_flight(destinationTimestamp="2026-10-06")],
                r"invalid flights\[0\]\.destinationTimestamp: must hold a date",
            ),
            (
                [_jetlag_flight(originTimestamp="2026-10-04T25:00:00")],
                r"invalid flights\[0\]\.originTimestamp",
            ),
            (
                [_jetlag_flight(originTimestamp="2026-10-04T15:20:00-07:00")],
                "local time without an offset",
            ),
        ],
    )
    def test_rejects_invalid_flights(
        self, garmin: garminconnect.Garmin, flights: list[Any], message: str
    ):
        with patch.object(garmin, "client") as client:
            with pytest.raises(ValueError, match=message):
                garmin.add_jetlag_trip("2026-10-04", "2026-10-09", flights)
        client.post.assert_not_called()


# ---------------------------------------------------------------------------
# Activity upload filename handling
# ---------------------------------------------------------------------------


class TestActivityUpload:
    """import_activity() must pass filenames to requests without extra quoting."""

    def test_import_activity_passes_filename_without_extra_quotes(self, tmp_path):
        fit_file = tmp_path / "activity.fit"
        fit_file.write_bytes(b"fake-fit-data")
        g = garminconnect.Garmin("user@example.com", "secret")

        with patch.object(g.client, "post", return_value={}) as mock_post:
            g.import_activity(str(fit_file))

        files = mock_post.call_args.kwargs["files"]
        filename = files["file"][0]
        assert filename == "activity.fit"
        assert not filename.startswith('"')
        assert not filename.endswith('"')

    @pytest.mark.parametrize(
        ("successes", "failures", "status"),
        [
            ([{"internalId": 5}], [], "uploaded"),
            ([], [{"messages": [{"code": 1, "content": "Corrupt"}]}], "failed"),
            ([{"internalId": 5}], [{"messages": []}], "uploaded"),
        ],
        ids=["success", "failure", "mixed"],
    )
    def test_import_activity_returns_garmins_answer(
        self, tmp_path, successes, failures, status
    ):
        fit_file = tmp_path / "activity.fit"
        fit_file.write_bytes(b"x")
        g = garminconnect.Garmin()
        body = {"detailedImportResult": {"successes": successes, "failures": failures}}
        with patch.object(g.client, "post", return_value=body):
            result = g.import_activity(str(fit_file))
        assert result == {**body, "status": status, "fileName": "activity.fit"}

    def test_import_activity_without_a_body(self, tmp_path):
        fit_file = tmp_path / "activity.fit"
        fit_file.write_bytes(b"x")
        g = garminconnect.Garmin()
        with patch.object(g.client, "post", return_value={}):
            result = g.import_activity(str(fit_file))
        assert result == {"status": "uploaded", "fileName": "activity.fit"}


# ---------------------------------------------------------------------------
# Errors for old garth tokens and missing login
# ---------------------------------------------------------------------------


class TestLegacyTokenErrors:
    """Upgraders from garth-based versions get an actionable error."""

    @pytest.mark.parametrize("filename", ["oauth1_token.json", "oauth2_token.json"])
    def test_garth_tokenstore_without_credentials_explains(self, tmp_path, filename):
        (tmp_path / filename).write_text("{}")
        g = garminconnect.Garmin()
        with pytest.raises(
            garminconnect.GarminConnectAuthenticationError, match="garth-format"
        ):
            g.login(str(tmp_path))

    def test_garth_tokenstore_with_credentials_logs_in(self, tmp_path):
        (tmp_path / "oauth1_token.json").write_text("{}")
        g = garminconnect.Garmin("user@example.com", "secret")
        with (
            patch.object(g.client, "login", return_value=(None, None)) as mock_login,
            patch.object(g.client, "dump"),
            patch.object(g, "_load_profile_and_settings"),
        ):
            g.login(str(tmp_path))
        mock_login.assert_called_once()

    def test_empty_tokenstore_keeps_generic_error(self, tmp_path):
        g = garminconnect.Garmin()
        with pytest.raises(
            garminconnect.GarminConnectAuthenticationError,
            match="Username and password",
        ):
            g.login(str(tmp_path))

    def test_new_tokens_next_to_garth_tokens_are_not_legacy(self, tmp_path):
        (tmp_path / "oauth1_token.json").write_text("{}")
        (tmp_path / "garmin_tokens.json").write_text("{}")
        assert not garminconnect._is_legacy_garth_tokenstore(str(tmp_path))

    def test_api_call_without_login_says_to_login(self):
        g = garminconnect.Garmin()
        with pytest.raises(
            garminconnect.GarminConnectAuthenticationError, match=r"login\(\) first"
        ):
            g.client.get_api_headers()
