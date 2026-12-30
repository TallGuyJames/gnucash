"""Engine functions that the Python bindings do not export, called in the same library."""
import ctypes

from gnucash import gnucash_core_c  # noqa: F401  (loads the library)

_engine = ctypes.CDLL("libgnc-engine.so")  # already loaded, so found by soname


def _declare(name, result, *args):
    function = getattr(_engine, name)
    function.restype, function.argtypes = result, args
    return function


_ptr = ctypes.c_void_p
_set_guid = _declare("qof_instance_set_guid", None, _ptr, ctypes.c_char_p)
_sx_users = _declare("gnc_sx_get_sxes_referencing_account", _ptr, _ptr, _ptr)
_referrers = _declare("qof_instance_get_referring_object_list", _ptr, _ptr)
disable_transaction_log = _declare("xaccLogDisable", None)
_mark_dirty = _declare("qof_book_mark_session_dirty", None, _ptr)


def pointer(obj):
    """Address of the C object behind a wrapper or a raw SWIG pointer."""
    return int(getattr(obj, "instance", obj))


def mark_unsaved(qof_book):
    """Make the next save write a new book out in full."""
    _mark_dirty(pointer(qof_book))


def set_guid(obj, guid_hex):
    """Give a newly made object a chosen GUID, as the file loaders do."""
    _set_guid(pointer(obj), bytes.fromhex(guid_hex))


def account_is_referenced(qof_book, account):
    """True if a scheduled transaction, budget, tax table or similar uses the account."""
    return bool(_sx_users(pointer(qof_book), pointer(account))
                or _referrers(pointer(account)))
