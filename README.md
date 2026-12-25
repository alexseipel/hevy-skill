# hevy-skill

[![checks](https://github.com/alexseipel/hevy-skill/actions/workflows/checks.yml/badge.svg)](https://github.com/alexseipel/hevy-skill/actions/workflows/checks.yml)

An agent skill for the [Hevy](https://hevy.com) training API: every endpoint of
`api.hevyapp.com/v1`, the object shapes behind them, and a dependency-free
client to call them with.

**Unofficial.** This is an independent project, not made, sponsored or endorsed
by Hevy.

All 28 operations are covered, and a CI check proves it. Where the live API
disagrees with Hevy's own spec,
[observed.md](skills/hevy-api/reference/observed.md) says how, and when it was
last checked.

## Install

**Claude Code**, as a plugin:

```bash
claude plugin marketplace add alexseipel/hevy-skill
claude plugin install hevy@hevy-skill
```

The `owner/repo` shorthand clones over SSH. Without a key loaded, set
`CLAUDE_CODE_PLUGIN_PREFER_HTTPS=1` or pass the full HTTPS URL.

**Codex, Gemini CLI and Cursor** all read `~/.agents/skills/`:

```bash
git clone https://github.com/alexseipel/hevy-skill.git
mkdir -p ~/.agents/skills
cp -R hevy-skill/skills/hevy-api ~/.agents/skills/
```

To update, run `git pull` in the clone and copy again. For Claude Code without
the plugin, copy to `~/.claude/skills/` instead.

The skill uses only fields the [Agent Skills](https://agentskills.io) standard
defines, so nothing here is tied to one vendor.

## Use it

Get a key at `https://developers.hevy.com/api-key`, which needs Hevy Pro:

```bash
export HEVY_API_KEY="..."
```

Then ask the agent in your own words: "sync my last month of Hevy workouts
into a CSV", "chart my bench press over the past year".

The client also runs on its own, with 32 commands: one per endpoint, plus
`summary`, `sync`, `sql` and `cache`. It needs Python 3.11 or newer and nothing
else. From a clone:

```bash
python3 skills/hevy-api/scripts/hevy.py templates --search "bench press"
python3 skills/hevy-api/scripts/hevy.py summary --weeks 4 --unit lb
python3 skills/hevy-api/scripts/hevy.py workouts --all | jq '.[].title'
```

**Write commands refuse to run without `--yes`**, because the API cannot
delete training data: a create is permanent and an update overwrites. A failed
write is re-sent on `429` only. After a `5xx`, a timeout or a dropped
connection, the error says the write may have landed.

## What this has that a Hevy client usually doesn't

| | |
| --- | --- |
| **A corrected OpenAPI document** | Hevy's own file is not valid OpenAPI, and code generators crash on it. CI lints [openapi.corrected.json](skills/hevy-api/openapi.corrected.json) and generates TypeScript types from it |
| **Safe edits** | An update replaces the whole workout, and one careless `PUT` erases exercise notes. `workout ID --as-body` turns a read into a body that keeps them, and warns about what no read returns |
| **Search** | The API has no search route. The catalogue is paged once, cached, then matched locally |
| **A training summary** | Volume, working sets and a muscle-group split. Warmup sets are excluded, and assistance on an assisted exercise never counts as load |
| **Claims that re-run** | `verify_live.py` checks the documented read behaviour against a real account, without writing to it |

A weekly job fetches Hevy's document, re-applies the 26 corrections in
[spec-patches.json](skills/hevy-api/spec-patches.json) and opens an issue when
something moved. By hand, that is:

```bash
python3 scripts/build_corrected_spec.py --fetch
```

**A patch that no longer matches stops the build.** Either Hevy fixed the bug
or Hevy changed something else, and both need a person.

### Optional: a local SQLite mirror

**Off by default, and the agent will not suggest it unprompted.** Nothing
reaches disk until you name the datasets you want stored:

```bash
python3 skills/hevy-api/scripts/hevy.py cache enable --workouts
python3 skills/hevy-api/scripts/hevy.py sql "
  SELECT substr(start_time,1,7) AS month,
         ROUND(MAX(weight_kg * (1 + reps/30.0)), 1) AS best_e1rm_kg
  FROM performed_sets
  WHERE exercise_template_id = '79D0BB3A'
    AND set_type != 'warmup' AND reps > 0
  GROUP BY month ORDER BY month DESC"
```

`79D0BB3A` is Bench Press (Barbell), from `templates --search`.

- `sql` syncs before it queries, and takes `SELECT` and `WITH` only.
- **Only workouts sync exactly**, through the events feed. `--measurements` and
  `--routines` are separate opt-ins and refresh in full.
- `cache status` reports what is stored and how fresh. `cache clear` deletes
  the mirror and the exercise catalogue.
- **The catalogue is cached without being asked**, because `--search` cannot
  work without it. It is a lookup table rather than training history.

Every cache read, write and deletion is announced on stderr, so `| jq` still
works. `HEVY_QUIET=1` silences these notices.

## What is in the repository

| Path | What it holds |
| ---- | ------------- |
| `skills/hevy-api/SKILL.md` | auth, the endpoint index, pagination, errors, the gotchas |
| `skills/hevy-api/reference/` | one file per resource, plus `auth.md`, `observed.md` and `recipes.md` |
| `skills/hevy-api/scripts/hevy.py` | the client, standard library only |
| `skills/hevy-api/scripts/verify_live.py` | re-checks the observed read behaviour against a real account |
| `skills/hevy-api/openapi.json` | the pinned upstream spec, kept unedited for comparison |
| `skills/hevy-api/openapi.corrected.json` | the same spec with the corrections applied |
| `skills/hevy-api/spec-patches.json` | each correction, with what it asserts and why |
| `tests/` | offline tests, run in CI without a key |
| `.agents/skills/` | the house style and skill conventions for working on this repository, not installed with the skill |

## What it does not cover

- **Deleting training data.** No route does it, confirmed by the server's own
  `Allow` headers. Only pinned notes can be deleted.
- **Running an OAuth app.** The flow, scopes and webhooks are documented from
  Hevy's guide, untested. The client speaks the personal key only.
- **Anything outside `/v1`.** No streaming, no bulk import.
- **The volume Hevy's app shows.** The app adds your bodyweight on pull-ups and
  dips. The API returns the logged weight alone.

The API changes without notice: four endpoints appeared in December 2026 under
an unchanged version. Pin what you depend on with tests.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) covers the checks and how a change gets
merged, [CHANGELOG.md](CHANGELOG.md) what each release changed. Report a
vulnerability as [SECURITY.md](SECURITY.md) describes, not in an issue.

## Licence

MIT, in [LICENSE](LICENSE), covering the skills, documentation, client and
checks alike.

**Two files are not mine to license.** `openapi.json` is Hevy's own document,
content unchanged, and `openapi.corrected.json` is generated from it. Copyright
belongs to Hevy, and the MIT grant reaches neither them nor the Hevy name.
[NOTICE](NOTICE) has the details.
