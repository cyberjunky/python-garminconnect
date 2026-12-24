"""Request-shape tests for the nutrition methods.

The client is stubbed, so nothing reaches the network. The tests pin the path,
query parameters and body each method sends.
"""

from datetime import date

import pytest

from garminconnect import Garmin

_N = "/nutrition-service"
_SETTINGS = {"regionCode": "PT", "languageCode": "pt-PT"}


class _Recorder:
    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.responses: dict[str, object] = {}

    def connectapi(self, path, **kwargs):
        self.calls.append(("GET", path, kwargs))
        for prefix, value in self.responses.items():
            if path.startswith(prefix):
                return value
        return {}


@pytest.fixture
def api(monkeypatch) -> tuple[Garmin, _Recorder]:
    g = Garmin()
    g.display_name = "user-uuid"
    rec = _Recorder()
    rec.responses[f"{_N}/settings/"] = dict(_SETTINGS)
    monkeypatch.setattr(g, "connectapi", rec.connectapi)
    monkeypatch.setattr(g, "today", lambda: date(2026, 12, 4))
    return g, rec


def _last(rec):
    return rec.calls[-1]


# --- region and language -------------------------------------------------


def test_search_takes_region_and_language_from_settings(api):
    g, rec = api
    g.search_foods(" banana ")
    assert rec.calls[0][1] == f"{_N}/settings/2026-12-04"
    _, path, kw = _last(rec)
    assert path == f"{_N}/food/search"
    assert kw["params"] == {
        "searchExpression": "banana",
        "regionCode": "PT",
        "languageCode": "pt-PT",
        "start": 0,
        "limit": 20,
    }


def test_explicit_region_and_language_skip_the_settings_lookup(api):
    g, rec = api
    g.search_foods("rice", region_code="US", language_code="en-US")
    assert len(rec.calls) == 1
    assert _last(rec)[2]["params"]["regionCode"] == "US"


def test_missing_locale_in_settings_asks_for_it(api):
    g, rec = api
    rec.responses[f"{_N}/settings/"] = {}
    with pytest.raises(ValueError, match="region_code"):
        g.search_foods("rice")


@pytest.mark.parametrize(
    ("region", "language"),
    [
        ("USA", "en-US"),
        ("U1", "en-US"),
        ("US", "english"),
        ("US", ""),
        ("US", "en-US\n"),
    ],
)
def test_bad_region_or_language_is_rejected(api, region, language):
    g, _ = api
    with pytest.raises(ValueError):
        g.search_foods("rice", region_code=region, language_code=language)


def test_explicit_empty_region_is_not_replaced_by_settings(api):
    g, rec = api
    with pytest.raises(ValueError, match="two capital letters"):
        g.search_foods("rice", region_code="")
    assert not [c for c in rec.calls if c[1].endswith("/food/search")]


def test_region_is_upper_cased(api):
    g, rec = api
    g.search_foods("rice", region_code=" us ", language_code="en-US")
    assert _last(rec)[2]["params"]["regionCode"] == "US"


def test_settings_locale_is_read_once_a_day(api):
    g, rec = api
    g.search_foods("rice")
    g.get_food_autocomplete("ric")
    settings_reads = [c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]
    assert len(settings_reads) == 1
    assert len(rec.calls) == 3


def test_locale_is_read_again_for_another_account(api):
    g, rec = api
    g.search_foods("rice")
    g.display_name = "other-user"
    g.search_foods("rice")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 2


def test_locale_is_read_again_after_logout(api, monkeypatch):
    g, rec = api
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    g.display_name = None
    g.search_foods("rice")
    g.logout()
    g.search_foods("rice")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 2


def test_locale_is_read_again_after_a_login_without_display_name(api, monkeypatch):
    g, rec = api
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    g.display_name = None
    g.search_foods("rice")
    assert _last(rec)[2]["params"]["regionCode"] == "PT"

    def loads(data):
        # Tokens for another account, which has no display name either.
        g.client.di_token = data

    monkeypatch.setattr(g.client, "loads", loads)
    # Only the token swap is tested; the profile isn't loaded again.
    monkeypatch.setattr(g, "_load_profile_and_settings", lambda: None)
    rec.responses[f"{_N}/settings/"] = {"regionCode": "ES", "languageCode": "es-ES"}
    g.login('{"di_token": "second-account"}')
    assert g.display_name is None
    g.search_foods("rice")
    assert _last(rec)[2]["params"]["regionCode"] == "ES"


def test_a_newer_partial_read_replaces_the_kept_one(api):
    g, rec = api
    rec.responses[f"{_N}/settings/"] = {"regionCode": "PT"}
    g.search_foods("rice", language_code="pt-PT")
    # The region changes in the app, and the settings still have no language.
    rec.responses[f"{_N}/settings/"] = {"regionCode": "ES"}
    with pytest.raises(ValueError, match="no valid food-database"):
        g.search_foods("rice")
    g.search_foods("rice", language_code="en-US")
    # The newer read is used, not the one from before the change.
    assert _last(rec)[2]["params"]["regionCode"] == "ES"


def test_partial_settings_are_kept_once_they_complete_a_locale(api):
    g, rec = api
    rec.responses[f"{_N}/settings/"] = {"regionCode": "PT"}
    g.search_foods("rice", language_code="pt-PT")
    g.search_foods("arroz", language_code="pt-PT")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 1


def test_partial_settings_are_read_again_when_they_lack_a_value(api):
    g, rec = api
    rec.responses[f"{_N}/settings/"] = {"languageCode": "pt-PT"}
    g.search_foods("rice", region_code="PT")
    rec.responses[f"{_N}/settings/"] = dict(_SETTINGS)
    g.search_foods("rice")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 2
    assert _last(rec)[2]["params"]["regionCode"] == "PT"


@pytest.mark.parametrize(
    ("method", "args", "flag"),
    [
        ("get_nutrition_meals_range", ("2026-12-01", "2026-12-04"), "enabled_only"),
        ("get_micronutrient_guidance", (30, "MALE"), "is_pregnant"),
    ],
)
def test_flags_must_be_booleans(api, method, args, flag):
    g, rec = api
    with pytest.raises(ValueError, match="True or False"):
        getattr(g, method)(*args, **{flag: "false"})
    assert rec.calls == []


def test_invalid_settings_values_are_not_cached(api):
    g, rec = api
    rec.responses[f"{_N}/settings/"] = {"regionCode": "PT", "languageCode": " "}
    g.search_foods("rice", language_code="en-US")
    rec.responses[f"{_N}/settings/"] = dict(_SETTINGS)
    g.search_foods("rice")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 2
    assert _last(rec)[2]["params"]["languageCode"] == "pt-PT"


def test_locale_is_read_again_after_a_settings_write(api):
    g, rec = api
    g.search_foods("rice")
    g._nutrition_settings_version += 1
    g.search_foods("rice")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 2


@pytest.mark.parametrize("changes_tokens", [True, False])
def test_a_failed_token_load_resets_only_when_tokens_change(
    api, monkeypatch, changes_tokens
):
    from garminconnect import GarminConnectAuthenticationError

    g, _ = api
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    g.username = g.password = None

    def refuse(*_a, **_kw):
        # The real loads() can set some tokens before it gives up.
        if changes_tokens:
            g.client.di_token = "half-loaded"
        raise RuntimeError("bad tokens")

    monkeypatch.setattr(g.client, "loads", refuse)
    before = g._session_generation
    g.display_name = "current"
    g.time_zone, g._time_zone_loaded = "America/Los_Angeles", True
    with pytest.raises(GarminConnectAuthenticationError):
        g.login('{"di_token": "x"}')
    if changes_tokens:
        assert g._session_generation == before + 1
        assert (g.display_name, g.time_zone, g._time_zone_loaded) == (
            None,
            None,
            False,
        )
    else:
        assert g._session_generation == before
        assert (g.display_name, g.time_zone, g._time_zone_loaded) == (
            "current",
            "America/Los_Angeles",
            True,
        )


@pytest.mark.parametrize("cleared", [True, False])
def test_a_failed_credential_login_resets_only_a_changed_session(
    api, monkeypatch, cleared
):
    from garminconnect import GarminConnectConnectionError

    g, _ = api
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    g.username, g.password = "user", "pass"
    g.client.di_token = "current-token"

    def refuse(*_a, **_kw):
        # The client clears the session before it tries the login, unless
        # it refuses first (for example while an MFA login is pending).
        if cleared:
            g.client.di_token = None
        raise RuntimeError("sso down")

    monkeypatch.setattr(g.client, "login", refuse)
    before = g._session_generation
    g.display_name = "current"
    g.time_zone, g._time_zone_loaded = "America/Los_Angeles", True
    with pytest.raises(GarminConnectConnectionError, match="sso down"):
        g.login()
    if cleared:
        assert g._session_generation == before + 1
        assert (g.display_name, g.time_zone, g._time_zone_loaded) == (
            None,
            None,
            False,
        )
    else:
        assert g._session_generation == before
        assert (g.display_name, g.time_zone) == ("current", "America/Los_Angeles")


@pytest.mark.parametrize("di_token", [None, "account-a"])
def test_a_failed_mfa_resume_that_replaced_the_web_session(api, monkeypatch, di_token):
    g, _ = api
    g.client.di_token = di_token
    g.display_name, g.profile_id = "old", 7
    before = g._session_generation

    def half_done(*_a, **_kw):
        g.client.cs = object()
        raise RuntimeError("JWT_WEB cookie not set")

    monkeypatch.setattr(g.client, "resume_login", half_done)
    with pytest.raises(RuntimeError):
        g.resume_login({}, "123456")
    if di_token:
        # Requests still send the same DI token, so they still run as A.
        assert (g._session_generation, g.display_name) == (before, "old")
    else:
        assert g._session_generation == before + 1
        assert (g.display_name, g.profile_id) == (None, None)


def test_a_return_on_mfa_login_without_mfa_loads_the_profile(api, monkeypatch):
    g, _ = api
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    g.username, g.password, g.return_on_mfa = "user", "pass", True
    calls = []
    monkeypatch.setattr(
        g.client, "login", lambda *_a, **_kw: calls.append("login") or (None, None)
    )
    monkeypatch.setattr(
        g, "_load_profile_and_settings", lambda: setattr(g, "display_name", "me")
    )
    assert g.login() == (None, None)
    assert calls == ["login"]
    assert g.display_name == "me"


def test_login_without_credentials_keeps_the_current_profile(api, monkeypatch):
    from garminconnect import GarminConnectAuthenticationError

    g, _ = api
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    g.username = g.password = None
    g.display_name, g.full_name = "current", "Current Name"
    g.time_zone, g._time_zone_loaded = "Europe/Lisbon", True
    before = g._session_generation
    with pytest.raises(GarminConnectAuthenticationError, match="required"):
        g.login()
    assert g._session_generation == before
    assert (g.display_name, g.full_name, g.time_zone) == (
        "current",
        "Current Name",
        "Europe/Lisbon",
    )


@pytest.mark.parametrize("fails", ["code", "code_after_new_tokens", "profile"])
def test_a_failed_mfa_resume_drops_the_last_account_only_after_new_tokens(
    api, monkeypatch, fails
):
    from garminconnect import GarminConnectAuthenticationError

    g, _ = api
    g.display_name, g.full_name, g.unit_system = "old", "Old Name", "metric"
    g.profile_id, g.time_zone, g._time_zone_loaded = 7, "America/Los_Angeles", True
    before = g._session_generation

    def bad_code(*_a, **_kw):
        if fails == "code_after_new_tokens":
            g.client.di_token = "half-installed"
        raise GarminConnectAuthenticationError("bad code")

    def no_profile():
        raise GarminConnectAuthenticationError("no profile")

    if fails == "profile":
        monkeypatch.setattr(g.client, "resume_login", lambda *_a, **_kw: (None, None))
        monkeypatch.setattr(g, "_load_profile_and_settings", no_profile)
    else:
        monkeypatch.setattr(g.client, "resume_login", bad_code)
    with pytest.raises(GarminConnectAuthenticationError):
        g.resume_login({}, "123456")
    if fails == "code":
        # A rejected code keeps the session, so it keeps its profile too.
        assert g._session_generation == before
        assert (g.display_name, g.profile_id, g.time_zone) == (
            "old",
            7,
            "America/Los_Angeles",
        )
        return
    assert g._session_generation == before + 1
    assert (g.display_name, g.full_name, g.unit_system, g.profile_id) == (
        None,
        None,
        None,
        None,
    )
    assert (g.time_zone, g._time_zone_loaded) == (None, False)


def test_profile_load_drops_the_old_timezone(api, monkeypatch):
    g, _ = api
    g.time_zone, g._time_zone_loaded = "America/Los_Angeles", True
    monkeypatch.setattr(
        g.client,
        "connectapi",
        lambda _p, **_kw: {"displayName": "other", "fullName": ""},
    )
    g._load_social_profile()
    assert (g.time_zone, g._time_zone_loaded) == (None, False)


def test_weekly_summary_needs_room_for_52_weeks(api):
    g, rec = api
    with pytest.raises(ValueError, match="52 weeks"):
        g.get_weekly_calorie_summary("0001-01-01")
    g.get_weekly_calorie_summary("0001-12-30")
    assert _last(rec)[2]["params"]["startDate"] == "0001-01-01"


def test_failed_locale_lookup_is_tried_again(api):
    g, rec = api
    rec.responses[f"{_N}/settings/"] = {}
    for _ in range(2):
        with pytest.raises(ValueError, match="pass region_code"):
            g.search_foods("rice")
    assert len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")]) == 2


# --- search ----------------------------------------------------------------


@pytest.mark.parametrize("query", ["", "   ", None, 5])
def test_search_needs_text(api, query):
    g, _ = api
    with pytest.raises(ValueError):
        g.search_foods(query)


@pytest.mark.parametrize(("start", "limit"), [(-1, 20), (0, 0), (0, 101)])
def test_search_page_bounds(api, start, limit):
    g, _ = api
    with pytest.raises(ValueError):
        g.search_foods("rice", start=start, limit=limit)


def test_autocomplete(api):
    g, rec = api
    g.get_food_autocomplete("coca")
    _, path, kw = _last(rec)
    assert path == f"{_N}/food/search/autocomplete"
    assert kw["params"] == {
        "searchExpression": "coca",
        "regionCode": "PT",
        "languageCode": "pt-PT",
    }


