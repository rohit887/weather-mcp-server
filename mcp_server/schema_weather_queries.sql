-- Audit log of agent tool calls, written best-effort by the MCP server and
-- read by the dashboard app (Databricks App #2). Run manually in the Day 3
-- Lakebase project's SQL editor.
--
-- This table DOES use BIGSERIAL, so the role needs USAGE on its sequence in
-- addition to table privileges — otherwise inserts fail with a permission
-- error on the sequence.

CREATE TABLE IF NOT EXISTS weather_queries (
    id         BIGSERIAL PRIMARY KEY,
    email      TEXT,
    tool       TEXT NOT NULL,
    arguments  JSONB,
    verdict    TEXT,
    summary    TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS weather_queries_created_at_idx
    ON weather_queries (created_at DESC);

-- Grants for the app's native-password role.
GRANT SELECT, INSERT ON weather_queries TO "student-3";
GRANT USAGE, SELECT ON SEQUENCE weather_queries_id_seq TO "student-3";
