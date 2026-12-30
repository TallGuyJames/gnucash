"""Nothing done through the API changes a figure in a closed period, with the real engine."""

import re

import pytest

from .conftest import headers
from .test_business import V1, shop  # noqa: F401  (fixture)
from .test_engine_e2e import call, real  # noqa: F401  (fixtures)
from .test_reports import needs_reports

pytestmark = needs_reports
END = "2025-12-31"
YEAR = {"start": "2025-01-01", "end": END}


def figures(shop):  # noqa: F811
    """What the books say about the closed period, by every report that covers it."""
    found = {}
    for report, options in (
        ("balance_sheet", {"date": END}),
        ("trial_balance", {"date": END}),
        ("receivable_aging", {"date": END}),
        ("income_statement", YEAR),
        ("general_ledger", YEAR),
    ):
        made = shop.client.post(f"{V1}/reports/{report}/run", json={"options": options}, headers=headers("admin"))
        assert made.status_code == 200, made.text
        page = shop.app.state.reports.page("admin@example.com", made.json()["id"]).decode()
        text = re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(style|script).*?</\1>", "", page))
        found[report] = " ".join(text.split())
    assert "$" in found["trial_balance"]
    for based_on in ("due", "posted"):
        found[based_on] = shop("GET", f"/customers/aging?date={END}&based_on={based_on}")
    found["entries"] = [
        (t["id"], t["date"], sorted((s["account_id"], s["value"]) for s in t["splits"]))
        for t in shop("GET", f"/search?date_to={END}&limit=500")["items"]
    ]
    return found


def close(shop, date=END):  # noqa: F811
    version = shop("GET", "/settings")["version"]
    shop("PATCH", "/settings", {"version": version, "closed_through": date}, role="admin")


def post(shop, date, price, **extra):  # noqa: F811
    """An invoice without tax."""
    note = extra.pop("credit_note", False)
    line = {"account_id": shop.id["Sales"], "price": price, "taxable": False}
    body = {"owner_id": shop.customer["id"], "date_opened": date, "credit_note": note, "lines": [line]}
    made = shop("POST", "/invoices", body)
    return shop("POST", f"/invoices/{made['id']}/post", {"version": made["version"], "date": date, **extra})


def pay(shop, date, amount, *documents, **extra):  # noqa: F811
    return shop("POST", "/payments", {
        "owner_id": shop.customer["id"], "date": date, "amount": amount, "account_id": shop.id["Bank"],
        "documents": [{"id": d["id"]} for d in documents], **extra})  # fmt: skip


def use(shop, document, expect=200, **body):  # noqa: F811
    return shop("POST", f"/invoices/{document['id']}/apply_credit", body, expect=expect)


@pytest.mark.parametrize("amount", ["100", "70", "30"])
def test_old_payment_is_not_used_on_a_new_invoice(shop, amount):  # noqa: F811
    old = pay(shop, "2025-12-10", amount)
    close(shop)
    new = post(shop, "2026-01-05", "70")
    before = figures(shop)
    for body in ({}, {"credit_ids": [credit(shop)]}):
        assert "closed period" in use(shop, new, 409, **body)["error"]["message"]
    draft = shop("POST", f"/invoices/{new['id']}/duplicate", {}, expect=201)
    body = {"version": draft["version"], "date": "2026-01-06", "apply_credit": True}
    assert "closed period" in shop("POST", f"/invoices/{draft['id']}/post", body, expect=409)["error"]["message"]
    assert shop("GET", f"/invoices/{draft['id']}") == draft
    assert figures(shop) == before

    # A newer payment is still used, and the old one is left alone.
    recent = pay(shop, "2026-01-07", "70")
    assert use(shop, new)["status"] == "paid"
    assert shop("GET", f"/payments/{old['id']}") == old
    assert shop("GET", f"/payments/{recent['id']}")["unused"] == "0.00"
    assert figures(shop) == before

    close(shop, None)
    assert shop("POST", f"/invoices/{draft['id']}/post", body)["status"] in ("paid", "partly_paid", "overdue")
    assert shop("GET", f"/payments/{old['id']}")["unused"] != old["unused"]


def credit(shop):  # noqa: F811
    [item] = shop("GET", f"/customers/{shop.customer['id']}/open_items")["credits"]
    return item["id"]


