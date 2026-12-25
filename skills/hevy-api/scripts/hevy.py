#!/usr/bin/env python3
"""Command-line client for the Hevy API, one command per endpoint.

Reads the key from HEVY_API_KEY. Standard library only, on Python 3.11 or
newer. Every command prints JSON to stdout and errors to stderr.

    export HEVY_API_KEY="..."
    python3 hevy.py workouts --all | jq '.[].title'
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import os
import pathlib
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://api.hevyapp.com"

# No search route, so the ~500-entry catalogue is paged once and kept on disk.
CACHE_DIR = pathlib.Path(
    os.environ.get("XDG_CACHE_HOME", pathlib.Path.home() / ".cache")) / "hevy-skill"

# Off unless the user turns it on: writing training data to disk is their call.
CONFIG_DIR = pathlib.Path(
    os.environ.get("XDG_CONFIG_HOME", pathlib.Path.home() / ".config")) / "hevy-skill"
CONFIG_FILE = CONFIG_DIR / "config.json"
DB_FILE = CACHE_DIR / "hevy.db"
# Cached by default because --search needs it. 'cache clear' removes it too.
CATALOGUE_FILE = CACHE_DIR / "exercise_templates.json"

# Only workouts have a change feed, so only workouts sync exactly.
DATASETS = {
    "workouts": "exact incremental sync via /v1/workouts/events",
    "measurements": "no change feed: refreshed in full on every sync",
    "routines": "no change feed: refreshed in full on every sync",
}

# The mirror tables behind each dataset, the one row per item first.
DATASET_TABLES = {
    "workouts": ("workouts", "exercises", "sets"),
    "measurements": ("measurements",),
    "routines": ("routines",),
}

# Per-route pageSize caps. The API answers 400 above these.
PAGE_SIZE_CAP = {
    "/v1/workouts": 10,
    "/v1/workouts/events": 10,
    "/v1/routines": 10,
    "/v1/routine_folders": 10,
    "/v1/exercise_templates": 100,
    "/v1/body_measurements": 10,
    "/v1/pinned_notes": 100,
}

RETRY_STATUSES = {429, 500, 502, 503, 504}

# The Content-Types both image routes accept, keyed by file extension.
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".png": "image/png", ".webp": "image/webp"}

# Cache and cost notices go to stderr so stdout stays pipeable. HEVY_QUIET=1 silences.
CALLS_BEFORE_HINT = 10
_api_calls = 0


def warn(message: str) -> None:
    """For what would lose data unread, so HEVY_QUIET does not silence it."""
    print(f"[hevy] {message}", file=sys.stderr)


def notify(message: str) -> None:
    # "0" keeps the notices: a truthiness check would read it as quiet.
    if os.environ.get("HEVY_QUIET", "") in ("", "0"):
        print(f"[hevy] {message}", file=sys.stderr)


class HevyError(RuntimeError):
    """A response that was not a success, or status 0 for none at all."""

    def __init__(self, status: int, body: str, url: str, note: str | None = None) -> None:
        self.status = status
        self.body = body
        message = (f"HTTP {status} from {url}: {body[:400]}" if status
                   else f"No complete response from {url}: {body}")
        if note:
            message += "\n" + note
        super().__init__(message)


def api_key() -> str:
    key = os.environ.get("HEVY_API_KEY", "").strip()
    if not key:
        sys.exit("HEVY_API_KEY is not set. Get a key at https://developers.hevy.com/api-key")
    # http.client would print the whole key in the error it raises for one of these.
    if not re.fullmatch(r"[\x21-\x7e]+", key):
        sys.exit("HEVY_API_KEY holds a character no key can contain, such as a line break "
                 "or an ellipsis. Copy it again from https://developers.hevy.com/api-key")
    return key


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Fail on a redirect: following one sends the api-key header to the new host."""

    def redirect_request(self, *args, **kwargs) -> None:
        return None


OPENER = urllib.request.build_opener(NoRedirect)


WRITE_INTERRUPTED = ("The failed request was a write and may still have been "
                     "applied. Read the resource back before retrying: the API "
                     "cannot delete training data, so a duplicate create is permanent.")

# Dropped connections and timeouts are OSErrors. A body cut short is not.
TRANSPORT_ERRORS = (OSError, http.client.HTTPException)

# Fixed windows and no Retry-After header (https://developers.hevy.com/rate-limits).
RATE_LIMITED = ("Hevy counts requests in fixed windows of five minutes, or 24 "
                "hours for workout creates, and does not say when one ends. "
                "Wait for the window to pass before retrying.")


