CREATE TABLE users (
    email      TEXT PRIMARY KEY,
    role       TEXT NOT NULL CHECK (role IN ('viewer', 'editor', 'admin')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL
);

-- outcome is 'unknown' from the moment a write is sent until its reply arrives. A row that
-- stays 'unknown' means the engine or the server died and the write may have been saved.
CREATE TABLE audit (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    email     TEXT NOT NULL,
    op        TEXT NOT NULL,
    object_id TEXT,
    before    TEXT,
    after     TEXT,
    outcome   TEXT NOT NULL CHECK (outcome IN ('ok', 'unknown'))
);
CREATE INDEX audit_object ON audit (object_id);
CREATE INDEX audit_email ON audit (email);

CREATE TABLE idempotency (
    email      TEXT NOT NULL,
    request_id TEXT NOT NULL,
    digest     TEXT NOT NULL,
    result     TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (email, request_id)
);