def test_barcode_lookup(api):
    g, rec = api
    g.lookup_food_by_barcode(" 5000112686333 ")
    _, path, kw = _last(rec)
    assert path == f"{_N}/food/search/barCode"
    assert kw["params"]["barCode"] == "5000112686333"


@pytest.mark.parametrize(
    "code",
    [
        "",
        "12345",
        "50001126863331234",
        "50001x2686333",
        5000112686333,
        "５０００１１２６８６３３３",
    ],
)
def test_barcode_must_be_digits(api, code):
    g, _ = api
    with pytest.raises(ValueError):
        g.lookup_food_by_barcode(code)


def test_parse_food_description(api):
    g, rec = api
    g.parse_food_description("2 eggs and toast")
    _, path, kw = _last(rec)
    assert path == f"{_N}/food/natural-language-processing"
    assert kw["params"]["searchExpression"] == "2 eggs and toast"


# --- recent foods, meals, summaries -------------------------------------


def test_recent_foods_defaults(api):
    g, rec = api
    g.get_recent_foods()
    _, path, kw = _last(rec)
    assert path == f"{_N}/food/recent/2026-12-04"
    assert kw["params"] == {"start": 0, "limit": 50, "sort": "TIME_DESC"}


def test_recent_foods_for_one_meal(api):
    g, rec = api
    g.get_recent_foods("2026-11-27", meal_id="3326240", sort="time_desc")
    _, path, kw = _last(rec)
    assert path == f"{_N}/food/recent/2026-11-27"
    assert kw["params"]["mealId"] == 3326240
    assert kw["params"]["sort"] == "TIME_DESC"


@pytest.mark.parametrize("sort", ["", "time desc", "1"])
def test_recent_foods_rejects_bad_sort(api, sort):
    g, _ = api
    with pytest.raises(ValueError):
        g.get_recent_foods(sort=sort)


def test_meals_range(api):
    g, rec = api
    g.get_nutrition_meals_range("2026-11-01", "2026-11-27", enabled_only=False)
    _, path, kw = _last(rec)
    assert path == f"{_N}/meals/range"
    assert kw["params"] == {
        "startDate": "2026-11-01",
        "endDate": "2026-11-27",
        "enabledOnly": "false",
    }


def test_weekly_calorie_summary_asks_for_52_weeks(api):
    g, rec = api
    g.get_weekly_calorie_summary("2026-11-27")
    _, path, kw = _last(rec)
    assert path == f"{_N}/calorie/summary/weekly"
    assert kw["params"] == {"startDate": "2025-11-29", "endDate": "2026-11-27"}
    g.get_weekly_calorie_summary()
    assert _last(rec)[2]["params"]["endDate"] == "2026-12-04"


def test_ranges_reject_reversed_dates(api):
    g, _ = api
    with pytest.raises(ValueError):
        g.get_nutrition_meals_range("2026-11-27", "2026-11-01")


# --- reference data ----------------------------------------------------------


def test_metadata(api):
    g, rec = api
    g.get_nutrition_metadata("default_meals")
    _, path, kw = _last(rec)
    assert path == f"{_N}/metadata"
    assert kw["params"] == {"metadataType": "DEFAULT_MEALS"}
    with pytest.raises(ValueError):
        g.get_nutrition_metadata("EVERYTHING")


def test_countries_languages_and_serving_units(api):
    g, rec = api
    g.get_nutrition_countries_and_languages()
    assert _last(rec)[1] == f"{_N}/metadata/countriesAndLanguages"
    g.get_custom_food_serving_units()
    assert _last(rec)[1] == f"{_N}/metadata/customFoodServingUnits"


def test_micronutrient_guidance(api):
    g, rec = api
    g.get_micronutrient_guidance(35, "male")
    _, path, kw = _last(rec)
    assert path == f"{_N}/metadata/micronutrients/guidance"
    assert kw["params"] == {"age": 35, "gender": "MALE", "isPregnant": "false"}


@pytest.mark.parametrize(("age", "gender"), [(0, "MALE"), (131, "MALE"), (30, "X")])
def test_micronutrient_guidance_rejects_bad_input(api, age, gender):
    g, _ = api
    with pytest.raises(ValueError):
        g.get_micronutrient_guidance(age, gender)


@pytest.mark.parametrize(
    "kwargs", [{"region_code": "USA"}, {"language_code": "english"}]
)
def test_passed_locale_is_checked_before_the_settings_are_read(api, kwargs):
    g, rec = api
    with pytest.raises(ValueError):
        g.search_foods("rice", **kwargs)
    assert rec.calls == []


def test_a_passed_region_is_tidied_and_joined_with_the_saved_language(api):
    g, rec = api
    g.search_foods("rice", region_code=" us ")
    params = _last(rec)[2]["params"]
    assert (params["regionCode"], params["languageCode"]) == ("US", "pt-PT")


# --- writes ------------------------------------------------------------------


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body
        self.content = b"" if body is None else b"x"

    def json(self):
        return self._body


class _Unreadable(_Resp):
    def json(self):
        raise ValueError("Expecting value: line 1 column 401 (char 401)")


class _Client:
    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []

    def _record(self, method, path, kw):
        self.calls.append((method, path, kw))
        if kw.get("api"):
            return {"ok": True}
        if (method, path) == ("POST", f"{_N}/recipes"):
            # Garmin answers a recipe create with the new recipe.
            return _Resp(200, {"recipeId": 28493, "foodId": "new-recipe"})
        return _Resp(204)

    def put(self, _domain, path, **kw):
        return self._record("PUT", path, kw)

    def post(self, _domain, path, **kw):
        return self._record("POST", path, kw)

    def delete(self, _domain, path, **kw):
        return self._record("DELETE", path, kw)

    def patch(self, _domain, path, **kw):
        return self._record("PATCH", path, kw)


_DAY_LOG = {
    "mealDate": "2026-12-04",
    "mealDetails": [
        {
            "meal": {"mealId": 11},
            "loggedFoods": [
                {
                    "logId": "aaa111",
                    "logTimestamp": "2026-12-04T08:00:00.000Z",
                    "logCategory": "REGULAR_LOG",
                    "mealTime": "08:00:00",
                    "mealId": 11,
                    "servingQty": 2.0,
                    "foodMetaData": {
                        "foodId": "3291590",
                        "source": "FATSECRET",
                        "regionCode": "PT",
                        "languageCode": "pt-PT",
                    },
                    "nutritionContent": {"servingId": "3202246"},
                },
                {
                    "logId": "bbb222",
                    "logTimestamp": "2026-12-04T09:00:00.000Z",
                    "logCategory": "QUICK_ADD",
                    "mealTime": "09:00:00",
                    "mealId": 11,
                },
            ],
        }
    ],
}


@pytest.fixture
def wapi(api, monkeypatch):
    g, rec = api
    client = _Client()
    monkeypatch.setattr(g, "client", client)
    monkeypatch.setattr(
        g, "now", lambda: __import__("datetime").datetime(2026, 12, 4, 13, 45, 7)
    )
    rec.responses[f"{_N}/food/logs/"] = _DAY_LOG
    return g, rec, client


def test_log_food_sends_one_add_item(wapi):
    g, _, client = wapi
    g.log_food("2026-12-04", 11, 3291590, "3202246", servings=1.5)
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/food/logs")
    body = kw["json"]
    assert body["mealDate"] == "2026-12-04"
    (item,) = body["foodLogItems"]
    assert item["logTimestamp"].endswith("Z")
    assert {k: v for k, v in item.items() if k != "logTimestamp"} == {
        "logId": None,
        "logSource": "GCW",
        "logCategory": "REGULAR_LOG",
        "mealTime": "13:45:07",
        "action": "ADD",
        "mealId": 11,
        "foodId": "3291590",
        "servingId": "3202246",
        "source": "FATSECRET",
        "regionCode": "PT",
        "languageCode": "pt-PT",
        "servingQty": 1.5,
        "customMealId": None,
    }


@pytest.mark.parametrize(
    "kwargs",
    [
        {"servings": 0},
        {"servings": -1},
        {"servings": float("nan")},
        {"source": "MFP"},
        {"meal_time": "25:00"},
        {"meal_time": "8am"},
    ],
)
def test_log_food_rejects_bad_input(wapi, kwargs):
    g, _, client = wapi
    with pytest.raises(ValueError):
        g.log_food("2026-12-04", 11, "1", "2", **kwargs)
    assert not client.calls


def test_log_food_meal_time_is_padded(wapi):
    g, _, client = wapi
    g.log_food("2026-12-04", 11, "1", "2", meal_time="07:05")
    assert client.calls[-1][2]["json"]["foodLogItems"][0]["mealTime"] == "07:05:00"


def test_update_food_log_keeps_other_fields(wapi):
    g, _, client = wapi
    g.update_food_log("2026-12-04", "aaa111", servings=3)
    (item,) = client.calls[-1][2]["json"]["foodLogItems"]
    assert item["action"] == "UPDATE"
    assert item["logId"] == "aaa111"
    assert item["servingQty"] == 3.0
    assert item["servingId"] == "3202246"
    assert item["foodId"] == "3291590"
    assert item["mealTime"] == "08:00:00"
    assert item["logTimestamp"] == "2026-12-04T08:00:00.000Z"


def test_update_food_log_needs_a_change_and_a_known_id(wapi):
    g, _, client = wapi
    with pytest.raises(ValueError, match="nothing"):
        g.update_food_log("2026-12-04", "aaa111")
    with pytest.raises(ValueError, match="no logged food"):
        g.update_food_log("2026-12-04", "zzz", servings=1)
    assert not client.calls


def test_delete_food_logs(wapi):
    g, _, client = wapi
    assert g.delete_food_logs("2026-12-04", "aaa111") is None
    method, path, kw = client.calls[-1]
    assert (method, path) == ("DELETE", f"{_N}/food/logs/2026-12-04")
    assert kw["json"] == {"logIds": ["aaa111"]}
    with pytest.raises(ValueError):
        g.delete_food_logs("2026-12-04", [])


def test_quick_add(wapi):
    g, _, client = wapi
    g.quick_add_food("2026-12-04", 11, 250, name=" Snack ", protein=10)
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/food/logs/quickAdd")
    (item,) = kw["json"]["quickAddItems"]
    assert kw["json"]["mealDate"] == "2026-12-04"
    assert item["name"] == "Snack"
    assert item["logCategory"] == "QUICK_ADD"
    assert item["calories"] == 250
    assert item["protein"] == 10.0
    assert item["carbs"] is None
    with pytest.raises(ValueError):
        g.quick_add_food("2026-12-04", 11, -5)


def test_copy_food_logs_reads_meal_times(wapi):
    g, _, client = wapi
    g.copy_food_logs("2026-12-04", ["2026-12-05", "2026-12-06"], ["aaa111", "bbb222"])
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/food/logs/bulk")
    body = kw["json"]
    assert body["action"] == "COPY"
    assert body["from"] == "2026-12-04"
    assert body["to"] == ["2026-12-05", "2026-12-06"]
    assert [i["mealTime"] for i in body["foodLogItems"]] == ["08:00:00", "09:00:00"]
    assert [i["logCategory"] for i in body["foodLogItems"]] == [
        "REGULAR_LOG",
        "QUICK_ADD",
    ]
    # Garmin needs a target meal even when it doesn't change.
    assert body["targetMealId"] == 11
    assert "targetMealTime" not in body


def test_copy_food_logs_sends_one_request_per_meal(wapi):
    import copy

    g, rec, client = wapi
    log = copy.deepcopy(_DAY_LOG)
    rec.responses[f"{_N}/food/logs/"] = log
    for node in _walk(log):
        if node.get("logId") == "bbb222":
            node["mealId"] = 12
    g.copy_food_logs("2026-12-04", "2026-12-05", ["aaa111", "bbb222"])
    bodies = [c[2]["json"] for c in client.calls]
    assert [
        (b["targetMealId"], [i["logId"] for i in b["foodLogItems"]]) for b in bodies
    ] == [
        (11, ["aaa111"]),
        (12, ["bbb222"]),
    ]


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_move_food_logs_to_another_meal(wapi):
    g, _, client = wapi
    g.move_food_logs("2026-12-04", "2026-12-04", "aaa111", target_meal_id=12)
    body = client.calls[-1][2]["json"]
    assert body["action"] == "MOVE"
    assert body["to"] == ["2026-12-04"]
    assert body["targetMealId"] == 12
    assert len(client.calls) == 1


def test_recognize_food_image(wapi, tmp_path):
    g, _, client = wapi
    photo = tmp_path / "lunch.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    g.recognize_food_image(photo)
    method, path, kw = client.calls[-1]
    assert (method, path) == ("POST", f"{_N}/food/search/image-recognition")
    assert kw["json"] == {"imageB64": "/9j/", **_SETTINGS}
    assert "files" not in kw


def test_recognize_food_image_rejects_other_files(wapi, tmp_path):
    from garminconnect import GarminConnectInvalidFileFormatError

    g, _, _ = wapi
    with pytest.raises(GarminConnectInvalidFileFormatError):
        g.recognize_food_image(tmp_path / "lunch.gif")
    with pytest.raises(FileNotFoundError):
        g.recognize_food_image(tmp_path / "missing.png")
    png = tmp_path / "lunch.png"
    png.write_bytes(b"\x89PNG")
    with pytest.raises(GarminConnectInvalidFileFormatError, match="JPEG"):
        g.recognize_food_image(png)


def test_update_nutrition_meals_changes_one_meal(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/meals/"] = {
        "meals": [
            {"mealId": 11, "mealName": "BREAKFAST", "startTime": "07:00:00"},
            {"mealId": 12, "mealName": "LUNCH", "startTime": "12:00:00"},
        ],
        "dailyTimelineStartTime": "05:00:00",
        "dailyTimelineEndTime": "23:00:00",
        "dailyViewType": "MEALS",
    }
    g.update_nutrition_meals("2026-12-04", {"11": {"startTime": "07:30:00"}})
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/meals/2026-12-04")
    body = kw["json"]
    assert body["meals"][0]["startTime"] == "07:30:00"
    assert body["meals"][1] == {
        "mealId": 12,
        "mealName": "LUNCH",
        "startTime": "12:00:00",
    }
    assert body["handleFutureLoggedFoodDeletion"] is False
    assert body["dailyViewType"] == "MEALS"
    with pytest.raises(ValueError, match="no meal"):
        g.update_nutrition_meals("2026-12-04", {99: {"enabled": False}})


