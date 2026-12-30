# Engine layer

The only code that imports `gnucash`. It runs inside the worker process.

    . web/env.sh          # points Python at the engine installed in /opt/gnucash
    pytest -n 2 web/tests/engine
    python -m web.engine.demo
    python web/tests/engine/benchmark.py 20000

`web/deploy/install_engine.sh SOURCE BUILD` (as root) installs the engine, including the
settings schemas the headless build leaves out and `libgncweb.so`, built from
`sql_transaction.cpp` and `planning.cpp`. After a change to those, `web/deploy/build_library.sh
SOURCE BUILD PREFIX` builds that library alone. `/opt/gnucash` can be copied to another
machine with the same Debian release and run-time packages.

## Starting the worker

    from web.engine import worker              # does not load gnucash in the caller
    process, conn = worker.start(path, create=False)
    conn.recv()    # {"ready": True, "writes": [...]} or {"ready": False, "error": {...}}
    conn.send({"id": 1, "op": "accounts.list", "args": {}, "user": "a@example.com"})
    conn.recv()    # {"id": 1, "ok": True, "result": ...} or {"ok": False, "error": ...}
    conn.send(None); process.join()            # clean stop; SIGTERM or closing also work

- With `create=True` a missing book is created. A new book uses the currency in
  `GNCWEB_CURRENCY`, or USD, until it has accounts. Otherwise a missing book is an error.
- The book must be SQLite. Convert XML first with `book.convert_to_sqlite(source, target)`.
- An unexpected failure during a write replies with code `engine`, then the worker exits with
  status 70, because memory may no longer match the file. Restart it. Do not replay.
- Run the supervisor from a module guarded by `if __name__ == "__main__"` (spawn needs it).

## Adding operations

Put them in `ops_<domain>.py`. The worker imports every such module.

    @op("things.create", write=True)
    def create(book, *, name, request_id=None):

- Mark one that only reads with `write=False`. The API refuses to run any other outside its
  write path, so an operation without a mark counts as a write.
- `book` is `web.engine.book.Book`: `.qof` (gnucash Book), `.root`, `.user`, `.readonly`,
  `.account(id, field)`, `.find_account(id)`, `.transaction(id)`, `.commodity(name)`,
  `.default_currency()`, `.request_guid(op, request_id)`.
- Validate everything first and raise `OpError` (or `invalid`, `not_found`, `conflict`) before
  changing anything. Any other exception in a write restarts the worker.
- Each write operation is one database transaction: a crash or failure anywhere inside it,
  even across many engine commits, leaves the file as it was. The engine alone does not give
  this. It saves a transaction and each split separately, and drops some save errors. After
  the first failure of any kind, the rest of the operation is refused and undone (see
  `sql_transaction.cpp`). Outside an operation, use `with book.atomic():` yourself.
- An `OpError` raised after something was saved counts as a fault: the file is undone but
  memory is not, so the worker answers `engine` and exits. The same goes for an inner
  `book.atomic()` that failed, even if the operation catches the error.
- Money: `parse_amount(text, fraction, field)` and `format_amount(numeric, fraction)`.
- Versions: `content_version(dict)` over the object's own fields, `check_version(given, now)`.
- Safe repeats: `guid = book.request_guid(op, request_id)`; if an object with that GUID exists,
  return it; otherwise `native.set_guid(new_object, guid)`. The id is stored in the book, so
  this survives a worker crash between saving and answering. The user is part of the id.
  If the object was deleted since, `request_guid` raises `conflict` on `request_id`. For that,
  the book remembers the last 5000 ids given to operations named `*.delete`, so give every
  operation that deletes something such a name and an `id` argument.
- Closed periods (`closing.py`): before entering anything on a date, call `check_open(book,
  date, field)`, and before changing a transaction, `check_not_closed(book, transaction)`.
  Moving a split to another lot changes the aging of its own date too: see `any_closed`. The engine's own `IsReadonlyByPostedDate` does not
  know about `closed_through`.
- `native.py` calls engine functions the bindings do not export, without changing upstream.

## Operations

`?` marks an optional argument. In updates, leaving an argument out means "keep", while an
explicit `None` is a value, so pass only the fields the client sent (`exclude_unset`).
Shapes are in `web/ARCHITECTURE.md`; additions are listed below.

