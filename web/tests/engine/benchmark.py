"""Time and memory with a large made-up book: python web/tests/engine/benchmark.py [COUNT]"""
import datetime
import os
import random
import statistics
import sys
import tempfile
import time

from web.engine import worker


def build(path, count):
    from web.engine import registry
    from web.engine.book import Book, convert_to_sqlite
    registry.load_ops()
    # XML is only written at the end, which is far quicker than saving each transaction.
    with Book.create(path + ".xml") as book:
        def call(op, **args):
            return registry.call(book, op, args)
        bank = call("accounts.create", name="Bank", type="BANK")["id"]
        expenses = [call("accounts.create", name=f"Expense {n}", type="EXPENSE")["id"]
                    for n in range(100)]
        accounts = [book.account(guid) for guid in (bank, *expenses)]
        for account in accounts:  # put off sorting and balances until the end
            account.BeginEdit()
            account.set_defer_bal_computation(True)
        chance, start = random.Random(1), datetime.date(2016, 1, 1)
        for number in range(count):
            a, b = chance.randrange(1, 50000), chance.randrange(1, 50000)
            call("transactions.create", date=str(start + datetime.timedelta(number * 3650 // count)),
                 description=f"Payment {number}", num=str(number), splits=[
                     {"account_id": chance.choice(expenses), "value": f"{a // 100}.{a % 100:02d}"},
                     {"account_id": chance.choice(expenses), "value": f"{b // 100}.{b % 100:02d}"},
                     {"account_id": bank, "value": f"-{(a + b) // 100}.{(a + b) % 100:02d}"}])
        for account in accounts:
            account.set_defer_bal_computation(False)
            account.CommitEdit()
    convert_to_sqlite(path + ".xml", path)


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "large.gnucash")
        build(path, count)
        print(f"{count} transactions, {os.path.getsize(path) / 1e6:.1f} MB file")
        began = time.perf_counter()
        process, connection = worker.start(path)
        assert connection.recv()["ready"]
        print(f"open, including process start: {time.perf_counter() - began:.2f} s")

        def call(op, **args):
            connection.send({"id": 1, "op": op, "args": args, "user": "bench"})
            reply = connection.recv()
            assert reply["ok"], reply
            return reply["result"]

        def measure(label, function, times=20):
            took = []
            for _ in range(times):
                began = time.perf_counter()
                function()
                took.append((time.perf_counter() - began) * 1000)
            print(f"{label:<44} median {statistics.median(took):7.1f} ms  "
                  f"worst {max(took):7.1f} ms")
        accounts = call("accounts.list")["items"]
        by_name = {a["name"]: a["id"] for a in accounts}
        bank, expense = by_name["Bank"], by_name["Expense 1"]
        body = {"date": "2020-01-01", "description": "New", "splits": [
            {"account_id": expense, "value": "1.00"}, {"account_id": bank, "value": "-1.00"}]}
        made = call("transactions.create", **body)

        def edit():
            nonlocal made
            made = call("transactions.update", id=made["id"], version=made["version"],
                        num=made["num"] + "1")
        measure("account tree with balances", lambda: call("accounts.list"))
        measure("register, first 100 rows", lambda: call("accounts.register", account_id=bank))
        page = call("accounts.register", account_id=bank, limit=1000)
        for _ in range(9):
            page = call("accounts.register", account_id=bank, limit=1000,
                        cursor=page["next_cursor"]) if page["next_cursor"] else page
        if page["next_cursor"]:
            measure("register, 100 rows halfway down", lambda: call(
                "accounts.register", account_id=bank, cursor=page["next_cursor"]))
        measure("newest 100 transactions", lambda: call("transactions.list"))
        measure("search by text", lambda: call("transactions.list", text="ment 199"))
        measure("search by amount and date", lambda: call(
            "transactions.list", amount_min="100", amount_max="101", date_from="2020-01-01"))
        measure("create", lambda: call("transactions.create", **body), 100)
        measure("edit", edit, 100)
        with open(f"/proc/{process.pid}/status") as status:
            print(*(line.strip() for line in status if line.startswith(("VmRSS", "VmHWM"))))
        connection.send(None)
        process.join()


if __name__ == "__main__":
    main()
