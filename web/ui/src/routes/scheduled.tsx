import { useQuery } from '@tanstack/react-query'
import { createRoute, Link, useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { DataTable } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { ConfirmDialog } from '@/components/dialog'
import { NamedMoney } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { Empty, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Select, Tag } from '@/components/ui'
import { api, isStale, useRequestId } from '@/lib/api'
import { placeError } from '@/lib/form-errors'
import { usePaged, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import {
  actionLabel, describe, keyOf, review, sizeOf, toSend, type Choice, type Occurrence, type Reviewed, type Scheduled,
} from '@/lib/scheduled'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'
import type { Page as Items } from '@/lib/types'

export const scheduledRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/scheduled',
  component: function ScheduledPage() {
    const canEdit = useCan('editor')
    const all = usePaged<Scheduled>(['scheduled'], '/scheduled')
    const [leaving, setLeaving] = useState<Scheduled | null>(null)
    return (
      <Page
        title="Scheduled"
        actions={
          canEdit && (
            <Button asChild variant="primary">
              <Link to="/scheduled/new">
                <Plus aria-hidden />
                New schedule
              </Link>
            </Button>
          )
        }
      >
        <QueryState query={all}>
          {() =>
            all.items.length ? (
              <div className="space-y-6">
                <Due canEdit={canEdit} />
                <Upcoming />
                <Schedules items={all.items} canEdit={canEdit} onDelete={setLeaving} />
              </div>
            ) : (
              <Sheet>
                <Empty
                  title="Nothing is scheduled yet"
                  action={
                    canEdit && (
                      <Button asChild>
                        <Link to="/scheduled/new">Schedule a transaction</Link>
                      </Button>
                    )
                  }
                >
                  Use a schedule for anything that repeats, such as rent or a loan payment. You can check each one before it is posted.
                </Empty>
              </Sheet>
            )
          }
        </QueryState>
        {/* Not inside the list: that goes away with its last row, and a refusal must stay readable. */}
        {leaving && <DeleteSchedule scheduled={leaving} onClose={() => setLeaving(null)} />}
      </Page>
    )
  },
})

const Heading = ({ children }: { children: string }) => <h2 className="px-4 pb-2 font-semibold md:px-0">{children}</h2>

const Amount = ({ splits, currency }: Pick<Occurrence, 'splits' | 'currency'>) => {
  const size = sizeOf(splits)
  return size === null ? <span className="text-ink-soft">Not fixed</span> : <NamedMoney value={size} currency={currency ?? undefined} />
}

/** "Rent, Utilities" for a debit side: enough to recognise the entry. */
const accountsOf = (o: Occurrence) => o.splits.map((s) => s.account_name.split(':').pop()).join(', ')

const useDue = () => useQuery({ queryKey: ['scheduled-due'], queryFn: () => api<Items<Occurrence>>('GET', '/scheduled/due') })

const CHOICES: [Choice, string][] = [['post', 'Post'], ['skip', 'Skip'], ['later', 'Later']]

