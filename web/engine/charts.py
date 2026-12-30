"""Starter charts of accounts, read by the engine's own example-account loader."""
import ctypes
import functools
from pathlib import Path

import gnucash
from gnucash import gnucash_core_c as c

from . import native
from .ops_accounts import SECURITIES, TYPES

FOLDERS = (Path(gnucash.__file__).parents[4] / "share/gnucash/accounts/C",
           Path(__file__).parents[1] / "charts")
_TYPE_NAMES = {number: name for name, number in TYPES.items()}

_ptr, _text = ctypes.c_void_p, ctypes.c_char_p
_xml = ctypes.CDLL(str(Path(gnucash.__file__).parents[3] / "gnucash/libgncmod-backend-xml.so"))


class _Example(ctypes.Structure):  # GncExampleAccount in io-example-account.h
    _fields_ = [("title", _text), ("filename", _text), ("book", _ptr), ("root", _ptr),
                ("short", _text), ("long", _text), ("exclude", ctypes.c_int),
                ("selected", ctypes.c_int)]


_read = native._declare("gnc_read_example_account", ctypes.POINTER(_Example), _text, library=_xml)
_destroy = native._declare("gnc_destroy_example_account", None, ctypes.POINTER(_Example),
                           library=_xml)
_count = native._declare("gnc_account_n_children", ctypes.c_int, _ptr)
_child = native._declare("gnc_account_nth_child", _ptr, _ptr, ctypes.c_int)
_name = native._declare("xaccAccountGetName", _text, _ptr)
_type = native._declare("xaccAccountGetType", ctypes.c_int, _ptr)
_is_opening = native._declare("xaccAccountGetIsOpeningBalance", ctypes.c_int, _ptr)
_clone = native._declare("xaccCloneAccount", _ptr, _ptr, _ptr)
_begin_edit = native._declare("xaccAccountBeginEdit", None, _ptr)
_commit_edit = native._declare("xaccAccountCommitEdit", None, _ptr)
_set_commodity = native._declare("xaccAccountSetCommodity", None, _ptr, _ptr)
_append = native._declare("gnc_account_append_child", None, _ptr, _ptr)


def _children(account):
    return [_child(account, index) for index in range(_count(account))]


class _open:
    """The loaded chart, freed at the end. None if the file cannot be read."""

    def __init__(self, path):
        self.example = _read(str(path).encode())

    def __enter__(self):
        return self.example.contents if self.example and self.example.contents.root else None

    def __exit__(self, *_):
        if self.example:
            _destroy(self.example)
        native.disable_transaction_log()  # the loader may turn it back on


def _describe(path):
    accounts, complete = [], []

    def walk(parent, prefix):
        for account in _children(parent):
            name, number = prefix + _name(account).decode(), _type(account)
            accounts.append({"full_name": name, "type": _TYPE_NAMES.get(number)})
            complete.append(bool(_is_opening(account)))
            walk(account, name + c.gnc_get_account_separator_string())
    with _open(path) as chart:
        if chart is None:
            raise ValueError(f"{path.name} is not a chart of accounts")
        walk(chart.root, "")
        # Skip add-on charts, which have no opening balances account and are no use alone,
        # and any that need a security chosen for each account.
        securities = {_TYPE_NAMES[number] for number in SECURITIES} | {None}
        if not any(complete) or any(a["type"] in securities for a in accounts):
            return None
        return {"id": path.name.removeprefix("acctchrt_").removesuffix(".gnucash-xea"),
                "title": (chart.title or b"").decode().strip(),
                "short_description": (chart.short or b"").decode().strip(),
                "description": (chart.long or b"").decode().strip(),
                "accounts": accounts}


@functools.cache
def available():
    """{id: (path, description)} of the charts that make a whole set of books."""
    found = {}
    for folder in FOLDERS:
        for path in sorted(folder.glob("acctchrt_*.gnucash-xea")):
            chart = _describe(path)
            if chart:
                found[chart["id"]] = path, chart
    return found


def copy_into(book, path, currency):
    """Add every account of the chart to the book, all in one currency."""
    target, commodity = native.pointer(book.qof), native.pointer(currency)

    def copy(source, parent):
        for old in _children(source):
            new = _clone(old, target)
            _begin_edit(new)
            _set_commodity(new, commodity)
            _append(parent, new)
            _commit_edit(new)
            copy(old, new)
    with _open(path) as chart:
        copy(chart.root, native.pointer(book.root))
