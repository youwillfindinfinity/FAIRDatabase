-- Standardisation (backend/src/standardise/): which dataset is a derived version of which, the
-- column-to-concept mapping, and the report plus data dictionary of each standardised version.
-- New tables only; nothing existing is altered. Idempotent; applied at boot by app._apply_schema
-- after guest_schema.sql (it needs _fd.metadata_tables, created by the first upload or migrate_schema.sql).
--
-- Needs the app's database user to be able to REFERENCE _fd.metadata_tables. Fresh installs get that
-- from the ownership handover in scripts/bootstrap.sh; on a database set up before it the file fails at
-- boot ("permission denied for table metadata_tables") and the standardise pages show a plain
-- "not set up" message. Nothing else is affected. See docs for the manual apply as supabase_admin.

-- A derived dataset and the one it came from. The original is never changed; deleting it keeps the copy.
CREATE TABLE IF NOT EXISTS _fd.dataset_versions (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id        integer     NOT NULL UNIQUE
                      REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    source_dataset_id integer
                      REFERENCES _fd.metadata_tables(id) ON DELETE SET NULL,
    kind              text        NOT NULL CHECK (kind IN ('standardised', 'protected')),
    owner_id          uuid        NOT NULL,
    -- true when the source was hidden demo data at creation: hiding must not depend on the source still existing
    demo_hidden       boolean     NOT NULL DEFAULT false,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (dataset_id <> source_dataset_id)
);
CREATE INDEX IF NOT EXISTS dataset_versions_source_idx ON _fd.dataset_versions (source_dataset_id);
CREATE INDEX IF NOT EXISTS dataset_versions_owner_idx ON _fd.dataset_versions (owner_id);

-- The user's confirmed mapping for the columns of the ORIGINAL dataset (one row per mapped column).
CREATE TABLE IF NOT EXISTS _fd.std_mappings (
    dataset_id  integer     NOT NULL
                REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    column_name text        NOT NULL,
    concept_key text        NOT NULL,
    code        text,
    code_label  text,
    unit_ucum   text,
    source      text        NOT NULL CHECK (source IN ('dictionary', 'user', 'ols')),
    -- searched terms only: true when the code and label matched exactly in OLS4 when the mapping was saved
    verified    boolean     NOT NULL DEFAULT false,
    owner_id    uuid        NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_id, column_name)
);
CREATE INDEX IF NOT EXISTS std_mappings_owner_idx ON _fd.std_mappings (owner_id);

-- What was done, and the data dictionary (concept, identifier, unit, type per column), of a standardised version.
CREATE TABLE IF NOT EXISTS _fd.std_reports (
    version_dataset_id integer     PRIMARY KEY
                       REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    source_dataset_id  integer     NOT NULL,
    owner_id           uuid        NOT NULL,
    report             jsonb       NOT NULL,
    dictionary         jsonb       NOT NULL,
    created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS std_reports_owner_idx ON _fd.std_reports (owner_id);

-- Same stance as fd_lockdown.sql: row rules on, no grants to anon / authenticated. The app's role bypasses them.
ALTER TABLE _fd.dataset_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE _fd.std_mappings     ENABLE ROW LEVEL SECURITY;
ALTER TABLE _fd.std_reports      ENABLE ROW LEVEL SECURITY;
