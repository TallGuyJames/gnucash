# GnuCash web: architecture

A self-hosted web app that uses libgnucash as its accounting engine. No GTK interface.
One instance serves one book. Several businesses means several instances.

## Rules that do not bend

1. **Do not rewrite accounting logic.** Balances, posting, lots, payments, reconcile flags,
   recurrences and reports come from libgnucash. If a function is not reachable from Python,
   expose it; do not re-implement it. Never write to the book's tables with SQL.
2. **One writer.** Exactly one worker process opens the book read-write. Every request goes
   through its queue, one at a time.
3. **Exact money.** Amounts cross every boundary as decimal strings ("60.00"). Inside the
   engine layer they are GncNumeric built from integers. No float anywhere, Python or JS.
4. **Reject, do not repair.** The engine silently adds an Imbalance split to an unbalanced
   transaction. Validate everything before BeginEdit, so a rejected request changes nothing.
5. **Stale edits lose.** Every editable object carries a `version`. A write with an old
   version returns 409 and changes nothing.
6. **Never break a lock blindly.** A stale lock may be cleared only when it names this host
   and a PID that is proven dead.
7. **Upstream files.** Keep edits outside `web/` minimal and list each in `web/PATCHES.md`.
8. **This repository is public.** No real business names, hostnames, IP addresses, emails,
   secrets or book data. Tests use synthetic data and GnuCash's own sample files.

## Layout

    web/engine/    runs inside the worker; the only code that imports gnucash
    web/api/       FastAPI: auth, roles, audit, routes, supervisor. Never imports gnucash
    web/reports/   runs GnuCash's Scheme reports against a snapshot
    web/ui/        React 18, TypeScript strict, Vite, Tailwind, TanStack Router and Query
    web/tests/     pytest
    web/deploy/    systemd unit, install and backup scripts, no site-specific values

## Worker

`web/engine/worker.py` is a child process started by the API (`multiprocessing`, spawn).
Messages are plain dicts: `{"id", "op", "args", "user"}` in, `{"id", "ok", "result"}` or
`{"id", "ok": false, "error": {"code", "message", "field"}}` out. Operations register with
`@op("transactions.create", write=True)`, or `write=False` if they only read, and take keyword arguments. Each domain has its own module
(`ops_accounts.py`, `ops_transactions.py`, ...) so that people can work in parallel.

- Error codes: `invalid` 422, `not_found` 404, `stale` 409, `conflict` 409, `read_only` 403,
  `engine` 500, `unavailable` 503.
- If the worker dies, the supervisor fails the request in flight with 503, restarts the
  worker, and never replays a write.
- Creates accept `request_id`. A repeat with the same id returns the first result.
- `version` is a hash of the object's own content, computed from the engine.

## Storage

- `GNCWEB_BOOK`: path of the SQLite book. The engine writes at each CommitEdit.
- `GNCWEB_DATA/app.db`: users, roles, audit log, idempotency keys, import drafts. Plain
  sqlite3 in WAL mode. Nothing accounting-related that the book can hold goes here.
- Reports and backups use a consistent snapshot made with SQLite's online backup API.

## Identity

Cloudflare Access sits in front. The API verifies the `Cf-Access-Jwt-Assertion` signature,
issuer and audience on every request (`GNCWEB_CF_TEAM`, `GNCWEB_CF_AUD`), then looks up the
email in `app.db`. Unknown emails get 403. `GNCWEB_ADMIN_EMAIL` seeds the first admin.
Roles: `viewer`, `editor`, `admin`. `GNCWEB_DEV_USER` works only when the server is bound
to 127.0.0.1, and startup fails if it is set together with any other bind address.
Writes also require a same-origin `Origin` header.

## HTTP

- Everything is under `/api/v1`. JSON, snake_case, ISO dates (`YYYY-MM-DD`), decimal strings.
- Objects are identified by their GnuCash GUID (32 hex).
- Lists: `?limit=&cursor=`, response `{"items": [], "next_cursor": null}`.
- Errors: `{"error": {"code", "message", "field"}}`. Messages are plain sentences.
- FastAPI serves the built UI from `web/ui/dist`.
- Every successful write adds an audit row: time, email, operation, object, before, after.

## Shapes shared by API and UI

    Account      {id, name, full_name, code, description, type, parent_id, currency,
                  placeholder, hidden, balance, reconciled_balance, version}
    Split        {id, account_id, account_name, memo, action, value, amount, reconcile}
    Transaction  {id, date, num, description, notes, currency, splits[], void, void_reason,
                  version}
    RegisterRow  {transaction, split_id, amount, running_balance, transfer_label}

`balance` uses the engine's sign (debits positive). The UI flips the sign for credit
accounts with one helper, driven by account type.
