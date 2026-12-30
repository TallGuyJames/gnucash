"""Makes PDFs with WeasyPrint and cleans pictures with Pillow, each in a short-lived process.

Run as a script it is that process: `pdf` or `picture` as the argument, bytes in, bytes out.
It uses Debian's own Python, because WeasyPrint is a system package (it needs Pango; no GTK).
A page may load nothing from the network or this machine. The only picture it can show is the
logo sent with it.
"""

import asyncio
import io
import logging
import os
import signal
import struct
import sys
import tempfile

TIMEOUT = 60  # seconds
MEMORY = 1024 * 1024 * 1024  # bytes of address space
log = logging.getLogger("gncweb.pdf")
LOGO = "logo:"  # the address a page uses for the logo
MAX_PIXELS = 25_000_000
LOGO_SIZE = (1200, 600)  # sharp at the size it is printed
REFUSED = 3  # exit status for a picture that cannot be used


def make_pdf(data: bytes) -> bytes:
    from weasyprint import HTML

    size = struct.unpack(">Q", data[:8])[0]
    logo, html = data[8 : 8 + size], data[8 + size :]

    def fetch(url, *_, **__):
        if url == LOGO and logo:
            return {"string": logo, "mime_type": "image/png"}
        raise ValueError("a printed page may not load anything")

    return HTML(string=html.decode(), url_fetcher=fetch, base_url=None).write_pdf()


def clean_picture(data: bytes) -> bytes:
    """Decode a PNG or JPEG and draw it afresh, so that nothing else in the file survives."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG")) as picture:
            if picture.width * picture.height > MAX_PIXELS:  # Read from the header, before decoding.
                raise ValueError("too many pixels")
            picture = ImageOps.exif_transpose(picture)
            clear = picture.mode in ("LA", "PA", "RGBA") or "transparency" in picture.info
            picture = picture.convert("RGBA" if clear else "RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        sys.exit(REFUSED)
    picture.thumbnail(LOGO_SIZE)
    fresh = Image.new(picture.mode, picture.size)
    fresh.paste(picture)
    out = io.BytesIO()
    fresh.save(out, "PNG", optimize=True)
    return out.getvalue()


async def _run(job: str, data: bytes) -> tuple[int, bytes]:
    from .errors import ApiError

    with tempfile.TemporaryDirectory(prefix="gncweb-pdf-") as folder:
        process = await asyncio.create_subprocess_exec(
            "prlimit", f"--as={MEMORY}", f"--cpu={int(TIMEOUT) + 5}", "--core=0",
            "/usr/bin/python3", "-I", __file__, job,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": folder, "TMPDIR": folder},
            cwd=folder,
        )  # fmt: skip
        try:
            result, problem = await asyncio.wait_for(process.communicate(data), TIMEOUT)
        except TimeoutError:
            log.error("%s stopped after %s seconds, with %s bytes to work on", job, TIMEOUT, len(data))
            raise ApiError("unavailable", "This took too long. Try again shortly.") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    status = process.returncode
    if status and (job, status) != ("picture", REFUSED):
        # A process that the system kills, usually for want of memory, leaves no words of its own.
        reason = f"killed by {signal.Signals(-status).name}" if status < 0 else f"status {status}"
        said = problem.decode("utf-8", "replace").strip()[-2000:] or "no message"
        log.error("%s failed (%s, %s bytes to work on): %s", job, reason, len(data), said)
    return status, result


async def to_pdf(html: str, logo: bytes = b"") -> bytes:
    from .errors import ApiError

    status, pdf = await _run("pdf", struct.pack(">Q", len(logo)) + logo + html.encode())
    if not status and not pdf.startswith(b"%PDF-"):
        log.error("pdf gave %s bytes that are not a PDF", len(pdf))
    if status or not pdf.startswith(b"%PDF-"):
        raise ApiError("engine", "The PDF could not be made. Try again shortly.")
    return pdf


async def to_logo(data: bytes) -> dict:
    """{png, width, height}, made from an uploaded PNG or JPEG."""
    from .errors import ApiError

    status, png = await _run("picture", data)
    if status == REFUSED:
        raise ApiError("invalid", "Choose a PNG or JPEG picture of ordinary size.", "file")
    if status:
        raise ApiError("engine", "The picture could not be read.")
    width, height = struct.unpack(">II", png[16:24])  # A PNG always starts with its size.
    return {"png": png, "width": width, "height": height}


if __name__ == "__main__":
    job = {"pdf": make_pdf, "picture": clean_picture}[sys.argv[1]]
    sys.stdout.buffer.write(job(sys.stdin.buffer.read()))
    sys.stdout.buffer.flush()
    os._exit(0)  # Pango's font thread may still run, and crashes if an ordinary exit unloads its library.
