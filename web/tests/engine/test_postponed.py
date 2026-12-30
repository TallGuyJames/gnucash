"""What happens to dates that are put off, here and in the desktop program."""
import gzip
import json
import shutil
import sqlite3
import subprocess
import sys

import pytest

from web.engine.book import Book, convert_to_sqlite

from .conftest import Direct
from .test_scheduled import pick

TODAY = "2026-03-06"


def make(path):
    """A monthly schedule that has dealt with January and February. March is due."""
    with Book.create(path) as book:
        call = Direct(book)
        a, b = (call("accounts.create", name=n, type="EXPENSE", currency="USD")["id"]
                for n in ("Rent", "Other"))
        made = call("scheduled.create", name="Rent", frequency="monthly", start_date="2026-01-05",
                    splits=[{"account_id": a, "value": "1"}, {"account_id": b, "value": "-1"}])
        found = call("scheduled.due", today="2026-02-06")["items"]
        call("scheduled.process", items=pick(found, "skip"), today="2026-02-06")
        return made


def due(path):
    with Book.open(path) as book:
        return [i["date"] for i in Direct(book)("scheduled.due", today=TODAY)["items"]]


@pytest.fixture(params=[True, False], ids=["on", "off"])
def postponed(tmp_path, request):
    """The desktop program's XML after somebody postponed January and February."""
    path = tmp_path / "desktop.xml"
    made = make(path)
    if not request.param:
        with Book.open(path) as book:
            Direct(book)("scheduled.update", id=made["id"], version=made["version"], enabled=False)
    data = path.read_bytes()
    text = (gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data).decode()
    state = "".join(
        f"<sx:deferredInstance><sx:last><gdate>{last}</gdate></sx:last><sx:rem-occur>0"
        f"</sx:rem-occur><sx:instanceCount>{n}</sx:instanceCount></sx:deferredInstance>"
        for n, last in ((1, "1970-01-01"), (2, "2026-01-05")))
    assert text.count("</sx:schedule>") == 1
    path.write_text(text.replace("</sx:schedule>", "</sx:schedule>" + state))
    return path


def test_a_sqlite_book_loses_them_and_the_import_names_them(postponed, tmp_path):
    lost = [{"name": "Rent", "date": "2026-01-05"}, {"name": "Rent", "date": "2026-02-05"}]
    assert convert_to_sqlite(postponed, tmp_path / "new.gnucash") == lost
    assert not {"2026-01-05", "2026-02-05"} & set(due(tmp_path / "new.gnucash"))
    assert convert_to_sqlite(tmp_path / "new.gnucash", tmp_path / "back.xml") == []
    # The program that the import runs, with its limits.
    done = subprocess.run([sys.executable, "-m", "web.engine.convert", "import", str(postponed),
                           str(tmp_path / "second.gnucash")], capture_output=True, check=True)
    assert json.loads(done.stdout.splitlines()[-1])["lost_dates"] == lost


def test_a_date_left_for_later_here_is_never_lost(tmp_path):
    """Leaving a date for later saves nothing, so it stays due after anything."""
    path = tmp_path / "book.gnucash"
    make(path)
    assert due(path) == ["2026-03-05"]
    assert due(path) == ["2026-03-05"]  # opened again
    with Book.open(path):  # a backup is taken while the book is open
        with sqlite3.connect(path) as source, sqlite3.connect(tmp_path / "copy") as copy:
            source.backup(copy)
    shutil.move(tmp_path / "copy", tmp_path / "backup.gnucash")
    assert convert_to_sqlite(tmp_path / "backup.gnucash", tmp_path / "out.xml", snapshot=True) == []
    assert convert_to_sqlite(tmp_path / "out.xml", tmp_path / "in.gnucash") == []
    assert due(tmp_path / "in.gnucash") == ["2026-03-05"]
