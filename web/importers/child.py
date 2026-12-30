"""Reads one bank file in a process that can do nothing else, and is thrown away.

    python -I child.py '{"options": {...}}' < file > result.json
"""
import codecs
import json
import resource
import sys
from pathlib import Path

MEMORY = 768 * 1024 * 1024
SECONDS = 20


def read(data, options):
    from web.importers import csvfile, ofx, qif
    from web.importers.common import ParseError
    try:
        if not data.strip():
            raise ParseError("The file is empty.")
        kind = "ofx" if ofx.looks_like(data) else "qif" if qif.looks_like(data) else "csv"
        reader = {"ofx": ofx, "qif": qif, "csv": csvfile}[kind]
        if kind == "csv" and data.lstrip()[:1] in (b"<", b"{", b"%", b"P") \
                and data.lstrip()[:4] in (b"<?xm", b"<htm", b"<!DO", b"%PDF", b"PK\x03\x04"):
            raise ParseError("This file is not a bank statement in OFX, QFX, QIF or CSV form.")
        return {"format": kind} | reader.parse(data, options)
    except ParseError as error:
        return {"error": str(error)}


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import web.importers.csvfile, web.importers.ofx, web.importers.qif  # noqa: E401, F401
    for name in ("utf-8", "utf-16-le", "utf-16-be", "cp1252", "latin-1"):
        codecs.lookup(name)  # loads the decoder from disk, which the limits below forbid
    for limit, value in ((resource.RLIMIT_AS, MEMORY), (resource.RLIMIT_CPU, SECONDS),
                         (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0),
                         (resource.RLIMIT_NOFILE, 3), (resource.RLIMIT_NPROC, 0)):
        resource.setrlimit(limit, (value, value))
    options = json.loads(sys.argv[1])["options"]
    json.dump(read(sys.stdin.buffer.read(), options), sys.stdout)


if __name__ == "__main__":
    main()
