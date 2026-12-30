"""Operation registry. Modules named ops_*.py in this package register themselves."""
import importlib
import inspect
import pkgutil

from .errors import OpError, invalid

_ops = {}


def op(name, write=True):
    """Register `def f(book, *, ...)`. Raise OpError only before changing anything.

    Say `write=False` for one that only reads. The API refuses to run any other except through
    its write path, which keeps the audit log, so a forgotten mark cannot hide a change."""
    def register(function):
        if name in _ops:
            raise RuntimeError(f"operation {name} is registered twice")
        _ops[name] = (function, inspect.signature(function), write)
        return function
    return register


def load_ops():
    package = importlib.import_module(__package__)
    for module in pkgutil.iter_modules(package.__path__):
        if module.name.startswith("ops_"):
            importlib.import_module(f"{__package__}.{module.name}")
    return _ops


def is_write(name):
    return name in _ops and _ops[name][2]


def call(book, name, args, user=None):
    if name not in _ops:
        raise invalid(f"Unknown operation: {name}")
    function, signature, write = _ops[name]
    if write and book.readonly:
        raise OpError("read_only", "This book is open for reading only.")
    try:
        signature.bind(book, **args)
    except TypeError as error:
        raise invalid(f"Wrong arguments for {name}: {error}") from None
    book.user = user
    if not write:
        return function(book, **args)
    with book.atomic():
        result = function(book, **args)
        if name.endswith(".delete"):
            book.remember_deleted(args["id"])
        return result
