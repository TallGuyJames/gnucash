"""Business functions of the engine that the Python bindings cannot call.

They take or return a GncOwner, a transaction by reference, or lists of plain C structs.
Everything here is libgnucash's own code, called in the library that is already loaded.
"""
import ctypes
import time
from ctypes import POINTER, c_char_p, c_int, c_int64, c_void_p
from fractions import Fraction

from gnucash import gnucash_core_c as c

from .native import _declare, pointer


class _Numeric(ctypes.Structure):
    _fields_ = [("num", c_int64), ("denom", c_int64)]


class _Owner(ctypes.Structure):
    _fields_ = [("type", c_int), ("owner", c_void_p), ("temp", c_void_p)]


class _List(ctypes.Structure):
    pass


_List._fields_ = [("data", c_void_p), ("next", POINTER(_List)), ("prev", POINTER(_List))]


class _GValue(ctypes.Structure):
    _fields_ = [("type", ctypes.c_size_t), ("data", c_int64 * 2)]


class _AccountValue(ctypes.Structure):
    _fields_ = [("account", c_void_p), ("value", _Numeric)]


_get_guid = _declare("qof_instance_get_guid", c_void_p, c_void_p)
_set_dirty = _declare("qof_instance_set_dirty", None, c_void_p)
_mark_clean = _declare("qof_instance_mark_clean", None, c_void_p)
_neutral_time = _declare("gnc_dmy2time64_neutral", c_int64, c_int, c_int, c_int)
_owner_from_lot = _declare("gncOwnerGetOwnerFromLot", c_int, c_void_p, POINTER(_Owner))
_end_owner = _declare("gncOwnerGetEndOwner", POINTER(_Owner), POINTER(_Owner))
_invoice_owner = _declare("gncInvoiceGetOwner", POINTER(_Owner), c_void_p)
_payment_lot = _declare(
    "gncOwnerCreatePaymentLotSecs", c_void_p, POINTER(_Owner), POINTER(c_void_p), c_void_p,
    c_void_p, _Numeric, _Numeric, c_int64, c_char_p, c_char_p)
_apply_lots = _declare("gncOwnerAutoApplyPaymentsWithLots", None, POINTER(_Owner), POINTER(_List))
_tax_list = _declare("gncInvoiceGetTotalTaxList", POINTER(_List), c_void_p)
_free_values = _declare("gncAccountValueDestroy", None, POINTER(_List))
_tax_entries = _declare("gncTaxTableGetEntries", POINTER(_List), c_void_p)
_tax_account = _declare("gncTaxTableEntryGetAccount", c_void_p, c_void_p)
_tax_type = _declare("gncTaxTableEntryGetType", c_int, c_void_p)
_tax_amount = _declare("gncTaxTableEntryGetAmount", _Numeric, c_void_p)
_tax_remove = _declare("gncTaxTableRemoveEntry", None, c_void_p, c_void_p)
_tax_free = _declare("gncTaxTableEntryDestroy", None, c_void_p)

_compute = _declare(
    "gncEntryComputeValue", None, _Numeric, _Numeric, c_void_p, c_int, _Numeric, c_int, c_int,
    c_int, POINTER(_Numeric), POINTER(_Numeric), POINTER(POINTER(_List)))
_add_values = _declare("gncAccountValueAddList", POINTER(_List), POINTER(_List), POINTER(_List))
_merge_splits = _declare("xaccScrubMergeLotSubSplits", c_int, c_void_p, c_int)

_value_init = _declare("g_value_init", c_void_p, POINTER(_GValue), ctypes.c_size_t)
_value_set = _declare("g_value_set_string", None, POINTER(_GValue), c_char_p)
_value_get = _declare("g_value_get_string", c_char_p, POINTER(_GValue))
_value_unset = _declare("g_value_unset", None, POINTER(_GValue))
# The last argument is the first of a C "..." list. Declared as in native_bank.py, because both
# modules get the same function object and the last declaration counts for both.
_slot_get, _slot_set = (
    _declare(name, None, c_void_p, c_void_p, ctypes.c_uint)
    for name in ("qof_instance_get_kvp", "qof_instance_set_kvp"))
_G_TYPE_STRING = 16 << 2


def _items(node):
    found = []
    while node:
        found.append(node.contents.data)
        node = node.contents.next
    return found


def _numeric(value):
    value = Fraction(value)
    return _Numeric(value.numerator, value.denominator)


def exact(numeric):
    """An engine number as a Fraction. It may be wrapped, raw, or a struct from here."""
    raw = getattr(numeric, "instance", numeric)
    if raw.denom == 0:
        raise ArithmeticError("the engine could not work out a number")
    return Fraction(raw.num, raw.denom) if raw.denom > 0 else Fraction(raw.num * -raw.denom)


def guid(obj):
    """GUID of any engine object, wrapped, raw or as an address. None for no object."""
    address = pointer(obj) if obj is not None else 0
    return ctypes.string_at(_get_guid(address), 16).hex() if address else None


def mark_changed(obj):
    """Make the next commit of an object write it out."""
    _set_dirty(pointer(obj))


