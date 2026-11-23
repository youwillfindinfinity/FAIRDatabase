# Pipeline demo plugin

A guided 15–30 minute demo of the whole pipeline: **GDPR · FAIR · Standardisation · Federated
learning**. A researcher picks a story (each with a synthetic dataset), works through missions on
the real platform pages, and sees what happens behind every step. Every mission uses real features
that keep working after the demo.

## What it does

- **Stories** (`stories/*.yaml`): acts and missions. Acts unlock in story order; side missions are
  optional and earn badges. A mission completes when a feature emits the trace event named in its
  `complete_when`.
- **Board** (`/demo/board`): progress, badges, minutes left, a filter per pillar.
- **Briefing bar and drawer**: on every platform page during a demo session, the current mission
  and hints, and a "behind the scenes" log of what the platform just did.
- **Guests** (hosted mode): a one-click temporary account, deleted with everything it created
  after `FAIRDB_GUEST_TTL_HOURS`. Created by the core (`src/auth/guest.py`), because the plugin
  may not hold the Supabase service key.

## Layout

```
plugin.py                  manifest
routes.py                  blueprint: start page, sessions, board, state and events APIs
mode.py                    hosted / local mode, guest-accounts flag
catalogue.py               the trace events the stories listen for
story.py                   story dataclasses, YAML loading and validation, completion matching
progress.py                board state: unlocked acts, current mission, minutes left
recorder.py                demo sessions, event buffer, mission completion, purge hook
stories/pfas.yaml          the PFAS story
sql/001_schema.sql         _fd.pipeline_demo_sessions, _progress, _events
templates/pipeline_demo/   start.html, board.html, _overlay.html, _pillars.html
requirements.txt           PyYAML
tests/                     pytest, runs in the main suite
```

## Python dependencies

`requirements.txt` lists PyYAML (story files are YAML). `plugin.py` declares
`required_packages=["yaml"]`: if the package is missing, the plugin is skipped with a warning and
the app still starts.

## Navigation

One sidebar entry, "Pipeline demo: GDPR · FAIR · Standardisation · FL", linking to `/demo/`.
Sub-pages are reached from inside the plugin.

## Routes

| Route | Who | What |
|---|---|---|
| `GET /demo/` | anyone | start page; signed-in users are sent to `/demo/stories` |
| `GET /demo/stories` | signed in | the story list for signed-in users |
| `POST /demo/sessions` | signed in | start a story (`story` form field) |
| `POST /demo/sessions/end` | signed in | end the current story |
| `POST /demo/history/delete` | signed in | delete the user's demo sessions, events, progress |
| `GET /demo/board` | signed in | mission board (`?pillar=` filters) |
| `GET /demo/api/state` | signed in | progress and current mission (JSON) |
| `GET /demo/api/events?after=<id>` | signed in | events (JSON); `?latest=N` gives the newest N |

The POST routes need the CSRF token; the plugin's forms carry it.

## Schema & storage

| Table | Holds |
|---|---|
| `_fd.pipeline_demo_sessions` | one row per story run: owner, story, mode, start and end |
| `_fd.pipeline_demo_progress` | completed missions per session |
| `_fd.pipeline_demo_events` | the behind-the-scenes log per session |

Progress and events are deleted with their session. A guest's sessions are deleted when the guest
is purged.

## Events

Features report what they did with
`kernel.trace.emit(name, plain=..., technical={...}, pillar=...)`.
The events the stories listen for, and their fields, are listed in `catalogue.py`. Mark every
technical field that can hold data values in `data_fields`.

## RBAC

Every signed-in role, including `guest`, can take the demo. Users only see their own demo sessions
(no route takes a session id).

Guests are signed-in users without admin or curator rights: they can open pages that only require
a login (as a visualizer can), but cannot use routes limited to admins or curators, such as
uploading data or creating federated-learning tasks. `roles_required` in plugin.py documents the
audience; each route enforces its own roles. Before a public deployment, check which login-only
routes your installed plugins expose to guests (for example, PBK study runs on versions before
PR #28).

## GDPR notes

- Sessions, events and progress belong to their owner.
- "Delete my demo history" (`POST /demo/history/delete`) erases them.
- A guest's rows are removed by the guest purge hook.
- The behind-the-scenes log may contain values derived from the user's own data. It is shown only
  to its owner.

## Settings

Read through `kernel.env.get` and the app config. None of them is a core secret.

| Variable | Default | Meaning |
|---|---|---|
| `FAIRDB_DEMO_MODE` | `local` | `hosted` or `local`; unset means `local`, unknown means `hosted` |
| `FAIRDB_GUEST_ACCOUNTS` | `false` | allow one-click guest accounts |
| `FAIRDB_GUEST_TTL_HOURS` | `24` | how long a guest account lives |
| `FAIRDB_GUEST_MAX_ACTIVE` | `200` | most guest accounts that may exist at once |

- A malformed `FAIRDB_GUEST_TTL_HOURS` or `FAIRDB_GUEST_MAX_ACTIVE` falls back to its default.
- When `FAIRDB_GUEST_MAX_ACTIVE` active guests exist, the database is unavailable, or the guest
  account cannot be created, `/auth/guest` answers 503 "The demo is full or unavailable right now".
- Switch the plugin off with `FAIRDB_PLUGINS_DISABLED=pipeline_demo`.

## Hosted deployment notes

- Rate limits: the limiter keeps its counts in memory, per worker process. No shared storage is
  configurable yet. `/auth/guest` allows 5 new guest accounts per hour per IP per worker, so with
  N workers the effective limit is about 5×N.
- Behind a reverse proxy, set `TRUSTED_PROXY_COUNT` correctly. Too low: all visitors share the
  proxy's IP. Too high: clients can spoof `X-Forwarded-For`.
- Per-IP limits are weak against IPv6 address rotation. `FAIRDB_GUEST_MAX_ACTIVE` caps active
  guests globally. Someone can fill it on purpose, and the demo then answers "full" until guests
  expire.
- The guest purge uses a session-level Postgres advisory lock. The app must reach Postgres
  directly or through a session-mode pooler, not a transaction-mode pooler (for example port 6543).
- The purge thread starts on the app's first request and runs hourly. For an app that may sit
  idle, also run `flask purge-guests` from cron.

## Maintenance

Guest accounts need the app's database user to own `_fd.user_role`. Fresh installs get this from
the ownership handover in `scripts/bootstrap.sh`; on a database set up before that handover,
`guest_schema.sql` fails at boot with "must be owner of type _fd.user_role" and guest accounts stay
unavailable (local mode does not need them).

With guest accounts on, the app starts the purge on its first request and then runs it every hour
(see Hosted deployment notes). `flask purge-guests` purges now and exits with status 1 when it did
not run (no database, or another worker was purging), which is useful for cron.
