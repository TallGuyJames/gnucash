"""Shares and funds. Lots, cost and realised gains are worked out by the engine.

It matches the oldest shares first. Of several purchases on one day it takes the last one
first. Deleting a sale removes its gain too.
"""
import datetime

from gnucash import GncNumeric, Split, gnucash_core_c as c

from . import planning
from .book import commodity_name
from .closing import check_open
from .errors import EngineFault, conflict, invalid
from .ops_accounts import SECURITIES, account_id as id_of
from .ops_prices import _latest, _show_price, add_price
from .ops_transactions import (create as create_transaction, serialize as show_transaction,
                               sort_accounts)
from .registry import op
from .values import format_amount, parse_amount, parse_date, parse_decimal, parse_text

HALF_UP = c.GNC_HOW_RND_ROUND_HALF_UP
PRICE_STEPS = 10 ** 6  # precision of a price worked out from an amount


# Checking

def _security_account(book, id):
    account = book.account(id, "account_id")
    if account.GetType() not in SECURITIES:
        raise invalid("Choose an account that holds shares or a fund.", "account_id")
    if account.GetPlaceholder():
        raise invalid(f"{account.GetName()} only groups other accounts.", "account_id")
    return account


def _money_account(book, id, field, currency=None, types=None):
    account = book.account(id, field)
    if account.GetType() in SECURITIES:
        raise invalid("Choose an account that holds money.", field)
    if types and account.GetType() not in types:
        raise invalid("That kind of account cannot be used here.", field)
    if currency and commodity_name(account.GetCommodity()) != commodity_name(currency):
        raise invalid(f"Choose an account in {commodity_name(currency)}.", field)
    return account


def _positive(text, fraction, field):
    amount = parse_amount(text, fraction, field)
    if amount.num() <= 0:
        raise invalid("Enter an amount above zero.", field)
    return amount


def _is_stock_split(split):
    return bool(c.xaccSplitIsStockSplit(split.instance))


def _is_sale(split):
    return split.GetAmount().num() < 0 and not _is_stock_split(split)


def _day(split):
    return split.GetParent().GetDate().date()


def _trades(account):
    """Splits that change the number of shares, in the engine's order."""
    return [s for s in account.GetSplitList() if s.GetAmount().num()]


def _check_order(account, date, currency=None):
    """A trade has to come after the last sale or stock split: those are already matched
    with the shares held at the time."""
    trades = _trades(account)
    for split in trades:
        if (_is_sale(split) or _is_stock_split(split)) and _day(split) > date:
            raise conflict(f"There is a later sale or stock split on {_day(split)}. "
                           "Enter trades in date order.", "date")
        if _day(split) == date and split.GetParent().GetNum():
            raise conflict("A numbered trade on that day would come after this one. "
                           "Remove its number first.", "date")
        if currency and not _is_stock_split(split) \
                and commodity_name(split.GetParent().GetCurrency()) \
                != commodity_name(currency):
            raise conflict("Earlier trades used another currency, so the gain cannot be "
                           "worked out.", "cash_account_id")
    return trades


def _unmatched_sales(account):
    return any(_is_sale(s) and s.GetLot() is None for s in _trades(account))


def _held(trades, date):
    """Shares held at the end of a day."""
    held = GncNumeric(0, 1)
    for split in trades:
        if _day(split) <= date:
            held = held + split.GetAmount()
    return held


def _price_and_value(shares, price, amount, fraction):
    if (price is None) == (amount is None):
        raise invalid("Enter either a price or a total amount.", "price")
    if amount is not None:
        value = _positive(amount, fraction, "amount")
        return value.div(shares, PRICE_STEPS, HALF_UP), value
    price = parse_decimal(price, "price")
    if price.num() <= 0:
        raise invalid("Enter a price above zero.", "price")
    value = shares.mul(price, fraction, HALF_UP)
    if value.num() <= 0:
        raise invalid("The total is too small.", "price")
    return price, value


# Recording