def test_update_nutrition_settings_merges(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    g.update_nutrition_settings("2026-12-04", {"calorieGoal": 2400})
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/settings/2026-12-04")
    assert kw["json"] == {"calorieGoal": 2400, **_SETTINGS}
    assert kw["params"] == {"handleFutureLoggedFoodDeletion": "false"}


def test_update_nutrition_settings_leaves_micronutrients_out(wapi):
    g, rec, client = wapi
    micro = {"isTrackingEnabled": True, "micronutrients": []}
    rec.responses[f"{_N}/settings/"] = {**_SETTINGS, "micronutrientsSettings": micro}
    g.update_nutrition_settings("2026-12-04", {"calorieGoal": 2400})
    assert "micronutrientsSettings" not in client.calls[-1][2]["json"]
    sent = len(client.calls)
    with pytest.raises(ValueError, match="update_nutrient_goals"):
        g.update_nutrition_settings("2026-12-04", {"micronutrientsSettings": micro})
    assert len(client.calls) == sent


# --- other nutrient goals ------------------------------------------------------

_PROFILE = "/userprofile-service/userprofile/user-settings"


def _nutrient(name, key, unit, order, goal=None, enabled=False):
    entry = {"name": name, "key": key, "unit": unit, "enabled": enabled}
    if goal is not None:
        entry["goalValue"] = goal
    return entry | {"displayOrder": order}


def _micro(tracking=True):
    """The block as Garmin returns it: hidden nutrients have no goal."""
    return {
        "isTrackingEnabled": tracking,
        "micronutrients": [
            _nutrient("Fiber", "fiber", "g", 0, 32.0, True),
            _nutrient("Added Sugar", "addedSugars", "g", 1, 57.0, True),
            _nutrient("Saturated Fat", "saturatedFat", "g", 2, 25.0, True),
            _nutrient("Iron", "iron", "mg", 3),
            _nutrient("Vitamin A", "vitaminA", "mcg", 4),
            _nutrient("Vitamin D", "vitaminD", "mcg", 5),
            _nutrient("Calcium", "calcium", "mg", 6),
        ],
    }


_GUIDANCE = [
    _nutrient("Fiber", "fiber", "g", 0, 38.0, True),
    _nutrient("Added Sugar", "addedSugars", "g", 1, 36.0, True),
    _nutrient("Saturated Fat", "saturatedFat", "g", 2, 22.0, True),
    _nutrient("Iron", "iron", "mg", 3, 8.0),
    _nutrient("Vitamin A", "vitaminA", "mcg", 4, 900.0),
    _nutrient("Vitamin D", "vitaminD", "mcg", 5, 15.0),
    _nutrient("Calcium", "calcium", "mg", 6, 1000.0),
]


@pytest.fixture
def napi(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {
        "calorieGoal": 2280,
        "macroGoals": {"carbs": 224.0, "fat": 76.0, "protein": 175.0},
        **_SETTINGS,
        "dailyTimelineStartTime": "07:00:00",
        "effectiveDate": "2026-11-30",
        "dailyViewType": "CLASSICAL_VIEW",
        "micronutrientsSettings": _micro(),
    }
    rec.responses[f"{_N}/metadata/micronutrients/guidance"] = _GUIDANCE
    rec.responses[_PROFILE] = {
        "userData": {"gender": "MALE", "birthDate": "1990-12-05"}
    }
    return g, rec, client


def _sent_nutrients(client):
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/settings/2026-12-04")
    assert kw["params"] == {"handleFutureLoggedFoodDeletion": "false"}
    # Without it Garmin answers 200 but keeps the old goals.
    assert kw["headers"] == {"version": "2"}
    block = kw["json"]["micronutrientsSettings"]
    return block, {e["key"]: e for e in block["micronutrients"]}


def test_nutrient_goals_change_one_goal_and_keep_the_rest(napi):
    g, _rec, client = napi
    g.update_nutrient_goals("2026-12-04", goals={"fiber": 35})
    block, sent = _sent_nutrients(client)
    body = client.calls[-1][2]["json"]
    # The other settings go back as the web app sends them.
    assert body["calorieGoal"] == 2280
    assert body["macroGoals"] == {"carbs": 224.0, "fat": 76.0, "protein": 175.0}
    assert body["regionCode"] == "PT"
    assert body["dailyTimelineStartTime"] is None
    assert body["activityLevel"] is None
    assert "effectiveDate" not in body
    assert "dailyViewType" not in body
    assert block["isTrackingEnabled"] is True
    assert sent["fiber"] == {
        "name": "Fiber",
        "key": "fiber",
        "unit": "g",
        "goalValue": 35.0,
        "enabled": True,
        "displayOrder": 0,
    }
    assert sent["addedSugars"]["goalValue"] == 57.0
    assert sent["saturatedFat"]["goalValue"] == 25.0
    assert [e["key"] for e in block["micronutrients"]] == [
        "fiber",
        "addedSugars",
        "saturatedFat",
        "iron",
        "vitaminA",
        "vitaminD",
        "calcium",
    ]


def test_nutrient_goals_fill_hidden_goals_from_guidance(napi):
    # The web app sends a goal for every nutrient; Garmin's settings have none
    # for hidden ones, so each gets the goal Garmin suggests for the user.
    g, rec, client = napi
    g.update_nutrient_goals("2026-12-04", goals={"fiber": 35})
    _, sent = _sent_nutrients(client)
    assert {k: e["goalValue"] for k, e in sent.items()} == {
        "fiber": 35.0,
        "addedSugars": 57.0,
        "saturatedFat": 25.0,
        "iron": 8.0,
        "vitaminA": 900.0,
        "vitaminD": 15.0,
        "calcium": 1000.0,
    }
    assert all(e["enabled"] is False for k, e in sent.items() if k in {"iron"})
    guidance = next(c for c in rec.calls if c[1].endswith("/guidance"))
    # Born 1990-12-05: still 35 on 2026-12-04.
    assert guidance[2]["params"] == {
        "age": 35,
        "gender": "MALE",
        "isPregnant": "false",
    }


def test_nutrient_goals_given_for_hidden_ones_skip_the_guidance(napi):
    g, rec, client = napi
    hidden = {"iron": 9, "vitaminA": 800, "vitaminD": 20, "calcium": 1200}
    g.update_nutrient_goals("2026-12-04", goals=hidden)
    _, sent = _sent_nutrients(client)
    assert sent["iron"]["goalValue"] == 9.0
    assert sent["calcium"]["goalValue"] == 1200.0
    assert not any(c[1].endswith("/guidance") or c[1] == _PROFILE for c in rec.calls)


def test_nutrient_goals_set_what_is_shown_and_its_order(napi):
    g, _, client = napi
    g.update_nutrient_goals("2026-12-04", shown=["iron", "fiber"])
    block, sent = _sent_nutrients(client)
    assert [(e["key"], e["enabled"]) for e in block["micronutrients"]] == [
        ("iron", True),
        ("fiber", True),
        ("addedSugars", False),
        ("saturatedFat", False),
        ("vitaminA", False),
        ("vitaminD", False),
        ("calcium", False),
    ]
    assert [e["displayOrder"] for e in block["micronutrients"]] == list(range(7))
    assert sent["addedSugars"]["goalValue"] == 57.0  # hidden, goal kept


def test_nutrient_goals_turn_tracking_off(napi):
    g, _, client = napi
    g.update_nutrient_goals("2026-12-04", tracking=False)
    block, sent = _sent_nutrients(client)
    assert block["isTrackingEnabled"] is False
    assert sent["fiber"]["enabled"] is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"goals": {}, "shown": None},
        {"goals": {"sodium": 2000}},
        {"goals": {"fiber": 0}},
        {"goals": {"fiber": -1}},
        {"goals": {"fiber": True}},
        {"goals": {"fiber": float("nan")}},
        {"goals": {"fiber": 1e9}},
        {"goals": [("fiber", 30)]},
        {"shown": ["fiber"]},
        {"shown": ["fiber", "iron", "calcium", "vitaminD"]},
        {"shown": ["fiber", "fiber"]},
        {"shown": "fiber"},
        {"shown": ["fiber", "potassium"]},
        {"tracking": "yes"},
    ],
)
def test_nutrient_goals_reject_bad_input_before_sending(napi, kwargs):
    g, rec, client = napi
    reads = len(rec.calls)
    with pytest.raises(ValueError):
        g.update_nutrient_goals("2026-12-04", **kwargs)
    assert client.calls == []
    assert len(rec.calls) == reads


def test_nutrient_goals_need_two_or_three_shown_when_tracking(napi):
    g, rec, client = napi
    micro = _micro(tracking=False)
    for entry in micro["micronutrients"]:
        entry["enabled"] = False
    rec.responses[f"{_N}/settings/"] = {**_SETTINGS, "micronutrientsSettings": micro}
    with pytest.raises(ValueError, match="0 nutrients are shown"):
        g.update_nutrient_goals("2026-12-04", tracking=True)
    g.update_nutrient_goals("2026-12-04", tracking=True, shown=["fiber", "iron"])
    block, _ = _sent_nutrients(client)
    assert block["isTrackingEnabled"] is True


def test_nutrient_goals_without_a_profile_ask_for_the_hidden_goals(napi):
    g, rec, client = napi
    rec.responses[_PROFILE] = {"userData": {}}
    with pytest.raises(ValueError, match="give them in goals"):
        g.update_nutrient_goals("2026-12-04", goals={"fiber": 30})
    assert client.calls == []


def test_nutrient_goals_refuse_a_nutrient_the_settings_lack(napi):
    g, rec, client = napi
    micro = _micro()
    micro["micronutrients"] = micro["micronutrients"][:3]
    rec.responses[f"{_N}/settings/"] = {**_SETTINGS, "micronutrientsSettings": micro}
    for kwargs in ({"goals": {"calcium": 1200}}, {"shown": ["fiber", "calcium"]}):
        with pytest.raises(ValueError, match="calcium"):
            g.update_nutrient_goals("2026-12-04", **kwargs)
    assert client.calls == []


def test_nutrient_goals_keep_a_missing_tracking_flag(napi):
    g, rec, client = napi
    micro = _micro()
    del micro["isTrackingEnabled"]
    rec.responses[f"{_N}/settings/"] = {**_SETTINGS, "micronutrientsSettings": micro}
    g.update_nutrient_goals("2026-12-04", goals={"fiber": 30})
    block, _ = _sent_nutrients(client)
    assert block["isTrackingEnabled"] is None


@pytest.mark.parametrize("born", ["1800-01-01", "not a date"])
def test_nutrient_goals_with_an_odd_birth_date_ask_for_the_goals(napi, born):
    g, rec, client = napi
    rec.responses[_PROFILE] = {"userData": {"gender": "MALE", "birthDate": born}}
    with pytest.raises(ValueError, match="in goals"):
        g.update_nutrient_goals("2026-12-04", goals={"fiber": 30})
    assert client.calls == []


def test_nutrient_goals_refuse_settings_without_the_block(napi):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = napi
    rec.responses[f"{_N}/settings/"] = dict(_SETTINGS)
    with pytest.raises(GarminConnectConnectionError, match="no other-nutrient"):
        g.update_nutrient_goals("2026-12-04", goals={"fiber": 30})
    bad = _micro()
    bad["micronutrients"].append({"key": "sodium", "goalValue": 2300.0})
    rec.responses[f"{_N}/settings/"] = {**_SETTINGS, "micronutrientsSettings": bad}
    with pytest.raises(GarminConnectConnectionError, match="sodium"):
        g.update_nutrient_goals("2026-12-04", goals={"fiber": 30})
    assert client.calls == []


def test_nutrient_goals_wait_after_an_unanswered_settings_write(napi):
    import requests

    from garminconnect import GarminConnectConnectionError

    g, _, client = napi

    def timeout(*args, **kwargs):
        raise requests.exceptions.Timeout("no answer")

    client.put = timeout
    with pytest.raises(requests.exceptions.Timeout):
        g.update_nutrient_goals("2026-12-04", goals={"fiber": 30})
    with pytest.raises(GarminConnectConnectionError, match="may still be saved"):
        g.update_nutrition_settings("2026-12-04", {"calorieGoal": 2300})


def test_calculate_goals(wapi):
    g, _, client = wapi
    g.calculate_nutrition_goals(
        "loss",
        current_weight_grams=80000,
        target_weight_grams=75000,
        weight_change_rate_grams=250,
        activity_level="moderately_active",
        macro_percentages={"carbs": 40, "fat": 30, "protein": 30},
    )
    method, path, kw = client.calls[-1]
    assert (method, path) == ("POST", f"{_N}/settings/calculateGoals")
    assert kw["json"]["weightChangeType"] == "LOSS"
    assert kw["json"]["activityLevel"] == "MODERATELY_ACTIVE"
    assert kw["json"]["currentWeight"] == 80000.0
    assert kw["json"]["asOfDate"] == "2026-12-04"
    assert kw["json"]["macroPercentages"] == {
        "carbs": 40.0,
        "fat": 30.0,
        "protein": 30.0,
    }
    calls = len(client.calls)
    for args, kwargs in [
        (("shrink", 80000, 75000), {"activity_level": "SEDENTARY"}),
        (("LOSS", 0, 75000), {"activity_level": "SEDENTARY"}),
        (("LOSS", 80000, 75000), {}),
        (("LOSS", 80000, 75000), {"activity_level": "couch"}),
        (("LOSS", 80000, 75000), {"active_daily_calories": 0}),
        (
            ("LOSS", 80000, 75000),
            {"activity_level": "SEDENTARY", "macro_percentages": {"sugar": 10}},
        ),
    ]:
        with pytest.raises(ValueError):
            g.calculate_nutrition_goals(*args, **kwargs)
    assert len(client.calls) == calls
    g.calculate_nutrition_goals("GAIN", 70000, 72000, active_daily_calories=500)
    assert client.calls[-1][2]["json"]["activeDailyCalories"] == 500.0


# --- review fixes ------------------------------------------------------------


