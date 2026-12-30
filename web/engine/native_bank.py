"""Engine functions for reconciling and importing that take or return lists.

The bindings export the names, but cannot pass a list of words or read a GError.
"""
import ctypes
from ctypes import POINTER, byref, c_char_p, c_double, c_int64, c_uint, c_void_p

from .native import _declare, _engine, _ptr, pointer

_app = ctypes.CDLL("libgnc-app-utils.so")
_glib = ctypes.CDLL("libglib-2.0.so.0")


class _Numeric(ctypes.Structure):
    _fields_ = [("num", c_int64), ("denom", c_int64)]


class _List(ctypes.Structure):
    pass


_List._fields_ = [("data", c_void_p), ("next", POINTER(_List)), ("prev", POINTER(_List))]

_prepend = _declare("g_list_prepend", _ptr, _ptr, _ptr, library=_glib)
_free_list = _declare("g_list_free", None, _ptr, library=_glib)
_clear_error = _declare("g_clear_error", None, _ptr, library=_glib)
_autoclear = _declare("gnc_account_get_autoclear_splits", POINTER(_List), _ptr, _Numeric,
                      c_int64, POINTER(c_void_p), c_double, library=_app)
_get_guid = _declare("qof_instance_get_guid", _ptr, _ptr)
_set_dirty = _declare("qof_instance_set_dirty", None, _ptr)
_imap_find = _declare("gnc_account_imap_find_account_bayes", _ptr, _ptr, _ptr)
_imap_add = _declare("gnc_account_imap_add_account_bayes", None, _ptr, _ptr, _ptr)
_set_kvp = _engine.qof_instance_set_kvp  # variable arguments: the fixed ones come first
_set_kvp.restype, _set_kvp.argtypes = None, [_ptr, _ptr, c_uint]


def guid(address):
    return ctypes.string_at(_get_guid(address), 16).hex()


def autoclear(account, balance, end, seconds):
    """GUIDs of the only set of uncleared splits, up to the time `end`, that brings the
    cleared balance to `balance`. None if there is no such set, or more than one."""
    error = c_void_p()
    found = _autoclear(pointer(account), _Numeric(balance.num(), balance.denom()), end,
                       byref(error), seconds)
    if error:
        _clear_error(byref(error))
        return None
    guids, node = [], found
    while node:
        guids.append(guid(node.contents.data))
        node = node.contents.next
    _free_list(ctypes.cast(found, c_void_p))
    return guids


class _Words:
    """A GList of strings, for as long as the block lasts."""

    def __init__(self, words):
        self.kept = [c_char_p(word.encode()) for word in words]  # must outlive the list

    def __enter__(self):
        self.head = None
        for word in reversed(self.kept):
            self.head = _prepend(self.head, ctypes.cast(word, c_void_p))
        return self.head

    def __exit__(self, *_):
        _free_list(self.head)


def suggest_account(account, words):
    """GUID of the account the engine's import matcher has learned for these words."""
    with _Words(words) as head:
        found = _imap_find(pointer(account), head)
    return guid(found) if found else None


def learn_account(account, words, other):
    with _Words(words) as head:
        _imap_add(pointer(account), head, pointer(other))


def forget_reconcile_date(account):
    """There is a setter for this but nothing that clears it. Call it inside an edit."""
    _set_kvp(pointer(account), None, 2, c_char_p(b"reconcile-info"), c_char_p(b"last-date"))
    _set_dirty(pointer(account))


