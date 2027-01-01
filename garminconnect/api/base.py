"""Core of the Garmin Connect API wrapper: construction, login, transport and profile."""

import contextlib
import functools
import os
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, tzinfo
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from requests import HTTPError

from .. import client
from ..exceptions import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
    _LoginInterruptedError,
)
from ..token_store import TokenStore
from ._common import (
    VALID_CONSENT_FEATURE_TYPES,
    _coerce_positive_id,
    _extract_status_code,
    _handle_api_errors,
    _is_legacy_garth_tokenstore,
    _is_retryable,
    _looks_like_json,
    _validate_consent_locale,
    _validate_consent_type_id,
    _validate_date_format,
    logger,
)

if TYPE_CHECKING:
    from ..typed import TypedGarmin
    from . import Garmin


# How long a timezone lookup that failed on a network or server error is left
# alone before it is tried again, so an outage doesn't slow down every call.
_TIME_ZONE_RETRY_SECONDS = 60.0


def _profile_fetch_error(exc: Exception, what: str, final: bool) -> Exception | None:
    """Map a failed profile/settings fetch to the exception to raise, if any.

    Only a definitive rejection (401/403, after the transport has already
    tried a token refresh) is an authentication error: login() treats that as
    a stale token cache and falls back to a full credential login, so a
    network failure or server error must never look like one. A 429 is
    raised as a rate limit straight away, since retrying only makes it worse.
    Anything else is transient: ``None`` (retry) until the final attempt,
    then a connection error.
    """
    if isinstance(exc, GarminConnectAuthenticationError):
        # The transport could not refresh a rejected token.
        return GarminConnectAuthenticationError(f"Failed to retrieve {what}: {exc}")
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        return GarminConnectAuthenticationError(
            f"Failed to retrieve {what}: token rejected (HTTP {status})"
        )
    if status == 429:
        return GarminConnectTooManyRequestsError(
            f"Failed to retrieve {what}: rate limited (HTTP 429)"
        )
    if not final:
        return None
    if isinstance(
        exc, requests.exceptions.ConnectionError | requests.exceptions.Timeout
    ):
        reason = "network error"
    elif status is not None:
        reason = f"HTTP {status}"
    else:
        reason = type(exc).__name__
    return GarminConnectConnectionError(f"Failed to retrieve {what}: {reason}")