def test_old_credit_note(shop):  # noqa: F811
    old = post(shop, "2025-12-01", "40")
    post(shop, "2025-12-10", "100", credit_note=True)
    close(shop)
    before = figures(shop)
    assert "closed period" in use(shop, old, 409)["error"]["message"]
    # On a new invoice it makes an entry on that invoice's date, so the old year keeps its figures.
    assert use(shop, post(shop, "2026-01-05", "30"))["status"] == "paid"
    assert figures(shop) == before


def test_old_credit_note_used_before(shop):  # noqa: F811
    old = post(shop, "2025-12-01", "40")
    post(shop, "2025-12-10", "100", credit_note=True)
    use(shop, old)
    close(shop)
    new = post(shop, "2026-01-05", "30")
    before = figures(shop)
    assert "closed period" in use(shop, new, 409)["error"]["message"]
    assert figures(shop) == before


def test_old_invoice_and_new_money(shop):  # noqa: F811
    first, second = post(shop, "2025-12-01", "40"), post(shop, "2025-12-02", "50")
    close(shop)
    before = figures(shop)
    paid = pay(shop, "2026-01-05", "60", first)
    post(shop, "2026-01-06", "30", credit_note=True)
    assert use(shop, second)["status"] == "paid"
    assert figures(shop) == before
    now = shop("GET", f"/payments/{paid['id']}")
    now = shop("POST", f"/payments/{paid['id']}/unapply", {"version": now["version"], "document_id": first["id"]})
    shop("DELETE", f"/payments/{paid['id']}?version={now['version']}")
    assert figures(shop) == before


def test_refund_of_an_old_payment(shop):  # noqa: F811
    old = pay(shop, "2025-12-10", "100")
    close(shop)
    before = figures(shop)
    refund = {"owner_id": shop.customer["id"], "date": "2026-01-05", "account_id": shop.id["Bank"], "refund": True}
    pay(shop, "2026-01-04", "40")
    for amount in ("50", "100", "140"):
        error = shop("POST", "/payments", {**refund, "amount": amount}, expect=409)["error"]
        assert error["field"] == "amount" and "closed period" in error["message"]
    # The newer payment can be refunded, and that can be undone.
    made = shop("POST", "/payments", {**refund, "amount": "40"})
    assert (shop("GET", f"/payments/{old['id']}"), figures(shop)) == (old, before)
    shop("DELETE", f"/payments/{made['id']}?version={made['version']}")
    assert figures(shop) == before

    # Refunded before the year was closed. Undoing it now would bring the credit back.
    close(shop, None)
    made = shop("POST", "/payments", {**refund, "amount": "100"})
    close(shop)
    before = figures(shop)
    error = shop("DELETE", f"/payments/{made['id']}?version={made['version']}", expect=409)["error"]
    assert "closed period" in error["message"]
    assert figures(shop) == before