function Due({ canEdit }: { canEdit: boolean }) {
  const due = useDue()
  const [chosen, setChosen] = useState<ReadonlyMap<string, Choice>>(new Map())
  const requestId = useRequestId()
  const items = (due.data?.items ?? []).filter((o) => o.due)
  const rows = review(items, chosen)
  const sending = toSend(rows)

  const post = useWrite(
    (body: ReturnType<typeof toSend>) =>
      api<{ posted: number; skipped: number }>('POST', '/scheduled/process', { body: { items: body, request_id: requestId.idFor(body) } }),
    {
      onSuccess: ({ posted, skipped }) => {
        requestId.done()
        setChosen(new Map())
        toast([posted && `${posted} posted`, skipped && `${skipped} skipped`].filter(Boolean).join(', '))
      },
      // Somebody else dealt with one of these first, so show what is left.
      onError: () => void due.refetch(),
    },
  )

  const pick = ({ item, choice, waitsFor }: Reviewed) => (
    <Select
      className="-my-1 w-24"
      aria-label={`What to do with ${item.name} on ${item.date}`}
      value={choice}
      disabled={waitsFor !== null || post.isPending}
      onChange={(e) => setChosen(new Map(chosen).set(keyOf(item), e.target.value as Choice))}
    >
      {CHOICES.map(([value, label]) => (
        <option key={value} value={value} disabled={value === 'post' && item.problem !== null}>
          {label}
        </option>
      ))}
    </Select>
  )
  const note = ({ item, waitsFor }: Reviewed) =>
    waitsFor ? (
      <span className="block text-sm text-ink-soft">
        Waits for <DateText date={waitsFor} />
      </span>
    ) : item.problem ? (
      <span className="block text-sm text-caution">Cannot be posted: {item.problem}</span>
    ) : null

  return (
    <section aria-label="Ready to post">
      <Heading>Ready to post</Heading>
      <Sheet>
        <QueryState query={due}>
          {() =>
            items.length ? (
              <>
                <DataTable
                  label="Ready to post"
                  rows={rows}
                  rowKey={(r) => keyOf(r.item)}
                  columns={[
                    ...(canEdit ? [{ key: 'pick', header: 'What to do', cell: pick }] : []),
                    { key: 'date', header: 'Date', cell: (r) => <DateText date={r.item.date} /> },
                    { key: 'name', header: 'Name', className: 'w-2/5', cell: (r) => <>{r.item.name}{note(r)}</> },
                    { key: 'accounts', header: 'Accounts', className: 'w-2/5', cell: (r) => <span className="text-ink-soft">{accountsOf(r.item)}</span> },
                    { key: 'amount', header: 'Amount', align: 'right', cell: (r) => <Amount {...r.item} /> },
                  ]}
                  phone={(r) => (
                    <div className="space-y-1.5">
                      <div className="flex justify-between gap-3">
                        <span className="font-medium">{r.item.name}</span>
                        <Amount {...r.item} />
                      </div>
                      <div className="flex items-center justify-between gap-3">
                        <DateText date={r.item.date} />
                        {canEdit && pick(r)}
                      </div>
                      {note(r)}
                    </div>
                  )}
                />
                {canEdit && (
                  <div className="space-y-3 px-4 py-3">
                    {post.error && <Notice tone="danger">{placeError(post.error, []).rest} The list above is up to date.</Notice>}
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                      <Button variant="primary" busy={post.isPending} disabled={!sending.length} onClick={() => post.mutate(sending)}>
                        {actionLabel(rows)}
                      </Button>
                      <p className="max-w-prose text-sm text-ink-soft">
                        Each schedule is worked through oldest first. If you leave one date for later, its later dates wait too. A skipped date does not come back.
                      </p>
                    </div>
                  </div>
                )}
              </>
            ) : (
              <p className="px-4 py-4 text-ink-soft">Nothing is waiting. Dates appear here when they arrive.</p>
            )
          }
        </QueryState>
      </Sheet>
    </section>
  )
}

function Upcoming() {
  const [days, setDays] = useState('30')
  const query = useQuery({
    queryKey: ['scheduled-upcoming', days],
    queryFn: () => api<Items<Occurrence>>('GET', '/scheduled/upcoming', { params: { days } }),
    placeholderData: (before) => before,
  })
  return (
    <section aria-label="Coming up">
      <div className="flex items-end justify-between gap-4 pr-4 md:pr-0">
        <Heading>Coming up</Heading>
        <Select className="mb-2 w-40" aria-label="How far ahead" value={days} onChange={(e) => setDays(e.target.value)}>
          <option value="30">Next 30 days</option>
          <option value="90">Next 90 days</option>
          <option value="365">Next year</option>
        </Select>
      </div>
      <Sheet>
        <QueryState query={query}>
          {(page) => {
            const items = page.items.filter((o) => !o.due)
            return items.length ? (
              <DataTable
                label="Coming up"
                rows={items}
                rowKey={keyOf}
                columns={[
                  { key: 'date', header: 'Date', cell: (o) => <DateText date={o.date} /> },
                  { key: 'name', header: 'Name', className: 'w-2/5', cell: (o) => <>{o.name} {o.auto_create && <Tag>Posts by itself</Tag>}</> },
                  { key: 'accounts', header: 'Accounts', className: 'w-2/5', cell: (o) => <span className="text-ink-soft">{accountsOf(o)}</span> },
                  { key: 'amount', header: 'Amount', align: 'right', cell: (o) => <Amount {...o} /> },
                ]}
                phone={(o) => (
                  <div className="grid grid-cols-[auto_1fr_auto] gap-3">
                    <DateText date={o.date} />
                    <span className="min-w-0 truncate">{o.name}</span>
                    <Amount {...o} />
                  </div>
                )}
              />
            ) : (
              <p className="px-4 py-4 text-ink-soft">Nothing in this time.</p>
            )
          }}
        </QueryState>
      </Sheet>
    </section>
  )
}

