"""Turns a finished HTML page into a PDF with WeasyPrint, in a short-lived process.

Run as a script it is that process: HTML in, PDF out. It uses Debian's own Python, because
WeasyPrint is a system package (it needs Pango; no GTK). The page may load nothing at all,
neither from the network nor from this machine.
"""

import asyncio
import logging
import sys
import tempfile

TIMEOUT = 60  # seconds
MEMORY = 1024 * 1024 * 1024  # bytes of address space


def _refuse(url, *_, **__):
    raise ValueError("a printed page may not load anything")


def main() -> None:
    from weasyprint import HTML

    page = HTML(string=sys.stdin.buffer.read().decode(), url_fetcher=_refuse, base_url=None)
    sys.stdout.buffer.write(page.write_pdf())


async def to_pdf(html: str) -> bytes:
    from .errors import ApiError

    with tempfile.TemporaryDirectory(prefix="gncweb-pdf-") as folder:
        process = await asyncio.create_subprocess_exec(
            "prlimit", f"--as={MEMORY}", f"--cpu={int(TIMEOUT) + 5}", "--core=0",
            "/usr/bin/python3", "-I", __file__,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": folder, "TMPDIR": folder},
            cwd=folder,
        )  # fmt: skip
        try:
            pdf, problem = await asyncio.wait_for(process.communicate(html.encode()), TIMEOUT)
        except TimeoutError:
            raise ApiError("unavailable", "The PDF took too long. Try again shortly.") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode or not pdf.startswith(b"%PDF-"):
        logging.getLogger("gncweb.pdf").error("PDF failed: %s", problem.decode("utf-8", "replace")[-2000:])
        raise ApiError("engine", "The PDF could not be made.")
    return pdf


if __name__ == "__main__":
    main()
