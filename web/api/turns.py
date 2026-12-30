"""Lets one long job run at a time, so that several cannot crowd out everybody else."""

import asyncio
from contextlib import asynccontextmanager

from .errors import ApiError


class Turns:
    def __init__(self, busy: str, waiting: int = 4):
        self.busy, self.most = busy, waiting + 1
        self.lock = asyncio.Lock()
        self.asked = 0

    @asynccontextmanager
    async def turn(self):
        if self.asked >= self.most:
            raise ApiError("unavailable", self.busy)
        self.asked += 1
        try:
            async with self.lock:
                yield
        finally:
            self.asked -= 1
