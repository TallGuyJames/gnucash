import { useMutation, useQueryClient } from '@tanstack/react-query'
import { createRoute, Link } from '@tanstack/react-router'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { ConfirmDialog } from '@/components/dialog'
import { Page, Sheet } from '@/components/page'
import { Loading, Notice } from '@/components/states'
import { Button, Field, Input } from '@/components/ui'
import { api, ApiError, download, messageOf } from '@/lib/api'
import { count } from '@/lib/bank'
import { MAX_FILE, saveFile, tooBig } from '@/lib/files'
import { useAccounts } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { AdminsOnly } from './users'

export const bookFileRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/book-file',
  component: function BookFile() {
    return useCan('admin') ? (
      <Page title="Whole book">
        <div className="max-w-3xl space-y-4">
          <Export />
          <Import />
        </div>
      </Page>
    ) : (
      <AdminsOnly title="Whole book" />
    )
  },
})

function Export() {
  const run = useMutation({
    mutationFn: () => download('/book/export'),
    onSuccess: ({ file, name }) => saveFile(file, name || 'book.gnucash'),
  })
  return (
    <Sheet className="space-y-3 px-4 py-4">
      <h2 className="font-semibold">Export</h2>
      <p>Download the whole book as a GnuCash file. The GnuCash desktop program opens it as it is, and you can keep it as a copy outside this server.</p>
      <Notice>The file holds every account, transaction, customer and vendor, and it has no password. Anyone who gets it can read all of it.</Notice>
      <p className="text-ink-soft">People, their access and the history of changes are not in it. Changes made to the file later do not come back here.</p>
      {run.error && <Notice tone="danger">{messageOf(run.error)}</Notice>}
      <Button variant="primary" busy={run.isPending} onClick={() => run.mutate()}>
        {run.isPending ? 'Preparing the file' : 'Export the book'}
      </Button>
      {run.isSuccess && <p role="status">Saved as {run.data.name}. Look in your downloads folder.</p>}
    </Sheet>
  )
}

function Import() {
  const accounts = useAccounts()
  const client = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [asking, setAsking] = useState(false)
  const run = useMutation({
    mutationFn: ({ chosen, loseDates }: { chosen: File; loseDates: boolean }) =>
      api<{ accounts: number; transactions: number }>('POST', '/book/import', { body: chosen, params: loseDates ? { confirm_lost_dates: true } : {} }),
    // Everything is different now, the currency included.
    onSuccess: () => client.invalidateQueries(),
    onSettled: () => setAsking(false),
  })
  const used = accounts.list.some((a) => a.type !== 'ROOT')
  return (
    <Sheet className="space-y-3 px-4 py-4">
      <h2 className="font-semibold">Import</h2>
      {run.isSuccess ? (
        <>
          <p role="status" className="font-medium">
            The book is imported: {count(run.data.accounts, 'account')} and {count(run.data.transactions, 'transaction')}.
          </p>
          <p>Compare a few balances with the program the file came from before you carry on here.</p>
          <Button asChild variant="primary"><Link to="/accounts">See the accounts</Link></Button>
        </>
      ) : accounts.isPending ? (
        <Loading />
      ) : used ? (
        <p>A GnuCash file can only be imported into an empty book, and this one already has accounts. Nothing here can replace them.</p>
      ) : (
        <form
          noValidate
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault()
            run.reset()
            setAsking(true)
          }}
        >
          <p>Start this empty book from a GnuCash file. Save it in the desktop program as XML first.</p>
          <Notice>This works only once. After it, the book has accounts, and another file cannot be imported.</Notice>
          <Field label="GnuCash file" className="max-w-xl" error={file && tooBig(file) ? `This file is larger than ${MAX_FILE} MB.` : undefined}>
            <Input
              type="file"
              disabled={run.isPending}
              className="h-auto py-1.5 file:mr-3 file:rounded file:border-0 file:bg-rule file:px-3 file:py-1 file:font-medium file:text-ink pointer-coarse:h-auto"
              onChange={(e) => (run.reset(), setFile(e.target.files?.[0] ?? null))}
            />
          </Field>
          {losesDates(run.error) ? (
            <Notice
              actions={
                <>
                  <Button size="sm" onClick={() => file && run.mutate({ chosen: file, loseDates: true })}>
                    Import without these dates
                  </Button>
                  <Button size="sm" onClick={() => run.reset()}>
                    Cancel
                  </Button>
                </>
              }
            >
              {messageOf(run.error)}
            </Notice>
          ) : run.error && (
            <Notice tone="danger" actions={unsure(run.error) && <Button size="sm" onClick={() => void client.invalidateQueries()}>Check the book</Button>}>
              {unsure(run.error) && !run.error.explained ? 'The answer did not arrive, so the book may or may not be imported. Check before you try again.' : messageOf(run.error)}
            </Notice>
          )}
          <Button type="submit" variant="primary" busy={run.isPending} disabled={!file || tooBig(file)}>
            Import the book
          </Button>
        </form>
      )}
      <ConfirmDialog
        open={asking}
        onClose={() => !run.isPending && setAsking(false)}
        danger={false}
        title="Import this book?"
        description={`${file?.name ?? ''} becomes this book for everyone who uses it. Everything set up here so far, such as the company details, is replaced by what is in the file. Anyone working here now is interrupted for a moment.`}
        confirmLabel="Import the book"
        busy={run.isPending}
        onConfirm={() => file && !run.isPending && run.mutate({ chosen: file, loseDates: false })}
      />
    </Sheet>
  )
}

/** The file has postponed dates that cannot be kept. Nothing was imported yet. */
const losesDates = (error: unknown): boolean => error instanceof ApiError && error.field === 'confirm_lost_dates'
const unsure = (error: unknown): error is ApiError => error instanceof ApiError && error.unconfirmed
