"""Daily health and wellness data: summaries, sleep, heart rate, stress, hydration, nutrition, Health Snapshot, ECG, jet lag."""

import math
import numbers
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..exceptions import GarminConnectAuthenticationError, GarminConnectConnectionError
from ._common import (
    DATE_FORMAT_STR,
    MAX_HYDRATION_ML,
    VALID_DAILY_STATS_TYPES,
    VALID_LIFESTYLE_BEHAVIOR_KEYS,
    _coerce_positive_id,
    _fmt_ts,
    _lifestyle_behavior_body,
    _lifestyle_behavior_name,
    _lifestyle_measurement_type,
    _lifestyle_sleep_related,
    _validate_date_format,
    _validate_date_range,
    _validate_id_list,
    _validate_jetlag_flights,
    _validate_lifestyle_amount,
    _validate_non_negative_integer,
    _validate_positive_integer,
    _validate_uuid,
    logger,
)
from .base import GarminBase

_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=UTC)
_EPOCH_NAIVE = datetime(1970, 1, 1)
# Limits Garmin enforces: a night is shorter than a day, and a nap lasts
# 5 minutes to 3 hours (Garmin answers 400 outside that range).
_MAX_SLEEP_WINDOW = timedelta(hours=24)
_MIN_NAP = timedelta(minutes=5)
_MAX_NAP = timedelta(hours=3)
# Nap times as get_naps() returns them, read as GMT.
_NAP_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S"
# Garmin answers 400 for a daily sleep score range over 85 days apart and for
# more than 52 weeks of weekly scores.
_SLEEP_SCORE_CHUNK_DAYS = 84
_MAX_SLEEP_SCORE_WEEKS = 52


def _require_aware(value: Any, name: str) -> datetime:
    """Return ``value`` if it is a timezone-aware datetime that really exists."""
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    # A wall time skipped by a DST change has no real instant, so its
    # GMT and local timestamps would disagree.
    round_trip = value.astimezone(UTC).astimezone(value.tzinfo)
    if round_trip.replace(tzinfo=None) != value.replace(tzinfo=None):
        raise ValueError(f"{name} does not exist in its timezone (DST gap)")
    return value


def _require_window(
    start: Any, end: Any, start_name: str, end_name: str
) -> tuple[datetime, datetime]:
    """Validate a start/end pair and return both converted to UTC."""
    start_utc = _require_aware(start, start_name).astimezone(UTC)
    end_utc = _require_aware(end, end_name).astimezone(UTC)
    # Compare instants: with a shared tzinfo Python compares wall times and
    # ignores fold, which misorders times in a repeated DST hour.
    if end_utc <= start_utc:
        raise ValueError(f"{end_name} must be after {start_name}")
    return start_utc, end_utc


def _require_whole_seconds(value: datetime, name: str) -> datetime:
    """Return ``value`` if it has no fractional seconds.

    Garmin keeps nap times to the second, so a fraction would be dropped from
    the timestamps but not from the duration or from a nap's id.
    """
    if value.microsecond:
        raise ValueError(f"{name} must be a whole second (no microseconds)")
    return value


def _epoch_ms(dt: datetime) -> int:
    """Return an aware datetime as epoch milliseconds."""
    return (dt - _EPOCH_UTC) // timedelta(milliseconds=1)


def _nap_ms(value: Any, name: str) -> int:
    """Return a nap time as epoch ms.

    Accepts a timezone-aware datetime or a ``napStartTimestampGMT`` /
    ``napEndTimestampGMT`` string from :meth:`HealthMixin.get_naps`, which is
    GMT without an offset.
    """
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.strptime(text.split(".")[0], _NAP_TIMESTAMP_FORMAT)
        except ValueError as e:
            raise ValueError(
                f"{name} must be a timezone-aware datetime or a GMT timestamp "
                f"like '2026-12-04T13:00:00', got: {value!r}"
            ) from e
        return _epoch_ms(parsed.replace(tzinfo=UTC))
    value = _require_whole_seconds(_require_aware(value, name), name)
    return _epoch_ms(value.astimezone(UTC))


