# Objects and enums

Every shared shape, field by field, from the pinned
[openapi.json](../openapi.json). `null` in the type column means the field is
nullable. A field marked required is required by the spec.

## Set (in a response)

Returned inside `Workout.exercises[].sets[]` and `Routine.exercises[].sets[]`.

| Field              | Type          | Notes                                            |
| ------------------ | ------------- | ------------------------------------------------ |
| `index`            | number        | position of the set within the exercise, from 0  |
| `type`             | string        | `normal`, `warmup`, `dropset` or `failure`       |
| `weight_kg`        | number, null  | kilograms, and for dumbbells the total of both   |
| `reps`             | number, null  |                                                  |
| `distance_meters`  | number, null  | metres                                           |
| `duration_seconds` | number, null  |                                                  |
| `rpe`              | number, null  | rating of perceived exertion, workout sets only  |
| `custom_metric`    | number, null  | floors or steps, for stair-machine exercises     |

A routine set carries `rep_range`, an object of `{start, end}` or `null`,
instead of `rpe`.

## Set (in a request)

`PostWorkoutsRequestSet`, `PostRoutinesRequestSet` and `PutRoutinesRequestSet`
share these fields. None is marked required, and there is no `index`, because
order comes from the array. A set that still carries one is rejected.

| Field              | Type          | Notes                                                  |
| ------------------ | ------------- | ------------------------------------------------------ |
| `type`             | string        | `warmup`, `normal`, `failure` or `dropset`             |
| `weight_kg`        | number, null  |                                                        |
| `reps`             | integer, null |                                                        |
| `distance_meters`  | integer, null |                                                        |
| `duration_seconds` | integer, null |                                                        |
| `custom_metric`    | number, null  |                                                        |
| `rpe`              | number, null  | workout sets only. `6, 7, 7.5, 8, 8.5, 9, 9.5, 10`     |
| `rep_range`        | object, null  | routine sets only. `{start, end}`                      |

**`rpe` is an enum, not a free number.** A value outside that list is a `400`.
A routine set has no `rpe`, and a workout set has no `rep_range`.

## Exercise (in a response)