def test_bulk_failure_part_way_names_what_was_applied(wapi, monkeypatch):
    import copy

    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    log = copy.deepcopy(_DAY_LOG)
    rec.responses[f"{_N}/food/logs/"] = log
    for node in _walk(log):
        if node.get("logId") == "bbb222":
            node["mealId"] = 12
    calls = []

    def put(_domain, path, **kw):
        calls.append(kw["json"]["targetMealId"])
        if len(calls) == 2:
            raise GarminConnectConnectionError("API Error 400")
        return _Resp(204)

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError) as info:
        g.move_food_logs("2026-12-04", "2026-12-05", ["aaa111", "bbb222"])
    message = str(info.value)
    assert "applied: ['aaa111']" in message
    # A move takes entries off the first day and adds them to the second.
    assert (
        "not confirmed, check 2026-12-04 and 2026-12-05 before retrying: ['bbb222']"
        in message
    )


def test_copy_food_logs_drops_repeated_days(wapi):
    g, _, client = wapi
    g.copy_food_logs("2026-12-04", ["2026-12-05", "2026-12-05"], "aaa111")
    assert client.calls[-1][2]["json"]["to"] == ["2026-12-05"]


def test_update_food_log_refuses_a_quick_add(wapi):
    g, _, client = wapi
    with pytest.raises(ValueError, match="quick add"):
        g.update_food_log("2026-12-04", "bbb222", servings=2)
    assert client.calls == []


def test_update_nutrition_meals_checks_times(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "startTime": "07:00:00"}]}
    g.update_nutrition_meals("2026-12-04", {11: {"endTime": "09:30"}})
    assert client.calls[-1][2]["json"]["meals"][0]["endTime"] == "09:30:00"
    with pytest.raises(ValueError, match="HH:MM"):
        g.update_nutrition_meals("2026-12-04", {11: {"startTime": "25:99"}})


@pytest.mark.parametrize("given", [True, 12, "11", 11.0])
def test_update_nutrition_meals_refuses_another_meal_id(wapi, given):
    g, rec, client = wapi
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 1}, {"mealId": 11}]}
    key = 1 if given is True else 11
    with pytest.raises(ValueError, match="mealId cannot be changed"):
        g.update_nutrition_meals(
            "2026-12-04", {key: {"mealId": given, "enabled": False}}
        )
    assert client.calls == []


def test_update_nutrition_meals_sends_the_stored_meal_id(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 1, "startTime": "07:00:00"}]}
    g.update_nutrition_meals("2026-12-04", {1: {"mealId": 1, "startTime": "07:30"}})
    meal = client.calls[-1][2]["json"]["meals"][0]
    assert meal == {"mealId": 1, "startTime": "07:30:00"}
    assert type(meal["mealId"]) is int
    with pytest.raises(ValueError, match="change a field"):
        g.update_nutrition_meals("2026-12-04", {1: {"mealId": 1}})


def test_large_images_are_refused(wapi, tmp_path, monkeypatch):
    from garminconnect.api import nutrition

    g, _, client = wapi
    monkeypatch.setattr(nutrition, "_MAX_IMAGE_BYTES", 2)
    photo = tmp_path / "lunch.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    with pytest.raises(ValueError, match="larger than"):
        g.recognize_food_image(photo)
    assert client.calls == []


def test_bulk_error_tells_rejected_from_unconfirmed(wapi, monkeypatch):
    import copy

    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    log = copy.deepcopy(_DAY_LOG)
    rec.responses[f"{_N}/food/logs/"] = log
    for node in _walk(log):
        if node.get("logId") == "bbb222":
            node["mealId"] = 12

    def put(_domain, path, **kw):
        if kw["json"]["targetMealId"] == 12:
            err = GarminConnectConnectionError("API Error 400")
            err.response = _Resp(400)
            raise err
        return _Resp(204)

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError) as info:
        g.copy_food_logs("2026-12-04", "2026-12-05", ["aaa111", "bbb222"])
    message = str(info.value)
    assert "applied: ['aaa111']" in message
    assert "rejected: ['bbb222']" in message
    assert info.value.response.status_code == 400
    assert info.value.__cause__.response is info.value.response
    assert "not confirmed" not in message
    (note,) = info.value.__notes__
    assert "applied: ['aaa111']" in note and "rejected: ['bbb222']" in note


def test_bulk_first_failure_keeps_the_original_error(wapi, monkeypatch):
    import copy

    from garminconnect import GarminConnectNotFoundError

    g, rec, client = wapi
    log = copy.deepcopy(_DAY_LOG)
    rec.responses[f"{_N}/food/logs/"] = log
    for node in _walk(log):
        if node.get("logId") == "bbb222":
            node["mealId"] = 12
    err = GarminConnectNotFoundError("API Error 404")
    sent = []

    def put(_domain, path, **kw):
        sent.append(kw["json"]["targetMealId"])
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectNotFoundError) as info:
        g.copy_food_logs("2026-12-04", "2026-12-05", ["aaa111", "bbb222"])
    assert info.value is err
    assert sent == [11]
    (note,) = err.__notes__
    assert "rejected: ['aaa111']" in note
    assert "not sent: ['bbb222']" in note


def test_update_nutrition_meals_rejects_the_same_meal_twice(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11}]}
    with pytest.raises(ValueError, match="more than once"):
        g.update_nutrition_meals(
            "2026-12-04", {11: {"enabled": False}, "11": {"startTime": "07:00"}}
        )
    assert client.calls == []


def test_bulk_reports_success_when_only_the_last_response_is_unreadable(
    wapi, monkeypatch
):
    import copy

    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    log = copy.deepcopy(_DAY_LOG)
    rec.responses[f"{_N}/food/logs/"] = log
    for node in _walk(log):
        if node.get("logId") == "bbb222":
            node["mealId"] = 12

    class _Garbled(_Resp):
        def json(self):
            raise ValueError("not JSON")

    sent = []

    def put(_domain, path, **kw):
        sent.append(kw["json"]["targetMealId"])
        return _Garbled(200, "x")

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(
        GarminConnectConnectionError, match="applied all log ids"
    ) as info:
        g.copy_food_logs("2026-12-04", "2026-12-05", ["aaa111", "bbb222"])
    assert sent == [11, 12]
    assert info.value.__notes__ == [
        "COPY applied all log ids ['aaa111', 'bbb222']: check 2026-12-05 before "
        "retrying."
    ]


@pytest.mark.parametrize("change", [None, {}, {"startTime": None}, {"endTime": None}])
def test_update_nutrition_meals_rejects_empty_changes_and_times(wapi, change):
    g, rec, client = wapi
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "startTime": "07:00:00"}]}
    with pytest.raises(ValueError):
        g.update_nutrition_meals("2026-12-04", {11: change})
    assert client.calls == []
    assert rec.calls == []


def test_repeated_log_ids_are_sent_once(wapi):
    g, _, client = wapi
    g.delete_food_logs("2026-12-04", ["aaa111", " aaa111", "aaa111"])
    assert client.calls[-1][2]["json"] == {"logIds": ["aaa111"]}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"meal_time": "1٢:30"},
        {"food_id": "-1"},
        {"food_id": "--"},
        {"servings": 10**400},
    ],
)
def test_log_food_checks_arguments_before_any_request(wapi, kwargs):
    g, rec, client = wapi
    args = {"food_id": "1", "serving_id": "2", "servings": 1.0, **kwargs}
    with pytest.raises(ValueError):
        g.log_food(
            "2026-12-04", 11, args.pop("food_id"), args.pop("serving_id"), **args
        )
    assert rec.calls == []
    assert client.calls == []


@pytest.mark.parametrize(
    "kwargs",
    [{"servings": 0}, {"serving_id": "--"}, {"meal_id": 0}, {"meal_time": "7:3"}],
)
def test_update_food_log_checks_changes_before_reading_the_day(wapi, kwargs):
    g, rec, client = wapi
    with pytest.raises(ValueError):
        g.update_food_log("2026-12-04", "aaa111", **kwargs)
    assert rec.calls == []
    assert client.calls == []


def test_update_food_log_takes_one_log_id(wapi):
    g, rec, _ = wapi
    with pytest.raises(ValueError, match="one log id"):
        g.update_food_log("2026-12-04", ["aaa111", "bbb222"], servings=2)
    assert rec.calls == []


def test_one_meal_timeout_says_it_may_have_been_applied(wapi, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi
    err = GarminConnectConnectionError("timed out")

    def put(_domain, path, **kw):
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError) as info:
        g.copy_food_logs("2026-12-04", ["2026-12-05", "2026-12-06"], "aaa111")
    assert info.value is err
    (note,) = err.__notes__
    # Every day the copy may have reached is named.
    assert (
        "not confirmed, check 2026-12-05 and 2026-12-06 before retrying: ['aaa111']"
        in note
    )


def test_one_meal_rejection_keeps_a_plain_error(wapi, monkeypatch):
    from garminconnect import GarminConnectNotFoundError

    g, _, client = wapi
    err = GarminConnectNotFoundError("API Error 404")

    def put(_domain, path, **kw):
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectNotFoundError):
        g.copy_food_logs("2026-12-04", "2026-12-05", "aaa111")
    assert not getattr(err, "__notes__", None)


def test_one_meal_unreadable_response_says_it_was_applied(wapi, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi

    class _Garbled(_Resp):
        def json(self):
            raise ValueError("not JSON")

    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Garbled(200, "x"))
    with pytest.raises(GarminConnectConnectionError, match="applied all log ids"):
        g.copy_food_logs("2026-12-04", "2026-12-05", "aaa111")


@pytest.mark.parametrize("fails", [False, True])
def test_a_search_during_a_settings_write_is_not_reused(wapi, monkeypatch, fails):
    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    new_settings = {"calorieGoal": 2000, "regionCode": "US", "languageCode": "en-US"}

    def put(*_a, **_kw):
        # A search runs while Garmin still shows the old settings...
        g.search_foods("rice")
        assert _last(rec)[2]["params"]["regionCode"] == "PT"
        # ...then the write takes effect.
        rec.responses[f"{_N}/settings/"] = new_settings
        if fails:
            raise RuntimeError("no answer")
        return _Resp(204)

    monkeypatch.setattr(client, "put", put)
    if fails:
        with pytest.raises(RuntimeError):
            g.update_nutrition_settings("2026-12-04", {"regionCode": "US"})
    else:
        g.update_nutrition_settings("2026-12-04", {"regionCode": "US"})
    g.search_foods("rice")
    params = _last(rec)[2]["params"]
    assert (params["regionCode"], params["languageCode"]) == ("US", "en-US")


def test_demo_labels_tell_quick_adds_apart():
    # Load only the label helper from the source, so demo.py isn't imported.
    import ast
    from pathlib import Path

    source = (Path(__file__).parent.parent / "demo.py").read_text(encoding="utf-8")
    wanted = [
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "_food_label"
    ]
    namespace: dict = {}
    exec(compile(ast.Module(wanted, []), "demo.py", "exec"), namespace)  # noqa: S102
    label = namespace["_food_label"]
    small = {
        "logId": "q1",
        "mealTime": "09:00:00",
        "nutritionContent": {"calories": 100},
    }
    big = {**small, "logId": "q2", "nutritionContent": {"calories": 500}}
    assert label(small) != label(big)
    assert "100 kcal" in label(small)
    assert "500 kcal" in label(big)


def test_an_unreadable_food_log_answer_says_the_write_went_through(wapi, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi

    class Garbled:
        status_code = 200
        content = b"<html>"

        def json(self):
            raise ValueError("Expecting value: line 1 column 401 (char 401)")

    monkeypatch.setattr(client, "put", lambda *_a, **_kw: Garbled())
    with pytest.raises(
        GarminConnectConnectionError, match="accepted the food log"
    ) as info:
        g.log_food("2026-12-04", 11, 123, 456, region_code="US", language_code="en-US")
    # The warning is a note too, so the demo shows it even though the cause
    # mentions 401 and reads like an authentication error.
    assert info.value.__notes__ == [
        "Garmin accepted the food log write on 2026-12-04: check the day's log "
        "before retrying."
    ]


def test_an_unreadable_quick_add_answer_says_the_write_went_through(wapi, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi

    class Garbled:
        status_code = 200
        content = b"<html>"

        def json(self):
            raise ValueError("Expecting value")

    monkeypatch.setattr(client, "put", lambda *_a, **_kw: Garbled())
    with pytest.raises(GarminConnectConnectionError, match="accepted the food log"):
        g.quick_add_food("2026-12-04", 11, 250)


def _write_call(g, call):
    if call == "log":
        g.log_food("2026-12-04", 11, 123, 456, region_code="US", language_code="en-US")
    elif call == "quick add":
        g.quick_add_food("2026-12-04", 11, 250)
    elif call == "meals":
        g.update_nutrition_meals("2026-12-04", {11: {"mealName": "Breakfast"}})
    elif call == "update":
        g.update_food_log("2026-12-04", "aaa111", servings=2)
    else:
        g.update_nutrition_settings("2026-12-04", {"calorieGoal": 2100})


_WRITES = {
    "log": ("the food log write on 2026-12-04", "the day's log"),
    "quick add": ("the food log write on 2026-12-04", "the day's log"),
    "update": ("the food log write on 2026-12-04", "the day's log"),
    "meals": ("the meals from 2026-12-04", "the meals for 2026-12-04"),
    "settings": ("the settings from 2026-12-04", "the settings for 2026-12-04"),
}


@pytest.mark.parametrize(("status", "noted"), [(None, True), (503, True), (400, False)])
@pytest.mark.parametrize("call", list(_WRITES))
def test_a_write_without_a_definite_answer_may_have_been_saved(
    wapi, monkeypatch, call, status, noted
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "mealName": "B"}]}

    def put(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError, match="no answer") as info:
        _write_call(g, call)
    what, where = _WRITES[call]
    assert getattr(info.value, "__notes__", []) == (
        [f"Garmin may have applied {what}: check {where} before retrying."]
        if noted
        else []
    )


@pytest.mark.parametrize("call", ["meals", "settings"])
def test_an_unreadable_meals_or_settings_answer_says_the_version_was_saved(
    wapi, monkeypatch, call
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "mealName": "B"}]}
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Unreadable(200, "x"))
    what, where = _WRITES[call]
    with pytest.raises(
        GarminConnectConnectionError, match=f"accepted {what}, but .*could not be read"
    ) as info:
        _write_call(g, call)
    assert info.value.__notes__ == [
        f"Garmin accepted {what}: check {where} before retrying."
    ]


def test_empty_photos_are_refused(wapi, tmp_path):
    g, rec, client = wapi
    photo = tmp_path / "lunch.jpg"
    photo.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        g.recognize_food_image(photo)
    assert rec.calls == []
    assert client.calls == []


