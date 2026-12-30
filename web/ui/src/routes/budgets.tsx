import { useQuery } from '@tanstack/react-query'
import { createRoute, Link, useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { BudgetCompare } from '@/components/budget-compare'
import { BudgetGrid } from '@/components/budget-grid'
import { DataTable } from '@/components/data-table'
import { DateInput } from '@/components/date-input'
import { DateText } from '@/components/date-text'
import { ConfirmDialog, FormDialog } from '@/components/dialog'
import { Page, Sheet } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { Empty, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Field, Input, Select } from '@/components/ui'
import { api, useRequestId } from '@/lib/api'
import type { Budget, BudgetFrequency, BudgetSummary } from '@/lib/budgets'
import { cn } from '@/lib/cn'
import { today } from '@/lib/dates'
import { placeError } from '@/lib/form-errors'
import { patch } from '@/lib/landed'
import { usePaged, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'
import { whole } from '@/lib/scheduled'

const PERIODS: Record<BudgetFrequency, [string, string]> = {
  monthly: ['Monthly', 'months'], quarterly: ['Quarterly', 'quarters'], yearly: ['Yearly', 'years'], custom: ['Other', 'periods'],
}

type Asking = { what: 'new' } | { what: 'edit' | 'copy' | 'delete'; budget: BudgetSummary }

export const budgetsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/budgets',
  component: function BudgetsPage() {
    const canEdit = useCan('editor')
    const budgets = usePaged<BudgetSummary>(['budgets'], '/budgets')
    const navigate = useNavigate()
    const [asking, setAsking] = useState<Asking | null>(null)
    const close = () => setAsking(null)
    const open = (b: BudgetSummary) => void navigate({ to: '/budgets/$id', params: { id: b.id } })
    const name = (b: BudgetSummary) => (
      <>
        <Link to="/budgets/$id" params={{ id: b.id }} className="font-medium underline-offset-2 hover:underline">
          {b.name}
        </Link>
        {b.description && <span className="block text-sm text-ink-soft">{b.description}</span>}
      </>
    )
    const dates = (b: BudgetSummary) => (
      <>
        <DateText date={b.start_date} /> to <DateText date={b.end_date} />
      </>
    )
    const size = (b: BudgetSummary) => `${PERIODS[b.frequency][0]}, ${b.periods} ${b.periods === 1 ? 'period' : 'periods'}`
    const menu = (b: BudgetSummary) =>
      canEdit && (
        <RowMenu
          label={`Actions for ${b.name}`}
          actions={[
            { label: 'Rename', run: () => setAsking({ what: 'edit', budget: b }) },
            { label: 'Copy', run: () => setAsking({ what: 'copy', budget: b }) },
            { label: 'Delete', danger: true, run: () => setAsking({ what: 'delete', budget: b }) },
          ]}
        />
      )
    const add = (
      <Button variant="primary" onClick={() => setAsking({ what: 'new' })}>
        <Plus aria-hidden />
        New budget
      </Button>
    )
    return (
      <Page title="Budgets" actions={canEdit && add}>
        <Sheet>
          <QueryState query={budgets}>
            {() =>
              budgets.items.length ? (
                <DataTable
                  label="Budgets"
                  rows={budgets.items}
                  rowKey={(b) => b.id}
                  columns={[
                    { key: 'name', header: 'Name', className: 'w-1/2', cell: name },
                    { key: 'dates', header: 'Dates', cell: dates },
                    { key: 'size', header: 'Periods', cell: size },
                    ...(canEdit ? [{ key: 'menu', header: <span className="sr-only">Actions</span>, align: 'right' as const, cell: menu }] : []),
                  ]}
                  phone={(b) => (
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        {name(b)}
                        <p className="text-sm">{dates(b)}</p>
                        <p className="text-sm text-ink-soft">{size(b)}</p>
                      </div>
                      {menu(b)}
                    </div>
                  )}
                />
              ) : (
                <Empty title="No budgets yet">Plan what you expect to earn and spend, then compare it with what happened.</Empty>
              )
            }
          </QueryState>
        </Sheet>
        {asking?.what === 'new' && <NewBudget onClose={close} onDone={open} />}
        {(asking?.what === 'edit' || asking?.what === 'copy') && <NameDialog copy={asking.what === 'copy'} budget={asking.budget} onClose={close} onCopied={open} />}
        {asking?.what === 'delete' && <DeleteBudget budget={asking.budget} onClose={close} />}
      </Page>
    )
  },
})

