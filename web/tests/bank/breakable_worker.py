"""The real worker, made to fail while it saves an import or a reconciliation. The file BOOK.fail says how."""
import os
from pathlib import Path


def main(connection, path, create=False):
    from web.engine import native_bank, registry, worker
    order = Path(f"{path}.fail")
    learn, call = native_bank.learn_account, registry.call

    def failing_learn(*args):  # runs after the rows are added and before they are saved
        how = order.read_text() if order.exists() else ""
        if how == "die":
            order.unlink()
            os._exit(9)
        if how == "fault":
            raise RuntimeError("engine trouble")
        return learn(*args)

    def failing_call(book, name, args, user=None):
        result = call(book, name, args, user)
        if name in ("import.confirm", "reconcile.finish") and order.exists() and order.read_text() == "die after saving":
            order.unlink()
            os._exit(9)
        return result
    native_bank.learn_account, registry.call = failing_learn, failing_call
    worker.main(connection, path, create)
