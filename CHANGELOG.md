# Changelog

Versions follow the plugin manifest. Dates are ISO 8601.

## 0.3.0, 2026-12-25

### Added

- Pinned notes, the four operations Hevy added in December 2026:
  `pinned-notes`, `create-pinned-note`, `update-pinned-note` and
  `delete-pinned-note`, with a
  [reference file](skills/hevy-api/reference/pinned-notes.md). Coverage is 28 of
  28 operations.
- `workout ID --as-body` and `routine ID --as-body` print a body the update
  route accepts, notes included.
- Hevy's description of the personal webhook, and what its developer terms rule
  out for OAuth apps.
- The exercise types a template read returns, which the spec leaves out.

### Fixed

- **An edit could erase exercise notes.** Hevy now keeps them in `pinned_notes`,
  and an update sent without them removes them. The editing instructions cover
  it.
- **A timeout or a dropped connection on a write gave no warning** that the
  write may have landed. It does now, and reads are retried.
- **Assistance counted as lifted volume** in `summary`. Those sets are reported
  as `assisted_sets` instead.
- **An upload the server cut short ended the client without a word.** It now
  warns like any other interrupted write.
- **The key could leave the client.** A key pasted with a line break was printed
  in a traceback, and a redirect would have carried it to another host. Both are
  refused now.
- **The documented measurement update could overwrite an entry with an error
  message** when its read failed. It stops there now.
- Output is UTF-8 everywhere, so a write no longer ends in a traceback on a
  Windows redirect.
- Enabling a second dataset for the local mirror switched the first one off and
  left its old rows in place, where `sql` still answered from them. Datasets now
  add up, and a sync removes the rows of any that are off.
- `openapi.corrected.json` is valid OpenAPI. Twelve new corrections repair what
  made code generators reject Hevy's document.
- The app webhook retry rules, which Hevy changed.
- The install instructions, which never installed the Claude Code plugin.

### Changed

- The weekly check of Hevy's spec has its own workflow and opens an issue, so
  the badge reports this repository alone.
- CI lints the corrected spec and generates TypeScript types from it.

## 0.2.1, 2026-11-18

- All ten write routes exercised against a real account. Routine writes answer
  with an object, as the spec documents, where they sent an array in August.

## 0.2.0, 2026-11-18

- Image uploads to workouts and body measurements: 24 operations.
- Follows Hevy's documentation to `developers.hevy.com`, with OAuth, scopes, app
  webhooks and the published rate limits.
- A page past the last answers `200` with an empty array, where it was a `404`.
- Python 3.11 or newer. Versions 3.9 and 3.10 have reached end of life.

## 0.1.0, 2026-08-23

- First release: 22 operations, a corrected OpenAPI document, the client and
  the opt-in SQLite mirror.
