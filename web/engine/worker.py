"""The one process that holds the book open for writing.

Requests arrive on a pipe as dicts and are answered in order:
    {"id", "op", "args", "user"} -> {"id", "ok": True, "result"}
                                 or {"id", "ok": False, "error": {"code", "message", "field"}}
The first message out, before any request, is {"ready": True, "writes"} or
{"ready": False, "error"}. "writes" names every operation that may change the book.
Send None, close the pipe, or send SIGTERM to stop it cleanly.
"""
import logging
import multiprocessing
import os
import signal

log = logging.getLogger("gncweb.worker")

EXIT_FAULT = 70  # the engine failed during a write, so memory may not match the saved book


def start(path, create=False):
    """Start a worker. Returns (process, connection); read the ready message first.

    With create=True, a missing book is created. Its default currency is GNCWEB_CURRENCY,
    or USD, until it has accounts.
    """
    context = multiprocessing.get_context("spawn")
    ours, theirs = context.Pipe()
    process = context.Process(target=main, args=(theirs, path, create), daemon=True,
                              name="gncweb-worker")
    process.start()
    theirs.close()
    return process, ours


def main(connection, path, create=False):
    from . import registry
    from .book import Book, is_sqlite
    from .errors import BookLocked, OpError

    stopping = []
    # Only set a flag: stopping in the middle of an edit could lose half of it.
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        ops = registry.load_ops()
        if create and not os.path.exists(path):
            book = Book.create(path)
        elif os.path.exists(path) and not is_sqlite(path):
            raise ValueError("The book must be a GnuCash SQLite file. Convert it first.")
        else:
            book = Book.open(path)
    except Exception as error:
        log.exception("could not open the book")
        message = (str(error) if isinstance(error, (BookLocked, ValueError))
                   else "The book could not be opened.")
        connection.send({"ready": False, "error": {
            "code": "unavailable", "message": message, "field": None}})
        return
    connection.send({"ready": True, "writes": [name for name in ops if registry.is_write(name)]})

    while not stopping:
        try:
            if not connection.poll(0.5):
                continue
            request = connection.recv()
        except (EOFError, OSError):
            break
        if request is None:
            break
        reply, fault = {"id": request.get("id")}, False
        name = request.get("op")
        try:
            result = registry.call(book, name, request.get("args") or {},
                                   request.get("user"))
            reply |= {"ok": True, "result": result}
        except OpError as error:
            reply |= {"ok": False, "error": error.as_dict()}
        except Exception:
            log.exception("operation %s failed", name)
            fault = registry.is_write(name)
            reply |= {"ok": False, "error": {
                "code": "engine", "field": None,
                "message": "The accounting engine could not complete this request."}}
        try:
            connection.send(reply)
        except OSError:
            if not fault:
                break
        if fault:
            os._exit(EXIT_FAULT)  # leaves a lock naming this dead PID, cleared on restart
    book.close()
