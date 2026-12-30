import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { ApiError, isStale, messageOf } from '@/lib/api'
import { useUnsavedWarning } from '@/lib/hooks'
import { patch } from '@/lib/landed'
import { fetchSettings, useWrite } from '@/lib/queries'
import type { BookSettings, Company } from '@/lib/types'
import { StaleNotice } from './stale'
import { Notice } from './states'
import { toast } from './toast'
import { Button, Field, Input, Select, Textarea } from './ui'

const FIELDS: { key: keyof Company; label: string; type?: string; hint?: string }[] = [
  { key: 'name', label: 'Company name', hint: 'Shown on invoices and reports.' },
  { key: 'contact', label: 'Contact person' },
  { key: 'phone', label: 'Phone', type: 'tel' },
  { key: 'fax', label: 'Fax', type: 'tel' },
  { key: 'email', label: 'Email', type: 'email' },
  { key: 'website', label: 'Website', type: 'url' },
  { key: 'tax_id', label: 'Tax ID' },
]

const monthName = new Intl.DateTimeFormat(undefined, { month: 'long', timeZone: 'UTC' })
const MONTHS = Array.from({ length: 12 }, (_, i) => ({
  value: `${i + 1}`.padStart(2, '0'),
  label: monthName.format(new Date(Date.UTC(2026, i, 1))),
  // A year cannot start on 29 February, so an ordinary year sets the last day.
  days: new Date(Date.UTC(2026, i + 1, 0)).getUTCDate(),
}))

type Form = { company: Company; fiscal_year_start: string }
const formOf = ({ company, fiscal_year_start }: BookSettings): Form => ({ company, fiscal_year_start })

