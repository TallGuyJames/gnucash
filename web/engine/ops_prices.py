"""Currencies, securities and their prices."""
import gnucash
from gnucash import gnucash_core_c as c

from . import native, planning
from .book import commodity_name
from .errors import conflict, invalid, not_found
from .ops_accounts import SECURITIES
from .ops_transactions import _after
from .registry import op
from .values import (UNSET, check_version, content_version, format_amount, parse_date,
                     parse_decimal, parse_limit, parse_text)

RESERVED = ("CURRENCY", "ISO4217", "TEMPLATE")
FRACTIONS = [10 ** places for places in range(10)]


def _commodities(book):
    table = book.qof.get_table()
    for space in table.get_namespaces_list():
        if space.get_name() != "template":
            yield from table.get_commodities(space.get_name())


def _in_use(book):
    return {commodity_name(a.GetCommodity()) for a in book.root.get_descendants()
            if a.GetCommodity()}


# Currencies and securities

@op("currencies.list")
def list_currencies(book):
    used = _in_use(book)
    items = [{"code": commodity.get_mnemonic(), "name": commodity.get_fullname() or "",
              "places": len(str(commodity.get_fraction())) - 1,
              "in_use": commodity.get_mnemonic() in used}
             for commodity in _commodities(book) if commodity.is_currency()]
    items.sort(key=lambda item: item["code"])
    return {"items": items, "next_cursor": None}


def _show_security(book, commodity):
    content = {"id": commodity_name(commodity), "symbol": commodity.get_mnemonic(),
               "exchange": commodity.get_namespace(), "name": commodity.get_fullname() or "",
               "code": commodity.get_cusip() or "",
               "places": len(str(commodity.get_fraction())) - 1}
    latest = _latest(book, commodity)
    return content | {"version": content_version(content),
                      "latest_price": latest and _show_price(latest)}


def _security(book, id, field=None):
    commodity = book.commodity(id, field) if field else None
    if commodity is None:
        space, _, symbol = id.rpartition("::") if isinstance(id, str) else ("", "", "")
        commodity = book.qof.get_table().lookup(space, symbol) if space else None
    if commodity is None or commodity.is_currency() \
            or commodity.get_namespace() == "template":
        raise invalid("Choose a security.", field) if field else not_found("security")
    return commodity


@op("securities.list")
def list_securities(book):
    items = [_show_security(book, commodity) for commodity in _commodities(book)
             if not commodity.is_currency()]
    items.sort(key=lambda item: item["id"])
    return {"items": items, "next_cursor": None}


@op("securities.get")
def get_security(book, *, id):
    return _show_security(book, _security(book, id))


@op("securities.create", write=True)
def create_security(book, *, symbol, name, exchange="OTHER", code="", places=4,
                    request_id=None):
    """`places` is how many decimals a number of shares can have."""
    symbol = parse_text(symbol, "symbol", required=True, limit=100)
    exchange = parse_text(exchange, "exchange", required=True, limit=100)
    if exchange.upper() in RESERVED:
        raise invalid("Choose another exchange name.", "exchange")
    if "::" in exchange:
        raise invalid('This cannot contain "::".', "exchange")
    if "::" in symbol:
        raise invalid('This cannot contain "::".', "symbol")
    if not isinstance(places, int) or isinstance(places, bool) \
            or not 0 <= places < len(FRACTIONS):
        raise invalid("Choose from 0 to 9 decimals.", "places")
    name, code = parse_text(name, "name", required=True), parse_text(code, "code")
    guid = book.request_guid("securities.create", request_id)
    existing = book.qof.get_table().lookup(exchange, symbol)
    if existing:
        if guid and planning.guid_of(existing) == guid:
            return _show_security(book, existing)
        raise conflict("That security is already in the book.", "symbol")
    commodity = gnucash.GncCommodity(book.qof, name, exchange, symbol, code,
                                     FRACTIONS[places])
    if guid:
        native.set_guid(commodity, guid)
    return _show_security(book, book.qof.get_table().insert(commodity))