| Operation | Arguments | Result |
|---|---|---|
| `book.info` | | `{currency, read_only, account_count}` |
| `book.currencies` | | list of `{code, name, fraction}` |
| `accounts.list` | | list of Account, whole tree, parents first |
| `accounts.get` | `id` | Account |
| `accounts.create` W | `name, type, parent_id?, currency?, code?, description?, placeholder?, hidden?, request_id?` | Account |
| `accounts.update` W | `id, version, name?, type?, parent_id?, currency?, code?, description?, placeholder?, hidden?` | Account |
| `accounts.delete` W | `id, version` | `{id, deleted}` |
| `accounts.register` | `account_id, limit?=100, cursor?, date_from?, date_to?, order?="desc"` | list of RegisterRow |
| `transactions.list` | `text?, date_from?, date_to?, amount_min?, amount_max?, account_id?, limit?=100, cursor?` | list of Transaction, newest first |
| `transactions.get` | `id` | Transaction |
| `transactions.create` W | `date, splits, description?, num?, notes?, currency?, request_id?` | Transaction |
| `transactions.update` W | `id, version, date?, description?, num?, notes?, splits?, confirm_reconciled?` | Transaction |
| `transactions.delete` W | `id, version, confirm_reconciled?` | `{id, deleted}` |
| `transactions.void` W | `id, version, reason, confirm_reconciled?` | Transaction |
| `transactions.unvoid` W | `id, version` | Transaction |

| `setup.charts` | | list of `{id, title, short_description, description, accounts: [{full_name, type}]}` |
| `setup.apply_chart` W | `chart, currency?` | list of Account |
| `setup.opening_balances` W | `date, balances: [{account_id, amount}], request_id?` | list of Transaction |
| `book.settings` | | `{company: {name, address, contact, phone, fax, email, website, tax_id}, fiscal_year_start, default_printed_note, closed_through, version}` |
| `book.update_settings` W | `version, company?, fiscal_year_start?, default_printed_note?, closed_through?` | as `book.settings` |

Customers and vendors take the same operations, and so do invoices and bills:

| Operation | Arguments | Result |
|---|---|---|
| `customers.list`, `vendors.list` | `text?, active?, limit?, cursor?` | list of Owner |
| `customers.get` | `id` | Owner |
| `customers.create` W | `name, request_id?`, Owner fields | Owner |
| `customers.update` W | `id, version`, Owner fields; `active=False` deactivates | Owner |
| `customers.open_items` | `id` | `{owner, documents, credits}` |
| `customers.activity` | `id, limit?, cursor?` | list of rows with `running_balance`, newest first |
| `customers.aging` | `date?, based_on?="due", owner_id?` | `{currencies: [{owners, totals, unlinked, ...}]}` |
| `terms.list`, `.get`, `.create` W, `.update` W | `name, description?, type?, due_days?, discount_days?, discount?, cutoff?` | Terms |
| `terms.due_date` | `id, date` | `{due_date}` |
| `tax_tables.list`, `.get`, `.create` W, `.update` W | `name, entries: [{account_id, type?, amount}]` | TaxTable |
| `invoices.list`, `bills.list` | `text?, status?, owner_id?, credit_note?, date_from?, date_to?, limit?, cursor?` | list of Document, without lines |
| `invoices.get` | `id` | Document |
| `invoices.create` W | `owner_id, lines?, date_opened?, number?, terms_id?, reference?, notes?, printed_note?, credit_note?, request_id?` | Document |
| `invoices.update` W | `id, version, lines?, date_opened?, number?, terms_id?, reference?, notes?, printed_note?` | Document |
| `invoices.print_data` | `id` | `{document, owner, company, terms}`: everything the PDF needs |
| `invoices.delete` W | `id, version` (drafts only) | `{id, deleted}` |
| `invoices.duplicate` W | `id, credit_note?, date_opened?, request_id?` | Document, a draft |
| `invoices.post` W | `id, version, date, due_date?, account_id?, memo?, apply_credit?` | Document |
| `invoices.apply_credit` W | `id, credit_ids?` | Document |
| `invoices.unpost` W | `id, version, confirm_reconciled?` | Document |
| `dashboard.get` | | see below |
| `payments.list` | `owner_id?, date_from?, date_to?, limit?, cursor?` | list of Payment |
| `payments.get` | `id` | Payment |
| `payments.create` W | `owner_id, date, amount, account_id, documents?: [{id, amount?}], posted_account_id?, refund?, transfer_amount?, memo?, number?, request_id?` | Payment |
| `payments.unapply` W | `id, version, document_id` | Payment |
| `payments.delete` W | `id, version, confirm_reconciled?` | `{id, deleted}` |

