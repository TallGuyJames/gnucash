import { useMutation, useQueryClient } from '@tanstack/react-query'
import { createRoute, Link } from '@tanstack/react-router'
import { useState } from 'react'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { AccountPicker } from '@/components/account-picker'
import { DataTable } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { ConfirmDialog } from '@/components/dialog'
import { ImportColumns } from '@/components/import-columns'
import { ConfirmProblem, useConfirmImport, Working, type Confirm } from '@/components/import-confirm'
import { ImportReview } from '@/components/import-review'
import { NamedMoney } from '@/components/money'
import { Page, Sheet, ShowMore } from '@/components/page'
import { Loading, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Field, Input } from '@/components/ui'
import { api, isStale, messageOf } from '@/lib/api'
import { asOnStatement, count, hasStatements, type ImportDraft, type ImportListed } from '@/lib/bank'
import { useImport, useImports, useStoreImport } from '@/lib/bank-queries'
import { showTime } from '@/lib/dates'
import { MAX_FILE, tooBig } from '@/lib/files'
import { useAccounts } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Page as Listed } from '@/lib/types'

export const importListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/import',
  validateSearch: (search) => z.object({ account_id: z.string().optional().catch(undefined) }).parse(search),
  component: function ImportList() {
    const { account_id } = importListRoute.useSearch()
    const canEdit = useCan('editor')
    return (
      <Page title="Import a statement">
        {canEdit ? <Upload key={account_id} start={account_id ?? null} /> : <Notice tone="info">You can look at this book, but not change it. Ask an admin if you need to.</Notice>}
        <Imports status="open" title="Not finished" />
        <Imports status="done" title="Imported" />
      </Page>
    )
  },
})

function Upload({ start }: { start: string | null }) {
  const navigate = importListRoute.useNavigate()
  const client = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [account, setAccount] = useState(start)
  const upload = useMutation({
    mutationFn: (chosen: File) => api<Listed<ImportDraft>>('POST', '/imports', { params: { filename: chosen.name, account_id: account }, body: chosen }),
    onSuccess: async ({ items }) => {
      void client.invalidateQueries({ queryKey: ['imports'] })
      const [first] = items
      if (items.length === 1 && first) {
        // A new kind of CSV: show how it was read before anything else.
        const step = first.statement.csv && !Object.keys(first.options).length ? 'columns' : undefined
        await navigate({ to: '/import/$importId', params: { importId: first.id }, search: { step } })
      } else {
        setFile(null)
        toast(`${count(items.length, 'statement')} found in this file. They are listed below`)
      }
    },
  })
  return (
    <Sheet>
      <form
        noValidate
        className="max-w-xl space-y-4 px-4 py-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (file && !upload.isPending) upload.mutate(file)
        }}
      >
        <p>Download the statement from your bank as OFX, QFX, QIF or CSV, then choose the file here. Nothing goes into the book until you have checked it.</p>
        <Field label="File" error={file && tooBig(file) ? `This file is larger than ${MAX_FILE} MB. Download a shorter period.` : undefined}>
          <Input
            type="file"
            accept=".ofx,.qfx,.qif,.csv,.tsv,.txt"
            className="h-auto py-1.5 file:mr-3 file:rounded file:border-0 file:bg-rule file:px-3 file:py-1 file:font-medium file:text-ink pointer-coarse:h-auto"
            onChange={(e) => (upload.reset(), setFile(e.target.files?.[0] ?? null))}
          />
        </Field>
        <Field label="Account" hint="Leave this empty for OFX and QFX files from an account you have imported before.">
          <AccountPicker value={account} onChange={setAccount} allow={hasStatements} />
        </Field>
        {upload.error && <Notice tone="danger">{messageOf(upload.error)}</Notice>}
        <Button type="submit" variant="primary" disabled={!file || tooBig(file)} busy={upload.isPending}>
          {upload.isPending ? 'Reading the file' : 'Read the file'}
        </Button>
      </form>
    </Sheet>
  )
}