@op("securities.update", write=True)
def update_security(book, *, id, version, name=UNSET, code=UNSET):
    commodity = _security(book, id)
    check_version(version, _show_security(book, commodity)["version"])
    name = name if name is UNSET else parse_text(name, "name", required=True)
    code = code if code is UNSET else parse_text(code, "code")
    commodity.begin_edit()
    if name is not UNSET:
        commodity.set_fullname(name)
    if code is not UNSET:
        commodity.set_cusip(code)
    commodity.commit_edit()
    return _show_security(book, commodity)


# Prices

def _show_price(price):
    currency = price.get_currency()
    content = {"id": planning.guid_of(price), "commodity": commodity_name(price.get_commodity()),
               "currency": commodity_name(currency),
               "date": price.get_time64().date().isoformat(),
               "price": format_amount(price.get_value(), currency.get_fraction()),
               "source": price.get_source_string() or ""}
    return content | {"version": content_version(content)}


def _latest(book, commodity, currency=None):
    if currency:
        return book.qof.get_price_db().lookup_latest(commodity, currency)
    prices = _prices(book, commodity)
    return prices[0] if prices else None


def _prices(book, commodity, currency=None):
    """Newest first."""
    return book.qof.get_price_db().get_prices(commodity, currency) or []


@op("prices.list")
def list_prices(book, *, commodity=None, currency=None, limit=100, cursor=None):
    parse_limit(limit)
    currency = book.currency(currency) if currency is not None else None
    chosen = ([book.commodity(commodity, "commodity")] if commodity is not None
              else _commodities(book))
    prices = [_show_price(p) for each in chosen for p in _prices(book, each, currency)]
    prices.sort(key=lambda p: (p["commodity"], p["currency"], p["id"]))
    prices.sort(key=lambda p: p["date"], reverse=True)
    items = list(_after(prices, cursor, lambda p: p["id"]))
    return {"items": items[:limit],
            "next_cursor": items[limit - 1]["id"] if len(items) > limit else None}


@op("prices.latest")
def latest(book, *, commodity, currency=None):
    """The newest price, or None."""
    found = _latest(book, book.commodity(commodity, "commodity"),
                    book.currency(currency) if currency is not None else None)
    return {"price": found and _show_price(found)}


def add_price(book, commodity, currency, date, value, source, kind, guid=None):
    """False if a price from a better source is already there for that day."""
    price = gnucash.GncPrice(book.qof)
    if guid:
        native.set_guid(price, guid)
    price.begin_edit()
    price.set_commodity(commodity)
    price.set_currency(currency)
    price.set_time64(planning.day_time(date))
    price.set_source(source)
    price.set_typestr(kind)
    price.set_value(value)
    price.commit_edit()
    if not book.qof.get_price_db().add_price(price):
        return None  # the engine has already let go of it
    price.unref()  # the price list keeps it
    return price


def _find_price(book, id):
    found = book._lookup(id, c.gnc_price_lookup)
    return gnucash.GncPrice(instance=found) if found else None


@op("prices.get")
def get_price(book, *, id):
    price = _find_price(book, id)
    if price is None:
        raise not_found("price")
    return _show_price(price)


@op("prices.add", write=True)
def add(book, *, commodity, currency, date, price, request_id=None):
    """Replaces the price already there for that day, if any."""
    guid = book.request_guid("prices.add", request_id)
    if guid and (existing := _find_price(book, guid)):
        return _show_price(existing)
    commodity, currency = book.commodity(commodity, "commodity"), book.currency(currency)
    if commodity_name(commodity) == commodity_name(currency):
        raise invalid("Choose two different currencies.", "currency")
    date, value = parse_date(date), parse_decimal(price, "price")
    if value.num() <= 0:
        raise invalid("Enter a price above zero.", "price")
    made = add_price(book, commodity, currency, date, value, c.PRICE_SOURCE_EDIT_DLG,
                     "last", guid)
    if made is None:
        raise conflict("There is already a better price for that day.")
    return _show_price(made)


@op("prices.delete", write=True)
def delete(book, *, id, version):
    check_version(version, get_price(book, id=id)["version"])
    book.qof.get_price_db().remove_price(_find_price(book, id))
    return {"id": id, "deleted": True}
