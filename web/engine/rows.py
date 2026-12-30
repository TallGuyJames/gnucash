"""What a book's file holds, to compare with what the engine loaded from it.

When the engine cannot read a table, because the disk is damaged or memory ran out, it logs
that and carries on as if the table were empty. This does not load the engine: reports use it too.
"""
DAMAGED = "Part of this book could not be read. The file may be damaged."
_ROWS = {
    "Account": "accounts", "Trans": "transactions",
    "Split": "splits JOIN transactions ON transactions.guid = splits.tx_guid",
    "Lot": "lots", "gncInvoice": "invoices", "gncEntry": "entries",
    "gncCustomer": "customers", "gncVendor": "vendors",
}


def count_rows(connection):
    """{engine type: rows}. The engine must have at least as many objects of each type."""
    tables = {name for name, in connection.execute("SELECT name FROM sqlite_master")}
    return {kind: connection.execute(f"SELECT count(*) FROM {rows}").fetchone()[0]
            for kind, rows in _ROWS.items() if rows.split()[0] in tables}


_TREE = """WITH RECURSIVE tree(guid) AS (
    SELECT root_account_guid FROM books
    UNION SELECT accounts.guid FROM accounts JOIN tree ON accounts.parent_guid = tree.guid) """


def counts(connection):
    """What ops_book.counts says of the same book."""
    [accounts] = connection.execute(_TREE + "SELECT count(*) - 1 FROM tree").fetchone()
    [transactions] = connection.execute(
        _TREE + "SELECT count(DISTINCT tx_guid) FROM splits WHERE account_guid IN tree").fetchone()
    return {"accounts": accounts, "transactions": transactions}
