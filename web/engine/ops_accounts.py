import gnucash
from gnucash import gnucash_core_c as c

from . import native
from .book import commodity_name
from .closing import any_closed, closed_through
from .errors import conflict, invalid
from .registry import op
from .values import (UNSET, check_version, content_version, format_amount, parse_bool,
                     parse_text)

TYPES = {c.xaccAccountTypeEnumAsString(number): number for number in (
    c.ACCT_TYPE_BANK, c.ACCT_TYPE_CASH, c.ACCT_TYPE_ASSET, c.ACCT_TYPE_CREDIT,
    c.ACCT_TYPE_LIABILITY, c.ACCT_TYPE_STOCK, c.ACCT_TYPE_MUTUAL, c.ACCT_TYPE_INCOME,
    c.ACCT_TYPE_EXPENSE, c.ACCT_TYPE_EQUITY, c.ACCT_TYPE_RECEIVABLE, c.ACCT_TYPE_PAYABLE,
    c.ACCT_TYPE_TRADING)}
SECURITIES = {c.ACCT_TYPE_STOCK, c.ACCT_TYPE_MUTUAL}
# Types that reports show in the same place.
ALIKE = ({c.ACCT_TYPE_BANK, c.ACCT_TYPE_CASH, c.ACCT_TYPE_ASSET},
         {c.ACCT_TYPE_CREDIT, c.ACCT_TYPE_LIABILITY})
BUSINESS = {c.ACCT_TYPE_RECEIVABLE, c.ACCT_TYPE_PAYABLE}


def account_id(account):
    return account.GetGUID().to_string()


def commodity_of(book, account):
    # The engine makes its "Trading" grouping accounts without a currency.
    return account.GetCommodity() or book.default_currency()


def serialize(book, account):
    commodity = commodity_of(book, account)
    fraction = account.GetCommoditySCU()
    parent = account.get_parent()
    content = {
        "id": account_id(account),
        "name": account.GetName(),
        "code": account.GetCode() or "",
        "description": account.GetDescription() or "",
        "type": c.xaccAccountTypeEnumAsString(account.GetType()),
        "parent_id": None if parent.is_root() else account_id(parent),
        "currency": commodity_name(commodity),
        "placeholder": bool(account.GetPlaceholder()),
        "hidden": bool(account.GetHidden()),
    }
    # Balances and ancestors' names are not part of the version: posting to an account
    # must not make someone's edit of its name stale.
    return content | {
        "version": content_version(content),
        "full_name": account.get_full_name(),
        "balance": format_amount(account.GetBalance(), fraction),
        "reconciled_balance": format_amount(account.GetReconciledBalance(), fraction),
        "total_balance": format_amount(
            account.GetBalanceInCurrency(commodity, True), fraction),
    }


@op("accounts.list", write=False)
def list_accounts(book):
    """Whole tree, parents before children, in the engine's sort order."""
    return {"items": [serialize(book, a) for a in book.root.get_descendants_sorted()],
            "next_cursor": None}


@op("accounts.get", write=False)
def get(book, *, id):
    return serialize(book, book.account(id))


def _check_name(name, parent, account=None):
    name = parse_text(name, "name", required=True)
    separator = c.gnc_get_account_separator_string()
    if separator in name:
        raise invalid(f'An account name cannot contain "{separator}".', "name")
    own = account and account_id(account)
    if any(s.GetName() == name and account_id(s) != own for s in parent.get_children()):
        raise conflict("There is already an account with that name here.", "name")
    return name


def _check_type(type, field="type"):
    if not isinstance(type, str) or type not in TYPES:
        raise invalid("Choose an account type.", field)
    return TYPES[type]


def _check_place(type, parent, field):
    if not c.xaccAccountTypesCompatible(parent.GetType(), type):
        raise invalid("An account of this type cannot go under that parent.", field)


def _check_commodity(type, commodity):
    if (type in SECURITIES) == bool(commodity.is_currency()):
        raise invalid("Stock and fund accounts need a security. Others need a currency.",
                      "currency")