class GarminBase:
    """Shared state and core calls of :class:`garminconnect.Garmin`.

    The domain mixins in this package build on it; ``Garmin`` combines them.
    """

    class ActivityDownloadFormat(Enum):
        """Activity variables."""

        ORIGINAL = auto()
        TCX = auto()
        GPX = auto()
        KML = auto()
        CSV = auto()

    class ActivityUploadFormat(Enum):
        FIT = auto()
        GPX = auto()
        TCX = auto()

    def __init__(
        self,
        email: str | None = None,
        password: str | None = None,
        is_cn: bool = False,
        prompt_mfa: Callable[[], str] | None = None,
        return_on_mfa: bool = False,
        retry_attempts: int = 3,
        retry_min_wait: float = 1.0,
        retry_max_wait: float = 10.0,
        verify_login: bool = True,
    ) -> None:
        """Create a new class instance.

        :param retry_attempts: Retries for transient 5xx / network errors on
            ``connectapi``, ``connectwebproxy`` and ``download``. Defaults to
            ``3``; set to ``0`` to disable. 401, 429 and 4xx always fail fast
            regardless.
        :param retry_min_wait: Initial backoff in seconds; grows exponentially
            with jitter between attempts.
        :param retry_max_wait: Upper bound on the backoff in seconds.
        :param verify_login: When ``True`` (default), each login strategy's
            token is validated against the API tier before the chain accepts
            it, so a token the API rejects (401/403) is discarded and the next
            strategy is tried. Set ``False`` for the legacy "first token wins"
            behavior.
        """
        # Validate input types
        if email is not None and not isinstance(email, str):
            raise ValueError("email must be a string or None")
        if password is not None and not isinstance(password, str):
            raise ValueError("password must be a string or None")
        if not isinstance(is_cn, bool):
            raise ValueError("is_cn must be a boolean")
        if not isinstance(return_on_mfa, bool):
            raise ValueError("return_on_mfa must be a boolean")
        if isinstance(retry_attempts, bool) or not isinstance(retry_attempts, int):
            raise ValueError("retry_attempts must be an int")
        if retry_attempts < 0:
            raise ValueError("retry_attempts must be non-negative")
        if not isinstance(verify_login, bool):
            raise ValueError("verify_login must be a boolean")

        self.username = email
        self.password = password
        self.is_cn = is_cn
        self.prompt_mfa = prompt_mfa
        self.return_on_mfa = return_on_mfa
        self.retry_attempts = retry_attempts
        self.retry_min_wait = float(retry_min_wait)
        self.retry_max_wait = float(retry_max_wait)
        self.verify_login = verify_login

        self.garmin_connect_user_settings_url = (
            "/userprofile-service/userprofile/user-settings"
        )
        self.garmin_connect_userprofile_settings_url = (
            "/userprofile-service/userprofile/settings"
        )
        self.garmin_connect_personal_information_url = (
            "/userprofile-service/userprofile/personal-information"
        )
        self.garmin_connect_devices_url = "/device-service/deviceregistration/devices"
        self.garmin_connect_device_url = "/device-service/deviceservice"

        self.garmin_connect_devicemessage_url = "/device-service/devicemessage/messages"

        self.garmin_connect_primary_device_url = (
            "/web-gateway/device-info/primary-training-device"
        )

        self.garmin_connect_solar_url = "/web-gateway/solar"
        self.garmin_connect_weight_url = "/weight-service"
        self.garmin_connect_daily_summary_url = "/usersummary-service/usersummary/daily"
        self.garmin_connect_metrics_url = "/metrics-service/metrics/maxmet/daily"
        self.garmin_connect_biometric_url = "/biometric-service/biometric"

        self.garmin_connect_biometric_stats_url = "/biometric-service/stats"
        self.garmin_connect_heart_rate_zones_url = "/biometric-service/heartRateZones"
        self.garmin_connect_power_zones_url = "/biometric-service/powerZones"
        self.garmin_connect_daily_hydration_url = (
            "/usersummary-service/usersummary/hydration/daily"
        )
        self.garmin_connect_set_hydration_url = (
            "/usersummary-service/usersummary/hydration/log"
        )
        self.garmin_connect_daily_stats_steps_url = (
            "/usersummary-service/stats/steps/daily"
        )
        self.garmin_connect_weekly_stats_steps_url = (
            "/usersummary-service/stats/steps/weekly"
        )
        self.garmin_connect_weekly_stats_stress_url = (
            "/usersummary-service/stats/stress/weekly"
        )
        self.garmin_connect_weekly_stats_intensity_minutes_url = (
            "/usersummary-service/stats/im/weekly"
        )
        self.garmin_connect_personal_record_url = (
            "/personalrecord-service/personalrecord/prs"
        )
        self.garmin_connect_earned_badges_url = "/badge-service/badge/earned"
        self.garmin_connect_available_badges_url = "/badge-service/badge/available"
        self.garmin_connect_adhoc_challenges_url = (
            "/adhocchallenge-service/adHocChallenge/historical"
        )
        self.garmin_connect_badge_challenges_url = (
            "/badgechallenge-service/badgeChallenge/completed"
        )
        self.garmin_connect_available_badge_challenges_url = (
            "/badgechallenge-service/badgeChallenge/available"
        )
        self.garmin_connect_non_completed_badge_challenges_url = (
            "/badgechallenge-service/badgeChallenge/non-completed"
        )
        self.garmin_connect_inprogress_virtual_challenges_url = (
            "/badgechallenge-service/virtualChallenge/inProgress"
        )
        self.garmin_connect_daily_sleep_url = (
            "/wellness-service/wellness/dailySleepData"
        )
        self.garmin_connect_daily_stress_url = "/wellness-service/wellness/dailyStress"
        self.garmin_connect_hill_score_url = "/metrics-service/metrics/hillscore"

        self.garmin_connect_daily_body_battery_url = (
            "/wellness-service/wellness/bodyBattery/reports/daily"
        )

        self.garmin_connect_body_battery_events_url = (
            "/wellness-service/wellness/bodyBattery/events"
        )

        self.garmin_connect_blood_pressure_endpoint = (
            "/bloodpressure-service/bloodpressure/range"
        )

        self.garmin_connect_set_blood_pressure_endpoint = (
            "/bloodpressure-service/bloodpressure"
        )

        self.garmin_connect_endurance_score_url = (
            "/metrics-service/metrics/endurancescore"
        )
        self.garmin_connect_running_tolerance_url = (
            "/metrics-service/metrics/runningtolerance/stats"
        )
        self.garmin_connect_menstrual_calendar_url = (
            "/periodichealth-service/menstrualcycle/calendar"
        )

        self.garmin_connect_menstrual_cycle_url = (
            "/periodichealth-service/menstrualcycle"
        )
        self.garmin_connect_menstrual_dayview_url = (
            "/periodichealth-service/menstrualcycle/dayview"
        )
        self.garmin_connect_menstrual_dailylog_url = (
            "/periodichealth-service/menstrualcycle/dailylog"
        )
        self.garmin_connect_menstrual_calendar_updates_url = (
            "/periodichealth-service/menstrualcycle/calendarupdates"
        )
        self.garmin_connect_menstrual_init_cycle_setup_url = (
            "/periodichealth-service/menstrualcycle/initCycleSetup"
        )
        self.garmin_connect_menstrual_lastconfirmed_url = (
            "/periodichealth-service/menstrualcycle/lastconfirmed"
        )
        self.garmin_connect_menstrual_summary_url = (
            "/periodichealth-service/menstrualcycle/summary"
        )
        self.garmin_connect_menstrual_reports_url = (
            "/periodichealth-service/reports/menstrualcycle"
        )
        self.garmin_connect_pregnancy_snapshot_url = (
            "/periodichealth-service/menstrualcycle/pregnancysnapshot"
        )
        self.garmin_connect_jetlag_trip_url = "/jetlag-service/jetlag/trip"
        self.garmin_connect_goals_url = "/goal-service/goal/goals"

        self.garmin_connect_rhr_url = "/userstats-service/wellness/daily"

        self.garmin_connect_hrv_url = "/hrv-service/hrv"

        self.garmin_connect_training_readiness_url = (
            "/metrics-service/metrics/trainingreadiness"
        )

        self.garmin_connect_training_load_balance_url = (
            "/metrics-service/metrics/trainingloadbalance"
        )
        self.garmin_connect_daily_training_status_url = (
            "/metrics-service/metrics/trainingstatus/daily"
        )
        self.garmin_connect_race_predictor_url = (
            "/metrics-service/metrics/racepredictions"
        )
        self.garmin_connect_training_status_url = (
            "/metrics-service/metrics/trainingstatus/aggregated"
        )
        self.garmin_connect_user_summary_chart = (
            "/wellness-service/wellness/dailySummaryChart"
        )
        self.garmin_connect_floors_chart_daily_url = (
            "/wellness-service/wellness/floorsChartData/daily"
        )
        self.garmin_connect_heartrates_daily_url = (
            "/wellness-service/wellness/dailyHeartRate"
        )
        self.garmin_connect_daily_respiration_url = (
            "/wellness-service/wellness/daily/respiration"
        )
        self.garmin_connect_daily_spo2_url = "/wellness-service/wellness/daily/spo2"
        self.garmin_connect_daily_intensity_minutes = (
            "/wellness-service/wellness/daily/im"
        )
        self.garmin_daily_events_url = "/wellness-service/wellness/dailyEvents"
        self.garmin_connect_activities = (
            "/activitylist-service/activities/search/activities"
        )
        self.garmin_connect_activities_count = "/activitylist-service/activities/count"
        self.garmin_connect_activities_baseurl = "/activitylist-service/activities/"
        self.garmin_connect_activity = "/activity-service/activity"
        self.garmin_connect_activity_types = "/activity-service/activity/activityTypes"
        self.garmin_connect_activity_fordate = "/mobile-gateway/heartRate/forDate"
        self.garmin_connect_fitnessstats = "/fitnessstats-service/activity"
        self.garmin_connect_fitnessage = "/fitnessage-service/fitnessage"

        self.garmin_connect_fit_download = "/download-service/files/activity"
        self.garmin_connect_health_snapshot_download = (
            "/download-service/files/wellness"
        )
        self.garmin_connect_tcx_download = "/download-service/export/tcx/activity"
        self.garmin_connect_gpx_download = "/download-service/export/gpx/activity"
        self.garmin_connect_kml_download = "/download-service/export/kml/activity"
        self.garmin_connect_csv_download = "/download-service/export/csv/activity"

        self.garmin_connect_upload = "/upload-service/upload"

        self.garmin_connect_gear = "/gear-service/gear/filterGear"
        self.garmin_connect_gear_baseurl = "/gear-service/gear"

        self.garmin_request_reload_url = "/wellness-service/wellness/epoch/request"

        self.garmin_workouts = "/workout-service"

        self.garmin_workouts_schedule_url = f"{self.garmin_workouts}/schedule"

        self.garmin_calendar = "/calendar-service"
        self.garmin_scheduled_workouts_url = f"{self.garmin_calendar}"

        self.garmin_nutrition = "/nutrition-service"

        self.garmin_connect_nutrition_daily_food_logs = (
            f"{self.garmin_nutrition}/food/logs"
        )
        self.garmin_connect_nutrition_daily_meals = f"{self.garmin_nutrition}/meals"
        self.garmin_connect_nutrition_daily_settings = (
            f"{self.garmin_nutrition}/settings"
        )

        self.garmin_golf = "/gcs-golfcommunity/api/v2"
        self.garmin_golf_scorecard_summary = f"{self.garmin_golf}/scorecard/summary"
        self.garmin_golf_scorecard_detail = f"{self.garmin_golf}/scorecard/detail"
        self.garmin_golf_shot = f"{self.garmin_golf}/shot/scorecard"
        self.garmin_golf_club_stats = f"{self.garmin_golf}/club/player"
        self.garmin_golf_user_stats = f"{self.garmin_golf}/player/stats"

        self.garmin_connect_delete_activity_url = "/activity-service/activity"

        self.garmin_graphql_endpoint = "graphql-gateway/graphql"

        self.garmin_connect_training_plan_url = "/trainingplan-service/trainingplan"

        self.garmin_connect_daily_lifestyle_logging_url = (
            "/lifestylelogging-service/dailyLog"
        )
        self.garmin_connect_lifestyle_behaviors_url = (
            "/lifestylelogging-service/behaviours"
        )
        self.garmin_connect_tracked_lifestyle_behaviors_url = (
            "/lifestylelogging-service/trackedBehaviours"
        )
        self.garmin_connect_lifestyle_auto_logging_url = (
            "/userpreference-service/lifestyle.auto-logging.enabled"
        )

        # Service roots for the endpoints mapped from the Garmin Connect web
        # app (see docs/API_ENDPOINTS.md).
        self.garmin_connect_metrics_base_url = "/metrics-service/metrics"
        self.garmin_connect_biometric_service_url = "/biometric-service"
        self.garmin_connect_fitnessstats_service_url = "/fitnessstats-service"
        self.garmin_connect_fitnessage_service_url = "/fitnessage-service"
        self.garmin_connect_personal_record_service_url = "/personalrecord-service"
        self.garmin_connect_usersummary_url = "/usersummary-service/usersummary"
        self.garmin_connect_usersummary_stats_url = "/usersummary-service/stats"
        self.garmin_connect_usersummary_v2_url = "/usersummary-service/v2"
        self.garmin_connect_wellness_url = "/wellness-service/wellness"
        self.garmin_connect_wellness_stats_url = "/wellness-service/stats"
        self.garmin_connect_userstats_url = "/userstats-service"
        self.garmin_connect_sleep_service_url = "/sleep-service"
        self.garmin_connect_health_snapshot_url = "/wellnessactivity-service/activity"
        self.garmin_connect_nutrition_url = "/nutrition-service"
        self.garmin_connect_blood_pressure_url = "/bloodpressure-service/bloodpressure"
        self.garmin_connect_health_status_url = (
            "/healthstatus-service/healthstatus/summary"
        )
        self.garmin_connect_goal_service_url = "/goal-service/goal"
        self.garmin_connect_badge_url = "/badge-service/badge"
        self.garmin_connect_badge_challenge_url = "/badgechallenge-service"
        self.garmin_connect_adhoc_challenge_url = (
            "/adhocchallenge-service/adHocChallenge"
        )
        self.garmin_connect_userprofile_url = "/userprofile-service/userprofile"
        self.garmin_connect_userprofile_service_url = "/userprofile-service"
        self.garmin_connect_privacy_settings_url = (
            "/privacysettings-service/privacy-settings"
        )
        self.garmin_connect_jetlag_url = "/jetlag-service/jetlag"
        self.garmin_connect_consent_feature_url = "/gdprconsent-service/feature"
        self.garmin_connect_consent_url = "/gdprconsent-service/consent"
        # The web app reads consent text from connect.<domain> itself, not
        # through connectapi.
        self.garmin_connect_consent_text_url = (
            f"https://connect.{'garmin.cn' if is_cn else 'garmin.com'}"
            "/consentTextServices/consentText"
        )
        self.garmin_connect_ecg_url = (
            f"https://ghs.{'garmin.cn' if is_cn else 'garmin.com'}/ghs/ecg/v1/ecg"
        )
        pet_profile_service = (
            f"https://gcx.{'garmin.cn' if is_cn else 'garmin.com'}"
            "/family-api/profile-service/profile"
        )
        self.garmin_connect_pet_profile_url = f"{pet_profile_service}/pets"
        self.garmin_connect_pet_photo_url = f"{pet_profile_service}/pet"
        self.garmin_connect_activitylist_url = "/activitylist-service/activities"
        self.garmin_connect_multi_day_activity_url = (
            "/multidayactivity-service/multi-day-activity"
        )
        self.garmin_connect_gear_service_url = "/gear-service"
        self.garmin_connect_device_service_url = "/device-service"
        self.garmin_connect_devicesettings_url = "/devicesettings-service/device"
        self.garmin_connect_web_gateway_url = "/web-gateway"
        self.garmin_connect_workout_service_url = "/workout-service"
        self.garmin_connect_calendar_url = "/calendar-service"
        self.garmin_connect_course_url = "/course-service/course"
        self.garmin_connect_pacebands_url = "/course-service/pacebands"
        self.garmin_connect_power_guidance_url = "/v1/powerguidances"
        self.garmin_connect_segment_url = "/segment-service"
        self.garmin_connect_report_export_url = "/reportexport-service/export"

        self.client = client.Client(
            domain="garmin.cn" if is_cn else "garmin.com",
            pool_connections=20,
            pool_maxsize=20,
            verify_login=verify_login,
        )

        self.display_name: str | None = None
        self.full_name: str | None = None
        self.unit_system: str | None = None
        self.profile_id: int | None = None
        # IANA timezone from the Garmin profile (e.g. "Europe/Paris"). Loaded
        # lazily by get_user_timezone(); None until then or when unavailable.
        self.time_zone: str | None = None
        self._time_zone_loaded = False
        # After a lookup failed on a transient error: when to try again
        # (monotonic seconds); 0.0 means no such failure.
        self._time_zone_retry_at = 0.0
        # Bumped on every profile load and logout, so per-account caches can
        # tell sessions apart even when two accounts have no display name.
        self._session_generation = 0

    @functools.cached_property
    def typed(self) -> "TypedGarmin":
        """Return a typed namespace that wraps selected endpoints with Pydantic models.

        Example::

            g = Garmin(email, password)
            g.login()
            stats = g.typed.get_stats("2026-04-21")  # DailyStats

        Requires the optional ``typed`` extra::

            pip install 'garminconnect[typed]'

        See :mod:`garminconnect.typed` for the list of wrapped endpoints and
        response models. **Experimental** — shapes may change between minor
        releases.
        """
        # Lazy import so pydantic stays an optional dep. The typed module
        # raises a clear ImportError on its own if pydantic is missing.
        from ..typed import TypedGarmin

        return TypedGarmin(cast("Garmin", self))

    @_handle_api_errors("API call")
    def connectapi(self, path: str, **kwargs: Any) -> Any:
        """Send a GET to a Connect API path and return the decoded JSON."""
        return self.client.connectapi(path, **kwargs)

    @_handle_api_errors("Web proxy call")
    def connectwebproxy(self, path: str, **kwargs: Any) -> Any:
        """Send a GET to a Connect API path (legacy alias of `connectapi`)."""
        return self.client.request("GET", "connect", path, **kwargs).json()

    @_handle_api_errors("Download")
    def download(self, path: str, **kwargs: Any) -> Any:
        """Download raw bytes from a Connect API path."""
        return self.client.download(path, **kwargs)

    def login(
        self, /, tokenstore: str | TokenStore | None = None
    ) -> tuple[str | None, Any]:
        """Log in with saved tokens or credentials and load the user profile.

        Pass a TokenStore instead of a path to persist tokens outside the filesystem.

        Returns:
            Tuple[str | None, Any]: ("needs_mfa", client_state) when MFA is
            required and return_on_mfa is set; (None, None) on clean
            successful login. client_state is JSON-serializable.

        """
        if self.client._mfa_pending:
            raise GarminConnectAuthenticationError(
                "MFA login already in progress; complete it with resume_login() "
                "or call logout() first"
            )
        store = None
        if tokenstore is not None and not isinstance(tokenstore, str):
            store = tokenstore
            tokenstore = store.load()
            if tokenstore is not None and not _looks_like_json(tokenstore):
                raise GarminConnectAuthenticationError("Invalid session in token store")
        else:
            tokenstore = tokenstore or os.getenv("GARMINTOKENS")
        if not tokenstore and (not self.username or not self.password):
            # Nothing could replace the current tokens, so the profile of
            # the account that is logged in stays as it is.
            raise GarminConnectAuthenticationError("Username and password are required")
        tokens_before = self._token_state()
        # A new login must never refresh into a previous account's store.
        self.client._tokenstore_path = store

        try:
            mfa_status = None
            _legacy_token = None

            # Try to load tokens from tokenstore if provided
            tokens_loaded = False
            tokenstore_path = None
            if tokenstore:
                try:
                    if _looks_like_json(tokenstore):
                        # Token data is provided directly as string
                        self.client.loads(tokenstore)
                    else:
                        # Tokenstore is a path - expand ~ for cross-platform
                        # compatibility. Deliberately NOT .resolve()d: resolve()
                        # follows symlinks, which would let a pre-planted
                        # tokenstore symlink reach client.load()/dump() as an
                        # ordinary path with the symlink already gone, bypassing
                        # token_file_path()'s anti-symlink check entirely.
                        # token_file_path() expands and validates the raw path
                        # itself; logout() already relies on that instead of
                        # resolving here.
                        tokenstore_path = str(Path(tokenstore).expanduser())
                        normalized_path = tokenstore_path
                        logger.debug(
                            f"Loading tokens from normalized path: {normalized_path}"
                        )
                        self.client.load(normalized_path)
                    tokens_loaded = True

                    # Proactively refresh DI token if it's expired or about to expire.
                    # This avoids hitting the SSO login endpoint (which may be
                    # Cloudflare-blocked) when a simple DI refresh would suffice.
                    with self.client._token_lock:
                        if (
                            self.client.di_refresh_token
                            and self.client._token_expires_soon()
                        ):
                            logger.debug("Token expiring soon, refreshing proactively")
                            self.client._refresh_session()

                except Exception as e:
                    # Never log the raw tokenstore value: it may be the inline
                    # token JSON (and thus the refresh token). Log only the
                    # source type, length, and the parse error.
                    source = "inline-json" if _looks_like_json(tokenstore) else "path"
                    logger.debug(
                        "Failed to cleanly load tokens (source=%s, len=%d): %s",
                        source,
                        len(tokenstore),
                        e,
                    )
                    tokens_loaded = False

            # A load that changed the tokens (even one that failed halfway)
            # may belong to another account, so the last account's profile
            # and caches must not carry over.
            if self._token_state() != tokens_before:
                self._forget_account()

            # If tokens weren't loaded (or failed to load), use credentials
            if not tokens_loaded:
                # Validate credentials before attempting login
                if not self.username or not self.password:
                    if tokenstore_path is not None and _is_legacy_garth_tokenstore(
                        tokenstore_path
                    ):
                        raise GarminConnectAuthenticationError(
                            "Found old garth-format tokens (oauth1_token.json/"
                            "oauth2_token.json), which are no longer supported. "
                            "Log in once with username and password to create "
                            "new tokens."
                        )
                    raise GarminConnectAuthenticationError(
                        "Username and password are required"
                    )

                if self.return_on_mfa:
                    mfa_status, _legacy_token = self._switch_account(
                        self.client.login,
                        self.username,
                        self.password,
                        return_on_mfa=self.return_on_mfa,
                    )
                    if mfa_status is not None:
                        # MFA is pending ("needs_mfa"); the profile loads
                        # once resume_login() completes.
                        return mfa_status, _legacy_token
                    # (None, None): no MFA was needed, so load the profile below.
                else:
                    if tokenstore_path is not None:
                        self.client._tokenstore_path = tokenstore_path
                    mfa_status, _legacy_token = self._switch_account(
                        self.client.login,
                        self.username,
                        self.password,
                        prompt_mfa=self.prompt_mfa,
                    )
                    # Persist tokens so next run restores without re-login/MFA
                    if tokenstore_path is not None:
                        with contextlib.suppress(Exception):
                            self.client.dump(tokenstore_path)
                # Continue to load profile/settings below

            # Ensure profile is loaded (tokenstore path may not populate it).
            try:
                self._load_profile_and_settings()
            except GarminConnectAuthenticationError:
                # If we resumed from cached tokens and the API rejects them,
                # the cache is stale/poisoned (e.g. a token whose audience the
                # API tier no longer accepts — see #369). Discard it and run a
                # full credential login so the strategy chain can find a token
                # the API accepts. Without this, a poisoned cache silently
                # short-circuits the chain on every run.
                username, password = self.username, self.password
                if not (
                    tokens_loaded and username and password and not self.return_on_mfa
                ):
                    raise
                logger.warning(
                    "Cached tokens were rejected by the API; discarding and "
                    "performing a fresh login."
                )
                self.client._clear_auth_state()
                self._forget_account()
                self.client._tokenstore_path = (
                    store if store is not None else tokenstore_path
                )
                mfa_status, _legacy_token = self.client.login(
                    username,
                    password,
                    prompt_mfa=self.prompt_mfa,
                )
                if tokenstore_path is not None:
                    with contextlib.suppress(Exception):
                        self.client.dump(tokenstore_path)
                self._load_profile_and_settings()
                tokens_loaded = False

            # Successful authentication no longer needs the plaintext password.
            # Keeping it would enlarge the credential exposure window (heap dumps,
            # serialization, debug output) for the lifetime of the object.
            self.password = None

        except (
            HTTPError,
            requests.exceptions.HTTPError,
            GarminConnectConnectionError,
        ) as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            error_str = str(e).lower()
            # Re-raised below with a clean message; avoid logging a full
            # traceback for expected failures (rate limits, bot challenges).
            logger.debug("Login failed: %s (status=%s)", e, status)

            # 427 is the non-standard status the SSO also uses to block logins.
            if status in (427, 429) or "429" in error_str or "427" in error_str:
                raise GarminConnectTooManyRequestsError(
                    "Too many login attempts. Please wait a few minutes "
                    "before trying again."
                ) from e

            if isinstance(e, _LoginInterruptedError):
                # An outage; its text may mention a 401 from a block page.
                raise GarminConnectConnectionError(f"Login failed: {e}") from e

            if status == 401 or "401" in error_str or "unauthorized" in error_str:
                raise GarminConnectAuthenticationError(
                    "Authentication failed (401 Unauthorized). "
                    "Possible causes:\n"
                    "  • Incorrect email or password\n"
                    "  • Account locked — check https://sso.garmin.com\n"
                    "  • Garmin SSO service is temporarily unavailable\n"
                    f"Original error: {e}"
                ) from e

            auth_indicators = ["unauthorized", "authentication failed"]
            if any(indicator in error_str for indicator in auth_indicators):
                raise GarminConnectAuthenticationError(
                    f"Authentication failed: {e}"
                ) from e

            raise GarminConnectConnectionError(f"Login failed: {e}") from e
        except FileNotFoundError:
            raise
        except (GarminConnectTooManyRequestsError, GarminConnectAuthenticationError):
            raise
        except Exception as e:
            error_str = str(e).lower()
            auth_indicators = ["401", "unauthorized", "authentication", "login failed"]
            if any(indicator in error_str for indicator in auth_indicators):
                raise GarminConnectAuthenticationError(
                    f"Authentication failed: {e}"
                ) from e
            logger.debug("Login failed: %s", e)
            raise GarminConnectConnectionError(f"Login failed: {e}") from e

        if store is not None and not tokens_loaded:
            store.save(self.client.dumps())
        return mfa_status, _legacy_token

    def _load_social_profile(self) -> None:
        """Fetch the social profile, populating display name and full name.

        A response without a usable ``displayName`` is retried, because the
        display name is needed to build most API URLs. If it is still missing
        after three attempts the profile is accepted as is (new or empty
        Garmin profiles may legitimately lack one) and the username is used
        as fallback. Raises ``GarminConnectAuthenticationError`` if the token
        is rejected (401/403) or the profile is invalid,
        ``GarminConnectTooManyRequestsError`` on a 429, and
        ``GarminConnectConnectionError`` if network or server errors persist.
        """
        prof = None
        name = None
        for attempt in range(3):
            try:
                prof = self.client.connectapi("/userprofile-service/socialProfile")
                name = prof.get("displayName") if isinstance(prof, dict) else None
                if isinstance(name, str) and name.strip():
                    break
                name = None
                logger.debug(
                    "Social profile has no usable displayName (attempt %d)", attempt + 1
                )
            except Exception as e:
                error = _profile_fetch_error(e, "social profile", final=attempt == 2)
                if error is not None:
                    raise error from e
                logger.debug("Retrying social profile fetch: %s", e)
            if attempt < 2:
                time.sleep(1)
        if not isinstance(prof, dict):
            raise GarminConnectAuthenticationError("Invalid profile data found")

        self.display_name = name or self.username
        self.full_name = prof.get("fullName", "")
        profile_id = prof.get("profileId")
        self.profile_id = profile_id if isinstance(profile_id, int) else None
        # This may be another account: drop the old timezone (it is loaded
        # again lazily) and any per-account caches.
        self.time_zone = None
        self._time_zone_loaded = False
        self._time_zone_retry_at = 0.0
        self._session_generation += 1

    def _token_state(self) -> tuple[Any, ...]:
        """Return what decides which account requests run as.

        Requests send the DI token when there is one, so the web session only
        counts while there is none.
        """
        c = self.client
        di_token = getattr(c, "di_token", None)
        return (
            di_token,
            getattr(c, "di_refresh_token", None),
            getattr(c, "di_client_id", None),
            getattr(c, "jwt_web", None),
            None if di_token else getattr(c, "cs", None),
        )

    def _switch_account(self, call: Any, *args: Any, **kwargs: Any) -> Any:
        """Run a client login call, which may install another account's tokens.

        On success the last account's profile and caches are dropped. On
        failure they are dropped only if the call changed the tokens or web
        session: a call refused before touching them (a rejected MFA code, a
        login while an MFA login is pending) leaves the current session, and
        its profile, as they were.
        """
        before = self._token_state()
        try:
            result = call(*args, **kwargs)
        except Exception:
            if self._token_state() != before:
                self._forget_account()
            raise
        self._forget_account()
        return result

    def _forget_account(self) -> None:
        """Drop the profile and per-account caches of the last login.

        The timezone is loaded again lazily, and bumping the session
        generation invalidates caches keyed on it (such as the nutrition
        locale).
        """
        self.display_name = None
        self.full_name = None
        self.unit_system = None
        self.profile_id = None
        self.time_zone = None
        self._time_zone_loaded = False
        self._time_zone_retry_at = 0.0
        self._session_generation += 1

    def _load_profile_and_settings(self) -> None:
        """Fetch social profile and user settings, populating display name,
        full name and unit system. Errors are classified as in
        ``_load_social_profile``: only a rejected token or invalid data is a
        ``GarminConnectAuthenticationError``.
        """
        self._load_social_profile()

        settings = None
        for attempt in range(3):
            try:
                settings = self.client.connectapi(self.garmin_connect_user_settings_url)
                if settings and isinstance(settings, dict) and "userData" in settings:
                    break
            except Exception as e:
                error = _profile_fetch_error(e, "user settings", final=attempt == 2)
                if error is not None:
                    raise error from e
                logger.debug("Retrying user settings fetch: %s", e)
                time.sleep(1)
        else:
            raise GarminConnectAuthenticationError("Invalid user settings found")

        self.unit_system = settings["userData"].get("measurementSystem")

    def resume_login(
        self, client_state: dict[str, Any], mfa_code: str
    ) -> tuple[Any, Any]:
        """Finish a login that is waiting for an MFA code.

        ``client_state`` is the second value ``login()`` returned with
        "needs_mfa". It lets a different ``Garmin`` instance, for example in
        another process, finish the login; it holds session cookies, so store
        it as securely as a password.
        """
        # A session restored from another instance must not overwrite this
        # instance's previous account in a credential store.
        if not self.client._mfa_pending and client_state:
            self.client._tokenstore_path = None
        mfa_status, _legacy_token = self._switch_account(
            self.client.resume_login, client_state, mfa_code
        )

        # The client already verifies the token against the API tier; if we reach
        # this point the token is good. Load profile/settings normally and let
        # any failure propagate so callers don't think the login succeeded.
        self._load_profile_and_settings()
        self.password = None
        store = self.client._tokenstore_path
        if store is not None and not isinstance(store, str):
            store.save(self.client.dumps())

        return mfa_status, _legacy_token

    def _require_display_name(self) -> str:
        """Return display_name, URL-encoded, reloading the profile if unset.

        A missing displayName would cause 'None' to be interpolated into
        API URLs and result in 403 Forbidden errors, so one reload is
        attempted before giving up.

        Encoding the value before it enters a URL path prevents a
        compromised or malicious server response from injecting path
        separators or query/fragment characters via displayName.
        """
        if not self.display_name:
            try:
                self._load_social_profile()
            except GarminConnectAuthenticationError:
                # Keep the type: callers re-authenticate on it.
                raise
            except Exception as e:
                raise GarminConnectConnectionError(
                    "Could not load the Garmin social profile, so the display "
                    "name required for this request is unavailable. "
                    "Please log in again."
                ) from e
        if not self.display_name:
            raise GarminConnectConnectionError(
                "Display name is not set. Your Garmin profile did not include "
                "a display name, so this request cannot be made."
            )
        return quote(self.display_name, safe="")

    def _require_profile_id(self) -> int:
        """Return profile_id, reloading the profile if unset.

        Some write payloads must name the user's profile, so one reload is
        attempted before giving up rather than sending a body without it.
        """
        if self.profile_id is None:
            try:
                self._load_social_profile()
            except (
                GarminConnectAuthenticationError,
                GarminConnectTooManyRequestsError,
            ):
                # Already classified: the caller must see a rejected token or
                # a rate limit as such, not as a connection error.
                raise
            except Exception as e:
                raise GarminConnectConnectionError(
                    "Could not load the Garmin social profile, so the profile "
                    "id required for this request is unavailable. "
                    "Please log in again."
                ) from e
        if self.profile_id is None:
            raise GarminConnectConnectionError(
                "Profile id is not set. Your Garmin profile did not include "
                "a profile id, so this request cannot be made."
            )
        return self.profile_id

    def get_full_name(self) -> str | None:
        """Return full name of the authenticated user."""
        return self.full_name

    def get_unit_system(self) -> str | None:
        """Return the user's unit system (e.g. metric)."""
        return self.unit_system

    def get_user_timezone(self) -> str | None:
        """Return the IANA timezone name from the user's Garmin profile.

        Garmin evaluates "today" (``calendarDate``) in this timezone, not in
        the timezone of the machine running this library. The value is read
        once from the personal-information endpoint and cached on
        ``self.time_zone``. Returns None when it cannot be determined (not
        logged in, or the endpoint is unavailable); callers then fall back to
        the machine's local timezone. A lookup that fails on a network error,
        a 5xx or a 429 is tried again after a minute; other failures are
        final until the next login.
        """
        if self.time_zone or self._time_zone_loaded:
            return self.time_zone
        if not self.display_name:
            return None
        if time.monotonic() < self._time_zone_retry_at:
            return None
        url = (
            f"{self.garmin_connect_personal_information_url}/"
            f"{self._require_display_name()}"
        )
        try:
            try:
                info = self.client.connectapi(url)
            except Exception as e:
                # A dropped connection or a 5xx is often gone right away. Not
                # after a timeout: that would double the wait.
                if not _is_retryable(e) or isinstance(e, requests.Timeout):
                    raise
                info = self.client.connectapi(url)
        except Exception as e:  # best effort, never block callers
            logger.debug("Could not fetch user timezone: %s", type(e).__name__)
            if _is_retryable(e) or _extract_status_code(e) == 429:
                self._time_zone_retry_at = time.monotonic() + _TIME_ZONE_RETRY_SECONDS
            else:
                self._time_zone_loaded = True
            return None
        self._time_zone_loaded = True
        tz = info.get("timeZone") if isinstance(info, dict) else None
        self.time_zone = tz if isinstance(tz, str) and tz else None
        return self.time_zone

    def _user_tzinfo(self) -> tzinfo:
        """Return tzinfo for the user's Garmin timezone (machine-local fallback)."""
        name = self.get_user_timezone()
        if name:
            try:
                return ZoneInfo(name)
            except Exception:  # unknown zone or missing tzdata
                logger.debug("Unknown timezone %r; using machine local time", name)
        local = datetime.now().astimezone().tzinfo
        return local if local is not None else UTC

    def _profile_tzinfo(self) -> tzinfo:
        """Return the user's timezone for a write that sends it to Garmin.

        Like :meth:`_user_tzinfo`, but raises when the timezone could not be
        read because of a network or server error: the machine's timezone
        would then be saved as if it were the user's.
        """
        tz = self._user_tzinfo()
        if self.time_zone is None and self._time_zone_retry_at:
            raise GarminConnectConnectionError(
                "Could not read the timezone of your Garmin profile, which this "
                "request needs; nothing was sent. Try again in a minute."
            )
        return tz

    def _localize(self, dt: datetime) -> datetime:
        """Attach the user's timezone to a naive datetime; keep aware ones as-is."""
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=self._user_tzinfo())

    def now(self) -> datetime:
        """Return the current time as an aware datetime in the user's timezone."""
        return datetime.now(self._user_tzinfo())

    def today(self) -> date:
        """Return today's calendar date in the user's Garmin timezone.

        Prefer this over ``date.today()`` when building ``cdate`` arguments:
        on a host running in UTC the machine date lags the user's real day by
        several hours every evening (and leads it in western timezones), so
        "today" requests silently return yesterday's data.
        """
        return self.now().date()

    def get_user_profile(self) -> dict[str, Any]:
        """Return the user settings (user data, units, formats, sleep times)."""
        url = self.garmin_connect_user_settings_url
        logger.debug("Requesting user profile.")

        return self.connectapi(url)

    def get_userprofile_settings(self) -> dict[str, Any]:
        """Return the user profile settings (display name, locale, preferences)."""
        url = self.garmin_connect_userprofile_settings_url
        logger.debug("Getting userprofile settings")

        return self.connectapi(url)

    def update_user_settings(self, settings: dict[str, Any]) -> Any:
        """Write user settings (units, formats, sleep times, training days, ...).

        PUT /userprofile-service/userprofile/user-settings/ with the settings
        object from :meth:`get_user_profile`; ``settings`` is overlaid on the
        current object so only the given keys change. ``userData`` is itself
        a dict and is merged one level deep, e.g.
        ``update_user_settings({"userData": {"measurementSystem": "metric"}})``.
        Verified live with an unchanged object (204).
        """
        if not isinstance(settings, dict) or not settings:
            raise ValueError("settings must be a non-empty dictionary")
        current = self.get_user_profile()
        payload: dict[str, Any] = dict(current) if isinstance(current, dict) else {}
        for key, value in settings.items():
            if isinstance(value, dict) and isinstance(payload.get(key), dict):
                payload[key] = {**payload[key], **value}
            else:
                payload[key] = value
        logger.debug("Updating user settings: %s", sorted(settings))
        return self._json_or_none(
            self.client.put(
                "connectapi", self.garmin_connect_user_settings_url, json=payload
            )
        )

    def set_primary_training_device(self, device_id: int | str) -> Any:
        """Choose which device Garmin treats as the primary training device.

        PUT /userprofile-service/userprofile/user-settings/primary-training-device
        with ``{"deviceId": id}``. Verified live.
        """
        device_id = _coerce_positive_id(device_id, "device_id")
        url = f"{self.garmin_connect_user_settings_url}/primary-training-device"
        logger.debug("Setting primary training device %s", device_id)
        return self._json_or_none(
            self.client.put("connectapi", url, json={"deviceId": device_id})
        )

    def set_primary_activity_tracker(self, device_id: int | str) -> Any:
        """Choose which device Garmin treats as the primary wearable.

        The primary wearable (the web app's "Primary Wearable", called primary
        activity tracker in the API) is the source of daily health metrics such
        as steps, stress and sleep. PUT
        /device-service/deviceservice/device-info/{id}/primary-activity-tracker,
        the request the web app's Device Priority page sends; the device ID is
        part of the URL and no body is needed. Garmin answers 204, so the
        method returns ``None``.
        ``get_primary_training_device()`` shows the result: the chosen device
        carries ``primaryWearableDevice: true`` under ``WearableDevices``. The
        primary training device is a separate setting and stays unchanged.
        Verified live by switching between two devices and reading back.
        """
        device_id = _coerce_positive_id(device_id, "device_id")
        url = (
            f"{self.garmin_connect_device_url}/device-info/{device_id}"
            "/primary-activity-tracker"
        )
        logger.debug("Setting primary activity tracker %s", device_id)
        return self._json_or_none(self.client.put("connectapi", url))

    def request_reload(
        self, cdate: str, device_id: int | str | None = None
    ) -> dict[str, Any]:
        """Request reload of data for a specific date. This is necessary because
        Garmin offloads older data.

        ``device_id`` optionally limits the reload to one device (the web app
        appends it as an extra path segment).
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_request_reload_url}/{cdate}"
        if device_id is not None:
            url += f"/{_coerce_positive_id(device_id, 'device_id')}"
        logger.debug("Requesting reload of data for %s.", cdate)

        return self.client.post("connectapi", url, api=True)

    def query_garmin_graphql(self, query: dict[str, Any]) -> dict[str, Any]:
        """Run a query against Garmin's GraphQL gateway.

        Args:
            query: A GraphQL request body, e.g. {"query": "...", "variables": {...}}
            See example.py for example queries.

        Returns:
            Parsed JSON response as a dict.

        """
        op = (
            (query.get("operationName") or "unnamed")
            if isinstance(query, dict)
            else "unnamed"
        )
        vars_keys = (
            sorted((query.get("variables") or {}).keys())
            if isinstance(query, dict)
            else []
        )
        logger.debug("Querying Garmin GraphQL op=%s vars=%s", op, vars_keys)
        return self.client.post(
            "connectapi", self.garmin_graphql_endpoint, json=query
        ).json()

    def _date_or_today(self, cdate: str | None, name: str = "cdate") -> str:
        """Validate ``cdate`` or default to today in the user's timezone."""
        if cdate is None:
            return self.today().isoformat()
        return _validate_date_format(cdate, name)

    def _json_or_none(self, resp: Any) -> Any:
        """Return the JSON body of a write response, or None for 204/empty."""
        if resp is None or getattr(resp, "status_code", None) == 204:
            return None
        if not getattr(resp, "content", b""):
            return None
        return resp.json()

    def get_personal_information(
        self, include_biometric: bool = True, include_vo2max: bool = True
    ) -> dict[str, Any]:
        """Return personal information: ``userInfo`` (birth date, gender, locale,
        timeZone, country), ``biometricProfile`` and VO2 max.

        GET /userprofile-service/userprofile/personal-information/{displayName}
        ?includeBiometric&includeVO2Max.
        """
        url = f"{self.garmin_connect_personal_information_url}/{self._require_display_name()}"
        params = {
            "includeBiometric": str(bool(include_biometric)).lower(),
            "includeVO2Max": str(bool(include_vo2max)).lower(),
        }
        logger.debug("Requesting personal information")
        return self.connectapi(url, params=params)

    def get_user_profile_base(self) -> dict[str, Any]:
        """Return the base profile record (names, birth date, create date, ...).

        GET /userprofile-service/userprofile/userProfileBase.
        """
        url = f"{self.garmin_connect_userprofile_url}/userProfileBase"
        logger.debug("Requesting user profile base")
        return self.connectapi(url)

    def get_privacy_settings(self) -> dict[str, Any]:
        """Return the account's activity, profile and wellness privacy settings.

        GET /privacysettings-service/privacy-settings.
        """
        logger.debug("Requesting privacy settings")
        return self.connectapi(self.garmin_connect_privacy_settings_url)

    def get_usage_indicators(self) -> dict[str, Any]:
        """Return which features the account's devices and data support.

        GET /web-gateway/snapshot/usageIndicators — handy to decide which
        metrics are worth requesting for this user.
        """
        url = f"{self.garmin_connect_web_gateway_url}/snapshot/usageIndicators"
        logger.debug("Requesting usage indicators")
        return self.connectapi(url)

    def get_consent_feature(self, feature_type: str) -> dict[str, Any]:
        """Return the account's consent record for one feature.

        GET /gdprconsent-service/feature/{featureType}, where ``feature_type`` is
        UPLOAD, INSIGHTS, ADAPTIVE_TRAINING_PLAN, PRODUCT_IMPROVEMENT_DATA_USAGE,
        AUTO_ACTIVITY_DETECTION, POPULARITY_ROUTING or CONNECT_AUTO_APPROVE_FOLLOWER.
        """
        if not isinstance(feature_type, str):
            raise ValueError("feature_type must be a string")
        feature_type = feature_type.strip().upper()
        if feature_type not in VALID_CONSENT_FEATURE_TYPES:
            raise ValueError(
                f"feature_type must be one of {sorted(VALID_CONSENT_FEATURE_TYPES)}"
            )
        url = f"{self.garmin_connect_consent_feature_url}/{feature_type}"
        logger.debug("Requesting consent feature %s", feature_type)
        return self.connectapi(url)

    def get_upload_consent(self) -> dict[str, Any]:
        """Return the account's upload consent record.

        GET /gdprconsent-service/feature/UPLOAD.
        """
        return self.get_consent_feature("UPLOAD")

    def has_upload_consent(self) -> bool:
        """Return True when the account owner has granted upload consent.

        Granted means ``userOption`` is ``"opt-in"``. ``"opt-out"`` is either
        never answered (``sourceType: "DEFAULT"``) or declined
        (``sourceType: "CUSTOMER"``).
        """
        record = self.get_upload_consent()
        return isinstance(record, dict) and record.get("userOption") == "opt-in"

    def get_consent_text(
        self, consent_type_id: str = "DI_CONNECT_UPLOAD", locale: str = "en-US"
    ) -> list[dict[str, Any]]:
        """Return the text of a consent, including the version to agree to.

        GET https://connect.garmin.com/consentTextServices/consentText with
        ``consentTypeId`` and ``locale``. Returns a list; each item's
        ``version`` is what ``grant_upload_consent()`` and
        ``decline_upload_consent()`` send as ``consentVersion``, and
        ``consentCopyBlocks`` holds the text the web app shows.
        """
        consent_type_id = _validate_consent_type_id(consent_type_id)
        locale = _validate_consent_locale(locale)
        params = {"consentTypeId": consent_type_id, "locale": locale}
        logger.debug("Requesting consent text %s/%s", consent_type_id, locale)
        return self.connectapi(self.garmin_connect_consent_text_url, params=params)

    def _upload_consent_version(
        self, consent_version: int | str | None, locale: str
    ) -> str:
        """Validate ``consent_version``, or read the current one from the text."""
        if consent_version is not None:
            return str(_coerce_positive_id(consent_version, "consent_version"))
        texts = self.get_consent_text("DI_CONNECT_UPLOAD", locale)
        versions = []
        for item in texts if isinstance(texts, list) else []:
            version = item.get("version") if isinstance(item, dict) else None
            text = "" if isinstance(version, bool) else str(version).strip()
            if text.isascii() and text.isdigit():
                versions.append(int(text))
        if not versions:
            raise GarminConnectConnectionError(
                "Upload consent text has no usable version; pass consent_version"
            )
        # Use the newest version if Garmin ever lists more than one.
        return str(max(versions))

    def grant_upload_consent(
        self, consent_version: int | str | None = None, locale: str = "en-US"
    ) -> dict[str, Any]:
        """Grant upload consent (storage and processing of uploaded data).

        POST /gdprconsent-service/consent/grant with
        ``{"consentTypeId": "DI_CONNECT_UPLOAD", "consentLocale", "consentVersion"}``,
        which is what the web app's "Agree" sends. Without ``consent_version``
        the newest version listed by ``get_consent_text()`` is used. Returns the
        consent with ``consentState: "GRANTED"``. Granting cannot be undone
        with this library: ``decline_upload_consent()`` is refused (406) once
        consent is granted, and withdrawing it in Garmin Connect deletes the
        account's data. It does not change the device upload preference
        (``account.deviceSync``), which the web app sets separately.
        """
        locale = _validate_consent_locale(locale)
        version = self._upload_consent_version(consent_version, locale)
        payload = {
            "consentTypeId": "DI_CONNECT_UPLOAD",
            "consentLocale": locale,
            "consentVersion": version,
        }
        logger.debug("Granting upload consent version %s", version)
        return self.client.post(
            "connectapi",
            f"{self.garmin_connect_consent_url}/grant",
            json=payload,
            api=True,
        )

    def decline_upload_consent(
        self, consent_version: int | str | None = None, locale: str = "en-US"
    ) -> dict[str, Any]:
        """Decline upload consent without deleting any data.

        POST /gdprconsent-service/consent/revoke/DI_CONNECT_UPLOAD/false with
        ``{"consentTypeId": "DI_CONNECT_UPLOAD", "clientIndicator": false,
        "consentLocale", "consentVersion"}``, which is what the web app's
        "Do Not Agree" sends. The reply seen was ``consentState: "REVOKED"``
        with ``deleteStatus: "NOT_REQUIRED"``: no data was deleted. It only
        works while consent has not been granted; once it has, Garmin answers
        406 "Deletion Prompt Required", because withdrawing granted consent
        deletes the account's data, which this library does not offer. Writes
        such as uploads may be refused afterwards; ``grant_upload_consent()``
        undoes it. Without ``consent_version`` the newest version listed by
        ``get_consent_text()`` is used. It does not change the device upload preference
        (``account.deviceSync``), which the web app sets separately.
        """
        locale = _validate_consent_locale(locale)
        version = self._upload_consent_version(consent_version, locale)
        payload = {
            "consentTypeId": "DI_CONNECT_UPLOAD",
            "clientIndicator": False,
            "consentLocale": locale,
            "consentVersion": version,
        }
        # The trailing "false" is fixed: this method never asks Garmin to
        # delete the account's data.
        url = f"{self.garmin_connect_consent_url}/revoke/DI_CONNECT_UPLOAD/false"
        logger.debug("Declining upload consent version %s", version)
        return self.client.post("connectapi", url, json=payload, api=True)

    def logout(self, tokenstore: str | TokenStore | None = None) -> None:
        """Clear in-memory auth state and any cached tokens on disk.

        Call this after an authentication failure to guarantee the next
        ``login()`` runs the full strategy chain instead of resuming
        stale/poisoned cached tokens. ``login()`` already self-heals from
        rejected cached tokens, so this is only needed for manual control.

        This only clears local authentication state. It does not revoke an
        already-issued token at Garmin. The token-store directory and any
        unrelated files in it are preserved.

        :param tokenstore: TokenStore to clear, or path to a token directory
            or JSON file. Defaults to the active TokenStore object, otherwise
            ``GARMINTOKENS``. Inline JSON strings have nothing to delete.
        """
        active = self.client._tokenstore_path
        self.client._clear_auth_state()
        self.username = None
        self.password = None
        self._forget_account()

        if tokenstore is None and not isinstance(active, str):
            tokenstore = active
        if tokenstore is not None and not isinstance(tokenstore, str):
            tokenstore.delete()
            return
        tokenstore = tokenstore or os.getenv("GARMINTOKENS")
        if not tokenstore or _looks_like_json(tokenstore):
            return
        try:
            path = client.token_file_path(tokenstore)
            path.unlink()
        except FileNotFoundError:
            pass
        except ValueError as e:
            logger.debug("Skipping tokenstore cleanup for unsafe path: %s", e)

    # --- methods provided by the domain mixins (keeps the mixins type-checkable)

    def _activity_subresource(self, *args: Any, **kwargs: Any) -> Any:
        """Implemented by ActivitiesMixin; declared here for the mixins."""
        raise NotImplementedError

    def get_stats(self, *args: Any, **kwargs: Any) -> Any:
        """Implemented by HealthMixin; declared here for the mixins."""
        raise NotImplementedError

    def get_workout_by_id(self, *args: Any, **kwargs: Any) -> Any:
        """Implemented by WorkoutsMixin; declared here for the mixins."""
        raise NotImplementedError

    def get_workouts(self, *args: Any, **kwargs: Any) -> Any:
        """Implemented by WorkoutsMixin; declared here for the mixins."""
        raise NotImplementedError
