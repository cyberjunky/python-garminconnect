"""Nutrition: food search and logging, meals, settings and reference data.

The daily food log, meals, settings, status and calorie summary reads that
predate this module live in :mod:`garminconnect.api.health`.
"""

import base64
import math
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from time import monotonic
from typing import Any

from requests.exceptions import InvalidJSONError

from ..exceptions import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectInvalidFileFormatError,
    GarminConnectNotFoundError,
    GarminConnectTooManyRequestsError,
)
from ._common import (
    _coerce_positive_id,
    _validate_choice,
    _validate_date_format,
    _validate_date_range,
    _validate_non_negative_integer,
    _validate_positive_integer,
    logger,
)
from .activities import ACTIVITY_IMAGE_TYPES
from .base import GarminBase

# metadataType values the app sends to /nutrition-service/metadata.
VALID_NUTRITION_METADATA_TYPES = frozenset(
    {
        "ALL_DEFAULTS",
        "DEFAULT_SERVING_UNITS",
        "DEFAULT_COUNTRIES_AND_REGIONS",
        "DEFAULT_MEALS",
    }
)
VALID_NUTRITION_GENDERS = frozenset({"MALE", "FEMALE"})

# Used with fullmatch(), so a trailing newline is not accepted.
_REGION_RE = re.compile(r"[A-Z]{2}")
_LANGUAGE_RE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")
_BARCODE_RE = re.compile(r"[0-9]{6,14}")
_SORT_RE = re.compile(r"[A-Z][A-Z_]*")
_MAX_PAGE = 100

VALID_FOOD_SOURCES = frozenset({"GARMIN", "FATSECRET"})
VALID_WEIGHT_CHANGE_TYPES = frozenset({"LOSS", "MAINTAIN", "GAIN", "NO_GOAL"})
VALID_ACTIVITY_LEVELS = frozenset(
    {
        "SEDENTARY",
        "LIGHTLY_ACTIVE",
        "MODERATELY_ACTIVE",
        "VERY_ACTIVE",
        "EXTREMELY_ACTIVE",
    }
)
# The web app marks what it logs as coming from Garmin Connect Web.
_LOG_SOURCE = "GCW"
# Both are used with fullmatch(); [0-9] keeps out non-ASCII digits.
_FOOD_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_MEAL_TIME_RE = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?")
_MAX_IMAGE_BYTES = 10 * 1024 * 1024
# How each accepted image type starts, so a renamed file is refused.
_IMAGE_SIGNATURES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG"}


# Errors that mean Garmin refused a request rather than lost it.
_REJECTED = (
    GarminConnectAuthenticationError,
    GarminConnectNotFoundError,
    GarminConnectTooManyRequestsError,
)

# How long a locale worked out from the nutrition settings is reused. The
# settings can change without this client knowing (in the app, or through a
# write whose answer was lost), so such a change shows up within this time.
_LOCALE_TTL = 300.0

# Taken to check and replace a client's kept locale in one step.
_LOCALE_LOCK = threading.Lock()
# Taken only to create a client's edit lock and unsettled-write state once.
_EDIT_STATE_LOCK = threading.Lock()


def _query_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _food_id(value: Any, name: str) -> str:
    """Return a food or serving id as the string Garmin expects."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{name} must be a string or integer id")
    text = str(value).strip()
    if not _FOOD_ID_RE.fullmatch(text):
        raise ValueError(f"{name} must be a plain id")
    return text


def _log_timestamp() -> str:
    """Return now in UTC the way the web app writes it: 2026-12-04T22:30:00.123Z."""
    now = datetime.now(UTC)
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _amount(value: Any, name: str, *, allow_zero: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"{name} must be a finite number")
    if value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f"{name} must be {'zero or ' if allow_zero else ''}positive")
    return float(value)


def _merge_value(old: Any, new: Any, name: str) -> Any:
    """Check ``new`` against the stored ``old`` value and return what to send."""
    if isinstance(old, dict):
        if not isinstance(new, dict):
            raise ValueError(f"{name} must be a dict")
        # One level deep: the stored fields not given are kept.
        return _merge_changes(old, new, name)
    if isinstance(old, bool):
        if not isinstance(new, bool):
            raise ValueError(f"{name} must be True or False")
    elif isinstance(old, int | float):
        if new is not None:
            _amount(new, name)
    elif isinstance(old, str):
        if new is not None and not isinstance(new, str):
            raise ValueError(f"{name} must be a string")
    elif old is not None and type(new) is not type(old):
        raise ValueError(f"{name} must be a {type(old).__name__}")
    elif isinstance(new, dict | list):
        raise ValueError(f"{name} must be a plain value")
    return new


def _merge_changes(
    current: dict[str, Any], changes: dict[str, Any], label: str
) -> dict[str, Any]:
    """Return ``current`` with ``changes`` applied.

    A field the stored record has must keep its kind of value (a bool stays a
    bool, a number a finite number, a string a string), and a dict is merged
    one level deep so its other fields are kept. A field the stored record
    lacks (Garmin may leave out empty ones) is sent as given.
    """
    merged = dict(current)
    for key, value in changes.items():
        merged[key] = (
            _merge_value(current[key], value, f"{label}.{key}")
            if key in current
            else value
        )
    return merged


def _log_ids(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("log_ids must be a non-empty list of log ids")
    out = []
    for item in value:
        if not isinstance(item, str) or not _FOOD_ID_RE.fullmatch(item.strip()):
            raise ValueError("each log id must be a non-empty string")
        out.append(item.strip())
    # The same id twice would be copied, moved or deleted twice.
    return list(dict.fromkeys(out))


def _find_logged_items(node: Any, wanted: set[str]) -> dict[str, dict[str, Any]]:
    """Collect the logged items whose ``logId`` is in ``wanted`` from a food log."""
    found: dict[str, dict[str, Any]] = {}
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            log_id = cur.get("logId")
            if isinstance(log_id, str) and log_id in wanted and log_id not in found:
                found[log_id] = cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return found


def _read_image(image_path: str | Path) -> tuple[str, bytes, str]:
    """Read a JPEG or PNG file; return its name, bytes and content type."""
    if not isinstance(image_path, (str, Path)) or not str(image_path):
        raise ValueError("image_path must be a non-empty path")
    p = Path(image_path)
    content_type = ACTIVITY_IMAGE_TYPES.get(p.suffix.lower())
    if content_type is None:
        allowed = ", ".join(sorted(ACTIVITY_IMAGE_TYPES))
        raise GarminConnectInvalidFileFormatError(
            f"Invalid image file type '{p.suffix}'. Allowed: {allowed}"
        )
    if not p.is_file():
        raise FileNotFoundError(f"Image file not found: {image_path}")
    try:
        with p.open("rb") as fh:
            data = fh.read(_MAX_IMAGE_BYTES + 1)
    except OSError as e:
        raise GarminConnectConnectionError(
            f"Failed to read image file {image_path}: {e}"
        ) from e
    if not data:
        raise ValueError(f"image file is empty: {image_path}")
    if len(data) > _MAX_IMAGE_BYTES:
        raise ValueError(f"image is larger than {_MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    if not data.startswith(_IMAGE_SIGNATURES[content_type]):
        kind = content_type.split("/", 1)[1].upper()
        raise GarminConnectInvalidFileFormatError(f"{p.name} is not a {kind} image")
    return p.name, data, content_type


def _page(start: int, limit: int) -> tuple[int, int]:
    start = _validate_non_negative_integer(start, "start")
    limit = _validate_positive_integer(limit, "limit")
    if limit > _MAX_PAGE:
        raise ValueError(f"limit must be at most {_MAX_PAGE}")
    return start, limit


def _check_region(value: Any) -> str:
    if isinstance(value, str):
        value = value.strip().upper()
    if not isinstance(value, str) or not _REGION_RE.fullmatch(value):
        raise ValueError("region_code must be two capital letters, e.g. 'US'")
    return value


def _check_language(value: Any) -> str:
    if not isinstance(value, str) or not _LANGUAGE_RE.fullmatch(value):
        raise ValueError("language_code must look like 'en-US'")
    return value


def _valid_locale(settings: dict[str, Any]) -> dict[str, Any]:
    """Keep the settings' region and language only where they are valid."""
    region = settings.get("regionCode")
    if isinstance(region, str):
        region = region.strip().upper()
    language = settings.get("languageCode")
    return {
        "regionCode": (
            region if isinstance(region, str) and _REGION_RE.fullmatch(region) else None
        ),
        "languageCode": (
            language
            if isinstance(language, str) and _LANGUAGE_RE.fullmatch(language)
            else None
        ),
    }