@op("accounts.create", write=True)
def create(book, *, name, type, parent_id=None, currency=None, code="", description="",
           placeholder=False, hidden=False, request_id=None):
    guid = book.request_guid("accounts.create", request_id)
    if guid and (existing := book.find_account(guid)):
        return serialize(book, existing)
    parent = book.root if parent_id is None else book.account(parent_id, "parent_id")
    type = _check_type(type)
    _check_place(type, parent, "parent_id")
    name = _check_name(name, parent)
    if currency is not None:
        commodity = book.commodity(currency)
    else:
        commodity = parent.GetCommodity() if parent_id else None
        if commodity is None or not commodity.is_currency():
            commodity = book.default_currency()
    _check_commodity(type, commodity)
    code, description = parse_text(code, "code"), parse_text(description, "description")
    parse_bool(placeholder, "placeholder")
    parse_bool(hidden, "hidden")

    account = gnucash.Account(book.qof)
    if guid:
        native.set_guid(account, guid)
    account.BeginEdit()
    account.SetName(name)
    account.SetType(type)
    account.SetCommodity(commodity)
    account.SetCode(code)
    account.SetDescription(description)
    account.SetPlaceholder(placeholder)
    account.SetHidden(hidden)
    parent.append_child(account)
    account.CommitEdit()
    return serialize(book, account)


@op("accounts.update", write=True)
def update(book, *, id, version, name=UNSET, type=UNSET, parent_id=UNSET, currency=UNSET,
           code=UNSET, description=UNSET, placeholder=UNSET, hidden=UNSET):
    """Change only the fields supplied. parent_id None moves the account to the top."""
    account = book.account(id)
    check_version(version, serialize(book, account)["version"])
    old_parent = parent = account.get_parent()
    if parent_id is not UNSET:
        parent = book.root if parent_id is None else book.account(parent_id, "parent_id")
        ancestor = parent
        while ancestor is not None:
            if native.pointer(ancestor) == native.pointer(account):
                raise invalid("An account cannot go inside itself.", "parent_id")
            ancestor = ancestor.get_parent()
    moved = native.pointer(parent) != native.pointer(old_parent)
    new_type = account.GetType() if type is UNSET else _check_type(type)
    retyped = new_type != account.GetType()
    before = commodity_of(book, account)
    commodity = before if currency is UNSET else book.commodity(currency)
    recurrencied = commodity_name(commodity) != commodity_name(before)
    in_use = bool(account.GetSplitList())
    if retyped or moved:
        _check_place(new_type, parent, "parent_id" if moved else "type")
    if retyped:
        for child in account.get_children():
            if not c.xaccAccountTypesCompatible(new_type, child.GetType()):
                raise invalid("The accounts inside this one do not fit that type.", "type")
        special = SECURITIES | BUSINESS | {c.ACCT_TYPE_TRADING}
        if in_use and (new_type in special or account.GetType() in special):
            raise conflict("The type cannot change because the account has transactions.",
                           "type")
        if (not any({new_type, account.GetType()} <= kinds for kinds in ALIKE)
                and any_closed(book, account.GetSplitList())):
            raise conflict("The type cannot change because the account has transactions in the "
                           f"closed period, through {closed_through(book)}.", "type")
    if recurrencied and in_use:
        raise conflict("The currency cannot change because the account has transactions.",
                       "currency")
    if retyped or recurrencied:
        _check_commodity(new_type, commodity)
    if name is not UNSET or moved:
        name = _check_name(account.GetName() if name is UNSET else name, parent, account)
    code = code if code is UNSET else parse_text(code, "code")
    if description is not UNSET:
        description = parse_text(description, "description")
    for value, field in ((placeholder, "placeholder"), (hidden, "hidden")):
        if value is not UNSET:
            parse_bool(value, field)

    account.BeginEdit()
    if retyped:
        account.SetType(new_type)
    if recurrencied:
        account.SetCommodity(commodity)
    for value, setter in ((name, account.SetName), (code, account.SetCode),
                          (description, account.SetDescription),
                          (placeholder, account.SetPlaceholder),
                          (hidden, account.SetHidden)):
        if value is not UNSET:
            setter(value)
    if moved:
        parent.append_child(account)
    account.CommitEdit()
    return serialize(book, account)


@op("accounts.delete", write=True)
def delete(book, *, id, version):
    account = book.account(id)
    check_version(version, serialize(book, account)["version"])
    if account.get_children():
        raise conflict("Move or delete the accounts inside this one first.")
    if account.GetSplitList():
        raise conflict("This account has transactions. Hide it instead.")
    if account.GetLotList() or native.account_is_referenced(book.qof, account):
        raise conflict("Something else uses this account, such as a scheduled "
                       "transaction, budget, invoice or tax table. Hide it instead.")
    account.BeginEdit()
    account.Destroy()
    return {"id": id, "deleted": True}