def test_logging_checks_a_passed_locale_before_the_meal_time(wapi, monkeypatch):
    g, rec, client = wapi

    def no_lookup():
        raise AssertionError("the default meal time was looked up")

    monkeypatch.setattr(g, "now", no_lookup)
    with pytest.raises(ValueError, match="region_code"):
        g.log_food("2026-12-04", 11, "1", "2", region_code="USA")
    assert rec.calls == []
    assert client.calls == []


@pytest.mark.parametrize("kwargs", [{"meal_id": 0}, {"carbs": -1}, {"fat": "lots"}])
def test_quick_add_checks_arguments_before_the_meal_time(wapi, monkeypatch, kwargs):
    g, _, client = wapi

    def no_lookup():
        raise AssertionError("the default meal time was looked up")

    monkeypatch.setattr(g, "now", no_lookup)
    args = {"meal_id": 11, **kwargs}
    with pytest.raises(ValueError):
        g.quick_add_food("2026-12-04", args.pop("meal_id"), 250, **args)


# --- custom foods, custom meals, favorites, photos ----------------------------

_FOOD = {
    "foodMetaData": {
        "foodId": "abc123",
        "foodName": "Porridge",
        "source": "GARMIN",
        "regionCode": "PT",
        "languageCode": "pt-PT",
    },
    "nutritionContents": [
        {"servingId": "s1", "servingUnit": "g", "numberOfUnits": 100.0, "calories": 370}
    ],
}
_MEAL = {
    "customMealId": 303246,
    "name": "Breakfast",
    "foods": [
        {
            "foodMetaData": {
                "foodId": "5388",
                "source": "FATSECRET",
                "regionCode": "PT",
                "languageCode": "pt-PT",
            },
            "nutritionContent": {"servingId": "9"},
            "servingQty": 2.0,
        },
        {
            "foodMetaData": {"foodId": "abc123", "source": "GARMIN"},
            "nutritionContents": [{"servingId": "s1"}],
        },
    ],
}


def test_custom_food_reads(api):
    g, rec = api
    g.get_custom_foods("oat", start=20, limit=10)
    path, params = rec.calls[-1][1], rec.calls[-1][2]["params"]
    assert path == f"{_N}/customFood"
    assert params == {
        "start": 20,
        "limit": 10,
        "includeContent": "true",
        "searchExpression": "oat",
    }
    g.get_custom_food("abc123")
    assert rec.calls[-1][2]["params"] == {"customFoodUuid": "abc123"}
    with pytest.raises(ValueError):
        g.get_custom_food("../x")


def _answer_writes(client, monkeypatch, body):
    """Make the stub client answer each write with ``body``, as a create is."""
    record = client._record

    def answer(method, path, kw):
        record(method, path, kw)
        return _Resp(200, body)

    monkeypatch.setattr(client, "_record", answer)


def test_create_custom_food(wapi, monkeypatch):
    g, _, client = wapi
    _answer_writes(client, monkeypatch, {"foodMetaData": {"foodId": "new-uuid"}})
    g.create_custom_food(
        " Porridge ", "g", 100, 370, {"protein": 13, "fat": 7}, brand_name="Mill"
    )
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/customFood")
    assert kw["json"] == {
        "foodMetaData": {
            "foodName": "Porridge",
            "foodType": "BRAND",
            "brandName": "Mill",
            **_SETTINGS,
        },
        "nutritionContents": [
            {
                "servingUnit": "g",
                "numberOfUnits": 100.0,
                "calories": 370.0,
                "protein": 13.0,
                "fat": 7.0,
            }
        ],
    }


@pytest.mark.parametrize(
    ("args", "kwargs"),
    [
        (("", "g", 100, 1), {}),
        (("Oats", "", 100, 1), {}),
        (("Oats", "g", 0, 1), {}),
        (("Oats", "g", 100, -1), {}),
        (("Oats", "g", 100, 1), {"nutrients": {"gluten": 1}}),
        (("Oats", "g", 100, 1), {"nutrients": {"fat": float("inf")}}),
    ],
)
def test_create_custom_food_rejects_bad_input(wapi, args, kwargs):
    g, _, client = wapi
    with pytest.raises(ValueError):
        g.create_custom_food(*args, **kwargs)
    assert not client.calls


def test_update_custom_food_keeps_other_fields(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/customFood"] = _FOOD
    g.update_custom_food("abc123", name="Oats", nutrients={"calories": 380, "fat": 6})
    body = client.calls[-1][2]["json"]
    assert body["foodMetaData"]["foodId"] == "abc123"
    assert body["foodMetaData"]["foodName"] == "Oats"
    assert body["nutritionContents"][0] == {
        "servingId": "s1",
        "servingUnit": "g",
        "numberOfUnits": 100.0,
        "calories": 380.0,
        "fat": 6.0,
    }
    assert _FOOD["nutritionContents"][0]["calories"] == 370
    with pytest.raises(ValueError, match="nothing"):
        g.update_custom_food("abc123")
    with pytest.raises(ValueError, match="no custom food"):
        g.update_custom_food("zzz", name="x")


def test_delete_custom_food(wapi):
    g, _, client = wapi
    assert g.delete_custom_food("abc123") is None
    assert client.calls[-1][:2] == ("DELETE", f"{_N}/customFood/abc123")


def test_create_custom_meal(wapi, monkeypatch):
    g, _, client = wapi
    _answer_writes(client, monkeypatch, {"customMealId": 303247})
    g.create_custom_meal(
        "Breakfast",
        [
            {"food_id": "5388", "serving_id": "9", "servings": 2},
            {"food_id": "abc123", "serving_id": "s1", "source": "garmin"},
        ],
    )
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/customMeal")
    meal = kw["json"]["customMeal"]
    assert meal["name"] == "Breakfast"
    assert meal["foods"][0] == {
        "foodMetaData": {"foodId": "5388", "source": "FATSECRET", **_SETTINGS},
        "nutritionContent": {"servingId": "9"},
        "servingQty": 2.0,
    }
    assert meal["foods"][1]["foodMetaData"]["source"] == "GARMIN"
    for foods in (
        [],
        [{"food_id": "1"}],
        [{"food_id": "1", "serving_id": "2", "source": "x"}],
    ):
        with pytest.raises(ValueError):
            g.create_custom_meal("Breakfast", foods)


def test_update_custom_meal_renames(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/customMeal"] = _MEAL
    g.update_custom_meal(303246, name="Lunch")
    assert rec.calls[-1][2]["params"] == {"customMealId": 303246}
    meal = client.calls[-1][2]["json"]["customMeal"]
    assert meal["name"] == "Lunch"
    assert meal["customMealId"] == 303246
    assert meal["foods"] == _MEAL["foods"]
    with pytest.raises(ValueError, match="nothing"):
        g.update_custom_meal(303246)


def test_log_custom_meal_logs_each_food(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/customMeal"] = _MEAL
    g.log_custom_meal("2026-12-04", 11, 303246, meal_time="08:30")
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/food/logs")
    items = kw["json"]["foodLogItems"]
    assert [(i["foodId"], i["servingId"], i["servingQty"]) for i in items] == [
        ("5388", "9", 2.0),
        ("abc123", "s1", 1),
    ]
    assert {i["customMealId"] for i in items} == {303246}
    assert {i["mealTime"] for i in items} == {"08:30:00"}
    assert items[1]["source"] == "GARMIN"
    assert items[1]["regionCode"] == "PT"


def test_delete_custom_meal(wapi):
    g, _, client = wapi
    g.delete_custom_meal("303246")
    assert client.calls[-1][:2] == ("DELETE", f"{_N}/customMeal/303246")
    with pytest.raises(ValueError):
        g.delete_custom_meal(0)


def test_favorites(wapi):
    g, rec, client = wapi
    g.get_nutrition_favorites()
    assert rec.calls[-1][1] == f"{_N}/favorite"
    g.add_favorite_food(5388, "9", servings=2)
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PUT", f"{_N}/favorite/food")
    assert kw["json"] == {
        "foodId": "5388",
        "servingId": "9",
        "source": "FATSECRET",
        "servingQty": 2.0,
        **_SETTINGS,
    }
    g.remove_favorite_food("5388")
    assert client.calls[-1][:2] == ("DELETE", f"{_N}/favorite/food/5388")
    g.set_custom_meal_favorite(303246, False)
    assert client.calls[-1][2]["json"] == {"customMealId": 303246, "isFavorite": False}
    with pytest.raises(ValueError):
        g.set_custom_meal_favorite(303246, "yes")


_MEDIA = {"mediaUuid": "daf04acc-e3a3-441a-b798-16361e657e28"}


def test_nutrition_images(wapi, monkeypatch, tmp_path):
    g, _, client = wapi
    _answer_writes(client, monkeypatch, _MEDIA)
    photo = tmp_path / "oats.png"
    photo.write_bytes(b"\x89PNG")
    assert g.upload_nutrition_image("custom_food", "abc123", photo) == _MEDIA
    method, path, kw = client.calls[-1]
    assert (method, path) == (
        "POST",
        f"{_N}/food/upload-image/NUTRITION_CUSTOM_FOOD/abc123",
    )
    assert kw["files"]["file"] == ("oats.png", b"\x89PNG", "image/png")
    g.delete_nutrition_image("CUSTOM_MEAL", 303246)
    assert client.calls[-1][:2] == (
        "DELETE",
        f"{_N}/food/upload-image/NUTRITION_CUSTOM_MEAL/303246",
    )
    with pytest.raises(ValueError):
        g.delete_nutrition_image("activity", 1)


def test_log_custom_meal_needs_ids_for_every_food(wapi):
    import copy

    g, rec, client = wapi
    meal = copy.deepcopy(_MEAL)
    meal["foods"][1]["nutritionContents"] = [{}]
    rec.responses[f"{_N}/customMeal"] = meal
    with pytest.raises(ValueError, match="serving id"):
        g.log_custom_meal("2026-12-04", 11, 303246)
    assert client.calls == []


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (_Unreadable(200, "x"), "could not be read"),
        (_Resp(200), "holds no usable ID"),
        (_Resp(204), "holds no usable ID"),
        (_Resp(200, {}), "holds no usable ID"),
        (_Resp(200, {"foodMetaData": {}, "customMealId": None}), "holds no usable ID"),
        # IDs the get and delete methods would refuse.
        (
            _Resp(200, {"foodMetaData": {"foodId": {"id": 1}}, "customMealId": 0}),
            "holds no usable ID",
        ),
        (
            _Resp(200, {"foodMetaData": {"foodId": "a/b"}, "customMealId": True}),
            "holds no usable ID",
        ),
    ],
)
@pytest.mark.parametrize("what", ["food", "meal"])
def test_a_create_without_a_readable_answer_says_the_item_was_saved(
    wapi, monkeypatch, what, answer, says
):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: answer)
    with pytest.raises(
        GarminConnectConnectionError,
        match=f"accepted the custom {what}, but .*{says}.*Check your custom",
    ) as info:
        if what == "food":
            g.create_custom_food("Porridge", "g", 100, 370)
        else:
            g.create_custom_meal("Breakfast", [{"food_id": "5388", "serving_id": "9"}])
    assert info.value.__notes__ == [
        f"Garmin accepted the custom {what}: check your custom {what}s before retrying."
    ]


def test_a_custom_food_update_may_answer_with_nothing(wapi):
    g, rec, _ = wapi
    rec.responses[f"{_N}/customFood"] = _FOOD
    assert g.update_custom_food("abc123", name="Oats") is None


@pytest.mark.parametrize("what", ["food", "meal"])
def test_a_custom_item_edit_holds_the_lock_from_read_to_write(wapi, monkeypatch, what):
    g, rec, client = wapi
    rec.responses[f"{_N}/customFood"] = _FOOD
    rec.responses[f"{_N}/customMeal"] = _MEAL
    events: list[str] = []
    free_elsewhere = _watch_edit_lock(g, events)

    def connectapi(path, **kwargs):
        events.append("read")
        assert not free_elsewhere()
        return rec.connectapi(path, **kwargs)

    def put(*_a, **_kw):
        events.append("write")
        assert not free_elsewhere()
        return _Resp(204)

    monkeypatch.setattr(g, "connectapi", connectapi)
    monkeypatch.setattr(client, "put", put)
    if what == "food":
        g.update_custom_food("abc123", name="Oats")
    else:
        g.update_custom_meal(303246, name="Lunch")
    # One hold spans the read and the write.
    assert events == ["lock", "read", "write", "unlock"]
    assert free_elsewhere()


@pytest.mark.parametrize(
    "answer",
    [_Unreadable(200, "x"), _Resp(204), _Resp(200, {}), _Resp(200, {"mediaUuid": 1.5})],
)
def test_a_photo_upload_without_a_usable_answer_says_it_was_saved(
    wapi, monkeypatch, tmp_path, answer
):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi
    monkeypatch.setattr(client, "post", lambda *_a, **_kw: answer)
    photo = tmp_path / "oats.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    with pytest.raises(
        GarminConnectConnectionError, match="accepted the photo, but"
    ) as info:
        g.upload_nutrition_image("custom_food", "abc123", photo)
    assert info.value.__notes__ == [
        "Garmin accepted the photo: check the item's photo before retrying."
    ]


