class OpError(Exception):
    """A request that was refused. Nothing in the book has changed."""

    def __init__(self, code, message, field=None):
        super().__init__(message)
        self.code, self.message, self.field = code, message, field

    def as_dict(self):
        return {"code": self.code, "message": self.message, "field": self.field}


class EngineFault(Exception):
    """The engine failed part way. The process must restart from the saved book."""


class BookLocked(Exception):
    """Another program has the book open, or a lock could not be proven stale."""


def invalid(message, field=None):
    return OpError("invalid", message, field)


def not_found(what):
    return OpError("not_found", f"That {what} does not exist.")


def conflict(message, field=None):
    return OpError("conflict", message, field)
