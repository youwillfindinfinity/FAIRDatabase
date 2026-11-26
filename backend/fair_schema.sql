-- FAIR (backend/src/fair/): dataset metadata (DataCite properties), the local identifier, and the score history.
-- New tables only; nothing existing is altered. Idempotent; applied at boot by app._apply_schema after
-- standardise_schema.sql (it needs _fd.metadata_tables). Every table is owned by one user (owner_id) and every
-- row goes with its dataset: deleting a dataset's catalogue rows deletes its FAIR rows (ON DELETE CASCADE).
--
-- Needs the app's database user to be able to REFERENCE _fd.metadata_tables, like standardise_schema.sql; on a
-- database set up before the ownership handover apply it by hand as supabase_admin and grant the app role its rights.

CREATE TABLE IF NOT EXISTS _fd.fair_metadata (
    dataset_id         integer     PRIMARY KEY
                       REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    owner_id           uuid        NOT NULL,
    title              text        NOT NULL DEFAULT '' CHECK (char_length(title) <= 300),
    publisher          text        NOT NULL DEFAULT '' CHECK (char_length(publisher) <= 200),
    publication_year   integer     CHECK (publication_year BETWEEN 1900 AND 2200),
    description        text        NOT NULL DEFAULT '' CHECK (char_length(description) <= 4000),
    language           text        NOT NULL DEFAULT '' CHECK (char_length(language) <= 35),
    creators           jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(creators) = 'array'),
    subjects           jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(subjects) = 'array'),
    related            jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(related) = 'array'),
    funding            jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(funding) = 'array'),
    provenance         text        NOT NULL DEFAULT '' CHECK (char_length(provenance) <= 3000),
    community_standard text        NOT NULL DEFAULT '' CHECK (char_length(community_standard) <= 300),
    access             text        NOT NULL DEFAULT '' CHECK (access IN ('', 'open', 'on_request')),
    licence            text        NOT NULL DEFAULT '' CHECK (char_length(licence) <= 40),
    access_conditions  text        NOT NULL DEFAULT '' CHECK (char_length(access_conditions) <= 2000),
    access_contact     text        NOT NULL DEFAULT '' CHECK (char_length(access_contact) <= 200),
    updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fair_metadata_owner_idx ON _fd.fair_metadata (owner_id);

-- A persistent identifier that is local to this instance (not a DOI).
CREATE TABLE IF NOT EXISTS _fd.fair_identifiers (
    dataset_id  integer     PRIMARY KEY
                REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    owner_id    uuid        NOT NULL,
    identifier  text        NOT NULL UNIQUE CHECK (identifier ~ '^fairdb:[A-Z2-7]{20}$'),
    minted_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fair_identifiers_owner_idx ON _fd.fair_identifiers (owner_id);

-- One row per recorded self-assessment; details holds the 15 checks as they were then.
CREATE TABLE IF NOT EXISTS _fd.fair_scores (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id  integer     NOT NULL
                REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    owner_id    uuid        NOT NULL,
    score       smallint    NOT NULL CHECK (score BETWEEN 0 AND 100),
    details     jsonb       NOT NULL CHECK (jsonb_typeof(details) = 'array'),
    assessed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fair_scores_dataset_idx ON _fd.fair_scores (dataset_id, id);
CREATE INDEX IF NOT EXISTS fair_scores_owner_idx ON _fd.fair_scores (owner_id);

-- Same stance as fd_lockdown.sql: row rules on, no grants to anon / authenticated. The app's role bypasses them.
ALTER TABLE _fd.fair_metadata    ENABLE ROW LEVEL SECURITY;
ALTER TABLE _fd.fair_identifiers ENABLE ROW LEVEL SECURITY;
ALTER TABLE _fd.fair_scores      ENABLE ROW LEVEL SECURITY;
