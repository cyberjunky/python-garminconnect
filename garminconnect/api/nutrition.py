"""Nutrition: food search and logging, meals, settings and reference data.

The daily food log, meals, settings, status and calorie summary reads that
predate this module live in :mod:`garminconnect.api.health`.
"""

import base64
import math
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from time import monotonic
from types import MappingProxyType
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
# Nutrients a custom food's serving can carry, besides calories.
CUSTOM_FOOD_NUTRIENTS = frozenset(
    {
        "carbs",
        "protein",
        "fat",
        "fiber",
        "sugar",
        "addedSugars",
        "saturatedFat",
        "monounsaturatedFat",
        "polyunsaturatedFat",
        "transFat",
        "cholesterol",
        "sodium",
        "potassium",
        "vitaminA",
        "vitaminC",
        "vitaminD",
        "calcium",
        "iron",
    }
)
# Item types that can have a photo, and the name Garmin's upload path uses.
_NUTRITION_IMAGE_KINDS = MappingProxyType(
    {
        "custom_food": "NUTRITION_CUSTOM_FOOD",
        "custom_meal": "NUTRITION_CUSTOM_MEAL",
        "recipe": "NUTRITION_RECIPE",
    }
)
VALID_NUTRITION_IMAGE_TYPES = frozenset(_NUTRITION_IMAGE_KINDS)
VALID_ACTIVITY_LEVELS = frozenset(
    {
        "SEDENTARY",
        "LIGHTLY_ACTIVE",
        "MODERATELY_ACTIVE",
        "VERY_ACTIVE",
        "EXTREMELY_ACTIVE",
    }
)
# The "other nutrient" goals the app offers, with the unit each goal is in.
NUTRIENT_GOAL_UNITS = MappingProxyType(
    {
        "fiber": "g",
        "addedSugars": "g",
        "saturatedFat": "g",
        "iron": "mg",
        "vitaminA": "mcg",
        "vitaminD": "mcg",
        "calcium": "mg",
    }
)
VALID_NUTRIENT_GOAL_KEYS = frozenset(NUTRIENT_GOAL_UNITS)
# How many other nutrients the app lets the user show while tracking them.
MIN_SHOWN_NUTRIENTS, MAX_SHOWN_NUTRIENTS = 2, 3
# The settings fields the web app's goal set-up sends back as read, and those
# it sends as null (the meals keep their own times). It leaves out the rest
# (effectiveDate, nutritionStatus, dailyViewType).
_GOAL_SETUP_FIELDS = (
    "weightChangeType",
    "regionCode",
    "languageCode",
    "activeDailyCalories",
    "userDefinedActiveCalories",
    "weightChangeRate",
    "calorieGoal",
    "macroGoals",
    "targetDate",
    "startingWeight",
    "targetWeightGoal",
    "autoCalorieAdjustment",
)
_GOAL_SETUP_CLEARED = (
    "dailyTimelineStartTime",
    "dailyTimelineEndTime",
    "activityLevel",
)
# A goal above this is a typo (calcium, the largest, is about 1,000 mg a day).
_MAX_NUTRIENT_GOAL = 100_000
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


def _nutrient_keys(value: Any, name: str) -> list[str]:
    """Return a list of other-nutrient keys, in the order given, without repeats."""
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of nutrient keys")
    keys = []
    for key in value:
        if key not in VALID_NUTRIENT_GOAL_KEYS:
            raise ValueError(
                f"{name}: unknown nutrient {key!r}; use one of "
                f"{sorted(VALID_NUTRIENT_GOAL_KEYS)}"
            )
        if key in keys:
            raise ValueError(f"{name}: {key!r} is given twice")
        keys.append(key)
    return keys


def _nutrient_goal_values(goals: Any) -> dict[str, float]:
    """Check ``{"fiber": 32, ...}`` and return the goals as floats."""
    if not isinstance(goals, dict) or not goals:
        raise ValueError("goals must be a non-empty dict of nutrient key to goal")
    out = {}
    for key, value in goals.items():
        if key not in VALID_NUTRIENT_GOAL_KEYS:
            raise ValueError(
                f"goals: unknown nutrient {key!r}; use one of "
                f"{sorted(VALID_NUTRIENT_GOAL_KEYS)}"
            )
        amount = _amount(value, f"goals[{key!r}]", allow_zero=False)
        if amount > _MAX_NUTRIENT_GOAL:
            raise ValueError(
                f"goals[{key!r}] must be at most {_MAX_NUTRIENT_GOAL} "
                f"{NUTRIENT_GOAL_UNITS[key]}"
            )
        out[key] = amount
    return out


def _stored_nutrients(block: dict[str, Any], cdate: str) -> list[dict[str, Any]]:
    """Return the stored other-nutrient entries, each a dict with a known key."""
    entries = block.get("micronutrients")
    if not isinstance(entries, list) or not entries:
        raise GarminConnectConnectionError(
            f"no other-nutrient goals in the nutrition settings for {cdate}"
        )
    seen = set()
    for entry in entries:
        key = entry.get("key") if isinstance(entry, dict) else None
        if key not in VALID_NUTRIENT_GOAL_KEYS or key in seen:
            raise GarminConnectConnectionError(
                f"unexpected other-nutrient entry in the settings for {cdate}: "
                f"{key!r}"
            )
        seen.add(key)
    return entries