function Schedules({ items, canEdit, onDelete }: { items: Scheduled[]; canEdit: boolean; onDelete: (s: Scheduled) => void }) {
  const navigate = useNavigate()
  const refresh = useRefreshWhenOutdated()
  const change = useWrite((s: Scheduled) => api<Scheduled>('PATCH', `/scheduled/${s.id}`, { body: { version: s.version, enabled: !s.enabled } }), {
    onSuccess: (s) => toast(`${s.name} turned ${s.enabled ? 'on' : 'off'}`),
    onError: refresh,
  })
  const open = (s: Scheduled) => void navigate({ to: '/scheduled/$id', params: { id: s.id } })
  const name = (s: Scheduled) => (
    <span>
      <Link to="/scheduled/$id" params={{ id: s.id }} className="font-medium underline-offset-2 hover:underline">
        {s.name}
      </Link>{' '}
      {!s.enabled && <Tag>Off</Tag>} {s.auto_create && s.enabled && <Tag>Posts by itself</Tag>} {s.problem && <Tag tone="caution">Needs attention</Tag>}
      {s.problem && <span className="block text-sm text-caution">{s.problem}</span>}
    </span>
  )
  const next = (s: Scheduled) => (s.next_date ? <DateText date={s.next_date} /> : <span className="text-ink-soft">Finished</span>)
  const menu = (s: Scheduled) =>
    canEdit && (
      <RowMenu
        label={`Actions for ${s.name}`}
        actions={[
          { label: 'Edit', run: () => open(s) },
          { label: s.enabled ? 'Turn off' : 'Turn on', run: () => change.mutate(s) },
          { label: 'Delete', danger: true, run: () => onDelete(s) },
        ]}
      />
    )

  return (
    <section aria-label="All schedules">
      <Heading>All schedules</Heading>
      {change.error && (
        <Notice tone="danger" className="mb-2">
          {isStale(change.error) ? 'Someone else changed this first. The list is up to date now, so check it and try again.' : outdatedMessage(change.error)}
        </Notice>
      )}
      <Sheet>
        <DataTable
          label="All schedules"
          rows={items}
          rowKey={(s) => s.id}
          rowClassName={(s) => (s.enabled ? undefined : 'text-ink-soft')}
          columns={[
            { key: 'name', header: 'Name', className: 'w-2/5', cell: name },
            { key: 'when', header: 'When', className: 'w-2/5', cell: (s) => describe(s, s.schedule_text) },
            { key: 'next', header: 'Next', cell: next },
            { key: 'amount', header: 'Amount', align: 'right', cell: (s) => <Amount {...s} /> },
            ...(canEdit ? [{ key: 'menu', header: <span className="sr-only">Actions</span>, align: 'right' as const, cell: menu }] : []),
          ]}
          phone={(s) => (
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex justify-between gap-3">
                  {name(s)}
                  <Amount {...s} />
                </div>
                <p className="text-sm text-ink-soft">{describe(s, s.schedule_text)}</p>
                <p className="text-sm">
                  {s.next_date && 'Next '}
                  {next(s)}
                </p>
              </div>
              {menu(s)}
            </div>
          )}
        />
      </Sheet>
    </section>
  )
}

function DeleteSchedule({ scheduled, onClose }: { scheduled: Scheduled; onClose: () => void }) {
  const refresh = useRefreshWhenOutdated()
  const remove = useWrite(() => api<unknown>('DELETE', `/scheduled/${scheduled.id}`, { params: { version: scheduled.version } }), {
    onSuccess: () => (toast(`${scheduled.name} deleted`), onClose()),
    onError: refresh,
  })
  return (
    <ConfirmDialog
      open
      onClose={onClose}
      title="Delete this schedule?"
      description={`${scheduled.name} will stop. Transactions it already made stay in the book. To pause it, turn it off instead.`}
      confirmLabel="Delete schedule"
      busy={remove.isPending}
      error={outdatedMessage(remove.error)}
      onConfirm={() => remove.mutate(undefined)}
    />
  )
}
