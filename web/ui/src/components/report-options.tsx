import { useQuery } from '@tanstack/react-query'
import { X } from 'lucide-react'

import { api, ApiError, messageOf } from '@/lib/api'
import { isIsoDate, today } from '@/lib/dates'
import { periods } from '@/lib/periods'
import { useAccounts, useSettings } from '@/lib/queries'
import type { Page, Report, ReportOption, ReportValues } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { DateInput } from './date-input'
import { Button, Checkbox, Field, Input, Select } from './ui'

export const defaultsOf = (report: Report): ReportValues =>
  Object.fromEntries(report.options.flatMap((o) => (o.default === null ? [] : [[o.id, o.default]])))

/** What to send: empty means "use the report's own default", so it is left out. */
export const filled = (values: ReportValues): ReportValues =>
  Object.fromEntries(Object.entries(values).filter(([, v]) => v !== '' && !(Array.isArray(v) && v.length === 0)))

export function missing(report: Report, values: ReportValues): Record<string, string> {
  const wrong: Record<string, string> = {}
  for (const o of report.options) {
    const value = values[o.id]
    if (o.required && !value) wrong[o.id] = `Choose ${/^[aeiou]/i.test(o.label) ? 'an' : 'a'} ${o.label.toLowerCase()}.`
    if (o.type === 'date' && value && !isIsoDate(`${value as string}`)) wrong[o.id] = 'Enter a date.'
  }
  return wrong
}

type Props = {
  report: Report
  values: ReportValues
  errors: Record<string, string>
  /** `id` is the option that changed. */
  onChange: (values: ReportValues, id?: string) => void
}

export function ReportOptions({ report, values, errors, onChange }: Props) {
  const has = (id: string) => report.options.some((o) => o.id === id && o.type === 'date')
  const { byId } = useAccounts()
  const currencies = new Set([...byId.values()].map((a) => a.currency).filter((c) => !c.includes('::')))
  const flags = report.options.filter((o) => o.type === 'bool')
  const rest = report.options.filter((o) => o.type !== 'bool' && !(o.type === 'currency' && currencies.size < 2))
  const set = (id: string, value: string | boolean | string[]) => onChange({ ...values, [id]: value }, id)

  return (
    <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2 lg:grid-cols-4">
      {has('start') && has('end') && <PeriodSelect values={values} onChange={onChange} />}
      {rest.map((o) => (
        <Field key={o.id} label={o.label} error={errors[o.id]} hint={o.help || undefined}>
          <Control option={o} value={values[o.id]} currencies={[...currencies].sort()} onChange={(v) => set(o.id, v)} />
        </Field>
      ))}
      {flags.length > 0 && (
        <div className="space-y-1.5 sm:col-span-full">
          {flags.map((o) => (
            <Checkbox key={o.id} label={o.label} hint={o.help || undefined} checked={values[o.id] === true} onChange={(e) => set(o.id, e.target.checked)} />
          ))}
        </div>
      )}
    </div>
  )
}

function PeriodSelect({ values, onChange }: { values: ReportValues; onChange: (values: ReportValues) => void }) {
  const fiscal = useSettings().data?.fiscal_year_start
  const spans = periods(today(), fiscal)
  const current = spans.find((p) => p.start === values.start && p.end === values.end)
  return (
    <Field label="Period">
      <Select
        value={current?.id ?? ''}
        onChange={(e) => {
          const span = spans.find((p) => p.id === e.target.value)
          if (span) onChange({ ...values, start: span.start, end: span.end })
        }}
      >
        <option value="">Dates below</option>
        {spans.map((p) => (
          <option key={p.id} value={p.id}>
            {p.label}
          </option>
        ))}
      </Select>
    </Field>
  )
}

type ControlProps = {
  option: ReportOption
  value: string | boolean | string[] | undefined
  currencies: string[]
  onChange: (value: string | string[]) => void
  // Added by Field.
  id?: string
  'aria-invalid'?: boolean
  'aria-describedby'?: string
}