def _age_on(birth_date: Any, cdate: str) -> int:
    """Return the age in whole years on ``cdate`` for a ``YYYY-MM-DD`` birth date."""
    try:
        born = date.fromisoformat(str(birth_date)[:10])
    except ValueError:
        raise ValueError(
            "the profile's birth date could not be read: give the goals of the "
            "hidden nutrients in goals"
        ) from None
    on = date.fromisoformat(cdate)
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def _is_goal(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _order(entry: dict[str, Any]) -> float:
    """Sort key for an other-nutrient entry: its displayOrder, unordered ones last."""
    value = entry.get("displayOrder")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return math.inf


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


# Keys of a food in create_custom_meal() and update_custom_meal().
_MEAL_FOOD_KEYS = frozenset({"food_id", "serving_id", "servings", "source"})


def _name(value: Any, name: str, max_len: int = 100) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > max_len:
        raise ValueError(
            f"{name} must be a non-empty string of at most {max_len} characters"
        )
    return text


def _nutrients(values: dict[str, Any] | None) -> dict[str, float]:
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ValueError("nutrients must be a dict such as {'protein': 12}")
    unknown = sorted(str(k) for k in values if k not in CUSTOM_FOOD_NUTRIENTS)
    if unknown:
        raise ValueError(f"unknown nutrient(s) {unknown}")
    return {k: _amount(v, f"nutrients[{k}]") for k, v in values.items()}


def _find_item(node: Any, key: str, value: Any) -> dict[str, Any] | None:
    """Return the first dict under ``node`` whose ``key`` (or foodMetaData's) is ``value``."""
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            meta = item.get("foodMetaData")
            found = item.get(key)
            if found is None and isinstance(meta, dict):
                found = meta.get(key)
            if found is not None and str(found) == str(value):
                return item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(reversed(item))
    return None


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
                "micronutrientsSettings can't be changed here: use "
                "update_nutrient_goals()"
            )
        with self._edit_lock():
            self._check_settled("settings")
            url = f"{self.garmin_connect_nutrition_daily_settings}/{cdate}"
            current = self.connectapi(url)
            if not isinstance(current, dict) or not current:
                raise GarminConnectConnectionError(f"no nutrition settings for {cdate}")
            # This PUT doesn't save micronutrientsSettings (see
            # update_nutrient_goals), and leaving the block out keeps it as it is.
            current.pop("micronutrientsSettings", None)
            body = _merge_changes(current, changes, "settings")
            return self._put_settings(cdate, body)

    def update_nutrient_goals(
        self,
        cdate: str,
        goals: dict[str, float] | None = None,
        shown: list[str] | None = None,
        tracking: bool | None = None,
    ) -> Any:
        """Change the "other nutrient" goals from ``cdate`` on.

        ``goals`` maps a nutrient key to its new daily goal, in the unit
        :data:`NUTRIENT_GOAL_UNITS` gives for it (``fiber``, ``addedSugars``
        and ``saturatedFat`` in g, ``iron`` and ``calcium`` in mg,
        ``vitaminA`` and ``vitaminD`` in mcg): ``{"fiber": 32}``. Nutrients
        left out keep their goal. ``shown`` lists the nutrients the app shows,
        in that order: two or three keys, as the app allows (also when
        tracking is off); the others are hidden. Left out, the shown ones stay. ``tracking`` turns other-nutrient
        tracking on or off.

        Sends what the web app's Other Nutrient Goals page sends: the settings
        in effect on ``cdate`` with the new ``micronutrientsSettings`` block,
        as PUT /nutrition-service/settings/{date} with the header
        ``version: 2`` (without it Garmin answers 200 but keeps the old block).
        As with :meth:`update_nutrition_settings`, each call saves a new
        settings version from ``cdate`` on, which can't be deleted; calories,
        macros and meals are kept.

        Every nutrient is sent with a goal, as the web app does. Garmin's
        settings leave out the goals of hidden nutrients, so those come from
        ``goals`` or else from Garmin's guidance for the user's age and gender
        (:meth:`get_micronutrient_guidance`), read from the profile.
        """
        cdate = _validate_date_format(cdate, "cdate")
        if goals is None and shown is None and tracking is None:
            raise ValueError("give goals, shown or tracking to change")
        new_goals = _nutrient_goal_values(goals) if goals is not None else {}
        new_shown = _nutrient_keys(shown, "shown") if shown is not None else None
        if new_shown is not None and not (
            MIN_SHOWN_NUTRIENTS <= len(new_shown) <= MAX_SHOWN_NUTRIENTS
        ):
            raise ValueError(
                f"shown must list {MIN_SHOWN_NUTRIENTS} to {MAX_SHOWN_NUTRIENTS} "
                "nutrients"
            )
        if tracking is not None and not isinstance(tracking, bool):
            raise ValueError("tracking must be True or False")
        with self._edit_lock():
            self._check_settled("settings")
            url = f"{self.garmin_connect_nutrition_daily_settings}/{cdate}"
            current = self.connectapi(url)
            if not isinstance(current, dict) or not current:
                raise GarminConnectConnectionError(f"no nutrition settings for {cdate}")
            block = current.get("micronutrientsSettings")
            block = block if isinstance(block, dict) else {}
            entries = _stored_nutrients(block, cdate)
            ordered = sorted(entries, key=_order)
            stored = {e["key"] for e in entries}
            unknown = sorted((set(new_goals) | set(new_shown or [])) - stored)
            if unknown:
                raise ValueError(f"the settings for {cdate} have no goal for {unknown}")
            if new_shown is None:
                # The ones shown now, in the order they are shown in.
                new_shown = [e["key"] for e in ordered if e.get("enabled") is True]
            is_tracking = (
                block.get("isTrackingEnabled") if tracking is None else tracking
            )
            if is_tracking is not False and not (
                MIN_SHOWN_NUTRIENTS <= len(new_shown) <= MAX_SHOWN_NUTRIENTS
            ):
                raise ValueError(
                    f"{len(new_shown)} nutrients are shown on {cdate}; give shown "
                    f"with {MIN_SHOWN_NUTRIENTS} to {MAX_SHOWN_NUTRIENTS}"
                )
            values = {
                e["key"]: e["goalValue"]
                for e in entries
                if _is_goal(e.get("goalValue"))
            } | new_goals
            missing = [e["key"] for e in entries if e["key"] not in values]
            if missing:
                values = self._guidance_goals(cdate, missing) | values
            hidden = [e["key"] for e in ordered if e["key"] not in new_shown]
            order = {key: i for i, key in enumerate(new_shown + hidden)}
            nutrients = [
                {
                    **e,
                    "goalValue": values[e["key"]],
                    "enabled": e["key"] in new_shown,
                    "displayOrder": order[e["key"]],
                }
                for e in entries
            ]
            nutrients.sort(key=lambda e: e["displayOrder"])
            # What the web app's Other Nutrient Goals page sends. Without
            # "version: 2" Garmin answers 200 but keeps the old block.
            body = {k: current[k] for k in _GOAL_SETUP_FIELDS if k in current}
            body |= dict.fromkeys(_GOAL_SETUP_CLEARED)
            body["micronutrientsSettings"] = {
                **block,
                "isTrackingEnabled": is_tracking,
                "micronutrients": nutrients,
            }
            return self._put_settings(cdate, body, headers={"version": "2"})

    def _guidance_goals(self, cdate: str, keys: list[str]) -> dict[str, float]:
        """Return Garmin's suggested goals for ``keys``, for the user's age and gender."""
        profile = self.get_user_profile()
        data = profile.get("userData") if isinstance(profile, dict) else None
        data = data if isinstance(data, dict) else {}
        gender = data.get("gender")
        if gender not in VALID_NUTRITION_GENDERS or not data.get("birthDate"):
            raise ValueError(
                f"no goal is stored for {keys} and the profile has no gender or "
                "birth date to look one up: give them in goals"
            )
        age = _age_on(data["birthDate"], cdate)
        if not 0 <= age <= 130:
            raise ValueError(
                f"no goal is stored for {keys} and the profile's birth date gives "
                f"an age of {age}: give them in goals"
            )
        guidance = self.get_micronutrient_guidance(max(age, 1), gender)
        found = {
            e.get("key"): float(e["goalValue"])
            for e in guidance or []
            if isinstance(e, dict) and _is_goal(e.get("goalValue"))
        }
        lacking = [k for k in keys if k not in found]
        if lacking:
            raise ValueError(
                f"Garmin suggests no goal for {lacking}: give them in goals"
            )
        return {k: found[k] for k in keys}

    def _put_settings(
        self, cdate: str, body: dict[str, Any], headers: dict[str, str] | None = None
    ) -> Any:
        """PUT a whole settings record from ``cdate`` on; the caller holds the edit lock."""
        url = f"{self.garmin_connect_nutrition_daily_settings}/{cdate}"
        what, where = f"the settings from {cdate}", f"the settings for {cdate}"
        logger.debug("Updating nutrition settings from %s", cdate)
        try:
            resp = self.client.put(
                "connectapi",
                url,
                json=body,
                params={"handleFutureLoggedFoodDeletion": "false"},
                **({"headers": headers} if headers else {}),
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

    # --- custom foods ------------------------------------------------------

    def get_custom_foods(
        self, query: str | None = None, start: int = 0, limit: int = 20
    ) -> dict[str, Any]:
        """List your custom foods (``customFoods``), optionally filtered by name.

        GET /nutrition-service/customFood?searchExpression&start&limit
        &includeContent=true.
        """
        start, limit = _page(start, limit)
        params: dict[str, Any] = {
            "start": start,
            "limit": limit,
            "includeContent": "true",
        }
        if query is not None:
            params["searchExpression"] = _query_text(query, "query")
        url = f"{self.garmin_connect_nutrition_url}/customFood"
        logger.debug("Requesting custom foods")
        return self.connectapi(url, params=params)

    def get_custom_food(self, custom_food_id: str) -> Any:
        """Return one custom food by its ``foodId``.

        GET /nutrition-service/customFood?customFoodUuid={id}, as the web app
        reads it.
        """
        params = {"customFoodUuid": _food_id(custom_food_id, "custom_food_id")}
        url = f"{self.garmin_connect_nutrition_url}/customFood"
        logger.debug("Requesting a custom food")
        return self.connectapi(url, params=params)

    def _created(
        self,
        resp: Any,
        what: str,
        where: str,
        id_path: tuple[str, ...],
        check: Callable[[Any, str], Any],
    ) -> Any:
        """Decode the answer to a create Garmin accepted.

        The answer holds the new item's ID under ``id_path``, which must pass
        ``check``, the test the item's get and delete methods apply. Without
        a usable ID the caller can't tell the item exists, and a retry would
        create it again.
        """
        result = self._accepted(resp, what, where)
        found: Any = result
        for key in id_path:
            found = found.get(key) if isinstance(found, dict) else None
        try:
            check(found, "id")
        except ValueError:
            raise _unconfirmed(
                what, where, "its answer holds no usable ID for it"
            ) from None
        return result

    def _put_custom_food(self, body: dict[str, Any], create: bool = False) -> Any:
        url = f"{self.garmin_connect_nutrition_url}/customFood"
        what, where = "the custom food", "your custom foods"
        # An edit that got no answer holds the next one (see update_custom_food).
        with self._sending(what, where, None if create else "custom food"):
            resp = self.client.put("connectapi", url, json=body)
        if create:
            return self._created(
                resp, what, where, ("foodMetaData", "foodId"), _food_id
            )
        return self._accepted(resp, what, where)

    def create_custom_food(
        self,
        name: str,
        serving_unit: str,
        number_of_units: float,
        calories: float,
        nutrients: dict[str, float] | None = None,
        brand_name: str | None = None,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Create a custom food with one serving.

        PUT /nutrition-service/customFood with a food that has no ``foodId``.
        ``serving_unit`` is a unit name from
        :meth:`get_custom_food_serving_units` (such as ``"g"``) and
        ``number_of_units`` how many of it one serving is. ``nutrients`` adds
        amounts for the keys in ``CUSTOM_FOOD_NUTRIENTS`` (grams, or mg for
        cholesterol, sodium, potassium, calcium and iron); calories are their
        own argument here, unlike in :meth:`update_custom_food`. Log it with
        :meth:`log_food` and ``source="GARMIN"``; remove it with
        :meth:`delete_custom_food`.
        """
        brand = None if brand_name in (None, "") else _name(brand_name, "brand_name")
        meta: dict[str, Any] = {
            "foodName": _name(name, "name"),
            "foodType": "BRAND" if brand else "GENERIC",
            **self._nutrition_locale(region_code, language_code),
        }
        if brand:
            meta["brandName"] = brand
        serving = {
            "servingUnit": _name(serving_unit, "serving_unit", 50),
            "numberOfUnits": _amount(
                number_of_units, "number_of_units", allow_zero=False
            ),
            "calories": _amount(calories, "calories"),
            **_nutrients(nutrients),
        }
        logger.debug("Creating a custom food")
        return self._put_custom_food(
            {"foodMetaData": meta, "nutritionContents": [serving]}, create=True
        )

    def update_custom_food(
        self,
        custom_food_id: str,
        name: str | None = None,
        brand_name: str | None = None,
        serving_unit: str | None = None,
        number_of_units: float | None = None,
        nutrients: dict[str, float] | None = None,
    ) -> Any:
        """Change a custom food's name, brand, serving or nutrient amounts.

        Reads the food with :meth:`get_custom_food`, applies the changes and
        sends it back with PUT /nutrition-service/customFood. ``nutrients``
        may include ``calories``; amounts you leave out stay as they are.
        Serving and nutrient changes apply to the food's first serving (the
        only one a food made with :meth:`create_custom_food` has).

        If the write gets no answer (a timeout or a 5xx), it may still land,
        so custom food edits in this process are refused for five minutes after it:
        they would send back fields read before it and undo it.
        """
        food_id = _food_id(custom_food_id, "custom_food_id")
        if nutrients is not None and not isinstance(nutrients, dict):
            raise ValueError("nutrients must be a dict such as {'protein': 12}")
        changes = dict(nutrients or {})
        calories = changes.pop("calories", None)
        new_nutrients = _nutrients(changes)
        if calories is not None:
            new_nutrients["calories"] = _amount(calories, "nutrients[calories]")
        if (
            name is brand_name is serving_unit is number_of_units is None
            and not new_nutrients
        ):
            raise ValueError("nothing to change")
        # Check the plain fields before reading the food. A brand of ""
        # removes it; anything else must be a valid name.
        new_name = None if name is None else _name(name, "name")
        new_brand = (
            None if brand_name in (None, "") else _name(brand_name, "brand_name")
        )
        new_unit = (
            None if serving_unit is None else _name(serving_unit, "serving_unit", 50)
        )
        new_units = (
            None
            if number_of_units is None
            else _amount(number_of_units, "number_of_units", allow_zero=False)
        )
        with self._edit_lock():
            self._check_settled("custom food")
            food = _find_item(self.get_custom_food(food_id), "foodId", food_id)
            if food is None:
                raise ValueError(f"no custom food with id {food_id}")
            meta = dict(food.get("foodMetaData") or {})
            # Without its id the PUT would create a new food instead.
            stored_id = meta.get("foodId")
            if stored_id is None:
                meta["foodId"] = food_id
            elif str(stored_id) != food_id:
                raise GarminConnectConnectionError(
                    f"custom food {food_id} was read back with another id"
                )
            stored = food.get("nutritionContents")
            if (
                not isinstance(stored, list)
                or not stored
                or not all(isinstance(c, dict) for c in stored)
            ):
                # Sending a made-up serving could replace the food's own.
                raise GarminConnectConnectionError(
                    f"custom food {food_id} was read back without its servings"
                )
            contents = [dict(c) for c in stored]
            if new_name is not None:
                meta["foodName"] = new_name
            if brand_name is not None:
                meta["brandName"] = new_brand
                meta["foodType"] = "BRAND" if new_brand else "GENERIC"
            if new_unit is not None:
                contents[0]["servingUnit"] = new_unit
            if new_units is not None:
                contents[0]["numberOfUnits"] = new_units
            contents[0].update(new_nutrients)
            body = {**food, "foodMetaData": meta, "nutritionContents": contents}
            logger.debug("Updating a custom food")
            return self._put_custom_food(body)

    def delete_custom_food(self, custom_food_id: int | str) -> Any:
        """Delete a custom food. DELETE /nutrition-service/customFood/{foodId}."""
        food_id = _food_id(custom_food_id, "custom_food_id")
        url = f"{self.garmin_connect_nutrition_url}/customFood/{food_id}"
        logger.debug("Deleting a custom food")
        return self._json_or_none(self.client.delete("connectapi", url))

    # --- custom meals ------------------------------------------------------

    def get_custom_meals(
        self, query: str | None = None, start: int = 0, limit: int = 20
    ) -> dict[str, Any]:
        """List your custom meals (``customMeals``), optionally filtered by name.

        GET /nutrition-service/customMeal?searchExpression&start&limit
        &includeContent=true.
        """
        start, limit = _page(start, limit)
        params: dict[str, Any] = {
            "start": start,
            "limit": limit,
            "includeContent": "true",
        }
        if query is not None:
            params["searchExpression"] = _query_text(query, "query")
        url = f"{self.garmin_connect_nutrition_url}/customMeal"
        logger.debug("Requesting custom meals")
        return self.connectapi(url, params=params)

    def get_custom_meal(self, custom_meal_id: int | str) -> Any:
        """Return one custom meal. GET /nutrition-service/customMeal?customMealId."""
        params = {"customMealId": _coerce_positive_id(custom_meal_id, "custom_meal_id")}
        url = f"{self.garmin_connect_nutrition_url}/customMeal"
        logger.debug("Requesting a custom meal")
        return self.connectapi(url, params=params)

    def _meal_foods(
        self,
        foods: list[dict[str, Any]],
        region_code: str | None,
        language_code: str | None,
    ) -> list[dict[str, Any]]:
        if not isinstance(foods, list) or not foods:
            raise ValueError("foods must be a non-empty list")
        locale = self._nutrition_locale(region_code, language_code)
        items = []
        for food in foods:
            if not isinstance(food, dict):
                raise ValueError("each food must be a dict with food_id and serving_id")
            unknown = sorted(str(k) for k in food if k not in _MEAL_FOOD_KEYS)
            if unknown:
                # A misspelled "servings" would otherwise save 1 serving.
                raise ValueError(
                    f"unknown food field(s) {', '.join(unknown)}; use "
                    f"{', '.join(sorted(_MEAL_FOOD_KEYS))}"
                )
            source = _validate_choice(
                str(food.get("source", "FATSECRET")).strip().upper(),
                VALID_FOOD_SOURCES,
                "source",
            )
            items.append(
                {
                    "foodMetaData": {
                        "foodId": _food_id(food.get("food_id"), "food_id"),
                        "source": source,
                        **locale,
                    },
                    "nutritionContent": {
                        "servingId": _food_id(food.get("serving_id"), "serving_id")
                    },
                    "servingQty": _amount(
                        food.get("servings", 1.0), "servings", allow_zero=False
                    ),
                }
            )
        return items

    def _put_custom_meal(self, meal: dict[str, Any], create: bool = False) -> Any:
        url = f"{self.garmin_connect_nutrition_url}/customMeal"
        what, where = "the custom meal", "your custom meals"
        # An edit that got no answer holds the next one (see update_custom_meal).
        with self._sending(what, where, None if create else "custom meal"):
            resp = self.client.put("connectapi", url, json={"customMeal": meal})
        if create:
            return self._created(
                resp, what, where, ("customMealId",), _coerce_positive_id
            )
        return self._accepted(resp, what, where)

    def create_custom_meal(
        self,
        name: str,
        foods: list[dict[str, Any]],
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Create a custom meal from foods in Garmin's database.

        PUT /nutrition-service/customMeal with ``{"customMeal": {...}}``.
        ``foods`` is a list of ``{"food_id", "serving_id", "servings",
        "source"}`` dicts, with the ids from :meth:`search_foods` (or
        ``source="GARMIN"`` for a custom food). Log it with
        :meth:`log_custom_meal`; remove it with :meth:`delete_custom_meal`.
        """
        meal = {
            "name": _name(name, "name"),
            "foods": self._meal_foods(foods, region_code, language_code),
        }
        logger.debug("Creating a custom meal")
        return self._put_custom_meal(meal, create=True)

    def _custom_meal(self, custom_meal_id: int) -> dict[str, Any]:
        meal = _find_item(
            self.get_custom_meal(custom_meal_id), "customMealId", custom_meal_id
        )
        if meal is None:
            raise ValueError(f"no custom meal with id {custom_meal_id}")
        return meal

    def update_custom_meal(
        self,
        custom_meal_id: int | str,
        name: str | None = None,
        foods: list[dict[str, Any]] | None = None,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Rename a custom meal or replace its foods.

        Reads the meal with :meth:`get_custom_meal`, applies the changes and
        sends it back with PUT /nutrition-service/customMeal. ``foods`` takes
        the same dicts as :meth:`create_custom_meal` and replaces the list.

        If the write gets no answer (a timeout or a 5xx), it may still land,
        so custom meal edits in this process are refused for five minutes after it:
        they would send back fields read before it and undo it.
        """
        meal_id = _coerce_positive_id(custom_meal_id, "custom_meal_id")
        if name is None and foods is None:
            raise ValueError("nothing to change")
        if foods is None and (region_code is not None or language_code is not None):
            raise ValueError("region_code and language_code only apply with foods")
        new_name = None if name is None else _name(name, "name")
        new_foods = (
            None
            if foods is None
            else self._meal_foods(foods, region_code, language_code)
        )
        with self._edit_lock():
            self._check_settled("custom meal")
            meal = dict(self._custom_meal(meal_id))
            if new_name is not None:
                meal["name"] = new_name
            if new_foods is not None:
                meal["foods"] = new_foods
            logger.debug("Updating a custom meal")
            return self._put_custom_meal(meal)

    def delete_custom_meal(self, custom_meal_id: int | str) -> Any:
        """Delete a custom meal. DELETE /nutrition-service/customMeal/{id}."""
        meal_id = _coerce_positive_id(custom_meal_id, "custom_meal_id")
        url = f"{self.garmin_connect_nutrition_url}/customMeal/{meal_id}"
        logger.debug("Deleting a custom meal")
        return self._json_or_none(self.client.delete("connectapi", url))

    def log_custom_meal(
        self,
        cdate: str,
        meal_id: int | str,
        custom_meal_id: int | str,
        meal_time: str | time | None = None,
    ) -> Any:
        """Log every food of a custom meal to a meal of the day.

        Reads the custom meal and sends PUT /nutrition-service/food/logs with
        one ``ADD`` item per food, each tagged with ``customMealId``, as the
        web app does. Each food becomes its own logged entry that
        :meth:`delete_food_logs` removes.
        """
        cdate = _validate_date_format(cdate, "cdate")
        meal_id = _coerce_positive_id(meal_id, "meal_id")
        custom_id = _coerce_positive_id(custom_meal_id, "custom_meal_id")
        meal_time_text = self._meal_time(meal_time)
        foods = self._custom_meal(custom_id).get("foods") or []
        if not foods:
            raise ValueError(f"custom meal {custom_id} has no foods")
        timestamp = _log_timestamp()
        items = []
        for food in foods:
            meta = food.get("foodMetaData") or {}
            content = (
                food.get("selectedNutritionContent")
                or food.get("nutritionContent")
                or (food.get("nutritionContents") or [{}])[0]
            )
            if not meta.get("foodId") or not content.get("servingId"):
                raise ValueError(
                    f"custom meal {custom_id} has a food without a food or serving id"
                )
            # Each food keeps its own region and language; the nutrition
            # settings fill only a field the food lacks.
            region, language = self._resolve_locale(
                meta.get("regionCode") or None, meta.get("languageCode") or None
            )
            region, language = _check_region(region), _check_language(language)
            # Logging a food under the wrong database would log another food.
            if not meta.get("source"):
                raise ValueError(
                    f"custom meal {custom_id} has a food without a food source"
                )
            source = _validate_choice(
                str(meta["source"]).strip().upper(), VALID_FOOD_SOURCES, "source"
            )
            qty = food.get("servingQty")
            qty = 1.0 if qty is None else _amount(qty, "servingQty", allow_zero=False)
            items.append(
                {
                    "logId": None,
                    "logTimestamp": timestamp,
                    "logSource": _LOG_SOURCE,
                    "logCategory": "REGULAR_LOG",
                    "mealTime": meal_time_text,
                    "action": "ADD",
                    "mealId": meal_id,
                    "foodId": meta.get("foodId"),
                    "servingId": content.get("servingId"),
                    "source": source,
                    "regionCode": region,
                    "languageCode": language,
                    "servingQty": qty,
                    "customMealId": custom_id,
                }
            )
        logger.debug("Logging a custom meal on %s", cdate)
        return self._put_food_logs(cdate, items)

    # --- favorites ---------------------------------------------------------

    def get_nutrition_favorites(
        self, query: str | None = None, start: int = 0, limit: int = 50
    ) -> dict[str, Any]:
        """List favorite foods and meals (``consumables``).

        GET /nutrition-service/favorite?searchExpression&start&limit
        &includeContent=true.
        """
        start, limit = _page(start, limit)
        params: dict[str, Any] = {
            "start": start,
            "limit": limit,
            "includeContent": "true",
        }
        if query is not None:
            params["searchExpression"] = _query_text(query, "query")
        url = f"{self.garmin_connect_nutrition_url}/favorite"
        logger.debug("Requesting favorite foods")
        return self.connectapi(url, params=params)

    def add_favorite_food(
        self,
        food_id: int | str,
        serving_id: int | str,
        source: str = "FATSECRET",
        servings: float = 1.0,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Mark a food as a favorite, with the serving to suggest.

        PUT /nutrition-service/favorite/food, as the web app's star button
        sends it. Remove it with :meth:`remove_favorite_food`.
        """
        body = {
            "foodId": _food_id(food_id, "food_id"),
            "servingId": _food_id(serving_id, "serving_id"),
            "source": _validate_choice(
                str(source).strip().upper(), VALID_FOOD_SOURCES, "source"
            ),
            "servingQty": _amount(servings, "servings", allow_zero=False),
            **self._nutrition_locale(region_code, language_code),
        }
        url = f"{self.garmin_connect_nutrition_url}/favorite/food"
        logger.debug("Adding a favorite food")
        return self._json_or_none(self.client.put("connectapi", url, json=body))

    def remove_favorite_food(self, food_id: int | str) -> Any:
        """Unmark a favorite food. DELETE /nutrition-service/favorite/food/{foodId}."""
        food_id = _food_id(food_id, "food_id")
        url = f"{self.garmin_connect_nutrition_url}/favorite/food/{food_id}"
        logger.debug("Removing a favorite food")
        return self._json_or_none(self.client.delete("connectapi", url))

    def set_custom_meal_favorite(
        self, custom_meal_id: int | str, favorite: bool = True
    ) -> Any:
        """Mark or unmark a custom meal as a favorite.

        PUT /nutrition-service/favorite/meal with ``{customMealId,
        isFavorite}``.
        """
        if not isinstance(favorite, bool):
            raise ValueError("favorite must be True or False")
        body = {
            "customMealId": _coerce_positive_id(custom_meal_id, "custom_meal_id"),
            "isFavorite": favorite,
        }
        url = f"{self.garmin_connect_nutrition_url}/favorite/meal"
        logger.debug("Setting a custom meal favorite")
        return self._json_or_none(self.client.put("connectapi", url, json=body))

    # --- photos ------------------------------------------------------------

    def _nutrition_image_url(self, item_type: str, item_id: int | str) -> str:
        if isinstance(item_type, str):
            item_type = item_type.strip().lower()
        kind = _NUTRITION_IMAGE_KINDS[
            _validate_choice(item_type, VALID_NUTRITION_IMAGE_TYPES, "item_type")
        ]
        # Custom meals have numeric ids; foods (and recipes) have UUIDs.
        ident = (
            str(_coerce_positive_id(item_id, "item_id"))
            if kind == _NUTRITION_IMAGE_KINDS["custom_meal"]
            else _food_id(item_id, "item_id")
        )
        return f"{self.garmin_connect_nutrition_url}/food/upload-image/{kind}/{ident}"

    def upload_nutrition_image(
        self, item_type: str, item_id: int | str, image_path: str | Path
    ) -> Any:
        """Add a photo (JPEG or PNG) to a custom food, custom meal or recipe.

        POST /nutrition-service/food/upload-image/{type}/{id} with the photo
        as multipart field ``file``, as the web app sends it. ``item_type`` is
        one of ``VALID_NUTRITION_IMAGE_TYPES``; ``item_id`` is the food's
        ``foodId``, the meal's ``customMealId`` or the recipe's ``foodId``.
        Returns Garmin's answer, with the photo's ``mediaUuid``.
        """
        url = self._nutrition_image_url(item_type, item_id)
        name, data, content_type = _read_image(image_path)
        what, where = "the photo", "the item's photo"
        logger.debug("Uploading a nutrition photo")
        with self._sending(what, where):
            resp = self.client.post(
                "connectapi", url, files={"file": (name, data, content_type)}
            )
        return self._created(resp, what, where, ("mediaUuid",), _food_id)

    def delete_nutrition_image(self, item_type: str, item_id: int | str) -> Any:
        """Remove the photo of a custom food, custom meal or recipe.

        DELETE /nutrition-service/food/upload-image/{type}/{id}.
        """
        url = self._nutrition_image_url(item_type, item_id)
        logger.debug("Deleting a nutrition photo")
        return self._json_or_none(self.client.delete("connectapi", url))

    # --- recipes -----------------------------------------------------------

    def get_recipes(
        self, query: str | None = None, start: int = 0, limit: int = 20
    ) -> dict[str, Any]:
        """List your recipes (``recipes``), optionally filtered by name.

        GET /nutrition-service/recipes?searchExpression&start&limit.
        """
        start, limit = _page(start, limit)
        params: dict[str, Any] = {"start": start, "limit": limit}
        if query is not None:
            params["searchExpression"] = _query_text(query, "query")
        url = f"{self.garmin_connect_nutrition_url}/recipes"
        logger.debug("Requesting recipes")
        return self.connectapi(url, params=params)

    def get_recipe(self, food_id: str) -> Any:
        """Return one recipe with its ingredients.

        GET /nutrition-service/recipes/{foodId}?includeInactive=true, as the
        apps read it. Recipes are addressed by their ``foodId`` (a UUID), not
        their numeric ``recipeId``.
        """
        url = (
            f"{self.garmin_connect_nutrition_url}/recipes/"
            f"{_food_id(food_id, 'food_id')}"
        )
        logger.debug("Requesting a recipe")
        return self.connectapi(url, params={"includeInactive": "true"})

    def _ingredients(
        self,
        foods: list[dict[str, Any]],
        locale: dict[str, str],
        existing: dict[tuple[str, str], dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Build the ingredient list; the same food and serving twice are merged.

        Garmin rejects a recipe that lists one food with the same serving
        twice, so their servings are added up into one entry. Sources given
        for more than one of them must agree; one given for any of them
        applies to the entry. An ingredient already in the recipe
        (``existing``) keeps its own source and locale unless a source is given.
        """
        if not isinstance(foods, list) or not foods:
            raise ValueError("ingredients must be a non-empty list")
        existing = existing or {}
        items: dict[tuple[str, str], dict[str, Any]] = {}
        # The sources callers gave explicitly, per food and serving.
        given_sources: dict[tuple[str, str], str] = {}
        for food in foods:
            if not isinstance(food, dict):
                raise ValueError(
                    "each ingredient must be a dict with food_id and serving_id"
                )
            key = (
                _food_id(food.get("food_id"), "food_id"),
                _food_id(food.get("serving_id"), "serving_id"),
            )
            qty = _amount(food.get("servings", 1.0), "servings", allow_zero=False)
            known = existing.get(key)
            where = locale
            default_source = "FATSECRET"
            if known is not None:
                where = {
                    "regionCode": known.get("regionCode") or locale["regionCode"],
                    "languageCode": known.get("languageCode") or locale["languageCode"],
                }
                default_source = known.get("foodSource") or default_source
            # None means "not given"; any other value, "" included, is checked.
            given = food.get("source")
            source = _validate_choice(
                str(default_source if given is None else given).strip().upper(),
                VALID_FOOD_SOURCES,
                "source",
            )
            if given is not None and given_sources.setdefault(key, source) != source:
                raise ValueError(
                    f"ingredient {key[0]} with serving {key[1]} is given "
                    "with different sources"
                )
            if key in items:
                # Only an entry that gave no source differs from it, and the
                # given source wins whichever entry came first.
                if given is not None:
                    items[key]["foodSource"] = source
                items[key]["servingQty"] = _amount(
                    items[key]["servingQty"] + qty, "servings", allow_zero=False
                )
                continue
            items[key] = {
                "foodId": key[0],
                "servingId": key[1],
                "servingQty": qty,
                "foodSource": source,
                **where,
                "deleteIngredient": False,
            }
        return list(items.values())

    def create_recipe(
        self,
        name: str,
        servings: float,
        ingredients: list[dict[str, Any]],
        serving_unit: str = "SERVING",
        brand_name: str | None = None,
        notes: str | None = None,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Create a recipe from foods in Garmin's database or your custom foods.

        POST /nutrition-service/recipes. ``servings`` is how many servings the
        recipe makes and ``serving_unit`` what one serving is called
        (``"SERVING"`` as in the web app, or a unit such as ``"G"``);
        ``ingredients`` takes the same dicts as
        :meth:`create_custom_meal` (``food_id``, ``serving_id``, ``servings``,
        ``source``). Returns the recipe, with its ``foodId``; remove it with
        :meth:`delete_recipe`.
        """
        # The plain fields are checked before the locale lookup, which may
        # send a request.
        fields: dict[str, Any] = {
            "recipeName": _name(name, "name"),
            "yield": _amount(servings, "servings", allow_zero=False),
            "servingUnit": _name(serving_unit, "serving_unit", 50),
        }
        if brand_name is not None:
            fields["brandName"] = _name(brand_name, "brand_name")
        if notes is not None:
            fields["notes"] = _name(notes, "notes", 2000)
        locale = self._nutrition_locale(region_code, language_code)
        body: dict[str, Any] = {
            **fields,
            **locale,
            "ingredients": self._ingredients(ingredients, locale),
        }
        url = f"{self.garmin_connect_nutrition_url}/recipes"
        logger.debug("Creating a recipe")
        what, where = "the new recipe", "your recipes"
        with self._sending(what, where):
            resp = self.client.post("connectapi", url, json=body)
        # get_recipe and delete_recipe take the recipe's foodId.
        return self._created(resp, what, where, ("foodId",), _food_id)

    def update_recipe(
        self,
        food_id: str,
        name: str | None = None,
        servings: float | None = None,
        ingredients: list[dict[str, Any]] | None = None,
        serving_unit: str | None = None,
        brand_name: str | None = None,
        notes: str | None = None,
        region_code: str | None = None,
        language_code: str | None = None,
    ) -> Any:
        """Change a recipe's name, servings, details or ingredients.

        ``food_id`` is the recipe's ``foodId``. Reads the recipe with
        :meth:`get_recipe` and sends PATCH
        /nutrition-service/recipes/{foodId} with the fields the apps send
        (name, yield, serving unit, brand, notes, region and language, and
        every ingredient), filled from the recipe where not changed. Other
        fields of the read, such as its photo, are not sent and stay as they
        are. ``region_code`` and ``language_code`` replace the recipe's own;
        left out, the recipe's are kept (or, if unusable, taken from the
        nutrition settings).
        ``ingredients`` replaces the list: ingredients you list keep or get
        their new amount, and the others are sent with
        ``deleteIngredient: true``. ``brand_name=""`` removes the brand and
        ``notes=""`` the notes.

        If the write gets no answer (a timeout or a 5xx), it may still land,
        so recipe edits in this process are refused for five minutes after
        it: they would send back fields read before it and undo it.
        """
        rid = _food_id(food_id, "food_id")
        if all(
            v is None
            for v in (name, servings, ingredients, serving_unit, brand_name, notes)
        ):
            raise ValueError("nothing to change")
        # Check the plain fields before reading the recipe.
        new_name = None if name is None else _name(name, "name")
        new_yield = (
            None
            if servings is None
            else _amount(servings, "servings", allow_zero=False)
        )
        new_unit = (
            None if serving_unit is None else _name(serving_unit, "serving_unit", 50)
        )
        # "" removes the brand or notes; anything else must be valid text.
        new_brand = (
            None if brand_name in (None, "") else _name(brand_name, "brand_name")
        )
        new_notes = None if notes in (None, "") else _name(notes, "notes", 2000)
        if region_code is not None:
            region_code = _check_region(region_code)
        if language_code is not None:
            language_code = _check_language(language_code)
        with self._edit_lock():
            self._check_settled("recipe")
            recipe = self.get_recipe(rid)
            if not isinstance(recipe, dict) or not recipe.get("recipeId"):
                raise ValueError(f"no recipe with foodId {rid}")
            meta = recipe.get("foodMetaData") or {}
            content = recipe.get("nutritionContent") or {}
            region = recipe.get("regionCode") or meta.get("regionCode")
            language = recipe.get("languageCode") or meta.get("languageCode")
            # Keep what the recipe has unless replaced; only a missing or
            # unusable field comes from settings.
            stored = _valid_locale({"regionCode": region, "languageCode": language})
            locale = self._nutrition_locale(
                region_code if region_code is not None else stored["regionCode"],
                language_code if language_code is not None else stored["languageCode"],
            )
            old = []
            for item in recipe.get("ingredients") or []:
                if item.get("isInactive") or item.get("deleteIngredient"):
                    # The read includes inactive entries; one an earlier edit
                    # removed stays out rather than being sent back as kept.
                    continue
                item_meta = item.get("foodMetaData") or {}
                item_content = (
                    item.get("selectedNutritionContent")
                    or item.get("nutritionContent")
                    or {}
                )
                old_food = item.get("foodId") or item_meta.get("foodId")
                old_serving = item.get("servingId") or item_content.get("servingId")
                if not old_food or not old_serving:
                    raise ValueError(
                        f"recipe {rid} has an ingredient without a food or serving id"
                    )
                old_source = item.get("foodSource") or item_meta.get("source")
                if not old_source:
                    raise ValueError(
                        f"recipe {rid} has an ingredient without a food source"
                    )
                old_qty = item.get("servingQty")
                old_qty = (
                    1.0
                    if old_qty is None
                    else _amount(old_qty, "servingQty", allow_zero=False)
                )
                old.append(
                    {
                        "foodId": old_food,
                        "servingId": old_serving,
                        "servingQty": old_qty,
                        "foodSource": old_source,
                        "regionCode": item.get("regionCode")
                        or item_meta.get("regionCode")
                        or locale["regionCode"],
                        "languageCode": item.get("languageCode")
                        or item_meta.get("languageCode")
                        or locale["languageCode"],
                        "deleteIngredient": False,
                    }
                )
            if ingredients is not None:
                # Garmin rejects two entries with the same food and serving, so a
                # kept ingredient is sent once with its new amount and only the
                # ones no longer listed are marked for deletion.
                existing = {(str(i["foodId"]), str(i["servingId"])): i for i in old}
                new = self._ingredients(ingredients, locale, existing)
                wanted = {(i["foodId"], i["servingId"]) for i in new}
                removed = [
                    {**i, "deleteIngredient": True}
                    for i in old
                    if (str(i["foodId"]), str(i["servingId"])) not in wanted
                ]
                old = new + removed
            body: dict[str, Any] = {
                "recipeId": recipe["recipeId"],
                "foodId": rid,
                "recipeName": (
                    new_name
                    if name is not None
                    else recipe.get("recipeName") or meta.get("foodName")
                ),
                "yield": new_yield if servings is not None else recipe.get("yield"),
                "servingUnit": (
                    new_unit
                    if serving_unit is not None
                    else recipe.get("servingUnit") or content.get("servingUnit")
                ),
                "brandName": (
                    new_brand
                    if brand_name is not None
                    else (
                        recipe["brandName"]
                        if "brandName" in recipe
                        else meta.get("brandName")
                    )
                ),
                "notes": new_notes if notes is not None else recipe.get("notes"),
                **locale,
                "ingredients": old,
            }
            url = f"{self.garmin_connect_nutrition_url}/recipes/{rid}"
            what, where = "the recipe edit", "the recipe"
            logger.debug("Updating a recipe")
            with self._sending(what, where, hold="recipe"):
                resp = self.client.patch("connectapi", url, json=body)
            return self._accepted(resp, what, where)

    def delete_recipe(self, food_id: str) -> Any:
        """Delete a recipe by its ``foodId``.

        DELETE /nutrition-service/recipes/{foodId}.
        """
        url = (
            f"{self.garmin_connect_nutrition_url}/recipes/"
            f"{_food_id(food_id, 'food_id')}"
        )
        logger.debug("Deleting a recipe")
        return self._json_or_none(self.client.delete("connectapi", url))