def _unconfirmed(what: str, where: str, problem: str) -> GarminConnectConnectionError:
    """Say that a write Garmin accepted can't be confirmed.

    The warning is a note as well, so a caller that sorts errors by their text
    (the cause may mention a number such as 401) still shows it.
    """
    err = GarminConnectConnectionError(
        f"Garmin accepted {what}, but {problem}. Check {where} before retrying."
    )
    err.add_note(f"Garmin accepted {what}: check {where} before retrying.")
    return err


def _rejected(e: Exception) -> bool:
    """Whether a write that raised ``e`` surely wasn't applied.

    That is a 4xx answer, or a body that couldn't be turned into JSON, which
    fails before anything is sent.
    """
    status = getattr(getattr(e, "response", None), "status_code", 0)
    return (
        (isinstance(status, int) and 400 <= status < 500)
        or isinstance(e, _REJECTED)
        or _not_sent(e)
    )


def _not_sent(e: BaseException | None) -> bool:
    """Whether ``e`` (or what it wraps) is a body that couldn't become JSON.

    Requests raises ``InvalidJSONError`` for values JSON can't hold (NaN,
    infinity) and ``TypeError`` for types it can't encode, both while it
    builds the request.
    """
    while e is not None:
        if isinstance(e, (InvalidJSONError, TypeError)):
            return True
        e = e.__cause__
    return False


def _note_if_unsure(e: Exception, what: str, where: str) -> None:
    """Say on a failed write that got no definite answer that it may be saved.

    A timeout or a 5xx may still be applied, so a retry could repeat it.
    """
    if not _rejected(e):
        e.add_note(f"Garmin may have applied {what}: check {where} before retrying.")


