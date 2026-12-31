# Garmin Connect endpoints used by the web app

In October 2026 the API calls made by the Garmin Connect web app
(`connect.garmin.com`) were compared with what this library implements. This
document lists the result: new methods, extended existing methods, and the
differences that were found and deliberately left alone. For every method the
table gives the HTTP verb, path and query parameters the web app sends.

All paths are relative to `https://connectapi.garmin.com` unless a full URL is
shown. The *Verified* column says whether the call was executed against a real
account while adding it:

- **yes** – returned HTTP 200 with the expected shape;
- **yes (empty)** – returned 200 with an empty list/object because the account
  has no such data, so the field names are not confirmed;
- **no** – a write, or data the test account does not have; the request shape
  matches what the web app sends but was not confirmed with a response.

Dates are `YYYY-MM-DD`. Methods whose date argument is optional default to
*today in the user's Garmin timezone* (`Garmin.today()`), not the machine's
clock.

## Performance metrics (`metrics-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_max_metrics_latest(cdate=None)` | `GET /metrics-service/metrics/maxmet/latest/{date}` | Latest VO2 max: `generic` (running), `cycling`, `heatAltitudeAcclimation`. | yes |
| `get_max_metrics_range(start, end, aggregation="daily", sport=None)` | `GET /metrics-service/metrics/maxmet/{daily\|weekly\|monthly}/{start}/{end}[?sport=]` | Existing method; `aggregation` and `sport` are new and optional. | yes |
| `get_training_readiness_range(start, end)` | `GET /metrics-service/metrics/trainingreadiness/{start}/{end}` | Several entries per day are possible (`inputContext`). | yes |
| `get_weekly_training_status(start, end)` | `GET /metrics-service/metrics/trainingstatus/weekly/{displayName}?fromCalendarDate&toCalendarDate` | Weekly load / status series of the Training Status page. | yes |
| `get_heat_altitude_acclimation(cdate=None)` | `GET /metrics-service/metrics/heataltitudeacclimation/latest/{date}` | | yes |
| `get_heat_altitude_acclimation_range(start, end, aggregation="daily")` | `GET /metrics-service/metrics/heataltitudeacclimation/{daily\|weekly}/{start}/{end}` | No `monthly`: Garmin answers 404. | yes |
| `get_cycling_ability(cdate=None)` | `GET /metrics-service/metrics/cycling-ability/latest?calendarDate=` | | yes |
| `get_cycling_ability_range(start, end, aggregation="DAILY")` | `GET /metrics-service/metrics/cycling-ability?startDate&endDate&aggregation` | Returns `cyclingAbilitiesMap` keyed by date. | yes |
| `get_running_economy(cdate=None)` | `GET /metrics-service/metrics/runningeconomy/latest/{date}` | Empty without a capable device. | yes (empty) |
| `get_running_economy_range(start, end, aggregation="daily")` | `GET /metrics-service/metrics/runningeconomy/{daily\|weekly}?startDate&endDate` | | yes (empty) |
| `get_stamina_curve(cdate=None, sport_type="running")` | `GET /metrics-service/metrics/stamina-curve/latest?calendarDate&sportType` | | yes (empty) |
| `get_stamina_curve_change(start, end)` | `GET /metrics-service/metrics/stamina-curve/earliest-and-latest?startDate&endDate` | From the mobile app. Empty dict (204) when the range has no curve. | yes (empty) |
| `get_manual_stress_levels(start, end)` | `GET /metrics-service/metrics/manualstresslevel/daily/{start}/{end}` | From the mobile app: stress levels logged by hand, `calendarDate` and `manualStressLevel`. | yes (empty) |
| `get_endurance_score(start, end=None, aggregation="weekly")` | `GET /metrics-service/metrics/endurancescore/stats?startDate&endDate&aggregation` | Existing method; `aggregation` (`daily`/`weekly`) is new. | yes |

Not added: `/metrics-service/metrics/eventracetimeprojections/{eventId}/{d1}/{d2}`
(date semantics unclear).

## Biometrics (`biometric-service`, `userprofile-service/biometric`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_heart_rate_zones_v2(generate_defaults=False)` | `GET /biometric-service/heartRateZones/v2?generateDefaults=` | The web app reads zones from v2; `get_heart_rate_zones` keeps v1. | yes |
| `update_heart_rate_zones(zones)` | `PUT /biometric-service/heartRateZones/` with a list of per-sport zone objects | Pass the (edited) objects from `get_heart_rate_zones_v2`. | yes (unchanged object) |
| `update_power_zones(zones)` | `PUT /biometric-service/powerZones/all` with a list of per-sport objects | Pass the (edited) objects from `get_power_zones`. | yes (unchanged object) |
| `get_biometric_stats(start, end, aggregation="daily", user_first_day="monday")` | `GET /biometric-service/stats?aggregation&userFirstDay&startDate&endDate` | Per-period weight, body fat, LT, FTP statistics. | yes |
| `get_power_to_weight_range(start, end, aggregation="daily", sport=None)` | `GET /biometric-service/stats/powerToWeight/range/{start}/{end}?aggregation[&sport]` | One series per sport. | yes |
| `get_critical_swim_speed(cdate=None)` | `GET /biometric-service/criticalSwimSpeed/latest/{date}` | | yes (empty) |
| `get_critical_swim_speed_range(start, end, aggregation=None)` | `GET /biometric-service/criticalSwimSpeed/range/{start}/{end}[?aggregation]` | | yes (empty) |
| `get_glucose_data(cdate)` | `GET /biometric-service/biometric/glucose/{date}` | `glucoseList`. | yes (empty) |
| `get_glucose_data_range(start, end)` | `GET /biometric-service/biometric/glucose/{start}/{end}` | | yes (empty) |
| `get_current_biometrics()` | `GET /userprofile-service/biometric/current/{displayName}` | Height, weight, VO2 max, LT speed/HR, FTP. | yes |

## Fitness statistics (`fitnessstats-service`, `fitnessage-service`, `personalrecord-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_power_curve(start, end, sport="cycling")` | `GET /fitnessstats-service/powerCurve?startDate&endDate&sport` | | yes (empty) |
| `get_available_metrics(start, end, activity_types=None)` | `GET /fitnessstats-service/activity/availableMetrics?startDate&endDate[&activityType]` | Which metrics `get_progress_summary_between_dates` can return. | yes |
| `get_one_rep_max(cdate=None, exercise_type=None)` | `GET /fitnessstats-service/vbt-stats/one-rep-max[/{exerciseType}]/current/{date}` | | yes (empty) |
| `get_exercise_stats(start, end, aggregation="daily", activity_type="strength_training")` | `GET /fitnessstats-service/fitnessstats/activity/exercises/{daily\|monthly}/{activityType}?startDate&endDate` | From the mobile app: per day or month, `exerciseSummaries` with `category`, `subCategory`, `totalSets`, `totalReps`, `totalVolume`, `maxWeight`. Ranges over a year were accepted. | yes |
| `get_one_rep_max_history(exercise_type, start, end, aggregation="daily")` | `GET /fitnessstats-service/vbt-stats/one-rep-max/{exerciseType}/{daily\|monthly}?startDate&endDate` | 404 when the exercise has no data. | no |
| `get_fitness_age_details(cdate=None)` | `GET /fitnessage-service/fitnessage/v2/{date}` | Components and achievable fitness age. | yes |
| `get_fitness_age_daily(start, end)` | `GET /fitnessage-service/stats/daily/{start}/{end}` | | yes |
| `get_fitness_age_weekly(end=None, weeks=52)` | `GET /fitnessage-service/stats/weekly/{end}/{weeks}` | | yes |
| `get_personal_record(include_history=None, months=None)` | `GET /personalrecord-service/personalrecord/prs/{displayName}[?includeHistory&months]` | Existing method; both parameters are new and only sent when given. | yes |
| `get_personal_record_candidates()` | `GET /personalrecord-service/personalrecordcandidate/{displayName}` | Records awaiting confirmation. | yes |
| `get_personal_record_types()` | `GET /personalrecord-service/personalrecordtype/prtypes/{displayName}` | Type id → key, sport, bounds. | yes |
| `get_personal_records_for_activity(activity_id)` | `GET /personalrecord-service/personalrecord/prByActivityId/{activityId}` | | yes (empty) |
| `get_personal_record_candidates_for_activity(activity_id)` | `GET /personalrecord-service/personalrecordcandidate/activity/{activityId}` | Candidates one activity set. | yes |
| `add_personal_record(type_id, value, record_date)` | `POST /personalrecord-service/personalrecord` with `{value, typeId, prStartTimeGmt}` | The web app's "Add manual record". `prStartTimeGmt` is midnight UTC of the day in ms. Value in seconds, meters, watts or grams. Only running, cycling, swimming, strength and wheelchair run types; step and pushes records are refused before sending. The new record has `activityId` 0. | yes |
| `accept_personal_record_candidate(candidate_id)` | `PUT /personalrecord-service/personalrecord/` with the candidate and `id: null` | The web app's "Accept". The candidate becomes an accepted record. | yes |
| `delete_personal_record_candidate(candidate_id)` | `DELETE /personalrecord-service/personalrecordcandidate/v2/{candidateId}` | The web app's "Discard". 204. | yes |
| `delete_personal_record(record_id)` | `DELETE /personalrecord-service/personalrecord/v2/{personalRecordId}` | The web app's "Remove". 204. A record accepted from a candidate does not return as a candidate. | yes |
| `set_personal_record_type_visible(type_id, visible)` | `PUT /personalrecord-service/personalrecordtype/{typeId}` with the type and `visible` changed | The web app's "Customize". Returns the type. | yes |
| `get_progress_summary_between_dates(startdate, enddate, metric="distance", groupbyactivities=True, aggregation="lifetime")` | `GET /fitnessstats-service/activity?startDate&endDate&aggregation={lifetime\|daily\|weekly\|monthly\|yearly}&groupByParentActivityType=true\|false&metric` | Existing method; `aggregation` is new and optional. A list of entries; distance and elevation gain in centimeters, durations in milliseconds. Ungrouped, `stats` has one group, `all`. Grouped, `countOfActivities` is not the total; add up the `count` of each group. | yes |

