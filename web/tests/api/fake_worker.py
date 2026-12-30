"""Speaks the worker protocol without the engine. State lives in a JSON file at the book
path, so it survives a crash the way a real book does. Every operation received is logged
to <book>.log, which lets tests prove what was sent and how often.

A transaction's description can ask for trouble: "crash before", "crash after", "hang",
"slow", "refuse" or "engine fault".
"""

import hashlib
import json
import os
import signal
import time
import uuid
from pathlib import Path


WRITES = ["scheduled.run_automatic", "setup.apply_chart", "setup.opening_balances", "book.update_settings"] + [
    f"{domain}.{verb}"
    for domain in ("accounts", "transactions")
    for verb in ("create", "update", "delete", "void", "unvoid")
]


def error(code, message, field=None):
    return {"ok": False, "error": {"code": code, "message": message, "field": field}}


def versioned(item):
    item = {k: v for k, v in item.items() if k != "version"}
    return {**item, "version": hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:16]}


def handle(state, op, args):
    if op in ("book.info", "book.currencies", "book.settings", "setup.charts"):
        return {"ok": True, "result": {"op": op, "currency": "USD", "account_count": 0, "fiscal_year_start": "01-01"}}
    domain, verb = op.split(".")
    if verb in ("list", "register"):
        return {"ok": True, "result": {"items": list(state["accounts"].values()), "next_cursor": None, "args": args}}
    table = state[domain]
    if verb == "create":
        request_id = args.pop("request_id", None)
        if request_id and request_id in state["requests"]:
            return {"ok": True, "result": table[state["requests"][request_id]]}
        if args.get("description") == "refuse":
            return error("invalid", "The splits do not add up to zero.", "splits")
        item = versioned({"id": uuid.uuid4().hex, "void": False, **args})
        table[item["id"]] = item
        if request_id:
            state["requests"][request_id] = item["id"]
        return {"ok": True, "result": item}
    item = table.get(args["id"])
    if item is None:
        return error("not_found", "This no longer exists.")
    if verb == "get":
        return {"ok": True, "result": item}
    if args["version"] != item["version"]:
        return error("stale", "Someone else changed this.")
    if verb == "delete":
        del table[args["id"]]
        return {"ok": True, "result": {"id": args["id"], "deleted": True}}
    changes = {"void": {"void": True, "void_reason": args.get("reason")}, "unvoid": {"void": False}}.get(verb, args)
    table[args["id"]] = versioned({**item, **changes})
    return {"ok": True, "result": table[args["id"]]}


def main(conn, book):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    path, log = Path(book), Path(book + ".log")

    def note(text):
        with open(log, "a") as out:
            out.write(text + "\n")

    if Path(book + ".broken").exists():
        note("refused to open")
        conn.send({"ready": False, "error": error("unavailable", "The book is locked.")["error"]})
        return
    state = json.loads(path.read_text()) if path.exists() else {"accounts": {}, "transactions": {}, "requests": {}}
    note(f"open {os.getpid()}")
    conn.send({"ready": True, "writes": WRITES})
    if Path(book + ".fragile").exists():
        os._exit(1)
    while True:
        try:
            message = conn.recv()
        except EOFError:
            note("closed by eof")
            return
        if message is None:
            note("closed cleanly")
            return
        op, args = message["op"], message["args"]
        note(f"{op} {message['user']}")
        mood = args.get("description")
        if mood == "engine fault":
            conn.send({"id": message["id"], **error("engine", "The engine could not complete this.")})
            time.sleep(0.1)
            os._exit(70)
        if mood == "crash before":
            os._exit(1)
        if mood == "hang":
            time.sleep(60)
        if mood == "slow":
            time.sleep(0.5)
        reply = handle(state, op, args)
        path.write_text(json.dumps(state))
        if mood == "crash after":
            os._exit(1)
        conn.send({"id": message["id"], **reply})