| `scheduled.list` | | list of Scheduled |
| `scheduled.get` | `id` | Scheduled |
| `scheduled.create` W | `name, frequency, start_date, splits, interval?=1, days?, weekend?="keep", end_date? or count?, enabled?, auto_create?, create_days_before?, remind_days_before?, description?, num?, notes?, currency?, request_id?` | Scheduled |
| `scheduled.update` W | `id, version`, any of the above | Scheduled |
| `scheduled.delete` W | `id, version` | `{id, deleted}` |
| `scheduled.due` | `today?` | list of Occurrence |
| `scheduled.upcoming` | `days?=30, today?` | list of Occurrence, those due included |
| `scheduled.preview` | `frequency, start_date, interval?, days?, weekend?, end_date? or count?, id?, dates?=6` | `{schedule_text, dates}`, the next dates before saving |
| `scheduled.process` W | `items: [{scheduled_id, date, action: "post" or "skip"}], today?` | `{transactions, posted, skipped}` |
| `scheduled.run_automatic` W | `id?, today?` | `{transactions, posted, problems: [{scheduled_id, name, problem}]}` |
| `budgets.list` | | list of Budget without amounts |
| `budgets.get` | `id` | Budget |
| `budgets.create` W | `name, start_date, frequency?="monthly", periods?=12, description?, request_id?` | Budget |
| `budgets.copy` W | `id, name, request_id?` | Budget |
| `budgets.update` W | `id, version, name?, description?, start_date?, frequency?, periods?` | Budget |
| `budgets.set_amounts` W | `id, version, amounts: [{account_id, period, amount or null}]` | Budget |
| `budgets.fill` W | `id, version, from_date?, account_ids?` | Budget |
| `budgets.report` | `id` | Budget without amounts, and `items` of `{account_id, account_name, name, parent_id, type, currency, periods: [Cell], total: Cell}`, and `totals` of all income and expenses, `{currency, periods, total}` for each currency |
| `budgets.delete` W | `id, version` | `{id, deleted}` |
| `securities.list`, `securities.get` | `id` for get | Security |
| `securities.create` W | `symbol, name, exchange?="OTHER", code?, places?=4, request_id?` | Security |
| `securities.update` W | `id, version, name?, code?` | Security |
| `prices.list` | `commodity?, currency?, limit?=100, cursor?` | list of Price, newest first |
| `prices.get` | `id` | Price |
| `prices.latest` | `commodity, currency?` | `{price: Price or null}` |
| `prices.add` W | `commodity, currency, date, price, request_id?` | Price |
| `prices.delete` W | `id, version` | `{id, deleted}` |
| `investments.buy` W | `account_id, date, shares, cash_account_id, price? or amount?, fee?, fee_account_id?, description?, notes?, request_id?` | Trade |
| `investments.sell` W | as `buy`, and `gain_account_id` | Trade |
| `investments.dividend` W | `account_id, date, amount, cash_account_id, income_account_id, description?, notes?, request_id?` | Trade |
| `investments.split` W | `account_id, date, new_shares, old_shares, price?, currency?, description?, notes?, request_id?` | Trade |
| `investments.work_out_gains` W | `account_id, gain_account_id` | `{id, items}` as `gains` |
| `investments.holdings` | | list of `{account_id, account_name, security, symbol, name, quantity, currency, cost, price, value, unrealised_gain, price_outdated, needs_gains}`, and `totals` of `{currency, cost, value, unrealised_gain}` |
| `investments.gains` | `account_id?, date_from?, date_to?` | list of `{transaction_id, date, account_id, account_name, security, currency, shares, proceeds, cost, gain}` |

W is a write. "List of" means `{"items": [...], "next_cursor": null}`. `limit` is 1 to 1000.