function NewBudget({ onClose, onDone }: { onClose: () => void; onDone: (b: BudgetSummary) => void }) {
  const requestId = useRequestId()
  const year = today().slice(0, 4)
  const [form, setForm] = useState({ name: '', frequency: 'monthly', start_date: `${year}-01-01`, periods: '12' })
  const [checked, setChecked] = useState(false)
  const set = (change: Partial<typeof form>) => setForm((f) => ({ ...f, ...change }))
  const periods = whole(form.periods)
  const problems = {
    name: form.name.trim() ? undefined : 'Enter a name.',
    start_date: !form.start_date ? 'Enter a date.' : form.start_date.slice(8) > '28' ? 'Start on a day from 1 to 28.' : undefined,
    periods: periods && periods <= 60 ? undefined : 'Enter a number from 1 to 60.',
  }
  const create = useWrite(
    () => {
      const body = { name: form.name.trim(), frequency: form.frequency, start_date: form.start_date, periods }
      return api<Budget>('POST', '/budgets', { body: { ...body, request_id: requestId.idFor(body) } })
    },
    { onSuccess: (b) => (requestId.done(), toast(`${b.name} added`), onClose(), onDone(b)) },
  )
  const error = placeError(create.error, ['name', 'start_date', 'periods'])
  const at = (field: keyof typeof problems) => (checked ? problems[field] : undefined) ?? error.at(field)
  return (
    <FormDialog
      open
      onClose={onClose}
      title="New budget"
      submitLabel="Add budget"
      busy={create.isPending}
      error={error.rest}
      onSubmit={() => (setChecked(true), Object.values(problems).every((p) => !p) && create.mutate(undefined))}
    >
      <Field label="Name" error={at('name')}>
        <Input autoFocus value={form.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field label="First day" error={at('start_date')}>
        <DateInput value={form.start_date} onChange={(start_date) => set({ start_date })} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Set amounts">
          <Select value={form.frequency} onChange={(e) => set({ frequency: e.target.value, periods: { monthly: '12', quarterly: '4', yearly: '1' }[e.target.value]! })}>
            <option value="monthly">For each month</option>
            <option value="quarterly">For each quarter</option>
            <option value="yearly">For each year</option>
          </Select>
        </Field>
        <Field label={`How many ${PERIODS[form.frequency as BudgetFrequency][1]}`} error={at('periods')}>
          <Input inputMode="numeric" className="figures" value={form.periods} onChange={(e) => set({ periods: e.target.value })} />
        </Field>
      </div>
    </FormDialog>
  )
}

function NameDialog({ budget, copy, onClose, onCopied }: { budget: BudgetSummary; copy: boolean; onClose: () => void; onCopied: (b: BudgetSummary) => void }) {
  const requestId = useRequestId()
  const refresh = useRefreshWhenOutdated()
  const [name, setName] = useState(copy ? `${budget.name} copy` : budget.name)
  const [description, setDescription] = useState(budget.description)
  const save = useWrite(
    () => {
      const body = { name: name.trim() }
      return copy
        ? api<Budget>('POST', `/budgets/${budget.id}/copy`, { body: { ...body, request_id: requestId.idFor(body) } })
        : patch<Budget>(`/budgets/${budget.id}`, budget.version, { ...body, description: description.trim() })
    },
    { onSuccess: (b) => (requestId.done(), toast(copy ? `${b.name} added` : `${b.name} saved`), onClose(), copy && onCopied(b)), onError: refresh },
  )
  const error = placeError(save.error, ['name'])
  return (
    <FormDialog
      open
      onClose={onClose}
      title={copy ? `Copy ${budget.name}` : `Rename ${budget.name}`}
      description={copy ? 'The copy has the same dates and amounts.' : undefined}
      submitLabel={copy ? 'Add copy' : 'Save changes'}
      busy={save.isPending}
      error={error.rest && outdatedMessage(save.error)}
      onSubmit={() => name.trim() && save.mutate(undefined)}
    >
      <Field label="Name" error={name.trim() ? error.at('name') : 'Enter a name.'}>
        <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      {!copy && (
        <Field label="Description">
          <Input value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
      )}
    </FormDialog>
  )
}

function DeleteBudget({ budget, onClose }: { budget: BudgetSummary; onClose: () => void }) {
  const refresh = useRefreshWhenOutdated()
  const remove = useWrite(() => api<unknown>('DELETE', `/budgets/${budget.id}`, { params: { version: budget.version } }), {
    onSuccess: () => (toast(`${budget.name} deleted`), onClose()),
    onError: refresh,
  })
  return (
    <ConfirmDialog
      open
      onClose={onClose}
      title="Delete this budget?"
      description={`${budget.name} and all its amounts will be removed. Nothing in your accounts changes.`}
      confirmLabel="Delete budget"
      busy={remove.isPending}
      error={outdatedMessage(remove.error)}
      onConfirm={() => remove.mutate(undefined)}
    />
  )
}

const VIEWS = [['amounts', 'Set amounts'], ['compare', 'Actual against budget']] as const

export const budgetRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/budgets/$id',
  validateSearch: (search: Record<string, unknown>): { view?: 'compare' } => (search.view === 'compare' ? { view: 'compare' } : {}),
  component: function BudgetPage() {
    const { id } = budgetRoute.useParams()
    const view = budgetRoute.useSearch().view ?? 'amounts'
    const canEdit = useCan('editor')
    const query = useQuery({ queryKey: ['budget', id], queryFn: () => api<Budget>('GET', `/budgets/${id}`) })
    const [filling, setFilling] = useState(false)
    const [dirty, setDirty] = useState(false)
    return (
      <Page
        title={query.data?.name ?? 'Budget'}
        above={
          <Link to="/budgets" className="underline-offset-2 hover:underline">
            Budgets
          </Link>
        }
        actions={
          <>
            <nav aria-label="Budget views" className="flex">
              {VIEWS.map(([value, label]) => (
                <Button key={value} asChild className={cn('first:rounded-r-none last:-ml-px last:rounded-l-none', view === value && 'bg-rule/60 font-semibold')}>
                  <Link to="/budgets/$id" params={{ id }} search={value === 'compare' ? { view: 'compare' } : {}} aria-current={view === value ? 'page' : undefined}>
                    {label}
                  </Link>
                </Button>
              ))}
            </nav>
            {canEdit && view === 'amounts' && (
              <Button disabled={dirty || !query.data} title={dirty ? 'Save or discard your changes first' : undefined} onClick={() => setFilling(true)}>
                Fill from past figures
              </Button>
            )}
          </>
        }
      >
        <Sheet>
          <QueryState query={query}>{(budget) => (view === 'compare' ? <BudgetCompare id={id} /> : <BudgetGrid key={id} budget={budget} onDirty={setDirty} />)}</QueryState>
        </Sheet>
        {filling && query.data && <FillDialog budget={query.data} onClose={() => setFilling(false)} />}
      </Page>
    )
  },
})

function FillDialog({ budget, onClose }: { budget: Budget; onClose: () => void }) {
  const [from, setFrom] = useState(`${+budget.start_date.slice(0, 4) - 1}${budget.start_date.slice(4)}`)
  const refresh = useRefreshWhenOutdated()
  const fill = useWrite(() => api<Budget>('POST', `/budgets/${budget.id}/fill`, { body: { version: budget.version, from_date: from } }), {
    onSuccess: () => (toast('Budget filled from past figures'), onClose()),
    onError: refresh,
  })
  const error = placeError(fill.error, ['from_date'])
  const used = budget.amounts.length > 0
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Fill from past figures"
      description="Uses what you really earned and spent, one period after another, as the budget."
      submitLabel="Fill budget"
      danger={used}
      busy={fill.isPending}
      error={error.rest && outdatedMessage(fill.error)}
      onSubmit={() => from && fill.mutate(undefined)}
    >
      <Field label="Take figures starting on" error={from ? error.at('from_date') : 'Enter a date.'}>
        <DateInput value={from} onChange={setFrom} />
      </Field>
      {used && <Notice>Accounts that were active in that time get new amounts in every period. Others keep the amounts they have.</Notice>}
    </FormDialog>
  )
}
