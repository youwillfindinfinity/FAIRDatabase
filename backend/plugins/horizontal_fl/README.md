# Horizontal FL plugin

Differentially-private horizontal federated learning (DP-FedProx / FedAvg).
Migrated from `src/federated/` in Phase 5 of the plugin migration (see
`docs/PLUGIN_MIGRATION_PLAN.md`).

## What it does

- **Tasks** (`_fd.fl_tasks`) — a federated training job: algorithm, round
  count, DP parameters, model architecture.
- **Rounds** (`_fd.fl_rounds`, `_fd.fl_round_submissions`) — per-round client
  submissions, aggregated weights, ε spent.
- **Gradient submission** — clients POST AES-256-GCM-encrypted weight updates;
  the server decrypts in memory, clips to L2 norm, adds Gaussian DP noise, and
  aggregates. Raw gradients never touch disk.
- **Simulation** — runs all FL rounds in-process against a synthetic
  Dirichlet-partitioned dataset (`POST /fl/tasks/<id>/simulate`; a task that is running or finished is refused with 400).
- **Training on datasets** (`/fl/train`, `train_routes.py`, `training.py`, `dpsgd.py`, `runner.py`) — the owner's own
  standardised or protected datasets are the sites. A training contract (computed from the TRAINING rows only; 20% of every
  site's rows are held out first) says which standard concepts feed a linear model. Each hospital runs record-level DP-SGD
  (Poisson sampling, per-patient clipping, Gaussian noise added at the hospital, closed-form per-example gradients for the linear
  model), the server only averages. Epsilon is accounted per hospital with a Renyi accountant and converted from add/remove to
  replace-one by applying the definition twice, (eps, delta) -> (2 eps, (1 + e^eps) delta), with delta calibrated so the
  converted delta is 1e-5; each hospital's chain of budgets is charged its own per-round increment, all hospitals in one
  transaction per round. The clip, batch, learning rate and steps are fixed defaults, never tuned on a user's data. The epsilon
  covers a hospital's training rows and its SGD updates; the contract's shared statistics (means, standard deviations, counts)
  and the scores on the held-out rows are exact numbers outside it. A site with fewer than 100 training patients (after the 20%
  hold-out, rows with no target dropped) is shown as `too_small` in the contract and refused when a run starts.
- **Real submission path** (`/gradients`) — still adds its noise at the server: the server sees every client's un-noised clipped
  update, and the noise is accounted at sensitivity 2C (replace-one), so it is twice what the earlier accounting assumed. It
  charges the per-round increment (the earlier code charged the cumulative epsilon every round, about 6.9 times the epsilon of a
  10-round run) and refuses early when the chain cannot take it. Client-side DP-SGD for real clients is not built yet.
- **Export** — task config / round log as JSON or CSV; final weights can be
  exported into a PBPK parameter set.

Mounted at `url_prefix=/fl`. The dashboard UI is at `/fl/ui` (was
`/federated/ui` before the migration; core keeps a legacy redirect).

## Dependencies

- **torch** — OPTIONAL. Only `POST /fl/tasks/<id>/simulate` needs it; the
  import is lazy (`engine.py` is imported inside that handler). Task CRUD,
  gradient submission, and the UI all work without torch installed.

## Kernel surface used

- `kernel.crypto` — `decrypt_weights` (AES-256-GCM; resolves the app
  `SECRET_KEY` internally, so the plugin never handles the core secret).
- `kernel.privacy` — `compute_noise_multiplier`, `compute_epsilon_spent`,
  `clip_gradients`, `add_gaussian_noise_dp`.
- `kernel.dp_budget` — per-dataset DP epsilon-budget ledger. This is kernel,
  not plugin-owned: core routes also consume it and it writes a core table.

## Cross-plugin hand-off

`POST /fl/tasks/<id>/export-params` writes a PBPK parameter set by calling the
PBPK plugin's HTTP API (`POST /model/parameter-sets`), forwarding the caller's
session cookie — never by importing PBPK code (guide §3). The target is
`FAIRDB_INTERNAL_URL` (default `http://127.0.0.1:5000`), not the request's
`Host` header, so a client cannot redirect the forwarded cookies elsewhere.

## Schema

- `sql/001_schema.sql` — `_fd.fl_tasks`, `fl_rounds`, `fl_clients`,
  `fl_round_submissions`. Applied by the plugin loader. Idempotent.
- The DP budget table (`_fd.fl_epsilon_budget`) and `metadata_tables.fl_eligible`
  are kernel-owned (`kernel/sql/002_dp_budget.sql`), not here.

## RBAC

Per-task ownership: admins see/act on any task; everyone else only on tasks
they created (no cross-user grant table for FL). Task mutations require
`admin`/`curator`; reads and the UI are open to any authenticated user.

## Tests

`tests/` — crypto, engine, RDP accountant, route, and integration coverage.
Picked up by the project pytest. `conftest.py` imports the shared app/auth
fixtures from the project `tests/conftest.py`.

## FAIR / GDPR notes

- Raw gradients are decrypted in memory only, never persisted.
- `purge_round_weights` clears aggregated weights after export.
- DP epsilon budget is enforced per dataset via `kernel.dp_budget`.
- **Known gap vs guide §7:** mutations do not yet call `kernel.audit.record`.