def _repeat(book, request_id):
    """The transaction an earlier, identical request made, or None."""
    guid = book.request_guid("transactions.create", request_id)
    found = book.find_transaction(guid) if guid else None
    return found and _result(found)


def _result(transaction):
    gain = None
    for split in transaction.GetSplitList():
        if _is_sale(split) and split.GetAccount().GetType() in SECURITIES:
            gain = (gain or GncNumeric(0, 1)) + _gain(split)
    fraction = transaction.GetCurrency().get_fraction()
    return show_transaction(transaction) | {
        "realised_gain": None if gain is None else format_amount(gain, fraction)}


def _gain(split):
    recorded = split.GetCapGainsSplit()
    return Split(instance=recorded).GetValue() if recorded else GncNumeric(0, 1)


def _record(book, account, date, currency, lines, **texts):
    """Make the transaction and put it after the day's earlier trades."""
    latest = max((planning.entered(s.GetParent()) for s in _trades(account)
                  if _day(s) == date), default=0)
    made = create_transaction(book, date=date.isoformat(), currency=commodity_name(currency),
                              splits=lines, **texts)
    transaction = book.transaction(made["id"])
    if planning.entered(transaction) <= latest:
        transaction.BeginEdit()
        c.xaccTransSetDateEnteredSecs(transaction.instance, latest + 1)
        transaction.CommitEdit()
        sort_accounts(transaction)
    own = next(s for s in transaction.GetSplitList()
               if id_of(s.GetAccount()) == id_of(account))
    return transaction, own


def _work_out_gains(account, gain_account, transaction=None):
    """Record the gains that are missing, of one transaction or of all."""
    planning.match_sales(account)
    if _unmatched_sales(account):
        raise EngineFault("The engine could not match a sale with shares held")
    for each in _trades(account):
        if _is_sale(each) and not each.GetCapGainsSplit() and (
                transaction is None or planning.address(each.GetParent())
                == planning.address(transaction)):
            planning.record_gain(each, gain_account)


def _trade(book, sell, *, account_id, date, shares, cash_account_id, price, amount, fee,
           fee_account_id, gain_account_id=None, description, notes, request_id):
    if done := _repeat(book, request_id):
        return done
    account = _security_account(book, account_id)
    cash = _money_account(book, cash_account_id, "cash_account_id")
    currency = cash.GetCommodity()
    fraction = currency.get_fraction()
    date = parse_date(date)
    shares = _positive(shares, account.GetCommoditySCU(), "shares")
    price, value = _price_and_value(shares, price, amount, fraction)
    fee = parse_amount(fee, fraction, "fee") if fee is not None else GncNumeric(0, fraction)
    if fee.num() < 0:
        raise invalid("The fee cannot be negative.", "fee")
    fee_account = None
    if fee_account_id is not None:
        fee_account = _money_account(book, fee_account_id, "fee_account_id", currency,
                                     (c.ACCT_TYPE_EXPENSE,))
    trades = _check_order(account, date, currency)
    gain_account = None
    if sell:
        gain_account = _money_account(book, gain_account_id, "gain_account_id", currency,
                                      (c.ACCT_TYPE_INCOME, c.ACCT_TYPE_EXPENSE))
        if gain_account.GetPlaceholder():
            raise invalid(f"{gain_account.GetName()} only groups other accounts.",
                          "gain_account_id")
        if _unmatched_sales(account):
            raise conflict("Work out the gains of the earlier sales first.", "account_id")
        held = _held(trades, date)
        if held.compare(shares) < 0:
            raise invalid("Only " + format_amount(held, account.GetCommoditySCU())
                          + " were held on that day.", "shares")
        if value.compare(fee) < 0:
            raise invalid("The fee is more than the sale.", "fee")

    # A fee without an account of its own is part of the cost, or comes off the proceeds.
    sign = -1 if sell else 1
    own_value = value if fee_account else value - fee if sell else value + fee
    paid = value - fee if sell else value + fee

    def text(numeric, sign=1):
        return format_amount(numeric if sign > 0 else numeric.neg(), 1)
    lines = [{"account_id": account_id, "value": text(own_value, sign),
              "amount": text(shares, sign), "action": "Sell" if sell else "Buy"},
             {"account_id": cash_account_id, "value": text(paid, -sign)}]
    if fee_account and fee.num():
        lines.append({"account_id": fee_account_id, "value": text(fee), "action": "Fee"})
    default = f"{'Sell' if sell else 'Buy'} {account.GetCommodity().get_mnemonic()}"
    transaction, _ = _record(book, account, date, currency, lines, request_id=request_id,
                             description=parse_text(description, "description") or default,
                             notes=notes)
    if sell:
        _work_out_gains(account, gain_account, transaction)
    add_price(book, account.GetCommodity(), currency, date, price,
              c.PRICE_SOURCE_STOCK_TRANSACTION, "transaction")
    return _result(transaction)


