-- Reference DDL for the persistence tools. Run manually in the Day 3 Lakebase
-- project's SQL editor. The primary key is composite (not BIGSERIAL), so no
-- sequence grant is needed for this table.

CREATE TABLE IF NOT EXISTS saved_locations (
    email    TEXT NOT NULL,
    location TEXT NOT NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (email, location)
);

-- Grants for the app's native-password role.
GRANT CONNECT ON DATABASE databricks_postgres TO "student-3";
GRANT USAGE ON SCHEMA public TO "student-3";
GRANT SELECT, INSERT, UPDATE, DELETE ON saved_locations TO "student-3";