def test_changes_by_other_ways(shop):  # noqa: F811
    entry = lambda date, value, **extra: {  # noqa: E731
        "date": date, "description": "Rent", **extra,
        "splits": [{"account_id": shop.id["Rent"], "value": value}, {"account_id": shop.id["Bank"], "value": f"-{value}"}]}  # fmt: skip
    rent = shop("POST", "/transactions", entry("2025-11-01", "500.00"))
    void = shop("POST", "/transactions", entry("2025-11-02", "20.00"))
    void = shop("POST", f"/transactions/{void['id']}/void", {"version": void["version"], "reason": "Twice"})
    invoice = post(shop, "2025-11-03", "40")
    paid = pay(shop, "2025-11-04", "25", invoice)
    later = shop("POST", "/transactions", entry("2026-01-02", "5.00"))
    security = shop("POST", "/securities", {"symbol": "ACME", "exchange": "NYSE", "name": "Acme"})["id"]
    price = {"commodity": security, "currency": "USD", "date": END, "price": "12.00"}
    old_price = shop("POST", "/prices", price)
    shares = shop("POST", "/accounts", {"name": "Shares", "type": "STOCK", "currency": security})["id"]
    shop("POST", "/investments/buy", {"account_id": shares, "cash_account_id": shop.id["Bank"], "date": "2025-11-05",
                                      "shares": "10", "price": "11.00"}, expect=201)  # fmt: skip

    bank = f"/accounts/{shop.id['Bank']}"
    view = shop("POST", f"{bank}/reconcile", {"statement_date": "2025-11-30", "ending_balance": "-585.00"}, expect=201)
    marks = {"split_ids": [i["split_id"] for i in view["items"]], "cleared": True}
    view = shop("POST", f"{bank}/reconcile/marks", marks)
    shop("POST", f"{bank}/reconcile/finish", {"version": view["version"]})
    close(shop)
    before = figures(shop)

    def refused(method, path, body=None):
        assert "closed" in shop(method, path, body, expect=409)["error"]["message"]

    fresh = lambda path: shop("GET", path)["version"]  # noqa: E731
    path = f"/transactions/{rent['id']}"
    refused("PATCH", path, {"version": fresh(path), "date": "2026-01-02", "confirm_reconciled": True})
    refused("PATCH", path, {"version": fresh(path), "description": "x", "confirm_reconciled": True})
    refused("DELETE", f"{path}?version={fresh(path)}&confirm_reconciled=true")
    refused("POST", f"{path}/void", {"version": fresh(path), "reason": "x", "confirm_reconciled": True})
    refused("POST", f"/transactions/{void['id']}/unvoid", {"version": void["version"]})
    shop("PATCH", f"/transactions/{later['id']}", {"version": later["version"], "date": END}, expect=409)
    shop("POST", "/transactions", entry(END, "1.00"), expect=409)

    path = f"/payments/{paid['id']}"
    refused("POST", f"{path}/unapply", {"version": fresh(path), "document_id": invoice["id"]})
    refused("DELETE", f"{path}?version={fresh(path)}&confirm_reconciled=true")
    path = f"/transactions/{paid['id']}"
    shop("PATCH", path, {"version": fresh(path), "description": "x", "confirm_reconciled": True}, expect=409)
    path = f"/invoices/{invoice['id']}"
    shop("POST", f"{path}/unpost", {"version": fresh(path), "confirm_reconciled": True}, expect=409)

    shop("POST", "/prices", {**price, "date": "2025-12-30"}, expect=409)
    refused("DELETE", f"/prices/{old_price['id']}?version={old_price['version']}")

    account = f"/accounts/{shop.id['Rent']}"
    for kind in ("INCOME", "ASSET", "EQUITY"):
        refused("PATCH", account, {"version": fresh(account), "type": kind})
    shop("DELETE", f"{account}?version={fresh(account)}", expect=409)
    assert figures(shop) == before

    whole = shop.client.post(f"{V1}/book/import", content=b"x",
                             headers=headers("admin") | {"content-type": "application/octet-stream"})  # fmt: skip
    assert (whole.status_code, "empty book" in whole.text) == (409, True)
    # Allowed: types that reports show in the same place. Only the order of the lines can change.
    shop("PATCH", bank, {"version": fresh(bank), "type": "ASSET"})
    after = figures(shop)
    words = lambda found: {k: sorted(v.split()) if isinstance(v, str) else v for k, v in found.items()}  # noqa: E731
    assert words(after) == words(before)
    before = after

    # Allowed: a statement taken back.
    past = shop("GET", f"{bank}/reconciliations")
    undo = {"statement_date": "2025-11-30", "version": past["version"], "confirm": True}
    shop("POST", f"{bank}/reconciliations/undo", undo, role="admin")
    assert figures(shop) == before

    # Allowed: a later price. GnuCash values shares at the closest one, so only their value moves.
    shop("POST", "/prices", {**price, "date": "2026-01-01", "price": "20.00"})
    after = figures(shop)
    assert {name for name in before if after[name] != before[name]} == {"balance_sheet"}
    before = after

    # Allowed: another place in the tree. It changes headings and subtotals, no entry or total.
    parent = shop("POST", "/accounts", {"name": "Office", "type": "EXPENSE"})["id"]
    shop("PATCH", account, {"version": fresh(account), "parent_id": parent})
    after = figures(shop)
    assert [after[k] for k in ("entries", "due", "posted")] == [before[k] for k in ("entries", "due", "posted")]
    for name in ("trial_balance", "income_statement", "balance_sheet"):
        assert set(re.findall(r"-?\$[\d,.]+", after[name])) == set(re.findall(r"-?\$[\d,.]+", before[name]))