@op("investments.buy", write=True)
def buy(book, *, account_id, date, shares, cash_account_id, price=None, amount=None,
        fee=None, fee_account_id=None, description="", notes="", request_id=None):
    """Give a price or the total before fees. Without fee_account_id the fee is part of the
    cost of the shares."""
    return _trade(book, False, account_id=account_id, date=date, shares=shares,
                  cash_account_id=cash_account_id, price=price, amount=amount, fee=fee,
                  fee_account_id=fee_account_id, description=description, notes=notes,
                  request_id=request_id)


@op("investments.sell", write=True)
def sell(book, *, account_id, date, shares, cash_account_id, gain_account_id, price=None,
         amount=None, fee=None, fee_account_id=None, description="", notes="",
         request_id=None):
    """The engine matches the oldest shares first and records the gain or loss in
    gain_account_id. Without fee_account_id the fee comes off the proceeds."""
    return _trade(book, True, account_id=account_id, date=date, shares=shares,
                  cash_account_id=cash_account_id, gain_account_id=gain_account_id,
                  price=price, amount=amount, fee=fee, fee_account_id=fee_account_id,
                  description=description, notes=notes, request_id=request_id)


@op("investments.dividend", write=True)
def dividend(book, *, account_id, date, amount, cash_account_id, income_account_id,
             description="", notes="", request_id=None):
    """Cash paid out. For a reinvested dividend, record this and then a purchase."""
    if done := _repeat(book, request_id):
        return done
    account = _security_account(book, account_id)
    cash = _money_account(book, cash_account_id, "cash_account_id")
    currency = cash.GetCommodity()
    _money_account(book, income_account_id, "income_account_id", currency,
                   (c.ACCT_TYPE_INCOME,))
    value = format_amount(_positive(amount, currency.get_fraction(), "amount"), 1)
    # The empty split shows the dividend in the register of the shares.
    transaction, _ = _record(
        book, account, parse_date(date), currency,
        [{"account_id": account_id, "value": "0", "amount": "0", "action": "Dividend"},
         {"account_id": cash_account_id, "value": value},
         {"account_id": income_account_id, "value": "-" + value}],
        description=parse_text(description, "description")
        or f"Dividend {account.GetCommodity().get_mnemonic()}",
        notes=notes, request_id=request_id)
    return _result(transaction)