@pytest.mark.parametrize(("status", "held"), [(None, True), (503, True), (400, False)])
@pytest.mark.parametrize("what", ["food", "meal"])
def test_an_unanswered_custom_item_edit_holds_the_next_one(
    wapi, monkeypatch, clock, what, status, held
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/customFood"] = _FOOD
    rec.responses[f"{_N}/customMeal"] = _MEAL

    def edit():
        if what == "food":
            g.update_custom_food("abc123", name="Oats")
        else:
            g.update_custom_meal(303246, name="Lunch")

    def put(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError, match="no answer"):
        edit()
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    reads = len(rec.calls)
    if held:
        with pytest.raises(GarminConnectConnectionError, match="try again in 300 s"):
            edit()
        assert len(rec.calls) == reads
        clock.now += 301
    edit()
    assert len(rec.calls) > reads


@pytest.mark.parametrize("what", ["food", "meal"])
def test_a_custom_item_edit_with_an_unreadable_answer_holds_nothing(
    wapi, monkeypatch, clock, what
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/customFood"] = _FOOD
    rec.responses[f"{_N}/customMeal"] = _MEAL

    def edit():
        if what == "food":
            g.update_custom_food("abc123", name="Oats")
        else:
            g.update_custom_meal(303246, name="Lunch")

    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Unreadable(200, "x"))
    with pytest.raises(GarminConnectConnectionError, match="could not be read"):
        edit()
    # Garmin answered, so the edit is in place and the next one reads it.
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    edit()


@pytest.mark.parametrize(("status", "noted"), [(None, True), (503, True), (400, False)])
@pytest.mark.parametrize("what", ["food", "meal"])
def test_a_create_without_a_definite_answer_may_have_been_saved(
    wapi, monkeypatch, what, status, noted
):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi

    def put(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError, match="no answer") as info:
        if what == "food":
            g.create_custom_food("Porridge", "g", 100, 370)
        else:
            g.create_custom_meal("Breakfast", [{"food_id": "5388", "serving_id": "9"}])
    assert getattr(info.value, "__notes__", []) == (
        [
            f"Garmin may have applied the custom {what}: check your custom "
            f"{what}s before retrying."
        ]
        if noted
        else []
    )


def test_update_custom_food_needs_a_nutrient_dict(wapi):
    g, _, client = wapi
    with pytest.raises(ValueError, match="nutrients must be a dict"):
        g.update_custom_food("abc123", nutrients=[("protein", 5)])
    assert client.calls == []


def test_demo_menus_never_use_the_back_key():
    # Read the menu from the source, so demo.py (and readchar) aren't imported.
    import ast
    from pathlib import Path

    tree = ast.parse(
        (Path(__file__).parent.parent / "demo.py").read_text(encoding="utf-8")
    )
    menu = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and getattr(node.targets[0], "id", None) == "menu_categories"
    )
    assert isinstance(menu, ast.Dict)
    for key, category in zip(menu.keys, menu.values, strict=True):
        assert isinstance(category, ast.Dict)
        options = next(
            v
            for k, v in zip(category.keys, category.values, strict=True)
            if isinstance(k, ast.Constant) and k.value == "options"
        )
        assert isinstance(options, ast.Dict)
        option_keys = [k.value for k in options.keys if isinstance(k, ast.Constant)]
        assert len(option_keys) == len(options.keys)
        assert "q" not in option_keys, getattr(key, "value", key)


def test_custom_meal_photo_ids_are_normalised(wapi):
    g, _, client = wapi
    g.delete_nutrition_image("custom_meal", " 303246 ")
    assert client.calls[-1][1] == f"{_N}/food/upload-image/NUTRITION_CUSTOM_MEAL/303246"
    with pytest.raises(ValueError):
        g.delete_nutrition_image("custom_meal", -1)


def test_log_custom_meal_fills_only_the_missing_locale_field(wapi):
    import copy

    g, rec, client = wapi
    meal = copy.deepcopy(_MEAL)
    meal["foods"][1]["foodMetaData"]["regionCode"] = "US"
    rec.responses[f"{_N}/customMeal"] = meal
    rec.responses[f"{_N}/settings/"] = {"languageCode": "pt-PT"}
    g.log_custom_meal("2026-12-04", 11, 303246)
    items = client.calls[-1][2]["json"]["foodLogItems"]
    assert (items[1]["regionCode"], items[1]["languageCode"]) == ("US", "pt-PT")


def test_demo_pickers_read_every_page():
    # Load only the two helpers from the source, so demo.py isn't imported.
    import ast
    from pathlib import Path
    from typing import Any

    tree = ast.parse(
        (Path(__file__).parent.parent / "demo.py").read_text(encoding="utf-8")
    )
    wanted = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in ("_first_list", "_all_pages")
    ]
    namespace: dict = {"Any": Any}
    exec(compile(ast.Module(wanted, []), "demo.py", "exec"), namespace)  # noqa: S102
    starts = []

    def fetch(start, limit):
        starts.append(start)
        rows = [{"n": i} for i in range(start, min(start + limit, 5))]
        return {"items": rows, "hasMore": start + limit < 5}

    items = namespace["_all_pages"](fetch, "items", "hasMore", page=2)
    assert [i["n"] for i in items] == [0, 1, 2, 3, 4]
    assert starts == [0, 2, 4]


def test_unknown_nutrient_keys_of_any_type_are_named(wapi):
    g, _, client = wapi
    with pytest.raises(ValueError, match=r"unknown nutrient\(s\) \['42', 'gluten'\]"):
        g.create_custom_food("Bar", "G", 100, 250, nutrients={"gluten": 1, 42: 0})


# --- recipes -------------------------------------------------------------------

_RECIPE = {
    "recipeId": 28490,
    "foodId": "r1",
    "recipeName": "Pancakes",
    "yield": 4.0,
    "regionCode": "PT",
    "languageCode": "pt-PT",
    "nutritionContent": {"servingId": "x", "servingUnit": "SERVING"},
    "ingredients": [
        {
            "foodMetaData": {"foodId": "5388", "source": "FATSECRET"},
            "selectedNutritionContent": {"servingId": "54068"},
            "nutritionContents": [{"servingId": "other"}],
            "servingQty": 2.0,
        },
        {
            "foodMetaData": {"foodId": "777", "source": "FATSECRET"},
            "selectedNutritionContent": {"servingId": "1"},
            "servingQty": 1.0,
        },
    ],
}


def test_recipe_reads(api):
    g, rec = api
    g.get_recipes("pan", limit=5)
    assert rec.calls[-1][1] == f"{_N}/recipes"
    assert rec.calls[-1][2]["params"] == {
        "start": 0,
        "limit": 5,
        "searchExpression": "pan",
    }
    g.get_recipe("r1")
    assert rec.calls[-1][1] == f"{_N}/recipes/r1"
    assert rec.calls[-1][2]["params"] == {"includeInactive": "true"}


def test_create_recipe(wapi):
    g, _, client = wapi
    g.create_recipe(
        "Pancakes", 4, [{"food_id": 5388, "serving_id": "54068", "servings": 2}]
    )
    method, path, kw = client.calls[-1]
    assert (method, path) == ("POST", f"{_N}/recipes")
    assert kw["json"] == {
        "recipeName": "Pancakes",
        "yield": 4.0,
        "servingUnit": "SERVING",
        **_SETTINGS,
        "ingredients": [
            {
                "foodId": "5388",
                "servingId": "54068",
                "servingQty": 2.0,
                "foodSource": "FATSECRET",
                **_SETTINGS,
                "deleteIngredient": False,
            }
        ],
    }
    food = [{"food_id": 1, "serving_id": 2}]
    for args in (("", 4, food), ("P", 0, food), ("P", 4, [])):
        with pytest.raises(ValueError):
            g.create_recipe(*args)


def test_update_recipe_renames_and_keeps_ingredients(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _RECIPE
    g.update_recipe("r1", name="Crepes")
    method, path, kw = client.calls[-1]
    assert (method, path) == ("PATCH", f"{_N}/recipes/r1")
    body = kw["json"]
    assert body["recipeId"] == 28490
    assert body["foodId"] == "r1"
    assert body["recipeName"] == "Crepes"
    assert body["yield"] == 4.0
    assert body["servingUnit"] == "SERVING"
    assert [
        (i["foodId"], i["servingId"], i["servingQty"], i["deleteIngredient"])
        for i in body["ingredients"]
    ] == [("5388", "54068", 2.0, False), ("777", "1", 1.0, False)]


@pytest.mark.parametrize("flag", ["isInactive", "deleteIngredient"])
def test_update_recipe_keeps_a_removed_ingredient_out(wapi, flag):
    g, rec, client = wapi
    removed = {
        "foodMetaData": {"foodId": "999", "source": "FATSECRET"},
        "selectedNutritionContent": {"servingId": "9"},
        "servingQty": 1.0,
        flag: True,
    }
    rec.responses[f"{_N}/recipes/"] = {
        **_RECIPE,
        "ingredients": [*_RECIPE["ingredients"], removed],
    }
    g.update_recipe("r1", name="Crepes")
    body = client.calls[-1][2]["json"]
    # The read includes inactive ingredients; a rename doesn't bring one back.
    assert [(i["foodId"], i["deleteIngredient"]) for i in body["ingredients"]] == [
        ("5388", False),
        ("777", False),
    ]


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        ({"foodMetaData": {"brandName": "Acme"}}, "Acme"),
        ({"brandName": "Top", "foodMetaData": {"brandName": "Acme"}}, "Top"),
        ({"brandName": None, "foodMetaData": {"brandName": "Acme"}}, None),
    ],
)
def test_update_recipe_keeps_a_brand_from_its_metadata(wapi, stored, sent):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = {**_RECIPE, **stored}
    g.update_recipe("r1", name="Crepes")
    assert client.calls[-1][2]["json"]["brandName"] == sent


def test_update_recipe_replaces_ingredients(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _RECIPE
    g.update_recipe(
        "r1",
        ingredients=[
            {"food_id": "5388", "serving_id": "54068", "servings": 3},
            {"food_id": "42", "serving_id": "7"},
        ],
    )
    got = [
        (i["foodId"], i["servingId"], i["servingQty"], i["deleteIngredient"])
        for i in client.calls[-1][2]["json"]["ingredients"]
    ]
    # Garmin refuses the same food and serving twice, so 5388 is sent once.
    assert got == [
        ("5388", "54068", 3.0, False),
        ("42", "7", 1.0, False),
        ("777", "1", 1.0, True),
    ]


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (_Unreadable(200, "x"), "could not be read"),
        (_Resp(200), "holds no usable ID"),
        (_Resp(204), "holds no usable ID"),
        # get_recipe and delete_recipe need the foodId, not the recipeId.
        (_Resp(200, {"recipeId": 28493}), "holds no usable ID"),
        (_Resp(200, {"recipeId": 28493, "foodId": {"id": 1}}), "holds no usable ID"),
    ],
)
def test_a_recipe_create_without_a_readable_answer_says_it_was_saved(
    wapi, monkeypatch, answer, says
):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi
    monkeypatch.setattr(client, "post", lambda *_a, **_kw: answer)
    with pytest.raises(
        GarminConnectConnectionError,
        match=f"accepted the new recipe, but .*{says}.*your recipes",
    ) as info:
        g.create_recipe("Pancakes", 4, [{"food_id": 5388, "serving_id": "54068"}])
    assert info.value.__notes__ == [
        "Garmin accepted the new recipe: check your recipes before retrying."
    ]


def test_a_recipe_edit_holds_the_lock_from_read_to_write(wapi, monkeypatch):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _RECIPE
    events: list[str] = []
    free_elsewhere = _watch_edit_lock(g, events)

    def connectapi(path, **kwargs):
        if path.startswith(f"{_N}/recipes/"):
            events.append("read")
            assert not free_elsewhere()
        return rec.connectapi(path, **kwargs)

    def patch(*_a, **_kw):
        events.append("write")
        assert not free_elsewhere()
        return _Resp(204)

    monkeypatch.setattr(g, "connectapi", connectapi)
    monkeypatch.setattr(client, "patch", patch)
    g.update_recipe("r1", name="Crepes")
    # One hold spans the read and the write.
    assert events == ["lock", "read", "write", "unlock"]
    assert free_elsewhere()


