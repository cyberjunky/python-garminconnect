"""Nutrition: food search, barcode lookup, recent foods and reference data.

The daily food log, meals, settings, status and calorie summary reads that
predate this module live in :mod:`garminconnect.api.health`.
"""

import re
from datetime import date, timedelta
from typing import Any

from ._common import (
    _coerce_positive_id,
    _validate_choice,
    _validate_date_range,
    _validate_non_negative_integer,
    _validate_positive_integer,
    logger,
)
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


def _query_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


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


class NutritionMixin(GarminBase):
    """Nutrition: food search, barcode lookup, recent foods and reference data."""

    # ((date, display name, login, settings version), {"regionCode",
    # "languageCode"}) from today's nutrition settings, kept once a locale
    # was worked out from them. Only values that pass validation are kept.
    _nutrition_locale_cache: (
        tuple[tuple[str, str | None, int, int], dict[str, Any]] | None
    ) = None
    # Bumped after every settings write, so a lookup that read the settings
    # before the write can't be reused after it.
    _nutrition_settings_version: int = 0

    def _resolve_locale(self, region_code: Any, language_code: Any) -> tuple[Any, Any]:
        """Fill a region or language left as ``None`` from the nutrition settings.

        The settings in effect today hold the region and language the user
        picked in the app. They are read once per day and login: the latest
        read is kept, and the settings are read again when a later call needs
        a value it lacks.
        """
        if region_code is not None and language_code is not None:
            return region_code, language_code
        key = (
            self.today().isoformat(),
            self.display_name,
            self._session_generation,
            self._nutrition_settings_version,
        )
        cached = self._nutrition_locale_cache
        fresh = not (
            cached is not None
            and cached[0] == key
            and (region_code is not None or cached[1].get("regionCode"))
            and (language_code is not None or cached[1].get("languageCode"))
        )
        if cached is not None and not fresh:
            settings = cached[1]
        else:
            url = f"{self.garmin_connect_nutrition_daily_settings}/{key[0]}"
            raw = self.connectapi(url)
            settings = _valid_locale(raw if isinstance(raw, dict) else {})
        if region_code is None:
            region_code = settings.get("regionCode") or None
        if language_code is None:
            language_code = settings.get("languageCode") or None
        if fresh:
            # Kept even if it can't complete this locale, so an older read
            # isn't reused by a call that passes the missing value.
            self._nutrition_locale_cache = (key, settings)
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