## Daily statistics (`usersummary-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_daily_stats(start, end, stats_type="STEPS", current_date=None, aggregated=False)` | `GET /usersummary-service/stats/daily[/aggregated]/{start}/{end}?statsType=STEPS\|PUSHES\|CALORIES&currentDate` | The series the web reports use; `get_daily_steps` keeps the older `stats/steps/daily` path, which still works. | yes |
| `get_daily_heart_rate_stats(start, end)` | `GET /usersummary-service/stats/heartRate/daily/{start}/{end}` | Resting / min / max HR per day. | yes |
| `get_weekly_heart_rate_stats(end=None, weeks=52)` | `GET /usersummary-service/stats/heartRate/weekly/{end}/{weeks}` | | yes |
| `get_daily_stress_stats(start, end)` | `GET /usersummary-service/stats/stress/daily/{start}/{end}` | | yes |
| `get_daily_body_battery_stats(start, end)` | `GET /usersummary-service/stats/bodybattery/daily/{start}/{end}` | Daily low/high. | yes |
| `get_daily_intensity_minutes_stats(start, end)` | `GET /usersummary-service/stats/im/daily/{start}/{end}` | | yes |
| `get_daily_respiration_stats(start, end)` | `GET /usersummary-service/stats/respiration/daily/{start}/{end}` | | yes |
| `get_daily_floors_stats(start, end)` | `GET /usersummary-service/stats/floors/daily/{start}/{end}` | | yes |
| `get_weekly_floors_stats(end=None, weeks=52)` | `GET /usersummary-service/stats/floors/weekly/{end}/{weeks}` | | yes |
| `get_daily_hydration_stats(start, end)` | `GET /usersummary-service/stats/hydration/daily/{start}/{end}` | | yes (empty) |
| `get_weekly_hydration_stats(end=None, weeks=52)` | `GET /usersummary-service/stats/hydration/weekly/{end}/{weeks}` | | yes (empty) |
| `get_weekly_calories_stats(end=None, weeks=52)` | `GET /usersummary-service/stats/calories/weekly/{end}/{weeks}` | | yes |
| `get_monthly_steps(end=None, months=12)` | `GET /usersummary-service/stats/steps/monthly/{end}/{months}` | | yes |
| `get_stats_averages(start, end)` | `GET /usersummary-service/stats/averages/{start}/{end}` | Average steps and resting HR. | yes |
| `get_lifetime_totals()` | `GET /usersummary-service/stats/connectLifetimeTotals/{displayName}` | | yes |
| `get_daily_summaries(start, end)` | `GET /usersummary-service/v2/dailysummaries?startDate&endDate` | One `get_user_summary` record per day in a single call. | yes |
| `get_week_average_resting_hr(cdate=None)` | `GET /usersummary-service/usersummary/weekAverageRestingHR/{displayName}?calendarDate` | | yes |
| `get_hydration_all_data(cdate=None)` | `GET /usersummary-service/usersummary/hydration/allData/{date}` | Intake, goal, sweat loss, containers. | yes |

