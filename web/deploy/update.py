"""Install the newest release on GitHub, if it is signed with our key and newer than this one.

    python3 /opt/gncweb/current/web/deploy/update.py [--now]

Run as root by gncweb-update.service. Off until GNCWEB_UPDATE_REPO and GNCWEB_UPDATE_KEY are in
the settings. Skipped while people are working. A release that was tried and rolled back is not
tried again. --now ignores both. The installer in the release does the work: backup, switch,
check, and back to the old release if the check fails.
"""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

VERSION = re.compile(r"([0-9]+(?:\.[0-9]+)*)-([0-9]{14})-[0-9a-f]{10}")
LARGEST = 1 << 30
WENT_BACK = 3  # the installer's exit code for a release that was started and did not work


class Refused(Exception):
    pass


def order(version: str):
    found = VERSION.fullmatch(version)
    if not found:
        raise Refused(f"Not a version: {version[:80]!r}")
    return [int(n) for n in found[1].split(".")], found[2]


def small(client: httpx.Client, url: str) -> bytes:
    with client.stream("GET", url) as reply:
        reply.raise_for_status()
        content = b""
        for piece in reply.iter_bytes():
            content += piece
            if len(content) > 10_000:
                raise Refused("The description of the release is too long.")
        return content


def newest(client: httpx.Client, url: str, key: str) -> dict:
    """What the newest release says about itself. Nothing in it is believed before the signature."""
    signed, signature = small(client, f"{url}/release.json"), small(client, f"{url}/release.json.sig")
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(base64.b64decode(signature), signed)
    except (InvalidSignature, ValueError) as exc:
        raise Refused("The release is not signed with the key in the settings.") from exc
    release = json.loads(signed)
    order(release["version"])
    if not re.fullmatch(rf"gncweb-{re.escape(release['version'])}-[a-z0-9-]+\.tar\.gz", release["file"]):
        raise Refused("The release names a file that does not belong to it.")
    return release


def download(client: httpx.Client, url: str, release: dict, folder: Path) -> Path:
    path, seen, size = folder / release["file"], hashlib.sha256(), 0
    with client.stream("GET", f"{url}/{release['file']}") as reply, path.open("wb") as out:
        reply.raise_for_status()
        for piece in reply.iter_bytes():
            size += len(piece)
            if size > LARGEST:
                raise Refused("The release is too large.")
            seen.update(piece)
            out.write(piece)
    if seen.hexdigest() != release["sha256"]:
        raise Refused("The downloaded file is not the one that was signed.")
    (folder / f"{path.name}.sha256").write_text(f"{release['sha256']}  {path.name}\n")
    return path


def in_use(name: str) -> bool:
    log = subprocess.run(["journalctl", "-u", f"{name}.service", "--since", "-5min", "--no-pager", "-o", "cat"],
                         check=True, capture_output=True, text=True).stdout  # fmt: skip
    return any(re.search(r'"[A-Z]+ /api', line) and " 401 " not in f"{line} " for line in log.splitlines())


def update(base: Path, url: str, key: str, now: bool = False, busy=in_use) -> str:
    name, tried = base.name, base / "update-refused"
    pending = base / "upgrade-in-progress"
    unfinished = pending.exists()  # after a power cut: carry on at once
    for left in base.glob("update-*"):  # by a power cut. No run takes this long.
        if left.is_dir() and time.time() - left.stat().st_mtime > 2 * 3600:
            shutil.rmtree(left)
    with httpx.Client(follow_redirects=True, timeout=60) as client:
        release = newest(client, url, key)
        version, running = release["version"], os.path.basename(os.readlink(base / "current"))
        if unfinished:
            # "current" may be the release that was being tried. The one before it still counts.
            running = os.path.basename(pending.read_text().split("\n")[0])
            if order(version) <= order(running):
                raise Refused(f"An upgrade from {running} was cut off, and GitHub has nothing newer. Run the installer again.")
        else:
            if order(version) <= order(running):
                return f"{running} is the newest."
            if not now and tried.exists() and tried.read_text().strip() == version:
                return f"{version} did not work here before. To try again: update.py --now"
            if not now and busy(name):
                return f"{version} is waiting: somebody is working."
        with tempfile.TemporaryDirectory(prefix="update-", dir=base) as folder:
            archive = download(client, url, release, Path(folder))
            installer = Path(folder) / "install_release.sh"
            with tarfile.open(archive) as packed:
                script = packed.extractfile(f"gncweb-{version}/web/deploy/install_release.sh")
                installer.write_bytes(script.read())
            if not now and not unfinished and busy(name):  # the download took a while
                return f"{version} is waiting: somebody is working."
            done = subprocess.run(["bash", installer, "--name", name, archive], stdin=subprocess.DEVNULL)
    if done.returncode:
        if done.returncode == WENT_BACK:  # Anything else, such as a full disk, may be over tomorrow.
            tried.write_text(version)
        raise Refused(f"{version} was not installed.")
    tried.unlink(missing_ok=True)
    return f"Updated to {version}."


def main() -> int:
    repo, key = os.environ.get("GNCWEB_UPDATE_REPO", ""), os.environ.get("GNCWEB_UPDATE_KEY", "")
    if not repo or not key:
        print("Updating is off: GNCWEB_UPDATE_REPO or GNCWEB_UPDATE_KEY is not set.")
        return 0
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", repo):
        print("GNCWEB_UPDATE_REPO must look like owner/name.", file=sys.stderr)
        return 1
    # Not resolved: /opt/NAME/current/web/deploy/update.py says which installation this is.
    base = Path(os.path.abspath(__file__)).parents[3]
    try:
        print(update(base, f"https://github.com/{repo}/releases/latest/download", key, "--now" in sys.argv[1:]))
    except (Refused, httpx.HTTPError, OSError, KeyError, TypeError, ValueError, tarfile.TarError) as exc:
        print(f"Not updated: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