def mark_unchanged(obj):
    """Keep the next commit of an object from writing it out."""
    _mark_clean(pointer(obj))


def day_time(day):
    """The time the engine stores for a date without a time."""
    return _neutral_time(day.day, day.month, day.year)


def _end(owner):
    """(type, GUID) of the customer or vendor behind an owner, looking through jobs."""
    owner = _end_owner(owner) if owner else None
    if not owner or not owner.contents.owner:
        return None
    return owner.contents.type, guid(owner.contents.owner)


def invoice_owner(invoice):
    return _end(_invoice_owner(pointer(invoice)))


def lot_owner(lot):
    """Owner of a lot, whether it holds a document or an unused payment."""
    invoice = c.gncInvoiceGetInvoiceFromLot(lot)
    if invoice is not None:
        return invoice_owner(invoice)
    owner = _Owner()
    return _end(ctypes.byref(owner)) if _owner_from_lot(pointer(lot), owner) else None


def create_payment(owner_type, owner, transaction, posted, transfer, amount, rate, day, memo,
                   num):
    """Turn a new, empty transaction into a payment held in a lot of its own."""
    address = c_void_p(pointer(transaction))
    if not _payment_lot(_Owner(owner_type, pointer(owner)), ctypes.byref(address),
                        pointer(posted), pointer(transfer), _numeric(amount), _numeric(rate),
                        day_time(day), memo.encode(), num.encode()):
        raise RuntimeError("the engine did not create the payment")


def offset_lots(owner_type, owner, first, second):
    """Let the engine set two lots against each other. Returns whether the second still
    exists: the engine destroys a lot it has emptied, so it must not be used again."""
    nodes = (_List * 2)()
    nodes[0].data, nodes[1].data = pointer(first), pointer(second)
    nodes[0].next, nodes[1].prev = ctypes.pointer(nodes[1]), ctypes.pointer(nodes[0])
    _apply_lots(_Owner(owner_type, pointer(owner)), nodes)
    return nodes[1].data is not None


def merge_splits(lot):
    """Join parts of one payment that are back in the same lot."""
    _merge_splits(pointer(lot), False)


def tax_totals(invoice):
    """[(account GUID, amount)] as the engine will post them."""
    values = _tax_list(pointer(invoice))
    found = [_AccountValue.from_address(item) for item in _items(values)]
    result = [(guid(item.account), exact(item.value)) for item in found]
    _free_values(values)
    return result


def tax_entries(table):
    """[(account GUID, type, amount)] of a tax table."""
    return [(guid(_tax_account(item)), _tax_type(item), exact(_tax_amount(item)))
            for item in _items(_tax_entries(pointer(table)))]


# In seconds. The wrapped function gives local time by the engine's idea of the time zone, and
# if Python's were different, the wait below could take hours.
_tax_changed = _declare("gncTaxTableLastModifiedSecs", c_int64, c_void_p)


def clear_tax_entries(table):
    # Changes are noticed by a time stamp in whole seconds, so never change a table twice
    # within one, or amounts worked out in between would keep the old rate.
    while int(time.time()) <= _tax_changed(pointer(table)):
        time.sleep(0.05)
    for item in _items(_tax_entries(pointer(table))):
        _tax_remove(pointer(table), item)
        _tax_free(item)


def can_compute(lines):
    """Whether the engine's 64-bit fractions can hold every step of these lines and their
    summed tax. Each line is (quantity, price, tax table or None, tax included, discount,
    discount type, discount how). Runs the engine's own calculation; the book is not touched.
    """
    totals, fits = POINTER(_List)(), True
    for quantity, price, table, included, discount, kind, how in lines:
        value, off, taxes = _Numeric(), _Numeric(), POINTER(_List)()
        _compute(_numeric(quantity), _numeric(price), pointer(table) if table is not None
                 else None, included, _numeric(discount), kind, how, 0, value, off, taxes)
        fits = fits and value.denom != 0 and off.denom != 0
        totals = _add_values(totals, taxes)
        fits = fits and all(_AccountValue.from_address(item).value.denom != 0
                            for node in (taxes, totals) for item in _items(node))
        _free_values(taxes)
    _free_values(totals)
    return fits


def get_slot(obj, name):
    """Text kept in one of an object's slots, where GnuCash keeps optional extras. GnuCash
    itself saves and carries along slots it does not know."""
    value = _GValue()
    _slot_get(pointer(obj), ctypes.byref(value), 1, c_char_p(name.encode()))
    if not value.type:
        return ""
    text = _value_get(value) or b""
    _value_unset(value)
    return text.decode()


def set_slot(obj, name, text):
    """Inside an open edit. Empty text removes the slot."""
    key = c_char_p(name.encode())
    if text:
        value = _GValue()
        _value_init(value, _G_TYPE_STRING)
        _value_set(value, text.encode())
        _slot_set(pointer(obj), ctypes.byref(value), 1, key)
        _value_unset(value)
    else:
        _slot_set(pointer(obj), None, 1, key)
    _set_dirty(pointer(obj))
