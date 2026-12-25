# Recipes

Anything people ask for spans several calls and joins client-side. Each recipe is implemented in
[../scripts/hevy.py](../scripts/hevy.py): call the command when a shell is
available.

## Finding an exercise by name

There is no search route. The catalogue is about 500 entries over 5 pages at
`pageSize=100`, changing only when Hevy ships new exercises.

1. Page `/v1/exercise_templates` once at `pageSize=100`.
2. Cache the result on disk.
3. Match titles locally, case-insensitively, on a substring.

```bash
python3 scripts/hevy.py templates --search "bench press"
python3 scripts/hevy.py templates --search curl --muscle biceps
python3 scripts/hevy.py templates --refresh --search squat
```

Titles carry the equipment in brackets, so `Bench Press` matches fourteen
entries. Show them and let the user pick rather than guessing.

## Training summary over a period

Volume, set counts and a muscle-group split are computed here, not returned.

1. Walk `/v1/workouts` newest first, stopping at the first page whose last
   workout starts before the window ([observed.md](observed.md#ordering-which-the-spec-never-states)).
2. Join each exercise to the cached catalogue on `exercise_template_id` to get
   `primary_muscle_group` and `type`. Fetch an id it lacks on its own.
3. Sum `weight_kg * reps` per set, skipping `type: "warmup"` and every exercise
   whose template type is `bodyweight_assisted`.
4. Page `/v1/body_measurements` and take the newest and oldest inside the
   window.

```bash
python3 scripts/hevy.py summary --weeks 4
python3 scripts/hevy.py summary --weeks 4 --unit lb
```

**Skip warmup sets from volume.** Including them inflates it by roughly a fifth.

**Assistance is not load.** The summary counts those sets as `assisted_sets` and
adds nothing to the volume. Bodyweight is never included
([objects.md](objects.md#exercise-types)).

**Say what unit the figures are in.** The API answers in kilograms. Read
`weight_unit` from `/v1/user/info` for the account preference
([objects.md](objects.md#units)).
`--unit lb` renames every key as it converts, so a `volume_lb` cannot be read as
a `volume_kg`.

**A null weight change with a latest reading is not a flat weight.** The window
holds no measurement at all.

## Dumbbell weight is the total, and nothing enforces it

Hevy's app tells a user to log the total lifted per rep, so a pair of 10 kg
dumbbells is entered as 20 kg. Plenty of people enter one hand instead. The API
stores both identically and flags neither, so an account logging per hand
reports half the dumbbell volume it did.

**You cannot tell which from the data.** A weight that could only be per hand
needs a rack carrying half-increments. Its absence says nothing, and most
accounts never produce one, so treat the convention as unknown.

**Say which convention a number assumes, and ask when it matters.** Reporting
"31,000 kg of volume, counting dumbbell weights as logged" lets the user catch a
mismatch at once. It matters for a volume figure, a muscle-group split, or a
dumbbell lift compared against anything else. Trends survive either convention.

**Never correct it yourself.** Do not double a weight, adjust a summary, or
rewrite the sets. The convention is theirs to name, and changing history means a
`PUT` over every affected workout with no undo.

## Turning a routine into a logged workout

The routine holds the plan, the workout what happened. The API will not invent
the difference.

1. `GET /v1/routines/{routineId}`, remembering the result is wrapped in
   `{"routine": …}`.
2. Ask the user for the actual sets: weight, reps, and the start and end time.
3. Build the workout body from the routine's `exercise_template_id` and
   `superset_id`, and the user's numbers.
4. `POST /v1/workouts`.

Drop `rest_seconds` and `rep_range`, which exist on a routine set and not a
workout set. Never carry a planned weight into a workout as though performed.

## Progress on one exercise

`GET /v1/exercise_history/{exerciseTemplateId}` returns every logged set, one
row per set, unpaginated. Bound it with `start_date` and `end_date`.

```bash
python3 scripts/hevy.py history 79D0BB3A --start 2026-01-01T00:00:00Z
```

Rows carry no set index, so group by `workout_id` and keep the returned order.

## Keeping a local copy in step

1. Store the timestamp before the run starts.
2. Page `/v1/workouts/events?since=<last watermark>` until `page` reaches
   `page_count`.
3. Upsert `event.workout` on `type: "updated"`, delete `event.id` on
   `type: "deleted"`.
4. Save the stored timestamp as the new watermark.

Taking the timestamp first stops a workout written mid-run from being missed.
`/v1/workouts` alone never reports a deletion.

## Editing without losing data

`PUT /v1/body_measurements/{date}` overwrites: the spec says omitted fields
become `null`, and a live update confirmed it. `PUT /v1/workouts/{workoutId}`
and `PUT /v1/routines/{routineId}` drop omitted exercises the same way,
verified live ([observed.md](observed.md#write-behaviour)).

Read the object, turn it into a write body, change the one field, send it back.
The client does the second step:

```bash
python3 scripts/hevy.py workout "$WORKOUT_ID" --as-body > workout.json
# edit workout.json, then:
python3 scripts/hevy.py update-workout "$WORKOUT_ID" workout.json --yes
```

`routine --as-body` and `update-routine` work the same way. In another
language, make these changes to what you read:

| Where | Change |
| ----- | ------ |
| workout or routine | drop `id`, `routine_id`, `media`, `created_at`, `updated_at` |
| every exercise | drop `index`, `title` and `notes`, and cut each `pinned_notes` entry to its `content` |
| every set | drop `index`, and `rep_range` when it is `null` |
| the result | wrap it in `workout` or `routine` |

**Two fields never come back from a read**, so no conversion keeps them. Ask
whether the workout is private and add `"is_private": true` if it is. Add a
routine's own `notes` again if it had any. An exercise without sets disappears
too.

**Change a note in `pinned_notes`.** A `notes` string beside it is ignored, and
an exercise sent with neither field loses its notes
([objects.md](objects.md#notes-on-an-exercise)).

The client refuses a write without `--yes`, because a mistake is permanent.

## Querying with SQL, when the user has asked for it

The mirror is off by default, so this recipe does not apply until the user
turns it on. Never suggest it unprompted ([SKILL.md](../SKILL.md#the-local-mirror-is-off-and-stays-off-unless-asked)).

Once enabled, `performed_sets` is one row per performed set, joined to its
workout and exercise, with `volume_kg` precomputed:

```sql
SELECT substr(start_time, 1, 7) AS month,
       ROUND(MAX(weight_kg * (1 + reps / 30.0)), 1) AS best_e1rm_kg
FROM performed_sets
WHERE exercise_template_id = '79D0BB3A'   -- Bench Press (Barbell)
  AND set_type != 'warmup' AND reps > 0
GROUP BY month ORDER BY month DESC;
```

**Filter on `exercise_template_id`, never on `exercise_title`.**
`LIKE 'Bench Press%'` matches six templates, mixing barbell with dumbbell and
with the close-grip variant Hevy files under triceps, so `MAX()` returns a
number belonging to no exercise. Titles drift too ([observed.md](observed.md#an-exercise-title-is-a-display-name-not-an-identity)).

To compare variants rather than pick one, group by the id and label with the
title:

```sql
SELECT exercise_title, exercise_template_id,
       ROUND(MAX(weight_kg * (1 + reps / 30.0)), 1) AS best_e1rm_kg
FROM performed_sets
WHERE exercise_title LIKE 'Bench Press%' AND set_type != 'warmup' AND reps > 0
GROUP BY exercise_template_id
ORDER BY best_e1rm_kg DESC;
```

`weight_kg * (1 + reps / 30.0)` is the Epley estimate, drifting high above about
ten reps. Filter warmup sets out of anything measuring volume or effort. Every
weight column is kilograms, as the API returns them
([objects.md](objects.md#units)).

**`volume_kg` multiplies whatever `weight_kg` holds.** On an assisted exercise
that is help rather than load, and the mirror stores no exercise type, so
exclude those template ids by hand:

```bash
python3 scripts/hevy.py templates --all | jq -r '.[] | select(.type == "bodyweight_assisted") | .id'
```

**The mirror is never authoritative for writes.** It is a copy, rebuilt with
`hevy.py sync --full`.