**Accounts.** `parent_id` is null at the top level, and `accounts.update` with
`parent_id=None` moves an account there. `type` is an engine name: BANK, CASH, ASSET, CREDIT,
LIABILITY, STOCK, MUTUAL, INCOME, EXPENSE, EQUITY, RECEIVABLE, PAYABLE, TRADING. `currency` is
`USD`, or `NAMESPACE::SYMBOL` for a security. `balance` covers the account alone;
`total_balance` (extra field) includes the accounts inside it, converted by the engine.
Balances are not part of `version`. Hide an account with `accounts.update(hidden=True)`.

**Split input:** `{id?, account_id, value, amount?, memo?, action?, reconcile?}`. `value` is in
the transaction's currency and values must add up to zero. `amount` is in the account's own
currency or units; it is required only when that differs. In an update, `splits` is the full
new list: keep a split by `id`, leave one out to remove it, omit `id` to add one.
`reconcile` may be set to `n` or `c` here; `y` comes from reconciling. A fetched split can be
sent back as it is.

**Reconciled splits.** Changing the account, value, amount or flag of a split marked `y` or
`f`, removing it, or deleting or voiding its transaction needs `confirm_reconciled=True`.
Otherwise the error is `conflict` with field `confirm_reconciled`. A changed split goes back
to `n`, and so does every split of a voided transaction that is restored.

**Trading accounts.** Books with that option on work normally. The engine adds the splits in
TRADING accounts and keeps them right after an edit, whether or not they are sent back. New
splits there are `invalid`.

**Refused with `conflict`:** editing a void transaction, or one that belongs to an invoice,
bill or payment; deleting an account that has children, transactions or other users. New
splits in RECEIVABLE and PAYABLE accounts are `invalid`; use the business operations.

**Transaction** also has `read_only_reason`, text or null. **RegisterRow** `transfer_label` is
the other account's full name, "Split transaction", or empty. A cursor whose row has gone
gives `stale`; start again from the first page.

**Amounts** must fit the currency (`60.005` USD is refused; `60.000` is fine). Output has at
least the currency's places. A stored value with no finite decimal form is returned as a
fraction such as `1/3` instead of being rounded.

## Invoices, bills and payments

- `notes` are private: they are for the people who keep the books, and never reach the PDF.
  `printed_note` is the text for the customer, such as how to pay, and is printed below the
  totals. Both can change only while the document is a draft. Copying an invoice keeps its
  printed note, but making a credit note from it does not. GnuCash itself keeps the printed note
  in the book but does not show it. A new invoice created without `printed_note` starts with
  `default_printed_note` from `book.settings`. Send "" for none. Bills and credit notes start empty.
- **Documents.** Status is `draft`, `open`, `partly_paid`, `paid`, `overdue`, or `credit` (a
  credit note with something left to use). Amounts are positive, credit notes included; look at
  `credit_note` for the direction. Only a draft can be edited or deleted.
- **Lines.** `discount_type` is `percent` or `amount`; `discount_how` is `before_tax`,
  `same_time` or `after_tax`. In an update, `lines` is the full new list, kept by `id`. Totals
  come from the engine and calculated fields sent back are ignored. Bills have no discounts,
  because the engine has none. Quantity and price take up to six decimal places. If the
  engine's 64-bit fractions cannot hold a line it is refused, since the engine would leave it
  out of the total with only a warning.
- **Currency.** A document uses the currency of its customer or vendor, and so must its line
  and tax accounts. A payment through an account in another currency needs `transfer_amount`.
- **Posting** freezes the terms and tax table as they were. Later changes to those affect
  drafts and future documents only.
- **Unposting** is refused with `conflict` while a payment or credit is applied. Undo that first.
- **Payments.** What the documents do not use stays as credit (`unused`). `apply_credit` uses it.
  `refund` gives credit back. Undo with `payments.delete`, or `payments.unapply` to keep the
  money as credit. Using a credit note makes a Payment of kind `credit` that moves no money.
  A refund can only be deleted, not unapplied.
- A credit note cannot use a tax table with a fixed-amount tax: the engine would charge that tax
  again. A fixed-amount discount on a credit note comes off the credit.
- **Dashboard.** `{currency, cash, receivables, receivables_overdue, customer_credit, payables,
  payables_overdue, vendor_credit, month, fiscal_year, recent}`. What is owed is positive, on open invoices or bills.
  `customer_credit` and `vendor_credit` are unused payments and credit notes, positive too.
  `receivables` less `customer_credit` is the balance of the receivable accounts, apart from any
  `unlinked` amount (see Aging). Payables work alike. `month` and
  `fiscal_year` are `{date_from, date_to, income, expense, net}` up to today. `cash` is the
  balance of BANK and CASH accounts. A figure is null if part of it has no price in the
  book's currency. `recent` is up to 15 of Transaction.