/** Company details and the start of the fiscal year. Used by first-run setup and by settings. */
export function CompanyForm({
  settings,
  submitLabel = 'Save changes',
  onSaved,
  onSkip,
}: {
  settings: BookSettings
  submitLabel?: string
  onSaved?: () => void
  onSkip?: () => void
}) {
  const [base, setBase] = useState(settings)
  const [form, setForm] = useState(() => formOf(settings))
  const [stale, setStale] = useState(false)
  // Another part of the settings was saved. Nothing on this form differs, so it is no clash.
  if (settings.version !== base.version && JSON.stringify(formOf(settings)) === JSON.stringify(formOf(base))) setBase(settings)
  const client = useQueryClient()
  const [month = '01', day = '01'] = form.fiscal_year_start.split('-')
  const days = MONTHS.find((m) => m.value === month)?.days ?? 31

  const changed = Object.fromEntries(Object.entries(form.company).filter(([k, v]) => v !== base.company[k as keyof Company])) as Partial<Company>
  const dirty = Object.keys(changed).length > 0 || form.fiscal_year_start !== base.fiscal_year_start
  const [leaving, setLeaving] = useState(false)
  useUnsavedWarning(dirty && !leaving)
  // One render later, so that the leave-page guard has already let go.
  useEffect(() => {
    if (leaving) onSaved?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once, on leaving
  }, [leaving])

  const save = useWrite(
    () =>
      patch<BookSettings>('/settings', base.version, {
        ...(Object.keys(changed).length ? { company: changed } : {}),
        ...(form.fiscal_year_start !== base.fiscal_year_start ? { fiscal_year_start: form.fiscal_year_start } : {}),
      }),
    {
      onSuccess: (saved) => {
        // At once, because the next setup step starts from the fiscal year.
        client.setQueryData(['settings'], saved)
        setBase(saved)
        setForm(formOf(saved))
        toast('Company details saved')
        if (onSaved) setLeaving(true)
      },
      onError: (error) => isStale(error) && setStale(true),
    },
  )
  // Not while a save is on its way: its answer would replace what was typed meanwhile.
  const edit = (change: (f: Form) => Form) => !save.isPending && setForm(change)
  const setCompany = (key: keyof Company, value: string) => edit((f) => ({ ...f, company: { ...f.company, [key]: value } }))
  const error = save.error && !isStale(save.error) ? save.error : null
  const wrong = error instanceof ApiError ? error.field?.replace('company.', '') : undefined
  const placed = FIELDS.some((f) => f.key === wrong) || wrong === 'address' || wrong === 'fiscal_year_start'
  const errorAt = (key: string) => (wrong === key ? messageOf(error) : undefined)

  return (
    <form
      noValidate
      aria-label="Company details"
      className="max-w-3xl space-y-4 px-4 py-4"
      onSubmit={(e) => {
        e.preventDefault()
        if (stale) return
        if (dirty) save.mutate(undefined)
        else onSaved?.()
      }}
    >
      <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint} error={errorAt(f.key)}>
            <Input type={f.type} value={form.company[f.key]} onChange={(e) => setCompany(f.key, e.target.value)} />
          </Field>
        ))}
        <Field label="Address" className="sm:col-span-2" error={errorAt('address')}>
          <Textarea rows={4} value={form.company.address} onChange={(e) => setCompany('address', e.target.value)} />
        </Field>
      </div>
      <fieldset>
        <legend className="pb-1 font-medium">Fiscal year starts on</legend>
        <div className="flex gap-2">
          <Select
            aria-label="Month"
            className="w-40"
            value={month}
            onChange={(e) => {
              const last = MONTHS.find((m) => m.value === e.target.value)?.days ?? 31
              const kept = parseInt(day, 10) > last ? `${last}` : day
              edit((f) => ({ ...f, fiscal_year_start: `${e.target.value}-${kept}` }))
            }}
          >
            {MONTHS.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </Select>
          <Select aria-label="Day" className="w-20" value={day} onChange={(e) => edit((f) => ({ ...f, fiscal_year_start: `${month}-${e.target.value}` }))}>
            {Array.from({ length: days }, (_, i) => `${i + 1}`.padStart(2, '0')).map((d) => (
              <option key={d} value={d}>
                {parseInt(d, 10)}
              </option>
            ))}
          </Select>
        </div>
        {errorAt('fiscal_year_start') && <p className="pt-1 text-sm text-negative">{errorAt('fiscal_year_start')}</p>}
      </fieldset>
      {error && !placed && <Notice tone="danger">{messageOf(error)}</Notice>}
      {stale && (
        <StaleNotice
          load={fetchSettings}
          show={(theirs) => (
            <>
              <p className="whitespace-pre-line">
                {[...FIELDS.map((f) => [f.label, theirs.company[f.key]]), ['Address', theirs.company.address]]
                  .filter(([, value]) => value)
                  .map(([label, value]) => `${label}: ${value}`)
                  .join('\n')}
              </p>
              <p>Fiscal year starts on {fiscalLabel(theirs.fiscal_year_start)}</p>
            </>
          )}
          onUseTheirs={(theirs) => {
            setBase(theirs)
            setForm(formOf(theirs))
            setStale(false)
          }}
          onKeepMine={(theirs) => {
            // Only what was typed here. Fields left alone take their value, or saving would wipe it.
            setForm({
              company: { ...theirs.company, ...changed },
              fiscal_year_start: form.fiscal_year_start !== base.fiscal_year_start ? form.fiscal_year_start : theirs.fiscal_year_start,
            })
            setBase(theirs)
            setStale(false)
          }}
        />
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" busy={save.isPending} disabled={stale || (!onSaved && !dirty)}>
          {submitLabel}
        </Button>
        {onSkip && (
          <Button onClick={onSkip} disabled={save.isPending}>
            Skip for now
          </Button>
        )}
      </div>
    </form>
  )
}

const fiscalLabel = (start: string) => {
  const [month, day = '1'] = start.split('-')
  return `${MONTHS.find((m) => m.value === month)?.label ?? ''} ${parseInt(day, 10)}`
}
