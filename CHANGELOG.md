# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Numbers in parentheses refer to GitHub issues and pull requests. Releases before
0.3.10 are described on the [GitHub Releases](https://github.com/cyberjunky/python-garminconnect/releases)
page.

## [Unreleased]

### Fixed

- **The one-rep-max reads check `exercise_type`**: `get_one_rep_max()` and `get_one_rep_max_history()` put the exercise type into the request path as given, so a value with a space or a slash was sent to a different path, a blank one left the path with an empty part, and a value that is not a string raised `AttributeError`. Both now accept letters, digits and underscores only (in any case, surrounding spaces ignored) and raise `ValueError` for anything else before any request. `get_one_rep_max()` still reads all exercises when `exercise_type` is `None` or an empty string. (#538)

## [0.3.24] - 2026-12-31

### Added

- **An activity's privacy can be set**: new `set_activity_privacy(activity_id, privacy)` sets who can see an activity: `private` (only you), `subscribers` (your connections), `groups` (your connections and groups) or `public` (everyone), the web app's four choices. Other values raise `ValueError` and nothing is sent. In `demo.py`. (#528)

- **Adaptive plan (Garmin Coach) workouts can be read**: `get_scheduled_adaptive_plan_workouts(start, end)` runs the web app's GraphQL `workoutScheduleSummariesScalar` query and returns the entries that belong to an adaptive plan (`fbtAdaptivePlanId` set), which `get_scheduled_workouts_by_period()` cannot return because Coach workouts have no workout ID. `get_adaptive_workout(workout_uuid)` reads one with its steps (`GET /workout-service/fbt-adaptive/{uuid}`). Both are in `demo.py`. (#535)

### Fixed

- **Gear can be created without a note, and a gear note can be cleared**: `create_gear()` without `notes` and `update_gear(notes="")` sent an empty string, which Garmin rejects with a 400. Both now send `null`, as the web app does. (#529)

- **`add_body_composition()` uploads the values it is given**: numbers were cut off instead of rounded when they were written to the FIT file, so a weight of 80.1 kg was uploaded as 80.09 kg and a BMI of 24.97 as 24.9. Every value is now stored as the nearest one the file can hold. A value the file can't hold, such as a negative one or a weight above 655.34 kg, raises `ValueError`. (#532)

- **A FIT encoder can be printed again**: `str(FitEncoder())` raised a `TypeError` on Python 3; it now returns the hex dump of the file. (#534)

## [0.3.23] - 2026-12-24

### Added

- **Personal records can be added, accepted, discarded and deleted**: `add_personal_record(type_id, value, record_date)` adds a record by hand, as the web app's "Add manual record" dialog does, for running, cycling, swimming, strength and wheelchair run types. `accept_personal_record_candidate()` and `delete_personal_record_candidate()` accept or discard a record Garmin found, `delete_personal_record()` removes a record, and `set_personal_record_type_visible()` shows or hides a record type. `get_personal_record_candidates_for_activity()` lists the candidates one activity set. Each write first checks that the type, candidate or record exists, and sends nothing otherwise. All were tested live on a test account; changing a record's value is left out because Garmin answered 500. All are in `demo.py`. (#509)

- **Activity goals can be created, edited and deleted**: new `create_goal()`, `update_goal()` and `delete_goal()` send what the web app's goals page sends (`POST /goal-service/goal/goal`, `PUT` and `DELETE /goal-service/goal/goal/{id}`). A goal is a total of time, distance, calories or number of activities over 7 days, 30 days, a calendar month or a year, for all activities or one activity type; `get_goals()` lists them. Also new: `get_effective_goal()` and `get_user_goal()` read one daily or user goal, and `delete_weight_goal()` removes the weight goal set with `set_daily_goal("WEIGHT_GRAMS", grams)`. All were tested live on a test account and are in `demo.py`. (#510)

- **Other nutrient goals can be changed**: new `update_nutrient_goals(cdate, goals=None, shown=None, tracking=None)` changes the fiber, added sugar, saturated fat, iron, vitamin A, vitamin D and calcium goals from a day on, which 2–3 of them are shown and in what order, and whether they are tracked. It sends what the web app's Other Nutrient Goals page sends: the settings PUT with the header `version: 2` (without it Garmin answers 200 but keeps the old goals) and a goal on every nutrient. Garmin's settings leave out the goals of hidden nutrients, so those are filled from `get_micronutrient_guidance()` for the profile's age and gender, as the web app does. Tested live (one goal changed and restored; calories, macros and meals unchanged) and in `demo.py`. (#514)

- **More course details from the web app's course pages**: new `get_course_metadata()` (name, owner, sport, privacy and distance without the track), `get_course_lines()` (the track as line segments), `get_course_climbs()` (known climbs on the route), `get_course_onroute_features()` (climbs, reported hazards, unpaved and busy sections), `get_course_demands()` (how hard a cycling course is on each energy system), `search_courses()` (public courses inside a map area, with sport, distance, ascent and name filters), `get_pace_band_summaries()` (PacePro bands made for a course) and `get_power_guides()` (PowerGuide summaries, for all courses or one). All are read-only, checked live on a test account, and in `demo.py`. (#513)

- **Strength benchmarks can be set and deleted**: new `set_strength_benchmark()` saves an exercise's one-rep max, as the web app's benchmark dialog does (`POST /workout-service/benchmarks` for a new one, `PUT /workout-service/benchmarks/{id}` to change it), and `delete_strength_benchmark()` removes it. Strength workouts with a "% of 1RM" target are based on these. Saved benchmarks show up in `get_strength_benchmarks()` with an `id`. (#511)

- **More workout reads**: `get_workout_schedule_summary()` (how many workouts are scheduled in a range, from the Garmin Connect app), `get_workout_schedule_export()` (the web app's schedule export, with each workout's steps), `get_workout_sports()` (the sports a workout can be made for) and `get_workout_sport_type_counts()` (workouts per sport). All were tested live on a test account and are in `demo.py`. (#511)

- **Multi-day activities can be read**: a multi-day activity groups the activities of a trip or expedition over several days. New `get_multi_day_activities()` lists them and `get_multi_day_activity()` reads one. `get_multi_day_activity_activities()`, `get_multi_day_activity_map()`, `get_multi_day_activity_elevation()` and `get_multi_day_activity_notes()` read its activities, tracks, elevation profile and daily notes. `get_multi_day_activity_totals()` and `get_multi_day_activity_daily_stats()` read its totals and per-day stats, `get_multi_day_activity_lifetime_stats()` the totals over all of them, and `get_multi_day_activity_for_activity()` the trip an activity belongs to. These are the requests the web app's multi-day activity pages send. All are read-only, were tested live on a test account, and are in `demo.py`. (#512)

- **Progress summaries per day, week, month or year**: `get_progress_summary_between_dates()` takes a new optional `aggregation` (`lifetime`, `daily`, `weekly`, `monthly` or `yearly`). The default, `lifetime`, returns one total over the whole range as before. The docstring now gives the units (distance and elevation gain in centimeters, durations in milliseconds), and the return type is annotated as the list Garmin sends. (#524)

### Fixed

- **Pace and speed helpers no longer read an unknown unit as metric**: `pace_to_mps()` and `speed_to_mps()` treated any `units` other than `"mi"` or `"mph"` as kilometers, so `"MI"`, `"MPH"` or `"miles"` gave a target about 1.6 times too slow. They now raise `ValueError` for a unit they do not know. (#527)

- **List filters no longer split a single string into letters**: `get_available_metrics(activity_types="running")`, `get_gear_list(gear_statuses="active")` and `get_workouts(sport_type_keys="running")` sent one filter per character (`r`, `u`, `n`, ...). They now raise `ValueError` for a bare string, as `search_courses()` already does for `course_types`. (#526)

- **Wellness stats no longer round or accept bad metric ids**: `get_weekly_wellness_stats()` and `get_monthly_wellness_stats()` sent `int()` of each `metric_ids` entry, so `60.9` became `60`, `True` became `1`, and `0` or negative ids were sent. They now raise `ValueError` for these and send nothing. (#525)

- **Saving tokens no longer locks down an unrelated directory**: writing the token file always set its directory to owner-only (0700), so `login("tokens.json")` did that to the current directory, and a root process saving to `/tmp/tokens.json` did it to `/tmp`. Now only a directory the library creates, or one that holds nothing but token files, is made owner-only. The token file itself is still always readable by its owner only, and saving it in a directory that every user can write to logs a warning, except in a sticky one such as `/tmp`, where users can't replace each other's files. (#521)

- **A rejected token refresh is reported instead of failing every call with 401**: when Garmin refused the refresh token (for example because another process sharing the tokenstore had already refreshed it), the failure was only logged at debug level and every later call failed with `API Error 401` until the process restarted. A request that gets a 401 and whose token refresh is then refused now raises `GarminConnectAuthenticationError` explaining what to do, and `login()` with saved tokens and credentials falls back to a fresh login. A refresh ahead of expiry still keeps a token that works, and a network error or 5xx from the token endpoint still keeps the current token. The README now advises one tokenstore per process. The token endpoint's error body is no longer logged. **Exception type change:** in this situation, writes, uploads and direct `client` calls used to raise `GarminConnectConnectionError("API Error 401")` and now raise `GarminConnectAuthenticationError`, which is not a subclass of it, so code that only catches the connection error should catch both. (#519)

- **A failed timezone lookup no longer sticks**: when the first read of the Garmin profile's timezone failed on a network error, the machine's timezone was used until the next login. The lookup is now repeated once at once and again after a minute. `set_sleep_window()`, `add_nap()` and `set_nap_window()` send times in that timezone, so they raise `GarminConnectConnectionError` without sending anything while it can't be read, instead of saving times that are hours off. Other calls still fall back to the machine's timezone. (#522)

- **`import_activity()` returns Garmin's answer**: it always returned only `{"status": "uploaded", "fileName": ...}`, also when Garmin listed the file as failed. It now includes Garmin's `detailedImportResult` (successes, failures, activity ids), and `status` is `"failed"` when there are failures and no successes. (#522)

- **Gear uuids from `get_gear()` now work in the v2 gear methods**: `get_gear()` returns uuids without dashes, but Garmin's v2 gear endpoint only finds gear by the dashed, lower-case form, so `get_gear_details()` failed with a 404 for them. `get_gear_details()`, `set_gear_status()`, `update_gear()` and `delete_gear()` now convert the uuid to that form, so they take it with or without dashes, in upper or lower case. The legacy gear calls still send the uuid as given. (#518)

- **`get_heat_altitude_acclimation_range()` no longer accepts `monthly`**: Garmin has no monthly series for heat and altitude acclimation, so `aggregation="monthly"` always failed with a 404. It now raises a `ValueError` before any request is sent; `daily` and `weekly` work as before. (#520)

- **A Garmin outage during login is no longer reported as wrong credentials**: when Garmin could not be reached or answered with a 5xx or a block page while checking an MFA code, or its token service failed after the password was accepted, `login()` and `resume_login()` raised `GarminConnectAuthenticationError`. They now raise `GarminConnectConnectionError`; `login()` raises `GarminConnectTooManyRequestsError` when a 429 was involved. A refused password or MFA code is still an authentication error. The login sends the same requests as before, except that it stops after one attempt when the token service and the fallback both fail, instead of submitting the password again for every login method. (#523)

## [0.3.22] - 2026-12-06

### Added

- **Strength progress per exercise**: new `get_exercise_stats()` returns, per day or per month, the sets, reps, volume and heaviest weight of each exercise in your strength workouts (or another set-based activity type such as HIIT). It is the request behind the strength reports of the Garmin Connect mobile app, tested live on a test account. (#504)

- **Activity details from the Garmin Connect app**: new `get_activity_polyline_full_resolution()` (every recorded track point with its time), `get_activity_time_in_gear()` (time in each bike gear with electronic shifting), `get_activity_stamina_time_in_zones()` (time in stamina zones by speed or power), `get_activity_connect_iq_fields()` (Connect IQ data fields recorded with an activity), `get_activity_workouts()` (workouts linked to an activity) and `get_activity_type_for_fit_sport()` (the Connect activity type for a FIT sport and sub-sport). All are read-only and in `demo.py`. (#502)

- **Health Status and other health reads from the Garmin Connect app**: new `get_health_status()` and `get_health_status_range()` return Health Status, the overnight metrics Garmin compares with your baseline, for one day or each day in a range. Also new: `get_body_battery_message()` (the data behind today's Body Battery message), `get_manual_stress_levels()` (stress levels logged by hand), `get_blood_pressure_categories()` (the limits Garmin uses to classify readings, per country), `get_stamina_curve_change()` (the earliest and latest stamina curve in a range) and `get_pushes_goal()` (the wheelchair pushes goal for a day). All are read-only, checked live on a test account, and in `demo.py`. (#500)

- **Sleep notes can be written**: `set_sleep_note(cdate, note)` and `delete_sleep_note(cdate)` set and remove the note on a day's sleep (`PUT`/`DELETE /sleep-service/sleep/dailySleep/{date}/note`), as the web app's sleep page does. Read the note back from `get_sleep_data(cdate)["dailySleepDTO"]["userNote"]`. Both were checked live by reading the day back. (#494)

- **A night of sleep can be added to a day without one**: `create_sleep_window(cdate, sleep_start, sleep_end)` sends the web app's "Add sleep" request. It refuses a day that already has sleep, because Garmin would silently replace it, possibly a night recorded by a watch. (#494)

- **Naps can be added, moved and deleted**: `add_nap()`, `set_nap_window()` and `delete_nap()`, with the requests the web app's nap dialog sends. Garmin only takes a nap that ends today and lasts 5 minutes to 3 hours. (#494)

- **Sleep scores per day and per week**: `get_sleep_scores_daily(start, end)`, which reads ranges over 85 days in pieces, and `get_sleep_scores_weekly(end, weeks)` for up to 52 weeks. (#494)

- **Upload consent can be checked**: new `get_consent_feature(feature_type)` reads one of the account's consent records (`GET /gdprconsent-service/feature/{featureType}`), `get_upload_consent()` reads the `UPLOAD` record, and `has_upload_consent()` returns True only when its `userOption` is `opt-in`. Garmin Connect asks the account owner to agree to this before it stores uploaded data; it was seen on both EU and US accounts. (#493)

- **Upload consent can be granted or declined**: `get_consent_text(consent_type_id="DI_CONNECT_UPLOAD", locale="en-US")` reads the consent text and its current `version` (`GET https://connect.garmin.com/consentTextServices/consentText`). `grant_upload_consent()` sends what the web app's "Agree" sends (`POST /gdprconsent-service/consent/grant`), and `decline_upload_consent()` sends what "Do Not Agree" sends (`POST /gdprconsent-service/consent/revoke/DI_CONNECT_UPLOAD/false`), which keeps the account's data and only works before consent is granted (afterwards Garmin answers 406); uploads may be refused until consent is granted again. Both use the newest version listed in the consent text unless `consent_version` is given, accept locales such as `en-US` or `es-419`, and neither changes the device upload preference. Granting cannot be undone with the library: afterwards declining is refused, and withdrawing consent in Garmin Connect deletes the account's data. (#493)

- **Foods can be searched and looked up**: new `search_foods()`, `get_food_autocomplete()`, `lookup_food_by_barcode()` and `parse_food_description()` (free text such as "2 eggs and toast") query Garmin's food database. The region and language default to the ones in the user's nutrition settings. `get_recent_foods()` lists recently logged foods, `get_nutrition_meals_range()` the meal definitions over a date range and `get_weekly_calorie_summary()` calories per week for the last 52 weeks (the only window Garmin accepts). Reference data comes from `get_nutrition_metadata()`, `get_nutrition_countries_and_languages()`, `get_micronutrient_guidance()` and `get_custom_food_serving_units()`. All are in the new `Nutrition` section of the method reference and in `demo.py` (Nutrition, menu g). (#496)

- **Lifestyle logging can be written, not only read**: `get_lifestyle_behaviors()` lists the built-in and custom behaviors, `set_tracked_lifestyle_behaviors()` chooses which ones are tracked, `log_lifestyle_behavior()` logs one for a day (yes/no, an amount, or amounts per sub-type such as beer or wine) and `clear_lifestyle_behavior_log()` removes the entry. Custom behaviors can be created, renamed and deleted with `create_lifestyle_behaviors()`, `update_lifestyle_behavior()` and `delete_lifestyle_behaviors()` (both refuse built-in behaviors), and `get_lifestyle_auto_logging()` / `set_lifestyle_auto_logging()` read and change the auto-logging setting. The requests are the ones the Garmin Connect mobile app sends (there is no web app page); each was tested live on a test account and read back. Logs only appear in `get_lifestyle_logging_data()` for behaviors tracked on that date. (#492)

- **Lifestyle logging completion over a range**: new `get_lifestyle_logging_stats()` returns, for each day of a range of up to 31 days, how many behaviors were tracked and how many of them were logged. It is the request the Garmin Connect mobile app sends, tested live on a test account with a logged behavior. (#503)

- **Foods can be logged, changed, copied, moved and removed**: new `log_food()`, `update_food_log()`, `delete_food_logs()`, `quick_add_food()` (calories without a food), `copy_food_logs()` and `move_food_logs()` send the requests the web app's food log sends. `recognize_food_image()` returns the foods Garmin finds in a meal photo, as the mobile app's photo logging does. `update_nutrition_meals()` changes meal names, time windows and goals, `update_nutrition_settings()` the calorie and macro goals, and `calculate_nutrition_goals()` returns Garmin's recommended goals without saving them. (#497)

- **Custom foods, custom meals and favorites can be managed**: new `create_custom_food()`, `update_custom_food()` and `delete_custom_food()` (one serving with calories and any of the nutrients in `CUSTOM_FOOD_NUTRIENTS`), with `get_custom_foods()` and `get_custom_food()` to read them. `create_custom_meal()`, `update_custom_meal()` and `delete_custom_meal()` build meals from foods in Garmin's database or your custom foods, `get_custom_meals()` and `get_custom_meal()` read them, and `log_custom_meal()` logs every food of a meal at once, as the web app does. `add_favorite_food()`, `remove_favorite_food()`, `set_custom_meal_favorite()` and `get_nutrition_favorites()` manage favorites, and `upload_nutrition_image()` and `delete_nutrition_image()` add and remove the photo of a custom food or meal. All send the requests the Garmin Connect web app sends; in `demo.py` (Nutrition, options m to C). (#498)

- **Recipes can be created, read, changed and deleted**: new `create_recipe()`, `get_recipes()`, `get_recipe()`, `update_recipe()` and `delete_recipe()`. A recipe is built from foods in Garmin's database or your custom foods and says how many servings it makes; it is addressed by its `foodId`. `update_recipe()` renames it, changes its servings or details, or replaces its ingredients (an ingredient you keep gets its new amount, the others are removed). `upload_nutrition_image()` and `delete_nutrition_image()` now also take `"recipe"`. `PATCH` requests are now supported by the API client. In `demo.py` (Nutrition, options D to H). (#499)

### Changed

- `set_sleep_window()` now refuses a window of 24 hours or more and a `cdate` that is not the date of `sleep_end` (the day you woke up, in that datetime's timezone), before sending anything. The local timestamps it sends are now in the timezone of your Garmin profile; Garmin recalculated them from that timezone already, so what Garmin shows does not change. (#494)

- **Missing upload consent has its own error**: Garmin answers HTTP 412 Precondition Failed with a reason code when the account has not granted upload consent (seen on `create_manual_activity()` for every account tested), and that now raises `GarminConnectConsentRequiredError` instead of a plain `GarminConnectConnectionError`. A 412 without a reason code is some other precondition and stays a `GarminConnectConnectionError`. Its `reason_code` is Garmin's `reasonCode` (for file uploads, the code of the upload's failure message): 1 when the account owner declined, 2 when they never answered. For file uploads only code 1 has been seen. Fix it with `grant_upload_consent()` or by agreeing in Garmin Connect, and check it with `has_upload_consent()`. It subclasses `GarminConnectConnectionError`, so existing handlers keep working, and `import_activity()` and `upload_activity()` pass it on unchanged instead of wrapping it. (#493)

- **The strength-exercise catalog now has 1,830 exercises in 53 categories, each verified against Garmin**: every name was uploaded in a strength workout on a test account and kept only if Garmin stored it unchanged. All 53 categories were accepted, and 52 of them have entries: `BIKE` is in `CATEGORIES` but has none, because the `Bike` label belongs to `BIKE_OUTDOOR`. New are, among others, yoga poses (`POSE`), pilates and mobility moves (`MOVE`), `INDOOR_ROW`, `STRETCH` and `UNKNOWN`. 38 of the 53 categories also have a category-only entry (`exercise: ""`), so old generic names such as `resolve("Cardio")` keep working; the others have none because an exercise already uses the category's name (e.g. `Crunch` is `CRUNCH`/`CRUNCH`). Where Garmin gives two exercises the same label (a wheelchair variant, or the same move in two categories), the exercise that had the name before keeps it and the other gets a suffix, such as `Dumbbell Row (Wheelchair)` or `Hip Circles (Warm Up)`, so every name resolves to exactly one exercise and every old name except the removed `Barbell Shoulder Press` (below) resolves to the same exercise as before. `resolve()` and `find()` treat runs of whitespace, such as the non-breaking space in Garmin's `Half Roll Up` label, as one ordinary space. `Barbell Shoulder Press` (`SHOULDER_PRESS`/`BARBELL_SHOULDER_PRESS`) was removed: Garmin stores that name as empty. Each exercise now also carries its primary and secondary muscles (17 groups, Garmin's typos such as `ADBUCTORS` normalised) and equipment (33 types), taken from the workout editor's own data, with `by_muscle()` and `by_equipment()` to filter on them. (#491)

### Fixed

- **The login ticket no longer reaches logs or error messages after MFA**: when the token exchange after an MFA code failed and the fallback request then failed on the network, the raw `requests` error, whose text holds the request URL with its `?ticket=ST-...` login ticket, left `login()` and `resume_login()` unredacted and was logged by `Garmin.login()`. The error is now raised as a `GarminConnectConnectionError` with the ticket redacted and without the original exception attached. With `prompt_mfa`, such a failure now moves on to the next login strategy, as a token rejected after MFA already did, instead of ending `login()`. (#508)

- **`login()` with `return_on_mfa=True` now loads the profile when no MFA is needed**: it returned straight after the credential login, so `display_name`, `profile_id` and the timezone stayed unset and calls that need them failed. A login that installs another account's tokens now also drops the previous account's profile and per-account caches. (#496)

- **Strength workout weights are sent in kilograms**: `create_strength_exercise_step()` and `create_strength_timed_step()` multiplied `weight_kg` by 1000 before sending it, so a 120 kg target showed as 120,000 kg in Garmin Connect. Workout templates take `weightValue` in the unit named by `weightUnit`, so the value is now sent as is. Completed-activity exercise sets still report weight in grams. Tested live by uploading a workout and reading it back. (#505)

- **`example.py` no longer crashes on a day without data**: Garmin sends the summary keys with null values on such a day, so printing the calories raised `TypeError`. Missing values now print as 0 and a missing resting heart rate as n/a. The example also takes "today" from the Garmin profile's timezone (`api.today()`), like the library does, instead of the machine's date. (#495)

### Development

- **The strength-exercise catalog can be refreshed without copying HTML from the browser**: `scripts/generate_exercises.py --fetch` downloads the exercise translations Garmin Connect publishes without a login and prints how many candidate categories and exercise names they hold. `--verify --tokens PATH --i-understand-this-writes` then checks each candidate against Garmin and writes `garminconnect/exercises.py`: Garmin rejects an unknown category with HTTP 400 but silently blanks an unknown exercise name, so each category is uploaded alone in a temporary strength workout, the names are uploaded in batches of 50, and a name is kept only if it reads back unchanged. The script deletes every temporary workout again, even when the run fails; any it cannot delete are printed and the run exits with an error, so delete those by hand. `--cache` lets an interrupted run resume (use a new file for each refresh: cached results are not tested again); `--from-cache` writes the catalog again from that cache without logging in or uploading anything. Because it creates and deletes many workouts, use a throwaway test account. `--metadata DIR` adds muscles and equipment from the web app's `Exercises.json` / `exerciseToEquipments.json`, saved from the browser. A catalog generated this way gives each entry `display_name`, `primary_muscles`, `secondary_muscles` and `equipment` (empty lists when unknown), adds `by_muscle()`, `by_equipment()` and `EQUIPMENT_NAMES`, and keeps the existing names, `EXERCISES`, `BY_NAME`, `CATEGORIES`, `resolve()` and `find()` working. An accepted category also gets one category-only entry with `exercise` `""`, unless an exercise already uses its name; these replace the old generic entries such as `("Cardio", "CARDIO", "CARDIO")`, because Garmin stores a generic name as an empty name anyway, so a workout built from them behaves the same on Garmin, and `resolve()` of the old names (e.g. `resolve("Cardio")`) keeps working. The picker-HTML mode still works and now also gives every row a unique name. (#491)

- **`scripts/generate_exercises.py --check` tests the shipped catalog against Garmin without rewriting it**: with `--tokens PATH --i-understand-this-writes` it reads `garminconnect/exercises.py` (or `--catalog PATH`) without importing it, uploads every category and exercise name in temporary strength workouts the same way as `--verify`, deletes them all again, and prints the categories and names Garmin no longer accepts. The names of a category Garmin rejects are not uploaded on their own; they are all listed as rejected with it. With `--cache`, results already in the cache are reused without testing them again, so use a new cache file for a current check. With either mode, an upload that fails with a network error may still have created a workout the script cannot delete, so check the account for leftovers afterwards. It downloads nothing, never writes the catalog, and exits with status 1 when anything was rejected or a temporary workout could not be deleted, so a maintainer can re-run it after a Garmin update to see whether the catalog needs regenerating. (#491)

## [0.3.21] - 2026-11-28

### Added

- **Dog profiles can be read, created, edited and deleted**: as in the Garmin Connect web app, including the dog's photo, dog activity stats and `set_activity_dogs()` for the dogs on an activity. Weight is in grams whatever the unit setting. Tested live; the China host is untested. (#485)

- **The start and end of a night's sleep can be changed**: new `set_sleep_window(cdate, sleep_start, sleep_end)` moves when the sleep recorded for a day began and ended, like the web app's "Edit sleep" dialog on the Sleep page. It reads the day's sleep record with `GET sleep-service/sleep/dailySleep?date`, replaces the four start and end timestamps and sends the whole record back with `PUT sleep-service/sleep/dailySleep/{id}`, the URL and method the web app uses. Start and end must be timezone-aware datetimes, so a night is never shifted by guessing the timezone; the method returns the record read back after the write and raises `ValueError` when the day has no sleep record. (#484)

- **The primary wearable can be set**: new `set_primary_activity_tracker(device_id)` chooses the device Garmin uses for daily health metrics such as steps, stress and sleep (the web app's "Primary Wearable"), next to the existing `set_primary_training_device()`. It sends the request the web app's Device Priority page sends, a `PUT` to `device-service/deviceservice/device-info/{id}/primary-activity-tracker`; the device ID is in the URL and no body is needed. Tested live by switching the primary wearable from one device to another and back: Garmin answers 204, `get_primary_training_device()` shows the new device with `primaryWearableDevice: true`, and the primary training device stays unchanged. The two roles are independent: `set_primary_training_device()` alone leaves the primary wearable where it was. (#483)

- **Photos can be added to and removed from an activity**: new `upload_activity_image(activity_id, image_path)` adds a JPEG or PNG the way the Garmin Connect web app does (a multipart `POST` to `activity-service/activity/{id}/image`) and returns the new image, including its `imageId`; `delete_activity_image(activity_id, image_id)` removes one (`DELETE …/image/{imageId}`). Until now photos could only be read with `get_activity_images()`. Both are in `demo.py` (Activities & Workouts, options E and F). (#482)

### Fixed

- **A network or server error while loading the profile no longer looks like a rejected token**: `login()` reported any failure to fetch the social profile or user settings as `GarminConnectAuthenticationError`, including SSL errors, timeouts, DNS failures and Garmin 5xx responses. Callers could not tell "retry later" from "log in again", and with saved tokens plus a username and password, the stale-token fallback threw away working tokens and ran a full credential login (with possible MFA prompts and rate limits). Only a 401/403 or invalid profile data is now an authentication error; a 429 raises `GarminConnectTooManyRequestsError` and other failures raise `GarminConnectConnectionError`. (#486)

### Development

- **Releases are published to PyPI by GitHub Actions with trusted publishing**: publishing a GitHub release tagged `X.Y.Z` checks the tag against the package version, runs the tests, builds the package and uploads it, without a stored PyPI token. The manual `pdm run publish` script is removed. (#488)

## [0.3.20] - 2026-10-23

### Added

- **Two-step MFA can finish in another process**: with `return_on_mfa=True`, `login()` now returns `("needs_mfa", client_state)`, where `client_state` is JSON-serializable data describing the pending login (session cookies, login flow, browser fingerprint and region). Passing it to `resume_login()` on a new `Garmin` instance finishes the login there, so a web app can complete it across requests, restarts or servers without asking Garmin for another code. The instance that started the login still uses its own session, so existing callers are unaffected. `client_state` contains session cookies; store it as securely as a password. (#473)

### Fixed

- **The mobile login works again instead of always returning 429**: since April it posted the credentials straight to `/mobile/api/login`, without first loading the sign-in page as the iOS app's web view does. Without that page's cookies and Referer, Garmin answers with 429 even when nothing is rate limited; the same request after loading the page is processed normally. The page is loaded first again, with a short pause before the credentials are sent. (#479)
- **A login blocked with HTTP 427 is reported as a rate limit**: Garmin's widget login page has started answering blocked attempts with the non-standard status 427 alongside 429s from the other strategies. It counted as an ordinary failure, so the "all strategies rate limited" error was missed and, when the widget ran last, callers got a generic connection error instead of `GarminConnectTooManyRequestsError`. 427 is now treated like 429 throughout the login. (#477)

### Development

- **The unit tests no longer contact Garmin**: login tests that patched only some strategies let the others run for real, so every full test run sent about 40 login requests with fake credentials to sso.garmin.com from the developer's IP. All network access is now blocked in unit tests. (#478)

## [0.3.19] - 2026-10-16

### Added

- **Gear notes can be read and edited**: new `update_gear(gear_uuid, notes=..., name=..., max_usage_distance_km=..., ...)` edits a piece of gear the way the Garmin Connect web app does (a `PUT` of the complete gear object to `gear-service/gear/v2/{uuid}`; Garmin rejects partial bodies), and `delete_gear(gear_uuid)` removes one. Notes were never part of the legacy `get_gear()` record; `get_gear_list()` and `get_gear_details()` return them. Tested live: an edited note persists and is shown in Garmin Connect. (issue 420)
- **More edit calls, each checked live against Garmin**: `update_activity()` (generic partial update of an activity), `update_blood_pressure()` (note of an existing reading — Garmin only stores the note on this call; values need delete + re-add), `set_steps_goal()` (manual step goal or back to automatic), `set_daily_goal()` (intensity minutes, floors, hydration, weight goal), `update_heart_rate_zones()` / `update_power_zones()`, `update_user_settings()`, `set_primary_training_device()`, and calendar notes (`create_calendar_note()`, `update_calendar_note()`, `delete_calendar_note()`). `add_weigh_in()` now also sends the local `date` and `add_hydration_data()` the `userProfileId`, as the web app does. The legacy `set_gear_default()` endpoint returns 404 for gear created through the v2 API; `update_gear(activity_type_keys=...)` is the working alternative and its docstring says so.
- **165 new methods covering the endpoints the Garmin Connect web app uses**: every API call the web app makes was compared with the library and the missing ones were added. The new methods are documented, with the exact request each one sends and whether it was verified against a live account, in [docs/API_ENDPOINTS.md](docs/API_ENDPOINTS.md). Highlights:
  - *Performance*: `get_max_metrics_latest()`, `get_training_readiness_range()`, `get_weekly_training_status()`, heat/altitude acclimation, cycling ability, running economy, stamina curve, power curve, critical swim speed, glucose, heart rate zones v2, biometric statistics, power-to-weight history, fitness age v2 with daily/weekly history, personal-record candidates/types/per-activity.
  - *Daily statistics*: `get_daily_stats()` (steps/pushes/calories with aggregations), daily and weekly series for heart rate, stress, Body Battery, intensity minutes, respiration, floors, hydration and calories, monthly steps, averages, lifetime totals, `get_daily_summaries()` for a date range, week-average resting HR, full hydration data.
  - *Wellness*: SpO2 with acclimation, daily movement, step goal, sync timestamp, hourly intensity minutes, weekly/monthly wellness and activity statistics, `get_daily_sleep()` (sleep-service), naps, weekly/overall sleep statistics, Health Snapshot sessions (list, detail, epochs, FIT download), nutrition status and calorie summary.
  - *Weight & blood pressure*: latest/first weight, last weight per day, weight snapshot, weekly weight; blood pressure day view, last reading per day, weekly aggregates.
  - *ECG*: `get_ecg_daily()`, `get_ecg_list()` and `get_ecg()` from the `ghs.connect.garmin.com` service.
  - *Goals, badges, challenges, profile*: effective daily goals, user goals, weight goal, badge attributes/detail/latest/per-activity/per-day, virtual (expedition) challenges, active ad-hoc challenges, `get_personal_information()`, user profile base, privacy settings, usage indicators, jet lag status.
  - *Activities*: `search_activities()` with the web app's full filter set, fastest splits, favorites, laps, rounds, step/jump/sub-second/swim details, map details, polyline, power curve, previous/next activity, event types, matched segments, `set_activity_favorite()`.
  - *Gear & devices*: gear v2 list/detail/status/types/make-models, gear on an activity (v2); all/historical/active devices, device record, app info, sensors, device message queue, displayed activities, `update_device_settings()`, multi-day solar gain.
  - *Workouts, plans, calendar, courses*: scheduled workouts by period (includes adaptive plans), workout counts/sport types/type dictionaries, strength benchmarks, copy/reschedule/send-to-devices; active plans, plan tasks, plan catalogue search, schedule/delete plan; calendar year/week/events/upcoming/primary event and event CRUD, move calendar item; courses list/detail/CRUD/download/import/convert/favorites, PacePro bands; PDF report export flow.
- **Extended existing methods (all optional, backwards compatible)**: `get_workouts()` gains the library page's filters and sorting; `get_training_plans()` gains `limit`/`start`/`status`; `get_personal_record()` gains `include_history`/`months`; `get_endurance_score()` and `get_max_metrics_range()` gain `aggregation` (and `sport`); `get_nutrition_daily_food_log()` sends `includeGoals`/`includeNutrition` like the web app; `request_reload()` accepts a device id; `get_menstrual_data_for_date()` sends `todayDate` as the web app does.
- **GraphQL**: all 53 operations the web dashboard sends to the GraphQL gateway are documented in [docs/graphql_operations.md](docs/graphql_operations.md) for use with `query_garmin_graphql()`.
- **User timezone helpers**: new `get_user_timezone()` returns the IANA timezone from your Garmin profile (for example `Europe/Paris`), and `today()` / `now()` give the current date and time in that timezone. Garmin evaluates "today" in the profile timezone, so use `api.today()` rather than `date.today()` when asking for today's data.
- **Method reference in the README**: every public method, grouped by domain, with its parameters and a one-line description. `scripts/gen_method_reference.py` generates it from the docstrings and a test fails when it is out of date. Unclear or missing docstrings were rewritten for it.
- **Demo**: the 100 new read methods are available from the existing menu categories (Training Plans is now "Training Plans & Calendar"), plus a new "Activity Details & Courses" category for per-activity details, activity search and courses. Interactive entries for the edit calls (gear notes, delete gear, step and daily goals, calendar note, blood pressure note, primary training device, rename activity) ask before writing.

### Changed

- **The `Garmin` class is now assembled from one module per data domain** in the new `garminconnect.api` package: `base` (construction, login, transport, profile), `activities`, `health`, `metrics`, `body`, `achievements`, `gear`, `devices`, `workouts`, `training` (plans, calendar, courses, reports), `womens_health` and `golf`, with the shared constants and validation helpers in `api/_common.py`. `from garminconnect import Garmin` and every constant and helper previously importable from the package still work; `Garmin.ActivityDownloadFormat` and `Garmin.ActivityUploadFormat` are unchanged. The only internal move that affects test code is that `_fmt_ts_utc` is now patched at `garminconnect.api.womens_health._fmt_ts_utc`.
- **`garminconnect.client` is now a package** split by concern: `constants`, `sso` (login strategies and MFA), `session` (ticket exchange and token refresh), `tokens` (token store and JWT helpers) and `transport` (authenticated requests). Every name that was importable from `garminconnect.client` still is, including the optional-dependency flags `HAS_CFFI`/`HAS_UA_GEN`, so existing imports and test patches keep working. Duplicated code was folded into shared helpers: one TLS-fingerprint rotation loop and one credential-response handler serve both the mobile and portal flows, the `post`/`put`/`delete` wrappers share one implementation, the two DI token requests share one, and JWT_WEB cookie extraction and SSO page parsing each live in one place.

### Fixed

- **"Today" no longer follows the machine clock**: every default date and timestamp the library fills in itself (the lactate-threshold and power-to-weight lookups, the next scheduled workout, menstrual reports and calendar updates, and the local timestamps of new weigh-ins, body-composition entries, blood-pressure readings and hydration logs) is now computed in your Garmin profile timezone. On a host running in UTC these used to lag behind your real day every evening, so "today" silently returned or wrote yesterday's data. Timestamps you pass in without an offset are now also read as your profile's local time rather than the host's. Nothing changes when the host and your profile share a timezone.
- **README**: the demo method and category counts match the demo again (262 methods in 15 categories).
- **Demo**: dates are evaluated when a menu option runs, not once at startup, so a session left open overnight no longer keeps using yesterday; once logged in they follow your profile timezone.
- **`get_progress_summary_between_dates()` sends `groupByParentActivityType` as `true`/`false`**, the form the web app uses, instead of Python's `True`/`False`.
- **Walking and hiking workouts raise a clear error instead of uploading without a sport type**: Garmin has no walking or hiking workout sport type (see `get_workout_types()["workoutSportTypes"]`), so `upload_walking_workout()` and `upload_hiking_workout()` sent IDs Garmin discarded and the workout was stored with no sport type. Both now raise `ValueError`; `WalkingWorkout` and `HikingWorkout` stay importable. The demo's walking and hiking sample uploads are removed.
- **Upload errors show Garmin's message text**: a rejected upload such as a duplicate now raises `API Error 409 - Duplicate Activity.` instead of including the raw `{'code': 202, 'content': ...}` structure, and error details that are not text are left out.
- **HTTP errors keep their response**, so `get_gear_activities()` and `get_gear_stats()` return their empty result on a 404 instead of raising, and `import_activity()` reports a duplicate upload (409) as such. Thanks [@mifuha](https://github.com/mifuha)! (#470)
- **Login no longer fails reading the JWT_WEB cookie on a plain `requests` session**: the lookup assumed curl_cffi's `cookies.jar`, which a `requests` session does not have, so the `+requests` strategies and JWT_WEB refresh raised `AttributeError`.
- **An unexpected SSO login response is no longer written to the debug log**; only its HTTP status and response type are, since the body can hold account data.
- **Tokenstores on systems with a root-owned `/home` symlink work again** (Fedora Silverblue, FreeBSD): the symlink check now allows symlinks owned by root, which a user cannot plant. Symlinks owned by anyone else are still rejected, and on Windows every symlink still is.
- **Errors that cannot succeed on retry fail at once**: a failure with no HTTP status is retried only when a network error caused it, as documented, instead of sleeping through every retry.
- **`add_hydration_data()` rejects `True`/`False`, NaN and infinity** instead of logging 1 ml or sending invalid JSON.
- **Clearer error when `curl_cffi` is missing**: login warns up front that the browser-impersonating strategies are unavailable, and the final "all login strategies exhausted" error names the missing package as the likely cause, instead of only reporting a Cloudflare 403.

## [0.3.18] - 2026-10-15

### Added

- **Jet Lag Adviser trips**: new `get_jetlag_trips()`, `add_jetlag_trip()`, `update_jetlag_trip()` and `delete_jetlag_trip()`. Tested live on a real account, including multi-leg trips in both directions, trips in the past, and a start date before the first flight. Garmin doesn't look up locations, so each place needs its UTC offset on that date (between `-12:00` and `+14:00`), and each time is the local time at that place, without an offset. (#457)
- **Activity photos**: new `get_activity_images(activity_id)` returns the photos attached to an activity as a list of `{imageId, url, photoDate}`, or `[]` when there are none. The URLs expire after 24 hours, and the `hasImages` flag in `get_activities()` results isn't a reliable sign that an activity has photos. (#454, #455)
- **Timed strength exercises and per-step notes**: new `create_strength_timed_step()` and `create_strength_timed_set()` for exercises done for time (planks, carries). Every strength helper also accepts an optional `description`, a per-step note such as a form cue. Tested live: Garmin stores the time-based steps and the descriptions as sent. (#458, #466)
- **Swim CSS offset targets**: new `SwimCssOffsetTarget(offset_seconds=...)` sets a pace target relative to your Critical Swim Speed, as the secondary target. The targeted step helpers now also accept a secondary target without a primary one. Tested live: Garmin Connect shows the step as CSS +5s. (#456)
- **Skip the last rest in a repeat**: `create_repeat_group()` takes an optional `skip_last_rest_step`, which leaves out the final rest of a repeat group. Works fully on newer watches (roughly FR955 and later). (#452)
- **Type information**: the package now ships a `py.typed` marker, so mypy and other type checkers use its annotations.
- **Python 3.14** is now tested in CI.
- **Demo**: new menu entries for jet lag trips (Hydration & Wellness), activity photos (Activities & Workouts), and sample uploads for swim CSS targets and timed strength sets. The two sample uploads read the workout back to show what Garmin stored.

### Fixed

- **IDs are no longer silently rounded down**: every method that takes an ID (activities, workouts, devices, weigh-ins, trips, training plans, golf scorecards) used to cut off anything after the decimal point, so `delete_activity(1.9)` would have deleted activity 1. Values like `1.9` and `"1.9"` are now rejected before any request is sent. Integers, `"123"` and `123.0` still work. (#465)
- **Clearer error when the API refuses a call after login**: when the test call made after login gets a 403, the "token rejected by API tier" error now notes that a 403 can mean Garmin is blocking your client or network, not rejecting your token. A 401 (an actually refused token) is unchanged. The status is also read more reliably from the error, so a server error whose text happens to mention "403" no longer counts as a rejected token. (#444, #467)
- **API error responses are no longer logged**: when an API call fails, the debug log now records only the status code, not the full response body, which could contain account or session details. (#464)
- **Token exchange errors are no longer logged**: when the login token exchange fails, the debug log records only the status code, not Garmin's error response. (#468)
- **Demo**: the HTML health report's Step Goal card now actually shows, filled from the daily summary. (#462)

### Docs

- The Authentication section now says that login uses the iOS app's client ID (`GCM_IOS_DARK`), not the Android one, and the token exchange is described as it actually happens. (#461)
- README method counts updated to 164+ across 14 categories.
- Fixed formatting in a README code example that newer ruff versions flagged, which had been failing CI. (#463)
- New `CONTRIBUTING.md` and this changelog. The login-strategy diagnostic script moved to `scripts/test_strategy.py`.

### Thanks

- [@aaronspruit](https://github.com/aaronspruit) for the Jet Lag Adviser methods (#457), tested live across every edge case Garmin accepts.
- [@cpruijsen](https://github.com/cpruijsen) for `get_activity_images()` (#455).
- [@fasoxy-it](https://github.com/fasoxy-it) for the swim CSS offset target (#456).
- [@MartinDejmal](https://github.com/MartinDejmal) for `skip_last_rest_step` (#452).
- [@danihrndzld](https://github.com/danihrndzld) for the authentication docs fix (#461) and the demo Step Goal card fix (#462).
- [@mukhtadir-syed](https://github.com/mukhtadir-syed) for the detailed, live-tested report behind the timed strength steps and per-step notes (#458).

## [0.3.17] - 2026-09-29

### ⚠️ Breaking

- `get_goals()` now counts from 1 (new default `start=1`; `start=0` returned no goals), and `start=0` raises `ValueError` there and in the badge challenge methods, where Garmin already rejected it. If you pass `start=0` to these methods, use `start=1`. (#441, #445)

### Added

- **Workout intensity targets:** interval steps can now have a pace, speed, cadence, power or heart-rate target, either as a custom range or as one of your configured zones, with an optional secondary target (e.g. power + cadence for cycling). Use `create_targeted_interval_step` / `create_targeted_distance_interval_step` with `PaceTarget`, `SpeedTarget`, `CadenceTarget`, `CustomPowerTarget`, `PowerZoneTarget`, `CustomHeartRateTarget` or `HeartRateZoneTarget`. `pace_to_mps` and `speed_to_mps` convert min/km, min/mi, km/h and mph to the m/s Garmin expects. Thanks @Silver-Saucepan! (#440, #446)
- **Training load:** `get_training_four_week_load_balance(cdate)`, `get_daily_training_status(cdate)` and `get_training_load_activities(startdate, enddate, metrics=None, activitytype=None)` for training load balance, daily training status (acute/chronic load) and per-activity training load. Thanks @brycehenson! (#437, #447)

### Fixed

- Timestamps with a timezone offset (e.g. `"2026-07-01T08:45:00+05:45"`) passed to `add_body_composition` and the other FIT-based uploads are now stored at the correct time; previously the offset was ignored and the time was treated as local time on the machine. Timestamps without an offset behave as before. Thanks @bensynapse! (#438)
- Clearer errors when upgrading from garth-based versions: `login()` now says so when it finds old garth tokens, and API calls without `login()` say to call it first. (#448)
- Login 429 errors no longer claim the IP is rate limited; Garmin can also block based on the client fingerprint. (#449)

### Demo & docs

- The running and cycling upload examples now use intensity targets: the running workout has a 4:30–4:50 min/km pace target on its intervals, and the cycling workout 220–250 W power with an 85–95 rpm cadence secondary target.
- The new training load methods are available under Advanced Health Metrics (options g, h, i).
- The README has a new "Upgrading from 0.2.x (garth)" section.

## [0.3.16] - 2026-09-18

### Added

- New menstrual-cycle write methods: `update_menstrual_daily_log()`, `update_menstrual_calendar()`, `init_menstrual_cycle_setup()`, `confirm_menstrual_period_start()`, and `update_menstrual_settings()` — previously only reads (dayview/calendar/pregnancy snapshots) were supported; recording a daily log, editing period dates, running first-time cycle setup, or changing tracking settings required going through Garmin Connect's own UI. Payload shapes were checked against live requests where practical; `init_menstrual_cycle_setup()`/`confirm_menstrual_period_start()` request shapes come from the frontend and haven't been exercised live on an already-configured account, so treat those two with extra care. Writes are full snapshots, not field-level merges — see each method's docstring for exactly what gets cleared vs. preserved when a field is omitted.
- New read methods alongside the writes: `get_menstrual_last_confirmed()`, `get_menstrual_cycle_summary()`, `get_menstrual_reports()`.
- `demo.py`: interactive menu entries for all of the above (Hydration & Wellness category), consistent with every other write in the demo — no extra confirmation step beyond the normal input prompts.

### Fixed

- `get_goals()` silently returned `[]` (HTTP 200, no error) for newer goal types — custom accumulation goals with a date range, created via the current Garmin Connect UI. Root cause: `goal-service/goal/goals` requires a `Sec-Fetch-Site: same-origin` header for these goal types; browsers always send it on a same-origin request, but this client didn't send any `Sec-Fetch-*` headers before. (#431, #434)
- `update_menstrual_settings()` could clobber fields the caller didn't pass — it now GETs the current profile and merges the caller's keys onto the existing `userMenstrualCycleSettings` before the PUT, so omitted tracking flags are preserved.
- Two formatting-only nits from the menstrual-writes change (an unnecessary line wrap in a demo error message and in `get_menstrual_reports()`'s URL construction).

### Docs

- README method/category counts updated to 154+ across 14 categories (Hydration & Wellness now 20 methods, up from 12).

### Thanks

- [@TSHOGX](https://github.com/TSHOGX) for the menstrual-cycle write methods (#432) — payload shapes checked against live requests, not guessed.
- [@skweeker](https://github.com/skweeker) for reporting the `get_goals()` regression (#431) and isolating the root cause via curl — narrowing it down to one missing header made the fix straightforward.

## [0.3.15] - 2026-09-12

### Fixed

- Bumped version number in `pyproject.toml` file

## [0.3.14] - 2026-09-12

### Fixed

- `daily_sleep.avg_respiration_value` was aliased to the wrong API field (`avgRespirationValue`, which never matches a real response) — corrected to `averageRespirationValue`, so this field now actually populates instead of always being `None`. `lowestRespirationValue`/`highestRespirationValue` were already correct. (#427)
- `set_blood_pressure()`'s `pulse` parameter is now optional (`int | None = None`) — Garmin Connect's own UI allows saving a blood-pressure entry without a heart-rate value, but the library required one. When omitted, `pulse` is left out of the outgoing payload entirely rather than sent as a placeholder. (#426, #428)
- `demo.py`'s local blood-pressure range checks (systolic/diastolic/pulse) didn't match `set_blood_pressure()`'s own validation ranges, so a value the demo accepted could still be rejected by the API, and vice versa. All three ranges now match the library exactly (systolic 70-260, diastolic 40-150, pulse 20-250).
- `demo.py`'s category-menu key dispatch checked the pressed key against a hardcoded whitelist string *before* checking the real menu — any new uppercase option key (most recently `[B]` for the new "next scheduled workout" option) silently became unreachable, printing "Invalid selection" even though it was a real, listed menu entry. The whitelist is gone; the existing options-dict lookup right below it is now the sole (and already-correct) source of truth, so this class of bug can't recur.

### Added

- New `get_next_scheduled_workout()` — returns the earliest upcoming calendar-service workout (today or later), checking the current and next calendar month, since `get_scheduled_workouts(year, month)` already required callers to fetch and merge two months manually for a sensible "what's next" view. **Known limitation**: this only sees whatever Garmin's `calendar-service` endpoint has already committed to the visible calendar — for adaptive/Coach training plans, the Garmin Connect app can show upcoming sessions this endpoint doesn't return at all (confirmed live against a real account with an active Coach plan). That fuller view lives behind a different, session-cookie-authenticated API this client doesn't use. Documented on the method. (#429)
- `demo.py`: new interactive menu option `[B]` for `get_next_scheduled_workout()`.

### Docs

- README's "Total API Methods" wording corrected from "unique endpoints" to "methods" — `get_next_scheduled_workout()` composes two calls to the existing `get_scheduled_workouts` endpoint rather than adding a new remote endpoint. Method/category counts updated to 146+ across 14 categories.

## [0.3.13] - 2026-09-09

### Added

- `get_activities()` now accepts an `activitysubtype` filter (e.g. `activitytype="fitness_equipment"`, `activitysubtype="strength_training"`) for narrower activity searches. (#419)
- New `create_gear()` method to register a new piece of gear (e.g. a pair of shoes) directly via the API — previously only linking/unlinking *existing* gear was possible. (#418, #424)
- `get_personal_record()`'s docstring now documents the running `typeId` schema (1 km / 1 mile / 5 km / 10 km / half marathon / marathon / longest run) and what `value` means for each. (#423)

### Fixed

- `resume_login()` after a token-store login no longer permanently loses `display_name` on an incomplete/transient profile fetch — the fetch is retried, and the documented fallback behavior for genuinely new/empty accounts (no display name configured) is preserved. Previously this silently broke every endpoint that needs a display name (`get_rhr_day`, `get_sleep_data`, `get_personal_record`, etc.) for the rest of the client's lifetime. (#421, #422)
- `get_activities()` response handling normalized so a dict-shaped response (`{"activityList": [...]}`) is handled the same as a plain list. (#419 follow-up)
- `create_gear()` rejects non-finite (`inf`/`nan`) and sub-unit usage-limit values instead of raising an uncaught `OverflowError` or silently rounding to 0 (which collides with the "no threshold" sentinel), and rejects a non-list `activity_type_keys` instead of silently iterating it character-by-character.

### Demo (`demo.py`)

- New interactive menu option to create gear, prompting for type/brand/model/usage tracking/activity associations.
- New interactive activity type/subtype filter picker — pulls the live type list from `api.get_activity_types()` instead of requiring a config edit.
- "Get personal records" now decodes and formats values instead of dumping raw numbers: running records show as times (`m:ss`/`h:mm:ss`) or distance (`km`), and step-count/goal-streak records (most steps in a day/week/month, longest/current goal streak) are now decoded too — all confirmed against a real account. Anything outside the confirmed set is still shown in full (never hidden), just unlabeled.
- Lets you look up a personal record's source activity (needed for longest-run duration, which isn't in the record entry itself).

### Docs

- README's API coverage stats corrected — was significantly stale (missing an entire "Activity Editing" category, wrong Training Plans count); now 145+ methods across 14 categories, recomputed directly from `demo.py`.

## [0.3.12] - 2026-08-22

### Fixed

- `resume_login()` no longer discards the pending MFA session when a submitted code is wrong or the verification attempt is rate-limited, you can now retry with the correct code on the same client instead of the retry failing unconditionally. (#416)

## [0.3.11] - 2026-08-19

### Added

- Added `download_health_snapshot(requested_date)`, which downloads the Health Snapshot ZIP for a given calendar date — data not included in the regular activity/wellness export. (#415 by @LyzardKing)
- Wired into `demo.py` under System & Export ("Download Health Snapshot ZIP for today").

### Security

**Token storage**
- Token writes now use an unpredictable temp filename with exclusive (`O_EXCL`) creation instead of a fixed sibling name opened with `O_TRUNC`. Previously, a file pre-planted at the predictable temp path had its inode reused during the write, letting an attacker holding a read descriptor on it observe token contents as they were written.
- `login()` no longer calls `.resolve()` on the tokenstore path before validation. Resolving followed symlinks and substituted the target path before the ancestry symlink check ever ran, letting a pre-planted tokenstore symlink bypass that check entirely — potentially causing a victim to silently adopt an attacker-seeded token file or write fresh tokens into an attacker-controlled directory.

## [0.3.10] - 2026-08-11

This release is primarily a security-hardening pass covering authentication, token storage, and request handling.

### Security

**Token storage & session**
- Reject symlinked tokenstore paths, including intermediate directories anywhere in the path's ancestry and `~username` expansion — closes several local-attacker vectors that could redirect token read/write/delete to an attacker-controlled location.
- Token refresh and writes are now serialized with a lock and written atomically, preventing corrupted or raced token files.
- `logout()` now fully clears session cookies, MFA state, and wrapper fields instead of leaving stale credentials behind.
- Plaintext password is cleared from memory after a successful login.

**Authentication flow**
- `login()` clears stale auth state on entry, so a failed or partial login can no longer leave a mismatched token active.
- Two-step MFA (`resume_login`) now verifies the resulting token and fails closed instead of silently succeeding with a broken session.
- Interleaved MFA logins on a shared client instance no longer corrupt each other's pending state.
- JWT handling rejects unsigned (`alg: none`) tokens and malformed/adversarial `exp` claims that could otherwise crash every subsequent API call.

**Request & URL handling**
- All identifier-bearing API methods now validate their inputs (positive integers, UUIDs, sport keys, dates) before building request URLs, closing several path-traversal and query-injection gaps.
- The request-path guard now correctly decodes percent-encoded paths before validating them, and no longer misfires on legitimate encoded characters.
- `domain=` is now checked against an allowlist of official Garmin domains, preventing credential exfiltration via a malicious value.

**Reliability / DoS**
- Pagination in `get_activities_by_date` / `get_goals` is now capped, so a misbehaving or hostile server can no longer hang the client or exhaust memory.
- A 401 during upload retry now rewinds the file body correctly instead of silently re-uploading an empty or truncated file.

**Logging & data hygiene**
- Exception messages and debug logs no longer include raw server response bodies, CAS service tickets, or token contents.
- Hardened the VCR cassette sanitizer (JSON bodies, MFA codes, tickets) and the exercise-catalog generator script against recording or publishing session/account data.

[0.3.24]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.24
[0.3.23]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.23
[0.3.22]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.22
[0.3.21]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.21
[0.3.20]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.20
[0.3.19]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.19
[0.3.18]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.18
[0.3.17]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.17
[0.3.16]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.16
[0.3.15]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.15
[0.3.14]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.14
[0.3.13]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.13
[0.3.12]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.12
[0.3.11]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.11
[0.3.10]: https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.10