const any = () => true

function Control({ option: o, value, currencies, onChange, ...aria }: ControlProps) {
  const text = typeof value === 'string' ? value : ''
  switch (o.type) {
    case 'date':
      return <DateInput {...aria} value={text} onChange={onChange} />
    case 'choice':
    case 'currency':
      return (
        <Select {...aria} value={text} onChange={(e) => onChange(e.target.value)}>
          {o.type === 'currency' ? (
            <>
              <option value="">Main currency</option>
              {currencies.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </>
          ) : (
            o.choices.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))
          )}
        </Select>
      )
    case 'account':
      return <AccountPicker {...aria} allow={any} value={text || null} onChange={(id) => onChange(id ?? '')} />
    case 'accounts':
      return <AccountList {...aria} value={Array.isArray(value) ? value : []} onChange={onChange} />
    case 'text':
      return <Input {...aria} value={text} onChange={(e) => onChange(e.target.value)} />
    default:
      return <RecordSelect {...aria} type={o.type as RecordKind} value={text} onChange={onChange} />
  }
}

function AccountList({ value, onChange, ...aria }: { value: string[]; onChange: (ids: string[]) => void; id?: string }) {
  const { byId } = useAccounts()
  return (
    <div className="space-y-1.5">
      <AccountPicker
        {...aria}
        // A fresh, empty field after each choice.
        key={value.length}
        placeholder={value.length ? 'Add another account' : 'All accounts'}
        allow={any}
        value={null}
        onChange={(id) => id && !value.includes(id) && onChange([...value, id])}
      />
      {value.length > 0 && (
        <ul className="space-y-1">
          {value.map((id) => {
            const name = byId.get(id)?.full_name ?? 'Deleted account'
            return (
              <li key={id} className="flex items-center justify-between gap-2 rounded bg-band pl-2">
                <span className="min-w-0 truncate" title={name}>
                  {name}
                </span>
                <Button variant="quiet" size="icon" aria-label={`Remove ${name}`} onClick={() => onChange(value.filter((v) => v !== id))}>
                  <X />
                </Button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

type RecordKind = 'customer' | 'vendor' | 'invoice' | 'budget'
const PLURAL: { [K in RecordKind]: string } = { customer: 'customers', vendor: 'vendors', invoice: 'invoices or bills', budget: 'budgets' }
type Named = { id: string; name?: string; number?: string; owner_name?: string }

/** A customer, vendor, invoice or budget. These lists may not exist on every server yet. */
function RecordSelect({ type, value, onChange, ...aria }: { type: RecordKind; value: string; onChange: (id: string) => void; id?: string }) {
  const records = useQuery({
    queryKey: ['report-records', type],
    queryFn: async () => {
      const paths = type === 'invoice' ? ['/invoices', '/bills'] : [`/${type}s`]
      const pages = await Promise.all(
        paths.map((path) =>
          api<Page<Named>>('GET', path, { params: { limit: '500' } }).catch((error: unknown) => {
            if (error instanceof ApiError && error.status === 404) return { items: [], next_cursor: null }
            throw error
          }),
        ),
      )
      return pages.flatMap((p) => p.items)
    },
  })
  const label = (r: Named) => [r.number, r.name, r.owner_name].filter(Boolean).join(' ')
  if (records.error) return <p className="text-negative">{messageOf(records.error)}</p>
  if (records.data?.length === 0) return <p className="text-ink-soft">There are no {PLURAL[type]} in this book yet.</p>
  return (
    <Select {...aria} aria-busy={records.isPending} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{records.isPending ? 'Loading' : `Choose ${type === 'invoice' ? 'one' : `a ${type}`}`}</option>
      {records.data?.map((r) => (
        <option key={r.id} value={r.id}>
          {label(r)}
        </option>
      ))}
    </Select>
  )
}
