"""Shows the engine at work on a copy of GnuCash's sample book: python -m web.engine.demo"""
import os
import tempfile
from pathlib import Path

from . import worker

SAMPLE = Path(__file__).parents[2] / "doc/examples/reg_doc_example.gnucash"


def ask(connection, op, **args):
    connection.send({"id": 1, "op": op, "args": args, "user": "demo"})
    reply = connection.recv()
    if not reply["ok"]:
        raise SystemExit(f"{op}: {reply['error']['message']}")
    return reply["result"]


def open_worker(path):
    process, connection = worker.start(path)
    ready = connection.recv()
    if not ready["ready"]:
        raise SystemExit(ready["error"]["message"])
    print(f"Opened {os.path.basename(path)} in process {process.pid}")
    return process, connection


def close_worker(process, connection):
    connection.send(None)
    process.join()
    print(f"Closed (exit code {process.exitcode})")


def show_balances(connection, names):
    for account in ask(connection, "accounts.list")["items"]:
        if account["full_name"] in names:
            print(f"  {account['full_name']:<42}{account['balance']:>12}")


def main():
    from .book import convert_to_sqlite
    checking = "Assets:Current Assets:Checking Account"
    names = ("Expenses:Books", "Expenses:Supplies", checking)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "demo.gnucash")
        convert_to_sqlite(SAMPLE, path)
        print(f"Converted {SAMPLE.name} to SQLite")
        process, connection = open_worker(path)
        show_balances(connection, names)
        ids = {a["full_name"]: a["id"] for a in ask(connection, "accounts.list")["items"]}
        made = ask(connection, "transactions.create", date="2026-01-15",
                   description="Office purchase", splits=[
                       {"account_id": ids["Expenses:Books"], "value": "60.00"},
                       {"account_id": ids["Expenses:Supplies"], "value": "40.00"},
                       {"account_id": ids[checking], "value": "-100.00"}])
        print(f"Added transaction {made['id']}")
        close_worker(process, connection)

        process, connection = open_worker(path)
        found = ask(connection, "transactions.get", id=made["id"])
        print(f"  {found['date']}  {found['description']}")
        for split in found["splits"]:
            print(f"    {split['account_name']:<40}{split['value']:>12}")
        show_balances(connection, names)
        print("Same as when it was saved:", found == made)
        close_worker(process, connection)


if __name__ == "__main__":
    main()