@pytest.mark.parametrize(("status", "held"), [(None, True), (503, True), (400, False)])
def test_an_unanswered_recipe_edit_holds_the_next_one(
    wapi, monkeypatch, clock, status, held
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _RECIPE

    def patch(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    monkeypatch.setattr(client, "patch", patch)
    with pytest.raises(GarminConnectConnectionError, match="no answer") as info:
        g.update_recipe("r1", name="Crepes")
    assert getattr(info.value, "__notes__", []) == (
        ["Garmin may have applied the recipe edit: check the recipe before retrying."]
        if held
        else []
    )
    monkeypatch.setattr(client, "patch", lambda *_a, **_kw: _Resp(204))
    reads = len(rec.calls)
    if held:
        with pytest.raises(GarminConnectConnectionError, match="try again in 300 s"):
            g.update_recipe("r1", name="Crepes")
        assert len(rec.calls) == reads
        clock.now += 301
    g.update_recipe("r1", name="Crepes")
    assert len(rec.calls) > reads


def test_an_unreadable_recipe_edit_answer_says_it_was_saved(wapi, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _RECIPE
    monkeypatch.setattr(client, "patch", lambda *_a, **_kw: _Unreadable(200, "x"))
    with pytest.raises(
        GarminConnectConnectionError, match="accepted the recipe edit, but"
    ) as info:
        g.update_recipe("r1", name="Crepes")
    assert info.value.__notes__ == [
        "Garmin accepted the recipe edit: check the recipe before retrying."
    ]
    # Garmin answered, so the edit is in place and the next one may run.
    monkeypatch.setattr(client, "patch", lambda *_a, **_kw: _Resp(204))
    g.update_recipe("r1", name="Crepes")


@pytest.mark.parametrize(("status", "noted"), [(None, True), (503, True), (400, False)])
def test_a_recipe_create_without_a_definite_answer_may_have_been_saved(
    wapi, monkeypatch, status, noted
):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi

    def post(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    monkeypatch.setattr(client, "post", post)
    with pytest.raises(GarminConnectConnectionError, match="no answer") as info:
        g.create_recipe("Pancakes", 4, [{"food_id": 5388, "serving_id": "54068"}])
    assert getattr(info.value, "__notes__", []) == (
        ["Garmin may have applied the new recipe: check your recipes before retrying."]
        if noted
        else []
    )


def test_update_recipe_errors(wapi):
    g, rec, client = wapi
    with pytest.raises(ValueError, match="nothing"):
        g.update_recipe("r1")
    rec.responses[f"{_N}/recipes/"] = {}
    with pytest.raises(ValueError, match="no recipe"):
        g.update_recipe("r1", name="x")
    assert not client.calls


def test_delete_recipe_and_photo(wapi, monkeypatch, tmp_path):
    g, _, client = wapi
    g.delete_recipe("r1")
    assert client.calls[-1][:2] == ("DELETE", f"{_N}/recipes/r1")
    _answer_writes(client, monkeypatch, _MEDIA)
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    g.upload_nutrition_image("recipe", "r1", photo)
    assert client.calls[-1][:2] == (
        "POST",
        f"{_N}/food/upload-image/NUTRITION_RECIPE/r1",
    )


def test_recipe_merges_repeated_ingredients(wapi):
    g, _, client = wapi
    g.create_recipe(
        "Oats",
        2,
        [
            {"food_id": "5388", "serving_id": "9"},
            {"food_id": "5388", "serving_id": "9", "servings": 2},
            {"food_id": "5388", "serving_id": "10"},
        ],
    )
    got = [
        (i["foodId"], i["servingId"], i["servingQty"])
        for i in client.calls[-1][2]["json"]["ingredients"]
    ]
    assert got == [("5388", "9", 3.0), ("5388", "10", 1.0)]


def test_update_recipe_brand_and_missing_ids(wapi):
    import copy

    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _RECIPE
    g.update_recipe("r1", brand_name="")
    assert client.calls[-1][2]["json"]["brandName"] is None
    broken = copy.deepcopy(_RECIPE)
    del broken["ingredients"][1]["selectedNutritionContent"]
    rec.responses[f"{_N}/recipes/"] = broken
    with pytest.raises(ValueError, match="serving id"):
        g.update_recipe("r1", name="x")
    assert len(client.calls) == 1


def test_transport_patch_sends_patch(monkeypatch):
    g = Garmin()
    c = g.client
    seen = []

    class _JsonResp:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"ok": True}

    def request(method, url, **kw):
        seen.append((method, url, kw.get("json")))
        return _JsonResp()

    monkeypatch.setattr(c, "get_api_headers", dict)
    monkeypatch.setattr(c._api_session, "request", request)
    got = c.patch("connectapi", "nutrition-service/recipes/r1", json={"a": 1}, api=True)
    assert got == {"ok": True}
    assert seen[0][0] == "PATCH"
    assert seen[0][1].endswith("/nutrition-service/recipes/r1")
    assert seen[0][2] == {"a": 1}


def test_recipe_duplicates_must_share_a_valid_source(wapi):
    g, _, client = wapi
    same = {"food_id": "5388", "serving_id": "9"}
    with pytest.raises(ValueError, match="source"):
        g.create_recipe("Oats", 2, [same, {**same, "source": "MFP"}])
    garmin, fatsecret = {**same, "source": "GARMIN"}, {**same, "source": "FATSECRET"}
    with pytest.raises(ValueError, match="different sources"):
        g.create_recipe("Oats", 2, [garmin, same, fatsecret])
    assert client.calls == []


@pytest.mark.parametrize("order", ["omitted_first", "given_first"])
def test_recipe_duplicates_take_the_one_given_source(wapi, order):
    g, _, client = wapi
    same = {"food_id": "5388", "serving_id": "9"}
    garmin = {**same, "source": "GARMIN", "servings": 2}
    foods = [same, garmin] if order == "omitted_first" else [garmin, same]
    g.create_recipe("Oats", 2, foods, region_code="US", language_code="en-US")
    (item,) = client.calls[-1][2]["json"]["ingredients"]
    assert (item["foodSource"], item["servingQty"]) == ("GARMIN", 3.0)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("lunch.jpg", b"\x89PNG\r\n"),
        ("lunch.png", b"\xff\xd8\xff"),
        ("lunch.jpg", b"GIF89a"),
    ],
)
def test_image_bytes_must_match_the_file_type(wapi, tmp_path, name, data):
    from garminconnect import GarminConnectInvalidFileFormatError

    g, rec, client = wapi
    photo = tmp_path / name
    photo.write_bytes(data)
    with pytest.raises(GarminConnectInvalidFileFormatError, match="is not a"):
        g.recognize_food_image(photo, "US", "en-US")
    assert client.calls == []
    assert rec.calls == []


def _settings_reads(rec):
    return len([c for c in rec.calls if c[1].startswith(f"{_N}/settings/")])


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    from garminconnect.api import nutrition

    c = _Clock()
    monkeypatch.setattr(nutrition, "monotonic", c)
    return c


def test_settings_locale_is_read_again_after_a_few_minutes(api, clock):
    g, rec = api
    g.search_foods("rice")
    clock.now += 299
    g.search_foods("rice")
    assert _settings_reads(rec) == 1
    clock.now += 2
    g.search_foods("rice")
    g.search_foods("rice")
    assert _settings_reads(rec) == 2


@pytest.mark.parametrize(
    ("error_status", "cached"), [(None, False), (503, False), (400, True)]
)
def test_an_unanswered_settings_write_stops_locale_caching(
    wapi, monkeypatch, clock, error_status, cached
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}

    def put(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if error_status is not None:
            err.response = _Resp(error_status)
        raise err

    def searches_read():
        before = _settings_reads(rec)
        g.search_foods("rice")
        g.search_foods("rice")
        return _settings_reads(rec) - before

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError):
        g.update_nutrition_settings("2026-12-04", {"regionCode": "US"})
    assert searches_read() == (1 if cached else 2)
    # Whichever account is logged in: the settings record doesn't say whose
    # it is.
    g.display_name = "someone-else"
    g._session_generation += 1
    assert searches_read() == (1 if cached else 2)
    # Once Garmin has had time to apply the write, lookups are cached again.
    clock.now += 301
    assert searches_read() == 1


def test_a_cached_locale_is_not_reused_while_a_settings_write_may_apply(api, clock):
    g, rec = api
    g.search_foods("rice")
    # As if a settings write without an answer ran in another thread and
    # had not yet dropped the cached settings.
    g._nutrition_uncached_until = clock.now + 300
    g.search_foods("rice")
    assert _settings_reads(rec) == 2


def test_a_slow_settings_read_keeps_a_newer_one(api, monkeypatch, clock):
    g, rec = api
    read = g.connectapi
    calls = []

    def connectapi(path, **kwargs):
        result = read(path, **kwargs)
        if not calls:
            calls.append(path)
            # While this read is slow, the region changes in the app and a
            # second lookup reads and stores the new settings.
            rec.responses[f"{_N}/settings/"] = {**_SETTINGS, "regionCode": "ES"}
            clock.now += 1
            g._nutrition_locale_cache = None
            g.search_foods("rice")
        return result

    monkeypatch.setattr(g, "connectapi", connectapi)
    g.search_foods("rice")
    # The slow read finished last but doesn't replace the newer one.
    assert g._nutrition_locale_cache is not None
    assert g._nutrition_locale_cache[1]["regionCode"] == "ES"


def test_a_kept_locale_is_checked_and_replaced_under_one_lock(api):
    import threading

    from garminconnect.api import nutrition

    g, _ = api
    with nutrition._LOCALE_LOCK:
        lookup = threading.Thread(target=g.search_foods, args=("rice",))
        lookup.start()
        lookup.join(0.5)
        # The lookup has read the settings but waits for the lock to store
        # them, so another lookup can't store a newer read in between.
        assert lookup.is_alive()
        assert g._nutrition_locale_cache is None
    lookup.join()
    assert g._nutrition_locale_cache is not None


def test_settings_read_during_a_login_are_not_used(api, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, rec = api
    read = g.connectapi

    def connectapi(path, **kwargs):
        result = read(path, **kwargs)
        # Another thread logs in to a different account during the read.
        g._session_generation += 1
        return result

    monkeypatch.setattr(g, "connectapi", connectapi)
    with pytest.raises(GarminConnectConnectionError, match="account changed"):
        g.search_foods("rice")
    assert g._nutrition_locale_cache is None


def test_a_login_while_the_date_is_read_is_caught(api, monkeypatch):
    from garminconnect import GarminConnectConnectionError

    g, _ = api
    today = g.today

    def login_then_today():
        # Another thread logs in to a different account just as the date
        # is read, before the settings read starts.
        g._session_generation += 1
        return today()

    monkeypatch.setattr(g, "today", login_then_today)
    with pytest.raises(GarminConnectConnectionError, match="account changed"):
        g.search_foods("rice")
    assert g._nutrition_locale_cache is None


@pytest.mark.parametrize(("status", "held"), [(None, True), (503, True), (400, False)])
@pytest.mark.parametrize("call", ["meals", "settings", "update"])
def test_an_unanswered_write_holds_the_next_edit_of_its_kind(
    wapi, monkeypatch, clock, call, status, held
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "mealName": "B"}]}

    def put(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    monkeypatch.setattr(client, "put", put)
    with pytest.raises(GarminConnectConnectionError, match="no answer"):
        _write_call(g, call)
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    other = "settings" if call == "meals" else "meals"
    # The other kind isn't held.
    _write_call(g, other)
    reads = len(rec.calls)
    if held:
        # The late write could land after the next read, which would undo it.
        with pytest.raises(GarminConnectConnectionError, match="try again in 300 s"):
            _write_call(g, call)
        assert len(rec.calls) == reads
        clock.now += 301
    _write_call(g, call)
    assert len(rec.calls) > reads


@pytest.mark.parametrize("call", ["meals", "settings", "update"])
def test_an_accepted_write_with_an_unreadable_answer_holds_nothing(
    wapi, monkeypatch, clock, call
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "mealName": "B"}]}
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Unreadable(200, "x"))
    with pytest.raises(GarminConnectConnectionError, match="could not be read"):
        _write_call(g, call)
    # Garmin answered, so the write is in place and the next edit reads it.
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    _write_call(g, call)


def _no_answer(status=None):
    from garminconnect import GarminConnectConnectionError

    def put(*_a, **_kw):
        err = GarminConnectConnectionError("no answer")
        if status is not None:
            err.response = _Resp(status)
        raise err

    return put


@pytest.mark.parametrize("bulk", ["copy", "move"])
def test_a_copy_or_move_waits_for_an_unanswered_food_log_update(
    wapi, monkeypatch, clock, bulk
):
    from garminconnect import GarminConnectConnectionError

    g, rec, client = wapi
    monkeypatch.setattr(client, "put", _no_answer())
    with pytest.raises(GarminConnectConnectionError, match="no answer"):
        g.update_food_log("2026-12-04", "aaa111", meal_id=12)
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    run = g.copy_food_logs if bulk == "copy" else g.move_food_logs
    reads = len(rec.calls)
    # The update may still move the entry to meal 12, after the entry
    # would be read here with its old meal.
    with pytest.raises(GarminConnectConnectionError, match="try again in 300 s"):
        run("2026-12-04", "2026-12-05", "aaa111")
    assert len(rec.calls) == reads
    clock.now += 301
    run("2026-12-04", "2026-12-05", "aaa111")


@pytest.mark.parametrize(
    ("bulk", "status", "held"),
    [("move", None, True), ("move", 503, True), ("move", 400, False)]
    + [("copy", None, False)],
)
def test_an_unanswered_move_holds_food_log_updates(
    wapi, monkeypatch, clock, bulk, status, held
):
    from garminconnect import GarminConnectConnectionError

    g, _, client = wapi
    run = g.copy_food_logs if bulk == "copy" else g.move_food_logs
    monkeypatch.setattr(client, "put", _no_answer(status))
    with pytest.raises(GarminConnectConnectionError, match="no answer"):
        run("2026-12-04", "2026-12-04", "aaa111", target_meal_id=12)
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    if held:
        # The late move could land after the update reads the entry.
        with pytest.raises(GarminConnectConnectionError, match="try again in 300 s"):
            g.update_food_log("2026-12-04", "aaa111", servings=2)
        clock.now += 301
    g.update_food_log("2026-12-04", "aaa111", servings=2)


@pytest.mark.parametrize("error", ["nan", "type"])
@pytest.mark.parametrize("call", ["meals", "settings", "update"])
def test_a_body_that_cant_be_sent_holds_nothing(wapi, monkeypatch, clock, call, error):
    from requests.exceptions import InvalidJSONError

    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "mealName": "B"}]}

    def put(*_a, **_kw):
        # What requests raises while it builds the body, before sending.
        if error == "nan":
            raise InvalidJSONError("Out of range float values are not JSON compliant")
        raise TypeError("Object of type set is not JSON serializable")

    monkeypatch.setattr(client, "put", put)
    with pytest.raises((InvalidJSONError, TypeError)) as info:
        _write_call(g, call)
    # Nothing went out, so there is nothing to check before retrying.
    assert getattr(info.value, "__notes__", []) == []
    assert g._nutrition_uncached_until <= clock.now
    monkeypatch.setattr(client, "put", lambda *_a, **_kw: _Resp(204))
    _write_call(g, call)


class _WatchedLock:
    """Stands in for a client's edit lock and notes each take and release.

    Only the thread that made it is noted, so probes from another thread
    don't show up; direct ``acquire``/``release`` calls count as well as a
    ``with`` block.
    """

    def __init__(self, lock, events):
        import threading

        self._lock = lock
        self._events = events
        self._thread = threading.get_ident
        self._owner = threading.get_ident()

    def acquire(self, *args, **kwargs):
        got = self._lock.acquire(*args, **kwargs)
        if got and self._thread() == self._owner:
            self._events.append("lock")
        return got

    def release(self):
        if self._thread() == self._owner:
            self._events.append("unlock")
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()


def _watch_edit_lock(g, events):
    """Note lock use in ``events``; return a check that another thread can't take it."""
    import threading

    lock = _WatchedLock(g._edit_lock(), events)
    g.__dict__["_nutrition_edit_state"] = (lock, g._edit_state()[1])

    def free_elsewhere():
        free = []

        def try_lock():
            free.append(lock.acquire(blocking=False))
            if free[-1]:
                lock.release()

        t = threading.Thread(target=try_lock)
        t.start()
        t.join()
        return free[0]

    return free_elsewhere


@pytest.mark.parametrize("method", ["settings", "meals", "food log", "move"])
def test_an_edit_holds_the_lock_from_read_to_write(wapi, monkeypatch, method):
    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {"calorieGoal": 2000, **_SETTINGS}
    rec.responses[f"{_N}/meals/"] = {"meals": [{"mealId": 11, "mealName": "B"}]}
    events: list[str] = []
    free_elsewhere = _watch_edit_lock(g, events)

    def connectapi(path, **kwargs):
        events.append("read")
        assert not free_elsewhere()
        return rec.connectapi(path, **kwargs)

    def put(*_a, **_kw):
        events.append("write")
        assert not free_elsewhere()
        return _Resp(204)

    monkeypatch.setattr(g, "connectapi", connectapi)
    monkeypatch.setattr(client, "put", put)
    if method == "settings":
        g.update_nutrition_settings("2026-12-04", {"calorieGoal": 2100})
    elif method == "meals":
        g.update_nutrition_meals("2026-12-04", {11: {"mealName": "Breakfast"}})
    elif method == "food log":
        g.update_food_log("2026-12-04", "aaa111", meal_time="09:00")
    else:
        # A move reads the entries and writes them back elsewhere, so an
        # update of the same entry mustn't run in between.
        g.move_food_logs("2026-12-04", "2026-12-05", "aaa111")
    # One hold spans the read and the write.
    assert events == ["lock", "read", "write", "unlock"]
    assert free_elsewhere()


