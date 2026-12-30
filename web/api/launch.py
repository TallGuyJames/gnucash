"""Runs in the worker process. Kept apart so the API never imports the engine."""

import importlib


def run(target: str, conn, book: str) -> None:
    module, function = target.split(":")
    getattr(importlib.import_module(module), function)(conn, book)
