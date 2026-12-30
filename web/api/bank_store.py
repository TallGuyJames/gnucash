"""Drafts for reconciling and importing, in app.db.

Like Database, no method awaits, so each one is atomic with respect to other requests.
"""

import hashlib
import secrets
from datetime import UTC, date, datetime, timedelta

from .db import Database, dump, load, now
from .errors import ApiError

KEEP_DRAFTS = timedelta(days=30)
CHANGED = "Someone else changed this after you opened it. Reload and try again."

SAVING = "This import is being saved. Confirm it again to see the result."


def new_version() -> str:
    return secrets.token_hex(8)  # Random, so a draft that was deleted and started again differs.


def _check(draft: dict, version: str) -> None:
    if draft["version"] != version:
        raise ApiError("stale", CHANGED, "version")


class ReconcileDrafts:
    def __init__(self, db: Database):
        self.db = db

    def find(self, account_id: str) -> dict | None:
        row = self.db.con.execute("SELECT * FROM reconcile_drafts WHERE account_id = ?", (account_id,)).fetchone()
        return {**dict(row), "marks": load(row["marks"])} if row else None

    def get(self, account_id: str, version: str | None = None) -> dict:
        draft = self.find(account_id)
        if draft is None:
            raise ApiError("not_found", "No statement is being reconciled for this account.")
        if version is not None:
            _check(draft, version)
        return draft

    def open(self) -> list[dict]:
        rows = self.db.con.execute(
            "SELECT account_id, statement_date, ending_balance, started_by, started_at, updated_by, updated_at"
            " FROM reconcile_drafts ORDER BY updated_at DESC"
        )
        return [dict(row) for row in rows]

    def start(self, email: str, account_id: str, statement_date: str, ending_balance: str) -> None:
        with self.db.transaction() as con:
            if draft := self.find(account_id):
                raise ApiError(
                    "conflict", f"{draft['started_by']} already started a statement for this account. Open that one."
                )
            con.execute(
                "INSERT INTO reconcile_drafts VALUES (?, ?, ?, '{}', ?, ?, ?, ?, ?)",
                (account_id, statement_date, ending_balance, new_version(), email, now(), email, now()),
            )

    def change(self, email: str, account_id: str, version: str, values: dict) -> None:
        with self.db.transaction():
            draft = self.get(account_id, version)
            self._save(email, {**draft, **values})

    def mark(self, email: str, account_id: str, marks: dict[str, bool]) -> None:
        """Adds to the marks already there, so two people ticking at once both count."""
        with self.db.transaction():
            draft = self.get(account_id)
            self._save(email, {**draft, "marks": {**draft["marks"], **marks}})

    def _save(self, email: str, draft: dict) -> None:
        self.db.con.execute(
            "UPDATE reconcile_drafts SET statement_date = ?, ending_balance = ?, marks = ?, version = ?,"
            " updated_by = ?, updated_at = ? WHERE account_id = ?",
            (
                draft["statement_date"],
                draft["ending_balance"],
                dump(draft["marks"]),
                new_version(),
                email,
                now(),
                draft["account_id"],
            ),
        )

    def discard(self, account_id: str, version: str) -> None:
        with self.db.transaction() as con:
            self.get(account_id, version)
            con.execute("DELETE FROM reconcile_drafts WHERE account_id = ?", (account_id,))

    def finished(self, account_id: str, started_at: str) -> None:
        self.db.con.execute(
            "DELETE FROM reconcile_drafts WHERE account_id = ? AND started_at = ?", (account_id, started_at)
        )


