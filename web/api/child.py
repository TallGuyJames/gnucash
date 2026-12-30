"""Short-lived child processes for work on files that people upload."""

import asyncio
import json
import os
import sys
from pathlib import Path

from .errors import ApiError

READER = Path(__file__).resolve().parent.parent / "importers" / "child.py"
FAILED = "This file could not be read. It may be damaged or too large."

_two_at_once = asyncio.Semaphore(2)


async def _run(*args: str, data: bytes | None, env: dict, timeout: float, stderr: int | None = None) -> dict:
    async with _two_at_once:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            *args,
            stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=stderr,
            env=env,
        )
        try:
            out, _ = await asyncio.wait_for(process.communicate(data), timeout)
        except TimeoutError:
            out = b""
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode != 0 or not out:
        raise ApiError("invalid", FAILED, "file")
    result = json.loads(out)
    if "error" in result:
        raise ApiError("invalid", result["error"], "file")
    return result


async def read_statement(data: bytes, options: dict) -> dict:
    return await _run("-I", str(READER), json.dumps({"options": options}), data=data, env={}, timeout=40, stderr=asyncio.subprocess.DEVNULL)


async def convert_book(action: str, source: Path, target: Path) -> dict:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GNCWEB_")}
    env["TMPDIR"] = str(target.parent)  # So that its working copies go when that folder does.
    # What the engine prints goes to the server's own log.
    return await _run("-m", "web.engine.convert", action, str(source), str(target), data=None, env=env, timeout=600)