- **Numbers** come from the book's own counters and skip any number already in use.
- **Aging** comes from the engine's lots, as they stood on `date`. `unlinked` is any amount in
  receivable or payable accounts that belongs to nobody. It should be zero.
- `native_business.py` calls the few engine functions the bindings lack or cannot pass.

## Scheduled transactions

`frequency` is `once`, `daily`, `weekly`, `twice_monthly` (with `days`, such as `[1, 15]`; 31
is the last day), `monthly`, `end_of_month`, `quarterly` or `yearly`. A schedule made in the
desktop program that is none of these reads as `custom`. A monthly schedule from the 31st uses
the last day of shorter months. `weekend` moves a date to the Friday `before` or the Monday
`after`. With `before`, the start date can read back as another date in the same weekend, with
the same occurrences. Scheduled adds to its input `version, schedule_text, last_date, next_date, remaining,
problem`. `problem` says why it cannot be posted here, for example amounts with variables.
Such occurrences can only be skipped.

An Occurrence is `{scheduled_id, name, date, number, due, auto_create, description, currency,
splits, problem}`. Together, `scheduled_id` and `date` name it. The engine stores only the last
date it dealt with, so for each scheduled transaction the chosen dates have to be the oldest
ones, without a gap. Anything posted or skipped before gives `conflict`, and then nothing in
the request happens. `scheduled.run_automatic` is for a daily job and can run at any time.
Give it an `id` to post one scheduled transaction, so that a failure costs only that one.
Leave `today` out: it is the server's own date. The engine code is the desktop program's
"since last run" code. It needs Guile, which starts at the first use.

## Budgets

Amounts have the engine's signs, so income is negative, as in account balances. Cell is
`{budget, actual, difference}`, where `difference` is budget less actual, and `budget` is null
if there is none. A figure includes the accounts inside. An account's own amount wins over the
sum of those inside it. `budgets.fill` copies what happened from `from_date` on, by default a
year before the budget, for every income and expense account with activity.

## Prices and investments

A security's id is `EXCHANGE::SYMBOL`. A new price replaces the one of the same day. There are
no online quotes: the engine gets them by running Perl with Finance::Quote.

Trade is the Transaction with `realised_gain`, null unless it is a sale. The engine matches the
oldest shares first, and of several purchases on one day the last one first. It records each
gain in a transaction of its own. Returned capital, a split with money and no shares, does not lower
the cost used for a gain, though `holdings` does count it. A fee without `fee_account_id` is part of the cost, or comes
off the proceeds. Trades must follow the account's last sale or stock split.

`cost` and `gain` are null, and `needs_gains` true, while an account has sales that were never
matched, as in many imported books. `investments.work_out_gains` matches them. It refuses an
account where gains, or changes of cost, were entered by hand as splits without shares.
`price_outdated` means that the price is older than a stock split, so `value` is wrong.

Changing the money or date of a matched trade, or deleting one that later sales or stock splits
depend on, gives `conflict`. Delete the later ones first. Deleting a sale removes its gain.

## Setting up a book

    web/deploy/new_book.sh /path/to/book.gnucash --chart business [--currency USD]
        [--company "Name"] [--fiscal-year-start 01-01]
    web/deploy/new_book.sh --list

It never replaces a file, makes the book readable by its owner only, and leaves nothing behind
if it fails. Run it as the user the service runs as.

- Charts come from GnuCash (`share/gnucash/accounts/C`, its US English set) and `web/charts`,
  in the same format, through the engine's loader. Add-on charts without an Opening Balances
  account, and charts with securities, are left out. A chart goes only into an empty book.
- `setup.opening_balances` makes one transaction per account, all or none. Amounts use the
  engine's sign: money owed is negative. Zero amounts are skipped. An account that has an
  opening balance already gives `conflict`. Receivables and payables need their real invoices
  and bills, and securities a purchase.
