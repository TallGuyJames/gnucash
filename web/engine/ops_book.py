from .book import commodity_name
from .registry import op


@op("book.info", write=False)
def info(book):
    return {"currency": commodity_name(book.default_currency()),
            "read_only": book.readonly,
            "account_count": len(book.root.get_descendants())}


@op("book.currencies", write=False)
def currencies(book):
    space = book.qof.get_table().find_namespace("CURRENCY")
    items = [{"code": c.get_mnemonic(), "name": c.get_fullname(), "fraction": c.get_fraction()}
             for c in space.get_commodity_list()]
    return {"items": sorted(items, key=lambda item: item["code"]), "next_cursor": None}


def counts(book):
    seen = set()
    for account in book.root.get_descendants():
        for split in account.GetSplitList():
            seen.add(split.GetParent().GetGUID().to_string())
    return {"accounts": len(book.root.get_descendants()), "transactions": len(seen)}


@op("book.counts", write=False)
def book_counts(book):
    """How much is in the book. Both are zero only in a new one."""
    return counts(book)