@pytest.fixture
def demo_module(monkeypatch, tmp_path):
    """A fresh copy of demo.py, loaded from its file in a temporary folder."""
    import importlib.util
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    # Importing demo creates its export folder in the working directory.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "readchar", SimpleNamespace(readkey=lambda: "q"))
    spec = importlib.util.spec_from_file_location(
        "demo", Path(__file__).parent.parent / "demo.py"
    )
    assert spec is not None and spec.loader is not None
    demo = importlib.util.module_from_spec(spec)
    # setitem puts back the old entry (or its absence) afterwards.
    monkeypatch.setitem(sys.modules, "demo", demo)
    spec.loader.exec_module(demo)
    return demo


def test_demo_shows_the_notes_of_a_failed_call(demo_module, capsys):
    def copy_food_logs():
        err = RuntimeError("API Error 404")
        err.add_note("COPY stopped part way (rejected: ['aaa111'])")
        raise err

    ok, _, _ = demo_module.safe_api_call(copy_food_logs)
    assert not ok
    out = capsys.readouterr().out
    assert "COPY stopped part way (rejected: ['aaa111'])" in out
    assert "copy_food_logs failed" in out


def test_demo_does_not_read_an_accepted_write_as_an_http_error(demo_module, capsys):
    from types import SimpleNamespace

    from garminconnect import GarminConnectConnectionError

    def log_food():
        err = GarminConnectConnectionError(
            "Garmin accepted the food log write on 2026-12-04, but its response "
            "could not be read: Expecting value: line 1 column 401 (char 401). "
            "Check the day's log before retrying."
        )
        err.add_note(
            "Garmin accepted the food log write on 2026-12-04: check the day's "
            "log before retrying."
        )
        raise err

    ok, _, message = demo_module.safe_api_call(log_food)
    assert not ok
    assert message.startswith("Garmin accepted the food log write")
    assert "Unauthorized" not in capsys.readouterr().out

    # A real 401 answer is still worded as one.
    def get_food_log():
        err = GarminConnectConnectionError("API Error")
        err.response = SimpleNamespace(status_code=401)
        err.add_note("something else")
        raise err

    _, _, message = demo_module.safe_api_call(get_food_log)
    assert "401 Unauthorized" in message


def test_an_unanswered_write_holds_only_its_own_client(wapi, monkeypatch, clock):
    from garminconnect import GarminConnectConnectionError

    g, _rec, client = wapi
    monkeypatch.setattr(client, "put", _no_answer())
    with pytest.raises(GarminConnectConnectionError, match="no answer"):
        g.update_food_log("2026-12-04", "aaa111", meal_id=12)
    with pytest.raises(GarminConnectConnectionError, match="try again in 300 s"):
        g._check_settled("food log")
    # Another client (another account) is neither held nor sharing the lock.
    other = Garmin()
    other._check_settled("food log")
    assert other._edit_lock() is not g._edit_lock()


def test_update_nutrition_settings_merges_a_nested_change(wapi):
    g, rec, client = wapi
    goals = {"carbs": 40, "fat": 30, "protein": 30}
    rec.responses[f"{_N}/settings/"] = {
        **_SETTINGS,
        "calorieGoal": 2000,
        "macroGoals": goals,
    }
    g.update_nutrition_settings("2026-12-04", {"macroGoals": {"fat": 25}})
    sent = client.calls[-1][2]["json"]
    assert sent["macroGoals"] == {"carbs": 40, "fat": 25, "protein": 30}
    assert sent["calorieGoal"] == 2000


@pytest.mark.parametrize(
    "changes",
    [
        {"calorieGoal": "2400"},
        {"calorieGoal": True},
        {"calorieGoal": float("nan")},
        {"macroGoals": 5},
        {"macroGoals": {"fat": "x"}},
        {"enabled": 1},
    ],
)
def test_update_nutrition_settings_refuses_a_wrong_kind_of_value(wapi, changes):
    g, rec, client = wapi
    rec.responses[f"{_N}/settings/"] = {
        **_SETTINGS,
        "calorieGoal": 2000,
        "enabled": True,
        "macroGoals": {"fat": 30},
    }
    sent = len(client.calls)
    with pytest.raises(ValueError):
        g.update_nutrition_settings("2026-12-04", changes)
    assert len(client.calls) == sent


def test_update_nutrition_meals_checks_times_before_reading(wapi):
    g, rec, client = wapi
    reads, sent = len(rec.calls), len(client.calls)
    with pytest.raises(ValueError, match="HH:MM"):
        g.update_nutrition_meals("2026-12-04", {11: {"startTime": "25:99"}})
    assert (len(rec.calls), len(client.calls)) == (reads, sent)


def test_delete_food_logs_refuses_an_id_not_on_that_day(wapi):
    g, _, client = wapi
    sent = len(client.calls)
    with pytest.raises(ValueError):
        g.delete_food_logs("2026-12-04", ["aaa111", "zzz999"])
    assert len(client.calls) == sent


def test_a_same_day_move_needs_a_target(wapi):
    g, rec, client = wapi
    reads, sent = len(rec.calls), len(client.calls)
    with pytest.raises(ValueError, match="same day"):
        g.move_food_logs("2026-12-04", "2026-12-04", "aaa111")
    assert (len(rec.calls), len(client.calls)) == (reads, sent)


@pytest.mark.parametrize(
    "kwargs",
    [{"target_meal_id": "../1"}, {"target_meal_id": True}, {"target_meal_time": "9"}],
)
def test_copy_checks_the_target_before_reading(wapi, kwargs):
    g, rec, client = wapi
    reads, sent = len(rec.calls), len(client.calls)
    with pytest.raises(ValueError):
        g.copy_food_logs("2026-12-04", "2026-12-05", "aaa111", **kwargs)
    assert (len(rec.calls), len(client.calls)) == (reads, sent)


def test_quick_add_refuses_an_empty_entry(wapi):
    g, _, client = wapi
    sent = len(client.calls)
    with pytest.raises(ValueError, match="calories or at least one macro"):
        g.quick_add_food("2026-12-04", 11, 0)
    assert len(client.calls) == sent
    g.quick_add_food("2026-12-04", 11, 0, protein=10)
    assert len(client.calls) == sent + 1


@pytest.mark.parametrize("bad", [False, 0, "   "])
def test_custom_food_brand_must_be_a_name_or_empty(wapi, bad):
    g, _, client = wapi
    with pytest.raises(ValueError, match="brand_name"):
        g.create_custom_food("Oats", "g", 100, 380, brand_name=bad)
    with pytest.raises(ValueError, match="brand_name"):
        g.update_custom_food("abc123", brand_name=bad)
    assert client.calls == []


def test_update_custom_food_refuses_a_food_read_without_servings(wapi):
    g, rec, client = wapi
    from garminconnect import GarminConnectConnectionError

    rec.responses[f"{_N}/customFood"] = {**_FOOD, "nutritionContents": []}
    with pytest.raises(GarminConnectConnectionError, match="without its servings"):
        g.update_custom_food("abc123", name="Oats")
    assert client.calls == []


def test_update_custom_food_always_sends_the_food_id(wapi):
    g, rec, client = wapi
    meta = {k: v for k, v in _FOOD["foodMetaData"].items() if k != "foodId"}
    # The food is matched by a top-level id; the PUT must still carry it.
    rec.responses[f"{_N}/customFood"] = {
        **_FOOD,
        "foodId": "abc123",
        "foodMetaData": meta,
    }
    g.update_custom_food("abc123", name="Oats")
    assert client.calls[-1][2]["json"]["foodMetaData"]["foodId"] == "abc123"


def test_meal_foods_refuse_unknown_fields(wapi):
    g, _, client = wapi
    with pytest.raises(ValueError, match="servingQty"):
        g.create_custom_meal(
            "Lunch", [{"food_id": "5388", "serving_id": "9", "servingQty": 3}]
        )
    assert client.calls == []


def test_update_custom_meal_refuses_a_locale_without_foods(wapi):
    g, _, client = wapi
    with pytest.raises(ValueError, match="only apply with foods"):
        g.update_custom_meal(303246, name="Lunch", region_code="US")
    assert client.calls == []


@pytest.mark.parametrize("source", [None, "", "OTHER"])
def test_log_custom_meal_needs_a_known_food_source(wapi, source):
    import copy

    g, rec, client = wapi
    meal = copy.deepcopy(_MEAL)
    meal["foods"][0]["foodMetaData"]["source"] = source
    rec.responses[f"{_N}/customMeal"] = meal
    with pytest.raises(ValueError, match="source"):
        g.log_custom_meal("2026-12-04", 11, 303246)
    assert client.calls == []


def test_log_custom_meal_refuses_a_zero_serving(wapi):
    import copy

    g, rec, client = wapi
    meal = copy.deepcopy(_MEAL)
    meal["foods"][0]["servingQty"] = 0
    rec.responses[f"{_N}/customMeal"] = meal
    with pytest.raises(ValueError, match="servingQty"):
        g.log_custom_meal("2026-12-04", 11, 303246)


def test_update_recipe_keeps_a_kept_ingredients_source_and_locale(wapi):
    import copy

    g, rec, client = wapi
    recipe = copy.deepcopy(_RECIPE)
    recipe["ingredients"][1]["foodMetaData"] = {
        "foodId": "777",
        "source": "GARMIN",
        "regionCode": "US",
        "languageCode": "en-US",
    }
    rec.responses[f"{_N}/recipes/"] = recipe
    g.update_recipe(
        "r1",
        ingredients=[
            {"food_id": "777", "serving_id": "1", "servings": 4},
            {"food_id": "42", "serving_id": "7"},
        ],
    )
    sent = {i["foodId"]: i for i in client.calls[-1][2]["json"]["ingredients"]}
    assert sent["777"]["foodSource"] == "GARMIN"
    assert (sent["777"]["regionCode"], sent["777"]["languageCode"]) == ("US", "en-US")
    assert sent["777"]["servingQty"] == 4.0
    assert sent["42"]["foodSource"] == "FATSECRET"
    assert sent["42"]["regionCode"] == "PT"


def test_update_recipe_reads_a_flat_ingredient_locale_first(wapi):
    import copy

    g, rec, client = wapi
    recipe = copy.deepcopy(_RECIPE)
    recipe["ingredients"][1].update({"regionCode": "GB", "languageCode": "en-GB"})
    rec.responses[f"{_N}/recipes/"] = recipe
    g.update_recipe("r1", name="Renamed")
    sent = client.calls[-1][2]["json"]["ingredients"][1]
    assert (sent["regionCode"], sent["languageCode"]) == ("GB", "en-GB")


def test_recipe_repeat_without_a_source_takes_the_first_one(wapi):
    g, _, client = wapi
    same = {"food_id": "5388", "serving_id": "9"}
    g.create_recipe("Oats", 2, [{**same, "source": "GARMIN"}, same])
    (item,) = client.calls[-1][2]["json"]["ingredients"]
    assert (item["foodSource"], item["servingQty"]) == ("GARMIN", 2.0)


def test_update_recipe_clears_notes(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = {**_RECIPE, "notes": "old"}
    g.update_recipe("r1", notes="")
    assert client.calls[-1][2]["json"]["notes"] is None


def test_recipe_fields_are_checked_before_any_request(wapi):
    g, rec, client = wapi
    with pytest.raises(ValueError):
        g.create_recipe(" ", 2, [{"food_id": "1", "serving_id": "2"}])
    with pytest.raises(ValueError):
        g.update_recipe("r1", servings=0)
    assert rec.calls == []
    assert client.calls == []


def test_recipe_rejects_an_empty_source_and_an_endless_total(wapi):
    g, _, client = wapi
    same = {"food_id": "5388", "serving_id": "9", "source": "GARMIN"}
    with pytest.raises(ValueError, match="source"):
        g.create_recipe("Oats", 2, [same, {**same, "source": ""}])
    with pytest.raises(ValueError, match="source"):
        g.create_recipe("Oats", 2, [{**same, "source": ""}])
    with pytest.raises(ValueError, match="finite"):
        g.create_recipe("Oats", 2, [{**same, "servings": 1e308}] * 2)
    g.create_recipe("Oats", 2, [{**same, "servings": 1}, {**same, "servings": 2}])
    (item,) = client.calls[-1][2]["json"]["ingredients"]
    assert item["servingQty"] == 3.0


def test_update_recipe_keeps_its_known_locale_field(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = {
        **_RECIPE,
        "regionCode": "US",
        "languageCode": None,
    }
    g.update_recipe("r1", name="Pancakes 2")
    body = client.calls[-1][2]["json"]
    assert (body["regionCode"], body["languageCode"]) == ("US", "pt-PT")


@pytest.mark.parametrize("field", ["brand_name", "notes"])
@pytest.mark.parametrize("bad", [False, 0, "   "])
def test_update_recipe_rejects_bad_brand_or_notes(wapi, field, bad):
    g, _, client = wapi
    with pytest.raises(ValueError, match=field):
        g.update_recipe("abc123", **{field: bad})
    assert client.calls == []


def _recipe_with(**changes):
    import copy

    recipe = copy.deepcopy(_RECIPE)
    recipe.update(changes)
    return recipe


def test_update_recipe_can_replace_an_unusable_stored_locale(wapi):
    g, rec, client = wapi
    rec.responses[f"{_N}/recipes/"] = _recipe_with(regionCode="pt", languageCode="??")
    g.update_recipe("r1", name="Crepes", region_code="ES", language_code="es-ES")
    body = client.calls[-1][2]["json"]
    assert (body["regionCode"], body["languageCode"]) == ("ES", "es-ES")
    # Without an override the unusable values come from the settings.
    g.update_recipe("r1", name="Crepes")
    body = client.calls[-1][2]["json"]
    assert (body["regionCode"], body["languageCode"]) == ("PT", "pt-PT")


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"servingQty": 0}, "servingQty"),
        ({"foodMetaData": {"foodId": "777"}}, "food source"),
    ],
)
def test_update_recipe_checks_kept_ingredients(wapi, change, says):
    import copy

    g, rec, client = wapi
    recipe = copy.deepcopy(_RECIPE)
    recipe["ingredients"][1].update(change)
    rec.responses[f"{_N}/recipes/"] = recipe
    with pytest.raises(ValueError, match=says):
        g.update_recipe("r1", name="Crepes")
    assert client.calls == []
