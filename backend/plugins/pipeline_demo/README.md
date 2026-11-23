# Pipeline demo plugin

A guided 15–30 minute demo of the whole pipeline: **GDPR · FAIR · Standardisation · Federated
learning**. A researcher picks a story (each with a synthetic dataset), works through missions on the
real platform pages, and sees what happens behind every step. Every mission uses real features that
keep working after the demo.

## What it does

- **Stories** (`stories/*.yaml`): acts and missions. Acts unlock in story order; side missions are
  optional and earn badges. A mission completes when a feature emits the trace event named in its
  `complete_when`.
- **Board** (`/demo/board`): progress, badges, minutes left, a filter per pillar.
- **Briefing bar and drawer**: on every platform page during a demo session, the current mission and
  hints, and a "behind the scenes" log of what the platform just did.
- **Guests** (hosted mode): a one-click temporary account, deleted with everything it created after
  `FAIRDB_GUEST_TTL_HOURS`. Created by the core (`src/auth/guest.py`), because the plugin may not hold the
  Supabase service key.

## Routes

| Route | Who | What |
|---|---|---|
| `GET /demo/` | anyone | start page: stories; "Try the demo" on the hosted demo |
| `POST /demo/sessions` | signed in | start a story (`story` form field) |
| `GET /demo/stories` | signed in | the start page for signed-in users (`/demo/` redirects here) |
| `POST /demo/sessions/end` | signed in | end the current story |
| `POST /demo/history/delete` | signed in | delete all of the user's demo sessions, events and progress |
| `GET /demo/board` | signed in | mission board (`?pillar=` filters) |
| `GET /demo/api/state` | signed in | progress and current mission (JSON) |
| `GET /demo/api/events?after=<id>` | signed in | behind-the-scenes events (JSON); `?latest=N` returns the newest N events instead |

## Schema & storage

| Table | Holds |
|---|---|
| `_fd.pipeline_demo_sessions` | one row per story run: owner, story, mode, start and end |
| `_fd.pipeline_demo_progress` | completed missions per session |
| `_fd.pipeline_demo_events` | the behind-the-scenes log per session |

Progress and events are deleted with their session. A guest's sessions are deleted when the guest is
purged.

## Events

Features report what they did with `kernel.trace.emit(name, plain=..., technical={...}, pillar=...)`.
The events the stories listen for, and their fields, are listed in `catalogue.py`. Mark every
technical field that can hold data values in `data_fields`.

## RBAC

Every signed-in role, including `guest`, can take the demo. Users only see their own sessions (admins
can open any). Guests only get access to the platform pages each later phase opens to them explicitly.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `FAIRDB_DEMO_MODE` | `local` | `hosted` or `local`; unset means `local`, an unknown value falls back to `hosted` |
| `FAIRDB_GUEST_ACCOUNTS` | `false` | allow one-click guest accounts |
| `FAIRDB_GUEST_TTL_HOURS` | `24` | how long a guest account lives |
| `FAIRDB_GUEST_MAX_ACTIVE` | `200` | most guest accounts that may exist at once |

Switch the plugin off with `FAIRDB_PLUGINS_DISABLED=pipeline_demo`.

## Hosted deployment notes

Rate limits use the app's limiter, whose storage is per process by default. With several workers the per-IP limit on `/auth/guest` multiplies, so configure a shared limiter storage for a public demo.

Behind a reverse proxy, set `TRUSTED_PROXY_COUNT` correctly. If it is too low, all visitors share the proxy's IP; if it is too high, clients can spoof `X-Forwarded-For`.

Per-IP limits are weak against IPv6 address rotation. `FAIRDB_GUEST_MAX_ACTIVE` caps active guests globally, which also means someone can fill it on purpose, and the demo then answers "full" until guests expire.

The guest purge uses a session-level Postgres advisory lock. The app must reach Postgres directly or through a session-mode pooler, not a transaction-mode pooler (for example port 6543).

The purge thread starts on the app's first request and runs hourly. For an app that may sit idle, also run `flask purge-guests` from cron.

## Maintenance

Guest accounts need the app's database user to own `_fd.user_role`. Fresh installs get this from the
ownership handover in `scripts/bootstrap.sh`; on a database set up before that handover,
`guest_schema.sql` fails at boot with "must be owner of type _fd.user_role" and guest accounts stay
unavailable (local mode does not need them).

`flask purge-guests` deletes expired guest accounts now. With guest accounts on, the app also does this
at start-up and every hour.
