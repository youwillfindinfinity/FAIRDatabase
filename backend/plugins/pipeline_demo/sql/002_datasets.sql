-- Pipeline demo: which datasets belong to a demo session (the demo-data marker). Idempotent.
-- table_name is the dataset's main name (without _p1); the chunk tables of a wide dataset share it.
-- One row per dataset (first chunk id); a site name is unique within a session.

CREATE TABLE IF NOT EXISTS _fd.pipeline_demo_datasets (
    session_id  bigint      NOT NULL
                REFERENCES _fd.pipeline_demo_sessions(id) ON DELETE CASCADE,
    dataset_id  integer     NOT NULL
                REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE,
    table_name  text        NOT NULL,
    site        text        NOT NULL,
    role        text        NOT NULL CHECK (role IN ('main', 'held_back', 'party', 'own')),
    owner_id    uuid        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, dataset_id),
    UNIQUE (session_id, site)
);
CREATE INDEX IF NOT EXISTS pipeline_demo_datasets_owner_idx
    ON _fd.pipeline_demo_datasets (owner_id);
CREATE INDEX IF NOT EXISTS pipeline_demo_datasets_table_idx
    ON _fd.pipeline_demo_datasets (table_name);
