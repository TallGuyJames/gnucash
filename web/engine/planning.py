"""Python side of planning.cpp: scheduled transactions, budgets and lots."""
import ctypes
import datetime
import functools
import os
from pathlib import Path

import gnucash
from gnucash import GncNumeric

from . import native

_ptr, _long, _obj = ctypes.c_void_p, ctypes.c_long, ctypes.py_object
# PyDLL keeps Python's lock held, because these functions build Python objects.
_library = ctypes.PyDLL(native._extra._name)


def _declare(name, result, *args):
    function = getattr(_library, name)
    function.restype, function.argtypes = result, args
    return function


_start_guile = _declare("gncweb_start_guile", None)
_sx_list = _declare("gncweb_sx_list", _obj, _ptr)
_sx_read = _declare("gncweb_sx_read", _obj, _ptr, _ptr)
_sx_write = _declare("gncweb_sx_write", _obj, _ptr, _ptr, ctypes.c_char_p, _obj)
_sx_postponed = _declare("gncweb_sx_postponed", _obj, _ptr)
_schedule_dates = _declare("gncweb_schedule_dates", _obj, _obj, _long, ctypes.c_int)
_sx_delete = _declare("gncweb_sx_delete", None, _ptr, _ptr)
_sx_instances = _declare("gncweb_sx_instances", _obj, _ptr, _long)
_sx_process = _declare("gncweb_sx_process", _obj, _ptr, _ptr, _long, _obj)
_budget_list = _declare("gncweb_budget_list", _obj, _ptr)
_budget_read = _declare("gncweb_budget_read", _obj, _ptr)
_budget_write = _declare("gncweb_budget_write", _obj, _ptr, _ptr, _ptr, ctypes.c_char_p, _obj)
_budget_compare = _declare("gncweb_budget_compare", _obj, _ptr, _ptr)
_budget_history = _declare("gncweb_budget_history", _obj, _ptr, _ptr, _long)

_sx_name = native._declare("xaccSchedXactionGetName", ctypes.c_char_p, _ptr)
_budget_destroy = native._declare("gnc_budget_destroy", None, _ptr)
_use_feature = native._declare("gnc_features_set_used", None, _ptr, ctypes.c_char_p)
_assign_lots = native._declare("xaccAccountAssignLots", None, _ptr)
_split_gain = native._declare("xaccSplitComputeCapGains", None, _ptr, _ptr)
_get_guid = native._declare("qof_instance_get_guid", _ptr, _ptr)
_entered = native._declare("xaccTransRetDateEntered", ctypes.c_int64, _ptr)
_neutral_time = native._declare("gnc_dmy2time64_neutral", ctypes.c_int64, *[ctypes.c_int] * 3)

REMINDER = 3  # SX_INSTANCE_STATE_REMINDER: not due yet


def day_number(date):
    return date.toordinal() if date else 0


def day_text(number):
    return datetime.date.fromordinal(number).isoformat() if number else None


def numeric(pair):
    return GncNumeric(*pair)


address = native.pointer


def guid_of(obj):
    return ctypes.string_at(_get_guid(address(obj)), 16).hex()


def pair(value):
    return value.num(), value.denom()


def day_time(date):
    """The time of day at which the engine files a date: 10:59 UTC."""
    return _neutral_time(date.day, date.month, date.year)


def entered(transaction):
    """When it was entered, in seconds: local time repeats an hour each autumn."""
    return _entered(address(transaction))


@functools.cache
def _guile():
    """Start Guile once, with the engine's own Scheme files on its path."""
    prefix = Path(gnucash.__file__).parents[4]
    os.environ["GUILE_LOAD_PATH"] = str(prefix / "share/guile/site/3.0")
    os.environ["GUILE_LOAD_COMPILED_PATH"] = ":".join(
        map(str, prefix.glob("lib/**/guile/3.0/site-ccache")))
    os.environ["GUILE_AUTO_COMPILE"] = "0"
    _start_guile()


def _session(book):
    _guile()
    return native.pointer(book.session)


def _guid(guid_hex):
    return bytes.fromhex(guid_hex) if guid_hex else None


def scheduled(book):
    return _sx_list(native.pointer(book.qof))


def read_scheduled(book, sx):
    return _sx_read(_session(book), sx)


def postponed(book):
    """Dates put off in the desktop program, which a SQLite book cannot hold."""
    return [{"name": (_sx_name(sx) or b"").decode(errors="replace"), "date": day_text(day)}
            for sx in scheduled(book) for day in _sx_postponed(sx)]


def schedule_dates(schedule, after, count):
    """The engine's words for a schedule, and its next dates after a day number."""
    return _schedule_dates(schedule, after, count)


def write_scheduled(book, sx, fields, guid=None):
    return _sx_write(_session(book), sx, _guid(guid), fields)


def delete_scheduled(book, sx):
    _sx_delete(native.pointer(book.qof), sx)


def instances(book, through):
    return _sx_instances(_session(book), day_number(through))


def process(book, sx, through, choices):
    return _sx_process(_session(book), sx, day_number(through), choices)


def budgets(book):
    return _budget_list(native.pointer(book.qof))


read_budget = _budget_read
delete_budget = _budget_destroy


def write_budget(book, budget, fields, source=None, guid=None):
    made = _budget_write(native.pointer(book.qof), budget, source, _guid(guid), fields)
    # Without this mark the signs would be turned round when the book is next opened.
    _use_feature(native.pointer(book.qof), b"Use natural signs in budget amounts")
    return made


def compare_budget(budget, account):
    return _budget_compare(budget, native.pointer(account))


def budget_history(budget, account, start):
    return _budget_history(budget, native.pointer(account), day_number(start))


def match_sales(account):
    """Match every sale with the oldest shares. This can divide a sale into several splits."""
    _assign_lots(address(account))


def record_gain(sale, gain_account):
    """Record what one matched sale gained. Doing this for a whole lot instead would also
    work out its earlier sales again, and after a stock split they can come out some cents
    different."""
    _split_gain(address(sale), address(gain_account))
