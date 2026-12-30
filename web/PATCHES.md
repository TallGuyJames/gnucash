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

## Equity statement after closing the year

- `gnucash/report/reports/standard/equity-statement.scm`: new option "Leave closing entries out of
  investments and withdrawals", off by default, so the report is unchanged unless asked. Closing
  entries (the engine's closing flag, or the report's own text pattern) moved the year's expenses
  through equity and added the same amount to both figures. The web app always turns it on.
- `gnucash/report/reports/standard/test/test-equity-statement.scm`: three checks with it on.

## Scheduled transactions, budgets and investments

No upstream file is changed. The Python bindings leave these parts out, so
`web/engine/planning.cpp` calls the installed libraries directly.

## Trial balance columns

- `gnucash/report/reports/standard/trial-balance.scm`: the headings and totals left one column per
  account level, but account rows use one column for the name. Debits had no heading, and credits
  stood under "Debit". All rows now use one column for the name.