| Field                  | Type         | Notes                                          |
| ---------------------- | ------------ | ---------------------------------------------- |
| `index`                | number       | position within the workout or routine, from 0 |
| `title`                | string       | resolved from the template, such as `Bench Press (Barbell)` |
| `pinned_notes`         | ExerciseNote[] | [notes](#notes-on-an-exercise), oldest first, empty without any |
| `notes`                | string, null | deprecated: the same notes joined into one string |
| `exercise_template_id` | string       | use it against `/v1/exercise_templates/{id}`   |
| `superset_id`          | number, null | `null` means the exercise is not in a superset |
| `sets`                 | Set[]        |                                                |

A routine exercise adds `rest_seconds`, an integer such as `120`, or `null`.

A superset id can be `0`, so test it against `null` rather than for truthiness
([observed.md](observed.md#1-the-superset-field-is-not-renamed)).

## Exercise (in a request)

| Field                  | Type          | Notes                                    |
| ---------------------- | ------------- | ---------------------------------------- |
| `exercise_template_id` | string        | such as `D04AC939`                       |
| `superset_id`          | integer, null | the same name the response uses          |
| `rest_seconds`         | integer, null | routines only                            |
| `pinned_notes`         | ExerciseNoteInput[] | `[{"content": "…"}]`, never `null` |
| `notes`                | string, null  | deprecated, and ignored beside `pinned_notes` |
| `sets`                 | Set[]         |                                          |

The request and response use the same name for `superset_id`, so nothing needs
renaming. A round trip still strips the response-only keys, because the write
schemas reject unrecognized ones
([recipes.md](recipes.md#editing-without-losing-data)).

## Notes on an exercise

An exercise in a workout or routine carries its notes twice since December
2026. `pinned_notes` holds them one by one, each with an `id`, a `content` and
a `created_at`. `notes` is the older field, now deprecated, and reads as the
contents joined by a blank line.

**An update rewrites all of them**, on a workout and on a routine alike:

| The update sends              | Notes afterwards                                   |
| ----------------------------- | -------------------------------------------------- |
| `pinned_notes` as `{content}` objects | exactly those                              |
| both fields                   | those in `pinned_notes`. `notes` is ignored        |
| `notes` alone                 | one note holding the whole string                  |
| `pinned_notes: []`            | none, whatever `notes` says                        |
| neither field                 | **none**                                           |
| `pinned_notes` as it was read | unchanged: a `400`, because of `id` and `created_at` |

Send `pinned_notes` with each entry cut to its `content`, and leave `notes`
out. Note ids are new after every update, so never store one. Verified on
2026-12-25 ([observed.md](observed.md#24-an-update-rewrites-an-exercises-notes)).

## Workout

| Field         | Type       | Notes                                       |
| ------------- | ---------- | ------------------------------------------- |
| `id`          | string     | UUID                                        |
| `title`       | string     |                                             |
| `routine_id`  | string, null | the routine it came from, `null` if none  |
| `description` | string, null |                                           |
| `start_time`  | string     | ISO 8601                                    |
| `end_time`    | string     | ISO 8601                                    |
| `updated_at`  | string     | ISO 8601                                    |
| `created_at`  | string     | ISO 8601                                    |
| `exercises`   | Exercise[] |                                             |
| `media`       | WorkoutMedia[] | images and videos, in display order     |

`is_private` can be sent when writing a workout, and no response carries it, so
a private workout cannot be told from a public one.

### WorkoutMedia

| Field           | Type   | Notes                                    |
| --------------- | ------ | ---------------------------------------- |
| `type`          | string | `image` or `video`, required             |
| `url`           | string | the image or video, required             |
| `thumbnail_url` | string | videos only                              |

`media` joined the spec on 2026-11-18. A workout without images carries an
empty array, and an uploaded image came back as `{"type": "image", "url": …}`.
No write schema carries the field, and a `PUT` that includes it is a `400`:
images arrive through
[their own route](workouts.md#post-v1workoutsworkoutidimages).

## Routine

| Field        | Type         | Notes                                  |
| ------------ | ------------ | -------------------------------------- |
| `id`         | string       | UUID                                   |
| `title`      | string       |                                        |
| `folder_id`  | number, null | `null` means the default `My Routines` |
| `updated_at` | string       | ISO 8601                               |
| `created_at` | string       | ISO 8601                               |
| `exercises`  | Exercise[]   | routine exercises, with `rest_seconds` |

`notes` can be sent when creating or updating a routine and never comes back,
the same way `is_private` behaves on a workout.

## RoutineFolder

| Field        | Type   | Notes                                     |
| ------------ | ------ | ----------------------------------------- |
| `id`         | number | numeric, unlike every other resource id   |
| `index`      | number | position in the folder list               |
| `title`      | string |                                           |
| `updated_at` | string | ISO 8601                                  |
| `created_at` | string | ISO 8601                                  |

## ExerciseTemplate

| Field                     | Type              | Notes                                        |
| ------------------------- | ----------------- | -------------------------------------------- |
| `id`                      | string            | the value to send as `exercise_template_id`  |
| `title`                   | string            |                                              |
| `type`                    | string            | one of the [types on a read](#exercise-types) |
| `primary_muscle_group`    | string            | one muscle group                             |
| `secondary_muscle_groups` | string[]          |                                              |
| `equipment`               | EquipmentCategory |                                              |
| `is_custom`               | boolean           | `true` for exercises the account created     |
| `thumbnail_url`           | string, null      | image URL, or `null` when absent             |

## PinnedNote

A note on an exercise template, from [the pinned-note routes](pinned-notes.md).

| Field                  | Type   | Notes                          |
| ---------------------- | ------ | ------------------------------ |
| `id`                   | string | UUID, stable across edits      |
| `exercise_template_id` | string | the exercise it is pinned to   |
| `content`              | string | 1 to 10,000 characters         |
| `created_at`           | string | ISO 8601                       |

## ExerciseHistoryEntry

One row per logged set, flattened, with the workout it came from repeated on
every row.

| Field                  | Type          | Notes                        |
| ---------------------- | ------------- | ---------------------------- |
| `workout_id`           | string        |                              |
| `workout_title`        | string        |                              |
| `workout_start_time`   | string        | ISO 8601                     |
| `workout_end_time`     | string        | ISO 8601                     |
| `exercise_template_id` | string        |                              |
| `weight_kg`            | number, null  |                              |
| `reps`                 | integer, null |                              |
| `distance_meters`      | integer, null |                              |
| `duration_seconds`     | integer, null |                              |
| `rpe`                  | number, null  |                              |
| `custom_metric`        | number, null  |                              |
| `set_type`             | string        | `warmup`, `normal`, `failure` or `dropset` |

There is no set index, so rows within one workout keep the order the API sends
them in.

## BodyMeasurement

`date` is the only required field, and it is the key: one entry per date. Every
other field is a nullable number.

A response also carries **`id`** and **`created_at`**, which the spec omits, and
it **leaves out any field that was never recorded** rather than sending `null`.
The measurement `PUT` ignores both if they are sent back.

`picture_url`, a nullable read-only string, joined the spec on 2026-11-18. It
is set through
[the image route](measurements.md#put-v1body_measurementsdateimage), never
through a measurement write.

`weight_kg`, `lean_mass_kg`, `fat_percent`, `neck_cm`, `shoulder_cm`,
`chest_cm`, `left_bicep_cm`, `right_bicep_cm`, `left_forearm_cm`,
`right_forearm_cm`, `abdomen`, `waist`, `hips`, `left_thigh`, `right_thigh`,
`left_calf`, `right_calf`.

**The last seven carry no unit suffix**, unlike the ones above them. They are
centimetres all the same.

`PutBodyMeasurement` is the same object without `date`, which comes from the
path instead. It has no `id` and no `created_at` either.

A routine set's `rep_range` reads as `null` and cannot be written as `null`
([observed.md](observed.md#22-a-routine-update-refuses-the-null-it-returns)).

## Timestamps

| Field | Format | Example |
| ----- | ------ | ------- |
| `start_time`, `end_time` | offset, whole seconds | `2024-08-14T18:30:00+00:00` |
| `created_at`, `updated_at` | `Z`, with milliseconds | `2024-08-14T19:31:12.765Z` |

One object carries both, so a parser written against either alone fails.

## Workout events

`GET /v1/workouts/events` returns `{page, page_count, events[]}`, where each
event is one of two shapes, told apart by `type`:

| `type`      | Fields                                       |
| ----------- | -------------------------------------------- |
| `updated`   | `type`, `workout` (a full `Workout`)         |
| `deleted`   | `type`, `id`, `deleted_at`                   |

`type` and `workout` are required on an update. `type` and `id` are required on
a delete, and `deleted_at` is not, though the one deletion observed on
2026-08-23 carried all three. When the feed has nothing to report, `events` is
an empty array
([observed.md](observed.md#14-an-empty-events-feed-answered-with-the-wrong-key)).

## Enums

**`EquipmentCategory`**: `none`, `barbell`, `dumbbell`, `kettlebell`,
`machine`, `plate`, `resistance_band`, `suspension`, `other`.

**`MuscleGroup`**: `abdominals`, `shoulders`, `biceps`, `triceps`, `forearms`,
`quadriceps`, `hamstrings`, `calves`, `glutes`, `abductors`, `adductors`,
`lats`, `upper_back`, `traps`, `lower_back`, `chest`, `cardio`, `neck`,
`full_body`, `other`.

**Set type**: `warmup`, `normal`, `failure`, `dropset`.

### Exercise types

The type fixes which set fields mean anything. The spec lists the values for
creating an exercise only, so the read column is what the 454 templates of one
account held on 2026-12-25. Rows marked * had no logged set to check, and follow
from the type's name.

| Type | Create | Read | Set fields that count |
| ---- | ------ | ---- | --------------------- |
| `weight_reps` | yes | yes | `weight_kg`, `reps` |
| `reps_only` | yes | yes | `reps` |
| `duration` * | yes | yes | `duration_seconds` |
| `distance_duration` | yes | yes | `distance_meters`, `duration_seconds` |
| `short_distance_weight` | yes | yes | `weight_kg`, `distance_meters` |
| `weight_duration` * | yes | not seen | `weight_kg`, `duration_seconds` |
| `bodyweight_reps` * | yes | not seen | `reps` |
| `bodyweight_assisted_reps` * | yes | not seen | `reps`, and `weight_kg` as assistance |
| `bodyweight_weighted` | no | yes | `reps`, and `weight_kg` as added weight |
| `bodyweight_assisted` | no | yes | `reps`, and `weight_kg` as assistance |
| `floors_duration` * | no | yes | `custom_metric` as floors, `duration_seconds` |
| `steps_duration` * | no | yes | `custom_metric` as steps, `duration_seconds` |

**On an assisted exercise a higher `weight_kg` is an easier set**: it is the
help received. Never add it to lifted volume.

**Hevy's app adds bodyweight, and the API does not.** For pull-ups, chin-ups,
dips and handstand push-ups the app counts
[bodyweight plus added weight, or minus assistance](https://help.hevyapp.com/hc/en-us/articles/44098622782487-Bodyweight-Exercises-in-Hevy-Bodyweight-vs-Assisted-vs-Weighted).
A volume summed from `weight_kg` is therefore lower than the app's on them.

**On a dumbbell exercise, `weight_kg` is the total lifted per rep.** Hevy's app
says so on the exercise screen, giving a pair of 10 kg dumbbells as 20 kg.
Nothing in the API enforces it and nothing marks an account that does otherwise
([recipes.md](recipes.md#dumbbell-weight-is-the-total-and-nothing-enforces-it)).

## Units

**Training payloads use metric units.** The account's display preferences come
from [GET /v1/user/info](user.md).

| Field | Unit |
| ----- | ---- |
| `weight_kg`, `lean_mass_kg` | kilograms |
| `distance_meters` | metres |
| every `_cm` measurement | centimetres |
| `duration_seconds` | seconds |

`weight_unit` is `kg` or `lbs`, and `distance_unit` is `kilometers` or `miles`.
These preferences do not change the units in API payloads. Per-exercise unit
overrides are not exposed by the current schema.

A number read off the phone will not match the API for anyone on imperial units.
Convert when you quote a figure back, and label it. One pound is 0.45359237 kilograms by
definition, so a kilogram is about 2.2046 pounds.

`custom_metric` is unrelated to any of this. It is the free-form set field, not
a measurement system.
