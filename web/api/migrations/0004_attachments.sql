-- Which file belongs to which record. The files are in the folder `files` beside this database,
-- named by the SHA-256 of their content, so they never change and backups copy each one once.
CREATE TABLE attachments (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    kind      TEXT NOT NULL,
    object_id TEXT NOT NULL,
    name      TEXT NOT NULL,
    sha256    TEXT NOT NULL,
    size      INTEGER NOT NULL,
    at        TEXT NOT NULL,
    email     TEXT NOT NULL,
    UNIQUE (kind, object_id, sha256)
);