class NutritionMixin(GarminBase):
    """Nutrition: food search and logging, meals, settings and reference data.

    Logging in again on an instance while another thread makes nutrition
    calls on it isn't supported: a call that started under one account may
    send its request, or a region and language it read, under the other.
    The calls check for a login only around their own reads.
    """

    def _edit_state(self) -> tuple[Any, dict[str, float]]:
        """Return this client's edit lock and its unsettled writes, by kind.

        The lock is taken while a method reads a record and sends it back
        whole, so two such edits on this client can't undo each other. The
        dict holds until when an edit that got no answer may still land (by
        kind: settings, meals, food log, ...); until then another edit of
        that kind is refused, because it would read a record that may predate
        the write and send it back whole, undoing it. Both belong to one
        client, so another account's edits are never held or blocked.
        """
        state = self.__dict__.get("_nutrition_edit_state")
        if state is None:
            with _EDIT_STATE_LOCK:
                state = self.__dict__.get("_nutrition_edit_state")
                if state is None:
                    state = (threading.RLock(), {})
                    self.__dict__["_nutrition_edit_state"] = state
        return state

    def _edit_lock(self) -> Any:
        """Return this client's lock for read-then-write edits."""
        return self._edit_state()[0]

    def _check_settled(self, kind: str) -> None:
        """Refuse an edit while an unanswered write of that kind may still land."""
        left = self._edit_state()[1].get(kind, 0.0) - monotonic()
        if left > 0:
            raise GarminConnectConnectionError(
                f"An earlier {kind} write got no answer and may still be saved, "
                f"so this edit could undo it. Check the {kind} and try again in "
                f"{math.ceil(left)} s."
            )

    def _mark_unsettled(self, kind: str, e: Exception) -> None:
        """After a failed write without a definite answer, hold edits of its kind."""
        if not _rejected(e):
            self._edit_state()[1][kind] = monotonic() + _LOCALE_TTL

    @contextmanager
    def _sending(
        self, what: str, where: str, hold: str | None = None
    ) -> Iterator[None]:
        """Wrap sending a write: an error without a definite answer gets a note.

        With ``hold``, such an error also holds further edits of that kind
        (see :meth:`_edit_state`). Only the send is wrapped: once Garmin has
        answered, the write is settled even if its answer can't be read.
        """
        try:
            yield
        except Exception as e:
            _note_if_unsure(e, what, where)
            if hold is not None:
                self._mark_unsettled(hold, e)
            raise

    def _meal_time(self, meal_time: str | time | None) -> str:
        """Return ``HH:MM:SS``; the default is the current time in the profile's timezone."""
        if meal_time is None:
            return self.now().strftime("%H:%M:%S")
        if isinstance(meal_time, time):
            return meal_time.strftime("%H:%M:%S")
        if not isinstance(meal_time, str) or not _MEAL_TIME_RE.fullmatch(
            meal_time.strip()
        ):
            raise ValueError("meal_time must be 'HH:MM' or 'HH:MM:SS'")
        text = meal_time.strip()
        return text if text.count(":") == 2 else f"{text}:00"

    def _food_log_items(self, cdate: str, log_ids: list[str]) -> list[dict[str, Any]]:
        """Return the logged items with ``log_ids`` from the day's food log, in order."""
        log = self.connectapi(
            f"{self.garmin_connect_nutrition_daily_food_logs}/{cdate}"
        )
        found = _find_logged_items(log, set(log_ids))
        missing = [i for i in log_ids if i not in found]
        if missing:
            raise ValueError(f"no logged food with id(s) {missing} on {cdate}")
        return [found[i] for i in log_ids]

    def _put_food_logs(
        self, cdate: str, items: list[dict[str, Any]], hold: str | None = None
    ) -> Any:
        url = self.garmin_connect_nutrition_daily_food_logs
        body = {"mealDate": cdate, "foodLogItems": items}
        return self._write(
            url, body, f"the food log write on {cdate}", "the day's log", hold
        )

    def _write(
        self,
        url: str,
        body: dict[str, Any],
        what: str,
        where: str,
        hold: str | None = None,
    ) -> Any:
        """PUT a write and decode Garmin's answer.

        If no definite answer comes back, or the answer can't be read, the
        error says the write may be saved and to check ``where`` first. With
        ``hold``, only a send without a definite answer holds later edits.
        """
        with self._sending(what, where, hold):
            resp = self.client.put("connectapi", url, json=body)
        return self._accepted(resp, what, where)

    def _accepted(self, resp: Any, what: str, where: str) -> Any:
        """Decode the answer to a write Garmin accepted.

        The write went through, so an unreadable answer must not look like a
        failure: a retry could repeat it (log the food again, say).
        """
        try:
            return self._json_or_none(resp)
        except Exception as e:
            raise _unconfirmed(
                what, where, f"its response could not be read: {e}"
            ) from e

    # ((date, display name, login, settings version), {"regionCode",
    # "languageCode"}, when the read started) from today's nutrition
    # settings, kept once a locale was worked out from them for up to
    # _LOCALE_TTL seconds. Only values that pass validation are kept.
    _nutrition_locale_cache: (
        tuple[tuple[str, str | None, int, int], dict[str, Any], float] | None
    ) = None
    # Bumped after every settings write, so a lookup that read the settings
    # before the write can't be reused after it.
    _nutrition_settings_version: int = 0
    # Until this time (monotonic seconds), settings reads are not cached: a
    # settings write failed without a definite answer, and Garmin may still
    # apply it.
    _nutrition_uncached_until: float = 0.0

    def _resolve_locale(self, region_code: Any, language_code: Any) -> tuple[Any, Any]:
        """Fill a region or language left as ``None`` from the nutrition settings.

        The settings in effect today hold the region and language the user
        picked in the app. They are read once per day and login, and again
        after a few minutes: the latest read is kept, and the settings are
        read again when a later call needs a value it lacks.
        """
        if region_code is not None and language_code is not None:
            return region_code, language_code
        # The account is read before the date, so a login between the two
        # is caught by the check after the settings read.
        account = (self.display_name, self._session_generation)
        key = (
            self.today().isoformat(),
            *account,
            self._nutrition_settings_version,
        )
        now = monotonic()
        cached = self._nutrition_locale_cache
        fresh = not (
            cached is not None
            and cached[0] == key
            and now - cached[2] < _LOCALE_TTL
            and now >= self._nutrition_uncached_until
            and (region_code is not None or cached[1].get("regionCode"))
            and (language_code is not None or cached[1].get("languageCode"))
        )
        if cached is not None and not fresh:
            settings = cached[1]
        else:
            url = f"{self.garmin_connect_nutrition_daily_settings}/{key[0]}"
            raw = self.connectapi(url)
            if (self.display_name, self._session_generation) != account:
                # Someone logged in during the read: the settings may be the
                # other account's.
                raise GarminConnectConnectionError(
                    "The logged-in account changed while the nutrition settings "
                    "were read; try again."
                )
            settings = _valid_locale(raw if isinstance(raw, dict) else {})
        if region_code is None:
            region_code = settings.get("regionCode") or None
        if language_code is None:
            language_code = settings.get("languageCode") or None
        if fresh:
            # Kept even if it can't complete this locale, so an older read
            # isn't reused by a call that passes the missing value.
            with _LOCALE_LOCK:
                latest = self._nutrition_locale_cache
                # A lookup that overlapped this one may have stored a newer
                # read, which stays.
                newer = latest is not None and latest[2] > now
                if now >= self._nutrition_uncached_until and not newer:
                    self._nutrition_locale_cache = (key, settings, now)
        if region_code is None or language_code is None:
            raise ValueError(
                "no valid food-database region or language in the nutrition "
                "settings; pass region_code and language_code"
            )
        return region_code, language_code

    def _nutrition_locale(
        self, region_code: str | None, language_code: str | None
    ) -> dict[str, str]:
        """Return the food-database region and language to send.

        Values passed in win; anything left out comes from the nutrition
        settings (see :meth:`_resolve_locale`).
        """
        # Check what was passed in before reading the settings for the rest.
        if region_code is not None:
            region_code = _check_region(region_code)
        if language_code is not None:
            language_code = _check_language(language_code)
        region_code, language_code = self._resolve_locale(region_code, language_code)
        return {
            "regionCode": _check_region(region_code),
            "languageCode": _check_language(language_code),
        }

    def search_foods(
        self,
        query: str,
        start: int = 0,
        limit: int = 20,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> dict[str, Any]:
        """Search Garmin's food database.

        GET /nutrition-service/food/search?searchExpression&regionCode
        &languageCode&start&limit. ``region_code`` and ``language_code`` default
        to the ones in the user's nutrition settings. Returns
        ``{"results": [...], "moreDataAvailable": bool}``; each result has
        ``foodMetaData`` and ``nutritionContents`` (the servings).
        """
        start, limit = _page(start, limit)
        params: dict[str, Any] = {
            "searchExpression": _query_text(query, "query"),
            **self._nutrition_locale(region_code, language_code),
            "start": start,
            "limit": limit,
        }
        url = f"{self.garmin_connect_nutrition_url}/food/search"
        logger.debug("Searching foods")
        return self.connectapi(url, params=params)

    def get_food_autocomplete(
        self,
        query: str,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Return search suggestions for a partly typed food name.

        GET /nutrition-service/food/search/autocomplete?searchExpression
        &regionCode&languageCode.
        """
        params = {
            "searchExpression": _query_text(query, "query"),
            **self._nutrition_locale(region_code, language_code),
        }
        url = f"{self.garmin_connect_nutrition_url}/food/search/autocomplete"
        logger.debug("Requesting food autocomplete")
        return self.connectapi(url, params=params)

    def lookup_food_by_barcode(
        self,
        barcode: str,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Look up a food by its EAN or UPC barcode.

        GET /nutrition-service/food/search/barCode?barCode&regionCode
        &languageCode. ``barcode`` is a string, so leading zeros survive.
        """
        if not isinstance(barcode, str) or not _BARCODE_RE.fullmatch(barcode.strip()):
            raise ValueError("barcode must be a string of 6 to 14 digits")
        barcode = barcode.strip()
        params = {
            "barCode": barcode,
            **self._nutrition_locale(region_code, language_code),
        }
        url = f"{self.garmin_connect_nutrition_url}/food/search/barCode"
        logger.debug("Looking up food by barcode")
        return self.connectapi(url, params=params)

    def parse_food_description(
        self,
        text: str,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Turn a free-text description such as "2 eggs and toast" into foods.

        GET /nutrition-service/food/natural-language-processing
        ?searchExpression&regionCode&languageCode.
        """
        params = {
            "searchExpression": _query_text(text, "text"),
            **self._nutrition_locale(region_code, language_code),
        }
        url = f"{self.garmin_connect_nutrition_url}/food/natural-language-processing"
        logger.debug("Parsing a food description")
        return self.connectapi(url, params=params)

    def get_recent_foods(
        self,
        cdate: str | None = None,
        meal_id: int | str | None = None,
        start: int = 0,
        limit: int = 50,
        sort: str = "TIME_DESC",
    ) -> Any:
        """Return recently and frequently logged foods as of ``cdate``.

        GET /nutrition-service/food/recent/{date}?mealId&start&limit&sort.
        ``meal_id`` (from :meth:`get_nutrition_daily_meals`) limits the list
        to one meal.
        """
        cdate = self._date_or_today(cdate, "cdate")
        start, limit = _page(start, limit)
        if not isinstance(sort, str) or not _SORT_RE.fullmatch(sort.strip().upper()):
            raise ValueError("sort must be a sort key such as 'TIME_DESC'")
        params: dict[str, Any] = {
            "start": start,
            "limit": limit,
            "sort": sort.strip().upper(),
        }
        if meal_id is not None:
            params["mealId"] = _coerce_positive_id(meal_id, "meal_id")
        url = f"{self.garmin_connect_nutrition_url}/food/recent/{cdate}"
        logger.debug("Requesting recent foods")
        return self.connectapi(url, params=params)

    def get_nutrition_meals_range(
        self, start: str, end: str, enabled_only: bool = True
    ) -> Any:
        """Return the meal definitions in effect for each day of a range.

        GET /nutrition-service/meals/range?startDate&endDate&enabledOnly.
        """
        start, end = _validate_date_range(start, end)
        if not isinstance(enabled_only, bool):
            raise ValueError("enabled_only must be True or False")
        params = {
            "startDate": start,
            "endDate": end,
            "enabledOnly": str(enabled_only).lower(),
        }
        url = f"{self.garmin_connect_nutrition_url}/meals/range"
        logger.debug("Requesting nutrition meals for a date range")
        return self.connectapi(url, params=params)

    def get_weekly_calorie_summary(self, end: str | None = None) -> Any:
        """Return calories eaten per week, with goals, for the 52 weeks up to ``end``.

        GET /nutrition-service/calorie/summary/weekly?startDate&endDate. Garmin
        only accepts a window of exactly 52 weeks, so the start is ``end``
        minus 363 days. ``end`` defaults to today.
        """
        end = self._date_or_today(end, "end")
        try:
            start = (date.fromisoformat(end) - timedelta(days=363)).isoformat()
        except OverflowError:
            raise ValueError(
                "end must be 0001-12-30 or later to leave room for 52 weeks"
            ) from None
        url = f"{self.garmin_connect_nutrition_url}/calorie/summary/weekly"
        logger.debug("Requesting weekly calorie summary")
        return self.connectapi(url, params={"startDate": start, "endDate": end})

    def get_nutrition_metadata(self, metadata_type: str = "ALL_DEFAULTS") -> Any:
        """Return nutrition reference data: serving units, regions, meals.

        GET /nutrition-service/metadata?metadataType. ``metadata_type`` is one
        of ``ALL_DEFAULTS``, ``DEFAULT_SERVING_UNITS``,
        ``DEFAULT_COUNTRIES_AND_REGIONS`` or ``DEFAULT_MEALS``.
        """
        metadata_type = _validate_choice(
            str(metadata_type).strip().upper(),
            VALID_NUTRITION_METADATA_TYPES,
            "metadata_type",
        )
        url = f"{self.garmin_connect_nutrition_url}/metadata"
        logger.debug("Requesting nutrition metadata %s", metadata_type)
        return self.connectapi(url, params={"metadataType": metadata_type})

    def get_nutrition_countries_and_languages(self) -> Any:
        """Return the food-database countries and languages Garmin supports.

        GET /nutrition-service/metadata/countriesAndLanguages.
        """
        url = f"{self.garmin_connect_nutrition_url}/metadata/countriesAndLanguages"
        logger.debug("Requesting nutrition countries and languages")
        return self.connectapi(url)

    def get_micronutrient_guidance(
        self, age: int, gender: str, is_pregnant: bool = False
    ) -> Any:
        """Return recommended daily micronutrient targets.

        GET /nutrition-service/metadata/micronutrients/guidance?age&gender
        &isPregnant. ``gender`` is ``MALE`` or ``FEMALE``.
        """
        age = _validate_positive_integer(age, "age")
        if age > 130:
            raise ValueError("age must be at most 130")
        gender = _validate_choice(
            str(gender).strip().upper(), VALID_NUTRITION_GENDERS, "gender"
        )
        if not isinstance(is_pregnant, bool):
            raise ValueError("is_pregnant must be True or False")
        params = {
            "age": age,
            "gender": gender,
            "isPregnant": str(is_pregnant).lower(),
        }
        url = f"{self.garmin_connect_nutrition_url}/metadata/micronutrients/guidance"
        logger.debug("Requesting micronutrient guidance")
        return self.connectapi(url, params=params)

    def get_custom_food_serving_units(self) -> Any:
        """Return the serving units a custom food can use.

        GET /nutrition-service/metadata/customFoodServingUnits.
        """
        url = f"{self.garmin_connect_nutrition_url}/metadata/customFoodServingUnits"
        logger.debug("Requesting custom food serving units")
        return self.connectapi(url)

    # --- logging -----------------------------------------------------------

    def log_food(
        self,
        cdate: str,
        meal_id: int | str,
        food_id: int | str,
        serving_id: int | str,
        servings: float = 1.0,
        source: str = "FATSECRET",
        meal_time: str | time | None = None,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Log a food to a meal.

        PUT /nutrition-service/food/logs with one ``ADD`` item, as the web app
        sends it. ``meal_id`` comes from :meth:`get_nutrition_daily_meals`;
        ``food_id``, ``serving_id`` and ``source`` (``FATSECRET`` or
        ``GARMIN``) from :meth:`search_foods`. ``meal_time`` is ``HH:MM`` in
        the profile's timezone (default now). Remove the entry again with
        :meth:`delete_food_logs`.
        """
        cdate = _validate_date_format(cdate, "cdate")
        source = _validate_choice(
            str(source).strip().upper(), VALID_FOOD_SOURCES, "source"
        )
        # Check every argument before the time and locale lookups, which may
        # send requests.
        meal = _coerce_positive_id(meal_id, "meal_id")
        food = _food_id(food_id, "food_id")
        serving = _food_id(serving_id, "serving_id")
        qty = _amount(servings, "servings", allow_zero=False)
        when = None if meal_time is None else self._meal_time(meal_time)
        # The locale checks the arguments passed in before any lookup, and
        # the default meal time (a profile request) comes last.
        locale = self._nutrition_locale(region_code, language_code)
        item = {
            "logId": None,
            "logTimestamp": _log_timestamp(),
            "logSource": _LOG_SOURCE,
            "logCategory": "REGULAR_LOG",
            "mealTime": when or self._meal_time(None),
            "action": "ADD",
            "mealId": meal,
            "foodId": food,
            "servingId": serving,
            "source": source,
            **locale,
            "servingQty": qty,
            "customMealId": None,
        }
        logger.debug("Logging a food on %s", cdate)
        return self._put_food_logs(cdate, [item])

    def update_food_log(
        self,
        cdate: str,
        log_id: str,
        servings: float | None = None,
        serving_id: int | str | None = None,
        meal_id: int | str | None = None,
        meal_time: str | time | None = None,
    ) -> Any:
        """Change the amount, serving, meal or time of a logged food.

        Reads the day's food log, then sends PUT /nutrition-service/food/logs
        with an ``UPDATE`` item that keeps every field you leave out.

        If the write gets no answer (a timeout or a 5xx), it may still land,
        so food log updates in this process are refused for five minutes
        after it: they would send back fields read before it and undo it.
        """
        cdate = _validate_date_format(cdate, "cdate")
        if not isinstance(log_id, str):
            raise ValueError("log_id must be one log id")
        (log_id,) = _log_ids(log_id)
        if servings is serving_id is meal_id is meal_time is None:
            raise ValueError("nothing to change")
        # Check the changes before reading the day's log.
        qty = (
            None
            if servings is None
            else _amount(servings, "servings", allow_zero=False)
        )
        serving = None if serving_id is None else _food_id(serving_id, "serving_id")
        meal = None if meal_id is None else _coerce_positive_id(meal_id, "meal_id")
        when = None if meal_time is None else self._meal_time(meal_time)
        # Held until the write, so another edit from this process can't change
        # the entry in between and have its change undone. A write that got no
        # answer may still land later, so it holds the next edit for a while.
        with self._edit_lock():
            self._check_settled("food log")
            (old,) = self._food_log_items(cdate, [log_id])
            meta = old.get("foodMetaData") or {}
            if not meta.get("foodId"):
                raise ValueError(
                    f"log {log_id} is not a logged food (a quick add?); delete it "
                    "with delete_food_logs and add it again instead"
                )
            content = old.get("nutritionContent") or {}
            item = {
                "logId": log_id,
                "logTimestamp": old.get("logTimestamp") or _log_timestamp(),
                "logSource": _LOG_SOURCE,
                "logCategory": old.get("logCategory") or "REGULAR_LOG",
                "mealTime": when if when is not None else old.get("mealTime"),
                "action": "UPDATE",
                "mealId": meal if meal is not None else old.get("mealId"),
                "foodId": meta.get("foodId"),
                "servingId": (
                    serving
                    if serving is not None
                    else old.get("servingId") or content.get("servingId")
                ),
                "source": meta.get("source"),
                "regionCode": meta.get("regionCode"),
                "languageCode": meta.get("languageCode"),
                "servingQty": qty if qty is not None else old.get("servingQty"),
                "customMealId": old.get("customMealId"),
            }
            logger.debug("Updating logged food on %s", cdate)
            return self._put_food_logs(cdate, [item], hold="food log")

    def delete_food_logs(self, cdate: str, log_ids: str | list[str]) -> Any:
        """Remove logged foods (and quick adds) from a day.

        DELETE /nutrition-service/food/logs/{date} with ``{"logIds": [...]}``,
        as the web app sends it. ``log_ids`` are the ``logId`` values from
        :meth:`get_nutrition_daily_food_log`; the day's log is read first, and
        ``ValueError`` is raised (and nothing deleted) if one isn't on it.
        """
        cdate = _validate_date_format(cdate, "cdate")
        ids = _log_ids(log_ids)
        url = f"{self.garmin_connect_nutrition_daily_food_logs}/{cdate}"
        with self._edit_lock():
            self._check_settled("food log")
            # Refuses ids that aren't on that day's log before deleting any.
            self._food_log_items(cdate, ids)
            logger.debug("Deleting %d logged food(s) on %s", len(ids), cdate)
            with self._sending(f"the food log delete on {cdate}", "the day's log"):
                resp = self.client.delete("connectapi", url, json={"logIds": ids})
        return self._json_or_none(resp)

    def quick_add_food(
        self,
        cdate: str,
        meal_id: int | str,
        calories: int,
        name: str | None = None,
        carbs: float | None = None,
        protein: float | None = None,
        fat: float | None = None,
        meal_time: str | time | None = None,
    ) -> Any:
        """Log calories (and optionally macros in grams) without picking a food.

        PUT /nutrition-service/food/logs/quickAdd with one ``ADD`` item, as
        the web app's Quick Add sends it. Remove it with
        :meth:`delete_food_logs`.
        """
        cdate = _validate_date_format(cdate, "cdate")
        calories = _validate_non_negative_integer(calories, "calories")
        if name is not None and (not isinstance(name, str) or len(name) > 100):
            raise ValueError("name must be a string of at most 100 characters")
        # Check every argument before the default meal time, which may need a
        # profile request.
        meal = _coerce_positive_id(meal_id, "meal_id")
        macros = {
            key: None if value is None else _amount(value, key)
            for key, value in (("carbs", carbs), ("protein", protein), ("fat", fat))
        }
        if calories == 0 and not any(macros.values()):
            raise ValueError("a quick add needs calories or at least one macro")
        item: dict[str, Any] = {
            "name": (name.strip() or None) if name is not None else None,
            "logId": None,
            "logTimestamp": _log_timestamp(),
            "logSource": _LOG_SOURCE,
            "logCategory": "QUICK_ADD",
            "mealTime": self._meal_time(meal_time),
            "mealId": meal,
            "action": "ADD",
            "calories": calories,
            **macros,
        }
        url = f"{self.garmin_connect_nutrition_daily_food_logs}/quickAdd"
        logger.debug("Quick-adding calories on %s", cdate)
        return self._write(
            url,
            {"mealDate": cdate, "quickAddItems": [item]},
            f"the food log write on {cdate}",
            "the day's log",
        )

    def _bulk_food_logs(
        self,
        action: str,
        from_date: str,
        to_dates: list[str],
        log_ids: str | list[str],
        target_meal_id: int | str | None,
        target_meal_time: str | time | None,
    ) -> Any:
        ids = _log_ids(log_ids)
        # Checked before anything is read.
        if target_meal_id is not None:
            target_meal_id = _coerce_positive_id(target_meal_id, "target_meal_id")
        if target_meal_time is not None:
            target_meal_time = self._meal_time(target_meal_time)
        # Held to the end, so a food log update can't read an entry before
        # the copy or move and write it back after.
        with self._edit_lock():
            return self._bulk_food_logs_locked(
                action, from_date, to_dates, ids, target_meal_id, target_meal_time
            )

    def _bulk_food_logs_locked(
        self,
        action: str,
        from_date: str,
        to_dates: list[str],
        ids: list[str],
        target_meal_id: int | str | None,
        target_meal_time: str | time | None,
    ) -> Any:
        # An update that got no answer may still land; a copy or move made
        # from the entries read now would then carry their old meal.
        self._check_settled("food log")
        old = self._food_log_items(from_date, ids)
        meal_time = (
            None if target_meal_time is None else self._meal_time(target_meal_time)
        )
        # Garmin rejects a bulk request without targetMealId ("No meal found
        # for the given date and time OR mealId given"), so entries that keep
        # their meal are sent in one request per meal.
        groups: dict[int, list[dict[str, Any]]] = {}
        for log_id, item in zip(ids, old, strict=True):
            meal_id = (
                _coerce_positive_id(target_meal_id, "target_meal_id")
                if target_meal_id is not None
                else _coerce_positive_id(item.get("mealId"), "mealId")
            )
            groups.setdefault(meal_id, []).append(
                {
                    "logId": log_id,
                    "logTimestamp": _log_timestamp(),
                    "logSource": _LOG_SOURCE,
                    "logCategory": item.get("logCategory") or "UNKNOWN",
                    "mealTime": meal_time or item.get("mealTime"),
                }
            )
        url = f"{self.garmin_connect_nutrition_daily_food_logs}/bulk"
        # A move also takes the entries off the day they came from.
        days = " and ".join(
            dict.fromkeys([from_date, *to_dates] if action == "MOVE" else to_dates)
        )
        logger.debug("%s %d logged food(s) from %s", action, len(ids), from_date)
        last: Any = None
        done: list[str] = []
        pending = list(groups.items())
        for n, (meal_id, items) in enumerate(pending):
            body: dict[str, Any] = {
                "action": action,
                "from": from_date,
                "to": to_dates,
                "foodLogItems": items,
                "targetMealId": meal_id,
            }
            if meal_time is not None:
                body["targetMealTime"] = meal_time
            ids = [i["logId"] for i in items]
            try:
                resp = self.client.put("connectapi", url, json=body)
            except Exception as e:
                # A 4xx is a definite rejection; anything else (timeout, 5xx)
                # may have been applied even though no answer came back.
                rejected = _rejected(e)
                if action == "MOVE":
                    # A late move changes the entries an update would read.
                    self._mark_unsettled("food log", e)
                later = [i["logId"] for _, rest in pending[n + 1 :] for i in rest]
                parts = [f"applied: {done}"] if done else []
                parts.append(
                    f"rejected: {ids}"
                    if rejected
                    else f"not confirmed, check {days} before retrying: {ids}"
                )
                if later:
                    parts.append(f"not sent: {later}")
                summary = f"{action} stopped part way ({'; '.join(parts)})"
                if not done:
                    # Nothing was applied for sure, so the error keeps its
                    # type; a note says what may have gone through.
                    if later or not rejected:
                        e.add_note(summary)
                    raise
                err = GarminConnectConnectionError(f"{summary}: {e}")
                err.response = getattr(e, "response", None)
                # Error handlers that word an HTTP error by its status (the
                # demo's) drop the message, so the progress is a note too.
                err.add_note(summary)
                raise err from e
            done.extend(ids)
            last = resp
        try:
            return self._json_or_none(last)
        except Exception as e:
            summary = f"{action} applied all log ids {done}"
            err = GarminConnectConnectionError(
                f"{summary}, but the last response could not be read: {e}"
            )
            err.add_note(f"{summary}: check {days} before retrying.")
            raise err from e

    def copy_food_logs(
        self,
        from_date: str,
        to_dates: str | list[str],
        log_ids: str | list[str],
        target_meal_id: int | str | None = None,
        target_meal_time: str | time | None = None,
    ) -> Any:
        """Copy logged foods to one or more other days.

        PUT /nutrition-service/food/logs/bulk with ``action: COPY``, as the web
        app sends it. The copies keep their meal and time unless
        ``target_meal_id`` or ``target_meal_time`` is given; entries from
        different meals are sent as one request per meal. If one of several
        requests fails, the error says which log ids were applied, which were
        rejected or not confirmed, and which were not sent. Returns the
        response of the last request.

        Like an update, a copy is refused for 5 minutes after a food log
        update or move that got no answer (see :meth:`update_food_log`).
        """
        from_date = _validate_date_format(from_date, "from_date")
        if isinstance(to_dates, str):
            to_dates = [to_dates]
        if not isinstance(to_dates, (list, tuple)) or not to_dates:
            raise ValueError("to_dates must be a date or a non-empty list of dates")
        to_dates = list(
            dict.fromkeys(_validate_date_format(d, "to_dates") for d in to_dates)
        )
        return self._bulk_food_logs(
            "COPY", from_date, to_dates, log_ids, target_meal_id, target_meal_time
        )

    def move_food_logs(
        self,
        from_date: str,
        to_date: str,
        log_ids: str | list[str],
        target_meal_id: int | str | None = None,
        target_meal_time: str | time | None = None,
    ) -> Any:
        """Move logged foods to another day (or another meal on the same day).

        PUT /nutrition-service/food/logs/bulk with ``action: MOVE``. Like
        :meth:`copy_food_logs`, entries from different meals are sent as one
        request per meal.

        A move that gets no definite answer holds further food log updates,
        copies and moves for 5 minutes, as an update does, since it may still
        land and change the entries they would read.
        """
        from_date = _validate_date_format(from_date, "from_date")
        to_date = _validate_date_format(to_date, "to_date")
        if to_date == from_date and target_meal_id is None and target_meal_time is None:
            raise ValueError(
                "a move to the same day needs target_meal_id or target_meal_time"
            )
        return self._bulk_food_logs(
            "MOVE", from_date, [to_date], log_ids, target_meal_id, target_meal_time
        )

    def recognize_food_image(
        self,
        image_path: str | Path,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Ask Garmin which foods are in a meal photo (JPEG).

        POST /nutrition-service/food/search/image-recognition with the photo
        as base64 JSON (``imageB64``), as the mobile app sends it. Returns
        ``{"foods": [...]}``, each food shaped like one of
        :meth:`search_foods`'s ``results``; nothing is logged until you pass
        one to :meth:`log_food`.
        """
        _, data, content_type = _read_image(image_path)
        if content_type != "image/jpeg":
            raise GarminConnectInvalidFileFormatError(
                "Food recognition takes a JPEG photo (.jpg or .jpeg)"
            )
        body = {
            "imageB64": base64.b64encode(data).decode("ascii"),
            **self._nutrition_locale(region_code, language_code),
        }
        url = f"{self.garmin_connect_nutrition_url}/food/search/image-recognition"
        logger.debug("Sending a meal photo for food recognition")
        return self.client.post("connectapi", url, json=body, api=True)

    # --- meals and settings ------------------------------------------------

    def update_nutrition_meals(
        self, cdate: str, changes: dict[int | str, dict[str, Any]]
    ) -> Any:
        """Change meal definitions (name, time window, goals, enabled) from ``cdate`` on.

        Reads the meals in effect on ``cdate`` with
        :meth:`get_nutrition_daily_meals`, applies ``changes`` (``mealId`` ->
        fields to set, e.g. ``{3326240: {"startTime": "07:30:00"}}``) and sends
        them all back with PUT /nutrition-service/meals/{date}, as the web
        app's meal settings do. ``startTime`` and ``endTime`` are ``HH:MM``
        or ``HH:MM:SS``.

        Each call saves a new version of the meals from ``cdate`` on. Garmin
        keeps every version and has no way to delete one, so a change can
        only be reverted by saving the old values again. Garmin refuses a
        date more than about 30 days from today, and saves nothing then.

        If a write gets no answer (a timeout or a 5xx), it may still land,
        so meal edits in this process are refused for five minutes after it:
        they would send back meals read before it and undo it.

        Don't log in again on this instance from another thread while the
        edit runs: the meals read for one account would be saved to the other.
        """
        cdate = _validate_date_format(cdate, "cdate")
        if not isinstance(changes, dict) or not changes:
            raise ValueError("changes must map meal ids to the fields to change")
        wanted: dict[int, Any] = {}
        for key, value in changes.items():
            meal_key = _coerce_positive_id(key, "meal id")
            if meal_key in wanted:
                raise ValueError(f"meal id {meal_key} is given more than once")
            if not isinstance(value, dict) or not value:
                raise ValueError("each meal change must be a non-empty dict")
            fields = dict(value)
            for time_key in ("startTime", "endTime"):
                if time_key in fields:
                    if fields[time_key] is None:
                        raise ValueError(f"{time_key} must be 'HH:MM' or 'HH:MM:SS'")
                    fields[time_key] = self._meal_time(fields[time_key])
            given_id = fields.pop("mealId", meal_key)
            if type(given_id) is not int or given_id != meal_key:
                raise ValueError("mealId cannot be changed")
            if not fields:
                raise ValueError("each meal change must change a field")
            wanted[meal_key] = fields
        with self._edit_lock():
            self._check_settled("meals")
            current = self.connectapi(
                f"{self.garmin_connect_nutrition_daily_meals}/{cdate}"
            )
            if not isinstance(current, dict) or not isinstance(
                current.get("meals"), list
            ):
                raise GarminConnectConnectionError(
                    f"no meal definitions found for {cdate}"
                )
            meals = []
            for old in current["meals"]:
                if not isinstance(old, dict):
                    meals.append(old)  # sent back as read
                    continue
                try:
                    stored_id = _coerce_positive_id(old.get("mealId"), "mealId")
                except ValueError:
                    meals.append(old)  # not a meal this call can match
                    continue
                fields = wanted.pop(stored_id, None)
                meals.append(
                    old
                    if fields is None
                    else _merge_changes(old, fields, f"meal {stored_id}")
                )
            if wanted:
                raise ValueError(f"no meal with id(s) {sorted(wanted)} on {cdate}")
            body = {
                "meals": meals,
                "handleFutureLoggedFoodDeletion": False,
                "dailyTimelineStartTime": current.get("dailyTimelineStartTime"),
                "dailyTimelineEndTime": current.get("dailyTimelineEndTime"),
                "dailyViewType": current.get("dailyViewType"),
            }
            url = f"{self.garmin_connect_nutrition_daily_meals}/{cdate}"
            logger.debug("Updating meal definitions from %s", cdate)
            return self._write(
                url,
                body,
                f"the meals from {cdate}",
                f"the meals for {cdate}",
                hold="meals",
            )

    def update_nutrition_settings(self, cdate: str, changes: dict[str, Any]) -> Any:
        """Change nutrition goals and settings from ``cdate`` on.

        Reads the settings in effect on ``cdate`` with
        :meth:`get_nutrition_daily_settings`, applies ``changes`` (for example
        ``{"calorieGoal": 2400}``) and sends the whole record back with
        PUT /nutrition-service/settings/{date}?handleFutureLoggedFoodDeletion=false,
        as the web app does.

        Each call saves a new version of the settings from ``cdate`` on.
        Garmin keeps every version and has no way to delete one, so a change
        can only be reverted by saving the old values again.

        If a write gets no answer (a timeout or a 5xx), it may still land,
        so settings edits in this process are refused for five minutes after
        it: they would send back settings read before it and undo it.

        Don't log in again on this instance from another thread while the
        edit runs: the settings read for one account would be saved to the
        other.
        """
        cdate = _validate_date_format(cdate, "cdate")
        if not isinstance(changes, dict) or not changes:
            raise ValueError("changes must be a non-empty dict of settings")
        if "micronutrientsSettings" in changes:
            raise ValueError(
                "micronutrientsSettings can't be changed here: Garmin rejects "
                "the block when it is sent back"
            )
        with self._edit_lock():
            self._check_settled("settings")
            url = f"{self.garmin_connect_nutrition_daily_settings}/{cdate}"
            current = self.connectapi(url)
            if not isinstance(current, dict) or not current:
                raise GarminConnectConnectionError(f"no nutrition settings for {cdate}")
            # Garmin rejects its own micronutrientsSettings block when it is sent
            # back unchanged, and leaving it out keeps it as it is.
            current.pop("micronutrientsSettings", None)
            body = _merge_changes(current, changes, "settings")
            what, where = f"the settings from {cdate}", f"the settings for {cdate}"
            logger.debug("Updating nutrition settings from %s", cdate)
            try:
                resp = self.client.put(
                    "connectapi",
                    url,
                    json=body,
                    params={"handleFutureLoggedFoodDeletion": "false"},
                )
            except Exception as e:
                # A 4xx is a definite rejection. Anything else (a timeout, a 5xx)
                # may still be applied, so the settings are read on every lookup
                # for a while.
                if not _rejected(e):
                    self._nutrition_uncached_until = monotonic() + _LOCALE_TTL
                self._mark_unsettled("settings", e)
                _note_if_unsure(e, what, where)
                raise
            finally:
                # The food-database region and language may have changed (even
                # if no answer came back), so no earlier lookup is reused.
                self._nutrition_settings_version += 1
                with _LOCALE_LOCK:
                    self._nutrition_locale_cache = None
            return self._accepted(resp, what, where)

    def calculate_nutrition_goals(
        self,
        weight_change_type: str,
        current_weight_grams: float,
        target_weight_grams: float,
        weight_change_rate_grams: float | None = None,
        activity_level: str | None = None,
        active_daily_calories: float | None = None,
        daily_calorie_goal: float | None = None,
        macro_percentages: dict[str, float] | None = None,
        as_of_date: str | None = None,
    ) -> Any:
        """Return the calorie and macro goals Garmin recommends; nothing is saved.

        POST /nutrition-service/settings/calculateGoals, as the goal set-up
        sends it. Weights are in grams and ``weight_change_rate_grams`` is per
        week. Garmin needs either ``activity_level`` (one of
        ``VALID_ACTIVITY_LEVELS``) or ``active_daily_calories``.
        ``macro_percentages`` is ``{"carbs": 40, "fat": 30, "protein": 30}``.
        Returns ``targetDate``, ``dailyCalorieGoal`` and
        ``calculatedGramMacroGoals``.
        """
        body: dict[str, Any] = {
            "weightChangeType": _validate_choice(
                str(weight_change_type).strip().upper(),
                VALID_WEIGHT_CHANGE_TYPES,
                "weight_change_type",
            ),
            "currentWeight": _amount(
                current_weight_grams, "current_weight_grams", allow_zero=False
            ),
            "targetWeight": _amount(
                target_weight_grams, "target_weight_grams", allow_zero=False
            ),
            "asOfDate": self._date_or_today(as_of_date, "as_of_date"),
        }
        for key, value, name in (
            ("weightChangeRate", weight_change_rate_grams, "weight_change_rate_grams"),
            ("activeDailyCalories", active_daily_calories, "active_daily_calories"),
            ("userSuppliedDailyCalorieGoal", daily_calorie_goal, "daily_calorie_goal"),
        ):
            if value is not None:
                body[key] = _amount(value, name)
        if activity_level is not None:
            body["activityLevel"] = _validate_choice(
                str(activity_level).strip().upper(),
                VALID_ACTIVITY_LEVELS,
                "activity_level",
            )
        elif not body.get("activeDailyCalories"):
            raise ValueError("give activity_level or active_daily_calories above 0")
        if macro_percentages is not None:
            if not isinstance(macro_percentages, dict) or set(macro_percentages) - {
                "carbs",
                "fat",
                "protein",
            }:
                raise ValueError("macro_percentages takes carbs, fat and protein")
            body["macroPercentages"] = {
                k: _amount(v, f"macro_percentages[{k}]")
                for k, v in macro_percentages.items()
            }
        url = f"{self.garmin_connect_nutrition_daily_settings}/calculateGoals"
        logger.debug("Calculating nutrition goals")
        return self.client.post("connectapi", url, json=body, api=True)
