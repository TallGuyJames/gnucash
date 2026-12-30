# Web front end

React 18, TypeScript strict, Vite, Tailwind 3, TanStack Router and Query. The API contract is
`../ARCHITECTURE.md`.

    npm ci
    npm run dev        # http://localhost:5173, sends /api to GNCWEB_API (default 127.0.0.1:8000)
    npm test           # vitest
    npm run lint
    npm run build      # type check, then dist/, which the API serves

The API refuses writes from another origin. The dev proxy keeps the browser's Host header, so
writes work there; do not set `changeOrigin`.

## Add a screen

1. `src/routes/<name>.tsx`: export a route made with `createRoute({ getParentRoute: () => rootRoute, path, component })`.
2. `src/app/routes.ts`: add it to the list.
3. `src/app/nav.ts`: set `ready: true` on its menu line (or add one). `needs` hides it from lower roles.

A list screen is about this much:

    const things = usePaged<Thing>(['things'], '/things')
    <Page title="Things" actions={useCan('editor') && <Button variant="primary">New thing</Button>}>
      <Sheet>
        <QueryState query={things}>
          {() => <DataTable label="Things" columns={columns} rows={things.items} rowKey={(t) => t.id} phone={(t) => t.name} />}
        </QueryState>
        <ShowMore query={things} />
      </Sheet>
    </Page>

## Money

Amounts are decimal strings. Use `lib/money.ts` (`add`, `negate`, `compare`, `format`, `parseInput`,
`withPlaces`); it runs on BigInt. `Number()` and `parseFloat` fail the lint. The engine may send
`"1/3"` for a value with no finite decimal form: it can be shown, not added.

The API uses the engine's sign, debits positive. `forDisplay(amount, account.type)` is the only place
that flips it. Balances and totals come from the engine; do not add them up here.

## Shared pieces (`src/components`)

| Piece | Use |
|---|---|
| `Page`, `Sheet`, `ShowMore` | every screen; also sets the tab title with the business name |
| `Money`, `MoneyInput` | amounts, always in a right-aligned column. The input holds raw text; read it with `parseInput` |
| `DateInput`, `DateText` | dates; `+`, `-` and `t` change the day |
| `AccountPicker` | choose an account by typing. `allow` limits the list, for example to receivables |
| `DataTable` | rows on a desktop, blocks on a phone (`phone`), `expanded` for an editor under a row |
| `FormDialog`, `ConfirmDialog`, `Modal` | small forms and questions. The button says what it does |
| `Field`, `Input`, `Select`, `Textarea`, `Checkbox`, `Button`, `Tag` | `Field` links label, hint and error to its one control |
| `Loading`, `Empty`, `ErrorState`, `Notice`, `QueryState` | the states every screen needs |
| `StaleNotice` | after a 409 `stale`: shows their version, keeps what was typed |
| `RowMenu` | the "..." at the end of a row |
| `TransactionEditor`, `TransactionView`, `TransactionTable` | any transaction, anywhere |
| `toast` | confirms success. Problems stay on screen next to their cause |

Copy `account-dialog.tsx` for a form with react-hook-form, zod, clashes and field errors.

## Writes

- `useWrite(run, { onSuccess, onError })` refreshes every query afterwards.
- Creates send `request_id: requestId.idFor(body)` from `useRequestId()`, and call `requestId.done()`
  on success. The same content keeps its id, so a retry after a lost answer is safe.
- Updates and deletes send the `version` the person was looking at. Keep that object in state, not
  the live query, so a background refresh cannot change it under an open form.
- `useCan('editor')` hides what a role cannot do. The server is what enforces it.
- `useUnsavedWarning(dirty)` guards long forms.
- A list that opens an editor in place calls `mayCloseEditor()` before it opens another row, so typed work is
  never dropped unseen.
- `FormDialog` locks its fields while `busy`, because it closes when the save works. A form of your own must do the same
  (`<fieldset disabled>`) or ignore typing (see `edit` in `transaction-editor.tsx`). When a form clears itself
  after a save, move the focus first: leaving a money field writes its tidied text back.
- `useSaveQueue(send)` saves many small changes as they are made, one request at a time: ticks when
  reconciling, choices when importing. What is not saved yet stays in `pending`, also after a failure.
- A `body` that is a `File` or `Blob` goes out as it is. `download(path)` fetches a file, so that a
  refusal can be shown.
- Mark a bar that sticks to the bottom with `data-bottom-bar`, and toasts keep clear of its button.

## Look

A ledger pad: green-tinted paper, banded rows, red ink for negatives, a double rule under a final
total (`.grand-total`). The company's colour fills the side bar and the main button and nothing else,
so nobody posts to the wrong book. Use the colour names in `tailwind.config.js`, never raw colours;
they carry light and dark. Text is sentence case and plain.

`md:` starts at 1120px, the least width that holds the side bar and a full register. Below it `useIsPhone()` is
true and rows are stacked, on tablets too. The two must stay equal.

## Content security policy

The server sends a strict policy: no inline scripts, no `<style>` tags. React's `style` prop is fine.
Radix Select and ScrollArea inject styles, so do not add them. `react-remove-scroll` does too and is
replaced by a stub in `vite.config.ts`. Show a report with
`<iframe src={url} sandbox="allow-same-origin allow-modals">`, not `srcdoc` or a blob, which lose its styles. `npm run preview` sends the same policy.

## Tests

`renderApp(path, { role, replies })` in `src/test/app.tsx` runs the whole app against a pretend
server and records every call.

## Reports, setup and settings

- The report form is built from `GET /reports`, so a new report or option needs no change here. A new option *type* needs a
  case in `components/report-options.tsx`. Customer, vendor, invoice and budget choices come from `/customers`, `/vendors`,
  `/invoices` and `/bills`, and `/budgets`. While a route answers 404 the form says there are none yet.
- The options of the report on screen are in the address (`?with=`), so Back works and a report can be bookmarked.
- The finished page is shown in an iframe with `sandbox="allow-same-origin allow-modals"`. Never add `allow-scripts`:
  the two together undo the sandbox. A page the server no longer keeps is noticed because its answer is not HTML.
- `/setup` opens by itself for an admin when the book has no accounts. Its company step and the settings screen share
  `components/company-form.tsx`.

## Customers, vendors, invoices, bills and payments

- Both sides share one set of screens. `SIDES` in `lib/business.ts` holds the words and addresses that differ.
- The server works out every total. While a draft has unsaved changes, each line shows quantity times price, less its
  discount when that needs no tax rules (`lineTotal`).
- A new invoice starts with `default_printed_note` from the settings and always sends `printed_note`, so an emptied one
  stays empty. Bills and credit notes do not take it.
- Terms and tax left alone are not sent, so the server applies the customer's or vendor's usual ones.
- Fields of a line that the screen does not show go back exactly as they came. Bills have no discount.
- A payment amount that was typed is never changed by the rows below it, nor the other way round. What is left stays as credit.
- Pass the currency to `parseInput`, so `£5` on a dollar invoice is refused.
- `notes` on a document are private. Existing books may hold remarks there that a customer must not see, so never print them.
- Filters are in the address: the overview links to `/bills?status=overdue`.
