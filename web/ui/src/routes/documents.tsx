import { createRoute, Link, useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { Attachments } from '@/components/attachments'
import { documentName, OwnerSelect, StatusTag } from '@/components/business-links'
import { DateInput } from '@/components/date-input'
import { ConfirmDialog } from '@/components/dialog'
import { CreditDialog, PostDialog, usableCredits } from '@/components/document-actions'
import { DocumentEditor } from '@/components/document-editor'
import { DocumentTable } from '@/components/document-table'
import { DocumentView } from '@/components/document-view'
import { DownloadButton, fileName } from '@/components/download-button'
import { Page, Sheet, ShowMore } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { Empty, ErrorState, Loading, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Field, Input, Select } from '@/components/ui'
import { api, ApiError, downloadUrl, messageOf, useRequestId } from '@/lib/api'
import { documentTitle, QUOTES, SIDES, STATUS, statusesOf, useDocument, useDocuments, useOpenItems, useOwner, type Side } from '@/lib/business'
import type { BusinessDocument, DocumentStatus, Owner, QuoteAnswer } from '@/lib/business-types'
import { isIsoDate } from '@/lib/dates'
import { mayCloseEditor, useDebounced } from '@/lib/hooks'
import { sign } from '@/lib/money'
import { useSettings, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'

const text = z.union([z.string(), z.number().transform((n) => `${n}`)]).optional().catch(undefined)
const day = z.string().refine(isIsoDate).optional().catch(undefined)
const filters = z.object({
  text,
  status: z.enum(['draft', 'open', 'partly_paid', 'overdue', 'paid', 'credit', 'accepted', 'declined', 'expired']).optional().catch(undefined),
  owner_id: z.string().optional().catch(undefined),
  date_from: day,
  date_to: day,
})
type Filters = z.infer<typeof filters>
type NewSearch = { owner?: string; credit?: boolean }
type OneSearch = { post?: boolean }
const newSearch = (s: Record<string, unknown>): NewSearch =>
  z.object({ owner: z.string().optional().catch(undefined), credit: z.boolean().optional().catch(undefined) }).parse(s)
const oneSearch = (s: Record<string, unknown>): OneSearch => z.object({ post: z.boolean().optional().catch(undefined) }).parse(s)

const parent = { getParentRoute: () => rootRoute }
export const invoicesRoute = createRoute({
  ...parent, path: '/invoices', validateSearch: (s): Filters => filters.parse(s),
  component: () => <DocumentList side={SIDES.customer} search={invoicesRoute.useSearch()} />,
})
export const billsRoute = createRoute({
  ...parent, path: '/bills', validateSearch: (s): Filters => filters.parse(s),
  component: () => <DocumentList side={SIDES.vendor} search={billsRoute.useSearch()} />,
})
export const newInvoiceRoute = createRoute({
  ...parent, path: '/invoices/new', validateSearch: newSearch,
  component: () => <NewDocument side={SIDES.customer} search={newInvoiceRoute.useSearch()} />,
})
export const newBillRoute = createRoute({
  ...parent, path: '/bills/new', validateSearch: newSearch,
  component: () => <NewDocument side={SIDES.vendor} search={newBillRoute.useSearch()} />,
})
export const invoiceRoute = createRoute({
  ...parent, path: '/invoices/$documentId', validateSearch: oneSearch,
  component: () => <OneDocument side={SIDES.customer} id={invoiceRoute.useParams().documentId} post={invoiceRoute.useSearch().post} />,
})
export const billRoute = createRoute({
  ...parent, path: '/bills/$documentId', validateSearch: oneSearch,
  component: () => <OneDocument side={SIDES.vendor} id={billRoute.useParams().documentId} post={billRoute.useSearch().post} />,
})
export const quotesRoute = createRoute({
  ...parent, path: '/quotes', validateSearch: (s): Filters => filters.parse(s),
  component: () => <DocumentList side={QUOTES} search={quotesRoute.useSearch()} />,
})
export const newQuoteRoute = createRoute({
  ...parent, path: '/quotes/new', validateSearch: newSearch,
  component: () => <NewDocument side={QUOTES} search={{ owner: newQuoteRoute.useSearch().owner }} />,
})
export const quoteRoute = createRoute({
  ...parent, path: '/quotes/$documentId',
  component: () => <OneDocument side={QUOTES} id={quoteRoute.useParams().documentId} />,
})

const LISTS = { invoice: '/invoices', bill: '/bills', quote: '/quotes' } as const
const NEW = { invoice: '/invoices/new', bill: '/bills/new', quote: '/quotes/new' } as const
const ONE = { invoice: '/invoices/$documentId', bill: '/bills/$documentId', quote: '/quotes/$documentId' } as const
const listPath = (side: Side) => LISTS[side.document]
const newPath = (side: Side) => NEW[side.document]
const onePath = (side: Side) => ONE[side.document]

// List

function DocumentList({ side, search }: { side: Side; search: Filters }) {
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const [words, setWords] = useState(search.text ?? '')
  const settled = useDebounced(words.trim()) || undefined
  const documents = useDocuments(side, search)
  const set = (change: Partial<Filters>) => void navigate({ to: listPath(side), search: { ...search, ...change }, replace: true })
  useEffect(() => {
    if (settled !== search.text) set({ text: settled })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when typing pauses
  }, [settled])
  const active = Object.values(search).some(Boolean)

  return (
    <Page
      title={side.documentsTitle}
      actions={
        canEdit && (
          <>
            {side.document !== 'quote' && (
              <Button asChild>
                <Link to={newPath(side)} search={{ owner: search.owner_id, credit: true }}>
                  New credit note
                </Link>
              </Button>
            )}
            <Button asChild variant="primary">
              <Link to={newPath(side)} search={{ owner: search.owner_id }}>
                <Plus aria-hidden />
                New {side.document}
              </Link>
            </Button>
          </>
        )
      }
    >
      <div role="search" aria-label="Filter" className="grid grid-cols-2 items-end gap-3 px-4 pb-4 md:grid-cols-[minmax(12rem,2fr)_minmax(10rem,1.5fr)_10rem_9.5rem_9.5rem_auto] md:px-0">
        <Field label="Find" className="col-span-2 md:col-span-1">
          <Input type="search" placeholder="Number, name, reference or line" value={words} onChange={(e) => setWords(e.target.value)} />
        </Field>
        <Field label={side.title}>
          <OwnerSelect side={side} value={search.owner_id ?? ''} onChange={(id) => set({ owner_id: id || undefined })} empty={`All ${side.owners}`} />
        </Field>
        <Field label="Status">
          <Select value={search.status ?? ''} onChange={(e) => set({ status: (e.target.value || undefined) as DocumentStatus | undefined })}>
            <option value="">Any status</option>
            {statusesOf(side).map((s) => (
              <option key={s} value={s}>
                {STATUS[s]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="From date">
          <DateInput value={search.date_from ?? ''} onChange={(v) => (v === '' || isIsoDate(v)) && set({ date_from: v || undefined })} />
        </Field>
        <Field label="To date">
          <DateInput value={search.date_to ?? ''} onChange={(v) => (v === '' || isIsoDate(v)) && set({ date_to: v || undefined })} />
        </Field>
        {active && (
          <Button
            className="h-8 pointer-coarse:h-11"
            onClick={() => {
              setWords('')
              void navigate({ to: listPath(side), search: {}, replace: true })
            }}
          >
            Clear
          </Button>
        )}
      </div>
      <Sheet>
        {documents.isPending ? (
          <Loading />
        ) : documents.error && !documents.items.length ? (
          <ErrorState error={documents.error} retry={() => void documents.refetch()} />
        ) : documents.items.length === 0 ? (
          active ? (
            <Empty title="Nothing matches">Clear a filter to see more.</Empty>
          ) : (
            <Empty title={`No ${side.documents} yet`}>{side.name === 'customer' ? `${side.documentsTitle} you write will show here.` : 'Bills you receive will show here.'}</Empty>
          )
        ) : (
          <>
            <DocumentTable side={side} rows={documents.items} label={`${side.documentsTitle}, newest first`} />
            <ShowMore query={documents} />
          </>
        )}
      </Sheet>
    </Page>
  )
}

const Back = ({ side }: { side: Side }) => (
  <Link to={listPath(side)} className="underline underline-offset-2">
    {side.documentsTitle}
  </Link>
)

// New

/** Its page takes the keyboard to its heading, because the form that had it is gone. */
const justSaved: { id: string | null } = { id: null }

function NewDocument({ side, search }: { side: Side; search: NewSearch }) {
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const owner = useOwner(side, search.owner ?? null)
  // Only a new invoice starts with the book's own note, and it is always sent, so an emptied one stays empty.
  const noted = side.document === 'invoice' && !search.credit
  const settings = useSettings()
  const title = `New ${search.credit ? (side.name === 'customer' ? 'credit note' : 'vendor credit note') : side.document}`
  const editor = (given?: Owner) => (
    <DocumentEditor
      key={`${search.credit}`}
      side={side}
      owner={given}
      printedNote={noted ? settings.data?.default_printed_note : ''}
      creditNote={search.credit}
      onSaved={(saved, post) => (justSaved.id = saved.id, void navigate({ to: onePath(side), params: { documentId: saved.id }, search: post ? { post: true } : {}, replace: true }))}
      onCancel={() => void navigate({ to: listPath(side) })}
    />
  )
  return (
    <Page title={title} above={<Back side={side} />}>
      {canEdit ? (
        <Sheet>
          {noted && !settings.data ? (
            <QueryState query={settings}>{() => null}</QueryState>
          ) : search.owner ? (
            <QueryState query={owner}>{(o) => editor(o)}</QueryState>
          ) : (
            editor()
          )}
        </Sheet>
      ) : (
        <Notice tone="info">You can look at this book, but not change it. Ask an admin if you need to.</Notice>
      )}
    </Page>
  )
}

// One

function OneDocument({ side, id, post }: { side: Side; id: string; post?: boolean }) {
  const document = useDocument(side, id)
  return document.data ? side.document === 'quote' ? (
    <QuotePage key={id} document={document.data} />
  ) : (
    <DocumentPage key={id} side={side} document={document.data} post={post} />
  ) : (
    <Page title={side.documentTitle} above={<Back side={side} />}>
      <Sheet>
        <QueryState query={document}>{() => null}</QueryState>
      </Sheet>
    </Page>
  )
}

function QuotePage({ document: d }: { document: BusinessDocument }) {
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const requestId = useRequestId()
  const owner = useOwner(QUOTES, d.owner_id)
  const [asking, setAsking] = useState<'invoice' | 'delete' | null>(null)
  const [deleted, setDeleted] = useState(false)
  const [typed, setTyped] = useState(0)
  useEffect(() => {
    if (justSaved.id !== d.id) return
    justSaved.id = null
    document.querySelector('h1')?.focus()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on arrival
  }, [])
  const pdf = `/quotes/${d.id}.pdf`
  const editable = d.status === 'open' || d.status === 'expired'
  const refresh = useRefreshWhenOutdated()
  const answer = useWrite((said: QuoteAnswer) => api<BusinessDocument>('POST', `/quotes/${d.id}/answer`, { body: { version: d.version, answer: said } }), {
    onSuccess: (saved) => {
      // The editor starts again from what was saved.
      setTyped((n) => n + 1)
      toast(saved.status === 'accepted' || saved.status === 'declined' ? `Quote ${d.number} ${saved.status}` : `Quote ${d.number} is open again`)
    },
    onError: refresh,
  })
  const copy = useWrite(
    (what: 'duplicate' | 'invoice') => {
      const body = what === 'invoice' ? { version: d.version } : {}
      return api<BusinessDocument>('POST', `/quotes/${d.id}/${what}`, { body: { ...body, request_id: requestId.idFor({ id: d.id, what, ...body }) } })
    },
    {
      onSuccess: (saved) => {
        requestId.done()
        toast(saved.kind === 'invoice' ? `Invoice ${saved.number} saved as a draft` : `Quote ${saved.number} saved`)
        void navigate({ to: onePath(saved.kind === 'invoice' ? SIDES.customer : QUOTES), params: { documentId: saved.id } })
      },
      onError: refresh,
    },
  )
  const remove = useWrite(() => api<void>('DELETE', `/quotes/${d.id}`, { params: { version: d.version } }), {
    onSuccess: () => {
      setDeleted(true)
      toast(`Quote ${d.number} deleted`)
      void navigate({ to: '/quotes', replace: true })
    },
    onError: refresh,
  })
  if (deleted) return null
  // All of these use the quote as it was saved, so typing that was not saved would be left out or lost.
  const withoutTyping = (go: () => void) => () => {
    if (!mayCloseEditor()) return
    setTyped((n) => n + 1)
    go()
  }
  const failed = answer.error ?? (asking === 'invoice' ? null : copy.error)
  const made = d.invoices ?? []

  return (
    <Page
      title={`Quote ${d.number}`}
      above={<Back side={QUOTES} />}
      aside={<StatusTag document={d} />}
      actions={
        <>
          <Button asChild>
            <a href={downloadUrl(pdf, {})} target="_blank" rel="noreferrer">
              View PDF
            </a>
          </Button>
          <DownloadButton path={pdf} name={`${fileName(documentName(d))}.pdf`}>
            Download
          </DownloadButton>
          {canEdit && (
            <>
              <Button variant="primary" onClick={withoutTyping(() => (copy.reset(), setAsking('invoice')))}>
                Turn into invoice
              </Button>
              <RowMenu
                label={`Actions for ${documentName(d)}`}
                actions={[
                  editable ? { label: 'Mark as accepted', run: withoutTyping(() => answer.mutate('accepted')) } : null,
                  editable ? { label: 'Mark as declined', run: withoutTyping(() => answer.mutate('declined')) } : null,
                  editable ? null : { label: 'Open again', run: () => answer.mutate('open') },
                  { label: 'Duplicate', run: withoutTyping(() => copy.mutate('duplicate')) },
                  { label: 'Delete', danger: true, run: () => (remove.reset(), setAsking('delete')) },
                ]}
              />
            </>
          )}
        </>
      }
    >
      {failed && (
        <Notice tone="danger" className="mb-3">
          {outdatedMessage(failed) ?? messageOf(failed)}
        </Notice>
      )}
      {made.length > 0 && (
        <p className="px-4 pb-3 md:px-0">
          Invoiced:{' '}
          {made.map((i, n) => (
            <span key={i.id}>
              {n > 0 && ', '}
              <Link to="/invoices/$documentId" params={{ documentId: i.id }} className="underline underline-offset-2">
                {i.number}
              </Link>
            </span>
          ))}
        </p>
      )}
      <Sheet>
        {editable && canEdit ? (
          <QueryState query={owner}>{(o) => <DocumentEditor key={`${d.id}${typed}`} side={QUOTES} document={d} owner={o} onSaved={() => {}} />}</QueryState>
        ) : (
          <DocumentView document={d} />
        )}
      </Sheet>
      {canEdit && !editable && <p className="px-4 pt-2 text-ink-soft md:px-0">To change it, choose Open again first.</p>}
      <Sheet className="mt-4">
        <Attachments kind="quote" id={d.id} />
      </Sheet>
      <ConfirmDialog
        open={asking === 'invoice'}
        onClose={() => setAsking(null)}
        title={`Turn quote ${d.number} into an invoice?`}
        description={
          made.length > 0
            ? `It was already invoiced: ${made.map((i) => i.number).join(', ')}. This makes another draft invoice with every line.`
            : 'This makes a draft invoice with every line, for you to check and post. The quote is kept and marked as accepted.'
        }
        confirmLabel="Make draft invoice"
        danger={false}
        busy={copy.isPending}
        error={outdatedMessage(copy.error)}
        onConfirm={() => copy.mutate('invoice')}
      />
      <ConfirmDialog
        open={asking === 'delete'}
        onClose={() => setAsking(null)}
        title={`Delete quote ${d.number}?`}
        description={`This quote for ${d.owner_name} will be gone. Invoices made from it stay.`}
        confirmLabel="Delete quote"
        busy={remove.isPending}
        error={outdatedMessage(remove.error)}
        onConfirm={() => remove.mutate(undefined)}
      />
    </Page>
  )
}

type Asking = 'post' | 'credit' | 'unpost' | 'reconciled' | 'delete' | null

function DocumentPage({ side, document: d, post }: { side: Side; document: BusinessDocument; post?: boolean }) {
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const requestId = useRequestId()
  const owner = useOwner(side, d.owner_id)
  const credits = usableCredits(d, useOpenItems(side, d.date_posted && canEdit ? d.owner_id : null).data?.credits)
  const [asking, setAsking] = useState<Asking>(post && !d.date_posted && canEdit ? 'post' : null)
  const [deleted, setDeleted] = useState(false)
  useEffect(() => {
    if (justSaved.id !== d.id) return
    justSaved.id = null
    // The question to post has the keyboard already.
    if (!post) document.querySelector('h1')?.focus()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on arrival
  }, [])
  const draft = d.date_posted === null
  const title = documentTitle(d)
  const pdf = `/${side.documents}/${d.id}.pdf`
  const close = () => {
    setAsking(null)
    // Reloading the page must not ask again.
    if (post) void navigate({ to: onePath(side), params: { documentId: d.id }, search: {}, replace: true })
  }

  const refresh = useRefreshWhenOutdated()
  const unpost = useWrite(
    (confirmed: boolean) =>
      api<BusinessDocument>('POST', `/${side.documents}/${d.id}/unpost`, { body: { version: d.version, ...(confirmed ? { confirm_reconciled: true } : {}) } }),
    {
      onSuccess: () => (toast(`${title} ${d.number} is a draft again`), setAsking(null)),
      onError: (error) => {
        refresh(error)
        if (error instanceof ApiError && error.field === 'confirm_reconciled') setAsking('reconciled')
      },
    },
  )
  const copy = useWrite(
    (credit: boolean) => {
      const body = credit ? { credit_note: true } : {}
      return api<BusinessDocument>('POST', `/${side.documents}/${d.id}/duplicate`, { body: { ...body, request_id: requestId.idFor({ id: d.id, ...body }) } })
    },
    {
      onSuccess: (saved) => {
        requestId.done()
        toast(`${documentTitle(saved)} ${saved.number} saved as a draft`)
        void navigate({ to: onePath(side), params: { documentId: saved.id }, search: {} })
      },
    },
  )
  const remove = useWrite(() => api<void>('DELETE', `/${side.documents}/${d.id}`, { params: { version: d.version } }), {
    onSuccess: () => {
      setDeleted(true)
      toast(`${title} ${d.number} deleted`)
      void navigate({ to: listPath(side), replace: true })
    },
    onError: refresh,
  })
  if (deleted) return null

  const canPay = canEdit && !draft && sign(d.balance) > 0
  const unpostError = unpost.error instanceof ApiError && unpost.error.field === 'confirm_reconciled' ? null : unpost.error

  return (
    <Page
      title={`${title} ${d.number}`}
      above={<Back side={side} />}
      aside={<StatusTag document={d} />}
      actions={
        <>
          <Button asChild>
            <a href={downloadUrl(pdf, {})} target="_blank" rel="noreferrer">
              View PDF
            </a>
          </Button>
          <DownloadButton path={pdf} name={`${fileName(documentName(d))}.pdf`}>
            Download
          </DownloadButton>
          {credits.length > 0 && <Button onClick={() => setAsking('credit')}>Use credit</Button>}
          {canPay && (
            <Button asChild variant="primary">
              <Link to="/payments/new" search={{ side: side.name, owner: d.owner_id, document: d.id, ...(d.credit_note ? { refund: true } : {}) }}>
                {d.credit_note ? 'Refund' : side.pay}
              </Link>
            </Button>
          )}
          {canEdit && (
            <RowMenu
              label={`Actions for ${documentName(d)}`}
              actions={[
                { label: 'Duplicate', run: () => copy.mutate(false) },
                d.credit_note || draft ? null : { label: 'Create credit note', run: () => copy.mutate(true) },
                draft ? null : { label: 'Unpost', run: () => (unpost.reset(), setAsking('unpost')) },
                draft ? { label: 'Delete', danger: true, run: () => (remove.reset(), setAsking('delete')) } : null,
              ]}
            />
          )}
        </>
      }
    >
      {copy.error && (
        <Notice tone="danger" className="mb-3">
          {messageOf(copy.error)}
        </Notice>
      )}
      <Sheet>
        {draft && canEdit ? (
          <QueryState query={owner}>
            {(o) => <DocumentEditor key={d.id} side={side} document={d} owner={o} onSaved={(_, andPost) => andPost && setAsking('post')} />}
          </QueryState>
        ) : (
          <DocumentView document={d} />
        )}
      </Sheet>
      <Sheet className="mt-4">
        <Attachments kind={side.document} id={d.id} />
      </Sheet>
      {!draft && d.credit_note && canPay && (
        <p className="px-4 pt-2 text-ink-soft md:px-0">To use this credit, open the {side.document} it should pay and choose Use credit.</p>
      )}

      {/* These close by themselves when the answer was lost but the work was done. */}
      {asking === 'post' && draft && <PostDialog document={d} onClose={close} />}
      {asking === 'credit' && <CreditDialog document={d} credits={credits} onClose={close} />}
      <ConfirmDialog
        open={asking === 'unpost' && !draft}
        onClose={close}
        title={`Unpost ${title.toLowerCase()} ${d.number}?`}
        description="It leaves the accounts and becomes a draft you can change. Post it again when it is right."
        confirmLabel="Unpost"
        danger={false}
        busy={unpost.isPending}
        error={outdatedMessage(unpostError)}
        onConfirm={() => unpost.mutate(false)}
      />
      <ConfirmDialog
        open={asking === 'reconciled' && !draft}
        onClose={close}
        title="Unpost a reconciled document?"
        description="It matches a statement you already reconciled. After this the two may no longer agree."
        confirmLabel="Unpost it anyway"
        busy={unpost.isPending}
        error={outdatedMessage(unpostError)}
        onConfirm={() => unpost.mutate(true)}
      />
      <ConfirmDialog
        open={asking === 'delete'}
        onClose={close}
        title={`Delete draft ${d.number}?`}
        description={`This draft for ${d.owner_name} will be gone. Nothing in the accounts changes.`}
        confirmLabel="Delete draft"
        busy={remove.isPending}
        error={outdatedMessage(remove.error)}
        onConfirm={() => remove.mutate(undefined)}
      />
    </Page>
  )
}