- `book.settings` are GnuCash's own book options, so its reports and invoices use them.
  `fiscal_year_start` is `MM-DD`. `closed_through` is ours, kept in the book: the last day on
  which nothing can be entered or changed, or `None`. GnuCash can only close everything older
  than a number of days, a limit that moves every day, so desktop GnuCash does not enforce
  this date. If that limit is set too, the later of the two counts. The reconcile operations still work.
  An unused payment from a closed period cannot be used or refunded until the period is open
  again: that would change its aging. An unused credit note can, unless part of it was used
  before. Accounts can still move to another parent, which changes subtotals of old reports
  but no entry or total. A price dated after the period can still change the value of
  shares or foreign money in old reports, because GnuCash takes the closest price, and the
  morning after counts as closer than the same day. No entry or account balance changes.
  There is no year-end closing entry: the code for it is part of the desktop dialog. Reports
  work without one. Fields left out of `company` are kept.

## Storage

A new or converted book is built in a hidden folder beside its place and linked in only when
whole, so a crash leaves no half-made book. Opening refuses a file that lacks a table, its
book row or its root account: the engine would show it as an empty book. After each write
operation, an object left open for editing, or a transaction or other record left unsaved, is
a fault.

Opening a book for writing switches it to SQLite's write-ahead log, which is stored in the
file. Without this, a report or backup reading the book would make a save fail. An operation
that writes first waits up to 2 seconds for any other program that is writing. After that it
fails with `engine`, and the worker restarts. While the worker runs, copy the book only with SQLite's online backup
API: the newest changes may still be in `<book>-wal`. Inside the worker, never open the book
file directly, because closing it would drop SQLite's locks.

With 20,000 transactions (24 MB) the worker takes about 2.5 s to open the book and 170 MB of
memory. Typical times: account tree 5 ms, register page 30 to 60 ms, search 170 to 210 ms,
create 70 ms in an account with 20,000 splits and 3 ms in a small one, small edit 1 ms.

## Locks

While open for writing, the worker holds an `flock` on `<book>.weblock`, which the kernel
releases if it dies, and the engine keeps its own lock row naming host and PID. At start, a
row is cleared only if it names this host and that process is proven gone: the PID does not
exist, or `.weblock` shows it was a worker of ours whose PID now belongs to another process.
Anything else, including a row from another host, gives `unavailable`. XML lock files name
nobody, so they are never cleared. The host name must stay the same between restarts.

## Reconciling

| Operation | Arguments | Result |
|---|---|---|
| `reconcile.info` | `id` (account) | `{id, last_date, reconciled_balance, version}` |
| `reconcile.status` | `id, statement_date, ending_balance, marks?` | balances, `difference`, and the open splits up to that date |
| `reconcile.suggest` | `id, statement_date, ending_balance` | `{split_ids}`, null unless exactly one set adds up |
| `reconcile.finish` W | `id, statement_date, ending_balance, split_ids` | `{id, statement_date, count, ending_balance}` |
| `reconcile.history` | `id` | list of `{statement_date, count, change, reconciled_balance}` |
| `reconcile.undo` W | `id, statement_date, version` | as `info`, plus `undone_date, count` |

A reconciliation is known by its statement date, which GnuCash stores on every split it
covers. So history needs no table of its own and includes work done in the desktop program.
Two reconciliations with the same date count as one. A statement cannot be older than the
last one. Undo takes back only the latest and leaves its splits cleared (`c`). The desktop
option to reconcile an account together with the accounts inside it is not used.

In the API the draft is one per account, shared, and saved at every tick: leaving postpones
it and opening it resumes it. Ticks are sent as changes, so two people's both count;
finishing needs the current `version`.

    GET, POST, PATCH, DELETE  /accounts/{id}/reconcile
    POST /accounts/{id}/reconcile/marks      {split_ids, cleared}
    POST /accounts/{id}/reconcile/suggest
    POST /accounts/{id}/reconcile/entry      interest or a fee, added already ticked
    POST /accounts/{id}/reconcile/finish     {version}
    GET  /accounts/{id}/reconciliations      history, with `version` for undo
    POST /accounts/{id}/reconciliations/undo {statement_date, version, confirm}  admins only
    GET  /reconciliations/open

Undo without `confirm: true` answers `conflict` with field `confirm` and the warning to show.

## Importing

`import.find_account`, `import.prepare` and `import.confirm` W are described in
`ops_import.py`, and the whole feature in `web/importers/README.md`. `book.counts` gives
`{accounts, transactions}`. `python -m web.engine.convert` moves whole books to and from XML.