class Imports:
    def __init__(self, db: Database):
        self.db = db

    def _read(self, row) -> dict:
        draft = dict(row)
        for name in ("options", "statement", "rows", "result"):
            draft[name] = load(draft[name])
        return draft

    def get(self, id: str, version: str | None = None) -> dict:
        row = self.db.con.execute(
            "SELECT imports.*, name AS file_name FROM imports JOIN import_files ON import_files.id = file_id"
            " WHERE imports.id = ?",
            (id,),
        ).fetchone()
        if row is None:
            raise ApiError("not_found", "That import does not exist.")
        draft = self._read(row)
        if version is not None:
            _check(draft, version)
        return draft

    def recent(self, status: str | None, limit: int, cursor: str | None) -> dict:
        """Newest first, without the rows."""
        after = int(cursor) if cursor and cursor.isdecimal() and len(cursor) < 19 else None
        rows = self.db.con.execute(
            "SELECT imports.rowid AS place, imports.id, name AS file_name, status, account_id, created_by, created_at,"
            " updated_by, updated_at, json_array_length(rows) AS row_count, json_extract(statement, '$.name') AS name"
            " FROM imports JOIN import_files ON import_files.id = file_id"
            " WHERE (?1 IS NULL OR status = ?1 OR ?1 = 'open' AND status != 'done') AND (?2 IS NULL OR imports.rowid < ?2)"
            " ORDER BY imports.rowid DESC LIMIT ?3",
            (status, after, limit + 1),
        ).fetchall()
        items = [dict(row) for row in rows[:limit]]
        places = [item.pop("place") for item in items]
        return {"items": items, "next_cursor": str(places[-1]) if len(rows) > limit else None}

    def add_file(self, email: str, name: str, data: bytes, drafts: list[dict]) -> list[str]:
        file_id, ids = secrets.token_hex(16), []
        with self.db.transaction() as con:
            digest = hashlib.sha256(data).hexdigest()
            con.execute("INSERT INTO import_files VALUES (?, ?, ?, ?)", (file_id, name, digest, data))
            for position, draft in enumerate(drafts):
                ids.append(secrets.token_hex(16))
                con.execute(
                    "INSERT INTO imports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                    (
                        ids[-1],
                        file_id,
                        position,
                        draft["status"],
                        draft["account_id"],
                        dump(draft["options"]),
                        dump(draft["statement"]),
                        dump(draft["rows"]),
                        new_version(),
                        email,
                        now(),
                        email,
                        now(),
                    ),
                )
        return ids

    def data(self, file_id: str) -> bytes:
        return self.db.con.execute("SELECT data FROM import_files WHERE id = ?", (file_id,)).fetchone()["data"]

    def imported_before(self, draft: dict) -> dict | None:
        """The same file, already confirmed into the same account."""
        row = self.db.con.execute(
            "SELECT imports.id, updated_by AS by, updated_at AS at FROM imports"
            " JOIN import_files ON import_files.id = file_id"
            " WHERE status = 'done' AND imports.id != ? AND account_id = ? AND position = ?"
            " AND sha256 = (SELECT sha256 FROM import_files WHERE id = ?) ORDER BY updated_at DESC LIMIT 1",
            (draft["id"], draft["account_id"], draft["position"], draft["file_id"]),
        ).fetchone()
        return dict(row) if row else None

    def save(self, email: str, id: str, version: str, **values) -> None:
        """Change an open draft. `version` is the one the change was made from."""
        with self.db.transaction():
            draft = self.get(id, version)
            if draft["status"] == "done":
                raise ApiError("conflict", "This import is already finished.")
            if draft["status"] == "confirming":
                raise ApiError("conflict", SAVING)
            self._update(email, {**draft, **values, "version": new_version()})

    def _update(self, email: str, draft: dict) -> None:
        self.db.con.execute(
            "UPDATE imports SET status = ?, account_id = ?, options = ?, statement = ?, rows = ?, version = ?,"
            " updated_by = ?, updated_at = ?, result = ? WHERE id = ?",
            (
                draft["status"],
                draft["account_id"],
                dump(draft["options"]),
                dump(draft["statement"]),
                dump(draft["rows"]),
                draft["version"],
                email,
                now(),
                dump(draft["result"]),
                draft["id"],
            ),
        )

    def confirming(self, email: str, id: str) -> None:
        self.db.con.execute("UPDATE imports SET status = 'confirming', updated_by = ? WHERE id = ?", (email, id))

    def reopen(self, id: str) -> None:
        """The engine refused, so nothing was added and the rows can be edited again."""
        self.db.con.execute("UPDATE imports SET status = 'review' WHERE id = ? AND status = 'confirming'", (id,))

    def finish(self, email: str, id: str, result: dict) -> None:
        with self.db.transaction() as con:
            draft = self.get(id)
            if draft["status"] == "done":
                return
            self._update(email, {**draft, "status": "done", "result": result})
            days = {row["row"]: row["date"] for row in draft["rows"]}
            con.executemany(
                "INSERT INTO import_splits VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                [
                    (draft["account_id"], made["split_id"], days[made["row"]], id)
                    for made in result["created"] + result["matched"]
                    if made["split_id"]
                ],
            )
            self._drop_file(draft["file_id"])

    def _drop_file(self, file_id: str) -> None:
        self.db.con.execute(
            "UPDATE import_files SET data = NULL WHERE id = ?1"
            " AND NOT EXISTS (SELECT 1 FROM imports WHERE file_id = ?1 AND status != 'done')",
            (file_id,),
        )

    def discard(self, id: str, version: str) -> None:
        with self.db.transaction() as con:
            draft = self.get(id, version)
            if draft["status"] == "confirming":
                raise ApiError("conflict", SAVING)
            if draft["status"] == "done":
                raise ApiError("conflict", "This import has been saved, so it cannot be thrown away.")
            con.execute("DELETE FROM imports WHERE id = ?", (id,))
            con.execute(
                "DELETE FROM import_files WHERE id = ?1 AND NOT EXISTS (SELECT 1 FROM imports WHERE file_id = ?1)",
                (draft["file_id"],),
            )
            self._drop_file(draft["file_id"])

    def expire(self) -> None:
        """Throw away imports that nobody has touched for a month, with the bank data in them.
        One that is being saved stays, because its rows may be in the book."""
        cutoff = (datetime.now(UTC) - KEEP_DRAFTS).isoformat()
        with self.db.transaction() as con:
            con.execute("DELETE FROM imports WHERE status IN ('options', 'review') AND updated_at < ?", (cutoff,))
            con.execute("DELETE FROM import_files WHERE id NOT IN (SELECT file_id FROM imports)")
            con.execute(
                "UPDATE import_files SET data = NULL WHERE id NOT IN (SELECT file_id FROM imports WHERE status != 'done')"
            )

    def posted(self, account_id: str, rows: list[dict]) -> dict[str, str]:
        """Splits from earlier statements, around the dates of these rows."""
        days = [date.fromisoformat(row["date"]) for row in rows if row["date"]]
        if not days:
            return {}
        # A person may have moved the transaction since, so look well beyond the rows.
        first, last = min(days) - timedelta(60), max(days) + timedelta(60)
        found = self.db.con.execute(
            "SELECT split_id, date FROM import_splits WHERE account_id = ? AND date BETWEEN ? AND ?",
            (account_id, first.isoformat(), last.isoformat()),
        )
        return {row["split_id"]: row["date"] for row in found}

    # CSV columns, remembered per account

    def mapping(self, account_id: str, csv: dict) -> dict | None:
        row = self.db.con.execute("SELECT * FROM csv_mappings WHERE account_id = ?", (account_id,)).fetchone()
        if row is None:
            return None
        mapping = load(row["mapping"])
        return mapping if load(row["heading"]) == self._heading(csv, mapping) else None

    @staticmethod
    def _heading(csv: dict, mapping: dict) -> list:
        """The number of columns and their names. A bank that moves a column gets asked again."""
        line = mapping["skip"] - 1
        return [csv["width"], csv["preview"][line] if 0 <= line < len(csv["preview"]) else []]

    def save_mapping(self, email: str, account_id: str, csv: dict, mapping: dict) -> None:
        self.db.con.execute(
            "INSERT INTO csv_mappings VALUES (?, ?, ?, ?, ?) ON CONFLICT (account_id) DO UPDATE"
            " SET heading = excluded.heading, mapping = excluded.mapping, updated_by = excluded.updated_by,"
            " updated_at = excluded.updated_at",
            (account_id, dump(self._heading(csv, mapping)), dump(mapping), email, now()),
        )
