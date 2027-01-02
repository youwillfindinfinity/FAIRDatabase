# Pipeline demo plugin

A guided 15–30 minute demo of the whole pipeline: **GDPR · FAIR · Standardisation · Federated
learning**. A researcher picks a story (each with a synthetic dataset), works through missions on
the real platform pages, and sees what happens behind every step. Every mission uses real features
that keep working after the demo.

## What it does

- **Stories** (`stories/*.yaml`): acts and missions. Acts unlock in story order; side missions are
  optional and earn badges. A mission completes when a feature emits the trace event named in its
  `complete_when`.
- **Tracks**: a world file (`stories/pfas.yaml`) lists `tracks`; each track
  (`stories/pfas/<track>.yaml`) holds one act and is a story of its own (`pfas-<track>`). The world
  loads as the run-through, all acts in track order. Every mission is written once, in its track.
- **Prepared start**: a track says where it `starts_from` (`none`, `loaded`, `standardised`).
  Starting it loads the data, and standardises it with the default choices
  (`kernel.standardise.standardise_defaults`: suggested terms, the unit in the column name, problem
  values set to missing). Events of this work carry `prepared: true` and complete no mission. A user
  with such datasets from an earlier session can continue with them (linked, not copied).
  The federated track is not continued when a dataset has less privacy budget left than one default
  run needs. A user keeps at most four copies of each site's sample data; at that
  number "Add another site" links the newest copy that still has budget. Continuing the federated
  track takes, per site, the newest dataset that still has budget.
- **Board** (`/demo/board`): progress, badges, minutes left, a filter per pillar.
- **Briefing bar and drawer**: on every platform page during a demo session, the current mission
  and hints, and a "behind the scenes" log of what the platform just did.
- **Guest accounts** (hosted mode): a one-click temporary tester account, deleted with everything
  it created after `FAIRDB_GUEST_TTL_HOURS`. Created by the core (`src/auth/guest.py`), because
  the plugin may not hold the Supabase service key.

## Layout

```
plugin.py                  manifest
routes.py                  blueprint: start page, sessions, board, state and events APIs
mode.py                    hosted / local mode, guest-accounts flag
catalogue.py               the trace events the stories listen for
prepare.py                 the prepared start of a track
story.py                   story dataclasses, YAML loading and validation, completion matching
progress.py                board state: unlocked acts, current mission, minutes left
recorder.py                demo sessions, event buffer, mission completion, purge hook
stories/pfas.yaml          the PFAS world: premise, dataset, track order
stories/pfas/*.yaml        one act per track
sql/001_schema.sql         _fd.pipeline_demo_sessions, _progress, _events
templates/pipeline_demo/   start.html, board.html, _overlay.html, _pillars.html
requirements.txt           PyYAML
tests/                     pytest, runs in the main suite
```

## Usage recording for a study (off by default)

