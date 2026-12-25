# Live observations and upstream changes

The [upstream spec](../openapi.json) was refreshed from
[Hevy's OpenAPI document](https://developers.hevy.com/openapi.json) on
**2026-12-25**. It holds 28 operations: the 22 of August, two image uploads
added in November and four [pinned-note routes](pinned-notes.md) added in
December. The numbered observations below retain their original numbering for
links.

**The spec moved in November 2026.** The Swagger bundle at
`api.hevyapp.com/docs` that served it answers `404`, and that address redirects
to `developers.hevy.com/docs`.

Read checks last ran on **2026-12-25** with `scripts/verify_live.py`. The three
pinned-note writes and both updates that carry notes were exercised by hand the
same day. The other write routes were last exercised on 2026-11-18
([write behaviour](#write-behaviour)).

Re-run the check before trusting a row:

```bash
HEVY_API_KEY=... python3 scripts/verify_live.py
```

**[openapi.corrected.json](../openapi.corrected.json) applies the remaining corrections.**
Upstream now declares its server and both security schemes, an `api-key`
header and an OAuth bearer token, so the four patches that added them are gone.

| # | Where | Original spec | Observation and current status |
| - | ----- | ------------- | ------------ |
| 1 | `Exercise` in every response | `supersets_id` | **`superset_id`**, matching the request field. Fixed upstream |
| 2 | `Routine.exercises[].rest_seconds` | `string` | **integer or null**. Fixed upstream |
| 3 | `ExerciseTemplate` | `equipment_category` | **`equipment`**. Fixed upstream |
| 4 | `pageSize` default | `5` on most list routes | **the route's own cap**, formerly except folders. Defaults updated upstream |
| 5 | `page` below 1 | `400` | **`0` returns page 1**, `-1` returns `400` |
| 6 | `page` past the end | `400` on most routes | **`200` with an empty array** on 2026-11-18, `404` before |
| 7 | `BodyMeasurement` | `date` plus measurement fields | adds **`id`** and **`created_at`**, and omits null fields |
| 8 | `Workout.routine_id` | `string` | **nullable**, `null` for an unplanned workout. Fixed upstream |
| 9 | Timestamp format | `2021-09-14T12:00:00Z` everywhere | **two formats**, see below |
| 10 | `GET /v1/workouts/events` | `since` defaults to the epoch | **omitting `since` returns no events at all** |
| 11 | every write that returns a body | returns the bare object | **wrapped in a key**. Upstream now documents all but the workout update and the folder create |
| 12 | `POST /v1/exercise_templates` | `{"id": <integer>}` | **a bare UUID string as `text/html`** |
| 13 | `POST /v1/body_measurements` | `200` | **`201`**. Fixed upstream |
| 14 | `GET /v1/workouts/events` with nothing to report | `events: []` | formerly a `workouts` key instead. **Fixed on the server** by 2026-11-18 |
| 15 | `GET /v1/routines/{routineId}`, unknown id | `200` and `400` only | **`404`**, like every other single-item GET |
| 16 | a wrong or missing credential | no `401` documented | **the plain string `InvalidApiKey` as `text/html`** for a key, **JSON** for a bearer token |
| 17 | a `404` body | JSON, where it is declared at all | **plain text as `text/html` on three routes**, JSON on two |
| 18 | `POST /v1/exercise_templates`, invalid body | `error` is a string | **an object holding an `issues` array** and a `name` |
| 19 | four pinned-note operations | absent until December 2026 | **served and documented**. Fixed upstream |
| 20 | `/v1/webhook-subscription` | absent | **served**, allowing `GET`, `POST` and `DELETE` |
| 21 | a rate-limited request | no `429` declared | **documented outside the spec**: empty body, no `Retry-After` |
| 22 | `rep_range` on `PUT /v1/routines/{routineId}` | nullable | **`null` is a `400`**. An object of nulls clears it |
| 23 | errors on the two image routes | no body declared | **JSON for `400`, `404` and `415`, an HTML page for `413`** |
| 24 | exercise `notes` and `pinned_notes` on an update | partly described | **sending neither erases the notes**, and ids as read are a `400` |
| 25 | the document itself | invalid OpenAPI in four ways | corrected, because code generators reject it |

## 1. The superset field is not renamed

The current response schemas use `superset_id`, matching requests and the
live API. The old `supersets_id` spelling was fixed upstream by 2026-10-27,
so the three rename patches were removed.

**A superset id can be `0`.** It is an index, not a database id, so a falsy
check drops the first superset of every workout. Test against `null`.

## 2. `rest_seconds` is a number

The current spec types `rest_seconds` as a nullable integer. Its old `string`
type was fixed upstream by 2026-10-27, so the type patch was removed.

## 3. Exercise templates carry `equipment`

```json
{ "id": "3BC06AD3", "title": "21s Bicep Curl", "type": "weight_reps",
  "primary_muscle_group": "biceps", "secondary_muscle_groups": [],
  "equipment": "barbell", "is_custom": false }
```

The values match the spec's `EquipmentCategory` enum. The response schema now
uses `equipment`, so its rename patch was removed on 2026-10-27. Creating a
custom exercise still sends `equipment_category`.

## 4. Page size defaults

The current spec defaults every list route to its cap. The four old default
patches were removed on 2026-10-27.

| Route | Current default | Cap |
| ----- | --------------- | --- |
| `/v1/workouts` | 10 | 10 |
| `/v1/routines` | 10 | 10 |
| `/v1/exercise_templates` | 100 | 100 |
| `/v1/routine_folders` | 10 | 10 |
| `/v1/body_measurements` | 10 | 10 |
| `/v1/workouts/events` | 10 | 10 |
| `/v1/pinned_notes` | 100 | 100 |

Folders previously defaulted to 5. A request without `pageSize` returned
seven folders on 2026-10-27, confirming that 5 no longer holds. The default
of 10 comes from the current spec: this account has too few folders to prove it.

Send `pageSize` explicitly. The verifier reports a skipped default check when
there are too few records to fill multiple pages.

## 5 and 6. Page bounds

`page=0` returns `200` with page 1, echoing `"page": 1`. `page=-1` returns
`400`.

**A page past the last returns `200` and an empty array**, echoing the
requested page beside the real `page_count`:

```json
{"page": 99999, "page_count": 5, "workouts": []}
```

All seven list routes answered this way on 2026-12-25. On 2026-10-27 the six
of the time answered `404` with `{"error":"Page not found"}`, and the spec still documents
`400`. A loop that waits for a `404` now never ends, so stop on `page_count`.

`pageSize=0` returns `200`. `pageSize` above the cap returns `400` with a
usable message:

```json
{"error":"pageSize must be less than or equal to 10"}
```

## 7. Body measurements carry an id, and omit their nulls

```json
{ "id": 10000001, "date": "2024-08-14", "weight_kg": 80.50000000000045,
  "fat_percent": 18.5, "created_at": "2024-08-14T11:59:31.028Z" }
```

Neither `id` nor `created_at` appears in the spec. An unrecorded field is
**absent**, not `null`, so `entry["chest_cm"]` raises where the spec implies a
`null`.

Neither is part of `PutBodyMeasurement`. The update ignores both, so stripping
them matches the schema and changes nothing on the server.

Note the float: `80.5` went in and `80.50000000000045` came back, because the
value is stored as a binary float. Round for display rather than assuming what
you sent comes back unchanged.

## 8. `routine_id` is nullable

A workout logged without a routine comes back with `routine_id: null`. The
current spec includes `nullable: true`, so the old patch was removed on
2026-10-27.

## 9. Two timestamp formats in one object

| Field | Format | Example |
| ----- | ------ | ------- |
| `start_time`, `end_time` | offset, no fractional seconds | `2024-08-14T18:30:00+00:00` |
| `created_at`, `updated_at` | `Z`, with milliseconds | `2024-08-14T19:31:12.765Z` |

Both are valid ISO 8601, and a strict parser written against one rejects the
other. Use a parser that accepts both.

## 10. Omitting `since` is not an epoch backfill

The spec gives `since` a default of `1970-01-01T00:00:00Z`, which reads as
"omitting it returns everything". It does not. On an account whose epoch
backfill spans many pages, a call without `since` returned `page_count: 1` and
zero events.

Whether the server substitutes a recent timestamp or the filter matches
nothing is undetermined, and telling them apart needs a write. The epoch
default does not hold either way, so send `since` explicitly on every call. The
corrected spec drops the false value rather than replacing it.

Re-checked 2026-11-18.

## 11. Writes answer with the object wrapped, and in an array

| Route | Answer on 2026-11-18 | Spec |
| ----- | -------------------- | ---- |
| `POST /v1/workouts` | `{"workout": [ {...} ]}`, a one-element array | the same |
| `PUT /v1/workouts/{workoutId}` | `{"workout": [ {...} ]}` | **a bare `Workout`** |
| `POST /v1/workouts/{workoutId}/images` | a bare `Workout` | the same |
| `POST`/`PUT` routines | `{"routine": {...}}`, an object | the same |
| `POST /v1/routine_folders` | `{"routine_folder": {...}}` | **a bare `RoutineFolder`** |
| `PUT /v1/body_measurements/{date}/image` | a bare `BodyMeasurement` | the same |
| `GET /v1/routines/{routineId}` | `{"routine": {...}}` | the same |
| every other `GET` for one item | the bare object | the same |

Two rows still disagree with the spec, and the corrected spec patches both.

**Routine writes changed shape.** On 2026-08-23 they answered
`{"routine": [ {...} ]}`, an array like the workout routes. On 2026-11-18 both
answered the object the spec documents, so the two `oneOf` patches were
removed. A client written against the August shape breaks on `routine[0]`.

One workout now answers in three shapes: bare from the `GET` and the image
upload, and inside a one-element array from the create and the update.

## 12. Creating an exercise template answers with plain text

```
HTTP 200
Content-Type: text/html; charset=utf-8

11111111-2222-3333-4444-555555555555
```

36 bytes, no JSON, no quotes. The spec promises `{"id": <integer>}`, so a
client parsing the body throws and one reading `.id` gets nothing. The value is
the new template's id, a UUID string like every other, not an integer.

Observed 2026-08-23 and again 2026-11-18.

## 13. Creating a measurement answers `201`

The spec now documents `201` with an empty body, matching the write observed
on 2026-08-23. The status patch was removed on 2026-10-27. Read the entry back
with `GET /v1/body_measurements/{date}` when you need the stored values.

## 14. An empty events feed answered with the wrong key

Fixed on the server. Up to 2026-10-27 a feed with nothing to report dropped
`events`, a required property, and sent an empty `workouts` array in its place.
On 2026-11-18 it sent the documented shape, and both patches for it were
removed:

```json
{ "page": 1, "page_count": 1, "events": [] }
```

`payload.get("events", [])` reads either shape.

## 15. An unknown routine id is 404

Every sibling single-item GET documents a `404`, and `PUT` on this same route
does too. The spec gives the GET `200` and `400` only, while the API answers
`404` for an unknown id like the rest. Observed 2026-08-23.

## 16. A 401 is plain text for a key, and JSON for a token

A missing or wrong key returns the string `InvalidApiKey` with
`Content-Type: text/html`. A wrong bearer token returns
`{"message":"Invalid or expired token"}` as `application/json`, a third error
shape beside `{"error": …}`. The spec declares both schemes and no `401`, so
check the status before parsing the body.

The key `401` was observed 2026-08-22 and re-checked across all 28 routes on
2026-12-25. The token `401` was observed 2026-11-18 on `/v1/user/info` with an
invalid token. No valid token has been exercised
([auth.md](auth.md)).

**Two routes answer `400` before they check the key.** A malformed body sent to
`POST /v1/exercise_templates` or `POST /v1/body_measurements` returns the
validation error even when the key is invalid, so a `400` there does not mean
the key was accepted. Send a well-formed body and the same request returns
`401`. The other 26 routes check the key first. Observed 2026-08-24,
re-checked 2026-12-25.

## 17. A 404 body is plain text on three routes

| Route | `404` body | Content type |
| ----- | ---------- | ------------ |
| `GET /v1/workouts/{workoutId}` | `Workout not found` | `text/html` |
| `GET /v1/routine_folders/{folderId}` | `Routine folder not found` | `text/html` |
| `GET /v1/exercise_templates/{exerciseTemplateId}` | `Exercise template not found` | `text/html` |
| `GET /v1/routines/{routineId}` | `{"error":"Routine not found"}` | `application/json` |
| `GET /v1/body_measurements/{date}` | `{"error":"Body measurement not found"}` | `application/json` |
| `PUT` and `DELETE /v1/pinned_notes/{noteId}` | `{"error":"Pinned note not found"}` | `application/json` |
| a path the server does not register | an HTML error page | `text/html` |

The spec declares a JSON body on the measurement routes and the routine update,
and nothing about content anywhere else. Nothing upstream warns a caller that three of these
throw on `json.loads`, so read the status first and the body as text. Observed
2026-08-24 and re-checked 2026-11-18, and the corrected spec declares both
shapes.

The list routes left this table on 2026-11-18, when a page past the end stopped
being a `404` ([5 and 6](#5-and-6-page-bounds)).

## 18. An invalid template body answers with an error object

`POST /v1/exercise_templates` sends
`{"error": {"issues": [...], "name": "ZodError"}}`, an object, where the spec
declares `error` as a string. `POST /v1/body_measurements` does
send a string, but the string is itself a JSON document, so neither route gives
a message you can show a user. Observed 2026-08-24, and with a valid key on
2026-11-18.

## 19. Pinned notes went live in December 2026

Hevy's guides named four pinned-note routes while the server still answered
`404` on 2026-11-18. The spec gained them between 2026-12-07 and 2026-12-15, and
on 2026-12-25 all four answered a personal key
([pinned-notes.md](pinned-notes.md)).

| Behaviour | Result |
| --------- | ------ |
| `POST /v1/pinned_notes` | `201`, the bare note |
| `PUT /v1/pinned_notes/{noteId}` | `200`, the bare note under the same `id` and `created_at` |
| the same `PUT` with the note as read | `400`: `id`, `exercise_template_id` and `created_at` are unrecognized |
| `content` empty, or 10,001 characters long | `400`, naming the limit |
| an unknown exercise template on the create | `400`, `{"error":"Exercise template not found"}` |
| `DELETE /v1/pinned_notes/{noteId}`, then again | `204`, then `404` |
| a note pinned to an exercise a workout uses | absent from that workout's `pinned_notes` |

Observed with one note on a test exercise, deleted afterwards.

**A route in the guides can be days from launch.** The two image routes were
named the same way and went live during the 2026-11-18 checks.

## 20. A webhook subscription route the spec omits

`OPTIONS /v1/webhook-subscription` answers `Allow: POST,DELETE,GET,HEAD`, so
the route is registered. Neither spec pinned here, from 2026-08 or 2026-10,
carried it.

| Probe | Answer |
| ----- | ------ |
| `GET`, valid key, no subscription | `404`, the plain text `Webhook subscription not found` |
| `GET` or `DELETE`, invalid key | `401`, `InvalidApiKey` |
| `POST`, invalid key, empty body | `400`, the plain text `Invalid request body` |

Observed 2026-11-18, and the `Allow` header again on 2026-12-25.

The body `POST` takes is unverified. Hevy describes the payload it delivers on
its key page ([auth.md](auth.md#personal-webhook)), and none was received here.

## 21. Rate limits are documented outside the spec

[Hevy's rate-limit page](https://developers.hevy.com/rate-limits) gives the
limits ([SKILL.md](../SKILL.md#rate-limits)) and the `429` they produce: an
empty body and no `Retry-After`. The spec declares a `429` on no operation.

Rapid reads drew a `429` in August 2026. None was provoked on 2026-11-18, so
the documented shape is unobserved.

## 22. A routine update refuses the null it returns

A routine set without a rep range reads back as `"rep_range": null`, and the
spec marks the field nullable on `PutRoutinesRequestSet`. Sending that `null`
to `PUT /v1/routines/{routineId}` answers `400`:

```json
{"error":"Expected object, received null. Expected object, received null"}
```

One message per offending set, and none names the field. Omitting the key is
accepted, and so is `{"start": null, "end": null}`, which reads back as `null`.
Observed 2026-11-18 on the update route only: the create route was not sent a
`null`.

## 23. Error bodies on the image routes

| Status | Trigger | Body |
| ------ | ------- | ---- |
| `400` | bytes that are no image | `{"error":"The request body is not a JPEG, PNG or WebP image"}` |
| `400` | a fourth upload to one workout | `{"error":"A workout can have at most 3 images and videos"}` |
| `400` | a malformed date on the measurement route | `{"error":"Invalid date"}` |
| `404` | an unknown workout | `{"error":"Workout not found"}` |
| `404` | a date with no entry | `{"error":"Body measurement not found"}` |
| `413` | an 11 MB body | an HTML page reading `Payload Too Large`, as `text/html` |
| `415` | another `Content-Type`, none, or an empty body | `{"error":"Send the image file as the request body with Content-Type image/jpeg, image/png or image/webp"}` |

The spec declares a body for the `400` alone. `GET /v1/workouts/{workoutId}`
sends its `404` as plain text
([17](#17-a-404-body-is-plain-text-on-three-routes)), so one unknown workout
id has two error shapes. Observed 2026-11-18.

## 24. An update rewrites an exercise's notes

Reads gained `pinned_notes` beside `notes` in December 2026, and the spec
deprecates `notes`. The spec says that `notes` is ignored when `pinned_notes` is
sent, and that an empty array removes the notes. Both hold.

It does not say these three things:

- **An exercise sent with neither field loses its notes.** The `PUT` answers
  `200`.
- **`pinned_notes` cannot go back as it was read.** Each entry carries `id` and
  `created_at`, and the `PUT` answers `400` with
  `Unrecognized key(s) in object: 'id', 'created_at'`.
- **`null` is a `400`**, "Expected array, received null". `notes` accepts it.

Two notes read back in `notes` as `one`, a blank line, then `two`. Sending that
string alone stores a single note holding all of it, so a client that knows only
`notes` merges them.

Observed 2026-12-25 with nine updates each on a test routine and a test workout.
The create routes were not tested.

The full table is in [objects.md](objects.md#notes-on-an-exercise).

## 25. The published document is not valid OpenAPI

Linted with Redocly 2.99.0 on 2026-12-25, the upstream file broke four rules:

| Upstream | Corrected to |
| -------- | ------------ |
| `"type": "enum"` on three schemas | `"type": "string"` |
| `"required": true` on a schema property | a `required` list on its parent |
| ten path parameters without a `schema` | a string, or an integer for `folderId` |
| text beside a `$ref` on two properties | the bare `$ref` |

`openapi-typescript` 7.13.0 crashes on the upstream file, and
`openapi-python-client` refuses it. With the corrections the first generates
everything. The second skips four operations: creating and updating a workout,
over the mixed numbers in the `rpe` enum, and both image uploads.

## Fields added in the current spec

`UserInfo` now documents `username`, `weight_unit`, `distance_unit` and
`is_pro`. `ExerciseTemplate` adds nullable `thumbnail_url`. Their presence
and types were checked on 2026-10-27 through user info and both template GETs.

Routine sets no longer document `rpe`, and routine exercises allow null
`rest_seconds` and `notes`. Workout descriptions and exercise notes are also
nullable. The live verifier checks routine set fields when the account has sets.

Since 2026-11-18 both `403` bodies document a `message` beside the `error`
code ([the `403` limits](#the-403-limits-are-free-account-limits)).

The same refresh added `Workout.media`, an array of `WorkoutMedia`, and
`BodyMeasurement.picture_url`. Every workout read on 2026-11-18 carried
`media`, and a measurement carried `picture_url` only once a picture was set
([objects.md](objects.md#workoutmedia)).

`PostWorkoutsRequestBody` now requires `workout`, and its object requires
`title`, `start_time`, `end_time` and `exercises`. `is_private` is optional
and defaults to `false`, according to the current spec.

## An unknown id is not always a 404

`GET /v1/exercise_history/{exerciseTemplateId}` answers `200` and
`{"exercise_history": []}` for an id that does not exist, while every other
single-item `GET` answers `404`. A typo reads as an exercise you have
never trained rather than as a wrong id. Check the id against the catalogue
before reporting an empty history. Observed 2026-08-24.

## Ordering, which the spec never states

**`/v1/workouts` and `/v1/body_measurements` return newest first**, and
`/v1/workouts/events` documents the same order. That is what makes an early
stop safe: walking `/v1/workouts` until the last item on a page falls outside
your window covers the window without paging the whole account.

**`/v1/routines` does not.** It groups by `folder_id`, one contiguous run per
folder, in ascending folder id, which is creation order. Unfoldered routines
come last. Measured 2026-08-23 over several folders of differing sizes.

A routine created today lands wherever its folder sits, not at the top, so
there is no early stop here. Page it all, or fetch by id.

## An exercise title is a display name, not an identity

`exercise_template_id` identifies an exercise. The `title` beside it is what
the app shows, and the two drift apart.

Hevy renames templates, and a workout logged before a rename keeps the title it
was written with. Reading it returns the old title next to an id whose
catalogue entry now reads differently, so one exercise arrives under two names.
`/v1/exercise_history/{exerciseTemplateId}` shows which the API treats as the
identity: it returns no title at all, only the id.

Titles also share prefixes. `Bench Press` is six templates once equipment is
counted, and `Bench Press - Close Grip (Barbell)` is a triceps exercise rather
than a chest one. Group and filter on `exercise_template_id`, and match titles
only to find that id ([recipes.md](recipes.md#finding-an-exercise-by-name)).

## Write behaviour

The ten write routes of the time were exercised against a real account on
**2026-11-18**, repeating the 2026-08-23 run and adding the two image routes.
The test objects have to be removed by hand, the API being unable to delete
them. The pinned-note routes followed on 2026-12-25
([19](#19-pinned-notes-went-live-in-december-2026)).

| Behaviour | Result |
| --------- | ------ |
| `PUT /v1/workouts/{workoutId}` with fewer exercises | **full replace**: two exercises became one |
| `PUT /v1/routines/{routineId}` with fewer exercises | **full replace**, same as workouts. An omitted `folder_id` left the folder alone |
| `PUT /v1/body_measurements/{date}` with one field | **full overwrite**: `fat_percent` and `chest_cm` were erased, the picture kept |
| `POST /v1/body_measurements` on an existing date | `409` with `{"error":"A measurement for this date already exists"}` |
| `superset_id` sent as `0` | round-trips unchanged, under the same field name |
| `rpe`, `rest_seconds`, `rep_range` | all round-trip unchanged |
| routine `notes` and workout `is_private` | accepted, and absent from every read |
| `POST /v1/routine_folders` | lands at **index 0** and pushes every existing folder down by one |
| `PUT` with the object just read | **`400`**: the write schemas reject unrecognized keys |
| `PUT /v1/routines/{routineId}` with `exercises: []` | `400`, "Array must contain at least 1 element(s)" |
| a set of `-100` kg times `-5` reps, an empty workout title | both accepted: no range validation |
| an exercise sent with `sets: []` | accepted, and the exercise is missing afterwards. On a workout 2026-11-18, on a routine 2026-12-25 |
| 151 sets in one exercise | **accepted** on a routine and on a workout ([below](#the-150-set-cap-is-not-enforced)) |
| several updates to one workout | one `updated` event in the feed, carrying the latest state |
| an update to an exercise's notes | rewrites them all, under new ids ([24](#24-an-update-rewrites-an-exercises-notes)) |

The folder case was measured twice: every existing folder moved from its index
to the next, relative order intact, with the new folder at 0. No folder update
or delete route exists, so the API cannot put the order back.

Deleting a workout in the app surfaces in `/v1/workouts/events` as
`{"type": "deleted", "id": "…", "deleted_at": "…"}`: all three fields present,
with `deleted_at` in the `Z`-millisecond format. The feed retains deletions, so
`verify_live.py` pins that shape on any account that holds one.

**A read response cannot be written back as it is.** The workout and routine
write schemas reject undeclared keys:

```json
{"error":"Unrecognized key(s) in object: 'index'. Unrecognized key(s) in object: 'index', 'title'. Unrecognized key(s) in object: 'media'"}
```

[recipes.md](recipes.md#editing-without-losing-data) lists what to change before
the same `PUT` returns `200`. The client does it with `--as-body`, checked on
2026-12-25 by writing a workout and a routine back unchanged.

**`PUT /v1/body_measurements/{date}` is the exception.** With `id`,
`created_at`, `date`, `picture_url` or an invented key in the body it answered
`200` each time, and the stored entry held only the measurement fields sent.

### Image uploads

| Behaviour | Result |
| --------- | ------ |
| a 1,200 by 1,600 PNG sent to a workout | `201`, stored as a 600 by 800 JPEG |
| the same PNG sent to a measurement | `200`, stored as a 900 by 1,200 JPEG |
| a 64 by 64 WebP | stored as a 64 by 64 JPEG: nothing is enlarged |
| a fourth image on one workout | `400` |
| `PUT /v1/workouts/{workoutId}` after an upload | **media kept**, same URLs |
| a second upload to one measurement | replaces the picture under a new URL |
| an upload to a workout | moves `updated_at` and shows in the events feed |

A media item is `{"type": "image", "url": "…"}`. Both routes store under one
CloudFront host, and the URLs answered without a key, the private workout's
included. No video was attached, so `thumbnail_url` is unobserved.

### The 150-set cap is not enforced

Hevy's help centre describes
[a cap of 150 sets per workout and per routine](https://help.hevyapp.com/hc/en-us/articles/34896183826455-Hevy-Set-Limit-Explained-Why-Workouts-and-Routines-Have-a-150-Set-Cap).
A `PUT` carrying 151 sets in one exercise answered `200` on a routine and on a
workout, and the routine read back with all 151. How the app treats such an
object was not checked, so stay under 150 regardless.

### A removed custom exercise still answers by id

Three custom exercises created through the API on 2026-08-23 were absent from
`GET /v1/exercise_templates` on 2026-11-18, and each still answered `200` to
`GET /v1/exercise_templates/{exerciseTemplateId}`. They were due to be deleted
in the app, which was not witnessed. Check the list, not the single-item
route, to learn whether an exercise still exists.

## No delete route for training data

`OPTIONS` makes the server enumerate its registered methods in the `Allow`
header, settling the question more firmly than probing. Checked 2026-08-23 and
again on 2026-12-25:

| Route | Allow |
| ----- | ----- |
| `/v1/workouts`, `/v1/routines`, `/v1/routine_folders` | `GET,HEAD,POST` |
| `/v1/workouts/{workoutId}`, `/v1/routines/{routineId}`, `/v1/body_measurements/{date}` | `GET,HEAD,PUT` |
| `/v1/routine_folders/{folderId}`, `/v1/exercise_templates/{exerciseTemplateId}` | `GET,HEAD` |

No `DELETE` and no `PATCH` is registered on any of these, and folders and
exercise templates cannot even be updated. Method overrides
(`X-HTTP-Method-Override`, `?_method=DELETE`) and guessed paths (`/delete` and
`/archive` suffixes, `/v2/`, `/v1/me`, `/v1/account`, `/v1/routines/count`) all
returned `404` on 2026-08-23. `verify_live.py` re-checks every row above.

Two `DELETE` routes exist under `/v1`, and neither removes training data. One
deletes [a pinned note](pinned-notes.md), the other a webhook subscription
([20](#20-a-webhook-subscription-route-the-spec-omits)).

Emptying is no back door either: a routine must keep at least one exercise.

Hevy's own apps do delete, through a separate API outside `/v1` that a
developer key cannot authenticate against. Deleting stays a job for the app.

## A write can reach the mobile app late

Something created through `/v1` shows in the web interface at once and can
reach the mobile app later. Observed twice on 2026-08-22, with custom exercises
and with a routine, each visible on the web while the phone showed neither.

Whether the app holds a cached copy or the write never signalled it is
undetermined. The data was on the server both times, so **check the web
interface before concluding a write failed.**

## The `403` limits are free-account limits

The current spec describes both `403`s as limits on free accounts. One caps
`POST /v1/routines` at 4 routines, not counting routines inside programs, and
the other caps `POST /v1/exercise_templates` at 7 custom exercises. Each body
pairs an `error` code with a `message`:

```json
{"error": "routine-limit-exceeded",
 "message": "Free accounts are limited to 4 routines. Upgrade to Hevy Pro (https://hevy.com/plans) to create more."}
```

A personal key needs Hevy Pro, per
[Hevy's developer overview](https://developers.hevy.com/). An active Pro
account therefore cannot reach either branch, and one well past the free cap
returned no `403`.

Hevy's pages do not say which free accounts reach the API. The users of an
OAuth app are the candidates, since the OAuth guide names no plan. Neither
`403` body has been observed.

What a lapsed subscription does is unverified. Treat the status as a plan
problem rather than something to retry, not as impossible.

## Still not verified

- **A key whose Pro subscription has lapsed.** The `403` reasoning above
  stands on Pro entitlement tracking the key, and nobody has watched a key
  outlive its plan.
- **Anything behind a bearer token.** No OAuth app was created, so the flow,
  the scopes and the app webhook in [auth.md](auth.md) rest on Hevy's guide
  alone.
- **The personal webhook.** The body `POST /v1/webhook-subscription` takes. The
  payload is Hevy's description, not a received request.
- **Notes on a create.** Whether `POST /v1/workouts` and `POST /v1/routines`
  treat the two note fields as the updates do
  ([24](#24-an-update-rewrites-an-exercises-notes)).
- **Whether an update without `is_private` publishes a private workout.** The
  spec defaults it to `false`, and no read returns it.
- **Whether a workout keeps its `routine_id` through an update.** No write body
  carries the field, and the workout tested had none.
- **The `429` body.** Documented as empty with no `Retry-After`, and unobserved.
- **A `null` rep range on the routine create.** Only the update was sent one
  ([22](#22-a-routine-update-refuses-the-null-it-returns)).
- **Video media.** No workout read carried one.
