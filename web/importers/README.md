# Bank statement files

Reads OFX and QFX (old SGML style and XML style), QIF bank, cash and card registers, and CSV.
The folder is not called `import` because Python reserves that word.

## Why not GnuCash's own importers

- They are built only with the desktop program, and their code creates GTK windows as it goes.
  `libofx` hands each transaction to a callback in `gnc-ofx-import.cpp` that does this.
- The CSV tokenizer is free of GTK, but it is a thin layer over boost. The parts worth
  having, the column handling, sit behind the import assistant.
- `libofx` would add a C++ parser and OpenSP, which do expand entities, to a job that takes
  files from strangers. The QIF importer is Scheme that runs inside the engine process.

So these are small readers that use only the standard library. What decides how the books
turn out still comes from the engine: the bank's transaction id goes in the same `online_id`
slot, the account number in the account's own `online_id`, and suggestions come from and
train the same Bayesian data (`gnc_account_imap_*`), on the same words. An account taught
here is known to the desktop program, and the other way round.

## Safety

`child.py` reads each file in a new process with no environment, no files, no children,
768 MB of memory and 20 seconds of processor time. No XML parser is used: OFX is read as a
flat run of tags, so nothing is expanded or fetched, and a file with a DOCTYPE is refused.
At most 5,000 transactions per file. Anything a reader cannot be sure of is said, not
guessed: a row with an unreadable date or amount is shown with its `problem` and cannot be
imported, and `needs` asks for the date order when every date could be read both ways
(`01/02/2026`), or the decimal mark when amounts look like `1,234`.

QIF transactions divided between categories arrive as one amount, with a warning.
Investment transactions are left out, with a warning.

## Duplicates

`match.kind` on a row, in the order they are looked for. One transaction in the book answers
for one row only, so two equal purchases on one day stay two.

| kind | meaning | starts as |
|---|---|---|
| `imported` | the bank's id, amount and date match, or an earlier import made it | skip |
| `changed` | the bank's id matches, the amount or date does not | review |
| `same` | same amount, same day | match |
| `near` | same amount, up to 4 days apart, or under another bank id (`other_id`) | review |

`review` means a person has to choose; confirm refuses until they have. Without ids, a row
from an earlier statement matches only its own date, so Tuesday's coffee is not taken for
Monday's. To "match" marks the existing transaction cleared and gives it the bank's id if it
has none. It changes nothing else.

Some banks reuse ids. An id seen on different transactions in one file is ignored, and an id
from an earlier statement counts only if the date is within 4 days. Some banks give the
same payment a new id in each download, so an equal payment within 4 days under another id is
for a person to decide. If there are many, the statement carries a warning.

## Confirming

All chosen rows are saved in one database transaction, or none are. Each new transaction's
GUID is made from the draft and row number, so confirming again, even after a crash, finds
the first ones. If someone else added the same rows in the meantime, confirm answers `stale`
and the draft is refreshed with the new matches.

## API

All under `/api/v1`. Uploads are the raw file, sent as `application/octet-stream`.

    POST   /imports?filename=&account_id=     {items: [draft]}, one per account in the file
    GET    /imports?status=open|done          without the rows
    GET    /imports/{id}
    PUT    /imports/{id}/options              {version, account_id?, date_format?, decimal?, mapping?}
    PATCH  /imports/{id}                      {version, rows: [{row, action?, account_id?, description?}]}
    POST   /imports/{id}/confirm              {version}
    DELETE /imports/{id}?version=

- `status` is `options` (see `statement.needs`, and `statement.csv` for the columns), then
  `review`, then `done` with `result: {created, matched}`. It is `confirming` if the answer
  was lost: confirm again to settle it.
- `action` is `add`, `match`, `skip` or `review`. Rows to add need an `account_id`.
- CSV `mapping`: `{delimiter, skip, date, description, amount | money_in and money_out,
  memo, num, category, fitid, negate}`, columns counted from 0. It is remembered per account
  and used again only for files with the same heading. `negate` is for card statements that
  show purchases as positive.
- `imported_before` is set when this very file was already confirmed into this account.
- An import that nobody has touched for 30 days is thrown away, with its file.
- An uploaded file is deleted once all its drafts are confirmed or thrown away.

Whole books, admins only:

    GET    /book/export      a compressed GnuCash XML book
    POST   /book/import      only into an empty book

Importing converts the file in a limited process, then swaps it in while the worker is
stopped. Dates that were postponed in the desktop program cannot be kept: the engine saves them only
in XML. The import then answers `conflict` with the field `confirm_lost_dates` and names them, and goes
on only when sent again with `?confirm_lost_dates=true`. If the server dies on the way, the next start finds the old book or the new one, whole. The empty book it replaced and the uploaded file stay in `GNCWEB_DATA/replaced/`.