@op("investments.split", write=True)
def split(book, *, account_id, date, new_shares, old_shares, price=None, currency=None,
          description="", notes="", request_id=None):
    """`new_shares` for every `old_shares`: 2 and 1 for a two-for-one split. The cost of the
    holding stays the same. `price` is the price after the split, if known."""
    if done := _repeat(book, request_id):
        return done
    account = _security_account(book, account_id)
    date = parse_date(date)
    for value, field in ((new_shares, "new_shares"), (old_shares, "old_shares")):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 10000:
            raise invalid("Choose a whole number from 1 to 10000.", field)
    if new_shares == old_shares:
        raise invalid("That would change nothing.", "new_shares")
    trades = _check_order(account, date)
    if any(_day(s) > date for s in trades):
        raise conflict("There are later trades. Enter trades in date order.", "date")
    if _unmatched_sales(account):
        raise conflict("Work out the gains of the earlier sales first.", "account_id")
    held = _held(trades, date)
    if held.num() <= 0:
        raise conflict("No shares were held on that day.", "date")
    scu = account.GetCommoditySCU()
    change = held.mul(GncNumeric(new_shares - old_shares, old_shares), scu, HALF_UP)
    if not change.num():
        raise invalid("That would change nothing.", "new_shares")
    currency = (book.currency(currency) if currency is not None
                else trades[0].GetParent().GetCurrency())
    if price is not None:
        price = parse_decimal(price, "price")
        if price.num() <= 0:
            raise invalid("Enter a price above zero.", "price")
    transaction, own = _record(
        book, account, date, currency,
        [{"account_id": account_id, "value": "0", "amount": format_amount(change, 1),
          "action": "Split"}],
        description=parse_text(description, "description")
        or f"{new_shares} for {old_shares} split {account.GetCommodity().get_mnemonic()}",
        notes=notes, request_id=request_id)
    transaction.BeginEdit()
    own.MakeStockSplit()
    transaction.CommitEdit()
    sort_accounts(transaction)
    if price is not None:
        add_price(book, account.GetCommodity(), currency, date, price,
                  c.PRICE_SOURCE_STOCK_SPLIT, "transaction")
    return _result(transaction)


@op("investments.work_out_gains", write=True)
def work_out_gains(book, *, account_id, gain_account_id):
    """Match every sale in an account with the oldest shares and record the gains, for a
    book whose sales were entered elsewhere without them. Repeating it changes nothing."""
    account = _security_account(book, account_id)
    trades = [s for s in _trades(account) if not _is_stock_split(s)]
    currencies = {commodity_name(s.GetParent().GetCurrency()) for s in trades}
    if len(currencies) > 1:
        raise conflict("The trades use more than one currency, so the gain cannot be "
                       "worked out.", "account_id")
    if any(s.GetValue().num() and not s.GetAmount().num()
           and not c.xaccSplitGetGainsSourceSplit(s.instance) for s in account.GetSplitList()):
        raise conflict("Some gains or changes of cost in this account were entered by hand. "
                       "Working out the gains would count them twice.", "account_id")
    held = GncNumeric(0, 1)
    for each in _trades(account):
        held = held + each.GetAmount()
        if held.num() < 0:
            raise conflict(f"More shares were sold than held on {_day(each)}. "
                           "Correct that first.", "account_id")
    if trades:
        gain_account = _money_account(
            book, gain_account_id, "gain_account_id", trades[0].GetParent().GetCurrency(),
            (c.ACCT_TYPE_INCOME, c.ACCT_TYPE_EXPENSE))
        if gain_account.GetPlaceholder():
            raise invalid(f"{gain_account.GetName()} only groups other accounts.",
                          "gain_account_id")
        for split in _trades(account):  # each gain is entered on the day of its sale
            if _is_sale(split) and split.GetLot() is None:
                check_open(book, _day(split), "account_id")
        _work_out_gains(account, gain_account)
    return {"id": account_id} | gains(book, account_id=account_id)


# Reading

