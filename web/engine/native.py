"""Engine functions that the Python bindings do not export, called in the same library."""
import ctypes
from pathlib import Path

import gnucash

_engine = ctypes.CDLL("libgnc-engine.so")  # already loaded, so found by soname

# Our own addition, installed beside the engine: see sql_transaction.cpp.
_extra = ctypes.CDLL(str(Path(gnucash.__file__).parents[3] / "libgncweb.so"))


def _declare(name, result, *args, library=_engine):
    """A C function with its types. Everyone who uses one library object gets the same function
    object, so a second, different declaration would quietly change the first."""
    function = getattr(library, name)
    before = function.restype, function.argtypes
    if before[1] is not None and before != (result, args):
        raise TypeError(f"{name} is already declared as {before}, not {(result, args)}")
    function.restype, function.argtypes = result, args
    return function


_ptr = ctypes.c_void_p
_set_guid = _declare("qof_instance_set_guid", None, _ptr, ctypes.c_char_p)
_sx_users = _declare("gnc_sx_get_sxes_referencing_account", _ptr, _ptr, _ptr)
_referrers = _declare("qof_instance_get_referring_object_list", _ptr, _ptr)
disable_transaction_log = _declare("xaccLogDisable", None)
_collection = _declare("qof_book_get_collection", _ptr, _ptr, ctypes.c_char_p)
_count = _declare("qof_collection_count", ctypes.c_uint, _ptr)
_mark_dirty = _declare("qof_book_mark_session_dirty", None, _ptr)
_get_text = _declare("qof_book_get_string_option", ctypes.c_char_p, _ptr, ctypes.c_char_p)
_set_text = _declare("qof_book_set_string_option", None, _ptr, ctypes.c_char_p, ctypes.c_char_p)
_fix_budget_signs = _declare("gnc_maybe_scrub_all_budget_signs", ctypes.c_int, _ptr)
_sort_dirty = _declare("gnc_account_set_sort_dirty", None, _ptr)
_sort_splits = _declare("xaccAccountSortSplits", None, _ptr, ctypes.c_int)
_recompute = _declare("xaccAccountRecomputeBalance", None, _ptr)
_begin, _commit, _rollback, _begin_loading = (
    _declare(name, ctypes.c_bool, _ptr, library=_extra)
    for name in ("gncweb_begin", "gncweb_commit", "gncweb_rollback", "gncweb_begin_loading"))
_writes = _declare("gncweb_writes", ctypes.c_int, _ptr, library=_extra)
_loaded = _declare("gncweb_loaded", ctypes.c_bool, _ptr, library=_extra)
_unsaved = _declare("gncweb_unsaved", ctypes.c_char_p, _ptr, library=_extra)

# The engine rolls back an object it could not save, and says so only through this callback.
_failures = []
_OnFailure = ctypes.CFUNCTYPE(None, _ptr, ctypes.c_int)
_on_failure = _OnFailure(lambda _, code: _failures.append(code))  # must stay referenced
_declare("gnc_engine_add_commit_error_callback", None, _OnFailure, _ptr)(_on_failure, None)


def take_failures():
    """Error codes of saves that failed since the last call."""
    codes = list(_failures)
    _failures.clear()
    return codes


def begin(qof_book):
    return _begin(pointer(qof_book))


def commit(qof_book):
    return _commit(pointer(qof_book))


def rollback(qof_book):
    return _rollback(pointer(qof_book))


def begin_loading(session):
    """Undo with `rollback`, keep with `commit`, or just end the session: nothing is kept then."""
    return _begin_loading(pointer(session))


def writes(qof_book):
    """How many times the open transaction has written, or tried to. -1 if anything failed."""
    return _writes(pointer(qof_book))


def stop_when_out_of_memory():
    """For a process that reads XML. libxml2 would hand the engine a tree with parts missing, and
    the book would be saved without them. GLib's functions end the process instead."""
    # Found through the library that uses it, so whatever its version is.
    reader = ctypes.CDLL(str(Path(gnucash.__file__).parents[3] / "gnucash/libgncmod-backend-xml.so"))
    setup = _declare("xmlMemSetup", ctypes.c_int, _ptr, _ptr, _ptr, _ptr, library=reader)
    setup(*(ctypes.cast(getattr(_engine, name), _ptr)
            for name in ("g_free", "g_malloc", "g_realloc", "g_strdup")))


def loaded(qof_book):
    """Close the edits that reading a book left open, and wait for other writers from now on."""
    return _loaded(pointer(qof_book))


def unsaved(qof_book):
    """Type of an object changed in memory but not saved, or None."""
    found = _unsaved(pointer(qof_book))
    return found and found.decode()


def count(qof_book, kind):
    """How many objects of a type are in memory."""
    return _count(_collection(pointer(qof_book), kind))


def pointer(obj):
    """Address of the C object behind a wrapper or a raw SWIG pointer."""
    return int(getattr(obj, "instance", obj))


def mark_unsaved(qof_book):
    """Make the next save write a new book out in full."""
    _mark_dirty(pointer(qof_book))


def get_book_text(qof_book, name):
    """A text setting kept in the book, or an empty string."""
    return (_get_text(pointer(qof_book), name.encode()) or b"").decode()


def set_book_text(qof_book, name, value):
    _set_text(pointer(qof_book), name.encode(), value.encode())


def fix_budget_signs(qof_book):
    """Turn the signs of an older version's budgets round, as the desktop program does."""
    _fix_budget_signs(pointer(qof_book))


def sort_splits(account):
    """Put an account's splits in order again. After a change of a transaction's dates the
    engine otherwise does this only the next time the book is opened."""
    _sort_dirty(pointer(account))
    _sort_splits(pointer(account), True)
    _recompute(pointer(account))


def set_guid(obj, guid_hex):
    """Give a newly made object a chosen GUID, as the file loaders do."""
    _set_guid(pointer(obj), bytes.fromhex(guid_hex))


def account_is_referenced(qof_book, account):
    """True if a scheduled transaction, budget, tax table or similar uses the account."""
    return bool(_sx_users(pointer(qof_book), pointer(account))
                or _referrers(pointer(account)))
