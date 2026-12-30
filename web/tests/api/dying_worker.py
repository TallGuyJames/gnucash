"""The real engine worker, which fails on the scheduled transaction called "Breaks".

<book>.mode says how: "before" dies before anything is saved, "after" dies when it is saved but
not yet answered, "fault" fails in the engine. With no such file everything works.
"""

import os
from pathlib import Path

from web.engine import planning, worker


class Pipe:
    """Passes everything on, but can die instead of answering."""

    def __init__(self, conn):
        self.conn, self.dies = conn, False

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def send(self, message):
        if self.dies:
            os._exit(9)
        self.conn.send(message)


def main(conn, book):
    pipe, mode, process = Pipe(conn), Path(f"{book}.mode"), planning.process

    def breaking(opened, sx, through, choices):
        how = mode.read_text() if mode.exists() else ""
        breaks = planning.read_scheduled(opened, sx)["name"] == "Breaks"
        if breaks and how:
            with open(f"{book}.tries", "a") as tries:
                tries.write(how + "\n")
            if how == "fault":
                raise RuntimeError("private detail")
            if how == "before":
                process(opened, sx, through, choices)
                os._exit(9)
            pipe.dies = True
        return process(opened, sx, through, choices)

    planning.process = breaking
    worker.main(pipe, book)
