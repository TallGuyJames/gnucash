"""Whole books in and out, each in a process of its own.

    python -m web.engine.convert export SNAPSHOT.gnucash OUT.gnucash.xml
    python -m web.engine.convert import UPLOAD OUT.gnucash [MEGABYTES]

Prints {"accounts", "transactions"} or {"error"} as JSON, and for an import "lost_dates": the
postponed dates of scheduled transactions, which the new book cannot hold. SNAPSHOT must be a copy, never the
book that a worker has open. An upload is not trusted: memory, time and size are limited.
"""
import contextlib
import gzip
import json
import os
import re
import resource
import sqlite3
import sys
import tempfile
import zlib
from pathlib import Path

from . import rows

LARGEST = 400 * 1024 * 1024  # unpacked
MEMORY = 1024  # megabytes: 170,000 transactions, which is about 20 MB packed
SECONDS = 300
_START = re.compile(rb'<\?xml version="1\.0"( encoding="utf-8")?\s*\?>\s*(?:<!--(?>.*?-->)\s*)*+<gnc-v2[\s>]',
                    re.IGNORECASE | re.DOTALL)
NOT_A_BOOK = "This is not a GnuCash XML book."


class Refused(Exception):
    pass


def unpack(source, target):
    """Write the plain XML, refusing anything but an ordinary GnuCash file."""
    with open(source, "rb") as file:
        packed = file.read(2) == b"\x1f\x8b"
    size, tail = 0, b""
    with (gzip.open if packed else open)(source, "rb") as file, open(target, "wb") as out:
        while block := file.read(1 << 20):
            if not size and not _START.match(block):
                raise Refused(NOT_A_BOOK)
            size += len(block)
            if size > LARGEST:
                raise Refused("This book is too large to import.")
            # GnuCash never writes these. They are how XML pulls in or multiplies content.
            if re.search(rb"<!(DOCTYPE|ENTITY)", tail + block, re.IGNORECASE):
                raise Refused(NOT_A_BOOK)
            tail = block[-16:]
            out.write(block)
    if not size:
        raise Refused("The file is empty.")


def count(path):
    from .book import Book
    with Book.open(path, readonly=True) as book:
        from .ops_book import counts
        return counts(book)


def run(action, source, target):
    from gnucash import GnuCashBackendException
    from . import native
    from .book import convert_to_sqlite
    if action == "export":
        # Writes XML because the name ends in .xml. The snapshot has the worker's lock in it.
        convert_to_sqlite(source, target, snapshot=True)
        return count(target)
    native.stop_when_out_of_memory()
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target)) as folder:
        plain = os.path.join(folder, "upload")
        unpack(source, plain)
        try:
            lost = convert_to_sqlite(plain, target)
        except GnuCashBackendException:
            raise Refused("GnuCash could not read this book. It may be damaged or too large.") from None
    # Not through the engine. It writes to a book while it opens it, even read-only, and when
    # memory ran out it changed the finished book to match the part it had read.
    with contextlib.closing(sqlite3.connect(f"{Path(target).as_uri()}?mode=ro", uri=True)) as book:
        counts = rows.counts(book)
    if not counts["accounts"]:
        raise Refused("This book has no accounts, or it is damaged.")
    return counts | {"lost_dates": lost}


def main(action, source, target, memory=MEMORY):
    # The engine prints parts of a damaged book. Only the answer may go to whoever asked.
    answer = os.fdopen(os.dup(1), "w")
    with open(os.devnull, "w") as nowhere:
        os.dup2(nowhere.fileno(), 1)
    if action == "import":
        memory = int(memory) * 1024 ** 2
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        resource.setrlimit(resource.RLIMIT_CPU, (SECONDS, SECONDS))
        resource.setrlimit(resource.RLIMIT_FSIZE, (4 * LARGEST, 4 * LARGEST))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        # A small file of tiny tags can use all of that memory. If the machine runs short, this
        # process must be the one that is stopped, not the worker that has the book open.
        with open("/proc/self/oom_score_adj", "w") as score:
            score.write("1000")
    try:
        result = run(action, source, target)
    except Refused as error:
        result = {"error": str(error)}
    except (EOFError, OSError, zlib.error) as error:
        if isinstance(error, OSError) and not isinstance(error, gzip.BadGzipFile):
            raise
        result = {"error": "The file is damaged."}
    print(json.dumps(result), file=answer, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