def request(method: str, path: str, params: dict | None = None,
            body: dict | None = None, retries: int = 3,
            upload: tuple[bytes, str] | None = None) -> object:
    """Call one endpoint and return the decoded JSON, or None for an empty body.

    Reads retry on 429, 5xx and network errors. Writes retry on 429 only: a
    429 was refused before processing, while a 5xx or a dropped connection can
    follow a commit, and re-sending would duplicate a permanent write.

    `upload` is a raw body and its Content-Type, for the two image routes.
    """
    url = BASE_URL + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)

    data = json.dumps(body).encode() if body is not None else None
    headers = {"api-key": api_key(), "Accept": "application/json"}
    if data:
        headers["Content-Type"] = "application/json"
    elif upload:
        data, headers["Content-Type"] = upload

    write = method != "GET"
    global _api_calls
    for attempt in range(retries + 1):
        _api_calls += 1
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with OPENER.open(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", "replace")
                if not raw.strip():
                    return None
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    # POST /v1/exercise_templates answers with a bare id, not
                    # JSON (reference/observed.md).
                    return raw.strip()
        except urllib.error.HTTPError as exc:
            with exc:
                try:
                    raw = exc.read().decode("utf-8", "replace")
                except TRANSPORT_ERRORS:
                    raw = "(the error body did not arrive)"
            # A 401 is the plain string "InvalidApiKey" as text/html, never JSON.
            retryable = exc.code == 429 or (not write and exc.code in RETRY_STATUSES)
            if retryable and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            note = (RATE_LIMITED if exc.code == 429
                    else WRITE_INTERRUPTED if write and exc.code >= 500 else None)
            raise HevyError(exc.code, raw, url, note) from None
        except TRANSPORT_ERRORS as exc:
            if not write and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            reason = getattr(exc, "reason", None) or exc
            raise HevyError(0, f"{type(exc).__name__}: {reason}", url,
                            WRITE_INTERRUPTED if write else None) from None
    raise AssertionError("unreachable")


def seg(value: str) -> str:
    """Quote one path segment, so an odd id becomes a clean 404 rather than a crash."""
    return urllib.parse.quote(str(value), safe="")


def paginate(path: str, key: str, page_size: int | None = None,
             extra: dict | None = None) -> list:
    """Walk every page of a list route and return the concatenated items."""
    cap = PAGE_SIZE_CAP.get(path, 10)
    size = min(page_size or cap, cap)
    items: list = []
    page = 1
    while True:
        params = {"page": page, "pageSize": size}
        if extra:
            params.update(extra)
        payload = request("GET", path, params=params)
        items.extend(payload.get(key, []))
        page_count = payload.get("page_count", page)
        if page >= page_count:
            return items
        page += 1


def read_json_arg(source: str) -> dict:
    """Load a JSON body from a file path, or from stdin when given '-'."""
    text = (sys.stdin.read() if source == "-"
            else pathlib.Path(source).read_text(encoding="utf-8"))
    return json.loads(text)


# What a read carries and the matching PUT rejects (reference/recipes.md). Dropped
# by name, so a key Hevy adds later fails loudly instead of vanishing.
READ_ONLY_KEYS = {"id", "routine_id", "created_at", "updated_at", "media"}


def write_body(kind: str, item: dict) -> dict:
    """Turn a workout or routine as read into the body its PUT accepts."""
    def exercise_body(exercise: dict) -> dict:
        kept = {k: v for k, v in exercise.items() if k not in ("index", "title")}
        notes = [{"content": note["content"]} for note in kept.pop("pinned_notes", None) or []]
        # `notes` repeats these and is ignored beside them (reference/objects.md).
        if notes or not kept.get("notes"):
            kept.pop("notes", None)
            kept["pinned_notes"] = notes
        kept["sets"] = [{k: v for k, v in one.items()
                         if k != "index" and not (k == "rep_range" and v is None)}
                        for one in exercise.get("sets") or []]
        return kept

    body = {k: v for k, v in item.items() if k not in READ_ONLY_KEYS}
    body["exercises"] = [exercise_body(e) for e in item.get("exercises") or []]
    warn("The API never returns whether a workout is private. Add \"is_private\": true "
         "to this body if it is." if kind == "workout" else
         "The API never returns a routine's own notes. Add \"notes\" to this body "
         "if it has any.")
    for exercise in item.get("exercises") or []:
        if not exercise.get("sets"):
            warn(f"{exercise.get('title')} has no sets, and Hevy drops an exercise "
                 f"written without any. Add a set to keep it.")
    return {kind: body}


def read_text_arg(value: str) -> str:
    """The argument itself, or stdin when given '-', for text with line breaks."""
    return sys.stdin.read().rstrip("\n") if value == "-" else value


def read_image_arg(source: str) -> tuple[bytes, str]:
    """Load an image file and name its Content-Type from the extension."""
    path = pathlib.Path(source)
    content_type = IMAGE_TYPES.get(path.suffix.lower())
    if not content_type:
        sys.exit(f"{source}: the image must be a .jpg, .jpeg, .png or .webp file")
    return path.read_bytes(), content_type


def emit(value: object) -> None:
    json.dump(value, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


def require_confirmation(args: argparse.Namespace) -> None:
    """Refuse a write unless it was asked for explicitly.

    The API cannot delete training data and has no undo, so an update or a
    deleted note is gone and a created workout stays.
    """
    if not getattr(args, "yes", False):
        sys.exit("This command writes to your Hevy account and cannot be undone.\n"
                 "The API cannot delete training data. Re-run with --yes to proceed.")


def exercise_catalogue(refresh: bool = False) -> list[dict]:
    """Every exercise template, cached on disk after the first walk."""
    cache = CATALOGUE_FILE
    if not refresh and cache.is_file():
        stored = json.loads(cache.read_text())
        notify(f"read {len(stored['exercise_templates'])} exercise templates from cache "
               f"(fetched {stored['fetched_at'][:19]}, {cache}). "
               f"Refresh with --refresh, remove with 'cache clear'.")
        return stored["exercise_templates"]
    templates = paginate("/v1/exercise_templates", "exercise_templates")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(
        {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
         "exercise_templates": templates}))
    notify(f"cached {len(templates)} exercise templates to {cache}. "
           f"The catalogue is a lookup table, not training history. "
           f"Remove it with 'cache clear'.")
    return templates


def parse_timestamp(value: str) -> dt.datetime:
    """Read either timestamp format the API uses.

    start_time arrives as 2024-08-14T18:30:00+00:00 and updated_at as
    2024-08-14T19:31:12.765Z, so a parser fixed to one of them fails on the
    other (reference/observed.md).
    """
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def rank_exercises(per_exercise: dict[str, dict], limit: int = 10) -> dict:
    """Rank template-id-keyed totals by volume and label them with their title."""
    ranked = sorted(per_exercise.items(), key=lambda kv: -kv[1]["volume_kg"])
    ranked_out: dict[str, dict] = {}
    for template_id, entry in ranked[:limit]:
        label = entry["title"]
        # Two templates can share a display name, and a title key would drop one.
        if label in ranked_out:
            label = f"{label} [{template_id}]"
        ranked_out[label] = {"sets": entry["sets"],
                             "volume_kg": round(entry["volume_kg"]),
                             "best_weight_kg": entry["best_weight_kg"]}
    return ranked_out


# weight_kg is the help received on these, not a load lifted (reference/objects.md).
ASSISTED_TYPES = {"bodyweight_assisted", "bodyweight_assisted_reps"}

# The API stores kilograms regardless of display preferences (reference/objects.md).
KG_PER_LB = 0.45359237


def to_pounds(summary: dict) -> dict:
    """Restate a summary in pounds, renaming every _kg key so nothing is misread."""
    def lb(kg, digits=1):
        if kg is None:
            return None
        pounds = kg / KG_PER_LB
        return round(pounds, digits) if digits is not None else round(pounds)

    out = dict(summary)
    out["volume_lb"] = lb(out.pop("volume_kg"), None)
    out["volume_by_muscle_group"] = {muscle: lb(value, None) for muscle, value
                                     in out["volume_by_muscle_group"].items()}
    out["top_exercises"] = {
        title: {"sets": entry["sets"],
                "volume_lb": lb(entry["volume_kg"], None),
                "best_weight_lb": lb(entry["best_weight_kg"])}
        for title, entry in out["top_exercises"].items()}
    weight = dict(out.pop("body_weight_kg"))
    for key in ("first", "latest"):
        if weight[key]:
            weight[key] = (weight[key][0], lb(weight[key][1]))
    weight["change_lb"] = lb(weight.pop("change_kg"), 2)
    out["body_weight_lb"] = weight
    return out


def missing_templates(workouts: list[dict], known: dict[str, dict]) -> dict[str, dict]:
    """Fetch the templates the cached catalogue lacks, by id.

    An exercise created after the catalogue was cached is one. Without its type,
    assistance would count as load.
    """
    ids = {e.get("exercise_template_id") for w in workouts for e in w.get("exercises", [])}
    found = {}
    for template_id in sorted(ids - set(known) - {None}):
        try:
            found[template_id] = request("GET", f"/v1/exercise_templates/{seg(template_id)}")
        except HevyError as exc:
            if exc.status != 404:
                raise
    return found


def training_summary(weeks: int) -> dict:
    """Aggregate recent training the way a person asks about it.

    The API answers per workout, so volume, set counts and muscle-group split
    have to be computed here.
    """
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(weeks=weeks)
    by_id = {t["id"]: t for t in exercise_catalogue()}

    workouts, page = [], 1
    while True:
        payload = request("GET", "/v1/workouts", params={"page": page, "pageSize": 10})
        batch = payload.get("workouts", [])
        workouts.extend(w for w in batch if parse_timestamp(w["start_time"]) >= since)
        # Workouts come newest first, so the walk stops at the first older page.
        if not batch or parse_timestamp(batch[-1]["start_time"]) < since:
            break
        if page >= payload.get("page_count", page):
            break
        page += 1

    by_id.update(missing_templates(workouts, by_id))

    volume_kg = sets = reps = assisted = 0
    per_muscle: dict[str, float] = {}
    per_exercise: dict[str, dict] = {}
    minutes = 0.0
    for workout in workouts:
        minutes += (parse_timestamp(workout["end_time"])
                    - parse_timestamp(workout["start_time"])).total_seconds() / 60
        for exercise in workout.get("exercises", []):
            template = by_id.get(exercise.get("exercise_template_id"), {})
            muscle = template.get("primary_muscle_group", "unknown")
            is_assisted = template.get("type") in ASSISTED_TYPES
            # Keyed on the id: a renamed template leaves old workouts under the
            # old title, splitting one exercise in two (reference/observed.md).
            entry = per_exercise.setdefault(
                exercise.get("exercise_template_id") or exercise.get("title", "unknown"),
                {"title": template.get("title") or exercise.get("title", "unknown"),
                 "sets": 0, "volume_kg": 0.0, "best_weight_kg": None})
            for one in exercise.get("sets", []):
                if one.get("type") == "warmup":
                    continue
                weight, count = one.get("weight_kg") or 0, one.get("reps") or 0
                if is_assisted:
                    weight = 0
                load = weight * count
                assisted += is_assisted
                sets += 1
                reps += count
                volume_kg += load
                per_muscle[muscle] = per_muscle.get(muscle, 0.0) + load
                entry["sets"] += 1
                entry["volume_kg"] += load
                if weight and (entry["best_weight_kg"] or 0) < weight:
                    entry["best_weight_kg"] = weight

    # Newest first. The walk needs the window plus one weighted entry for the
    # stale fallback, then stops.
    all_weights: list[tuple[str, float]] = []
    page = 1
    while True:
        payload = request("GET", "/v1/body_measurements",
                          params={"page": page, "pageSize": 10})
        batch = payload.get("body_measurements", [])
        all_weights.extend((m["date"], m["weight_kg"])
                           for m in batch if m.get("weight_kg"))
        if not batch or (all_weights
                         and dt.date.fromisoformat(batch[-1]["date"]) < since.date()):
            break
        if page >= payload.get("page_count", page):
            break
        page += 1
    weights = [w for w in all_weights if dt.date.fromisoformat(w[0]) >= since.date()]
    stale = not weights and all_weights

    return {
        "weeks": weeks,
        "since": since.date().isoformat(),
        "workouts": len(workouts),
        "hours_trained": round(minutes / 60, 1),
        "working_sets": sets,
        # Counted above and in reps, and left out of every volume figure.
        "assisted_sets": assisted,
        "reps": reps,
        "volume_kg": round(volume_kg),
        "volume_by_muscle_group": dict(
            sorted(((k, round(v)) for k, v in per_muscle.items()),
                   key=lambda kv: -kv[1])),
        "top_exercises": rank_exercises(per_exercise),
        "body_weight_kg": {
            "first": weights[-1] if weights else None,
            "latest": weights[0] if weights else (all_weights[0] if stale else None),
            "change_kg": round(weights[0][1] - weights[-1][1], 2)
            if len(weights) > 1 else None,
            # A null change with a latest reading means an empty window.
            "note": "latest reading predates the window" if stale else None,
        },
    }


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS workouts (
  id TEXT PRIMARY KEY, title TEXT, description TEXT, routine_id TEXT,
  start_time TEXT, end_time TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS exercises (
  workout_id TEXT, exercise_index INTEGER, title TEXT, notes TEXT,
  exercise_template_id TEXT, superset_id INTEGER,
  PRIMARY KEY (workout_id, exercise_index));
CREATE TABLE IF NOT EXISTS sets (
  workout_id TEXT, exercise_index INTEGER, set_index INTEGER, set_type TEXT,
  weight_kg REAL, reps INTEGER, distance_meters REAL, duration_seconds REAL,
  rpe REAL, custom_metric REAL,
  PRIMARY KEY (workout_id, exercise_index, set_index));
CREATE TABLE IF NOT EXISTS measurements (
  date TEXT PRIMARY KEY, weight_kg REAL, fat_percent REAL, payload TEXT);
CREATE TABLE IF NOT EXISTS routines (
  id TEXT PRIMARY KEY, title TEXT, folder_id INTEGER,
  created_at TEXT, updated_at TEXT, payload TEXT);
CREATE INDEX IF NOT EXISTS sets_template
  ON sets(workout_id, exercise_index);
CREATE INDEX IF NOT EXISTS workouts_start ON workouts(start_time);
"""

# One row per performed set, with its workout and exercise alongside.
SCHEMA_VIEW = """
CREATE VIEW IF NOT EXISTS performed_sets AS
SELECT w.id AS workout_id, w.title AS workout_title, w.start_time, w.end_time,
       e.exercise_index, e.title AS exercise_title, e.exercise_template_id,
       e.superset_id, s.set_index, s.set_type, s.weight_kg, s.reps,
       s.distance_meters, s.duration_seconds, s.rpe, s.custom_metric,
       (COALESCE(s.weight_kg, 0) * COALESCE(s.reps, 0)) AS volume_kg
FROM workouts w
JOIN exercises e ON e.workout_id = w.id
JOIN sets s ON s.workout_id = w.id AND s.exercise_index = e.exercise_index;
"""


def read_config() -> dict:
    if CONFIG_FILE.is_file():
        return json.loads(CONFIG_FILE.read_text())
    return {}


def write_config(config: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2) + "\n")


def enabled_datasets() -> list[str]:
    return read_config().get("cache", {}).get("datasets", [])


def require_cache(action: str) -> list[str]:
    datasets = enabled_datasets()
    if not datasets:
        sys.exit(f"The local mirror is off, so there is nothing to {action}.\n"
                 f"It is off by default: your training data stays on Hevy unless "
                 f"you choose otherwise.\n"
                 f"To turn it on, name the datasets you want stored:\n"
                 f"  hevy.py cache enable --workouts")
    return datasets


def open_db(read_only: bool = False) -> sqlite3.Connection:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if read_only:
        connection = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
    else:
        connection = sqlite3.connect(DB_FILE)
        connection.executescript(SCHEMA)
        connection.executescript(SCHEMA_VIEW)
    connection.row_factory = sqlite3.Row
    return connection


def store_workout(db: sqlite3.Connection, workout: dict) -> None:
    db.execute("INSERT OR REPLACE INTO workouts VALUES (?,?,?,?,?,?,?,?)",
               (workout["id"], workout.get("title"), workout.get("description"),
                workout.get("routine_id"), workout.get("start_time"),
                workout.get("end_time"), workout.get("created_at"),
                workout.get("updated_at")))
    # Replaced wholesale: a partial upsert would leave removed exercises behind.
    db.execute("DELETE FROM exercises WHERE workout_id = ?", (workout["id"],))
    db.execute("DELETE FROM sets WHERE workout_id = ?", (workout["id"],))
    for position, exercise in enumerate(workout.get("exercises") or []):
        index = exercise.get("index", position)
        db.execute("INSERT OR REPLACE INTO exercises VALUES (?,?,?,?,?,?)",
                   (workout["id"], index, exercise.get("title"),
                    exercise.get("notes"), exercise.get("exercise_template_id"),
                    exercise.get("superset_id")))
        for set_position, one in enumerate(exercise.get("sets") or []):
            db.execute("INSERT OR REPLACE INTO sets VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (workout["id"], index, one.get("index", set_position),
                        one.get("type"), one.get("weight_kg"), one.get("reps"),
                        one.get("distance_meters"), one.get("duration_seconds"),
                        one.get("rpe"), one.get("custom_metric")))


def drop_disabled(db: sqlite3.Connection, datasets: list[str]) -> dict[str, int]:
    """Delete rows no sync refreshes, which 'sql' would otherwise answer from."""
    dropped = {}
    for name, tables in DATASET_TABLES.items():
        if name in datasets:
            continue
        rows = db.execute(f"SELECT COUNT(*) AS n FROM {tables[0]}").fetchone()["n"]
        for table in tables:
            db.execute(f"DELETE FROM {table}")
        # Without its rows a watermark would make the next sync skip the backfill.
        db.execute("DELETE FROM meta WHERE key = ?", (f"{name}_watermark",))
        if rows:
            dropped[name] = rows
    return dropped


def sync(datasets: list[str], full: bool = False) -> dict:
    """Bring the mirror up to date. Cheap when nothing changed."""
    db = open_db()
    counts = {}

    if "workouts" in datasets:
        row = db.execute("SELECT value FROM meta WHERE key='workouts_watermark'").fetchone()
        # Taken before the walk, so a workout written mid-run is caught next time.
        started_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        since = "1970-01-01T00:00:00Z" if (full or not row) else row["value"]
        updated = deleted = 0
        page = 1
        while True:
            payload = request("GET", "/v1/workouts/events",
                              params={"page": page, "pageSize": 10, "since": since})
            for event in payload.get("events", []):
                if event.get("type") == "updated":
                    store_workout(db, event["workout"])
                    updated += 1
                elif event.get("type") == "deleted":
                    for table in ("sets", "exercises"):
                        db.execute(f"DELETE FROM {table} WHERE workout_id = ?", (event["id"],))
                    db.execute("DELETE FROM workouts WHERE id = ?", (event["id"],))
                    deleted += 1
            if page >= payload.get("page_count", page):
                break
            page += 1
        db.execute("INSERT OR REPLACE INTO meta VALUES ('workouts_watermark', ?)",
                   (started_at,))
        counts["workouts"] = {"updated": updated, "deleted": deleted}

    if "measurements" in datasets:
        # No change feed, so the table is rebuilt rather than patched.
        rows = paginate("/v1/body_measurements", "body_measurements")
        db.execute("DELETE FROM measurements")
        db.executemany("INSERT OR REPLACE INTO measurements VALUES (?,?,?,?)",
                       [(m["date"], m.get("weight_kg"), m.get("fat_percent"),
                         json.dumps(m)) for m in rows])
        counts["measurements"] = {"replaced": len(rows)}

    if "routines" in datasets:
        rows = paginate("/v1/routines", "routines")
        db.execute("DELETE FROM routines")
        db.executemany("INSERT OR REPLACE INTO routines VALUES (?,?,?,?,?,?)",
                       [(r["id"], r.get("title"), r.get("folder_id"),
                         r.get("created_at"), r.get("updated_at"), json.dumps(r))
                        for r in rows])
        counts["routines"] = {"replaced": len(rows)}

    # Last, so the write lock is not held while pages are fetched.
    dropped = drop_disabled(db, datasets)
    db.execute("INSERT OR REPLACE INTO meta VALUES ('last_synced_at', ?)",
               (dt.datetime.now(dt.timezone.utc).isoformat(),))
    db.commit()
    db.close()
    for name, rows in dropped.items():
        notify(f"removed {rows} stored {name} from the local mirror, "
               f"because {name} are not enabled")
    written = ", ".join(f"{name}: {v}" for name, v in counts.items())
    notify(f"wrote to the local mirror at {DB_FILE} ({written})")
    return counts


def run_query(statement: str) -> list[dict]:
    """Read-only. The mirror is derived data, and a write here would desync it."""
    if not re.match(r"^\s*(SELECT|WITH)\b", statement, re.IGNORECASE):
        sys.exit("Only SELECT and WITH statements are allowed. The mirror is a "
                 "copy of Hevy, so writes go to the API instead.")
    if not DB_FILE.is_file():
        sys.exit("The mirror is enabled but nothing is synced yet. "
                 "Run 'hevy.py sync' first, or drop --no-sync.")
    db = open_db(read_only=True)
    try:
        rows = [dict(row) for row in db.execute(statement).fetchall()]
    except (sqlite3.Error, sqlite3.Warning) as exc:
        # Warning is the multi-statement refusal on Python 3.11 and older.
        hint = (". The mirror is read-only: writes go to the API instead."
                if "readonly" in str(exc) else "")
        sys.exit(f"{type(exc).__name__}: {exc}{hint}")
    finally:
        db.close()
    stamp = ""
    if DB_FILE.is_file():
        peek = open_db(read_only=True)
        try:
            row = peek.execute("SELECT value FROM meta WHERE key='last_synced_at'").fetchone()
            stamp = f", synced {row['value'][:19]}" if row else ""
        finally:
            peek.close()
    notify(f"answered from the local mirror at {DB_FILE}{stamp}, not from the API")
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hevy.py", description="Hevy API client. One command per endpoint.")
    sub = parser.add_subparsers(dest="command", required=True)

    def listing(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--page", type=int, default=1)
        p.add_argument("--page-size", type=int)
        p.add_argument("--all", action="store_true", help="walk every page")
        return p

    sub.add_parser("user", help="GET /v1/user/info")

    listing("workouts", "GET /v1/workouts")
    sub.add_parser("workout-count", help="GET /v1/workouts/count")
    as_body = "print it as a body for the update command, without read-only keys"
    p = sub.add_parser("workout", help="GET /v1/workouts/{workoutId}")
    p.add_argument("workout_id")
    p.add_argument("--as-body", action="store_true", help=as_body)
    p = sub.add_parser("create-workout", help="POST /v1/workouts")
    p.add_argument("body", help="JSON file, or - for stdin")
    p = sub.add_parser("update-workout", help="PUT /v1/workouts/{workoutId}")
    p.add_argument("workout_id")
    p.add_argument("body", help="JSON file, or - for stdin")
    p = sub.add_parser("add-workout-image", help="POST /v1/workouts/{workoutId}/images")
    p.add_argument("workout_id")
    p.add_argument("image", help="a .jpg, .jpeg, .png or .webp file")
    p = listing("events", "GET /v1/workouts/events")
    p.add_argument("--since", help="ISO 8601, defaults to the epoch")

    listing("routines", "GET /v1/routines")
    p = sub.add_parser("routine", help="GET /v1/routines/{routineId}")
    p.add_argument("routine_id")
    p.add_argument("--as-body", action="store_true", help=as_body)
    p = sub.add_parser("create-routine", help="POST /v1/routines")
    p.add_argument("body", help="JSON file, or - for stdin")
    p = sub.add_parser("update-routine", help="PUT /v1/routines/{routineId}")
    p.add_argument("routine_id")
    p.add_argument("body", help="JSON file, or - for stdin")

    listing("folders", "GET /v1/routine_folders")
    p = sub.add_parser("folder", help="GET /v1/routine_folders/{folderId}")
    p.add_argument("folder_id")
    p = sub.add_parser("create-folder", help="POST /v1/routine_folders")
    p.add_argument("title")

    p = listing("templates", "GET /v1/exercise_templates")
    p.add_argument("--search", metavar="TEXT",
                   help="filter the cached catalogue by title substring")
    p.add_argument("--muscle", help="filter by primary muscle group")
    p.add_argument("--refresh", action="store_true", help="re-fetch the catalogue")
    p = sub.add_parser("template", help="GET /v1/exercise_templates/{exerciseTemplateId}")
    p.add_argument("template_id")
    p = sub.add_parser("create-template", help="POST /v1/exercise_templates")
    p.add_argument("body", help="JSON file, or - for stdin")
    p = sub.add_parser("history", help="GET /v1/exercise_history/{exerciseTemplateId}")
    p.add_argument("template_id")
    p.add_argument("--start", help="ISO 8601 start_date")
    p.add_argument("--end", help="ISO 8601 end_date")

    p = listing("pinned-notes", "GET /v1/pinned_notes")
    p.add_argument("--template", metavar="ID", help="only notes on this exercise template")
    p = sub.add_parser("create-pinned-note", help="POST /v1/pinned_notes")
    p.add_argument("template_id")
    p.add_argument("content", help="1 to 10,000 characters, or - for stdin")
    p = sub.add_parser("update-pinned-note", help="PUT /v1/pinned_notes/{noteId}")
    p.add_argument("note_id")
    p.add_argument("content", help="1 to 10,000 characters, or - for stdin")
    p = sub.add_parser("delete-pinned-note", help="DELETE /v1/pinned_notes/{noteId}")
    p.add_argument("note_id")

    listing("measurements", "GET /v1/body_measurements")
    p = sub.add_parser("measurement", help="GET /v1/body_measurements/{date}")
    p.add_argument("date", help="YYYY-MM-DD")
    p = sub.add_parser("create-measurement", help="POST /v1/body_measurements")
    p.add_argument("body", help="JSON file, or - for stdin")
    p = sub.add_parser("update-measurement", help="PUT /v1/body_measurements/{date}")
    p.add_argument("date", help="YYYY-MM-DD")
    p.add_argument("body", help="JSON file, or - for stdin")
    p = sub.add_parser("set-measurement-image",
                       help="PUT /v1/body_measurements/{date}/image")
    p.add_argument("date", help="YYYY-MM-DD")
    p.add_argument("image", help="a .jpg, .jpeg, .png or .webp file")

    p = sub.add_parser("summary", help="Aggregate recent training. Reads workouts "
                                      "and body measurements, computes locally.")
    p.add_argument("--weeks", type=int, default=4, help="1 to 52, default 4")
    p.add_argument("--unit", choices=("kg", "lb"), default="kg",
                   help="report weights in kilograms or pounds, default kg. "
                        "The API stores kilograms either way.")

    # Opt-in local mirror. Off unless the user turns it on.
    cache = sub.add_parser("cache", help="Manage the optional local mirror (off by default)")
    cache_sub = cache.add_subparsers(dest="cache_command", required=True)
    enable = cache_sub.add_parser("enable", help="store the named datasets locally, "
                                                  "besides any already enabled")
    for name, note in DATASETS.items():
        enable.add_argument(f"--{name}", action="store_true", help=note)
    cache_sub.add_parser("status", help="what is stored, how fresh, how large")
    cache_sub.add_parser("disable", help="stop using the mirror, keep the file")
    cache_sub.add_parser("clear", help="delete the mirror from disk")

    p = sub.add_parser("sync", help="Update the local mirror. Requires opt-in.")
    p.add_argument("--full", action="store_true", help="rebuild from the beginning")

    p = sub.add_parser("sql", help="Query the local mirror. Syncs first. Requires opt-in.")
    p.add_argument("statement", help="a SELECT or WITH statement")
    p.add_argument("--no-sync", action="store_true",
                   help="skip the freshness sync and query what is on disk")

    # Writes are permanent: the API cannot delete training data.
    for name in ("create-workout", "update-workout", "add-workout-image",
                 "create-routine", "update-routine", "create-folder",
                 "create-template", "create-pinned-note", "update-pinned-note",
                 "delete-pinned-note", "create-measurement", "update-measurement",
                 "set-measurement-image"):
        sub.choices[name].add_argument(
            "--yes", action="store_true",
            help="confirm this permanent write")

    return parser


def run_cache_command(args: argparse.Namespace) -> object:
    config = read_config()
    action = args.cache_command

    if action == "enable":
        named = [name for name in DATASETS if getattr(args, name, False)]
        if not named:
            sys.exit("Name at least one dataset. Nothing is stored implicitly.\n"
                     + "\n".join(f"  --{n:<14} {note}" for n, note in DATASETS.items()))
        # Added to what is already on: naming a second dataset is no request to drop the first.
        already = enabled_datasets()
        chosen = [name for name in DATASETS if name in named or name in already]
        config["cache"] = {
            "datasets": chosen,
            "enabled_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        write_config(config)
        return {
            "enabled": chosen,
            "database": str(DB_FILE),
            "note": "This writes your Hevy data to that file in plain text. "
                    "Remove it with: hevy.py cache clear",
            "next": "hevy.py sync",
        }

    if action == "status":
        datasets = enabled_datasets()
        state = {"enabled": bool(datasets), "datasets": datasets,
                 "database": str(DB_FILE), "exists": DB_FILE.is_file()}
        if DB_FILE.is_file():
            state["size_bytes"] = DB_FILE.stat().st_size
            db = open_db(read_only=True)
            try:
                rows = db.execute("SELECT key, value FROM meta").fetchall()
                state["meta"] = {r["key"]: r["value"] for r in rows}
                for table in ("workouts", "exercises", "sets", "measurements", "routines"):
                    state[f"{table}_rows"] = db.execute(
                        f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            finally:
                db.close()
        return state

    if action == "disable":
        config.pop("cache", None)
        write_config(config)
        return {"enabled": False,
                "note": f"{DB_FILE} is still on disk. Delete it with: hevy.py cache clear"}

    if action == "clear":
        config.pop("cache", None)
        write_config(config)
        removed = [str(f) for f in (DB_FILE, CATALOGUE_FILE) if f.is_file()]
        for f in (DB_FILE, CATALOGUE_FILE):
            f.unlink(missing_ok=True)
        notify(f"removed {len(removed)} cache file(s) from {CACHE_DIR}")
        return {"removed": removed,
                "note": "The exercise catalogue will be re-fetched and re-cached "
                        "the next time --search runs."}

    raise AssertionError(f"unhandled cache command {action}")


def run(args: argparse.Namespace) -> object:
    cmd = args.command

    def page_params() -> dict:
        return {"page": args.page, "pageSize": args.page_size}

    if cmd == "user":
        return request("GET", "/v1/user/info")

    if cmd == "workouts":
        if args.all:
            return paginate("/v1/workouts", "workouts", args.page_size)
        return request("GET", "/v1/workouts", params=page_params())
    if cmd == "workout-count":
        return request("GET", "/v1/workouts/count")
    if cmd == "workout":
        workout = request("GET", f"/v1/workouts/{seg(args.workout_id)}")
        return write_body("workout", workout) if args.as_body else workout
    if cmd == "create-workout":
        require_confirmation(args)
        return request("POST", "/v1/workouts", body=read_json_arg(args.body))
    if cmd == "update-workout":
        require_confirmation(args)
        return request("PUT", f"/v1/workouts/{seg(args.workout_id)}",
                       body=read_json_arg(args.body))
    if cmd == "add-workout-image":
        require_confirmation(args)
        return request("POST", f"/v1/workouts/{seg(args.workout_id)}/images",
                       upload=read_image_arg(args.image))
    if cmd == "events":
        # Sent explicitly: the spec's epoch default returns nothing (observed.md).
        extra = {"since": args.since or "1970-01-01T00:00:00Z"}
        if args.all:
            return paginate("/v1/workouts/events", "events", args.page_size, extra)
        params = page_params()
        params.update(extra)
        return request("GET", "/v1/workouts/events", params=params)

    if cmd == "routines":
        if args.all:
            return paginate("/v1/routines", "routines", args.page_size)
        return request("GET", "/v1/routines", params=page_params())
    if cmd == "routine":
        wrapped = request("GET", f"/v1/routines/{seg(args.routine_id)}")
        return write_body("routine", wrapped["routine"]) if args.as_body else wrapped
    if cmd == "create-routine":
        require_confirmation(args)
        return request("POST", "/v1/routines", body=read_json_arg(args.body))
    if cmd == "update-routine":
        require_confirmation(args)
        return request("PUT", f"/v1/routines/{seg(args.routine_id)}",
                       body=read_json_arg(args.body))

    if cmd == "folders":
        if args.all:
            return paginate("/v1/routine_folders", "routine_folders", args.page_size)
        return request("GET", "/v1/routine_folders", params=page_params())
    if cmd == "folder":
        return request("GET", f"/v1/routine_folders/{seg(args.folder_id)}")
    if cmd == "create-folder":
        require_confirmation(args)
        return request("POST", "/v1/routine_folders",
                       body={"routine_folder": {"title": args.title}})

    if cmd == "templates":
        if args.search or args.muscle or args.refresh:
            catalogue = exercise_catalogue(refresh=args.refresh)
            needle = (args.search or "").lower()
            return [t for t in catalogue
                    if needle in t.get("title", "").lower()
                    and (not args.muscle
                         or t.get("primary_muscle_group") == args.muscle)]
        if args.all:
            return paginate("/v1/exercise_templates", "exercise_templates", args.page_size)
        return request("GET", "/v1/exercise_templates", params=page_params())
    if cmd == "template":
        return request("GET", f"/v1/exercise_templates/{seg(args.template_id)}")
    if cmd == "create-template":
        require_confirmation(args)
        return request("POST", "/v1/exercise_templates", body=read_json_arg(args.body))
    if cmd == "history":
        return request("GET", f"/v1/exercise_history/{seg(args.template_id)}",
                       params={"start_date": args.start, "end_date": args.end})

    if cmd == "pinned-notes":
        extra = {"exercise_template_id": args.template}
        if args.all:
            return paginate("/v1/pinned_notes", "pinned_notes", args.page_size, extra)
        return request("GET", "/v1/pinned_notes", params={**page_params(), **extra})
    if cmd == "create-pinned-note":
        require_confirmation(args)
        return request("POST", "/v1/pinned_notes",
                       body={"pinned_note": {"exercise_template_id": args.template_id,
                                             "content": read_text_arg(args.content)}})
    if cmd == "update-pinned-note":
        require_confirmation(args)
        return request("PUT", f"/v1/pinned_notes/{seg(args.note_id)}",
                       body={"pinned_note": {"content": read_text_arg(args.content)}})
    if cmd == "delete-pinned-note":
        require_confirmation(args)
        return request("DELETE", f"/v1/pinned_notes/{seg(args.note_id)}")

    if cmd == "measurements":
        if args.all:
            return paginate("/v1/body_measurements", "body_measurements", args.page_size)
        return request("GET", "/v1/body_measurements", params=page_params())
    if cmd == "measurement":
        return request("GET", f"/v1/body_measurements/{seg(args.date)}")
    if cmd == "create-measurement":
        require_confirmation(args)
        return request("POST", "/v1/body_measurements", body=read_json_arg(args.body))
    if cmd == "update-measurement":
        require_confirmation(args)
        return request("PUT", f"/v1/body_measurements/{seg(args.date)}",
                       body=read_json_arg(args.body))
    if cmd == "set-measurement-image":
        require_confirmation(args)
        return request("PUT", f"/v1/body_measurements/{seg(args.date)}/image",
                       upload=read_image_arg(args.image))

    if cmd == "cache":
        return run_cache_command(args)

    if cmd == "sync":
        datasets = require_cache("sync")
        return {"synced": sync(datasets, full=args.full), "datasets": datasets}

    if cmd == "sql":
        datasets = require_cache("query")
        # Syncing here means no path can query a stale mirror by accident.
        if not args.no_sync:
            sync(datasets)
        return run_query(args.statement)

    if cmd == "summary":
        if not 1 <= args.weeks <= 52:
            sys.exit("--weeks must be between 1 and 52")
        summary = training_summary(args.weeks)
        return to_pounds(summary) if args.unit == "lb" else summary

    raise AssertionError(f"unhandled command {cmd}")


def suggest_mirror_if_expensive(command: str) -> None:
    """Mention the mirror only when this run paid for its absence.

    Cost is the honest trigger. Spotting a repeated query across runs would
    need a persistent log, which is the thing opting in exists to avoid.
    """
    if command in ("cache", "sync", "sql") or enabled_datasets():
        return
    if _api_calls < CALLS_BEFORE_HINT:
        return
    notify(f"this took {_api_calls} API calls. A local SQLite mirror can answer "
           f"repeat questions from disk instead. It is off by default and stores "
           f"your training data locally: 'hevy.py cache enable --workouts' turns "
           f"it on, and 'cache clear' removes it.")


def main() -> int:
    # JSON is UTF-8. A redirect on Windows is not, and would fail after the write.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace"
                               if stream is not sys.stdin else "strict")
    args = build_parser().parse_args()
    try:
        result = run(args)
        try:
            emit(result)
            sys.stdout.flush()
        except BrokenPipeError:
            # `| head` has read enough. The interpreter flushes once more at exit.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        suggest_mirror_if_expensive(args.command)
    except HevyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, json.JSONDecodeError, sqlite3.Error) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
