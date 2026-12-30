# Changes to upstream files

Everything else we add lives under `web/`.

## Reports without a GUI

With `WITH_GNUCASH=OFF`, the report library, its Scheme modules, the stylesheets and the
standard reports are now built, tested and installed without GTK or WebKit. With
`WITH_GNUCASH=ON` the GTK code and the real GUI modules are used as before.

- `CMakeLists.txt`: always enters `gnucash/`.
- `gnucash/CMakeLists.txt`: without `WITH_GNUCASH`, builds only `report/` and stops.
- `gnucash/report/CMakeLists.txt`: links GTK, and defines `WITH_GTK`, only with `WITH_GNUCASH`.
- `gnucash/report/gnc-report.cpp`: without `WITH_GTK`, the default report font is "Arial",
  which was already the fallback when no window is open.
- `gnucash/report/stylesheets/CMakeLists.txt`: depends on `scm-gnc-html`, not the `gnc-html` library.
- `gnucash/report/headless/` (new): small Scheme stand-ins for `(gnucash html)` and
  `(gnucash gnome-utils)`, which are the only GUI modules the reports import. They hold the URL
  builder, a progress call that does nothing, and "is the GUI running" (no). Used only without
  `WITH_GNUCASH`. If upstream adds a URL type to `gnc-html.cpp`, add it to `headless/html.scm`.

## Cleared references reach the database

Cherry-picked from upstream's `stable` branch, commit `abd4f5e476`, which is newer than 5.18:
`libgnucash/backend/sql/gnc-sql-column-table-entry.cpp`, with its own test in
`libgnucash/backend/dbi/test/`. Without it, clearing a customer's terms or tax table, or taking
a payment out of a document's lot, looks right until the book is reopened, when the old link
comes back. Drop it when moving to a release that has it.

## Invoice lines loaded from a database can be saved again

`libgnucash/engine/gncEntry.c`, `qofEntrySetInvDiscHow`: `gncEntryBeginEdit` moved below the early
return. The SQL backend calls this for every line it loads, and with the usual discount setting it
returned with the edit left open. Every later change to that line then looked right and was
never written. Upstream's `stable` still has this in December 2026.
`test_everything_can_be_changed_after_a_restart` in `web/tests/engine/` covers it.

## Equity statement after closing the year

- `gnucash/report/reports/standard/equity-statement.scm`: new option "Leave closing entries out of
  investments and withdrawals", off by default, so the report is unchanged unless asked. Closing
  entries (the engine's closing flag, or the report's own text pattern) moved the year's expenses
  through equity and added the same amount to both figures. The web app always turns it on.
- `gnucash/report/reports/standard/test/test-equity-statement.scm`: three checks with it on.

## Scheduled transactions, budgets and investments

No upstream file is changed. The Python bindings leave these parts out, so
`web/engine/planning.cpp` calls the installed libraries directly.
