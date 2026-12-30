-- Printed on invoices. In this file rather than beside it, so that backups include it.
CREATE TABLE logo (
    one    INTEGER PRIMARY KEY CHECK (one = 1),
    png    BLOB NOT NULL,
    width  INTEGER NOT NULL,
    height INTEGER NOT NULL
);
