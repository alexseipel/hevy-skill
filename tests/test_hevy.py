#!/usr/bin/env python3
"""Offline tests for the client. No key and no network: request() is replaced
with a fake serving canned pages, and every path the client writes is
redirected into a temporary directory.

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import datetime as dt
import http.client
import http.server
import importlib.util
import io
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock as mock
import urllib.error

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLIENT = ROOT / "skills" / "hevy-api" / "scripts" / "hevy.py"


def load_client():
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec = importlib.util.spec_from_file_location("hevy_client_under_test", CLIENT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


hevy = load_client()

NOW = dt.datetime.now(dt.timezone.utc)


def offset_ts(delta_days: float) -> str:
    """A start_time-style timestamp: offset form, whole seconds."""
    stamp = NOW - dt.timedelta(days=delta_days)
    return stamp.replace(microsecond=0).isoformat()


def day(delta_days: int) -> str:
    return (NOW - dt.timedelta(days=delta_days)).date().isoformat()


class FakeApi:
    """Serves canned pages per path and records every call it gets."""

    def __init__(self):
        self.pages: dict[str, dict[int, dict]] = {}
        self.calls: list[tuple[str, str, dict]] = []
        self.uploads: list[tuple[bytes, str] | None] = []
        self.bodies: list[dict | None] = []

    def request(self, method, path, params=None, body=None, retries=3, upload=None):
        params = params or {}
        self.calls.append((method, path, dict(params)))
        self.uploads.append(upload)
        self.bodies.append(body)
        return self.pages[path][params.get("page", 1)]

    def calls_to(self, path) -> list[dict]:
        return [params for _, called, params in self.calls if called == path]


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name)

        self.saved = {name: getattr(hevy, name) for name in
                      ("CACHE_DIR", "CONFIG_DIR", "CONFIG_FILE", "DB_FILE",
                       "CATALOGUE_FILE", "request")}
        self.addCleanup(lambda: [setattr(hevy, k, v) for k, v in self.saved.items()])

        hevy.CACHE_DIR = base / "cache"
        hevy.CONFIG_DIR = base / "config"
        hevy.CONFIG_FILE = hevy.CONFIG_DIR / "config.json"
        hevy.DB_FILE = hevy.CACHE_DIR / "hevy.db"
        hevy.CATALOGUE_FILE = hevy.CACHE_DIR / "exercise_templates.json"

        os.environ["HEVY_QUIET"] = "1"
        self.addCleanup(os.environ.pop, "HEVY_QUIET", None)

        self.api = FakeApi()
        hevy.request = self.api.request

    def write_catalogue(self, templates):
        hevy.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        hevy.CATALOGUE_FILE.write_text(json.dumps(
            {"fetched_at": NOW.isoformat(), "exercise_templates": templates}))

    # ------------------------------------------------------------------ util

    def test_parse_timestamp_reads_both_formats(self):
        offset = hevy.parse_timestamp("2024-08-14T18:30:00+00:00")
        zulu = hevy.parse_timestamp("2024-08-14T19:31:12.765Z")
        self.assertIsNotNone(offset.tzinfo)
        self.assertIsNotNone(zulu.tzinfo)
        self.assertLess(offset, zulu)

    def test_require_confirmation_refuses_without_yes(self):
        import argparse
        with self.assertRaises(SystemExit):
            hevy.require_confirmation(argparse.Namespace(yes=False))
        hevy.require_confirmation(argparse.Namespace(yes=True))

    def test_every_write_command_refuses_without_yes(self):
        """The dispatch itself must refuse, not only the helper it could skip."""
        argvs = [["create-workout", "-"], ["update-workout", "W1", "-"],
                 ["create-routine", "-"], ["update-routine", "R1", "-"],
                 ["create-folder", "Legs"], ["create-template", "-"],
                 ["create-pinned-note", "T1", "text"], ["update-pinned-note", "N1", "text"],
                 ["delete-pinned-note", "N1"],
                 ["create-measurement", "-"], ["update-measurement", "2024-01-01", "-"],
                 ["add-workout-image", "W1", "photo.jpg"],
                 ["set-measurement-image", "2024-01-01", "photo.jpg"]]
        parser = hevy.build_parser()
        for argv in argvs:
            with self.subTest(command=argv[0]):
                with self.assertRaises(SystemExit):
                    hevy.run(parser.parse_args(argv))
        self.assertEqual(self.api.calls, [], "a refused write must not reach the API")

    def test_every_write_command_takes_yes(self):
        """A write added without the flag would refuse forever, or never."""
        parser = hevy.build_parser()
        commands = next(a for a in parser._actions if hasattr(a, "choices") and a.choices).choices
        for name, command in commands.items():
            writes = command.format_usage() and any(
                "--yes" in a.option_strings for a in command._actions)
            method = next((c.help or "" for c in parser._subparsers._group_actions[0]._choices_actions
                           if c.dest == name), "").split(" ")[0]
            with self.subTest(command=name):
                self.assertEqual(writes, method in ("POST", "PUT", "DELETE"))

    def test_pinned_note_commands_wrap_the_content(self):
        self.api.pages["/v1/pinned_notes"] = {1: {"id": "N1"}}
        self.api.pages["/v1/pinned_notes/N1"] = {1: None}
        parser = hevy.build_parser()
        for argv in (["create-pinned-note", "T1", "Elbows in"],
                     ["update-pinned-note", "N1", "Elbows out"], ["delete-pinned-note", "N1"]):
            hevy.run(parser.parse_args(argv + ["--yes"]))
        self.assertEqual([(m, p) for m, p, _ in self.api.calls],
                         [("POST", "/v1/pinned_notes"), ("PUT", "/v1/pinned_notes/N1"),
                          ("DELETE", "/v1/pinned_notes/N1")])
        self.assertEqual(self.api.bodies, [
            {"pinned_note": {"exercise_template_id": "T1", "content": "Elbows in"}},
            {"pinned_note": {"content": "Elbows out"}}, None])

    def test_pinned_notes_keep_their_filter_on_every_page(self):
        self.api.pages["/v1/pinned_notes"] = {
            1: {"page": 1, "page_count": 2, "pinned_notes": [{"id": "a"}]},
            2: {"page": 2, "page_count": 2, "pinned_notes": [{"id": "b"}]}}
        notes = hevy.run(hevy.build_parser().parse_args(
            ["pinned-notes", "--all", "--template", "T1"]))
        self.assertEqual([n["id"] for n in notes], ["a", "b"])
        self.assertEqual(self.api.calls_to("/v1/pinned_notes"), [
            {"page": page, "pageSize": 100, "exercise_template_id": "T1"} for page in (1, 2)])

    def test_as_body_turns_a_read_into_what_the_update_accepts(self):
        """Every key dropped here is a 400, and a lost note is lost for good."""
        read = {"id": "W1", "title": "Push", "routine_id": None, "description": None,
                "start_time": "2024-08-14T12:00:00+00:00", "end_time": "2024-08-14T13:00:00+00:00",
                "created_at": "x", "updated_at": "x", "media": [], "exercises": [{
                    "index": 0, "title": "Bench Press (Barbell)", "exercise_template_id": "79D0BB3A",
                    "superset_id": 0, "notes": "one\n\ntwo",
                    "pinned_notes": [{"id": "N1", "content": "one", "created_at": "x"},
                                     {"id": "N2", "content": "two", "created_at": "x"}],
                    "sets": [{"index": 0, "type": "normal", "weight_kg": 100, "reps": 5, "rpe": None}]}]}
        self.api.pages["/v1/workouts/W1"] = {1: read}
        parser = hevy.build_parser()
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.assertEqual(hevy.run(parser.parse_args(["workout", "W1", "--as-body"])), {"workout": {
            "title": "Push", "description": None,
            "start_time": "2024-08-14T12:00:00+00:00", "end_time": "2024-08-14T13:00:00+00:00",
            "exercises": [{"exercise_template_id": "79D0BB3A", "superset_id": 0,
                           "pinned_notes": [{"content": "one"}, {"content": "two"}],
                           "sets": [{"type": "normal", "weight_kg": 100, "reps": 5, "rpe": None}]}]}})
        self.assertIs(hevy.run(parser.parse_args(["workout", "W1"])), read)

        self.api.pages["/v1/routines/R1"] = {1: {"routine": {
            "id": "R1", "title": "Legs", "folder_id": 42, "created_at": "x", "updated_at": "x",
            "exercises": [{"index": 0, "title": "Squat", "exercise_template_id": "D04AC939",
                           "rest_seconds": 90, "notes": None, "pinned_notes": [],
                           "sets": [{"index": 0, "reps": 5, "rep_range": None},
                                    {"index": 1, "reps": 5, "rep_range": {"start": 4, "end": 6}}]}]}}}
        self.assertEqual(hevy.run(parser.parse_args(["routine", "R1", "--as-body"])), {"routine": {
            "title": "Legs", "folder_id": 42, "exercises": [{
                "exercise_template_id": "D04AC939", "rest_seconds": 90, "pinned_notes": [],
                "sets": [{"reps": 5}, {"reps": 5, "rep_range": {"start": 4, "end": 6}}]}]}})

    def test_as_body_warns_about_what_an_update_would_drop(self):
        """HEVY_QUIET silences cache notices. These cost data when unread."""
        exercise = {"title": "Squat", "exercise_template_id": "D04AC939", "sets": []}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            body = hevy.write_body("workout", {"title": "Legs", "exercises": [
                exercise, dict(exercise, notes="kept", pinned_notes=[], sets=[{"index": 0, "reps": 5}])]})
        self.assertIn("is_private", err.getvalue())
        self.assertEqual(err.getvalue().count("has no sets"), 1)
        self.assertEqual(body["workout"]["exercises"][1]["notes"], "kept")
        self.assertNotIn("pinned_notes", body["workout"]["exercises"][1])

    def test_a_malformed_key_is_refused_without_being_printed(self):
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)
        for key in ("secret-part1\nsecret-part2", "secret\u2026"):
            os.environ["HEVY_API_KEY"] = key
            with self.subTest(key=key), self.assertRaises(SystemExit) as refused:
                self.saved["request"]("GET", "/v1/user/info")
            self.assertNotIn("secret", str(refused.exception))

    def test_a_redirect_is_an_error_and_never_carries_the_key_along(self):
        followed = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                followed.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def log_message(self, *args): pass

        with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            os.environ["HEVY_API_KEY"] = "test-key"
            self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)
            with mock.patch.object(hevy, "BASE_URL", f"http://127.0.0.1:{server.server_port}"):
                with self.assertRaises(hevy.HevyError) as failed:
                    self.saved["request"]("GET", "/v1/user/info")
            server.shutdown()
        self.assertEqual((failed.exception.status, followed), (302, ["/v1/user/info"]))

    def test_image_commands_send_the_file_raw_under_its_own_content_type(self):
        """Both image routes take the bytes as the body, not JSON or multipart."""
        photo = pathlib.Path(self.tmp.name) / "Progress.PNG"
        photo.write_bytes(b"\x89PNG fake")
        self.api.pages["/v1/workouts/W1/images"] = {1: {"id": "W1", "media": []}}
        self.api.pages["/v1/body_measurements/2024-01-01/image"] = {1: {"date": "2024-01-01"}}
        parser = hevy.build_parser()
        hevy.run(parser.parse_args(["add-workout-image", "W1", str(photo), "--yes"]))
        hevy.run(parser.parse_args(["set-measurement-image", "2024-01-01", str(photo), "--yes"]))
        self.assertEqual([(m, p) for m, p, _ in self.api.calls],
                         [("POST", "/v1/workouts/W1/images"),
                          ("PUT", "/v1/body_measurements/2024-01-01/image")])
        self.assertEqual(self.api.uploads, [(b"\x89PNG fake", "image/png")] * 2)

    def test_an_image_of_an_unsupported_type_is_refused_before_any_call(self):
        gif = pathlib.Path(self.tmp.name) / "photo.gif"
        gif.write_bytes(b"GIF89a")
        parser = hevy.build_parser()
        with self.assertRaises(SystemExit) as refused:
            hevy.run(parser.parse_args(["add-workout-image", "W1", str(gif), "--yes"]))
        self.assertIn(".webp", str(refused.exception))
        self.assertEqual(self.api.calls, [])

    def test_request_sends_an_upload_as_the_raw_body(self):
        class FakeResp(io.BytesIO):
            status = 201
            def __enter__(self): return self
            def __exit__(self, *args): return False

        os.environ["HEVY_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)
        sent = []

        def urlopen(req, timeout=None):
            sent.append((req.get_method(), req.data, req.get_header("Content-type")))
            return FakeResp(b'{"id": "W1"}')

        with mock.patch.object(hevy.OPENER, "open", urlopen):
            body = self.saved["request"]("POST", "/v1/workouts/W1/images",
                                         upload=(b"raw bytes", "image/webp"))
        self.assertEqual(sent, [("POST", b"raw bytes", "image/webp")])
        self.assertEqual(body, {"id": "W1"})

    def test_notify_prints_unless_quiet_is_truthy(self):
        for value, expected in (("1", ""), ("0", "[hevy] ping\n"), ("", "[hevy] ping\n")):
            os.environ["HEVY_QUIET"] = value
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                hevy.notify("ping")
            self.assertEqual(err.getvalue(), expected, f"HEVY_QUIET={value!r}")
        os.environ["HEVY_QUIET"] = "1"

    def test_path_ids_are_url_quoted(self):
        self.api.pages["/v1/workouts/an%20odd%2Fid"] = {1: {"id": "an odd/id"}}
        parser = hevy.build_parser()
        hevy.run(parser.parse_args(["workout", "an odd/id"]))
        self.assertEqual(self.api.calls[0][1], "/v1/workouts/an%20odd%2Fid")

    def test_request_passes_a_plain_text_body_through(self):
        """POST /v1/exercise_templates answers with a bare UUID, not JSON."""
        class FakeResp(io.BytesIO):
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False

        os.environ["HEVY_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)
        real_request = self.saved["request"]
        with mock.patch.object(hevy.OPENER, "open",
                               return_value=FakeResp(b"11111111-2222-3333-4444-555555555555")):
            body = real_request("POST", "/v1/exercise_templates",
                                body={"exercise": {"title": "x"}})
        self.assertEqual(body, "11111111-2222-3333-4444-555555555555")

    def failing_urlopen(self, code: int, attempts: list):
        def urlopen(req, timeout=None):
            attempts.append(req.get_method())
            raise urllib.error.HTTPError(req.full_url, code, "error", None,
                                         io.BytesIO(b"server error"))
        return urlopen

    def test_request_retries_reads_but_not_writes_on_5xx(self):
        """A re-sent write can duplicate, and the API cannot delete the copy."""
        real_request = self.saved["request"]
        os.environ["HEVY_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)

        attempts: list = []
        with mock.patch.object(hevy.OPENER, "open",
                               self.failing_urlopen(502, attempts)), \
             mock.patch.object(hevy.time, "sleep"):
            with self.assertRaises(hevy.HevyError) as failed:
                real_request("POST", "/v1/workouts", body={}, retries=3)
        self.assertEqual(len(attempts), 1, "a write must not be re-sent after a 5xx")
        self.assertIn("may still have been applied", str(failed.exception))

        attempts.clear()
        with mock.patch.object(hevy.OPENER, "open",
                               self.failing_urlopen(502, attempts)), \
             mock.patch.object(hevy.time, "sleep"):
            with self.assertRaises(hevy.HevyError):
                real_request("GET", "/v1/workouts", retries=3)
        self.assertEqual(len(attempts), 4, "a read retries to the limit")

    def test_a_lost_connection_warns_on_a_write_and_retries_a_read(self):
        """urlopen wraps only connect errors in URLError. A timeout or a cut body
        raises as itself, and a write may have landed by then."""
        real_request = self.saved["request"]
        os.environ["HEVY_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)
        for failure in (TimeoutError("timed out"), ConnectionResetError("reset by peer"),
                        http.client.RemoteDisconnected("closed without response"),
                        http.client.IncompleteRead(b"{"),
                        urllib.error.URLError("no route to host")):
            for method, expected in (("POST", 1), ("PUT", 1), ("DELETE", 1), ("GET", 4)):
                with self.subTest(failure=type(failure).__name__, method=method), \
                     mock.patch.object(hevy.OPENER, "open", side_effect=failure) as sent, \
                     mock.patch.object(hevy.time, "sleep"):
                    with self.assertRaises(hevy.HevyError) as failed:
                        real_request(method, "/v1/workouts", retries=3)
                    self.assertEqual(sent.call_count, expected)
                    self.assertEqual("may still have been applied" in str(failed.exception),
                                     method != "GET")

    def test_a_write_still_warns_when_its_error_body_never_arrives(self):
        class CutShort(io.BytesIO):
            def read(self, *args): raise http.client.IncompleteRead(b"")

        os.environ["HEVY_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)
        error = urllib.error.HTTPError("https://x.example", 502, "error", None, CutShort())
        with mock.patch.object(hevy.OPENER, "open", side_effect=error):
            with self.assertRaises(hevy.HevyError) as failed:
                self.saved["request"]("POST", "/v1/workouts", body={})
        self.assertEqual(failed.exception.status, 502)
        self.assertIn("may still have been applied", str(failed.exception))

    def test_request_retries_a_write_on_429(self):
        """A 429 was refused before processing, so re-sending cannot duplicate."""
        real_request = self.saved["request"]
        os.environ["HEVY_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "HEVY_API_KEY", None)

        attempts: list = []
        with mock.patch.object(hevy.OPENER, "open",
                               self.failing_urlopen(429, attempts)), \
             mock.patch.object(hevy.time, "sleep"):
            with self.assertRaises(hevy.HevyError) as failed:
                real_request("POST", "/v1/workouts", body={}, retries=2)
        self.assertEqual(len(attempts), 3)
        self.assertIn("Wait for the window to pass", str(failed.exception))
        self.assertNotIn("may still have been applied", str(failed.exception))

    # ------------------------------------------------------------- pagination

    def test_paginate_walks_every_page_and_caps_page_size(self):
        self.api.pages["/v1/workouts"] = {
            1: {"page": 1, "page_count": 3, "workouts": [{"id": "a"}]},
            2: {"page": 2, "page_count": 3, "workouts": [{"id": "b"}]},
            3: {"page": 3, "page_count": 3, "workouts": [{"id": "c"}]},
        }
        items = hevy.paginate("/v1/workouts", "workouts", page_size=999)
        self.assertEqual([i["id"] for i in items], ["a", "b", "c"])
        sizes = {p["pageSize"] for p in self.api.calls_to("/v1/workouts")}
        self.assertEqual(sizes, {10}, "the per-route cap bounds pageSize")

    # ---------------------------------------------------------------- summary

    def test_training_summary_math_and_early_stop(self):
        self.write_catalogue([{"id": "T1", "primary_muscle_group": "chest"}])
        in_window = {
            "id": "w1", "title": "Push", "start_time": offset_ts(1),
            "end_time": (hevy.parse_timestamp(offset_ts(1))
                         + dt.timedelta(hours=1)).isoformat(),
            "exercises": [{
                "title": "Bench Press (Barbell)", "exercise_template_id": "T1",
                "sets": [
                    {"type": "warmup", "weight_kg": 60, "reps": 8},
                    {"type": "normal", "weight_kg": 100, "reps": 10},
                ]}],
        }
        older = dict(in_window, id="w0", start_time=offset_ts(30),
                     end_time=offset_ts(30))
        # page_count says 5, but the page already reaches past the window, so
        # the walk must stop after one call.
        self.api.pages["/v1/workouts"] = {
            1: {"page": 1, "page_count": 5, "workouts": [in_window, older]}}
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 5, "body_measurements": [
                {"date": day(0), "weight_kg": 81.0},
                {"date": day(3), "weight_kg": 80.0},
                {"date": day(30), "weight_kg": 85.0},
            ]}}

        summary = hevy.training_summary(weeks=1)

        self.assertEqual(summary["workouts"], 1)
        self.assertEqual(summary["working_sets"], 1, "warmup sets are excluded")
        self.assertEqual(summary["reps"], 10)
        self.assertEqual(summary["volume_kg"], 1000)
        self.assertEqual(summary["volume_by_muscle_group"], {"chest": 1000})
        self.assertEqual(summary["hours_trained"], 1.0)
        self.assertEqual(summary["body_weight_kg"]["latest"], (day(0), 81.0))
        self.assertEqual(summary["body_weight_kg"]["change_kg"], 1.0)
        self.assertIsNone(summary["body_weight_kg"]["note"])
        self.assertEqual(len(self.api.calls_to("/v1/workouts")), 1)
        self.assertEqual(len(self.api.calls_to("/v1/body_measurements")), 1)

    def test_training_summary_does_not_count_assistance_as_load(self):
        """weight_kg on an assisted exercise is the help received."""
        self.write_catalogue([
            {"id": "T1", "primary_muscle_group": "chest", "type": "bodyweight_assisted"},
            {"id": "T2", "primary_muscle_group": "chest", "type": "bodyweight_weighted"}])
        sets = [{"type": "normal", "weight_kg": 30, "reps": 10}]
        self.api.pages["/v1/workouts"] = {1: {"page": 1, "page_count": 1, "workouts": [{
            "id": "w1", "start_time": offset_ts(1), "end_time": offset_ts(1),
            "exercises": [{"title": "Chest Dip (Assisted)", "exercise_template_id": "T1", "sets": sets},
                          {"title": "Chest Dip (Weighted)", "exercise_template_id": "T2", "sets": sets}]}]}}
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 1, "body_measurements": []}}

        summary = hevy.training_summary(weeks=1)

        self.assertEqual(summary["volume_kg"], 300, "only the weighted dip lifts its weight_kg")
        self.assertEqual((summary["working_sets"], summary["assisted_sets"], summary["reps"]), (2, 1, 20))
        assisted = summary["top_exercises"]["Chest Dip (Assisted)"]
        self.assertEqual(assisted, {"sets": 1, "volume_kg": 0, "best_weight_kg": None})
        self.assertEqual(hevy.to_pounds(summary)["assisted_sets"], 1)

    def test_training_summary_looks_up_an_exercise_the_catalogue_lacks(self):
        """One created after the catalogue was cached, assisted in this case."""
        self.write_catalogue([])
        self.api.pages["/v1/exercise_templates/NEW"] = {1: {
            "id": "NEW", "title": "Dip Machine", "type": "bodyweight_assisted",
            "primary_muscle_group": "chest"}}
        self.api.pages["/v1/workouts"] = {1: {"page": 1, "page_count": 1, "workouts": [{
            "id": "w1", "start_time": offset_ts(1), "end_time": offset_ts(1), "exercises": [{
                "title": "Dip Machine", "exercise_template_id": "NEW",
                "sets": [{"type": "normal", "weight_kg": 40, "reps": 10}]}]}]}}
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 1, "body_measurements": []}}
        summary = hevy.training_summary(weeks=1)
        self.assertEqual((summary["volume_kg"], summary["assisted_sets"]), (0, 1))
        self.assertEqual(list(summary["volume_by_muscle_group"]), ["chest"])

    def test_training_summary_groups_a_renamed_exercise_once(self):
        """A title is a display name. Two spellings of one template are one row."""
        self.write_catalogue([{"id": "T1", "primary_muscle_group": "legs",
                               "title": "Example Press (Dumbbell)"}])
        def workout(wid, title):
            return {"id": wid, "title": "Legs", "start_time": offset_ts(1),
                    "end_time": (hevy.parse_timestamp(offset_ts(1))
                                 + dt.timedelta(hours=1)).isoformat(),
                    "exercises": [{"title": title, "exercise_template_id": "T1",
                                   "sets": [{"type": "normal",
                                             "weight_kg": 30, "reps": 10}]}]}
        # The catalogue renamed T1, so the older workout kept the old title.
        self.api.pages["/v1/workouts"] = {1: {"page": 1, "page_count": 1, "workouts": [
            workout("w1", "Example Press (Dumbbell)"),
            workout("w0", "Example Press"),
        ]}}
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 1, "body_measurements": []}}

        top = hevy.training_summary(weeks=1)["top_exercises"]

        self.assertEqual(list(top), ["Example Press (Dumbbell)"],
                         "one template is one row, under its current title")
        self.assertEqual(top["Example Press (Dumbbell)"]["sets"], 2)
        self.assertEqual(top["Example Press (Dumbbell)"]["volume_kg"], 600)

    def test_to_pounds_converts_and_renames_every_kg_key(self):
        """A _kg key left in a pound report would be read as kilograms."""
        summary = {
            "workouts": 1, "volume_kg": 1000,
            "volume_by_muscle_group": {"chest": 1000},
            "top_exercises": {"Bench Press (Barbell)":
                              {"sets": 2, "volume_kg": 1000, "best_weight_kg": 100}},
            "body_weight_kg": {"first": (day(7), 80.0), "latest": (day(0), 81.0),
                               "change_kg": 1.0, "note": None},
        }

        out = hevy.to_pounds(summary)

        self.assertNotIn("volume_kg", out)
        self.assertNotIn("body_weight_kg", out)
        self.assertEqual(out["volume_lb"], 2205)          # 1000 / 0.45359237
        self.assertEqual(out["volume_by_muscle_group"], {"chest": 2205})
        exercise = out["top_exercises"]["Bench Press (Barbell)"]
        self.assertEqual(exercise, {"sets": 2, "volume_lb": 2205,
                                    "best_weight_lb": 220.5})
        self.assertEqual(out["body_weight_lb"]["latest"], (day(0), 178.6))
        self.assertEqual(out["body_weight_lb"]["change_lb"], 2.2)
        self.assertIsNone(out["body_weight_lb"]["note"])
        self.assertEqual(out["workouts"], 1, "non-weight fields pass through")

    def test_to_pounds_keeps_a_missing_weight_missing(self):
        out = hevy.to_pounds({
            "volume_kg": 0, "volume_by_muscle_group": {}, "top_exercises":
                {"Plank": {"sets": 1, "volume_kg": 0, "best_weight_kg": None}},
            "body_weight_kg": {"first": None, "latest": None,
                               "change_kg": None, "note": "x"}})

        self.assertIsNone(out["top_exercises"]["Plank"]["best_weight_lb"])
        self.assertIsNone(out["body_weight_lb"]["latest"])
        self.assertIsNone(out["body_weight_lb"]["change_lb"])

    def test_rank_exercises_keeps_a_shared_title_apart(self):
        """Two templates under one display name must not overwrite each other."""
        ranked = hevy.rank_exercises({
            "T1": {"title": "Bench Press", "sets": 3,
                   "volume_kg": 900.0, "best_weight_kg": 100},
            "T2": {"title": "Bench Press", "sets": 1,
                   "volume_kg": 100.0, "best_weight_kg": 50},
        })

        self.assertEqual(list(ranked), ["Bench Press", "Bench Press [T2]"])
        self.assertEqual(ranked["Bench Press"]["volume_kg"], 900)

    def test_training_summary_names_a_stale_weight(self):
        self.write_catalogue([])
        self.api.pages["/v1/workouts"] = {
            1: {"page": 1, "page_count": 1, "workouts": []}}
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 1, "body_measurements": [
                {"date": day(30), "weight_kg": 85.0}]}}

        weight = hevy.training_summary(weeks=1)["body_weight_kg"]

        self.assertEqual(weight["latest"], (day(30), 85.0))
        self.assertIsNone(weight["change_kg"])
        self.assertEqual(weight["note"], "latest reading predates the window")

    # ----------------------------------------------------------------- mirror

    def test_store_workout_replaces_rather_than_merges(self):
        workout = {
            "id": "w1", "title": "A", "start_time": offset_ts(1),
            "end_time": offset_ts(1),
            "exercises": [
                {"index": 0, "exercise_template_id": "T1",
                 "sets": [{"index": 0, "type": "normal"},
                          {"index": 1, "type": "normal"}]},
                {"index": 1, "exercise_template_id": "T2",
                 "sets": [{"index": 0, "type": "normal"}]},
            ],
        }
        db = hevy.open_db()
        hevy.store_workout(db, workout)
        shrunk = dict(workout, exercises=workout["exercises"][:1])
        shrunk["exercises"] = [dict(shrunk["exercises"][0],
                                    sets=[{"index": 0, "type": "normal"}])]
        hevy.store_workout(db, shrunk)
        exercises = db.execute("SELECT COUNT(*) AS n FROM exercises").fetchone()["n"]
        sets = db.execute("SELECT COUNT(*) AS n FROM sets").fetchone()["n"]
        db.close()
        self.assertEqual((exercises, sets), (1, 1),
                         "an edit that removes rows must remove them here too")

    def test_sync_upserts_deletes_and_advances_the_watermark(self):
        workout = {"id": "w1", "title": "A", "start_time": offset_ts(1),
                   "end_time": offset_ts(1), "exercises": []}
        self.api.pages["/v1/workouts/events"] = {
            1: {"page": 1, "page_count": 1, "events": [
                {"type": "updated", "workout": workout}]}}
        first = hevy.sync(["workouts"])
        self.assertEqual(first["workouts"], {"updated": 1, "deleted": 0})

        self.api.pages["/v1/workouts/events"] = {
            1: {"page": 1, "page_count": 1, "events": [
                {"type": "deleted", "id": "w1"}]}}
        second = hevy.sync(["workouts"])
        self.assertEqual(second["workouts"], {"updated": 0, "deleted": 1})

        events_calls = self.api.calls_to("/v1/workouts/events")
        self.assertEqual(events_calls[0]["since"], "1970-01-01T00:00:00Z")
        self.assertNotEqual(events_calls[1]["since"], "1970-01-01T00:00:00Z",
                            "the second sync must resume from the watermark")
        db = hevy.open_db(read_only=True)
        rows = db.execute("SELECT COUNT(*) AS n FROM workouts").fetchone()["n"]
        db.close()
        self.assertEqual(rows, 0)

    def test_sync_survives_an_empty_events_feed(self):
        """A caught-up feed has no events key, only an empty workouts array."""
        self.api.pages["/v1/workouts/events"] = {
            1: {"page": 1, "page_count": 1, "workouts": []}}
        counts = hevy.sync(["workouts"])
        self.assertEqual(counts["workouts"], {"updated": 0, "deleted": 0})

    def test_run_query_accepts_reads_only(self):
        with self.assertRaises(SystemExit):
            hevy.run_query("DELETE FROM workouts")
        with self.assertRaises(SystemExit) as refused:
            hevy.run_query("SELECT 1")   # nothing synced yet
        self.assertIn("sync", str(refused.exception))
        hevy.open_db().close()           # creates the schema
        rows = hevy.run_query("SELECT 1 AS one")
        self.assertEqual(rows, [{"one": 1}])

    def test_run_query_names_the_readonly_wall(self):
        """A write dressed as a WITH slips the regex and must still fail clearly."""
        hevy.open_db().close()
        with self.assertRaises(SystemExit) as refused:
            hevy.run_query("WITH x AS (SELECT 1) DELETE FROM workouts")
        self.assertIn("writes go to the API", str(refused.exception))

    def test_sql_syncs_before_querying_unless_told_not_to(self):
        hevy.write_config({"cache": {"datasets": ["workouts"]}})
        self.api.pages["/v1/workouts/events"] = {
            1: {"page": 1, "page_count": 1, "workouts": []}}
        parser = hevy.build_parser()
        rows = hevy.run(parser.parse_args(["sql", "SELECT COUNT(*) AS n FROM workouts"]))
        self.assertEqual(rows, [{"n": 0}])
        self.assertEqual(len(self.api.calls_to("/v1/workouts/events")), 1)

        self.api.calls.clear()
        hevy.run(parser.parse_args(["sql", "SELECT 1 AS one", "--no-sync"]))
        self.assertEqual(self.api.calls, [], "--no-sync must not touch the API")

    def test_cache_lifecycle(self):
        parser = hevy.build_parser()
        enabled = hevy.run(parser.parse_args(["cache", "enable", "--workouts"]))
        self.assertEqual(enabled["enabled"], ["workouts"])
        self.assertEqual(hevy.enabled_datasets(), ["workouts"])

        hevy.open_db().close()
        status = hevy.run(parser.parse_args(["cache", "status"]))
        self.assertTrue(status["exists"])
        self.assertEqual(status["workouts_rows"], 0)

        cleared = hevy.run(parser.parse_args(["cache", "clear"]))
        self.assertIn(str(hevy.DB_FILE), cleared["removed"])
        self.assertFalse(hevy.DB_FILE.is_file())
        self.assertEqual(hevy.enabled_datasets(), [])

    def test_enabling_a_second_dataset_keeps_the_first(self):
        parser = hevy.build_parser()
        hevy.run(parser.parse_args(["cache", "enable", "--workouts"]))
        both = hevy.run(parser.parse_args(["cache", "enable", "--measurements"]))
        self.assertEqual(both["enabled"], ["workouts", "measurements"])
        self.assertEqual(hevy.enabled_datasets(), ["workouts", "measurements"])

    def test_a_dataset_that_is_off_leaves_no_rows_behind(self):
        """'sql' would answer from them under a fresh sync stamp."""
        workout = {"id": "w1", "title": "A", "start_time": offset_ts(1), "end_time": offset_ts(1),
                   "exercises": [{"index": 0, "sets": [{"index": 0, "type": "normal"}]}]}
        self.api.pages["/v1/workouts/events"] = {1: {"page": 1, "page_count": 1, "events": [
            {"type": "updated", "workout": workout}]}}
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 1, "body_measurements": [{"date": day(0), "weight_kg": 80}]}}
        hevy.sync(["workouts"])
        os.environ["HEVY_QUIET"] = "0"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            hevy.sync(["measurements"])
        os.environ["HEVY_QUIET"] = "1"
        self.assertIn("removed 1 stored workouts", err.getvalue(), "a deletion is announced")
        for table, rows in (("workouts", 0), ("exercises", 0), ("sets", 0), ("measurements", 1)):
            self.assertEqual(hevy.run_query(f"SELECT COUNT(*) AS n FROM {table}"), [{"n": rows}])

        hevy.sync(["workouts", "measurements"])
        self.assertEqual(self.api.calls_to("/v1/workouts/events")[-1]["since"],
                         "1970-01-01T00:00:00Z", "turned back on, it backfills from the start")

    def test_a_sync_holds_no_write_lock_while_it_fetches(self):
        """Two agents can sync at once, and SQLite waits only five seconds."""
        self.api.pages["/v1/body_measurements"] = {
            1: {"page": 1, "page_count": 1, "body_measurements": []}}
        hevy.open_db().close()

        def fetch_while_another_writes(*args, **kwargs):
            other = sqlite3.connect(hevy.DB_FILE, timeout=0)
            other.execute("INSERT OR REPLACE INTO meta VALUES ('other', 'x')")
            other.commit()
            other.close()
            return self.api.request(*args, **kwargs)

        hevy.request = fetch_while_another_writes
        self.assertEqual(hevy.sync(["measurements"])["measurements"], {"replaced": 0})

    # ------------------------------------------------------------ the process

    def run_client(self, code: str, **options) -> subprocess.CompletedProcess:
        """The real entry point, with request() replaced by the given code."""
        script = pathlib.Path(self.tmp.name) / "run.py"
        script.write_text(
            "import runpy, sys\nsys.dont_write_bytecode = True\n"
            f"module = runpy.run_path({str(CLIENT)!r})\nmain = module['main']\n"
            f"scope = main.__globals__\n{code}\nsys.exit(main())\n", encoding="utf-8")
        return subprocess.run([sys.executable, str(script), "user"], capture_output=True,
                              timeout=30, **options)

    def test_output_is_utf_8_whatever_the_locale_says(self):
        """A write that landed must not end in an encoding traceback."""
        done = self.run_client("scope['request'] = lambda *a, **k: {'title': 'Legs \\U0001F525 \\ud83d'}",
                               env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout.decode("utf-8")), {"title": "Legs \U0001F525 \ud83d"})

    def test_a_reader_that_stops_early_is_no_error(self):
        code = ("import os\nread, write = os.pipe()\nos.close(read)\nos.dup2(write, 1)\n"
                "scope['request'] = lambda *a, **k: ['x' * 100] * 5000")
        done = self.run_client(code)
        self.assertEqual((done.returncode, done.stderr), (0, b""))

    def test_a_server_that_hangs_up_during_an_upload_still_gets_a_warning(self):
        """With SIGPIPE at its default the process died here without a word."""
        done = self.run_client(
            "import socket, struct, threading\n"
            "server = socket.create_server(('127.0.0.1', 0))\n"
            "def hang_up():\n"
            "    peer, _ = server.accept()\n"
            "    peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))\n"
            "    peer.recv(100)\n"
            "    peer.close()\n"
            "threading.Thread(target=hang_up, daemon=True).start()\n"
            "scope['BASE_URL'] = f'http://127.0.0.1:{server.getsockname()[1]}'\n"
            "real = scope['request']\n"
            "scope['request'] = lambda *a, **k: real('POST', '/v1/workouts/W1/images',"
            " upload=(b'x' * 20_000_000, 'image/png'))",
            env={**os.environ, "HEVY_API_KEY": "test-key"})
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(b"may still have been applied", done.stderr)

    # -------------------------------------------------------------- catalogue

    def test_exercise_catalogue_is_fetched_once_then_cached(self):
        self.api.pages["/v1/exercise_templates"] = {
            1: {"page": 1, "page_count": 1, "exercise_templates": [
                {"id": "T1", "title": "Bench Press (Barbell)"}]}}
        first = hevy.exercise_catalogue()
        again = hevy.exercise_catalogue()
        self.assertEqual(first, again)
        self.assertEqual(len(self.api.calls_to("/v1/exercise_templates")), 1,
                         "the second read must come from the cache file")


if __name__ == "__main__":
    unittest.main()