@op("investments.holdings", write=False)
def holdings(book):
    """Every account that holds shares, with what the shares cost and are worth now."""
    items, totals = [], {}
    for account in book.root.get_descendants_sorted():
        if account.GetType() not in SECURITIES or account.GetPlaceholder():
            continue
        security, trades = account.GetCommodity(), _trades(account)
        quantity = account.GetBalance()
        currencies = {commodity_name(s.GetParent().GetCurrency()): s.GetParent().GetCurrency()
                      for s in trades if not _is_stock_split(s)}
        currency = next(iter(currencies.values())) if len(currencies) == 1 else None
        price = _latest(book, security, currency)
        cost = value = None
        needs_gains = _unmatched_sales(account)
        if currency and not needs_gains:
            # With every gain recorded, what is left in the account is the cost.
            cost = GncNumeric(0, 1)
            for each in account.GetSplitList():
                if commodity_name(each.GetParent().GetCurrency()) == commodity_name(currency):
                    cost = cost + each.GetValue()
        shown_currency = currency or (price and price.get_currency())
        fraction = shown_currency.get_fraction() if shown_currency else 1
        if price:
            value = book.qof.get_price_db().convert_balance_latest_price(
                quantity, security, shown_currency).convert(fraction, HALF_UP)
        elif not quantity.num() and currency:
            value = GncNumeric(0, 1)
        last_split = max((_day(s) for s in trades if _is_stock_split(s)), default=None)
        if shown_currency and (quantity.num() or cost):
            totals.setdefault(commodity_name(shown_currency), []).append((cost, value))
        items.append({
            "account_id": id_of(account), "account_name": account.get_full_name(),
            "security": commodity_name(security), "symbol": security.get_mnemonic(),
            "name": security.get_fullname() or "",
            "quantity": format_amount(quantity, account.GetCommoditySCU()),
            "currency": shown_currency and commodity_name(shown_currency),
            "cost": None if cost is None else format_amount(cost, fraction),
            "price": price and _show_price(price),
            "value": None if value is None else format_amount(value, fraction),
            "unrealised_gain": None if cost is None or value is None
            else format_amount(value - cost, fraction),
            # The price is from before a stock split, so the value is wrong.
            "price_outdated": bool(price and last_split
                                   and price.get_time64().date() < last_split),
            # Some sales have no gain yet: see investments.work_out_gains.
            "needs_gains": needs_gains})
    return {"items": items, "next_cursor": None,
            "totals": [_sum_holdings(book, *each) for each in totals.items()]}


def _sum_holdings(book, currency, found):
    """Null where one of the accounts has no figure, because the sum would be too low."""
    fraction = book.currency(currency).get_fraction()
    cost, value = (None if any(pair[i] is None for pair in found)
                   else sum((pair[i] for pair in found), GncNumeric(0, 1)) for i in (0, 1))
    return {"currency": currency,
            "cost": None if cost is None else format_amount(cost, fraction),
            "value": None if value is None else format_amount(value, fraction),
            "unrealised_gain": None if cost is None or value is None
            else format_amount(value - cost, fraction)}


@op("investments.gains", write=False)
def gains(book, *, account_id=None, date_from=None, date_to=None):
    """Sales with their proceeds, cost and gain as the engine recorded them, newest first."""
    first = parse_date(date_from, "date_from") if date_from is not None else datetime.date.min
    last = parse_date(date_to, "date_to") if date_to is not None else datetime.date.max
    accounts = ([_security_account(book, account_id)] if account_id is not None else
                [a for a in book.root.get_descendants_sorted() if a.GetType() in SECURITIES])
    items = []
    for account in accounts:
        # The engine divides a sale that uses up several purchases.
        sales = {}
        for each in _trades(account):
            if _is_sale(each) and first <= _day(each) <= last:
                sales.setdefault(each.GetParent().GetGUID().to_string(), []).append(each)
        for id, parts in sales.items():
            transaction = parts[0].GetParent()
            zero, known = GncNumeric(0, 1), all(s.GetLot() is not None for s in parts)
            shares = sum((s.GetAmount().neg() for s in parts), zero)
            proceeds = sum((s.GetValue().neg() for s in parts), zero)
            gain = sum((_gain(s) for s in parts), zero)
            fraction = transaction.GetCurrency().get_fraction()
            items.append({
                "transaction_id": id, "date": _day(parts[0]).isoformat(),
                "account_id": id_of(account), "account_name": account.get_full_name(),
                "security": commodity_name(account.GetCommodity()),
                "currency": commodity_name(transaction.GetCurrency()),
                "shares": format_amount(shares, account.GetCommoditySCU()),
                "proceeds": format_amount(proceeds, fraction),
                "cost": format_amount(proceeds - gain, fraction) if known else None,
                "gain": format_amount(gain, fraction) if known else None})
    items.sort(key=lambda item: (item["date"], item["transaction_id"]), reverse=True)
    return {"items": items, "next_cursor": None}