function Imports({ status, title }: { status: 'open' | 'done'; title: string }) {
  const list = useImports(status)
  const { byId } = useAccounts()
  if (!list.items.length && !list.error) return null
  const name = (i: ImportListed) => (
    <Link to="/import/$importId" params={{ importId: i.id }} search={{}} className="break-all underline underline-offset-2">
      {i.file_name}
    </Link>
  )
  const account = (i: ImportListed) => (i.account_id ? byId.get(i.account_id)?.name : i.name || 'No account yet')
  const when = (i: ImportListed) => `${i.updated_by}, ${showTime(i.updated_at)}`
  return (
    <section className="pt-8">
      <h2 className="px-4 pb-2 font-semibold md:px-0">{title}</h2>
      <Sheet>
        <QueryState query={{ ...list, data: list.data && list.items }}>
          {(items) => (
            <DataTable
              label={title}
              rows={items}
              rowKey={(i) => i.id}
              columns={[
                { key: 'name', header: 'File', className: 'w-[34%]', cell: name },
                { key: 'account', header: 'Account', cell: account },
                { key: 'rows', header: 'Rows', align: 'right', cell: (i) => <span className="figures">{i.row_count.toLocaleString()}</span> },
                { key: 'when', header: status === 'open' ? 'Last changed' : 'Imported by', className: 'w-[34%] pl-8', cell: when },
              ]}
              phone={(i) => (
                <div>
                  {name(i)}
                  <div className="text-sm text-ink-soft">
                    {account(i)}, {count(i.row_count, 'row')}
                    <span className="block break-words">{when(i)}</span>
                  </div>
                </div>
              )}
            />
          )}
        </QueryState>
        <ShowMore query={list} />
      </Sheet>
    </section>
  )
}

export const importRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/import/$importId',
  validateSearch: (search) => z.object({ step: z.literal('columns').optional().catch(undefined) }).parse(search),
  component: function ImportPage() {
    const { importId } = importRoute.useParams()
    const query = useImport(importId)
    if (query.data) return <OneImport key={importId} draft={query.data} />
    return (
      <Page title="Import a statement" above={<Back />}>
        <Sheet><QueryState query={query}>{() => <Loading />}</QueryState></Sheet>
      </Page>
    )
  },
})

const Back = () => (
  <Link to="/import" search={{}} className="underline underline-offset-2">
    Import
  </Link>
)

function OneImport({ draft }: { draft: ImportDraft }) {
  const canEdit = useCan('editor')
  const { step } = importRoute.useSearch()
  const navigate = importRoute.useNavigate()
  const client = useQueryClient()
  const { byId } = useAccounts()
  const { store } = useStoreImport(draft.id)
  // Held here, so that what the server said about a lost answer survives the change of screen.
  const confirm = useConfirmImport(draft)
  const [leaving, setLeaving] = useState(false)
  const [moving, setMoving] = useState(false)
  const account = draft.account_id ? byId.get(draft.account_id) : undefined
  const editable = canEdit && (draft.status === 'options' || draft.status === 'review')
  const columns = draft.status === 'options' || (step === 'columns' && draft.status === 'review')

  const setAccount = useMutation({
    mutationFn: (account_id: string) => api<ImportDraft>('PUT', `/imports/${draft.id}/options`, { body: { version: draft.version, account_id } }),
    onSuccess: async (next) => {
      await store(next)
      setMoving(false)
    },
  })
  const discard = useMutation({
    mutationFn: () => api<unknown>('DELETE', `/imports/${draft.id}`, { params: { version: draft.version } }),
    onSuccess: async () => {
      toast(`${draft.file_name} removed`)
      await navigate({ to: '/import', search: {} })
      client.removeQueries({ queryKey: ['import', draft.id] })
      void client.invalidateQueries({ queryKey: ['imports'] })
    },
  })
  const problem = setAccount.error ?? discard.error

  return (
    <Page
      title={draft.file_name}
      above={<Back />}
      aside={
        account && !moving ? (
          <p>
            Into <span className="font-semibold">{account.full_name}</span>
            {editable && (
              <button type="button" className="ml-2 underline underline-offset-2" onClick={() => setMoving(true)}>
                Change
              </button>
            )}
          </p>
        ) : undefined
      }
      actions={
        editable && (
          <>
            {!columns && (draft.statement.csv || draft.statement.format === 'qif') && (
              <Button onClick={() => void navigate({ to: '.', search: { step: 'columns' } })}>{draft.statement.csv ? 'Change columns' : 'Change date format'}</Button>
            )}
            <Button onClick={() => setLeaving(true)}>Remove this import</Button>
          </>
        )
      }
    >
      <div className="space-y-3 [&:not(:empty)]:mb-4">
        {editable && (!account || moving) && (
          <Sheet className="px-4 py-4">
            <Field className="max-w-md" label="Which account is this statement for?" hint={account ? 'Choices already made about the rows start again.' : undefined}>
              <AccountPicker value={draft.account_id} onChange={(id) => id && id !== draft.account_id && setAccount.mutate(id)} allow={hasStatements} />
            </Field>
            {draft.statement.name && !account && <p className="pt-2 text-ink-soft">The file calls it {draft.statement.name}.</p>}
            {setAccount.isPending && <p role="status" className="pt-2 text-ink-soft">Looking for transactions that are already there</p>}
          </Sheet>
        )}
        {problem && (
          <Notice tone="danger" actions={isStale(problem) && <Button size="sm" onClick={() => void client.invalidateQueries({ queryKey: ['import', draft.id] })}>Reload</Button>}>
            {isStale(problem) ? 'Someone else changed this import. Reload to see how it is now.' : messageOf(problem)}
          </Notice>
        )}
        {draft.imported_before && draft.status !== 'done' && (
          <Notice>
            {draft.imported_before.by} already imported this same file, {showTime(draft.imported_before.at)}. Rows that are already in the book are skipped below, or wait for your choice.
          </Notice>
        )}
        {draft.status !== 'done' && draft.statement.warnings.map((warning) => <Notice key={warning}>{warning}</Notice>)}
      </div>

      {draft.status === 'done' ? (
        <Done draft={draft} />
      ) : !canEdit ? (
        <Notice tone="info">This import is not finished. Someone who can edit has to check it.</Notice>
      ) : draft.status === 'confirming' ? (
        <Unanswered draft={draft} confirm={confirm} />
      ) : columns ? (
        <ImportColumns draft={draft} account={account} onDone={() => void navigate({ to: '.', search: {} })} />
      ) : account ? (
        // Another account means other matches, so begin again.
        <ImportReview key={account.id} draft={draft} account={account} confirm={confirm} />
      ) : (
        <p className="px-4 text-ink-soft md:px-0">{count(draft.rows.length, 'row')} in this file. Choose the account to see them.</p>
      )}
      <ConfirmDialog
        open={leaving}
        onClose={() => setLeaving(false)}
        title="Remove this import?"
        description="The file and your choices about it are removed. The book does not change."
        confirmLabel="Remove import"
        busy={discard.isPending}
        error={discard.error ? messageOf(discard.error) : undefined}
        onConfirm={() => discard.mutate()}
      />
    </Page>
  )
}