Set `FAIRDB_STUDY_VERSION` to switch it on with download only (a researcher's own computer), and `FAIRDB_STUDY_DIR` to let
participants share the file with this server (in Docker, also mount that folder, or the files are lost with the
container). On
`/demo/study` a participant reads what is recorded, agrees, and starts. The recording stays in their own browser
(`localStorage`) until they stop, look at the whole file, and choose to share, download or delete it. Only sharing sends
anything: the server checks every cell against fixed lists (`study.py`) and writes `usage_<code>.csv`. Each
person gets a random key, the recording's code plus `-1`, `-2`, …, to write on their questionnaire. It links the two and
lets them ask for deletion. No list connects keys to names, but linked data is coded (pseudonymous), not anonymous.

| Recorded | Never recorded |
|---|---|
| page (route without ids), clicks on our own labelled controls, kind of field changed, hint number, messages and errors (no text), missions finished, seconds since the start | typed text, chosen values, data, column names, dataset ids, account, network address, clock time, mouse position |

The columns are `second,page,action,item,mission,value`. `flask demo-study-collect --out <folder>` merges the shared
files into `events.csv`, `missions.csv` (visible time, clicks, hints, messages, errors, completed) and `recordings.csv`,
with the codes replaced by R001, R002, … in random order, and `keys.csv`, which links them to the questionnaires: keep it
apart and destroy it after linking. Files without permission to publish are left out unless
`--internal` is given. Run it with the same version of the demo that recorded the files. Visible time is time with the
page in view, not attention. `mission` is the current main mission; work on a side mission counts there too.

`flask demo-study-link --questionnaires answers.csv --collected <folder> --out <folder2>` links questionnaires to
recordings by key (`study_link.py`). Get the empty questionnaire file with `--template answers.csv`. It writes:

| File | Holds |
|---|---|
| `linked.csv` | one line per linked person: SUS and UEQ-S scores, ratings, and the totals of their recording |
| `questionnaires.csv` | every usable form, linked or not: use this for the main results |
| `open_answers.csv` | the open answers, and whether they may be quoted |
| `problems.csv` | the row numbers of keys that do not fit, with the reason; check them against the original form |

A key is linked only when it fits exactly; a key used twice links nobody. Both the form and the recording need permission
to publish, unless both commands get `--internal`. Clicks are one person's own only where `people` is 1.

**People may bring their own data.** The recording must never contain any of it. Labels are accepted only when they stand
in our own templates, and a test fails when a template builds a `data-guide` or `pd-`/`ft-` label from data.

A web server in front may still log that `/demo/study/share` was called, with an address and a time: switch that off.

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
| `GET /demo/stories` | signed in | the track menu for signed-in users |
| `POST /demo/sessions` | signed in | start a story or track (`story`; `data=keep` continues with earlier datasets) |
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

## Act 2: standardisation

The pages are core, not part of the plugin: `/standardise/` (`backend/src/standardise/`). The board
links each loaded dataset to `/standardise/<id>/map` and, once a standardised copy exists, to its
result page. The three Act 2 missions complete on `standardise.mapping_saved`,
`standardise.units_harmonised` and `standardise.value_issues_resolved` (fields in `catalogue.py`).
The standardised copy is a new dataset linked to the original in `_fd.dataset_versions` (core SQL
`backend/standardise_schema.sql`). `loading.py` treats such a copy as demo data: hidden from other
users and dropped with the demo data. The board and the pages keep working, with a plain message,
when those core tables are missing (an older database).

## Act 3: FAIR

The pages are core, not part of the plugin: `/fair/` (`backend/src/fair/`). The board links each loaded
dataset to `/fair/<id>/describe`, points the Show me arrow at the first dataset that has a standardised copy
(its data dictionary feeds I2, R1.2 and R1.3), and shows the last recorded score. The three Act 3 missions
complete on `fair.metadata_saved`, `fair.score_computed` and `fair.identifier_minted` (fields in `catalogue.py`).
The score is a self-assessment: 15 automatic checks, one per FAIR sub-principle, and a local identifier can
never earn full credit for F1, and A1 earns full credit only when `FAIRDB_PUBLIC_URL` is set to a non-local
address. `fair-80` needs the identifier, so it is reached together with `licence-id`; free-text answers must be
real sentences (distinct-word minimums) to count.
FAIR rows live in `_fd.fair_metadata`, `_fd.fair_identifiers` and `_fd.fair_scores` (core SQL
`backend/fair_schema.sql`) and go with their dataset. "Delete my demo history" reads the demo dataset ids first
and stops, rolling back, if FAIR rows of those datasets are still there afterwards.
The dataset search also matches FAIR titles, subjects and standard concepts, but only within the datasets the user may
already read under the existing access rules: admins read every dataset that is not hidden, everyone else reads
their own and the ones they were granted. Other users' demo data stays hidden.

## Act 4: GDPR (and the hashed-ID mission of Act 1)

The pages are core, not part of the plugin: `/gdpr/` (`backend/src/privacy/gdpr_routes.py`). The board links each
dataset to the risk page of its standardised copy (ISO dates, one unit) and to the noise page, points the Show me
arrow at the first dataset that has a standardised copy, and links the protected copy once it exists. The missions
complete on `gdpr.risk_assessed`, `gdpr.k_anonymity_reached` (the id is the new protected dataset, `k` the achieved
group size) and `gdpr.noise_applied`. A protected copy is a new dataset (`_fd.dataset_versions`, `kind='protected'`);
the standardised copy and the original are never changed and the patient keys are kept exactly. On the PFAS data, with
three quasi-identifiers, keeping every column costs about a sixth of the rows; the default plan (at most 10% removed)
gives up or coarsens one column. "Delete my demo history" also checks that no GDPR row is left and stops, rolling
back, if one is.

`hashed-ids` completes when the drawer is opened: the overlay asks `POST /demo/api/pseudonyms/viewed`, and the server
records one demo patient number before and after pseudonymisation (shown only in the drawer). Without
`FAIRDB_PSEUDONYM_KEY` the stored value is a plain SHA-256 and the event says so; create a key with
`bash scripts/make-pseudonym-key.sh` (it never prints the key). If you set the key by hand, use single quotes.

## RBAC

Every signed-in role, including `tester`, can take the demo. Users only see their own demo sessions
(no route takes a session id).

Guest accounts are temporary testers. Testers are refused every route that does not list
`tester`. A bare `login_required()` no longer lets them in. In this version that means testers
can only use the demo pages (every demo route lists `tester`); the dashboard and other plugins'
pages are closed to them. Guest accounts are always kept in hosted mode, whatever
`FAIRDB_DEMO_MODE` says. `roles_required` in plugin.py documents the
audience; each route enforces its own roles.

## Hosted deployment notes

- Set `FAIRDB_DEMO_MODE=hosted` whenever `FAIRDB_GUEST_ACCOUNTS=true`. Guests are kept in hosted
  mode anyway, but the start page then shows the right mode, and the app logs a warning once if
  the two settings disagree.
- "503 full" responses also count against the per-IP limit, so a workshop behind one network
  address gets about 5 new guests per hour per worker. A guest who returns keeps their account
  (a second click on the guest button does not create another).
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

The guest purge also removes the guest's demo audit rows (`pipeline_demo_*` resources in
`_fd.plugin_audit`). A user's own "Delete my demo history" keeps the audit rows of that erasure,
so the erasure itself stays accountable.
