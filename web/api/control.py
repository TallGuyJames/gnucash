"""A private way in for this machine: health checks and the daily job.

    python3 -m web.api.control check       is the server up, and does the engine answer?
    python3 -m web.api.control maintain    run the daily maintenance

The running server does the work, so the book is never opened twice. It listens on a Unix
socket in GNCWEB_DATA. Only the service user and root can connect, and nothing that comes
through the web server can reach it.
"""

import asyncio
import json
import logging
import os
import socket
import struct
import sys
import time
import urllib.request
from pathlib import Path

NAME = "control.sock"
log = logging.getLogger("gncweb.control")


def _open(data: Path, use) -> None:
    """Bind or connect. Going through a directory handle avoids the 107 character limit on
    socket paths."""
    folder = os.open(data, os.O_PATH | os.O_DIRECTORY)
    try:
        use(f"/proc/self/fd/{folder}/{NAME}")
    finally:
        os.close(folder)


class Control:
    def __init__(self, data: Path, commands: dict):
        self.data, self.commands = data, commands
        self.server = None

    async def start(self) -> None:
        (self.data / NAME).unlink(missing_ok=True)  # Left by a crash. app.lock proves it is ours.
        listener = socket.socket(socket.AF_UNIX)
        _open(self.data, listener.bind)
        (self.data / NAME).chmod(0o600)
        self.server = await asyncio.start_unix_server(self._answer, sock=listener, limit=1024)

    async def close(self) -> None:
        if self.server:
            self.server.close()
        (self.data / NAME).unlink(missing_ok=True)

    async def _answer(self, reader, writer) -> None:
        try:
            peer = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            if struct.unpack("3i", peer)[1] not in (0, os.geteuid()):
                return
            name = (await asyncio.wait_for(reader.readline(), 5)).decode().strip()
            if name not in self.commands:
                reply = {"ok": False, "error": "Unknown command."}
            else:
                reply = await self.commands[name]()
            writer.write(json.dumps(reply).encode())
            await writer.drain()
        except (OSError, ValueError, TimeoutError) as exc:
            log.warning("A control request failed: %s", exc)
        except Exception:
            log.exception("A control request failed")
        finally:
            writer.close()


def _wait_for_server(data: Path, seconds: float) -> None:
    """After a restart of the machine the daily job may start before the server has opened the book."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                return _open(data, conn.connect)
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(0.5)


def ask(data: Path, command: str, timeout: float) -> dict:
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(timeout)
        _open(data, conn.connect)
        conn.sendall(command.encode() + b"\n")
        reply = b"".join(iter(lambda: conn.recv(65536), b""))
    return json.loads(reply) if reply else {"ok": False, "error": "No answer. See the server's log."}


def _check_web() -> None:
    host = os.environ.get("GNCWEB_BIND") or "127.0.0.1"
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    host = f"[{host}]" if ":" in host else host
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    # Every other address needs a sign-in.
    opener.open(f"http://{host}:{os.environ.get('GNCWEB_PORT') or 8000}/healthz", timeout=10).close()


def main() -> int:
    if sys.argv[1:] not in (["check"], ["maintain"]):
        sys.exit("Use: python3 -m web.api.control check|maintain")
    command = sys.argv[1]
    try:
        if command == "maintain":
            _wait_for_server(Path(os.environ["GNCWEB_DATA"]), float(os.environ.get("GNCWEB_START_TIMEOUT") or 120))
        reply = ask(Path(os.environ["GNCWEB_DATA"]), command, 60 if command == "check" else 900)
        if command == "check":
            _check_web()
    except KeyError:
        sys.exit("GNCWEB_DATA is required.")
    except (OSError, ValueError) as exc:  # URLError is an OSError.
        sys.exit(f"The server did not answer: {exc}")
    print(json.dumps(reply, ensure_ascii=False))
    return 0 if reply["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
