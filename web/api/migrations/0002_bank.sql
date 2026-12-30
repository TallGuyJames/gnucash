-- One statement at a time per account, shared by everyone who works on it.
-- marks is {split id: ticked}. version changes with every edit.
CREATE TABLE reconcile_drafts (
    account_id     TEXT PRIMARY KEY,
    statement_date TEXT NOT NULL,
    ending_balance TEXT NOT NULL,
    marks          TEXT NOT NULL DEFAULT '{}',
    version        TEXT NOT NULL,
    started_by     TEXT NOT NULL,
    started_at     TEXT NOT NULL,
    updated_by     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

-- The upload itself, kept only while a draft may need to read it again.
CREATE TABLE import_files (
    id     TEXT PRIMARY KEY,
    name   TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    data   BLOB
);

-- One draft per statement in the file.
-- options    how to read the file: date format, decimal mark, CSV columns
-- status     options: the reader needs an answer; review: rows can be edited;
--            confirming: sent to the engine and not answered yet; done
CREATE TABLE imports (
    id         TEXT PRIMARY KEY,
    file_id    TEXT NOT NULL REFERENCES import_files (id),
    position   INTEGER NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('options', 'review', 'confirming', 'done')),
    account_id TEXT,
    options    TEXT NOT NULL,
    statement  TEXT NOT NULL,
    rows       TEXT NOT NULL,
    version    TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    result     TEXT
);

-- Which splits came from a statement, and the date the statement gave them.
CREATE TABLE import_splits (
    account_id TEXT NOT NULL,
    split_id   TEXT NOT NULL,
    date       TEXT NOT NULL,
    import_id  TEXT NOT NULL REFERENCES imports (id),
    PRIMARY KEY (account_id, split_id)
);
CREATE INDEX import_splits_date ON import_splits (account_id, date);

-- How to read this account's CSV files. It is used only for files with the same heading.
CREATE TABLE csv_mappings (
    account_id TEXT PRIMARY KEY,
    heading    TEXT NOT NULL,
    mapping    TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
