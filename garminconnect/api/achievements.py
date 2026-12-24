"""Personal records, badges, challenges and goals."""

from datetime import UTC, date, datetime
from typing import Any

from ..exceptions import GarminConnectConnectionError
from ._common import (
    GOAL_NAME_MAX_LENGTH,
    GOAL_TARGET_FIELDS,
    MAX_PAGINATED_REQUESTS,
    VALID_GOAL_PERIODS,
    VALID_USER_GOAL_PERIODS,
    _coerce_positive_id,
    _validate_date_format,
    _validate_date_range,
    _validate_non_negative_integer,
    _validate_positive_integer,
    _validate_positive_number,
    _validate_sport_key,
    _validate_uuid,
    logger,
)
from .base import GarminBase


def _utc_today() -> date:
    """Return today's date in UTC."""
    return datetime.now(UTC).date()


# Sports whose records the web app lets you add by hand; step and pushes
# records come from daily totals.
MANUAL_PERSONAL_RECORD_SPORTS = frozenset(
    {"RUNNING", "CYCLING", "SWIMMING", "TRAINING", "WHEELCHAIR_PUSH_RUN"}
)


class AchievementsMixin(GarminBase):
    """Personal records, badges, challenges and goals."""

    def get_personal_record(
        self, include_history: bool | None = None, months: int | None = None
    ) -> dict[str, Any]:
        """Return personal records for current user.

        Returns raw personal record entries from Garmin Connect, one per
        record. ``typeId`` says what the record is, and so the unit of
        ``value``:

          - 1 to 6: fastest 1 km, 1 mile, 5 km, 10 km, half marathon and
            marathon run (seconds)
          - 7: longest run (meters; duration requires calling
            activity-service/activity/{activityId})
          - 8: longest ride (meters)
          - 9: most ascent on a ride (meters)
          - 10: best 20-minute average power on a ride (watts)
          - 11: fastest 40 km ride (seconds)
          - 12 to 14: most steps in a day, week and month
          - 15 and 16: longest and current step goal streak (days)
          - 17: longest pool swim (meters)
          - 18 to 26: fastest pool swims, 100 m to 1650 yd (seconds)
          - 28 to 32 and 45 to 51: heaviest strength lifts (grams)

        Wheelchair records have ids of their own.
        :meth:`get_personal_record_types` lists every type with its key and
        sport. Step records have no activity; ``prStartTimeGmt`` has their
        date.

        Args:
            include_history: When set, sent as ``includeHistory`` (the web app
                sends ``true`` to get previous record holders as well).
            months: When set, limits the records to the last ``months`` months.

        """
        url = (
            f"{self.garmin_connect_personal_record_url}/{self._require_display_name()}"
        )
        params: dict[str, str] = {}
        if include_history is not None:
            params["includeHistory"] = str(bool(include_history)).lower()
        if months is not None:
            params["months"] = str(_validate_positive_integer(months, "months"))
        logger.debug("Requesting personal records for user")

        return self.connectapi(url, params=params or None)

    def get_earned_badges(self) -> list[dict[str, Any]]:
        """Return all earned badges for the current user."""
        url = self.garmin_connect_earned_badges_url
        logger.debug("Requesting earned badges for user")

        return self.connectapi(url)

    def get_available_badges(self) -> list[dict[str, Any]]:
        """Return available (not yet earned) badges for the current user."""
        url = self.garmin_connect_available_badges_url
        logger.debug("Requesting available badges for user")

        return self.connectapi(url, params={"showExclusiveBadge": "true"})

    def get_in_progress_badges(self) -> list[dict[str, Any]]:
        """Return all badges currently in progress for the current user."""
        logger.debug("Requesting in progress badges for user")

        earned_badges = self.get_earned_badges()
        available_badges = self.get_available_badges()

        # Filter out badges that are not in progress
        def is_badge_in_progress(badge: dict) -> bool:
            """Return True if the badge is in progress."""
            progress = badge.get("badgeProgressValue")
            if not progress:
                return False
            if progress == 0:
                return False
            target = badge.get("badgeTargetValue")
            if progress == target:
                if badge.get("badgeLimitCount") is None:
                    return False
                return badge.get("badgeEarnedNumber", 0) < badge["badgeLimitCount"]
            return True

        earned_in_progress_badges = list(filter(is_badge_in_progress, earned_badges))
        available_in_progress_badges = list(
            filter(is_badge_in_progress, available_badges)
        )

        combined = {b["badgeId"]: b for b in earned_in_progress_badges}
        combined.update({b["badgeId"]: b for b in available_in_progress_badges})
        return list(combined.values())

    def get_adhoc_challenges(self, start: int, limit: int) -> dict[str, Any]:
        """Return adhoc challenges for the current user."""
        start = _validate_non_negative_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = self.garmin_connect_adhoc_challenges_url
        params = {"start": str(start), "limit": str(limit)}
        logger.debug("Requesting adhoc challenges for user")

        return self.connectapi(url, params=params)

    def get_badge_challenges(self, start: int, limit: int) -> dict[str, Any]:
        """Return badge challenges for the current user."""
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = self.garmin_connect_badge_challenges_url
        params = {"start": str(start), "limit": str(limit)}
        logger.debug("Requesting badge challenges for user")

        return self.connectapi(url, params=params)

    def get_available_badge_challenges(self, start: int, limit: int) -> dict[str, Any]:
        """Return available badge challenges."""
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = self.garmin_connect_available_badge_challenges_url
        params = {"start": str(start), "limit": str(limit)}
        logger.debug("Requesting available badge challenges")

        return self.connectapi(url, params=params)

    def get_non_completed_badge_challenges(
        self, start: int, limit: int
    ) -> dict[str, Any]:
        """Return badge challenges that are not completed yet."""
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = self.garmin_connect_non_completed_badge_challenges_url
        params = {"start": str(start), "limit": str(limit)}
        logger.debug("Requesting badge challenges for user")

        return self.connectapi(url, params=params)

    def get_inprogress_virtual_challenges(
        self, start: int, limit: int
    ) -> dict[str, Any]:
        """Return in-progress virtual challenges for current user."""
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = self.garmin_connect_inprogress_virtual_challenges_url
        params = {"start": str(start), "limit": str(limit)}
        logger.debug("Requesting in-progress virtual challenges for user")

        return self.connectapi(url, params=params)

    def get_goals(
        self, status: str = "active", start: int = 1, limit: int = 30
    ) -> list[dict[str, Any]]:
        """Return goals by status (active, future or past).
        :param status: Status of goals (valid options are "active", "future", or "past")
        :type status: str
        :param start: 1-based index of the first goal to retrieve
        :type start: int
        :param limit: Pagination limit when retrieving goals
        :type limit: int
        :return: list of goals in JSON format.
        """
        goals = []
        url = self.garmin_connect_goals_url
        valid_statuses = {"active", "future", "past"}
        if status not in valid_statuses:
            raise ValueError(f"status must be one of {valid_statuses}")
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        params = {
            "status": status,
            "start": str(start),
            "limit": str(limit),
            "sortOrder": "asc",
        }
        # goal-service silently returns [] for newer goal types (custom
        # accumulation goals with a date range, created via the current
        # Connect UI) unless this fetch-metadata header is present - #431.
        # Browsers always send it on a same-origin XHR; this client doesn't
        # send any Sec-Fetch-* headers otherwise, so it has to be explicit.
        headers = {"Sec-Fetch-Site": "same-origin"}

        logger.debug("Requesting %s goals", status)
        for _ in range(MAX_PAGINATED_REQUESTS):
            params["start"] = str(start)
            logger.debug(
                "Requesting %s goals %d to %d", status, start, start + limit - 1
            )
            goals_json = self.connectapi(url, params=params, headers=headers)
            if goals_json:
                goals.extend(goals_json)
                start = start + limit
            else:
                break
        else:
            # A server that never returns an empty page would otherwise loop
            # the client forever (DoS); fail loudly instead of truncating.
            raise GarminConnectConnectionError(
                f"Pagination exceeded {MAX_PAGINATED_REQUESTS} requests; aborting"
            )

        return goals

    def get_personal_record_candidates(self) -> list[dict[str, Any]]:
        """Return personal-record candidates awaiting confirmation.

        GET /personalrecord-service/personalrecordcandidate/{displayName}.
        """
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecordcandidate/"
            f"{self._require_display_name()}"
        )
        logger.debug("Requesting personal record candidates")
        return self.connectapi(url)

    def get_personal_record_types(self) -> list[dict[str, Any]]:
        """Return the personal-record type definitions (id, key, sport, bounds).

        GET /personalrecord-service/personalrecordtype/prtypes/{displayName}.
        """
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecordtype/prtypes/"
            f"{self._require_display_name()}"
        )
        logger.debug("Requesting personal record types")
        return self.connectapi(url)

    def get_personal_records_for_activity(
        self, activity_id: int | str
    ) -> list[dict[str, Any]]:
        """Return personal records set by one activity.

        GET /personalrecord-service/personalrecord/prByActivityId/{activityId}.
        """
        activity_id = str(_coerce_positive_id(activity_id, "activity_id"))
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecord/"
            f"prByActivityId/{activity_id}"
        )
        logger.debug("Requesting personal records for activity %s", activity_id)
        return self.connectapi(url)

    def get_personal_record_candidates_for_activity(
        self, activity_id: int | str
    ) -> list[dict[str, Any]]:
        """Return the personal-record candidates one activity set.

        GET /personalrecord-service/personalrecordcandidate/activity/{activityId}.
        A candidate is a record Garmin found but that waits for you to accept
        or discard it (see :meth:`accept_personal_record_candidate`).
        """
        activity_id = str(_coerce_positive_id(activity_id, "activity_id"))
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecordcandidate/"
            f"activity/{activity_id}"
        )
        logger.debug(
            "Requesting personal record candidates for activity %s", activity_id
        )
        return self.connectapi(url)

    def add_personal_record(
        self, type_id: int | str, value: int | float, record_date: str
    ) -> dict[str, Any]:
        """Add a personal record by hand and return it.

        POST /personalrecord-service/personalrecord with
        ``{"value", "typeId", "prStartTimeGmt"}``, as the web app's "Add
        manual record" dialog sends it. ``prStartTimeGmt`` is midnight UTC of
        ``record_date`` in milliseconds. The record has no activity
        (``activityId`` 0).

        Args:
            type_id: A personal-record type ``id`` from
                :meth:`get_personal_record_types`. Only running, cycling,
                swimming, strength (``TRAINING``) and wheelchair run types can
                be added by hand, as in the web app; step and pushes records
                come from your daily totals.
            value: In Garmin's units: seconds for a time (5 km, 40 km ride,
                pool swims), meters for a distance or the most ascent, watts
                for the best power, and grams for a strength weight.
            record_date: The day of the record, ``YYYY-MM-DD``, not after
                today in UTC (the web app's limit, since it sends the day as
                midnight UTC).

        Raises:
            ValueError: An unknown type id, a type that can't be added by
                hand, a value that isn't a positive number, or a date that
                is invalid, before 1970 or in the future. Nothing is sent.

        """
        type_id = _coerce_positive_id(type_id, "type_id")
        value = _validate_positive_number(value, "value")
        record_date = _validate_date_format(record_date, "record_date")
        day = date.fromisoformat(record_date)
        # The web app allows 1970-01-01 up to today in UTC, the day it sends.
        if day < date(1970, 1, 1) or day > _utc_today():
            raise ValueError(
                "record_date must be between 1970-01-01 and today (UTC), "
                f"got: {record_date}"
            )
        record_type = self._personal_record_type(type_id)
        if record_type.get("sport") not in MANUAL_PERSONAL_RECORD_SPORTS:
            raise ValueError(
                f"personal record type {type_id} ({record_type.get('sport')}) "
                "can't be added by hand"
            )
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        payload = {
            "value": value,
            "typeId": type_id,
            "prStartTimeGmt": int(start.timestamp() * 1000),
        }
        url = f"{self.garmin_connect_personal_record_service_url}/personalrecord"
        logger.debug("Adding a personal record of type %s", type_id)
        return self.client.post("connectapi", url, json=payload, api=True)

    def accept_personal_record_candidate(
        self, candidate_id: int | str
    ) -> dict[str, Any]:
        """Accept a personal-record candidate and return the new record.

        PUT /personalrecord-service/personalrecord/ with the candidate as
        :meth:`get_personal_record_candidates` returns it and ``id`` set to
        null, which is what the web app's "Accept" sends. Garmin then lists
        it as an accepted record and no longer as a candidate.

        Raises:
            ValueError: ``candidate_id`` is not one of the account's
                candidates. Nothing is sent.

        """
        candidate_id = _coerce_positive_id(candidate_id, "candidate_id")
        candidate = self._personal_record_candidate(candidate_id)
        url = f"{self.garmin_connect_personal_record_service_url}/personalrecord/"
        logger.debug("Accepting personal record candidate %s", candidate_id)
        return self.client.put(
            "connectapi", url, json={**candidate, "id": None}, api=True
        )

    def delete_personal_record_candidate(self, candidate_id: int | str) -> Any:
        """Discard a personal-record candidate.

        DELETE /personalrecord-service/personalrecordcandidate/v2/{candidateId},
        what the web app's "Discard" sends. A discarded candidate is gone; it
        can't be accepted afterwards.

        Raises:
            ValueError: ``candidate_id`` is not one of the account's
                candidates. Nothing is deleted.

        """
        candidate_id = _coerce_positive_id(candidate_id, "candidate_id")
        self._personal_record_candidate(candidate_id)
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecordcandidate/"
            f"v2/{candidate_id}"
        )
        logger.debug("Discarding personal record candidate %s", candidate_id)
        return self._json_or_none(self.client.delete("connectapi", url))

    def delete_personal_record(self, record_id: int | str) -> Any:
        """Delete a personal record.

        DELETE /personalrecord-service/personalrecord/v2/{personalRecordId},
        what the web app's "Remove" sends. ``record_id`` is a record's ``id``
        from ``get_personal_record(include_history=True)``, current or
        earlier. A record accepted from a candidate does not come back as a
        candidate after it is deleted.

        Raises:
            ValueError: ``record_id`` is not one of the account's records.
                Nothing is deleted.

        """
        record_id = _coerce_positive_id(record_id, "record_id")
        records: Any = self.get_personal_record(include_history=True) or []
        if not any(isinstance(r, dict) and r.get("id") == record_id for r in records):
            raise ValueError(f"personal record {record_id} not found")
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecord/"
            f"v2/{record_id}"
        )
        logger.debug("Deleting personal record %s", record_id)
        return self._json_or_none(self.client.delete("connectapi", url))

    def set_personal_record_type_visible(
        self, type_id: int | str, visible: bool
    ) -> dict[str, Any]:
        """Show or hide a personal-record type and return it.

        PUT /personalrecord-service/personalrecordtype/{typeId} with the type
        as :meth:`get_personal_record_types` returns it and ``visible``
        changed, which is what the web app's "Customize" dialog sends. Hiding
        a type only hides it in the lists; its records are kept.

        Raises:
            ValueError: An unknown type id, or ``visible`` that isn't a bool.
                Nothing is sent.

        """
        type_id = _coerce_positive_id(type_id, "type_id")
        if not isinstance(visible, bool):
            raise ValueError("visible must be a bool")
        record_type = self._personal_record_type(type_id)
        url = (
            f"{self.garmin_connect_personal_record_service_url}/personalrecordtype/"
            f"{type_id}"
        )
        logger.debug("Setting personal record type %s visible=%s", type_id, visible)
        return self.client.put(
            "connectapi", url, json={**record_type, "visible": visible}, api=True
        )

    def _personal_record_type(self, type_id: int) -> dict[str, Any]:
        """Return the personal-record type with this id, or raise ValueError."""
        for record_type in self.get_personal_record_types() or []:
            if isinstance(record_type, dict) and record_type.get("id") == type_id:
                return record_type
        raise ValueError(f"personal record type {type_id} not found")

    def _personal_record_candidate(self, candidate_id: int) -> dict[str, Any]:
        """Return the personal-record candidate with this id, or raise ValueError."""
        for candidate in self.get_personal_record_candidates() or []:
            if isinstance(candidate, dict) and candidate.get("id") == candidate_id:
                return candidate
        raise ValueError(f"personal record candidate {candidate_id} not found")

    def get_steps_goal(self, cdate: str | None = None) -> dict[str, Any]:
        """Return the effective step goal for a day (device vs. user goal).

        GET /wellness-service/wellness/wellness-goals/consolidated/steps/{date}.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_wellness_url}/wellness-goals/consolidated/steps/{cdate}"
        logger.debug("Requesting steps goal")
        return self.connectapi(url)

    def get_pushes_goal(self, cdate: str | None = None) -> dict[str, Any]:
        """Return the effective wheelchair pushes goal for a day (device vs. user goal).

        GET /wellness-service/wellness/wellness-goals/consolidated/pushes/{date},
        the pushes counterpart of :meth:`get_steps_goal` for wheelchair mode.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_wellness_url}/wellness-goals/consolidated/pushes/{cdate}"
        logger.debug("Requesting pushes goal")
        return self.connectapi(url)

    def get_effective_goals(self, cdate: str | None = None) -> list[dict[str, Any]]:
        """Return the daily goals in effect on a day (intensity minutes, floors, hydration, ...).

        GET /goal-service/goal/user/effective/{date}.
        """
        cdate = self._date_or_today(cdate)
        url = f"{self.garmin_connect_goal_service_url}/user/effective/{cdate}"
        logger.debug("Requesting effective goals")
        return self.connectapi(url)

    def get_user_goals(self) -> list[dict[str, Any]]:
        """Return the user's wellness goals (steps, weight, calories, ...).

        GET /goal-service/goal/user.
        """
        url = f"{self.garmin_connect_goal_service_url}/user"
        logger.debug("Requesting user goals")
        return self.connectapi(url)

    def get_weight_goal(self, start: str, end: str) -> dict[str, Any]:
        """Return the weight goal(s) in effect over a date range.

        GET /goal-service/goal/user/effective/weightgoal/{start}/{end}.
        """
        start, end = _validate_date_range(start, end)
        url = f"{self.garmin_connect_goal_service_url}/user/effective/weightgoal/{start}/{end}"
        logger.debug("Requesting weight goal")
        return self.connectapi(url)

    def set_daily_goal(
        self, goal_type: str, value: float, cdate: str | None = None
    ) -> dict[str, Any]:
        """Set a daily wellness goal such as intensity minutes, floors or hydration.

        PUT /goal-service/goal/user/effective/{goal-type}/{date} with
        ``{"goalValue": value, "goalType": GOAL_TYPE}``, as the web app's goal
        editor does. ``goal_type`` is a key from :meth:`get_effective_goals`
        (``INTENSITY_MINUTES``, ``FLOORS_CLIMBED``, ``HYDRATION`` (ml),
        ``WEIGHT_GRAMS``); in the path Garmin uses the lower-case dashed form
        (``floors-climbed``) except for ``WEIGHT_GRAMS``. Verified live for
        ``FLOORS_CLIMBED``. For steps use :meth:`set_steps_goal`.
        """
        goal_type = _validate_sport_key(goal_type, "goal_type")
        value = _validate_positive_number(value, "value")
        cdate = self._date_or_today(cdate)
        slug = _goal_type_slug(goal_type)
        url = f"{self.garmin_connect_goal_service_url}/user/effective/{slug}/{cdate}"
        payload = {"goalValue": value, "goalType": goal_type}
        logger.debug("Setting %s goal to %s", goal_type, value)
        return self.client.put("connectapi", url, json=payload).json()

    def get_effective_goal(
        self, goal_type: str, cdate: str | None = None
    ) -> dict[str, Any]:
        """Return one daily goal in effect on a day, as ``{"goalType", "goalValue"}``.

        GET /goal-service/goal/user/effective/{goal-type}/{date}, the read
        behind :meth:`set_daily_goal`. ``goal_type`` is a key such as
        ``FLOORS_CLIMBED``, ``INTENSITY_MINUTES`` or ``HYDRATION``; the path
        uses the same lower-case dashed form as :meth:`set_daily_goal`.
        """
        goal_type = _validate_sport_key(goal_type, "goal_type")
        cdate = self._date_or_today(cdate)
        slug = _goal_type_slug(goal_type)
        url = f"{self.garmin_connect_goal_service_url}/user/effective/{slug}/{cdate}"
        logger.debug("Requesting effective %s goal", goal_type)
        return self.connectapi(url)

    def get_user_goal(
        self, goal_type: str, tracking_period: str = "DAILY"
    ) -> dict[str, Any]:
        """Return the current user goal of one type, or ``{}`` when there is none.

        GET /goal-service/goal/user/{userGoalType}/{trackingPeriodType}, as
        the web app reads it. ``goal_type`` is a ``userGoalType`` from
        :meth:`get_user_goals` (``STEPS``, ``FLOORS_CLIMBED``,
        ``WEIGHT_GRAMS``, ...); ``tracking_period`` is ``DAILY`` or
        ``SEVEN_DAYS``. The goal carries its ``userGoalPk``, ``goalValue`` and
        ``startDate``.
        """
        goal_type = _validate_sport_key(goal_type, "goal_type")
        tracking_period = _validate_sport_key(tracking_period, "tracking_period")
        if tracking_period not in VALID_USER_GOAL_PERIODS:
            raise ValueError(
                f"tracking_period must be one of {sorted(VALID_USER_GOAL_PERIODS)}"
            )
        url = (
            f"{self.garmin_connect_goal_service_url}/user/{goal_type}/{tracking_period}"
        )
        logger.debug("Requesting %s %s user goal", goal_type, tracking_period)
        return self.connectapi(url)

    def delete_weight_goal(self) -> Any:
        """Delete the current weight goal.

        DELETE /goal-service/goal/user/{userGoalPk}, what the web app's weight
        page sends to remove the goal. The goal is read with
        ``get_user_goal("WEIGHT_GRAMS")`` first; set one with
        ``set_daily_goal("WEIGHT_GRAMS", grams)``.

        Raises:
            ValueError: There is no weight goal. Nothing is deleted.

        """
        goal = self.get_user_goal("WEIGHT_GRAMS")
        goal_pk = goal.get("userGoalPk") if isinstance(goal, dict) else None
        if not goal_pk or goal.get("userGoalType") != "WEIGHT_GRAMS":
            raise ValueError("there is no weight goal to delete")
        goal_pk = _coerce_positive_id(goal_pk, "userGoalPk")
        url = f"{self.garmin_connect_goal_service_url}/user/{goal_pk}"
        logger.debug("Deleting weight goal %s", goal_pk)
        return self._json_or_none(self.client.delete("connectapi", url))

    def create_goal(
        self,
        name: str,
        goal_type: str,
        target: int | float,
        period: str,
        start_date: str | None = None,
        activity_type: str = "all",
    ) -> dict[str, Any]:
        """Create an activity goal, such as "run 50 km in 30 days", and return it.

        POST /goal-service/goal/goal with the body the web app's "Create a New
        Goal" form sends. These are the goals :meth:`get_goals` lists. Like
        the web app, it creates the goal with ``"privacy": "public"``.

        Args:
            name: Up to 49 characters, as in the web app.
            goal_type: ``duration_accumulation`` (``target`` in seconds),
                ``distance_accumulation`` (meters), ``energy_accumulation``
                (kilocalories) or ``count_accumulation`` (number of
                activities, a whole number).
            target: The amount to reach, in the unit of ``goal_type``.
            period: ``seven_days``, ``thirty_days``, ``one_month`` (a calendar
                month, so ``start_date`` must be the 1st) or ``annual``.
            start_date: ``YYYY-MM-DD``; today in the user's timezone when
                omitted. A goal that starts later is listed as a future goal.
            activity_type: ``all`` or an activity ``typeKey`` such as
                ``running`` or ``cycling``.

        Raises:
            ValueError: A field is invalid. Nothing is sent.

        """
        payload = _goal_payload(
            name=name,
            goal_type=goal_type,
            target=target,
            period=period,
            start_date=self._date_or_today(start_date, "start_date"),
            activity_type=activity_type,
        )
        payload["privacy"] = "public"
        url = f"{self.garmin_connect_goal_service_url}/goal"
        logger.debug("Creating a %s goal", payload["type"])
        return self.client.post("connectapi", url, json=payload, api=True)

    def update_goal(
        self,
        goal_id: int | str,
        name: str | None = None,
        goal_type: str | None = None,
        target: int | float | None = None,
        period: str | None = None,
        start_date: str | None = None,
        activity_type: str | None = None,
    ) -> Any:
        """Change an activity goal; only the fields given change.

        PUT /goal-service/goal/goal/{id} with the body the web app's edit form
        sends: the goal as read with :meth:`get_goals` and the given fields
        replaced. Garmin answers 204. Changing ``goal_type`` also needs
        ``target``, because each type keeps its target in its own field. The
        arguments are as in :meth:`create_goal`.

        Raises:
            ValueError: ``goal_id`` is not one of the account's goals, or a
                field is invalid. Nothing is sent.

        """
        goal_id = _coerce_positive_id(goal_id, "goal_id")
        if start_date is not None:
            start_date = self._date_or_today(start_date, "start_date")
        goal = self._find_goal(goal_id)
        stored_type = goal.get("type")
        stored_target = goal.get(GOAL_TARGET_FIELDS.get(str(stored_type), ""))
        if goal_type is not None and target is None:
            requested = (
                goal_type.strip().lower() if isinstance(goal_type, str) else goal_type
            )
            if requested != stored_type:
                raise ValueError("target is required when goal_type changes")
        payload = _goal_payload(
            name=goal.get("name") if name is None else name,
            goal_type=stored_type if goal_type is None else goal_type,
            target=stored_target if target is None else target,
            period=goal.get("period") if period is None else period,
            start_date=goal.get("startDate") if start_date is None else start_date,
            activity_type=(
                goal.get("activityType") if activity_type is None else activity_type
            ),
        )
        payload["id"] = goal_id
        payload["privacy"] = goal.get("privacy") or "public"
        url = f"{self.garmin_connect_goal_service_url}/goal/{goal_id}"
        logger.debug("Updating goal %s", goal_id)
        return self._json_or_none(self.client.put("connectapi", url, json=payload))

    def delete_goal(self, goal_id: int | str) -> Any:
        """Delete an activity goal.

        DELETE /goal-service/goal/goal/{id}, what the web app's delete button
        sends. Garmin answers 204.

        Raises:
            ValueError: ``goal_id`` is not one of the account's active, future
                or past goals. Nothing is deleted.

        """
        goal_id = _coerce_positive_id(goal_id, "goal_id")
        self._find_goal(goal_id)
        url = f"{self.garmin_connect_goal_service_url}/goal/{goal_id}"
        logger.debug("Deleting goal %s", goal_id)
        return self._json_or_none(self.client.delete("connectapi", url))

    def _find_goal(self, goal_id: int) -> dict[str, Any]:
        """Return the activity goal with this id, or raise ValueError."""
        for status in ("active", "future", "past"):
            for goal in self.get_goals(status) or []:
                if isinstance(goal, dict) and goal.get("id") == goal_id:
                    return goal
        raise ValueError(f"goal {goal_id} not found")

    def get_badge_attributes(self) -> dict[str, Any]:
        """Return badge metadata: types, categories, difficulties.

        GET /badge-service/badge/attributes.
        """
        url = f"{self.garmin_connect_badge_url}/attributes"
        logger.debug("Requesting badge attributes")
        return self.connectapi(url)

    def get_badge_detail(self, badge_id: int | str) -> dict[str, Any]:
        """Return the details of one badge.

        GET /badge-service/badge/detail/v3/{badgeId}.
        """
        badge_id = _coerce_positive_id(badge_id, "badge_id")
        url = f"{self.garmin_connect_badge_url}/detail/v3/{badge_id}"
        logger.debug("Requesting badge detail %s", badge_id)
        return self.connectapi(url)

    def get_latest_earned_badges(self, limit: int = 5) -> list[dict[str, Any]]:
        """Return the most recently earned badges.

        GET /badge-service/badge/earned/latest/{displayName}?limit=.
        """
        limit = _validate_positive_integer(limit, "limit")
        url = f"{self.garmin_connect_badge_url}/earned/latest/{self._require_display_name()}"
        logger.debug("Requesting latest earned badges")
        return self.connectapi(url, params={"limit": limit})

    def get_badges_for_activity(self, activity_id: int | str) -> list[dict[str, Any]]:
        """Return badges earned by one activity.

        GET /badge-service/badge/{displayName}/earned/activity/{activityId}.
        """
        activity_id = _coerce_positive_id(activity_id, "activity_id")
        url = (
            f"{self.garmin_connect_badge_url}/{self._require_display_name()}/earned/"
            f"activity/{activity_id}"
        )
        logger.debug("Requesting badges for activity %s", activity_id)
        return self.connectapi(url)

    def get_badges_for_day(self, cdate: str | None = None) -> list[dict[str, Any]]:
        """Return badges earned on a day.

        GET /badge-service/badge/{displayName}/earned/dailysummary/{date}.
        """
        cdate = self._date_or_today(cdate)
        url = (
            f"{self.garmin_connect_badge_url}/{self._require_display_name()}/earned/"
            f"dailysummary/{cdate}"
        )
        logger.debug("Requesting badges for day")
        return self.connectapi(url)

    def get_available_virtual_challenges(
        self, start: int = 1, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Return virtual (expedition) challenges that can be joined.

        GET /badgechallenge-service/virtualChallenge/available?start&limit.
        """
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = f"{self.garmin_connect_badge_challenge_url}/virtualChallenge/available"
        logger.debug("Requesting available virtual challenges")
        return self.connectapi(url, params={"start": start, "limit": limit})

    def get_completed_virtual_challenges(
        self, start: int = 1, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Return completed virtual (expedition) challenges.

        GET /badgechallenge-service/virtualChallenge/completed?desc=true&start&limit.
        """
        start = _validate_positive_integer(start, "start")
        limit = _validate_positive_integer(limit, "limit")
        url = f"{self.garmin_connect_badge_challenge_url}/virtualChallenge/completed"
        params = {"desc": "true", "start": start, "limit": limit}
        logger.debug("Requesting completed virtual challenges")
        return self.connectapi(url, params=params)

    def get_badge_challenge(self, challenge_uuid: str) -> dict[str, Any]:
        """Return one badge challenge.

        GET /badgechallenge-service/badgeChallenge/{uuid}.
        """
        challenge_uuid = _validate_uuid(challenge_uuid, "challenge_uuid")
        url = (
            f"{self.garmin_connect_badge_challenge_url}/badgeChallenge/{challenge_uuid}"
        )
        logger.debug("Requesting badge challenge %s", challenge_uuid)
        return self.connectapi(url)

    def get_active_adhoc_challenges(self) -> list[dict[str, Any]]:
        """Return ad-hoc (friend) challenges that are still running.

        GET /adhocchallenge-service/adHocChallenge/nonCompleted
        (``get_adhoc_challenges`` returns the historical ones).
        """
        url = f"{self.garmin_connect_adhoc_challenge_url}/nonCompleted"
        logger.debug("Requesting active ad-hoc challenges")
        return self.connectapi(url)


def _goal_type_slug(goal_type: str) -> str:
    """Return the path form of a daily goal type (``FLOORS_CLIMBED`` -> ``floors-climbed``).

    ``WEIGHT_GRAMS`` keeps its form; Garmin answers 400 "Invalid UsergoalType"
    to the upper-case form of the others.
    """
    if goal_type == "WEIGHT_GRAMS":
        return goal_type
    return goal_type.lower().replace("_", "-")


def _goal_payload(
    *,
    name: Any,
    goal_type: Any,
    target: Any,
    period: Any,
    start_date: Any,
    activity_type: Any,
) -> dict[str, Any]:
    """Validate an activity goal's fields and build the body the web app sends."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    name = name.strip()
    if len(name) > GOAL_NAME_MAX_LENGTH:
        raise ValueError(f"name must be at most {GOAL_NAME_MAX_LENGTH} characters")
    if (
        not isinstance(goal_type, str)
        or goal_type.strip().lower() not in GOAL_TARGET_FIELDS
    ):
        raise ValueError(f"goal_type must be one of {sorted(GOAL_TARGET_FIELDS)}")
    goal_type = goal_type.strip().lower()
    target = _validate_positive_number(target, "target")
    if goal_type == "count_accumulation":
        if isinstance(target, float) and not target.is_integer():
            raise ValueError("target must be a whole number of activities")
        target = int(target)
    if not isinstance(period, str) or period.strip().lower() not in VALID_GOAL_PERIODS:
        raise ValueError(f"period must be one of {sorted(VALID_GOAL_PERIODS)}")
    period = period.strip().lower()
    if not isinstance(start_date, str) or not start_date:
        raise ValueError("start_date must be a 'YYYY-MM-DD' string")
    if period == "one_month" and not start_date.endswith("-01"):
        raise ValueError("a one_month goal must start on the 1st of a month")
    if not isinstance(activity_type, str):
        raise ValueError("activity_type must be 'all' or an activity typeKey")
    activity_type = activity_type.strip().lower()
    if not activity_type.isascii() or not activity_type.replace("_", "").isalpha():
        raise ValueError("activity_type must be 'all' or an activity typeKey")
    payload: dict[str, Any] = {
        "name": name,
        "activityType": activity_type,
        "period": period,
        "type": goal_type,
        "startDate": start_date,
    }
    for kind, field in GOAL_TARGET_FIELDS.items():
        payload[field] = target if kind == goal_type else None
    return payload
