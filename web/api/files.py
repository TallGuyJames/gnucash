"""The files people attach, each stored once under the SHA-256 of its content."""

import hashlib
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

from .errors import ApiError

KEEP_FREE = 500 * 1024 * 1024  # The book must never run out of disk because of a photo.
CHANGING = threading.Lock()  # An upload runs in a thread, at the same time as the daily job.
GRACE = 2 * 24 * 3600  # Longer than a day, so that a backup never misses a file it has just listed.


def folder(data: Path) -> Path:
    return data / "files"


def save(data: Path, content: bytes) -> str:
    """Write the file, complete or not at all, and return its name."""
    into = folder(data)
    into.mkdir(mode=0o700, exist_ok=True)
    if shutil.disk_usage(into).free < KEEP_FREE + len(content):
        raise ApiError("unavailable", "The server is almost out of disk space, so files cannot be added.")
    name = hashlib.sha256(content).hexdigest()
    handle, temporary = tempfile.mkstemp(dir=into, prefix="new-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        # Also when it is there already: its new date keeps `remove_unused` away from it.
        with CHANGING:
            os.replace(temporary, into / name)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    directory = os.open(into, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return name


def remove_unused(data: Path, used: set[str]) -> int:
    old, removed = time.time() - GRACE, 0
    with CHANGING:  # Else a file could be sent again between the look at its date and its removal.
        for path in folder(data).glob("*"):
            if path.name not in used and path.stat().st_mtime < old:
                path.unlink()
                removed += 1
    return removed


def shown_as(content: bytes) -> str | None:
    """The type of a file that is safe to open in the browser, told by how it starts. Any other
    file is only offered for saving, whatever its name says: a web page could act as the user."""
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None