/** The last confirm was cut off. Asking again tells us, and finishes it if need be. */
function Unanswered({ draft, confirm }: { draft: ImportDraft; confirm: Confirm }) {
  const rows = draft.rows.filter((r) => r.action === 'add' || r.action === 'match').length
  return (
    <div className="space-y-4">
      <Notice actions={<Button size="sm" busy={confirm.busy} onClick={confirm.run}>Finish this import</Button>}>
        {confirm.error
          ? <ConfirmProblem error={confirm.error} draft={draft} />
          : 'This import was started, but it is not known yet whether it finished. Someone may be running it right now. Finishing it is safe: nothing is added twice.'}
      </Notice>
      {confirm.busy && <div className="px-4 md:px-0"><Working rows={rows} /></div>}
    </div>
  )
}

function Done({ draft }: { draft: ImportDraft }) {
  const { byId } = useAccounts()
  const canEdit = useCan('editor')
  const account = draft.account_id ? byId.get(draft.account_id) : undefined
  const added = draft.result?.created.length ?? 0
  const matched = draft.result?.matched.length ?? 0
  const { ending_balance, ending_date } = draft.statement
  return (
    <Sheet className="space-y-3 px-4 py-6">
      <h2 className="font-semibold">{added ? `${count(added, 'transaction')} added` : 'Nothing was added'}</h2>
      {matched > 0 && <p>{count(matched, 'transaction')} already in the book marked as cleared.</p>}
      <p className="text-ink-soft">
        Imported by {draft.updated_by}, {showTime(draft.updated_at)}.
      </p>
      {account && ending_balance && (
        <p>
          The bank gives a balance of <NamedMoney value={asOnStatement(ending_balance, account)} currency={account.currency} />
          {ending_date && <> on <DateText date={ending_date} /></>}.
        </p>
      )}
      {account && (
        <div className="flex flex-wrap gap-2 pt-1">
          {canEdit && (
            <Button asChild variant="primary">
              <Link to="/reconcile/$accountId" params={{ accountId: account.id }}>Reconcile {account.name}</Link>
            </Button>
          )}
          <Button asChild>
            <Link to="/accounts/$accountId" params={{ accountId: account.id }}>Open the account</Link>
          </Button>
          <Button asChild>
            <Link to="/import" search={{}}>Import another file</Link>
          </Button>
        </div>
      )}
    </Sheet>
  )
}
