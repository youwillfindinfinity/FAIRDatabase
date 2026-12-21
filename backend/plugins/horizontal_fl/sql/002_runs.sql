-- Horizontal FL: one row per training run on datasets (Act 5). Idempotent; new table only, nothing existing is altered.
-- Counts, parameters and scores only: no data value, no weights (the weights stay in _fd.fl_rounds, as before).
-- The row rules are switched on and nothing is granted here (same stance as the GDPR tables): the app role bypasses them.

CREATE TABLE IF NOT EXISTS _fd.fl_task_runs (
    task_id             UUID PRIMARY KEY REFERENCES _fd.fl_tasks(id) ON DELETE CASCADE,
    owner_id            UUID NOT NULL,
    dataset_ids         INTEGER[] NOT NULL CHECK (cardinality(dataset_ids) BETWEEN 1 AND 10),  -- the version read per site
    contract            JSONB NOT NULL DEFAULT '{}'::jsonb,   -- also kept in fl_tasks.model_arch; the card reads this copy
    rounds              JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(rounds) = 'array'),
    results             JSONB,                                -- the three lines and the baselines, once finished
    stop_reason         TEXT CHECK (stop_reason IS NULL OR stop_reason IN ('budget', 'diverged', 'error', 'stale')),
    previous_task_id    UUID REFERENCES _fd.fl_tasks(id) ON DELETE SET NULL,
    announced_rounds    INTEGER NOT NULL DEFAULT 0,           -- rounds already announced as trace events by a poll request
    finish_announced    BOOLEAN NOT NULL DEFAULT FALSE,
    last_progress       TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fl_task_runs_owner_idx ON _fd.fl_task_runs (owner_id, created_at DESC);

ALTER TABLE _fd.fl_task_runs ENABLE ROW LEVEL SECURITY;
