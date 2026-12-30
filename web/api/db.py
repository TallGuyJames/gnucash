"""app.db: users, audit log and idempotency keys.

One connection, used only from the event loop. No method awaits, so each one is atomic with
respect to other requests.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .errors import ApiError
from .settings import SettingsError

MIGRATIONS = Path(__file__).parent / "migrations"
KEEP_KEYS = timedelta(days=30)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def dump(value) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True, ensure_ascii=False)


def load(value: str | None):
    return None if value is None else json.loads(value)


class Database:
    def __init__(self, path: Path, migrations: Path = MIGRATIONS):
        self.con = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode = WAL")
        self.con.execute("PRAGMA synchronous = FULL")
        self._migrate(migrations)
        self.forget_old_keys()

    def close(self) -> None:
        self.con.close()

    def forget_old_keys(self) -> int:
        cutoff = (datetime.now(UTC) - KEEP_KEYS).isoformat()
        return self.con.execute("DELETE FROM idempotency WHERE created_at < ?", (cutoff,)).rowcount

    @contextmanager
    def transaction(self):
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield self.con
            self.con.execute("COMMIT")
        except BaseException:
            # SQLite has already rolled back after some errors, such as a full disk.
            if self.con.in_transaction:
                self.con.execute("ROLLBACK")
            raise

    def _migrate(self, folder: Path) -> None:
        """Apply each .sql file once, in name order. Tracked by name, so features built in
        parallel can each bring a file."""
        self.con.execute("CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY, at TEXT NOT NULL)")
        done = {row["name"] for row in self.con.execute("SELECT name FROM migrations")}
        files = {path.stem: path for path in sorted(folder.glob("*.sql"))}
        if missing := done - files.keys():
            raise SettingsError(f"app.db was made by a newer version ({', '.join(sorted(missing))}).")
        for name, path in files.items():
            if name in done:
                continue
            try:
                self.con.executescript(
                    f"BEGIN IMMEDIATE;\n{path.read_text('utf-8')}\n"
                    f"INSERT INTO migrations VALUES ('{name}', '{now()}');\nCOMMIT;"
                )
            except sqlite3.Error:
                if self.con.in_transaction:
                    self.con.execute("ROLLBACK")
                raise

    # Users

    def seed_admin(self, email: str) -> None:
        with self.transaction():
            if self._admins():
                return
            if not email:
                raise SettingsError("There is no admin yet. Set GNCWEB_ADMIN_EMAIL.")
            self.con.execute(
                "INSERT INTO users VALUES (?, 'admin', ?, 'setup') ON CONFLICT (email) DO UPDATE SET role = 'admin'",
                (email, now()),
            )
            self._audit("setup", "users.create", email, None, self.user(email))

    def _admins(self) -> int:
        return self.con.execute("SELECT count(*) FROM users WHERE role = 'admin'").fetchone()[0]

    def user(self, email: str) -> dict | None:
        row = self.con.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        return dict(row) if row else None

    def users(self) -> list[dict]:
        return [dict(row) for row in self.con.execute("SELECT * FROM users ORDER BY email")]

    def add_user(self, by: str, email: str, role: str) -> dict:
        with self.transaction():
            if self.user(email):
                raise ApiError("conflict", "This person already has access.", "email")
            self.con.execute("INSERT INTO users VALUES (?, ?, ?, ?)", (email, role, now(), by))
            after = self.user(email)
            self._audit(by, "users.create", email, None, after)
        return after

    def set_role(self, by: str, email: str, role: str) -> dict:
        with self.transaction():
            before = self._existing(email)
            self.con.execute("UPDATE users SET role = ? WHERE email = ?", (role, email))
            self._keep_one_admin()
            after = self.user(email)
            self._audit(by, "users.update", email, before, after)
        return after

    def remove_user(self, by: str, email: str) -> None:
        with self.transaction():
            before = self._existing(email)
            self.con.execute("DELETE FROM users WHERE email = ?", (email,))
            self._keep_one_admin()
            self._audit(by, "users.delete", email, before, None)

    def _existing(self, email: str) -> dict:
        user = self.user(email)
        if not user:
            raise ApiError("not_found", "This person does not have access.")
        return user

    def _keep_one_admin(self) -> None:
        if not self._admins():
            raise ApiError("conflict", "There must be at least one admin. Make someone else an admin first.")

    # Audit

    def logo(self) -> dict | None:
        row = self.con.execute("SELECT png, width, height FROM logo").fetchone()
        return dict(row) if row else None

    def set_logo(self, by: str, logo: dict | None) -> dict:
        """Replace the logo, or remove it. The audit log gets its size, not the picture."""

        def about(found):
            return found and {"width": found["width"], "height": found["height"], "bytes": len(found["png"])}

        with self.transaction():
            before = about(self.logo())
            self.con.execute("DELETE FROM logo")
            if logo:
                self.con.execute("INSERT INTO logo VALUES (1, ?, ?, ?)", (logo["png"], logo["width"], logo["height"]))
            self._audit(by, "settings.logo", "logo", before, about(logo))
        return about(logo) or {}

    def _audit(self, email, op, object_id, before, after, outcome="ok", request=None) -> int:
        return self.con.execute(
            "INSERT INTO audit (at, email, op, object_id, before, after, outcome, request) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (now(), email, op, object_id, dump(before), dump(after), outcome, dump(request)),
        ).lastrowid

    def audit(self, *, email=None, op=None, object_id=None, date_from=None, date_to=None, limit=50, cursor=None):
        """Newest first. `op` also matches a whole domain: "users" finds "users.create"."""
        where, values = ["1"], []
        for clause, value in (
            ("email = ?", email),
            ("object_id = ?", object_id),
            ("at >= ?", date_from),
            ("substr(at, 1, 10) <= ?", date_to),
            ("id < ?", cursor),
        ):
            if value is not None:
                where.append(clause)
                values.append(value)
        if op is not None:
            where.append("(op = ? OR substr(op, 1, length(?) + 1) = ? || '.')")
            values += [op, op, op]
        rows = self.con.execute(
            f"SELECT * FROM audit WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", (*values, limit + 1)
        ).fetchall()
        items = [dict(row) | {name: load(row[name]) for name in ("before", "after", "request")} for row in rows[:limit]]
        return {"items": items, "next_cursor": str(items[-1]["id"]) if len(rows) > limit else None}

    # Engine writes: begin before sending, then finish or abandon.

    def find_key(self, email: str, request_id: str) -> dict | None:
        row = self.con.execute(
            "SELECT digest, result FROM idempotency WHERE email = ? AND request_id = ?", (email, request_id)
        ).fetchone()
        return {"digest": row["digest"], "result": load(row["result"])} if row else None

    def begin_write(self, email, op, object_id, before, request_id, digest, request=None) -> int:
        """`request` stays in the audit row for as long as nobody knows whether it was saved."""
        with self.transaction():
            if request_id:
                self.con.execute(
                    "INSERT INTO idempotency VALUES (?, ?, ?, NULL, ?) ON CONFLICT DO NOTHING",
                    (email, request_id, digest, now()),
                )
            return self._audit(email, op, object_id, before, None, "unknown", request)

    def finish_write(self, audit_id, email, object_id, after, request_id, result) -> None:
        with self.transaction():
            self.con.execute(
                "UPDATE audit SET outcome = 'ok', object_id = ?, after = ?, request = NULL WHERE id = ?",
                (object_id, dump(after), audit_id),
            )
            if request_id:
                self.con.execute(
                    "UPDATE idempotency SET result = ? WHERE email = ? AND request_id = ?",
                    (dump(result), email, request_id),
                )

    def abandon_write(self, audit_id, email, request_id, *, keep_key: bool) -> None:
        """The engine refused the write, so nothing happened and nothing is recorded."""
        with self.transaction():
            self.con.execute("DELETE FROM audit WHERE id = ?", (audit_id,))
            if request_id and not keep_key:
                self.con.execute("DELETE FROM idempotency WHERE email = ? AND request_id = ?", (email, request_id))
