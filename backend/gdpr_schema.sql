-- GDPR (backend/src/privacy/): re-identification assessments, protected dataset versions and noise releases.
-- New tables only; nothing existing is altered. Idempotent; applied at boot by app._apply_schema after
-- fair_schema.sql (it needs _fd.metadata_tables). Every table names its owner and every row references its dataset with
-- ON DELETE CASCADE, so deleting a dataset deletes what was recorded about it. Nothing here stores a data value: only
-- counts, parameters and column names.
--
-- Needs the app's database user to be able to REFERENCE _fd.metadata_tables, like standardise_schema.sql; on a database
-- set up before the ownership handover apply it by hand as supabase_admin and grant the app role its rights.

CREATE TABLE IF NOT EXISTS _fd.gdpr_assessments (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id        integer     NOT NULL
                      REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    owner_id          uuid        NOT NULL,
    qi_columns        jsonb       NOT NULL CHECK (jsonb_typeof(qi_columns) = 'array'),
    sensitive_columns jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(sensitive_columns) = 'array'),
    rows_total        integer     NOT NULL CHECK (rows_total >= 0),
    classes           integer     NOT NULL CHECK (classes >= 0),
    k                 integer     NOT NULL CHECK (k >= 0),
    unique_rows       integer     NOT NULL CHECK (unique_rows >= 0),
    at_risk           integer     NOT NULL CHECK (at_risk >= 0),
    k_target          smallint    NOT NULL CHECK (k_target BETWEEN 2 AND 50),
    p29               real        CHECK (p29 IS NULL OR (p29 >= 0 AND p29 <= 1)),
    histogram         jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(histogram) = 'array'),
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gdpr_assessments_dataset_idx ON _fd.gdpr_assessments (dataset_id, id);
CREATE INDEX IF NOT EXISTS gdpr_assessments_owner_idx ON _fd.gdpr_assessments (owner_id);

-- What was done to make a protected dataset version (the version itself is a row of _fd.dataset_versions, kind 'protected').
CREATE TABLE IF NOT EXISTS _fd.gdpr_protections (
    protected_dataset_id integer     PRIMARY KEY
                         REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    source_dataset_id    integer
                         REFERENCES _fd.metadata_tables(id) ON DELETE SET NULL,
    owner_id             uuid        NOT NULL,
    plan                 jsonb       NOT NULL CHECK (jsonb_typeof(plan) = 'array'),
    dropped_columns      jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(dropped_columns) = 'array'),
    -- names of the columns the P(29) score was taken over (part of what makes two protections "the same")
    sensitive_columns    jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(sensitive_columns) = 'array'),
    k_target             smallint    NOT NULL CHECK (k_target BETWEEN 2 AND 50),
    k_achieved           integer     NOT NULL CHECK (k_achieved >= 0),
    rows_in              integer     NOT NULL CHECK (rows_in >= 0),
    rows_suppressed      integer     NOT NULL CHECK (rows_suppressed >= 0),
    classes              integer     NOT NULL CHECK (classes >= 0),
    p29_before           real        CHECK (p29_before IS NULL OR (p29_before >= 0 AND p29_before <= 1)),
    p29_after            real        CHECK (p29_after IS NULL OR (p29_after >= 0 AND p29_after <= 1)),
    created_at           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gdpr_protections_owner_idx ON _fd.gdpr_protections (owner_id);
CREATE INDEX IF NOT EXISTS gdpr_protections_source_idx ON _fd.gdpr_protections (source_dataset_id);

-- One row per noisy release (differential privacy page); charged = the epsilon was taken from the dataset's FL budget.
CREATE TABLE IF NOT EXISTS _fd.gdpr_noise_runs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id    integer     NOT NULL
                  REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    owner_id      uuid        NOT NULL,
    epsilon       real        NOT NULL CHECK (epsilon > 0 AND epsilon <= 10),
    columns_count smallint    NOT NULL CHECK (columns_count BETWEEN 1 AND 12),
    charged       boolean     NOT NULL DEFAULT false,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gdpr_noise_runs_dataset_idx ON _fd.gdpr_noise_runs (dataset_id, id);
CREATE INDEX IF NOT EXISTS gdpr_noise_runs_owner_idx ON _fd.gdpr_noise_runs (owner_id);

-- Same stance as fd_lockdown.sql: row rules on, no grants to anon / authenticated. The app's role bypasses them.
ALTER TABLE _fd.gdpr_assessments ENABLE ROW LEVEL SECURITY;
ALTER TABLE _fd.gdpr_protections ENABLE ROW LEVEL SECURITY;
ALTER TABLE _fd.gdpr_noise_runs  ENABLE ROW LEVEL SECURITY;