class HealthMixin(GarminBase):
    """Daily health and wellness data: summaries, sleep, heart rate, stress, hydration, nutrition, Health Snapshot, ECG, jet lag."""

    def get_stats(self, cdate: str) -> dict[str, Any]:
        """Return the daily summary for 'cdate' format 'YYYY-MM-DD' (same as `get_user_summary`)."""
        # Validate input
        cdate = _validate_date_format(cdate, "cdate")
        return self.get_user_summary(cdate)

    def get_user_summary(self, cdate: str) -> dict[str, Any]:
        """Return user activity summary for 'cdate' format 'YYYY-MM-DD'.

        Args:
            cdate: The date to fetch the summary for.

        Returns:
            Dictionary containing the user activity summary.

        """
        # Validate input
        cdate = _validate_date_format(cdate, "cdate")

        url = f"{self.garmin_connect_daily_summary_url}/{self._require_display_name()}"
        params = {"calendarDate": cdate}
        logger.debug("Requesting user summary")

        response = self.connectapi(url, params=params)

        if not response:
            raise GarminConnectConnectionError("No data received from server")

        if response.get("privacyProtected") is True:
            raise GarminConnectAuthenticationError("Authentication error")

        return response

    def get_steps_data(self, cdate: str) -> list[dict[str, Any]]:
        """Fetch available steps data 'cDate' format 'YYYY-MM-DD'."""
        # Validate input
        cdate = _validate_date_format(cdate, "cdate")

        url = f"{self.garmin_connect_user_summary_chart}/{self._require_display_name()}"
        params = {"date": cdate}
        logger.debug("Requesting steps data")

        response = self.connectapi(url, params=params)

        if response is None:
            logger.warning("No steps data received")
            return []

        return response

    def get_floors(self, cdate: str) -> dict[str, Any]:
        """Fetch available floors data 'cDate' format 'YYYY-MM-DD'."""
        # Validate input
        cdate = _validate_date_format(cdate, "cdate")

        url = f"{self.garmin_connect_floors_chart_daily_url}/{cdate}"
        logger.debug("Requesting floors data")

        response = self.connectapi(url)

        if response is None:
            raise GarminConnectConnectionError("No floors data received")

        return response

    def get_daily_steps(self, start: str, end: str) -> list[dict[str, Any]]:
        """Fetch available steps data 'start' and 'end' format 'YYYY-MM-DD'.

        Note: The Garmin Connect API has a 28-day limit per request. For date ranges
        exceeding 28 days, this method automatically splits the range into chunks
        and makes multiple API calls, then merges the results.
        """
        # Validate inputs
        start = _validate_date_format(start, "start")
        end = _validate_date_format(end, "end")

        # Validate date range
        start_date = datetime.strptime(start, DATE_FORMAT_STR).date()
        end_date = datetime.strptime(end, DATE_FORMAT_STR).date()

        if start_date > end_date:
            raise ValueError("start date cannot be after end date")

        # Calculate date range (inclusive)
        days_diff = (end_date - start_date).days + 1

        # If range is 28 days or less, make single request
        if days_diff <= 28:
            url = f"{self.garmin_connect_daily_stats_steps_url}/{start}/{end}"
            logger.debug("Requesting daily steps data")
            return self.connectapi(url)

        # For ranges > 28 days, split into chunks
        logger.debug(
            f"Date range ({days_diff} days) exceeds 28-day limit, chunking requests"
        )
        all_results = []
        current_start = start_date

        while current_start <= end_date:
            # Calculate chunk end (max 28 days from current_start)
            chunk_end = min(current_start + timedelta(days=27), end_date)
            chunk_start_str = current_start.isoformat()
            chunk_end_str = chunk_end.isoformat()

            url = (
                f"{self.garmin_connect_daily_stats_steps_url}/"
                f"{chunk_start_str}/{chunk_end_str}"
            )
            logger.debug(
                f"Requesting daily steps data for chunk: "
                f"{chunk_start_str} to {chunk_end_str}"
            )

            chunk_results = self.connectapi(url)
            if chunk_results:
                all_results.extend(chunk_results)

            # Move to next chunk
            current_start = chunk_end + timedelta(days=1)

        return all_results

    def get_weekly_steps(self, end: str, weeks: int = 52) -> list[dict[str, Any]]:
        """Fetch weekly steps aggregates.

        Args:
            end: End date string in format 'YYYY-MM-DD'
            weeks: Number of weeks to fetch (default 52 = 1 year)

        Returns:
            List of weekly step aggregates containing:
            - totalSteps: Total steps for the week
            - averageSteps: Average daily steps
            - totalDistance: Total distance in meters
            - averageDistance: Average daily distance
            - wellnessDataDaysCount: Days with data

        """
        end = _validate_date_format(end, "end")
        weeks = _validate_positive_integer(weeks, "weeks")

        url = f"{self.garmin_connect_weekly_stats_steps_url}/{end}/{weeks}"
        logger.debug("Requesting weekly steps data for %d weeks ending %s", weeks, end)

        return self.connectapi(url)

    def get_weekly_stress(self, end: str, weeks: int = 52) -> list[dict[str, Any]]:
        """Fetch weekly stress aggregates.

        Args:
            end: End date string in format 'YYYY-MM-DD'
            weeks: Number of weeks to fetch (default 52 = 1 year)

        Returns:
            List of weekly stress aggregates containing:
            - value: Overall stress value for the week
            - calendarDate: Week start date

        """
        end = _validate_date_format(end, "end")
        weeks = _validate_positive_integer(weeks, "weeks")

        url = f"{self.garmin_connect_weekly_stats_stress_url}/{end}/{weeks}"
        logger.debug("Requesting weekly stress data for %d weeks ending %s", weeks, end)

        return self.connectapi(url)

    def get_weekly_intensity_minutes(
        self, start: str, end: str
    ) -> list[dict[str, Any]]:
        """Fetch weekly intensity minutes aggregates.

        Args:
            start: Start date string in format 'YYYY-MM-DD'
            end: End date string in format 'YYYY-MM-DD'

        Returns:
            List of weekly intensity minute aggregates containing:
            - weeklyGoal: Weekly intensity minutes goal
            - moderateValue: Moderate intensity minutes
            - vigorousValue: Vigorous intensity minutes
            - calendarDate: Week start date

        """
        start = _validate_date_format(start, "start")
        end = _validate_date_format(end, "end")

        url = f"{self.garmin_connect_weekly_stats_intensity_minutes_url}/{start}/{end}"
        logger.debug("Requesting weekly intensity minutes from %s to %s", start, end)

        return self.connectapi(url)

    def get_heart_rates(self, cdate: str) -> dict[str, Any]:
        """Fetch available heart rates data 'cDate' format 'YYYY-MM-DD'.

        Args:
            cdate: Date string in format 'YYYY-MM-DD'

        Returns:
            Dictionary containing heart rate data for the specified date

        Raises:
            ValueError: If cdate format is invalid
            GarminConnectConnectionError: If no data received
            GarminConnectAuthenticationError: If authentication fails

        """
        # Validate input
        cdate = _validate_date_format(cdate, "cdate")

        url = (
            f"{self.garmin_connect_heartrates_daily_url}/{self._require_display_name()}"
        )
        params = {"date": cdate}
        logger.debug("Requesting heart rates")

        response = self.connectapi(url, params=params)

        if response is None:
            raise GarminConnectConnectionError("No heart rate data received")

        return response

    def get_body_battery(
        self, startdate: str, enddate: str | None = None
    ) -> list[dict[str, Any]]:
        """Return body battery values by day for 'startdate' format
        'YYYY-MM-DD' through enddate 'YYYY-MM-DD'.
        """
        startdate = _validate_date_format(startdate, "startdate")
        if enddate is None:
            enddate = startdate
        else:
            enddate = _validate_date_format(enddate, "enddate")
        url = self.garmin_connect_daily_body_battery_url
        params = {"startDate": startdate, "endDate": enddate}
        logger.debug("Requesting body battery data")

        return self.connectapi(url, params=params)

    def get_body_battery_events(self, cdate: str) -> list[dict[str, Any]]:
        """Return body battery events for date 'cdate' format 'YYYY-MM-DD'.
        The return value is a list of dictionaries, where each dictionary contains event data for a specific event.
        Events can include sleep, recorded activities, auto-detected activities, and naps.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_body_battery_events_url}/{cdate}"
        logger.debug("Requesting body battery event data")

        return self.connectapi(url)

    def get_body_battery_message(self) -> dict[str, Any]:
        """Return the data behind today's Body Battery message in the app.

        GET /wellness-service/wellness/bodyBattery/messagingToday. The
        endpoint takes no date and always answers for today. The response has ``calendarDate``,
        ``deltaValue`` (the change), ``timeOfDay``, the start and end of the
        period it covers and ``confirmedTotalSleepSeconds``; the fields are
        null when there is nothing to report.
        """
        url = f"{self.garmin_connect_wellness_url}/bodyBattery/messagingToday"
        logger.debug("Requesting today's body battery message")
        return self.connectapi(url)

    def get_health_status(self, cdate: str | None = None) -> dict[str, Any]:
        """Return Health Status for a day (default today).

        GET /healthstatus-service/healthstatus/summary/{date}: the overnight
        metrics Garmin compares with the user's baseline, as on the Health
        Status page. Empty dict when the day has no Health Status (Garmin
        answers 204).

        ``metrics`` has one entry per metric. Its ``type`` is ``HRV``,
        ``HR``, ``SPO2``, ``RESPIRATION``, ``SKIN_TEMP_C`` or
        ``SKIN_TEMP_F``, and its ``status`` for example ``IN_RANGE``,
        ``ABOVE``, ``BELOW`` or ``UNKNOWN`` (then ``value`` is None). It also
        has ``percentage``, ``feedbackKey`` and the user's usual range,
        ``baselineLowerLimit`` to ``baselineUpperLimit``. ``outliersCount``
        is a number for the whole day.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_health_status_url}/{cdate}"
        logger.debug("Requesting health status")
        return self.connectapi(url)

    def get_health_status_range(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return Health Status summaries for each day in a date range.

        GET /healthstatus-service/healthstatus/summary/{start}/{end}. The
        list is empty when the range has no Health Status. Each entry has the
        fields described in :meth:`get_health_status`.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_health_status_url}/{start}/{end}"
        logger.debug("Requesting health status range")
        return self.connectapi(url)

    def get_manual_stress_levels(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return the stress levels the user logged by hand in a date range.

        GET /metrics-service/metrics/manualstresslevel/daily/{start}/{end}.
        Each entry has ``calendarDate`` and ``manualStressLevel``. The list
        is empty when nothing was logged in the range.
        """
        start, end = _validate_date_range(start, end)
        url = (
            f"{self.garmin_connect_metrics_base_url}/manualstresslevel/daily/"
            f"{start}/{end}"
        )
        logger.debug("Requesting manual stress levels")
        return self.connectapi(url)

    def add_hydration_data(
        self,
        value_in_ml: float,
        timestamp: str | None = None,
        cdate: str | None = None,
    ) -> dict[str, Any]:
        """Log a hydration intake in ml (negative values subtract).  Defaults to current date and current timestamp if left empty
        :param float required - value_in_ml: The number of ml of water you wish to add (positive) or subtract (negative)
        :param timestamp optional - timestamp: The timestamp of the hydration update, format 'YYYY-MM-DDThh:mm:ss.ms' Defaults to current timestamp. Local time, unless it has an offset (such as 'Z'): then it is converted to your Garmin timezone.
        :param date optional - cdate: The date of the weigh in, format 'YYYY-MM-DD'. Defaults to current date.
        """
        # Validate inputs
        if isinstance(value_in_ml, bool) or not isinstance(value_in_ml, numbers.Real):
            raise ValueError("value_in_ml must be a number")
        value_in_ml = float(value_in_ml)
        if not math.isfinite(value_in_ml):
            raise ValueError("value_in_ml must be a finite number")

        # Allow negative values for subtraction but validate reasonable range
        if abs(value_in_ml) > MAX_HYDRATION_ML:
            raise ValueError(
                f"value_in_ml seems unreasonably high (>{MAX_HYDRATION_ML}ml)"
            )

        url = self.garmin_connect_set_hydration_url

        if timestamp is None and cdate is None:
            # If both are null, use today and now in the user's Garmin timezone
            raw_ts = self.now()
            cdate = raw_ts.date().isoformat()
            timestamp = _fmt_ts(raw_ts)

        elif cdate is not None and timestamp is None:
            # If cdate is provided, validate and use midnight local time
            cdate = _validate_date_format(cdate, "cdate")
            raw_ts = datetime.strptime(cdate, DATE_FORMAT_STR)  # midnight local
            timestamp = _fmt_ts(raw_ts)

        elif cdate is None and timestamp is not None:
            # If timestamp is provided, normalize and set cdate to its date part
            if not isinstance(timestamp, str):
                raise ValueError("timestamp must be a string")
            try:
                try:
                    raw_ts = datetime.fromisoformat(timestamp)
                except ValueError:
                    raw_ts = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S")
                if raw_ts.tzinfo is not None:
                    raw_ts = raw_ts.astimezone(self._profile_tzinfo())
                cdate = raw_ts.date().isoformat()
                timestamp = _fmt_ts(raw_ts)
            except ValueError as e:
                raise ValueError("invalid timestamp format (expected ISO 8601)") from e
        else:
            # Both provided - validate consistency and normalize
            if not isinstance(cdate, str):
                raise ValueError("cdate must be a string")
            cdate = _validate_date_format(cdate, "cdate")
            if not isinstance(timestamp, str):
                raise ValueError("timestamp must be a string")
            try:
                try:
                    raw_ts = datetime.fromisoformat(timestamp)
                except ValueError:
                    raw_ts = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S")
                if raw_ts.tzinfo is not None:
                    raw_ts = raw_ts.astimezone(self._profile_tzinfo())
                ts_date = raw_ts.date().isoformat()
                if ts_date != cdate:
                    raise ValueError(
                        f"timestamp date ({ts_date}) doesn't match cdate ({cdate})"
                    )
                timestamp = _fmt_ts(raw_ts)
            except ValueError:
                raise

        payload: dict[str, Any] = {
            "calendarDate": cdate,
            "timestampLocal": timestamp,
            "valueInML": value_in_ml,
        }
        if self.profile_id is not None:
            # The web app includes the profile id in the hydration log entry.
            payload["userProfileId"] = self.profile_id

        logger.debug("Adding hydration data")
        return self.client.put("connectapi", url, json=payload).json()

    def get_hydration_data(self, cdate: str) -> dict[str, Any]:
        """Return available hydration data 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_hydration_url}/{cdate}"
        logger.debug("Requesting hydration data")

        return self.connectapi(url)

    def get_respiration_data(self, cdate: str) -> dict[str, Any]:
        """Return available respiration data 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_respiration_url}/{cdate}"
        logger.debug("Requesting respiration data")

        return self.connectapi(url)

    def get_spo2_data(self, cdate: str) -> dict[str, Any]:
        """Return available SpO2 data 'cdate' format 'YYYY-MM-DD'.

        The API occasionally returns ``lastSevenDaysAvgSpO2`` as a string; it is
        converted to ``float`` when that happens so the field is consistent with
        the other numeric SpO2 values.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_spo2_url}/{cdate}"
        logger.debug("Requesting SpO2 data")

        data = self.connectapi(url)
        if isinstance(data, dict):
            value = data.get("lastSevenDaysAvgSpO2")
            if isinstance(value, str):
                data["lastSevenDaysAvgSpO2"] = float(value)
        return data

    def get_intensity_minutes_data(self, cdate: str) -> dict[str, Any]:
        """Return available Intensity Minutes data 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_intensity_minutes}/{cdate}"
        logger.debug("Requesting Intensity Minutes data")

        return self.connectapi(url)

    def get_all_day_stress(self, cdate: str) -> dict[str, Any]:
        """Return available all day stress data 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_stress_url}/{cdate}"
        logger.debug("Requesting all day stress data")

        return self.connectapi(url)

    def get_all_day_events(self, cdate: str) -> dict[str, Any]:
        """Return available daily events data 'cdate' format 'YYYY-MM-DD'.
        Includes autodetected activities, even if not recorded on the watch.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = self.garmin_daily_events_url
        logger.debug("Requesting all day events data")

        return self.connectapi(url, params={"calendarDate": cdate})

    def get_sleep_data(self, cdate: str) -> dict[str, Any]:
        """Return sleep data for 'cdate' format 'YYYY-MM-DD'.

        ``cdate`` is the day you woke up. For example, ``2026-12-20`` returns the
        night between the 19th and the 20th.

        The response is passed through exactly as Garmin returns it. Some users
        (notably China/UTC+8 accounts on connect.garmin.cn) have reported that
        ``sleepStartTimestampLocal`` / ``sleepEndTimestampLocal`` can be offset
        by the local timezone twice. When in doubt, use the ``*GMT`` fields and
        convert to local time yourself.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_sleep_url}/{self._require_display_name()}"
        params = {"date": cdate, "nonSleepBufferMinutes": 60}
        logger.debug("Requesting sleep data")

        return self.connectapi(url, params=params)

    def get_sleep_daily(self, start: str, end: str) -> list[dict[str, Any]]:
        """Fetch daily sleep summaries for 'start' and 'end' format 'YYYY-MM-DD'.

        Note: The Garmin Connect sleep-stats endpoint has a 28-day limit per
        request. For date ranges exceeding 28 days, this method automatically
        splits the range into chunks and makes multiple API calls, then merges
        the results, de-duplicating by calendar date.
        """
        start, end = _validate_date_range(start, end)
        start_date = datetime.strptime(start, DATE_FORMAT_STR).date()
        end_date = datetime.strptime(end, DATE_FORMAT_STR).date()

        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        current_start = start_date

        while current_start <= end_date:
            chunk_end = min(current_start + timedelta(days=27), end_date)
            url = (
                "/sleep-service/stats/sleep/daily/"
                f"{current_start.isoformat()}/{chunk_end.isoformat()}"
            )
            logger.debug(
                f"Requesting daily sleep data for chunk: "
                f"{current_start.isoformat()} to {chunk_end.isoformat()}"
            )
            data = self.connectapi(url)
            for row in (data or {}).get("individualStats") or []:
                cal_date = row.get("calendarDate")
                if cal_date and cal_date not in seen:
                    seen.add(cal_date)
                    results.append(row)

            current_start = chunk_end + timedelta(days=1)

        results.sort(key=lambda r: r.get("calendarDate") or "")
        return results

    def get_stress_data(self, cdate: str) -> dict[str, Any]:
        """Return stress data for 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_stress_url}/{cdate}"
        logger.debug("Requesting stress data")

        return self.connectapi(url)

    def get_lifestyle_logging_data(self, cdate: str) -> dict[str, Any]:
        """Return lifestyle logging data for 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_lifestyle_logging_url}/{cdate}"
        logger.debug("Requesting lifestyle logging data")

        return self.connectapi(url)

    def get_lifestyle_behaviors(self, cdate: str) -> list[dict[str, Any]]:
        """Return every lifestyle logging behavior, built-in and custom.

        GET /lifestylelogging-service/behaviours/{date}. Each behavior has a
        ``behaviourId``, ``name``, ``category``, ``measurementType`` (``NONE``
        for yes/no, ``QUANTITY`` for a count), ``subTypes`` (or null) and
        ``tracked``. Custom behaviors have a category starting with
        ``CUSTOM``.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_lifestyle_behaviors_url}/{cdate}"
        logger.debug("Requesting lifestyle behaviors")

        return self.connectapi(url)

    def get_lifestyle_logging_stats(self, start: str, end: str) -> dict[str, Any]:
        """Return how many tracked behaviors were logged on each day of a range.

        GET /lifestylelogging-service/behaviours/stats/{start}/{end}. Each
        entry of ``completionStats`` has ``calendarDate``, ``totalTracking``
        (behaviors tracked that day) and ``completedTracking`` (how many of
        them were logged). Days Garmin has no lifestyle data for are left
        out, so match entries by ``calendarDate``. Garmin accepts at most 31
        days between ``start`` and ``end``; a longer range raises
        ``ValueError`` before any request.
        """
        start, end = _validate_date_range(start, end)
        span = date.fromisoformat(end) - date.fromisoformat(start)
        if span.days > 31:
            raise ValueError("end can be at most 31 days after start")
        url = f"{self.garmin_connect_lifestyle_behaviors_url}/stats/{start}/{end}"
        logger.debug("Requesting lifestyle logging stats %s to %s", start, end)
        return self.connectapi(url)

    def set_tracked_lifestyle_behaviors(
        self, behavior_ids: list[int], cdate: str | None = None
    ) -> dict[str, Any]:
        """Set which lifestyle behaviors are tracked from a date on.

        PUT /lifestylelogging-service/trackedBehaviours with
        ``{"trackedBehaviours": [ids], "calendarDate", "userProfilePk"}``.
        The list replaces the whole tracked list; ``[]`` untracks everything.
        Logs only appear in :meth:`get_lifestyle_logging_data` for behaviors
        tracked on that date. Returns the request body as Garmin echoes it.
        """
        # dict.fromkeys drops repeated ids and keeps the order.
        behavior_ids = list(
            dict.fromkeys(
                _validate_id_list(behavior_ids, "behavior_ids", allow_empty=True)
            )
        )
        cdate = self._date_or_today(cdate)
        payload = {
            "trackedBehaviours": behavior_ids,
            "calendarDate": cdate,
            "userProfilePk": self._require_profile_id(),
        }
        logger.debug("Tracking %d lifestyle behavior(s)", len(behavior_ids))
        return self.client.put(
            "connectapi",
            self.garmin_connect_tracked_lifestyle_behaviors_url,
            json=payload,
            api=True,
        )

    def log_lifestyle_behavior(
        self,
        behavior_id: int | str,
        cdate: str,
        logged: bool = True,
        amount: int | None = None,
        sub_type_amounts: dict[int, int] | None = None,
    ) -> Any:
        """Log a lifestyle behavior for a day, replacing that day's entry.

        PUT /lifestylelogging-service/dailyLog/{behaviourId}/{date} with
        ``logStatus`` (``YES`` when ``logged``, else ``NO``) and
        ``updateTimestamp`` (local time). For a ``QUANTITY`` behavior pass
        ``amount``, or ``sub_type_amounts`` as ``{subTypeId: amount}`` for one
        with sub-types (Alcohol, caffeine). Amounts are integers from 1 to 25.
        The behavior's ``measurementType`` and ``subTypes`` from
        :meth:`get_lifestyle_behaviors` say which of these fit; they are not
        looked up here, so an amount for a yes/no behavior or a sub-type id
        of another behavior goes to Garmin as given.
        Garmin answers with an empty body. The entry only shows in
        :meth:`get_lifestyle_logging_data` if the behavior is tracked on that
        date (see :meth:`set_tracked_lifestyle_behaviors`).
        """
        behavior_id = _coerce_positive_id(behavior_id, "behavior_id")
        cdate = _validate_date_format(cdate, "cdate")
        if not isinstance(logged, bool):
            raise ValueError("logged must be a bool")
        if amount is not None and sub_type_amounts is not None:
            raise ValueError("pass amount or sub_type_amounts, not both")
        if not logged and (amount is not None or sub_type_amounts is not None):
            raise ValueError("amounts can only be logged with logged=True")
        details: list[dict[str, Any]] | None = None
        if amount is not None:
            details = [{"amount": _validate_lifestyle_amount(amount)}]
        elif sub_type_amounts is not None:
            if not isinstance(sub_type_amounts, dict) or not sub_type_amounts:
                raise ValueError("sub_type_amounts must be a non-empty dict")
            details = []
            for key, value in sub_type_amounts.items():
                sub_type_id = _coerce_positive_id(key, "subTypeId")
                if any(d["subTypeId"] == sub_type_id for d in details):
                    raise ValueError(f"sub-type {sub_type_id} is given more than once")
                details.append(
                    {
                        "subTypeId": sub_type_id,
                        "subTypeName": "",
                        "amount": _validate_lifestyle_amount(value),
                    }
                )
        now = self.now()
        payload: dict[str, Any] = {
            "logStatus": "YES" if logged else "NO",
            "updateTimestamp": (
                f"{now.strftime('%Y-%m-%dT%H:%M:%S')}.{now.microsecond // 100000}"
            ),
        }
        if details is not None:
            payload["details"] = details
        url = f"{self.garmin_connect_daily_lifestyle_logging_url}/{behavior_id}/{cdate}"
        logger.debug("Logging lifestyle behavior %s on %s", behavior_id, cdate)
        return self._json_or_none(self.client.put("connectapi", url, json=payload))

    def clear_lifestyle_behavior_log(self, behavior_id: int | str, cdate: str) -> Any:
        """Remove a day's log entry for a lifestyle behavior.

        DELETE /lifestylelogging-service/dailyLog/{behaviourId}/{date}. Garmin
        answers with an empty body. While the behavior is tracked, the daily
        log still lists it afterwards, without a ``logStatus``.
        """
        behavior_id = _coerce_positive_id(behavior_id, "behavior_id")
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_daily_lifestyle_logging_url}/{behavior_id}/{cdate}"
        logger.debug("Clearing lifestyle behavior %s log on %s", behavior_id, cdate)
        return self._json_or_none(self.client.delete("connectapi", url))

    def create_lifestyle_behaviors(
        self, behaviors: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Create custom lifestyle behaviors and return them.

        POST /lifestylelogging-service/behaviours/batch with a list of
        ``{"name", "measurementType", "sleepRelated"}``. Each behavior is a
        dict with ``name``, ``measurement_type`` (``NONE`` for yes/no, the
        default, or ``QUANTITY`` for a count) and ``sleep_related`` (default
        False). New behaviors are not tracked; track them with
        :meth:`set_tracked_lifestyle_behaviors`.
        """
        if not isinstance(behaviors, list) or not behaviors:
            raise ValueError("behaviors must be a non-empty list")
        payload = []
        for i, behavior in enumerate(behaviors):
            if not isinstance(behavior, dict):
                raise ValueError(f"behaviors[{i}] must be a dict")
            unknown = set(behavior) - VALID_LIFESTYLE_BEHAVIOR_KEYS
            if unknown:
                raise ValueError(f"behaviors[{i}] has unknown keys: {sorted(unknown)}")
            payload.append(
                _lifestyle_behavior_body(
                    behavior.get("name"),
                    behavior.get("measurement_type", "NONE"),
                    behavior.get("sleep_related", False),
                    f"behaviors[{i}]",
                )
            )
        url = f"{self.garmin_connect_lifestyle_behaviors_url}/batch"
        logger.debug("Creating %d lifestyle behavior(s)", len(payload))
        return self.client.post("connectapi", url, json=payload, api=True)

    def update_lifestyle_behavior(
        self,
        behavior_id: int | str,
        *,
        name: str | None = None,
        measurement_type: str | None = None,
        sleep_related: bool | None = None,
    ) -> dict[str, Any]:
        """Edit a custom lifestyle behavior and return it.

        PUT /lifestylelogging-service/behaviours/{behaviourId} with
        ``{"measurementType", "name", "sleepRelated"}``. The current values
        are read with :meth:`get_lifestyle_behaviors` and only the given
        arguments change; only those are validated, so a stored value this
        library does not know is sent back unchanged. Only custom behaviors (category starting with
        ``CUSTOM``) are accepted; editing a built-in one was not tried.
        """
        behavior_id = _coerce_positive_id(behavior_id, "behavior_id")
        if name is None and measurement_type is None and sleep_related is None:
            raise ValueError("nothing to change")
        label = "behavior"
        new_name = None if name is None else _lifestyle_behavior_name(name, label)
        new_type = (
            None
            if measurement_type is None
            else _lifestyle_measurement_type(measurement_type, label)
        )
        new_sleep = (
            None
            if sleep_related is None
            else _lifestyle_sleep_related(sleep_related, label)
        )
        current = self._custom_lifestyle_behaviors([behavior_id])[0]
        payload = {
            "measurementType": (
                current.get("measurementType") if new_type is None else new_type
            ),
            "name": current.get("name") if new_name is None else new_name,
            "sleepRelated": (
                current.get("sleepRelated") if new_sleep is None else new_sleep
            ),
        }
        url = f"{self.garmin_connect_lifestyle_behaviors_url}/{behavior_id}"
        logger.debug("Updating lifestyle behavior %s", behavior_id)
        return self.client.put("connectapi", url, json=payload, api=True)

    def _custom_lifestyle_behaviors(
        self, behavior_ids: list[int]
    ) -> list[dict[str, Any]]:
        """Return the custom behaviors with these ids, in order.

        Raises ValueError when an id is unknown or names a built-in behavior
        (category not starting with ``CUSTOM``).
        """
        behaviors = {
            b.get("behaviourId"): b
            for b in self.get_lifestyle_behaviors(self.today().isoformat()) or []
            if isinstance(b, dict)
        }
        found = []
        for behavior_id in behavior_ids:
            behavior = behaviors.get(behavior_id)
            if behavior is None:
                raise ValueError(f"lifestyle behavior {behavior_id} not found")
            if not str(behavior.get("category") or "").startswith("CUSTOM"):
                raise ValueError(
                    f"lifestyle behavior {behavior_id} is not a custom one"
                )
            found.append(behavior)
        return found

    def delete_lifestyle_behaviors(self, behavior_ids: list[int]) -> Any:
        """Delete custom lifestyle behaviors.

        DELETE /lifestylelogging-service/behaviours/batchDelete with
        ``{"ids": [...]}``. The ids are first checked with
        :meth:`get_lifestyle_behaviors`: an unknown id or a built-in behavior
        (category not starting with ``CUSTOM``) raises ValueError and nothing
        is deleted. Garmin answers with an empty body.
        """
        behavior_ids = list(
            dict.fromkeys(_validate_id_list(behavior_ids, "behavior_ids"))
        )
        self._custom_lifestyle_behaviors(behavior_ids)
        url = f"{self.garmin_connect_lifestyle_behaviors_url}/batchDelete"
        logger.debug("Deleting %d lifestyle behavior(s)", len(behavior_ids))
        return self._json_or_none(
            self.client.delete("connectapi", url, json={"ids": behavior_ids})
        )

    def get_lifestyle_auto_logging(self) -> dict[str, Any]:
        """Return the lifestyle auto-logging setting as ``{"key", "value"}``.

        GET /userpreference-service/lifestyle.auto-logging.enabled. ``value``
        is ``"true"``, ``"false"`` or null when never set.
        """
        logger.debug("Requesting lifestyle auto-logging setting")
        return self.connectapi(self.garmin_connect_lifestyle_auto_logging_url)

    def set_lifestyle_auto_logging(self, enabled: bool) -> dict[str, Any]:
        """Turn lifestyle auto-logging on or off.

        PUT /userpreference-service/lifestyle.auto-logging.enabled with
        ``{"key": "lifestyle.auto-logging.enabled", "value": "true"|"false"}``.
        It is the setting behind automatic logging of the exercise behaviors
        from recorded activities; that effect itself was not observed.
        Returns the request body as Garmin echoes it.
        """
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a bool")
        payload = {
            "key": "lifestyle.auto-logging.enabled",
            "value": "true" if enabled else "false",
        }
        logger.debug("Setting lifestyle auto-logging to %s", enabled)
        return self.client.put(
            "connectapi",
            self.garmin_connect_lifestyle_auto_logging_url,
            json=payload,
            api=True,
        )

    def get_rhr_day(self, cdate: str) -> dict[str, Any]:
        """Return resting heart rate data for 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_rhr_url}/{self._require_display_name()}"
        params = {
            "fromDate": cdate,
            "untilDate": cdate,
            "metricId": 60,
        }
        logger.debug("Requesting resting heartrate data")

        return self.connectapi(url, params=params)

    def get_rhr_daily(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return daily resting heart rate for a date range ('start'/'end' format 'YYYY-MM-DD').

        Unlike `get_rhr_day`, which is limited to a single day, this queries
        the same wellness-stats endpoint with distinct fromDate/untilDate to
        fetch a range (up to ~1 year) in a single request.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_rhr_url}/{self._require_display_name()}"
        params = {
            "fromDate": start,
            "untilDate": end,
            "metricId": 60,
        }
        logger.debug("Requesting resting heartrate data range")

        data = self.connectapi(url, params=params)
        rows = ((data or {}).get("allMetrics") or {}).get("metricsMap", {}).get(
            "WELLNESS_RESTING_HEART_RATE"
        ) or []
        return [
            {"calendarDate": row.get("calendarDate"), "value": row.get("value")}
            for row in rows
            if row.get("value") is not None
        ]

    def get_calories_daily(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return daily active + resting (BMR) calories for a date range.

        'start'/'end' format 'YYYY-MM-DD'. Uses the same wellness-stats
        endpoint as `get_rhr_daily` (metric IDs 22 = active calories, 23 = BMR
        calories) to fetch both series for the range in a single request.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_rhr_url}/{self._require_display_name()}"
        params = {
            "fromDate": start,
            "untilDate": end,
            "metricId": [22, 23],
        }
        logger.debug("Requesting daily calories data range")

        data = self.connectapi(url, params=params)
        metrics = ((data or {}).get("allMetrics") or {}).get("metricsMap", {})

        def _by_date(key: str) -> dict[str, float]:
            return {
                row.get("calendarDate"): row.get("value")
                for row in (metrics.get(key) or [])
                if row.get("calendarDate") is not None and row.get("value") is not None
            }

        active = _by_date("WELLNESS_ACTIVE_CALORIES")
        resting = _by_date("WELLNESS_BMR_CALORIES")
        results: list[dict[str, Any]] = []
        for cal_date in sorted(set(active) | set(resting)):
            a = active.get(cal_date)
            r = resting.get(cal_date)
            if a is None and r is None:
                continue
            results.append(
                {
                    "calendarDate": cal_date,
                    "active": a,
                    "resting": r,
                    "total": (a or 0) + (r or 0),
                }
            )
        return results

    def get_hrv_data(self, cdate: str) -> dict[str, Any] | None:
        """Return HRV (Heart Rate Variability) data for 'cdate' format 'YYYY-MM-DD'.

        ``cdate`` is the day you woke up. For example, ``2026-12-20`` returns the
        night between the 19th and the 20th.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_hrv_url}/{cdate}"
        logger.debug("Requesting Heart Rate Variability (hrv) data")

        return self.connectapi(url)

    def get_hrv_data_range(self, start: str, end: str) -> dict[str, Any] | None:
        """Return HRV (Heart Rate Variability) data for a date range.

        'start'/'end' format 'YYYY-MM-DD'. Unlike `get_hrv_data`, which is
        limited to a single day, this queries the same endpoint with distinct
        start/end dates to fetch a range in one request.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_hrv_url}/daily/{start}/{end}"
        logger.debug("Requesting Heart Rate Variability (hrv) data range")

        return self.connectapi(url)

    def download_health_snapshot(self, requested_date: str) -> bytes:
        """Download the Health Snapshot ZIP file for a calendar date."""
        requested_date = _validate_date_format(requested_date, "requested_date")
        url = f"{self.garmin_connect_health_snapshot_download}/{requested_date}"

        logger.debug("Downloading Health Snapshot from %s", url)

        return self.download(url)

    def get_jetlag_trips(self) -> list[dict[str, Any]]:
        """Return all Jet Lag Adviser trips, each with its flights."""
        url = f"{self.garmin_connect_jetlag_trip_url}/all"
        logger.debug("Requesting jet lag trips")
        return self.connectapi(url)

    def _jetlag_trip_payload(
        self, start_date: str, end_date: str, flights: list[dict[str, Any]]
    ) -> dict[str, Any]:
        start_date, end_date = _validate_date_range(start_date, end_date)
        payload: dict[str, Any] = {
            "startDate": start_date,
            "endDate": end_date,
            "flights": _validate_jetlag_flights(flights),
        }
        if self.profile_id is not None:
            payload["userId"] = self.profile_id
        return payload

    def add_jetlag_trip(
        self, start_date: str, end_date: str, flights: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Create a Jet Lag Adviser trip.

        Each flight is a dict with ``originLocation``, ``originTimezone`` and
        ``originTimestamp``, and the same three ``destination*`` keys. A
        location is free text. A timezone is the UTC offset at that place on
        that date, such as ``"-07:00"``. A timestamp is the local time at that
        place without an offset, such as ``"2026-10-04T15:20:00.00"``. Garmin
        does not geocode the location, so the offset must be correct.

        Each flight is one leg, so a connection is two flights (PDX to MSP,
        then MSP to ATL). Garmin does not check that the legs connect or
        that a leg changes timezone. It also accepts dates in the past and a
        ``start_date`` before the first flight, which the web page does not
        allow. The web page names a trip after its first flight only, and
        shows the first departure to the last arrival. Garmin deletes a trip
        by itself after the trip ends and the user has adjusted to the home
        timezone. Garmin can refuse a trip whose dates overlap an existing
        trip, with HTTP 400 "A trip already exists for this date range".

        Returns the trip with its new ``tripId`` and a ``flightId`` on each
        flight. ``dailyStatus``, the guidance that Garmin calculates, is not
        in this response. It appears in :meth:`get_jetlag_trips` only after
        travel starts.
        """
        payload = self._jetlag_trip_payload(start_date, end_date, flights)
        logger.debug("Creating jet lag trip %s to %s", start_date, end_date)
        return self.client.post(
            "connectapi", self.garmin_connect_jetlag_trip_url, json=payload, api=True
        )

    def update_jetlag_trip(
        self,
        trip_id: int | str,
        start_date: str,
        end_date: str,
        flights: list[dict[str, Any]],
    ) -> Any:
        """Replace a Jet Lag Adviser trip.

        The PUT replaces the whole trip, so ``flights`` must hold every flight,
        in the format of :meth:`add_jetlag_trip`. Keep the ``flightId`` from
        :meth:`get_jetlag_trips` on each flight that stays. ``tripId`` is set
        to ``trip_id`` on the trip and on each flight. Garmin answers with an
        empty body.
        """
        trip_id = _coerce_positive_id(trip_id, "trip_id")
        payload = self._jetlag_trip_payload(start_date, end_date, flights)
        payload["tripId"] = trip_id
        payload["flights"] = [
            flight | {"tripId": trip_id} for flight in payload["flights"]
        ]
        logger.debug("Updating jet lag trip %s", trip_id)
        return self.client.put(
            "connectapi", self.garmin_connect_jetlag_trip_url, json=payload, api=True
        )

    def delete_jetlag_trip(self, trip_id: int | str) -> Any:
        """Delete a Jet Lag Adviser trip. Garmin answers with an empty body."""
        trip_id = _coerce_positive_id(trip_id, "trip_id")
        url = f"{self.garmin_connect_jetlag_trip_url}/{trip_id}"
        logger.debug("Deleting jet lag trip %s", trip_id)
        return self.client.delete("connectapi", url, api=True)

    def get_daily_stats(
        self,
        start: str,
        end: str,
        stats_type: str = "STEPS",
        current_date: str | None = None,
        aggregated: bool = False,
    ) -> dict[str, Any]:
        """Return a daily series of steps, pushes or calories with aggregations.

        GET /usersummary-service/stats/daily[/aggregated]/{start}/{end}
        ?statsType=STEPS|PUSHES|CALORIES&currentDate= — the endpoint the web
        app's reports use (the older ``stats/steps/daily`` behind
        ``get_daily_steps`` still works too). Returns ``{"values": [...],
        "aggregations": {...}}``.
        """
        start, end = _validate_date_range(start, end)
        stats_type = stats_type.strip().upper()
        if stats_type not in VALID_DAILY_STATS_TYPES:
            raise ValueError(
                f"stats_type must be one of {sorted(VALID_DAILY_STATS_TYPES)}"
            )
        current_date = self._date_or_today(current_date, "current_date")
        path = "daily/aggregated" if aggregated else "daily"
        url = f"{self.garmin_connect_usersummary_stats_url}/{path}/{start}/{end}"
        params = {"statsType": stats_type, "currentDate": current_date}
        logger.debug("Requesting daily %s stats", stats_type)
        return self.connectapi(url, params=params)

    def _usersummary_daily_series(self, series: str, start: str, end: str) -> Any:
        start, end = _validate_date_range(start, end)
        url = (
            f"{self.garmin_connect_usersummary_stats_url}/{series}/daily/{start}/{end}"
        )
        logger.debug("Requesting daily %s stats", series)
        return self.connectapi(url)

    def _usersummary_weekly_series(
        self, series: str, end: str | None, weeks: int
    ) -> Any:
        end = self._date_or_today(end, "end")
        weeks = _validate_positive_integer(weeks, "weeks")
        url = (
            f"{self.garmin_connect_usersummary_stats_url}/{series}/weekly/{end}/{weeks}"
        )
        logger.debug("Requesting weekly %s stats", series)
        return self.connectapi(url)

    def get_daily_heart_rate_stats(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return resting / min / max heart rate per day.

        GET /usersummary-service/stats/heartRate/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("heartRate", start, end)

    def get_weekly_heart_rate_stats(
        self, end: str | None = None, weeks: int = 52
    ) -> list[dict[str, Any]]:
        """Return weekly heart rate averages (incl. abnormal HR alert counts).

        GET /usersummary-service/stats/heartRate/weekly/{end}/{weeks}.
        """
        return self._usersummary_weekly_series("heartRate", end, weeks)

    def get_daily_stress_stats(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return overall stress level and stress durations per day.

        GET /usersummary-service/stats/stress/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("stress", start, end)

    def get_daily_body_battery_stats(
        self, start: str, end: str
    ) -> list[dict[str, Any]]:
        """Return the daily Body Battery low/high values.

        GET /usersummary-service/stats/bodybattery/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("bodybattery", start, end)

    def get_daily_intensity_minutes_stats(
        self, start: str, end: str
    ) -> list[dict[str, Any]]:
        """Return moderate/vigorous intensity minutes per day with the weekly goal.

        GET /usersummary-service/stats/im/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("im", start, end)

    def get_daily_respiration_stats(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return average waking and sleeping respiration per day.

        GET /usersummary-service/stats/respiration/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("respiration", start, end)

    def get_daily_floors_stats(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return floors ascended/descended and the floors goal per day.

        GET /usersummary-service/stats/floors/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("floors", start, end)

    def get_weekly_floors_stats(
        self, end: str | None = None, weeks: int = 52
    ) -> list[dict[str, Any]]:
        """Return weekly floors totals.

        GET /usersummary-service/stats/floors/weekly/{end}/{weeks}.
        """
        return self._usersummary_weekly_series("floors", end, weeks)

    def get_daily_hydration_stats(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return hydration intake per day.

        GET /usersummary-service/stats/hydration/daily/{start}/{end}.
        """
        return self._usersummary_daily_series("hydration", start, end)

    def get_weekly_hydration_stats(
        self, end: str | None = None, weeks: int = 52
    ) -> list[dict[str, Any]]:
        """Return weekly hydration totals.

        GET /usersummary-service/stats/hydration/weekly/{end}/{weeks}.
        """
        return self._usersummary_weekly_series("hydration", end, weeks)

    def get_weekly_calories_stats(
        self, end: str | None = None, weeks: int = 52
    ) -> list[dict[str, Any]]:
        """Return weekly resting/active/total calories.

        GET /usersummary-service/stats/calories/weekly/{end}/{weeks}.
        """
        return self._usersummary_weekly_series("calories", end, weeks)

    def get_monthly_steps(
        self, end: str | None = None, months: int = 12
    ) -> list[dict[str, Any]]:
        """Return monthly step totals for ``months`` months ending at ``end``.

        GET /usersummary-service/stats/steps/monthly/{end}/{months}.
        """
        end = self._date_or_today(end, "end")
        months = _validate_positive_integer(months, "months")
        url = (
            f"{self.garmin_connect_usersummary_stats_url}/steps/monthly/{end}/{months}"
        )
        logger.debug("Requesting monthly steps")
        return self.connectapi(url)

    def get_stats_averages(self, start: str, end: str) -> dict[str, Any]:
        """Return average steps and resting heart rate over a date range.

        GET /usersummary-service/stats/averages/{start}/{end}.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_usersummary_stats_url}/averages/{start}/{end}"
        logger.debug("Requesting stats averages")
        return self.connectapi(url)

    def get_lifetime_totals(self) -> dict[str, Any]:
        """Return lifetime totals (distance, steps, calories, active days, ...).

        GET /usersummary-service/stats/connectLifetimeTotals/{displayName}.
        """
        url = (
            f"{self.garmin_connect_usersummary_stats_url}/connectLifetimeTotals/"
            f"{self._require_display_name()}"
        )
        logger.debug("Requesting lifetime totals")
        return self.connectapi(url)

    def get_daily_summaries(self, start: str, end: str) -> dict[str, Any]:
        """Return full daily summaries for a date range in one call.

        GET /usersummary-service/v2/dailysummaries?startDate&endDate. Returns
        ``{"data": [...]}`` with one entry per day (same fields as
        ``get_user_summary``).
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_usersummary_v2_url}/dailysummaries"
        logger.debug("Requesting daily summaries")
        return self.connectapi(url, params={"startDate": start, "endDate": end})

    def get_week_average_resting_hr(self, cdate: str | None = None) -> dict[str, Any]:
        """Return the 7-day average resting heart rate as of ``cdate``.

        GET /usersummary-service/usersummary/weekAverageRestingHR/{displayName}
        ?calendarDate=.
        """
        cdate = self._date_or_today(cdate)
        url = (
            f"{self.garmin_connect_usersummary_url}/weekAverageRestingHR/"
            f"{self._require_display_name()}"
        )
        logger.debug("Requesting week average resting HR")
        return self.connectapi(url, params={"calendarDate": cdate})

    def get_hydration_all_data(self, cdate: str | None = None) -> dict[str, Any]:
        """Return hydration intake, goal, sweat loss and container settings for a day.

        GET /usersummary-service/usersummary/hydration/allData/{date} — the
        web app's primary hydration read (``get_hydration_data`` is the
        lighter ``hydration/daily`` variant).
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_usersummary_url}/hydration/allData/{cdate}"
        logger.debug("Requesting hydration all data")
        return self.connectapi(url)

    def get_daily_movement(self, cdate: str | None = None) -> dict[str, Any]:
        """Return the daily movement chart (movement per 15-minute block).

        GET /wellness-service/wellness/dailyMovement?calendarDate=.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_wellness_url}/dailyMovement"
        logger.debug("Requesting daily movement")
        return self.connectapi(url, params={"calendarDate": cdate})

    def set_steps_goal(
        self, steps: int | None, cdate: str | None = None
    ) -> dict[str, Any]:
        """Set a manual daily step goal, or return to the device's automatic goal.

        PUT /wellness-service/wellness/wellness-goals/consolidated/steps/{date}
        with the goal object from :meth:`get_steps_goal`. A positive ``steps``
        value sets ``userGoal`` (Garmin reports it back with
        ``userGoalCategory: "manual"``); ``None`` or ``0`` restores the
        automatic goal (``userGoal: 0``, ``userGoalCategory: "my-auto"``).
        Verified live in both directions.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_wellness_url}/wellness-goals/consolidated/steps/{cdate}"
        current = self.connectapi(url)  # same object get_steps_goal returns
        payload = dict(current) if isinstance(current, dict) else {"goalType": "STEPS"}
        if steps:
            payload["userGoal"] = _validate_positive_integer(steps, "steps")
            payload["userGoalCategory"] = "manual"
        else:
            payload["userGoal"] = 0
            payload["userGoalCategory"] = "my-auto"
        logger.debug("Setting steps goal to %s", payload["userGoal"])
        return self.client.put("connectapi", url, json=payload).json()

    def get_sync_timestamp(self) -> str | None:
        """Return the timestamp (UTC, no offset) of the last device sync.

        GET /wellness-service/wellness/syncTimestamp.
        """
        url = f"{self.garmin_connect_wellness_url}/syncTimestamp"
        logger.debug("Requesting sync timestamp")
        return self.connectapi(url)

    def get_hourly_intensity_minutes(
        self, end: str | None = None, days: int = 7
    ) -> Any:
        """Return intensity minutes per hour for up to 7 days ending at ``end``.

        GET /wellness-service/stats/hourly/im/{end}/{days}. Garmin only accepts
        1-7 days inside the current week.
        """
        end = self._date_or_today(end, "end")
        days = _validate_positive_integer(days, "days")
        if days > 7:
            raise ValueError("days must be between 1 and 7")
        url = f"{self.garmin_connect_wellness_stats_url}/hourly/im/{end}/{days}"
        logger.debug("Requesting hourly intensity minutes")
        return self.connectapi(url)

    def get_weekly_wellness_stats(
        self,
        start: str,
        end: str,
        metric_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Return weekly wellness metrics (default: resting heart rate, id 60).

        GET /userstats-service/wellness/weekly/{displayName}
        ?fromWeekStartDate&untilWeekStartDate&metricId[&metricId...]
        &grpParentActType=false. Dates should be week start dates.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_userstats_url}/wellness/weekly/{self._require_display_name()}"
        params: dict[str, Any] = {
            "fromWeekStartDate": start,
            "untilWeekStartDate": end,
            "metricId": _validate_id_list(metric_ids or [60], "metric_ids"),
            "grpParentActType": "false",
        }
        logger.debug("Requesting weekly wellness stats")
        return self.connectapi(url, params=params)

    def get_monthly_wellness_stats(
        self,
        start: str,
        end: str,
        metric_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Return monthly wellness metrics (default: resting heart rate, id 60).

        GET /userstats-service/wellness/monthly/{displayName}
        ?fromMonthStartDate&untilMonthStartDate&metricId&grpParentActType=false.
        Dates should be the first day of a month.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_userstats_url}/wellness/monthly/{self._require_display_name()}"
        params: dict[str, Any] = {
            "fromMonthStartDate": start,
            "untilMonthStartDate": end,
            "metricId": _validate_id_list(metric_ids or [60], "metric_ids"),
            "grpParentActType": "false",
        }
        logger.debug("Requesting monthly wellness stats")
        return self.connectapi(url, params=params)

    def get_user_statistics(self) -> dict[str, Any]:
        """Return the profile statistics block (totals per activity type).

        GET /userstats-service/statistics/{displayName}.
        """
        url = f"{self.garmin_connect_userstats_url}/statistics/{self._require_display_name()}"
        logger.debug("Requesting user statistics")
        return self.connectapi(url)

    def get_daily_sleep(
        self, cdate: str | None = None, non_sleep_buffer_minutes: int | None = 60
    ) -> dict[str, Any]:
        """Return sleep data for a day from the newer sleep-service endpoint.

        GET /sleep-service/sleep/dailySleepData?date[&nonSleepBufferMinutes]
        — the call the web app's Sleep page makes; ``get_sleep_data`` uses the
        older wellness-service variant with the same payload.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_sleep_service_url}/sleep/dailySleepData"
        params: dict[str, Any] = {"date": cdate}
        if non_sleep_buffer_minutes is not None:
            params["nonSleepBufferMinutes"] = _validate_non_negative_integer(
                non_sleep_buffer_minutes, "non_sleep_buffer_minutes"
            )
        logger.debug("Requesting daily sleep")
        return self.connectapi(url, params=params)

    def _sleep_window_utc(
        self, cdate: str, sleep_start: datetime, sleep_end: datetime
    ) -> tuple[str, datetime, datetime]:
        """Validate a night's window; return the date and both times in UTC."""
        cdate = _validate_date_format(cdate, "cdate")
        start, end = _require_window(sleep_start, sleep_end, "sleep_start", "sleep_end")
        if end - start >= _MAX_SLEEP_WINDOW:
            raise ValueError("a sleep window must be shorter than 24 hours")
        # Garmin files a night under the day you woke up where you were, so
        # use sleep_end's own timezone: the profile's timezone would misplace
        # a night slept while travelling.
        wake_day = sleep_end.date().isoformat()
        if wake_day != cdate:
            raise ValueError(
                f"cdate must be the day you wake up ({wake_day}), got: {cdate}"
            )
        return cdate, start, end

    def set_sleep_window(
        self, cdate: str, sleep_start: datetime, sleep_end: datetime
    ) -> dict[str, Any]:
        """Change when the night recorded for a day started and ended.

        ``cdate`` is the sleep's calendar date: the day you woke up, as in
        :meth:`get_daily_sleep`; it must match the date of ``sleep_end`` in
        that datetime's own timezone.
        ``sleep_start`` and ``sleep_end`` must be timezone-aware datetimes
        less than 24 hours apart. Garmin shows the times in your profile's
        timezone, whatever timezone the datetimes carry. URL and method are
        the ones the web app's "Edit sleep" dialog uses: the method reads the
        day's sleep record with GET /sleep-service/sleep/dailySleep?date,
        replaces the four timestamps (``sleepStartTimestampGMT``/``Local`` and
        ``sleepEndTimestampGMT``/``Local``, epoch milliseconds; the local ones
        are the profile's wall-clock time encoded as if it were UTC) and sends
        the whole record back with PUT /sleep-service/sleep/dailySleep/{id}.
        Garmin recalculates the night (sleep time and stages) for the new
        window, and the record's ``id`` becomes the new start timestamp.
        Returns the sleep record read back after the write. Raises
        ``ValueError`` when the day has no sleep record; use
        :meth:`create_sleep_window` for that.
        """
        cdate, start, end = self._sleep_window_utc(cdate, sleep_start, sleep_end)

        url = f"{self.garmin_connect_sleep_service_url}/sleep/dailySleep"
        params = {"date": cdate}
        current = self.connectapi(url, params=params)
        if not isinstance(current, dict) or not current.get("id"):
            raise ValueError(
                f"no sleep record found for {cdate}; use create_sleep_window()"
            )
        sleep_id = _coerce_positive_id(current["id"], "sleep id")

        tz = self._profile_tzinfo()

        def local_ms(dt: datetime) -> int:
            wall = dt.astimezone(tz).replace(tzinfo=None)
            return (wall - _EPOCH_NAIVE) // timedelta(milliseconds=1)

        payload = {
            **current,
            "sleepStartTimestampGMT": _epoch_ms(start),
            "sleepEndTimestampGMT": _epoch_ms(end),
            "sleepStartTimestampLocal": local_ms(start),
            "sleepEndTimestampLocal": local_ms(end),
        }
        logger.debug("Updating sleep window for %s", cdate)
        self.client.put("connectapi", f"{url}/{sleep_id}", json=payload)
        return self.connectapi(url, params=params)

    def create_sleep_window(
        self, cdate: str, sleep_start: datetime, sleep_end: datetime
    ) -> dict[str, Any]:
        """Add a night of sleep to a day that has none.

        The web app's "Add sleep": POST /sleep-service/sleep/dailySleep with
        ``calendarDate``, ``sleepStartTimestampGMT``/``sleepEndTimestampGMT``
        (epoch ms), ``sleepTimeSeconds``, ``napTimeSeconds`` 0,
        ``sleepWindowConfirmed``, ``userProfilePK`` and
        ``sleepWindowConfirmationType`` ``"manually_confirmed"``. Arguments
        are checked as in :meth:`set_sleep_window`: ``cdate`` is the day you
        woke up, and the times are timezone-aware datetimes less than 24
        hours apart. Garmin works out the local times from your profile's
        timezone.

        Garmin would silently replace a night that is already there, which
        could be one recorded by a watch, so the day is read first and a
        ``ValueError`` is raised if it has sleep; change that night with
        :meth:`set_sleep_window` instead. The check is a read before the
        write, and Garmin's POST takes no precondition, so a night that a
        watch syncs between the two is still replaced. A night cannot be
        deleted: Garmin answers 405 and the web app has no delete. Returns the sleep record
        read back after the write; its ``id`` is the start timestamp.
        """
        cdate, start, end = self._sleep_window_utc(cdate, sleep_start, sleep_end)

        url = f"{self.garmin_connect_sleep_service_url}/sleep/dailySleep"
        params = {"date": cdate}
        current = self.connectapi(url, params=params)
        if not isinstance(current, dict):
            # Without a readable record the day may still have a night that
            # the POST would replace, so do not send it.
            raise GarminConnectConnectionError(
                f"Unexpected answer reading the sleep of {cdate}; nothing was sent"
            )
        if current.get("id"):
            raise ValueError(
                f"{cdate} already has sleep; use set_sleep_window() to change it"
            )
        payload = {
            "calendarDate": cdate,
            "sleepStartTimestampGMT": _epoch_ms(start),
            "sleepEndTimestampGMT": _epoch_ms(end),
            "sleepTimeSeconds": int((end - start).total_seconds()),
            "napTimeSeconds": 0,
            "sleepWindowConfirmed": True,
            "userProfilePK": self._require_profile_id(),
            "sleepWindowConfirmationType": "manually_confirmed",
        }
        logger.debug("Creating sleep window for %s", cdate)
        self.client.post("connectapi", url, json=payload)
        return self.connectapi(url, params=params)

    def set_sleep_note(self, cdate: str, note: str) -> Any:
        """Set the note on a day's sleep.

        PUT /sleep-service/sleep/dailySleep/{date}/note ``{"userNote"}``;
        Garmin echoes the body. An empty string sets an empty note. Read the
        note back with ``get_sleep_data(cdate)["dailySleepDTO"]["userNote"]``.
        A note on a day without sleep was not tried.
        """
        cdate = _validate_date_format(cdate, "cdate")
        if not isinstance(note, str):
            raise ValueError("note must be a string")
        url = f"{self.garmin_connect_sleep_service_url}/sleep/dailySleep/{cdate}/note"
        logger.debug("Setting sleep note for %s", cdate)
        return self._json_or_none(
            self.client.put("connectapi", url, json={"userNote": note})
        )

    def delete_sleep_note(self, cdate: str) -> Any:
        """Remove the note from a day's sleep.

        DELETE /sleep-service/sleep/dailySleep/{date}/note; Garmin answers 204
        and ``get_sleep_data(cdate)["dailySleepDTO"]["userNote"]`` reads back
        null. Only the note is removed: a sleep entry itself cannot be deleted.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_sleep_service_url}/sleep/dailySleep/{cdate}/note"
        logger.debug("Deleting sleep note for %s", cdate)
        return self._json_or_none(self.client.delete("connectapi", url))

    def get_naps(
        self, cdate: str | None = None, include_overlaps: bool = True
    ) -> list[dict[str, Any]]:
        """Return naps recorded on a day.

        GET /sleep-service/sleep/naps/{date}?includeOverlaps=.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_sleep_service_url}/sleep/naps/{cdate}"
        params = {"includeOverlaps": str(bool(include_overlaps)).lower()}
        logger.debug("Requesting naps")
        return self.connectapi(url, params=params)

    def _nap_payload(self, nap_start: datetime, nap_end: datetime) -> dict[str, Any]:
        """Validate a nap and return the body the web app sends for it."""
        start, end = _require_window(nap_start, nap_end, "nap_start", "nap_end")
        _require_whole_seconds(start, "nap_start")
        _require_whole_seconds(end, "nap_end")
        if not _MIN_NAP <= end - start <= _MAX_NAP:
            raise ValueError("a nap must last from 5 minutes to 3 hours")
        tz = self._profile_tzinfo()

        def offset_minutes(dt: datetime) -> int:
            offset = dt.astimezone(tz).utcoffset() or timedelta(0)
            return int(offset.total_seconds() // 60)

        return {
            # Garmin files a nap under its day in the profile's timezone.
            "calendarDate": end.astimezone(tz).date().isoformat(),
            "userProfilePK": self._require_profile_id(),
            "napTimeSec": int((end - start).total_seconds()),
            "napStartTimestampGMT": start.strftime(_NAP_TIMESTAMP_FORMAT) + ".0",
            "napEndTimestampGMT": end.strftime(_NAP_TIMESTAMP_FORMAT) + ".0",
            # Minutes from GMT to the profile's local time, as the web app
            # sends them (it shows a nap at GMT + offset * 60 000 ms).
            "napStartTimeOffset": offset_minutes(start),
            "napEndTimeOffset": offset_minutes(end),
            "napSource": 2,  # entered by hand, as the web app sends
        }

    def add_nap(self, nap_start: datetime, nap_end: datetime) -> dict[str, Any]:
        """Add a nap.

        POST /sleep-service/sleep/nap, the web app's "Add nap".
        ``nap_start`` and ``nap_end`` are timezone-aware datetimes in whole
        seconds, 5 minutes to 3 hours apart. Garmin only takes a nap that ends today in your
        profile's timezone and refuses one that overlaps another nap (400).
        Returns the nap Garmin saved; :meth:`get_naps` lists it.
        """
        payload = self._nap_payload(nap_start, nap_end)
        url = f"{self.garmin_connect_sleep_service_url}/sleep/nap"
        logger.debug("Adding nap for %s", payload["calendarDate"])
        return self._json_or_none(self.client.post("connectapi", url, json=payload))

    def _find_nap(self, cdate: str, nap_start: datetime | str) -> dict[str, Any]:
        """Return the nap on ``cdate`` that starts at ``nap_start``."""
        start_ms = _nap_ms(nap_start, "nap_start")
        for nap in self.get_naps(cdate) or []:
            stamp = nap.get("napStartTimestampGMT") if isinstance(nap, dict) else None
            if stamp and _nap_ms(stamp, "napStartTimestampGMT") == start_ms:
                return dict(nap)
        raise ValueError(f"no nap on {cdate} starts at {nap_start}")

    def set_nap_window(
        self,
        cdate: str,
        current_start: datetime | str,
        nap_start: datetime,
        nap_end: datetime,
    ) -> Any:
        """Move a nap to new start and end times.

        ``current_start`` picks the nap on ``cdate``: a timezone-aware
        datetime or the ``napStartTimestampGMT`` string from
        :meth:`get_naps`. The nap is read with :meth:`get_naps` for its end
        time and device, then PUT
        /sleep-service/sleep/nap/{date}/{oldStartMs}/{oldEndMs} sends the
        body of :meth:`add_nap` with the new times, as the web app's
        "Edit nap" does. The new times follow the rules of :meth:`add_nap`.
        Garmin answers 204, so this returns None; read the nap back with
        :meth:`get_naps`. Raises ``ValueError`` when no nap on ``cdate``
        starts at ``current_start``.
        """
        cdate = _validate_date_format(cdate, "cdate")
        current = self._find_nap(cdate, current_start)
        old_start = _nap_ms(current["napStartTimestampGMT"], "napStartTimestampGMT")
        if not current.get("napEndTimestampGMT"):
            raise ValueError(f"the nap on {cdate} has no end time in Garmin's answer")
        old_end = _nap_ms(current["napEndTimestampGMT"], "napEndTimestampGMT")
        payload = self._nap_payload(nap_start, nap_end)
        if current.get("deviceId") is not None:
            payload["deviceId"] = current["deviceId"]
        url = (
            f"{self.garmin_connect_sleep_service_url}/sleep/nap/"
            f"{cdate}/{old_start}/{old_end}"
        )
        logger.debug("Updating nap on %s", cdate)
        return self._json_or_none(self.client.put("connectapi", url, json=payload))

    def delete_nap(self, cdate: str, nap_start: datetime | str) -> Any:
        """Delete a nap.

        DELETE /sleep-service/sleep/nap/{date}/{napStartMs}, as the web app
        does. ``nap_start`` is a timezone-aware datetime or the
        ``napStartTimestampGMT`` string from :meth:`get_naps`. Garmin answers
        204, so this returns None.
        """
        cdate = _validate_date_format(cdate, "cdate")
        start_ms = _nap_ms(nap_start, "nap_start")
        url = f"{self.garmin_connect_sleep_service_url}/sleep/nap/{cdate}/{start_ms}"
        logger.debug("Deleting nap on %s", cdate)
        return self._json_or_none(self.client.delete("connectapi", url))

    def get_sleep_stats_weekly(
        self, end: str | None = None, weeks: int = 52
    ) -> dict[str, Any]:
        """Return weekly sleep statistics (``overallStats`` + per-week values).

        GET /sleep-service/stats/sleep/weekly/{end}/{weeks}.
        """
        end = self._date_or_today(end, "end")
        weeks = _validate_positive_integer(weeks, "weeks")
        url = (
            f"{self.garmin_connect_sleep_service_url}/stats/sleep/weekly/{end}/{weeks}"
        )
        logger.debug("Requesting weekly sleep stats")
        return self.connectapi(url)

    def get_sleep_stats_overall(self, start: str, end: str) -> dict[str, Any]:
        """Return overall sleep statistics (averages) for a date range.

        GET /sleep-service/stats/sleep/overall/{start}/{end}.
        """
        start, end = _validate_date_range(start, end)
        url = (
            f"{self.garmin_connect_sleep_service_url}/stats/sleep/overall/{start}/{end}"
        )
        logger.debug("Requesting overall sleep stats")
        return self.connectapi(url)

    def get_sleep_scores_daily(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return the sleep score of each day from ``start`` to ``end``.

        GET /sleep-service/stats/daily/sleep/score/{start}/{end}. Garmin
        refuses dates more than 85 days apart, so a longer range is read in
        84-day pieces and joined. Days without a scored night are left out,
        so the list is empty for a range with no sleep from a watch.
        """
        start, end = _validate_date_range(start, end)
        first = datetime.strptime(start, DATE_FORMAT_STR).date()
        last = datetime.strptime(end, DATE_FORMAT_STR).date()
        results: list[dict[str, Any]] = []
        while first <= last:
            chunk_end = min(first + timedelta(days=_SLEEP_SCORE_CHUNK_DAYS), last)
            url = (
                f"{self.garmin_connect_sleep_service_url}/stats/daily/sleep/score/"
                f"{first.isoformat()}/{chunk_end.isoformat()}"
            )
            logger.debug("Requesting daily sleep scores")
            results.extend(self.connectapi(url) or [])
            first = chunk_end + timedelta(days=1)
        return results

    def get_sleep_scores_weekly(
        self, end: str | None = None, weeks: int = 52
    ) -> list[dict[str, Any]]:
        """Return the average sleep score of each of ``weeks`` weeks up to ``end``.

        GET /sleep-service/stats/weekly/sleep/score/{end}/{weeks}. ``end``
        defaults to today; ``weeks`` is 1 to 52, the most Garmin accepts.
        Weeks without a scored night are left out.
        """
        end = self._date_or_today(end, "end")
        weeks = _validate_positive_integer(weeks, "weeks")
        if weeks > _MAX_SLEEP_SCORE_WEEKS:
            raise ValueError(f"weeks must be at most {_MAX_SLEEP_SCORE_WEEKS}")
        url = (
            f"{self.garmin_connect_sleep_service_url}/stats/weekly/sleep/score/"
            f"{end}/{weeks}"
        )
        logger.debug("Requesting weekly sleep scores")
        return self.connectapi(url)

    def get_health_snapshots(self, cdate: str | None = None) -> list[dict[str, Any]]:
        """Return Health Snapshot sessions recorded on a day.

        GET /wellnessactivity-service/activity/summary/{date}.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_health_snapshot_url}/summary/{cdate}"
        logger.debug("Requesting health snapshots")
        return self.connectapi(url)

    def get_health_snapshots_range(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return Health Snapshot sessions recorded in a date range.

        GET /wellnessactivity-service/activity/summary/range/{start}/{end}.
        Each entry carries ``activityUuid.uuid`` for
        ``get_health_snapshot`` / ``download_health_snapshot_session``.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_health_snapshot_url}/summary/range/{start}/{end}"
        logger.debug("Requesting health snapshots range")
        return self.connectapi(url)

    def get_health_snapshot(self, cdate: str, snapshot_uuid: str) -> dict[str, Any]:
        """Return one Health Snapshot session summary.

        GET /wellnessactivity-service/activity/summary/{date}/{uuid}.
        """
        cdate = _validate_date_format(cdate, "cdate")
        snapshot_uuid = _validate_uuid(snapshot_uuid, "snapshot_uuid")
        url = (
            f"{self.garmin_connect_health_snapshot_url}/summary/{cdate}/{snapshot_uuid}"
        )
        logger.debug("Requesting health snapshot %s", snapshot_uuid)
        return self.connectapi(url)

    def get_health_snapshot_epochs(self, snapshot_uuid: str) -> Any:
        """Return the per-epoch samples (HR, HRV, SpO2, ...) of a Health Snapshot.

        GET /wellnessactivity-service/activity/epoch/{uuid}.
        """
        snapshot_uuid = _validate_uuid(snapshot_uuid, "snapshot_uuid")
        url = f"{self.garmin_connect_health_snapshot_url}/epoch/{snapshot_uuid}"
        logger.debug("Requesting health snapshot epochs %s", snapshot_uuid)
        return self.connectapi(url)

    def download_health_snapshot_session(self, cdate: str, snapshot_uuid: str) -> bytes:
        """Download one Health Snapshot session as a FIT file.

        GET /download-service/files/wellness/activity/{date}/{uuid}
        (``download_health_snapshot`` downloads the whole day).
        """
        cdate = _validate_date_format(cdate, "cdate")
        snapshot_uuid = _validate_uuid(snapshot_uuid, "snapshot_uuid")
        url = f"{self.garmin_connect_health_snapshot_download}/activity/{cdate}/{snapshot_uuid}"
        logger.debug("Downloading health snapshot session %s", snapshot_uuid)
        return self.download(url)

    def get_nutrition_status(self) -> dict[str, Any]:
        """Return whether nutrition tracking (or MyFitnessPal) is in use.

        GET /nutrition-service/user/nutritionCurrentStatus.
        """
        url = f"{self.garmin_connect_nutrition_url}/user/nutritionCurrentStatus"
        logger.debug("Requesting nutrition status")
        return self.connectapi(url)

    def get_calorie_summary(
        self, start: str, end: str, current_date: str | None = None
    ) -> dict[str, Any]:
        """Return daily nutrition totals per meal with goals for a date range.

        GET /nutrition-service/calorie/summary/daily?startDate&endDate
        &currentDate&isDataForReport=true.
        """
        start, end = _validate_date_range(start, end)
        current_date = self._date_or_today(current_date, "current_date")
        url = f"{self.garmin_connect_nutrition_url}/calorie/summary/daily"
        params = {
            "startDate": start,
            "endDate": end,
            "currentDate": current_date,
            "isDataForReport": "true",
        }
        logger.debug("Requesting calorie summary")
        return self.connectapi(url, params=params)

    def get_ecg_daily(self, start: str, end: str) -> dict[str, Any]:
        """Return ECG recordings per day for a date range.

        GET https://ghs.<domain>/ghs/ecg/v1/ecg/daily?firstDay&lastDay. The
        web app only calls this when the account has the ECG feature; others
        get a 404. Not verified against a live account with ECG data.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_ecg_url}/daily"
        logger.debug("Requesting ECG daily")
        return self.connectapi(url, params={"firstDay": start, "lastDay": end})

    def get_ecg_list(
        self,
        start: str = "2021-01-01",
        end: str | None = None,
        page_size: int = 20,
        page: str | None = None,
    ) -> dict[str, Any]:
        """Return a page of ECG recordings.

        GET https://ghs.<domain>/ghs/ecg/v1/ecg/list?firstDay&lastDay&pageSize
        [&page=<token>]. Not verified against a live account with ECG data.
        """
        end = self._date_or_today(end, "end")
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_ecg_url}/list"
        params: dict[str, Any] = {
            "firstDay": start,
            "lastDay": end,
            "pageSize": _validate_positive_integer(page_size, "page_size"),
        }
        if page:
            params["page"] = page
        logger.debug("Requesting ECG list")
        return self.connectapi(url, params=params)

    def get_ecg(self, ecg_id: str) -> dict[str, Any]:
        """Return one ECG recording with its waveform.

        GET https://ghs.<domain>/ghs/ecg/v1/ecg/{ecgId}. Not verified against
        a live account with ECG data.
        """
        if not isinstance(ecg_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", ecg_id):
            raise ValueError("ecg_id must be an alphanumeric identifier")
        url = f"{self.garmin_connect_ecg_url}/{ecg_id}"
        logger.debug("Requesting ECG %s", ecg_id)
        return self.connectapi(url)

    def get_jetlag_status(self, cdate: str | None = None) -> dict[str, Any]:
        """Return the Jet Lag Adviser guidance for a day (empty dict without a trip).

        GET /jetlag-service/jetlag/status/daily/{date}.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_jetlag_url}/status/daily/{cdate}"
        logger.debug("Requesting jet lag status")
        return self.connectapi(url)

    def get_nutrition_daily_food_log(
        self,
        cdate: str,
        include_goals: bool = True,
        include_nutrition: bool = True,
        meal_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Return food log summary for 'cdate' format 'YYYY-MM-DD'.

        ``includeGoals`` and ``includeNutrition`` are sent like the web app
        does (both ``true`` by default) so goals and nutrition totals are part
        of the response; ``meal_id`` limits the log to one meal.
        """
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_nutrition_daily_food_logs}/{cdate}"
        params: dict[str, str] = {
            "includeGoals": str(bool(include_goals)).lower(),
            "includeNutrition": str(bool(include_nutrition)).lower(),
        }
        if meal_id is not None:
            params["mealId"] = str(_coerce_positive_id(meal_id, "meal_id"))
        logger.debug("Requesting nutrition food log data for date %s", cdate)
        return self.connectapi(url, params=params)

    def get_nutrition_daily_meals(self, cdate: str) -> dict[str, Any]:
        """Return meals summary for 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_nutrition_daily_meals}/{cdate}"
        logger.debug("Requesting nutrition meals data for date %s", cdate)
        return self.connectapi(url)

    def get_nutrition_daily_settings(self, cdate: str) -> dict[str, Any]:
        """Return nutrition settings for 'cdate' format 'YYYY-MM-DD'."""
        cdate = _validate_date_format(cdate, "cdate")
        url = f"{self.garmin_connect_nutrition_daily_settings}/{cdate}"
        logger.debug("Requesting nutrition settings data for date %s", cdate)
        return self.connectapi(url)