## Wellness (`wellness-service`, `userstats-service`, `sleep-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_spo2_acclimation_data(cdate=None)` | `GET /wellness-service/wellness/daily/spo2acclimation/{date}` | Superset of `get_spo2_data` (whose `daily/spo2` path still works). | yes |
| `get_daily_movement(cdate=None)` | `GET /wellness-service/wellness/dailyMovement?calendarDate` | | yes |
| `get_steps_goal(cdate=None)` | `GET /wellness-service/wellness/wellness-goals/consolidated/steps/{date}` | Device vs. user step goal. | yes |
| `set_steps_goal(steps, cdate=None)` | `PUT /wellness-service/wellness/wellness-goals/consolidated/steps/{date}` with the goal object | Positive value → `userGoal` (`userGoalCategory: manual`); `None`/`0` → back to the device's automatic goal (`my-auto`). | yes |
| `get_sync_timestamp()` | `GET /wellness-service/wellness/syncTimestamp` | UTC timestamp string. | yes |
| `get_hourly_intensity_minutes(end=None, days=7)` | `GET /wellness-service/stats/hourly/im/{end}/{days}` | Garmin accepts 1–7 days inside the current week. | yes |
| `get_acclimation_stats(start, end)` | `GET /wellness-service/stats/daily/acclimation?fromDate&untilDate` | SpO2 acclimation statistics. | yes |
| `get_weekly_wellness_stats(start, end, metric_ids=None)` | `GET /userstats-service/wellness/weekly/{displayName}?fromWeekStartDate&untilWeekStartDate&metricId&grpParentActType=false` | Default metric 60 = resting HR. | yes |
| `get_monthly_wellness_stats(start, end, metric_ids=None)` | `GET /userstats-service/wellness/monthly/{displayName}?fromMonthStartDate&untilMonthStartDate&metricId&grpParentActType=false` | | yes |
| `get_weekly_activity_stats(start, end, group_by_activity_type=True)` | `GET /userstats-service/activities/weekly/{displayName}?fromWeekStartDate&untilWeekStartDate&grpActType` | | yes |
| `get_user_statistics()` | `GET /userstats-service/statistics/{displayName}` | Totals per activity type. | yes |
| `get_daily_sleep(cdate=None, non_sleep_buffer_minutes=60)` | `GET /sleep-service/sleep/dailySleepData?date[&nonSleepBufferMinutes]` | The Sleep page's current call; `get_sleep_data` keeps the wellness-service variant. | yes |
| `set_sleep_window(cdate, sleep_start, sleep_end)` | `GET /sleep-service/sleep/dailySleep?date`, then `PUT /sleep-service/sleep/dailySleep/{id}` with the whole record | The web app's "Edit sleep" dialog. Only the four start/end timestamps change (`…GMT` in UTC milliseconds, `…Local` as the wall-clock time in the profile's timezone encoded as UTC; Garmin recomputes the local times from the profile's timezone anyway); URL and method from the web app's code; the record is sent back with the four timestamps replaced. Garmin answers 200 with a JSON body and recalculates the night. Returns the record read back. | yes (end time moved with the same request; this method verified writing an unchanged window) |
| `create_sleep_window(cdate, sleep_start, sleep_end)` | `GET /sleep-service/sleep/dailySleep?date`, then `POST /sleep-service/sleep/dailySleep` | The web app's "Add sleep" body: `calendarDate`, the two `…GMT` timestamps, `sleepTimeSeconds`, `napTimeSeconds` 0, `sleepWindowConfirmed`, `userProfilePK`, `sleepWindowConfirmationType` `manually_confirmed`. Refuses a day that already has sleep, because Garmin would replace it silently. A night cannot be deleted (`DELETE` answers 405). Returns the record read back; its `id` is the start timestamp. | yes |
| `set_sleep_note(cdate, note)` / `delete_sleep_note(cdate)` | `PUT`/`DELETE /sleep-service/sleep/dailySleep/{date}/note` `{"userNote"}` | `PUT` echoes the body, `DELETE` answers 204. `GET` on this path answers 405; read the note from `dailySleepDTO.userNote` of `get_sleep_data`/`get_daily_sleep`. | yes |
| `get_naps(cdate=None, include_overlaps=True)` | `GET /sleep-service/sleep/naps/{date}?includeOverlaps` | | yes (empty) |
| `add_nap(nap_start, nap_end)` | `POST /sleep-service/sleep/nap` | Body as the web app sends it: `napStartTimestampGMT`/`napEndTimestampGMT` (`YYYY-MM-DDTHH:MM:SS.0` in GMT), `napStartTimeOffset`/`napEndTimeOffset` in minutes from GMT to the profile's local time, `napTimeSec`, `calendarDate`, `userProfilePK`, `napSource` 2. Garmin answers 400 for a nap that does not end today in the profile's timezone, lasts under 5 minutes or over 3 hours, or overlaps another nap. Echoes the saved nap. | yes |
| `set_nap_window(cdate, current_start, nap_start, nap_end)` | `GET /sleep-service/sleep/naps/{date}`, then `PUT /sleep-service/sleep/nap/{date}/{oldStartMs}/{oldEndMs}` | The nap is found by its start; the PUT carries the `add_nap` body with the new times (and the nap's `deviceId`), as the web app sends. Answers 204. | yes |
| `delete_nap(cdate, nap_start)` | `DELETE /sleep-service/sleep/nap/{date}/{napStartMs}` | Answers 204. | yes |
| `get_sleep_stats_weekly(end=None, weeks=52)` | `GET /sleep-service/stats/sleep/weekly/{end}/{weeks}` | | yes |
| `get_sleep_stats_overall(start, end)` | `GET /sleep-service/stats/sleep/overall/{start}/{end}` | | yes |
| `get_body_battery_message()` | `GET /wellness-service/wellness/bodyBattery/messagingToday` | From the mobile app; takes no date and answers for today. | yes |
| `get_pushes_goal(cdate=None)` | `GET /wellness-service/wellness/wellness-goals/consolidated/pushes/{date}` | From the mobile app: device vs. user pushes goal (wheelchair mode). | yes |
| `get_health_status(cdate=None)` | `GET /healthstatus-service/healthstatus/summary/{date}` | From the mobile app. `metrics` (`type`, `value`, `status`, `percentage`, `feedbackKey`, `baselineLowerLimit`, `baselineUpperLimit`) and `outliersCount`. Empty dict (204) when the day has no Health Status. | yes |
| `get_health_status_range(start, end)` | `GET /healthstatus-service/healthstatus/summary/{start}/{end}` | From the mobile app. A list of the same objects as `get_health_status`. | yes |

| `get_sleep_scores_daily(start, end)` | `GET /sleep-service/stats/daily/sleep/score/{start}/{end}` | Garmin answers 400 for dates more than 85 days apart, so longer ranges are read in 84-day pieces. Days without a scored night are left out. | yes (empty) |
| `get_sleep_scores_weekly(end=None, weeks=52)` | `GET /sleep-service/stats/weekly/sleep/score/{end}/{weeks}` | `weeks` is 1 to 52; Garmin answers 400 above that. Weeks without a scored night are left out. | yes (empty) |

## Lifestyle logging (`lifestylelogging-service`)

Lifestyle logging has no web app page; these requests come from the Garmin
Connect mobile app. Each was checked live through this library on a test
account and read back.

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_lifestyle_behaviors(cdate)` | `GET /lifestylelogging-service/behaviours/{date}` | Built-in and custom behaviors: `behaviourId`, `name`, `category`, `measurementType` (`NONE` yes/no, `QUANTITY` count), `subTypes`, `tracked`. | yes |
| `get_lifestyle_logging_stats(start, end)` | `GET /lifestylelogging-service/behaviours/stats/{start}/{end}` | `completionStats`: `calendarDate`, `totalTracking`, `completedTracking` per day; days without lifestyle data are left out. Garmin rejects more than 31 days between the dates (400); the method raises `ValueError` first. | yes |
| `set_tracked_lifestyle_behaviors(behavior_ids, cdate=None)` | `PUT /lifestylelogging-service/trackedBehaviours` with `{"trackedBehaviours": [ids], "calendarDate", "userProfilePk"}` | Replaces the whole list; `[]` untracks all. `userProfilePk` is the account's profile id. Logs only appear for behaviors tracked on that date. | yes |
| `log_lifestyle_behavior(behavior_id, cdate, logged=True, amount=None, sub_type_amounts=None)` | `PUT /lifestylelogging-service/dailyLog/{behaviourId}/{date}` with `{"logStatus": "YES"\|"NO", "updateTimestamp"[, "details"]}` | `details` is `[{"amount"}]` or `[{"subTypeId", "subTypeName", "amount"}]`; Garmin rejects amounts outside 1-25 (400). 204. | yes |
| `clear_lifestyle_behavior_log(behavior_id, cdate)` | `DELETE /lifestylelogging-service/dailyLog/{behaviourId}/{date}` | 204. | yes |
| `create_lifestyle_behaviors(behaviors)` | `POST /lifestylelogging-service/behaviours/batch` with `[{"name", "measurementType", "sleepRelated"}]` | Created untracked, category `CUSTOM` or `CUSTOM_SLEEP_RELATED`. | yes |
| `update_lifestyle_behavior(behavior_id, *, name=None, measurement_type=None, sleep_related=None)` | `PUT /lifestylelogging-service/behaviours/{behaviourId}` with `{"measurementType", "name", "sleepRelated"}` | Custom behaviors only; editing a built-in one was not tried. | yes |
| `delete_lifestyle_behaviors(behavior_ids)` | `DELETE /lifestylelogging-service/behaviours/batchDelete` with `{"ids": [...]}` | 204. Only custom behaviors: the ids are checked first and a built-in one raises `ValueError`. | yes |
| `get_lifestyle_auto_logging()` | `GET /userpreference-service/lifestyle.auto-logging.enabled` | `{"key", "value"}`; `value` is null until set. | yes |
| `set_lifestyle_auto_logging(enabled)` | `PUT /userpreference-service/lifestyle.auto-logging.enabled` with `{"key": "lifestyle.auto-logging.enabled", "value": "true"\|"false"}` | Logs the exercise behaviors from recorded activities; the setting was saved, the auto-logging itself was not observed. | yes (effect not observed) |

## Health Snapshot (`wellnessactivity-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_health_snapshots(cdate=None)` | `GET /wellnessactivity-service/activity/summary/{date}` | | yes (empty) |
| `get_health_snapshots_range(start, end)` | `GET /wellnessactivity-service/activity/summary/range/{start}/{end}` | Entries carry `activityUuid.uuid`. | yes |
| `get_health_snapshot(cdate, snapshot_uuid)` | `GET /wellnessactivity-service/activity/summary/{date}/{uuid}` | | yes |
| `get_health_snapshot_epochs(snapshot_uuid)` | `GET /wellnessactivity-service/activity/epoch/{uuid}` | Per-epoch HR, HRV, SpO2, respiration, stress. | yes |
| `download_health_snapshot_session(cdate, snapshot_uuid)` | `GET /download-service/files/wellness/activity/{date}/{uuid}` | FIT bytes of one session. | yes |

## Nutrition (`nutrition-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_nutrition_status()` | `GET /nutrition-service/user/nutritionCurrentStatus` | | yes |
| `get_calorie_summary(start, end, current_date=None)` | `GET /nutrition-service/calorie/summary/daily?startDate&endDate&currentDate&isDataForReport=true` | Per-meal totals with goals. | yes |
| `get_nutrition_daily_food_log(cdate, include_goals=True, include_nutrition=True, meal_id=None)` | `GET /nutrition-service/food/logs/{date}?includeGoals&includeNutrition[&mealId]` | Existing method; the flags the web app always sends are new. | yes |
| `search_foods(query, start=0, limit=20, region_code=None, language_code=None)` | `GET /nutrition-service/food/search?searchExpression&regionCode&languageCode&start&limit` | Region and language default to the nutrition settings. | yes |
| `get_food_autocomplete(query, region_code=None, language_code=None)` | `GET /nutrition-service/food/search/autocomplete?searchExpression&regionCode&languageCode` | `suggestions`. | yes |
| `lookup_food_by_barcode(barcode, region_code=None, language_code=None)` | `GET /nutrition-service/food/search/barCode?barCode&regionCode&languageCode` |  | yes |
| `parse_food_description(text, region_code=None, language_code=None)` | `GET /nutrition-service/food/natural-language-processing?searchExpression&regionCode&languageCode` | Free text such as "2 eggs and toast". | yes |
| `get_recent_foods(cdate=None, meal_id=None, start=0, limit=50, sort='TIME_DESC')` | `GET /nutrition-service/food/recent/{date}?mealId&start&limit&sort` |  | yes (empty) |
| `get_nutrition_meals_range(start, end, enabled_only=True)` | `GET /nutrition-service/meals/range?startDate&endDate&enabledOnly` |  | yes |
| `get_weekly_calorie_summary(end=None)` | `GET /nutrition-service/calorie/summary/weekly?startDate&endDate` | Garmin accepts exactly 52 weeks (start = end - 363 days). | yes |
| `get_nutrition_metadata(metadata_type='ALL_DEFAULTS')` | `GET /nutrition-service/metadata?metadataType` |  | yes |
| `get_nutrition_countries_and_languages()` | `GET /nutrition-service/metadata/countriesAndLanguages` |  | yes |
| `get_micronutrient_guidance(age, gender, is_pregnant=False)` | `GET /nutrition-service/metadata/micronutrients/guidance?age&gender&isPregnant` |  | yes |
| `get_custom_food_serving_units()` | `GET /nutrition-service/metadata/customFoodServingUnits` |  | yes |
| `log_food(cdate, meal_id, food_id, serving_id, servings=1.0, source='FATSECRET', meal_time=None, ...)` | `PUT /nutrition-service/food/logs` | One `ADD` item. | yes |
| `update_food_log(cdate, log_id, servings=None, serving_id=None, meal_id=None, meal_time=None)` | `PUT /nutrition-service/food/logs` | One `UPDATE` item built from the logged entry. | yes |
| `delete_food_logs(cdate, log_ids)` | `DELETE /nutrition-service/food/logs/{date}` | Body `{logIds}`. | yes |
| `quick_add_food(cdate, meal_id, calories, name=None, carbs=None, protein=None, fat=None, meal_time=None)` | `PUT /nutrition-service/food/logs/quickAdd` |  | yes |
| `copy_food_logs(from_date, to_dates, log_ids, target_meal_id=None, target_meal_time=None)` | `PUT /nutrition-service/food/logs/bulk` | `action: COPY`. Garmin needs `targetMealId`, so entries keep their own meal, one request per meal. | yes |
| `move_food_logs(from_date, to_date, log_ids, target_meal_id=None, target_meal_time=None)` | `PUT /nutrition-service/food/logs/bulk` | `action: MOVE`. | yes |
| `recognize_food_image(image_path, region_code=None, language_code=None)` | `POST /nutrition-service/food/search/image-recognition` | JSON `{imageB64, regionCode, languageCode}`, as the mobile app sends it; JPEG only. | yes |
| `update_nutrition_meals(cdate, changes)` | `PUT /nutrition-service/meals/{date}` | Saved as a new version from `cdate` on; Garmin allows dates within 30 days of today. | no |
| `update_nutrition_settings(cdate, changes)` | `PUT /nutrition-service/settings/{date}?handleFutureLoggedFoodDeletion=false` | Read-modify-write; `micronutrientsSettings` is left out (this PUT doesn't save it; use `update_nutrient_goals`). | yes |
| `update_nutrient_goals(cdate, goals=None, shown=None, tracking=None)` | `PUT /nutrition-service/settings/{date}?handleFutureLoggedFoodDeletion=false`, header `version: 2` | Sends the web app's goal set-up body with a new `micronutrientsSettings` block (fiber, added sugar, saturated fat, iron, vitamins A and D, calcium; 2–3 shown). Without `version: 2` Garmin answers 200 but keeps the old block. Hidden nutrients' goals, which the GET leaves out, are filled from `get_micronutrient_guidance` for the profile's age and gender. | yes |
| `calculate_nutrition_goals(weight_change_type, current_weight_grams, target_weight_grams, ...)` | `POST /nutrition-service/settings/calculateGoals` | Needs an activity level or active calories; nothing is saved. | yes |
| `get_custom_foods(query=None, start=0, limit=20)` | `GET /nutrition-service/customFood?searchExpression&start&limit&includeContent=true` |  | yes |
| `get_custom_food(custom_food_id)` | `GET /nutrition-service/customFood?customFoodUuid` |  | yes |
| `create_custom_food(name, serving_unit, number_of_units, calories, nutrients=None, brand_name=None, ...)` | `PUT /nutrition-service/customFood` | Returns the food with its `foodId`. | yes |
| `update_custom_food(custom_food_id, name=None, brand_name=None, serving_unit=None, number_of_units=None, nutrients=None)` | `PUT /nutrition-service/customFood` | Read-modify-write. | yes |
| `delete_custom_food(custom_food_id)` | `DELETE /nutrition-service/customFood/{foodId}` |  | yes |
| `get_custom_meals(query=None, start=0, limit=20)` | `GET /nutrition-service/customMeal?searchExpression&start&limit&includeContent=true` |  | yes |
| `get_custom_meal(custom_meal_id)` | `GET /nutrition-service/customMeal?customMealId` |  | yes |
| `create_custom_meal(name, foods, region_code=None, language_code=None)` | `PUT /nutrition-service/customMeal` | Body `{customMeal: {name, foods}}`. | yes |
| `update_custom_meal(custom_meal_id, name=None, foods=None, ...)` | `PUT /nutrition-service/customMeal` | Read-modify-write. | yes |
| `delete_custom_meal(custom_meal_id)` | `DELETE /nutrition-service/customMeal/{customMealId}` |  | yes |
| `log_custom_meal(cdate, meal_id, custom_meal_id, meal_time=None)` | `PUT /nutrition-service/food/logs` | One `ADD` item per food, tagged with `customMealId`. | yes |
| `get_nutrition_favorites(query=None, start=0, limit=50)` | `GET /nutrition-service/favorite?searchExpression&start&limit&includeContent=true` | `consumables`. | yes |
| `add_favorite_food(food_id, serving_id, source='FATSECRET', servings=1.0, ...)` | `PUT /nutrition-service/favorite/food` |  | yes |
| `remove_favorite_food(food_id)` | `DELETE /nutrition-service/favorite/food/{foodId}` |  | yes |
| `set_custom_meal_favorite(custom_meal_id, favorite=True)` | `PUT /nutrition-service/favorite/meal` | Body `{customMealId, isFavorite}`. | yes |
| `upload_nutrition_image(item_type, item_id, image_path)` | `POST /nutrition-service/food/upload-image/{type}/{id}` | Multipart field `file`; type `NUTRITION_CUSTOM_FOOD`, `NUTRITION_CUSTOM_MEAL` or `NUTRITION_RECIPE`. | yes |
| `delete_nutrition_image(item_type, item_id)` | `DELETE /nutrition-service/food/upload-image/{type}/{id}` |  | yes |
| `get_recipes(query=None, start=0, limit=20)` | `GET /nutrition-service/recipes?searchExpression&start&limit` |  | yes |
| `get_recipe(food_id)` | `GET /nutrition-service/recipes/{foodId}?includeInactive=true` | Recipes are addressed by `foodId`, not `recipeId`. | yes |
| `create_recipe(name, servings, ingredients, serving_unit='SERVING', brand_name=None, notes=None, ...)` | `POST /nutrition-service/recipes` | Garmin requires `servingUnit`. | yes |
| `update_recipe(food_id, name=None, servings=None, ingredients=None, ...)` | `PATCH /nutrition-service/recipes/{foodId}` | Every field is sent; removed ingredients carry `deleteIngredient: true`. | yes |
| `delete_recipe(food_id)` | `DELETE /nutrition-service/recipes/{foodId}` |  | yes |

## Weight and blood pressure (`weight-service`, `bloodpressure-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_latest_weight(cdate=None)` | `GET /weight-service/weight/latest?date&ignorePriority=true` | | yes |
| `get_first_weight()` | `GET /weight-service/weight/first` | | yes |
| `get_daily_last_weight(start, end)` | `GET /weight-service/weight/daily/last?startDate&endDate` | Last weigh-in per day. | yes |
| `get_weight_snapshot(start, end)` | `GET /weight-service/weight/daterangesnapshot?startDate&endDate` | `dateWeightList`. | yes |
| `get_weekly_weight(end=None)` | `GET /weight-service/weight/weeklyRange/{end-363d}/{end}` | Garmin insists on exactly 52 weeks (364 days inclusive). | yes |
| `get_blood_pressure_day(cdate=None)` | `GET /bloodpressure-service/bloodpressure/dayview/{date}` | | yes (empty) |
| `get_daily_last_blood_pressure(start, end)` | `GET /bloodpressure-service/bloodpressure/daily/last/{start}/{end}` | | yes (empty) |
| `get_weekly_blood_pressure(end=None)` | `GET /bloodpressure-service/bloodpressure/weeklyRange/{end-363d}/{end}` | Same 52-week rule. | yes (empty) |
| `get_blood_pressure_categories()` | `GET /bloodpressure-service/bloodpressure/category/level` | From the mobile app: category limits, default and per country. | yes |
| `update_blood_pressure(measurement, *, notes)` | `PUT /bloodpressure-service/bloodpressure` with the measurement object | Garmin stores only the changed `notes`; value changes are echoed but not saved — delete and re-add to correct values. | yes |

## ECG (`https://ghs.garmin.com/ghs/ecg/v1`)

The ECG service lives on a sibling host; the client now accepts full URLs on
`*.garmin.com` / `*.garmin.cn` for this purpose. Accounts without the ECG
feature get a 404.

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_ecg_daily(start, end)` | `GET https://ghs.<domain>/ghs/ecg/v1/ecg/daily?firstDay&lastDay` | `content` per day. | yes |
| `get_ecg_list(start="2021-01-01", end=None, page_size=20, page=None)` | `GET https://ghs.<domain>/ghs/ecg/v1/ecg/list?firstDay&lastDay&pageSize[&page]` | `content[].detailId`. | yes |
| `get_ecg(ecg_id)` | `GET https://ghs.<domain>/ghs/ecg/v1/ecg/{ecgId}` | Waveform of one recording. | no |

## Goals, badges and challenges

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_effective_goals(cdate=None)` | `GET /goal-service/goal/user/effective/{date}` | Intensity minutes, floors, hydration goals in effect. | yes |
| `get_user_goals()` | `GET /goal-service/goal/user` | Steps/weight/calorie goals (`userGoalPk`). | yes |
| `get_weight_goal(start, end)` | `GET /goal-service/goal/user/effective/weightgoal/{start}/{end}` | | yes (empty) |
| `set_daily_goal(goal_type, value, cdate=None)` | `PUT /goal-service/goal/user/effective/{goal-type}/{date}` `{"goalValue", "goalType"}` | `INTENSITY_MINUTES`, `FLOORS_CLIMBED`, `HYDRATION`, `WEIGHT_GRAMS`; path uses `floors-climbed` style except `WEIGHT_GRAMS`. | yes (`FLOORS_CLIMBED`) |
| `get_effective_goal(goal_type, cdate=None)` | `GET /goal-service/goal/user/effective/{goal-type}/{date}` | One daily goal in effect, `{"goalType", "goalValue"}`; same path form as `set_daily_goal` (the upper-case form gets 400 "Invalid UsergoalType"). | yes (`FLOORS_CLIMBED`) |
| `get_user_goal(goal_type, tracking_period="DAILY")` | `GET /goal-service/goal/user/{userGoalType}/{trackingPeriodType}` | One user goal (`userGoalPk`, `goalValue`, `startDate`); `{}` when there is none. Periods `DAILY`, `SEVEN_DAYS`. | yes (`STEPS`, `WEIGHT_GRAMS`) |
| `delete_weight_goal()` | `DELETE /goal-service/goal/user/{userGoalPk}` | What the weight page's delete sends. Reads the goal first and refuses when there is none. | yes |
| `create_goal(name, goal_type, target, period, start_date=None, activity_type="all")` | `POST /goal-service/goal/goal` | The web app's "Create a New Goal" body. `goal_type`: `duration_accumulation` (seconds), `distance_accumulation` (meters), `energy_accumulation` (kcal), `count_accumulation` (activities); only that target field is set. `period`: `seven_days`, `thirty_days`, `one_month` (must start on the 1st), `annual`. Name up to 49 characters. A later start makes a future goal. | yes |
| `update_goal(goal_id, name=None, goal_type=None, target=None, period=None, start_date=None, activity_type=None)` | `PUT /goal-service/goal/goal/{id}` | The stored goal with the given fields replaced, plus `id`; answers 204. Changing `goal_type` needs `target`. | yes |
| `delete_goal(goal_id)` | `DELETE /goal-service/goal/goal/{id}` | Checks the goal is one of the account's active, future or past goals first; answers 204. | yes |
| `get_badge_attributes()` | `GET /badge-service/badge/attributes` | Types, categories, difficulties. | yes |
| `get_badge_detail(badge_id)` | `GET /badge-service/badge/detail/v3/{badgeId}` | | yes |
| `get_latest_earned_badges(limit=5)` | `GET /badge-service/badge/earned/latest/{displayName}?limit` | | yes |
| `get_badges_for_activity(activity_id)` | `GET /badge-service/badge/{displayName}/earned/activity/{activityId}` | | yes (empty) |
| `get_badges_for_day(cdate=None)` | `GET /badge-service/badge/{displayName}/earned/dailysummary/{date}` | | yes (empty) |
| `get_available_virtual_challenges(start=1, limit=100)` | `GET /badgechallenge-service/virtualChallenge/available?start&limit` | Expeditions. | yes |
| `get_completed_virtual_challenges(start=1, limit=100)` | `GET /badgechallenge-service/virtualChallenge/completed?desc=true&start&limit` | | yes (empty) |
| `get_badge_challenge(challenge_uuid)` | `GET /badgechallenge-service/badgeChallenge/{uuid}` | | no |
| `get_active_adhoc_challenges()` | `GET /adhocchallenge-service/adHocChallenge/nonCompleted` | Running friend challenges. | yes (empty) |

## Profile and account

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_user_timezone()` | `GET /userprofile-service/userprofile/personal-information/{displayName}` | IANA timezone of the profile, cached; see `today()`/`now()`. | yes |
| `get_personal_information(include_biometric=True, include_vo2max=True)` | same `?includeBiometric&includeVO2Max` | `userInfo`, `biometricProfile`, VO2 max. | yes |
| `get_user_profile_base()` | `GET /userprofile-service/userprofile/userProfileBase` | | yes |
| `get_privacy_settings()` | `GET /privacysettings-service/privacy-settings` | | yes |
| `get_usage_indicators()` | `GET /web-gateway/snapshot/usageIndicators` | Which features the account's devices support. | yes |
| `get_consent_feature(feature_type)` | `GET /gdprconsent-service/feature/{featureType}` | Types the web app reads: `UPLOAD`, `INSIGHTS`, `ADAPTIVE_TRAINING_PLAN`, `PRODUCT_IMPROVEMENT_DATA_USAGE`, `AUTO_ACTIVITY_DETECTION`, `POPULARITY_ROUTING`, `CONNECT_AUTO_APPROVE_FOLLOWER`. | yes |
| `get_upload_consent()` / `has_upload_consent()` | `GET /gdprconsent-service/feature/UPLOAD` | Granted only when `userOption` is `opt-in` (`sourceType: CUSTOMER`); an account that never answered returns `opt-out` (`sourceType: DEFAULT`), one that declined `opt-out` (`sourceType: CUSTOMER`). `consentEnforcementState` was `HARD` on EU and US accounts alike. | yes |
| `get_consent_text(consent_type_id="DI_CONNECT_UPLOAD", locale="en-US")` | `GET https://connect.<domain>/consentTextServices/consentText?consentTypeId&locale` | A list; each item's `version` is the `consentVersion` that grant and decline send, `consentCopyBlocks` the dialog text. Served by `connect.<domain>`, not connectapi. | yes |
| `grant_upload_consent(consent_version=None, locale="en-US")` | `POST /gdprconsent-service/consent/grant` `{"consentTypeId": "DI_CONNECT_UPLOAD", "consentLocale", "consentVersion"}` | What "Agree" sends; the version is read from `get_consent_text()` when omitted. Reply has `consentState: GRANTED`. Cannot be undone with the library: declining is then refused (406). The device upload preference (`account.deviceSync`) is a separate call. | yes |
| `decline_upload_consent(consent_version=None, locale="en-US")` | `POST /gdprconsent-service/consent/revoke/DI_CONNECT_UPLOAD/false` `{"consentTypeId": "DI_CONNECT_UPLOAD", "clientIndicator": false, "consentLocale", "consentVersion"}` | What "Do Not Agree" sends; reply has `consentState: REVOKED`, `deleteStatus: NOT_REQUIRED` (no data deleted). The trailing `false` is fixed. Undo with `grant_upload_consent()`. Only before consent is granted: afterwards Garmin answers 406 "Deletion Prompt Required". | yes |
| `update_user_settings(settings)` | `PUT /userprofile-service/userprofile/user-settings/` with the settings object | Overlaid on `get_user_profile()`; `userData` merged one level deep. | yes (unchanged object) |
| `set_primary_training_device(device_id)` | `PUT /userprofile-service/userprofile/user-settings/primary-training-device` `{"deviceId"}` | | yes |
| `set_primary_activity_tracker(device_id)` | `PUT /device-service/deviceservice/device-info/{deviceId}/primary-activity-tracker` (no body needed) | The web app's "Primary Wearable": source of steps, stress and sleep. Independent of the primary training device. Read back with `get_primary_training_device()` (`primaryWearableDevice`). | yes |
| `get_jetlag_status(cdate=None)` | `GET /jetlag-service/jetlag/status/daily/{date}` | Empty without a trip. | yes (empty) |

## Activities (`activitylist-service`, `activity-service`, `segment-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `search_activities(start=0, limit=20, **filters)` | `GET /activitylist-service/activities/search/activities?start&limit&…` | Full web filter set: `activityType`, `activitySubType`, `startDate`, `endDate`, `search`, `favorite=1`, `sortBy`/`sortOrder`, `minDistance`/`maxDistance`, `minDuration`/`maxDuration`, `minElevation`/`maxElevation`, `eventType`, `excludeChildren`. | yes |
| `get_fastest_splits(start, end, activity_type="running", number_of_bests=10)` | `GET /activitylist-service/activities/fastest-splits?numberOfBests&startDate&endDate&activityType` | | yes |
| `get_favorite_activities(limit=5)` | `GET /activitylist-service/activities/favorite/{displayName}?limit` | | yes (empty) |
| `set_activity_favorite(activity_id, favorite=True)` | `PUT /activity-service/activity/{id}` `{"activityId", "metadataDTO": {"favorite"}}` | Same partial update as `set_activity_name`. Read back via `metadataDTO.favorite` and `get_favorite_activities()`. | yes |
| `update_activity(activity_id, fields)` | `PUT /activity-service/activity/{id}` `{"activityId", **fields}` | Generic partial update (`activityName`, `description`, `activityTypeDTO`, `eventTypeDTO`, `metadataDTO`, `accessControlRuleDTO`). | yes |
| `set_activity_privacy(activity_id, privacy)` | `PUT /activity-service/activity/{id}` `{"activityId", "accessControlRuleDTO": {"typeKey"}}` | `private` (only you), `subscribers` (connections), `groups` (connections and groups) or `public` (everyone). Same partial update as `set_activity_name`. Read back via `accessControlRuleDTO.typeKey` in `get_activity()`. | yes |
| `upload_activity_image(activity_id, image_path)` | `POST /activity-service/activity/{id}/image` (multipart, field `file`) | JPEG or PNG. Returns `imageId` plus presigned `url`/`smallUrl`/`mediumUrl` (24 h). Read back via `get_activity_images()`. | yes |
| `delete_activity_image(activity_id, image_id)` | `DELETE /activity-service/activity/{id}/image/{imageId}` | HTTP 204. `imageId` is a 32-hex-digit id. | yes |
| `get_activity_laps(activity_id)` | `GET /activity-service/activity/{id}/laps` | `lapDTOs`. | yes |
| `get_activity_rounds(activity_id)` | `GET /activity-service/activity/{id}/rounds` | HIIT/boxing rounds with sets. | yes (empty) |
| `get_activity_step_details(activity_id)` | `GET /activity-service/activity/{id}/stepdetails` | Structured-workout steps. | yes (empty) |
| `get_activity_jump_details(activity_id)` | `GET /activity-service/activity/{id}/jumpDetails` | | yes (empty) |
| `get_activity_subsecond_details(activity_id, maxchart=2000)` | `GET /activity-service/activity/{id}/subseconddetails?maxChartSize` | Only when `metadataDTO.hasSubsecondData`. | yes (empty) |
| `get_activity_swim_details(activity_id, maxchart=2000, maxpoly=4000)` | `GET /activity-service/activity/{id}/swimDetails?maxChartSize&maxPolylineSize` | Pool swims use this instead of `/details`. | yes (empty) |
| `get_activity_map_details(activity_id, maxpoly=4000, max_heat_map=4000)` | `GET /activity-service/activity/{id}/mapdetails?maxPolylineSize&maxHeatMapSize` | Polyline + heat map without charts. | yes |
| `get_activity_polyline(activity_id)` | `GET /activity-service/activity/polyline/{id}` | `gPolyline.encodedSamples`: a simplified track in Google's encoded polyline format (5 decimals), much smaller than `/details`. | yes |
| `get_activity_polyline_full_resolution(activity_id)` | `GET /activity-service/activity/{id}/polyline/full-resolution` | From the mobile app: every point as `[timestamp_ms, lat, lon]`, plus `minLat`/`maxLat`/`minLon`/`maxLon`. | yes |
| `get_activity_time_in_gear(activity_id)` | `GET /activity-service/activity/{id}/timeInGear` | From the mobile app. Only rides with electronic shifting have data. | yes (empty) |
| `get_activity_stamina_time_in_zones(activity_id, metric="speed")` | `GET /activity-service/activity/{id}/stamina-time-in-zones/{speed\|power}` | From the mobile app. | yes (empty) |
| `get_activity_connect_iq_fields(activity_id)` | `GET /activity-service/activity/{id}/connectIQDisplayInfo` | From the mobile app. | yes (empty) |
| `get_activity_workouts(activity_id)` | `GET /activity-service/activity/{id}/workouts` | From the mobile app: workouts linked to the activity. | yes (empty) |
| `get_activity_type_for_fit_sport(sport, sub_sport=0)` | `GET /activity-service/activity/activityType/{sport}/{subSport}` | From the mobile app: FIT `sport`/`sub_sport` to `typeId`/`typeKey`. | yes |
| `get_activity_power_curve(activity_id)` | `GET /activity-service/activity/{id}/powerCurve` | | yes (empty) |
| `get_adjacent_activities(activity_id)` | `GET /activity-service/activity/{id}/prev` + `/next` | `{"previous", "next"}` ids. | yes |
| `get_activity_event_types()` | `GET /activity-service/activity/eventTypes` | | yes |
| `get_activity_segments(activity_id)` | `GET /segment-service/segment/list/{activityId}` | | yes (empty) |

## Multi-day activities (`multidayactivity-service`, `fitnessstats-service`)

A multi-day activity groups the activities of a trip or expedition over several days. Ids are the `multiDayActivityUUID.uuid` strings. The paths are the ones the web app's multi-day activity pages read.

| Method | Endpoint | Notes | Live |
|---|---|---|---|
| `get_multi_day_activities(start=0, limit=20)` | `GET /multidayactivity-service/multi-day-activity/list?start&limit` | `[]` when there are none (Garmin answers 204). | yes |
| `get_multi_day_activity(multi_day_activity_id)` | `GET /multidayactivity-service/multi-day-activity/{uuid}` | `name`, `summary`, `startDate`, `endDate`, `activityIds`, `courseIds`, `accessControlRule`. | yes |
| `get_multi_day_activity_activities(multi_day_activity_id)` | `GET /activitylist-service/activities/multi-day-activity/{uuid}/{displayName}?start&limit=100&sortOrder=asc` | The timeline; rows as in `get_activities()`. Every page is read. | yes |
| `get_multi_day_activity_map(multi_day_activity_id)` | `GET /multidayactivity-service/multi-day-activity/{uuid}/activities/mapdetails?start&limit` | `encodedSamples` (encoded polyline) per activity with a track. Every page is read. | yes |
| `get_multi_day_activity_elevation(multi_day_activity_id)` | `GET /multidayactivity-service/multi-day-activity/{uuid}/activities/elevation` | Combined profile; `activities[].startDurationOffsetSecond`. | yes |
| `get_multi_day_activity_notes(multi_day_activity_id, start=None, end=None)` | `GET /multidayactivity-service/multi-day-activity/{uuid}/daily-notes?startDate&endDate` | `[{date, note}]`. | yes |
| `get_multi_day_activity_for_activity(activity_id)` | `GET /multidayactivity-service/multi-day-activity/activity/{activityId}/{displayName}` | The trip an activity belongs to, as a list; `[]` when none. | yes |
| `get_multi_day_activity_totals(multi_day_activity_id, metrics=None)` | `GET /fitnessstats-service/activity/multi-day-activity/{uuid}/lifetime-stats/{displayName}?groupByParentActivityType=false&metric=...` | `stats.all.<metric>` with `count`, `min`, `max`, `avg`, `sum`. Durations in milliseconds, distance and elevation in centimeters. Default metrics: distance, duration, elevationGain. | yes |
| `get_multi_day_activity_daily_stats(multi_day_activity_id, metrics=None)` | `GET /fitnessstats-service/activity/multi-day-activity/{uuid}/stats/{displayName}?groupByParentActivityType=true&aggregation=daily&metric=...` | Per day, split by parent activity type. | yes |
| `get_multi_day_activity_lifetime_stats(metrics=None)` | `GET /fitnessstats-service/activity/multi-day-activity/lifetime-stats?metric=...` and `GET /multidayactivity-service/multi-day-activity/lifetime-stats` | Totals over all trips, plus `count` (trips) and `days`. | yes |

Creating, editing and deleting multi-day activities (`POST`, `PUT`, `DELETE /multidayactivity-service/multi-day-activity[/{uuid}]`) and setting daily notes (`PATCH .../{uuid}/daily-notes`) are not implemented yet; all four worked when sent directly on a test account. Photos and LiveTrack sessions of a trip are not implemented.

## Gear (`gear-service` v2)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_gear_list(start=0, limit=20, gear_statuses=None, gear_type=None, sort_order=None)` | `GET /gear-service/gear/v2/list?start&limit[&gearStatuses&gearType&sortOrder]` | Dashed uuids; `get_gear` returns legacy undashed uuids. v2 only finds gear by the dashed, lower-case form, so the methods below convert either form to it. | yes |
| `get_gear_details(gear_uuid)` | `GET /gear-service/gear/v2/{uuid}` | | yes |
| `set_gear_status(gear_uuid, status)` | `PUT /gear-service/gear/v2/{uuid}/status/{ACTIVE\|RETIRED}` | | yes |
| `update_gear(gear_uuid, *, name, brand, model, gear_type, first_use_date, usage_type, max_usage_distance_km, max_usage_duration_min, notes, activity_type_keys)` | `PUT /gear-service/gear/v2/{uuid}` with the complete gear object | Garmin rejects partial bodies (400); the object from `get_gear_details` is sent back with the changed fields. `notes` persists — the legacy `get_gear()` record simply never includes it. `notes=""` is sent as `null`, which clears the note; Garmin rejects an empty string (400). | yes |
| `delete_gear(gear_uuid)` | `DELETE /gear-service/gear/v2/{uuid}` | Gone from `get_gear_details` (404) and `get_gear_list` afterwards. | yes |
| `get_gear_types()` | `GET /gear-service/gear/types` | | yes |
| `get_user_gear_types()` | `GET /gear-service/gear/v2/user-gear-types` | | yes |
| `get_gear_make_models(keywords)` | `GET /gear-service/gear/makemodels?keywords` | Autocomplete for the gear form. | yes |
| `get_activity_gear_v2(activity_id)` | `GET /gear-service/activity/v2/{activityId}` | `get_activity_gear` keeps the legacy `filterGear?activityId` call. | yes (empty) |

## Dogs (`https://gcx.garmin.com/family-api/profile-service`, `fitnessstats-service`)

Dog profiles live on the `gcx` sibling host; the stats are on `connectapi`.
Dog `weight` is in grams; `profileImageUrl` is a presigned link that expires
after about 24 hours. The China host (`gcx.garmin.cn`) has not been tried.

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_dogs(status=None)` | `GET https://gcx.<domain>/family-api/profile-service/profile/pets[?status=]` | `active` or `retired`; all dogs without it. | yes |
| `get_dog(dog_id)` | `GET https://gcx.<domain>/family-api/profile-service/profile/pets/{dogId}` | 404 for a missing dog. | yes |
| `get_dog_breeds()` | `GET https://gcx.<domain>/family-api/profile-service/profile/pets/dog/breeds` | Map of breed id (text) to key, e.g. `{"177": "DOG_BREED_AFFENPINSCHER"}`. | yes |
| `get_dog_lifetime_stats(metrics=None)` | `GET /fitnessstats-service/activity-animal/dog/stats/lifetime?metric=distance&metric=duration` | `metric` defaults to `distance` and `duration`, the only ones seen. | yes (empty) |
| `get_dog_stats(dog_ids, start, end)` | `POST /fitnessstats-service/activity-animal/dog/stats/bulk?startDate&endDate` with a JSON list of dog ids | Reads only. Per-day `countOfActivities` and `stats`. | yes (empty) |
| `get_dog_activities_enabled()` | `GET /userprofile-service/userprofile/optional-feature/dog-activities` | Whether the dog-activities feature is on. | yes |
| `create_dog(name, primary_breed_id=None, secondary_breed_ids=None, gender=None, is_neutered=None, weight_grams=None, birthdate=None)` | `POST https://gcx.<domain>/family-api/profile-service/profile/pets` with `name, primaryBreedId, secondaryBreedIds, gender, isNeutered, weight, birthdate, birthdatePrecision` | `weight` in grams whatever the unit setting; `birthdatePrecision` is `day`. | yes |
| `update_dog(dog_id, *, name, primary_breed_id, secondary_breed_ids, gender, is_neutered, weight_grams, birthdate)` | `PUT https://gcx.<domain>/family-api/profile-service/profile/pets/{dogId}` with every field | The web app always sends every field; the current dog is read and sent back with the changes. | yes |
| `set_dog_status(dog_id, status)` | `PUT https://gcx.<domain>/family-api/profile-service/profile/pets/{dogId}/status` with `{"status": "retired"\|"active"}` | 204. | yes |
| `delete_dog(dog_id)` | `DELETE https://gcx.<domain>/family-api/profile-service/profile/pets/{dogId}` | 204; 404 for a missing dog. | yes |
| `upload_dog_photo(dog_id, photo_path)` | `POST https://gcx.<domain>/family-api/profile-service/profile/pet/{dogId}/photo`, multipart part `photo` | `pet` is singular. PNG, JPEG or GIF. Replaces the photo; there is no delete. | yes |
| `set_activity_dogs(activity_id, dog_ids)` | `PUT /activity-service/activity/{activityId}` with `{activityId, metadataDTO: {hasDog, dogProfileIds}}` | `[]` removes all dogs. The web app sends the whole activity via POST with `X-HTTP-Method-Override: PUT`; this uses the partial update of `set_activity_favorite`. | yes |

## Devices (`device-service`, `devicesettings-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_all_devices()` | `GET /device-service/deviceregistration/devices/all/{displayName}` | Includes inactive devices. | yes |
| `get_historical_devices()` | `GET /device-service/deviceregistration/devices/historical` | | yes |
| `get_active_devices()` | `GET /device-service/deviceservice/device-info/active/{displayName}` | | yes |
| `get_user_device(device_id)` | `GET /device-service/deviceservice/user-device/{deviceId}` | Last upload/download timestamps. | yes |
| `get_device_app_info(device_id)` | `GET /device-service/deviceservice/app-info/device/{deviceId}` | | yes |
| `get_sensors()` | `GET /device-service/sensors` | Paired sensors. | yes (empty) |
| `get_device_messages()` | `GET /device-service/devicemessage/messages` | Pending software updates / pushed items. | yes |
| `get_device_displayed_activities(device_id)` | `GET /devicesettings-service/device/displayed-activities/{deviceId}` | | yes (empty) |
| `update_device_settings(device_id, settings)` | `PUT /device-service/deviceservice/device-info/settings/{deviceId}` | Partial settings object. | no |
| `get_device_solar_gain(device_id, start, end)` | `GET /device-service/devicemonitoring/solargain/{deviceId}/{start}/{end}` | The web app's multi-day solar call; `get_device_solar_data` keeps the web-gateway view. | yes (empty) |

## Workouts and schedule (`workout-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_workouts(start, limit, *, my_workouts_only, shared_workouts_only, include_atp, order_by, order_seq, sport_type_keys)` | `GET /workout-service/workouts?start&limit[&myWorkoutsOnly&sharedWorkoutsOnly&includeAtp&orderBy&orderSeq&sportTypeKey…]` | Existing method; the filters are new, optional keywords. | yes |
| `get_scheduled_workouts_by_period(start, end)` | `GET /workout-service/schedule/workoutScheduleByPeriod?startDate&endDate` | Does not return adaptive-plan sessions (use `get_scheduled_adaptive_plan_workouts`); returns workouts exposed by this schedule endpoint. | yes |
| `get_scheduled_adaptive_plan_workouts(start, end)` | `POST /graphql-gateway/graphql` `query{workoutScheduleSummariesScalar(startDate, endDate)}` | The entries with an `fbtAdaptivePlanId` (Garmin Coach). They have a `workoutUuid` but no workout ID. | yes |
| `get_adaptive_workout(workout_uuid)` | `GET /workout-service/fbt-adaptive/{workoutUuid}` | One Garmin Coach workout with its steps. | yes |
| `get_workout_count(include_atp=False)` | `GET /workout-service/workouts/count?includeAtp` | | yes |
| `get_workout_sport_types()` | `GET /workout-service/workouts/sport-types` | | yes |
| `get_workout_types()` | `GET /workout-service/workout/types` | Source of the ids in `garminconnect.workout`. | yes |
| `get_strength_benchmarks()` | `GET /workout-service/benchmarks` | | yes |
| `get_workout_sports()` | `GET /workout-service/workout/types/sport` | The sports a workout can be created for (`sportTypeId`, `sportTypeKey`, `displayOrder`), as the web app's sport picker reads them. | yes |
| `get_workout_sport_type_counts()` | `GET /workout-service/workouts/sport-types/count` | `workoutSportTypes` (`sportType`, `totalCount`) and `totalWorkoutCount`. | yes |
| `get_workout_schedule_summary(start=None, end=None)` | `GET /workout-service/schedule/summary?startDate&endDate` | From the Garmin Connect app: `scheduleWorkoutCount`, `scheduleStartDate`, `scheduleEndDate`. Without dates, counts from today with no end. | yes |
| `get_workout_schedule_export(start=None, end=None)` | `GET /workout-service/schedule/export/JSON?startDate[&endDate]` | The web app's schedule export: each scheduled workout with its full steps. Without `end`, about five weeks from `start`. | yes |
| `set_strength_benchmark(benchmark_key, one_rep_max, max_weight=None, reps=1, unit=None)` | `POST /workout-service/benchmarks`, or `PUT /workout-service/benchmarks/{id}` for a saved one | The web app's benchmark dialog body: `benchmarkKey`, `benchmarkCategoryKey`, `maxWeight`, `reps`, `oneRepMax`, `weightUnit: {"unitKey": "kilogram"\|"pound"}`, `linkedBenchmarkExercises`. Weights in kg or lb, 0.1-453.5 kg / 0.1-999.9 lb; `unit` defaults to the saved benchmark's unit, else the account's unit system. `max_weight` cannot exceed `one_rep_max`, and `reps` above 1 needs `max_weight`. Saved benchmarks show up in `get_strength_benchmarks()` with an `id`. | yes |
| `delete_strength_benchmark(benchmark_key)` | `DELETE /workout-service/benchmarks/{id}` | Refuses an exercise with no saved benchmark. | yes |
| `copy_workout(workout_id, name)` | `POST /workout-service/workout/copy/{workoutId}` (text/plain name) | Returns the new workout with its `workoutId`. | yes |
| `reschedule_workout(scheduled_workout_id, cdate)` | `PUT /workout-service/schedule/{scheduleId}` | Existing entry + `calendarDate`. | yes |
| `send_scheduled_workouts_to_devices()` | `PUT /workout-service/schedule/sendtodevices` | | no |

## Training plans (`trainingplan-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_training_plans(limit=None, start=None, status=None)` | `GET /trainingplan-service/trainingplan/plans[?limit&start&status]` | Existing method; parameters are new and optional. | yes |
| `get_active_training_plans(cdate=None)` | `GET /trainingplan-service/trainingplan/active-plans?startDate` | | yes (empty) |
| `get_training_plan_tasks(plan_id, locale="en")` | `GET /trainingplan-service/trainingplan/tasks/{planId}?localeKey` | | yes |
| `search_training_plans(start=1, limit=20, locale="en", **filters)` | `POST /trainingplan-service/trainingplan/search?start&limit&locale[&types&subTypes&categories&version]` (empty form body) | Garmin's plan catalogue. | yes |
| `schedule_training_plan(plan_id, start_date)` | `GET /trainingplan-service/trainingplan/schedule/{planId}?startDate` | Side-effecting GET, as the web app does it. | no |
| `delete_training_plan(plan_id)` | `DELETE /trainingplan-service/trainingplan/trainingplan/{planId}` | | no |

## Calendar (`calendar-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_calendar_year(year)` | `GET /calendar-service/year/{year}` | | yes |
| `get_calendar_week(cdate=None, first_day_of_week=1)` | `GET /calendar-service/year/{y}/month/{m-1}/day/{d}/start/{firstDayOfWeek}` | Month is 0-based; 0 = Sunday … 6 = Saturday. | yes |
| `get_calendar_events(start, end)` | `GET /calendar-service/events?startDate&endDate` | Race / goal events. | yes |
| `get_upcoming_events(days_forward=90, limit=10)` | `GET /calendar-service/events/upcoming?numDaysForward&limit` | | yes |
| `get_primary_event()` | `GET /calendar-service/event/primary` | None when there is no primary event. | yes |
| `get_calendar_event(event_id)` | `GET /calendar-service/event/{eventId}` | | yes |
| `create_calendar_event(event)` / `update_calendar_event(event_id, event)` / `delete_calendar_event(event_id)` | `POST /calendar-service/event`, `PUT`/`DELETE /calendar-service/event/{eventId}` | Full event object as returned by `get_calendar_event`. | no |
| `move_calendar_item(item_type, item_id, cdate, item=None)` | `PUT /calendar-service/calendarItem/{itemType}/{id}/date/{date}` | | no |
| `create_calendar_note(cdate, name, content="")` / `update_calendar_note(note_id, cdate, name, content="")` / `delete_calendar_note(note_id)` | `POST /calendar-service/note`, `PUT`/`DELETE /calendar-service/note/{id}` `{"noteName", "content", "date"[, "id"]}` | | yes |

## Courses (`course-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `get_courses()` | `GET /course-service/course/owner/{displayName}` | | yes (empty) |
| `get_course(course_id)` | `GET /course-service/course/{courseId}` | Geo points included. | no |
| `create_course(course)` / `update_course(course_id, course)` / `delete_course(course_id)` | `POST /course-service/course`, `PUT`/`DELETE /course-service/course/{courseId}` | | no |
| `download_course(course_id, fmt="gpx")` | `GET /course-service/course/gpx/{courseId}` or `/fit/{courseId}/0?elevation=true` | | no |
| `import_course(file_path)` | `POST /course-service/course/import` (multipart `file`) | GPX, TCX or FIT. | no |
| `convert_activity_to_course(activity_id)` | `GET /course-service/course/convert/activity/{activityId}` | Returns an unsaved course object for `create_course`. | yes |
| `get_course_favorites()` / `set_course_favorite(course_id, favorite=True)` | `GET`/`POST /course-service/course/favorites`, `DELETE …/favorites/course/{courseId}` | | yes (empty) / no |
| `get_pace_bands()` | `GET /course-service/pacebands` | PacePro bands. | yes (empty) |
| `get_pace_band_summaries(course_id)` | `GET /course-service/pacebands/summaries?courseId=` | PacePro bands made for one course. | yes (empty) |
| `get_power_guides(course_id=None)` | `GET /v1/powerguidances/summaries[?courseId=]` | PowerGuide summaries, as the web app requests them (no `course-service` prefix). | yes (empty) |
| `get_course_metadata(course_id)` | `GET /course-service/course/metadata/{courseId}` | `courseId`, `userProfileId`, `name`, `description`, `activityType`, `privacyRule`, `distanceInMeters`. | yes |
| `get_course_lines(course_id)` | `GET /course-service/course/{courseId}/lines` | Line segments with `distanceInMeters`, `bearing` and `points`. | yes |
| `get_course_climbs(course_id)` | `GET /course-service/course/climbs/onroute/{courseId}` | | yes (empty) |
| `get_course_onroute_features(course_id, climbs=True, hazards=True, unpaved_sections=True, high_traffic_sections=True)` | `GET /course-service/course/{courseId}/onroute-features?fetchClimbs=&fetchHazards=&fetchUnpavedSections=&fetchHighTrafficSections=` | Only requested kinds come back, and a kind may be missing (a running course got only `hazards`). Hazards are reported by other riders (`type`, `lat`/`lon`, `distanceIntoCourse`, `confirmCount`). | yes |
| `get_course_demands(course_id)` | `GET /course-service/course/{courseId}/demands` | `anaerobicCapacity`, `aerobicCapacity`, `aerobicEndurance` (0-100) and `feedbackPhraseKey`. Cycling courses only; Garmin answers 400 for other sports. | yes |
| `search_courses(north, south, east, west, size=20, start=0, course_types=None, min_distance=None, max_distance=None, min_ascent=None, max_ascent=None, name=None)` | `GET /course-service/course/search?north=&south=&east=&west=&size=[&start=][&courseType=…][&minDistance=&maxDistance=][&minAscent=&maxAscent=][&courseNameFilter=]` | `{"courseSummaryDTOs", "totalSearchHits"}`, including other people's public courses. `courseType` is repeated and upper-case. Distances and ascents are given in meters and sent in centimeters, as the web app does. | yes |

## PDF reports (`reportexport-service`)

| Method | Request | Notes | Verified |
|---|---|---|---|
| `request_report(category, start, end, options=None, locale="en-US")` | `POST /reportexport-service/export/init/{category}/{start}/{end}?locale` | Categories seen: `bloodPressure`, `wellnessactivity`. Returns `reportId`. | no |
| `get_report_status(report_id)` | `GET /reportexport-service/export/reportStatus/{reportId}` | Poll until `progress.status == "READY"`. | no |
| `download_report(report_id)` | `GET /reportexport-service/export/reportContent/{reportId}` | PDF bytes. | no |

## Other changes to existing methods

| Method | Change |
|---|---|
| `get_menstrual_data_for_date(fordate, today_date=None)` | Now sends `todayDate` (defaults to today in the user's timezone) like the web app always does. |
| `request_reload(cdate, device_id=None)` | Optional device id appended to the path. |
| `get_next_scheduled_workout()` | Docstring clarified: checks the calendar service for upcoming workouts; for adaptive/Coach plans, use `get_scheduled_adaptive_plan_workouts`, or `get_scheduled_workouts` together with `get_adaptive_training_plan_by_id`. |
| `today()`, `now()`, `get_user_timezone()` | New helpers; every default date/timestamp the library fills in now uses the profile timezone. |
| All API calls | HTTP 412 Precondition Failed with a reason code raises `GarminConnectConsentRequiredError`, a subclass of `GarminConnectConnectionError`; a 412 without one stays a `GarminConnectConnectionError`. Garmin returns 412 when the account has not granted upload consent; its `reason_code` is the body's `reasonCode` (for file uploads, `detailedImportResult.failures[].messages[].code`), 1 when the owner declined and 2 when they never answered. Verified with `create_manual_activity()` on every account tested, and code 1 with `upload_activity()` on an account that declined; fixed by `grant_upload_consent()`. |

## Differences found and deliberately kept

These library calls differ from what the web app sends today, but every one
of them was confirmed to still work against a live account, so they were kept
for backwards compatibility. The web-app variant is available as a new method
where useful.

| Library call | Web app today |
|---|---|
| `get_spo2_data` → `/wellness/daily/spo2/{date}` | `/wellness/daily/spo2acclimation/{date}` (`get_spo2_acclimation_data`) |
| `get_all_day_events` → `/wellness/dailyEvents?calendarDate` | `/wellness/dailyEvents/{displayName}?calendarDate` |
| `get_daily_steps` → `/stats/steps/daily/{s}/{e}` | `/stats/daily/{s}/{e}?statsType=STEPS&currentDate` (`get_daily_stats`) |
| `get_heart_rates`, `get_steps_data` → `…/{displayName}?date` | same path without the display name |
| `get_sleep_data` → `wellness-service/…/dailySleepData/{displayName}` | `sleep-service/sleep/dailySleepData?date` (`get_daily_sleep`) |
| `get_hill_score` → `/metrics/hillscore` | not called by the web app any more (served through GraphQL `hillScoreScalar`), still responds |
| `get_device_solar_data` → `/web-gateway/solar/…?singleDayView` | multi-day ranges use `/devicemonitoring/solargain/…` (`get_device_solar_gain`) |
| `get_gear`, `get_gear_stats`, `get_gear_defaults`, `set_gear_default` → legacy `gear-service/gear/…` | `gear-service/gear/v2/…` (`get_gear_list`, `get_gear_details`, …) |
| `upload_activity` → multipart field `file` | field `userfile`, path `/upload-service/upload/.fit` |
| `push_workout_to_device` → list body to `device-service/devicemessage/messages` | single object to `devicemessage-service/devicemessage/messages` |
| `get_gear_activities` → `start=0` | `start=1`; the server returns the same first page for both |

Changing a personal record's value (`PUT /personalrecord-service/personalrecord/{id}`, sent by the
web app's inline edit) answered HTTP 500 for a record added by hand, with the record as read and with
only its main fields, and `PUT /personalrecord-service/personalrecord/` with the id in the body
answered 403. It is left out; delete the record and add it again instead.

## Not implemented

Social and account-administration endpoints of the web app are left out on
purpose: comments, likes, image flags, connections and followers, groups,
leaderboards, inbox/newsfeed, ad-hoc challenge invites, profile image upload,
Office 365 calendar sync, Fitbit import, dive/golf specifics, device-synced
animals (`animal-service/animal`, empty on an account without a dog-capable
watch, so unverified), the
Index scale set-up (`weightscale-service`), dashboard layout (`userfocus-service`)
and UI preferences (`userpreference-service`, apart from lifestyle
auto-logging). Open an issue if you need one of them.

The GraphQL gateway operations the dashboard uses are listed in
[graphql_operations.md](graphql_operations.md).
