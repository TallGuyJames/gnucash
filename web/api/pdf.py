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

# The report's own style is for a screen. On paper, text must wrap rather than push the amounts
# off the page, and the lines must follow the addresses instead of starting on the next page.
# Fixed columns also keep the time down: fitting them to one endless word takes minutes.
STYLE = """
@page { @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8pt; color: #555 } }
* { box-sizing: border-box }
table { table-layout: fixed; width: 100% }
td { overflow-wrap: break-word }
.main-table > table > tbody > tr { break-inside: auto !important }
.main-table > table > tbody > tr > td { padding: 4px 0 }
.div-align-right { float: none; text-align: right }
.invoice-title { font-size: 20pt; font-weight: bold; margin-bottom: 10px; overflow-wrap: break-word }
.invoice-in-progress { font-size: 12pt; font-weight: bold }
.invoice-details-table td:first-child { width: 65% }
.invoice-print-date { display: none }
.client-name, .company-table tr:first-child td { font-weight: bold }
.entries-table { margin-top: 14px }
.entries-table * { border-style: none }
.entries-table th { background: #eee; font-size: 8pt; text-align: left; white-space: nowrap }
.entries-table th, .entries-table td { padding: 5px; border-bottom: 1px solid #bbb }
.entries-table td:first-child { white-space: nowrap }
.entries-table td.total-label-cell, .entries-table td.total-number-cell { font-size: 11pt }
.entries-table th:nth-child(1) { width: 12% }
.entries-table th:nth-child(2) { width: 26% }
.entries-table th:nth-child(3) { width: 9% }
.entries-table th:nth-child(4) { width: 10%; text-align: right }
.entries-table th:nth-child(5) { width: 12%; text-align: right }
.entries-table th:nth-child(6) { width: 10%; text-align: right }
.entries-table th:nth-child(7) { width: 8% }
.entries-table th:nth-child(8) { width: 13%; text-align: right }
.invoice-notes { margin-top: 12px; overflow-wrap: break-word }
"""


def _refuse(url, *_, **__):
    raise ValueError("a printed page may not load anything")


def main() -> None:
    from weasyprint import HTML

    text = sys.stdin.buffer.read().decode()
    # After the page's own style, so that this one wins. All text in the page is escaped.
    text = text.replace("</head>", f"<style>{STYLE}</style></head>", 1)
    page = HTML(string=text, url_fetcher=_refuse, base_url=None)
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
        logging.getLogger("gncweb.pdf").error(
            "PDF failed (%s): %s", process.returncode, problem.decode("utf-8", "replace")[-2000:]
        )
        raise ApiError("engine", "The PDF could not be made.")
    return pdf


if __name__ == "__main__":
    main()
