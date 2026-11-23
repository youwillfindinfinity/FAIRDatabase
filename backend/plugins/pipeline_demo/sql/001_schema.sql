-- Pipeline demo plugin. Idempotent; applied at boot by the plugin loader.

CREATE TABLE IF NOT EXISTS _fd.pipeline_demo_sessions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id    uuid        NOT NULL,
    story_slug  text        NOT NULL,
    mode        text        NOT NULL CHECK (mode IN ('hosted', 'local')),
    started_at  timestamptz NOT NULL DEFAULT now(),
    ended_at    timestamptz
);
CREATE INDEX IF NOT EXISTS pipeline_demo_sessions_owner_idx
    ON _fd.pipeline_demo_sessions (owner_id);

CREATE TABLE IF NOT EXISTS _fd.pipeline_demo_progress (
    session_id   bigint      NOT NULL
                 REFERENCES _fd.pipeline_demo_sessions(id) ON DELETE CASCADE,
    mission_slug text        NOT NULL,
    completed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, mission_slug)
);

CREATE TABLE IF NOT EXISTS _fd.pipeline_demo_events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id  bigint      NOT NULL
                REFERENCES _fd.pipeline_demo_sessions(id) ON DELETE CASCADE,
    event       text        NOT NULL,
    pillar      text,
    plain       text        NOT NULL,
    technical   jsonb       NOT NULL DEFAULT '{}'::jsonb,
    data_fields text[]      NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pipeline_demo_events_session_idx
    ON _fd.pipeline_demo_events (session_id, id);

CREATE UNIQUE INDEX IF NOT EXISTS pipeline_demo_sessions_one_open_idx
    ON _fd.pipeline_demo_sessions (owner_id) WHERE ended_at IS NULL;
