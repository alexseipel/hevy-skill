# Pinned notes

Four routes. A pinned note is text attached to an exercise template, and Hevy
shows it on that exercise in workouts, routines and the exercise details. They
joined the [spec](../openapi.json) between 2026-12-07 and 2026-12-15.

**Two different things carry the name.** These routes hold notes on an
exercise template. The `pinned_notes` array inside a workout or routine holds
that exercise's notes in that one object, and only a write to the workout or
routine changes it
([objects.md](objects.md#notes-on-an-exercise)).

An OAuth app needs `read-exercise` to list them and `modify-exercise` for the
rest ([auth.md](auth.md#scopes)).

## GET /v1/pinned_notes

Every note pinned on the account, oldest first.

| Parameter              | In    | Default | Notes                                  |
| ---------------------- | ----- | ------- | -------------------------------------- |
| `page`                 | query | 1       | 1 or greater                           |
| `pageSize`             | query | 100     | maximum 100                            |
| `exercise_template_id` | query | none    | only the notes on this exercise        |

```bash
curl -s "https://api.hevyapp.com/v1/pinned_notes?exercise_template_id=79D0BB3A" \
  -H "api-key: $HEVY_API_KEY"
```

```json
{ "page": 1, "page_count": 1, "pinned_notes": [
  { "id": "7c0e5c8e-4c2f-4a59-9b0e-0f6c2a3b4d5e", "exercise_template_id": "79D0BB3A",
    "content": "Elbows tucked, pause on the chest.", "created_at": "2024-08-14T12:00:00.000Z" } ] }
```

An unknown `exercise_template_id` answers `200` with an empty array, so a wrong
id reads as an exercise without notes. Observed 2026-12-25.

## POST /v1/pinned_notes

Pins a note and returns `201` with the bare `PinnedNote`.

```bash
curl -s -X POST "https://api.hevyapp.com/v1/pinned_notes" \
  -H "api-key: $HEVY_API_KEY" -H "Content-Type: application/json" \
  -d '{"pinned_note": {"exercise_template_id": "79D0BB3A", "content": "Elbows tucked, pause on the chest."}}'
```

Both fields are required, and `content` takes 1 to 10,000 characters. An
unknown exercise is a `400`, `{"error":"Exercise template not found"}`. Hevy
limits this route to 100 calls per 5 minutes for each account.

## PUT /v1/pinned_notes/{noteId}

Replaces the text and returns `200` with the bare `PinnedNote`. The `id` and
`created_at` stay the same.

```bash
curl -s -X PUT "https://api.hevyapp.com/v1/pinned_notes/$NOTE_ID" \
  -H "api-key: $HEVY_API_KEY" -H "Content-Type: application/json" \
  -d '{"pinned_note": {"content": "Elbows tucked, two-second pause on the chest."}}'
```

**Send `content` alone.** A note as read carries `id`, `exercise_template_id`
and `created_at`, and each is a `400` here. A note cannot move to another
exercise: delete it and pin a new one.

## DELETE /v1/pinned_notes/{noteId}

```bash
curl -s -X DELETE "https://api.hevyapp.com/v1/pinned_notes/$NOTE_ID" -H "api-key: $HEVY_API_KEY"
```

Returns `204` with no body. The API has no undo, so keep the text if it might
be wanted again.

## Errors

| Status | Trigger                                  | Body                                    |
| ------ | ---------------------------------------- | --------------------------------------- |
| 400    | a missing, empty or overlong `content`   | `{"error": "pinned_note.content: …"}`   |
| 400    | `pageSize` over 100, or a negative `page` | `{"error": "…"}`                       |
| 404    | an unknown or malformed note id          | `{"error": "Pinned note not found"}`    |
| 404    | `GET` on a single note                   | an HTML page: no such route             |

The spec declares neither `404` body. All of it was observed on 2026-12-25 with
one note, created, edited and deleted
([observed.md](observed.md#19-pinned-notes-went-live-in-december-2026)).
