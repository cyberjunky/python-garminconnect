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
