import { useQuery } from '@tanstack/react-query'
import { createRoute, Link, useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'

import { rootRoute } from '@/app/root'
import { DateInput } from '@/components/date-input'
import { Page, Sheet } from '@/components/page'
import { ScheduledLines, withSpare } from '@/components/scheduled-lines'
import { StaleNotice } from '@/components/stale'
import { ErrorState, Loading, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Checkbox, Field, Input, Select, Textarea } from '@/components/ui'
import { api, isStale, messageOf, useRequestId } from '@/lib/api'
import { today } from '@/lib/dates'
import { placeError } from '@/lib/form-errors'
import { useDebounced, useUnsavedWarning } from '@/lib/hooks'
import { patch } from '@/lib/landed'
import { useAccounts, useMe, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import {
  canMoveWeekend, changesTo, dayAndDate, describe, emptyForm, formFrom, FREQUENCIES, ordinal, readForm, readSchedule, STEPS, type Form,
  type Frequency, type Schedule, type Scheduled, type Weekend,
} from '@/lib/scheduled'
import type { Problems } from '@/lib/splits'

const back = (
  <Link to="/scheduled" className="underline-offset-2 hover:underline">
    Scheduled
  </Link>
)

export const newScheduledRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/scheduled/new',
  component: function NewScheduledPage() {
    const canEdit = useCan('editor')
    const currency = useMe().data?.currency
    return (
      <Page title="New schedule" above={back}>
        {!canEdit ? <Notice tone="info">You can look at this book, but not change it.</Notice> : currency ? <Editor currency={currency} /> : <Loading />}
      </Page>
    )
  },
})

export const scheduledEditRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/scheduled/$id',
  component: function ScheduledEditPage() {
    // Never from memory: the form starts from this answer, so an old one would be edited.
    const { id } = scheduledEditRoute.useParams()
    const currency = useMe().data?.currency
    const query = useQuery({ queryKey: ['scheduled-one', id], gcTime: 0, queryFn: () => api<Scheduled>('GET', `/scheduled/${id}`) })
    return (
      <Page title={query.data?.name ?? 'Schedule'} above={back}>
        {currency ? <QueryState query={query}>{(s) => <Editor key={id} scheduled={s} currency={currency} />}</QueryState> : <Loading />}
      </Page>
    )
  },
})

const NO_PROBLEMS: Problems = { lines: {} }
const DAYS = [...Array.from({ length: 28 }, (_, i) => i + 1), 31]
const comparable = (f: Form) => JSON.stringify({ ...f, draft: { ...f.draft, lines: f.draft.lines.map(({ key: _key, ...l }) => l) } })
const withSpareLine = (f: Form): Form => ({ ...f, draft: { ...f.draft, lines: withSpare(f.draft.lines) } })

function Editor({ scheduled, currency }: { scheduled?: Scheduled; currency: string }) {
  const accounts = useAccounts()
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const requestId = useRequestId()
  const root = useRef<HTMLFormElement>(null)
  const [base, setBase] = useState(scheduled)
  const [form, setForm] = useState(() => withSpareLine(base ? formFrom(base, currency) : emptyForm(currency, today())))
  const [start, setStart] = useState(form)
  const [checked, setChecked] = useState(false)
  const [stale, setStale] = useState(false)
  const [done, setDone] = useState(false)
  const dirty = comparable(form) !== comparable(start)
  useUnsavedWarning(dirty && !done)

  const set = (change: Partial<Form>) => setForm((f) => ({ ...f, ...change }))
  const setDraft = (change: Partial<Form['draft']>) => setForm((f) => ({ ...f, draft: { ...f.draft, ...change } }))
  const read = readForm(form, accounts.byId)
  const problems = checked ? read.problems : {}
  const step = STEPS[form.frequency]

  const save = useWrite(
    () => {
      const body = read.body!
      if (!base) return api<Scheduled>('POST', '/scheduled', { body: { ...body, request_id: requestId.idFor(body) } })
      const change = changesTo(readForm(formFrom(base, currency), accounts.byId).body, body)
      return patch<Scheduled>(`/scheduled/${base.id}`, base.version, change)
    },
    {
      onSuccess: (s) => {
        requestId.done()
        setDone(true)
        toast(`${s.name} ${base ? 'saved' : 'added'}`)
      },
      onError: (error) => isStale(error) && setStale(true),
    },
  )
  // After `done` has reached the leave-page guard, so that leaving does not ask.
  useEffect(() => {
    if (done) void navigate({ to: '/scheduled' })
  }, [done, navigate])

  const error = placeError(isStale(save.error) ? null : save.error, ['name', 'interval', 'days', 'start_date', 'end_date', 'count', 'create_days_before'])
  const at = (field: keyof typeof read.problems) => problems[field] ?? error.at(field)

  if (accounts.isPending) return <Loading />
  if (accounts.error) return <ErrorState error={accounts.error} retry={() => void accounts.refetch()} />

  return (
    <form
      ref={root}
      noValidate
      aria-label="Schedule"
      onSubmit={(e) => {
        e.preventDefault()
        setChecked(true)
        if (read.body) save.mutate(undefined)
        else requestAnimationFrame(() => root.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      }}
    >
      <fieldset disabled={!canEdit || save.isPending} className="min-w-0 space-y-5">
        <Sheet className="space-y-4 px-4 py-4">
          <Field label="Name" error={at('name')} className="max-w-xl" hint="How it appears in the list of schedules.">
            <Input autoFocus={!base} value={form.name} onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <div className="grid gap-x-8 gap-y-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-3">
                <Field label="How often">
                  <Select value={form.frequency} onChange={(e) => set({ frequency: e.target.value as Frequency })}>
                    {base?.frequency === 'custom' && <option value="custom">{base.schedule_text}</option>}
                    {FREQUENCIES.map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label={form.frequency === 'once' ? 'Date' : 'First date'} error={at('start_date')}>
                  <DateInput value={form.start_date} onChange={(start_date) => set({ start_date })} />
                </Field>
                {step && (
                  <Field label={`Repeat every how many ${step[1]}`} error={at('interval')}>
                    <Input inputMode="numeric" className="figures" value={form.interval} onChange={(e) => set({ interval: e.target.value })} />
                  </Field>
                )}
                {form.frequency === 'twice_monthly' && (
                  <div className="grid grid-cols-2 gap-3">
                    {(['firstDay', 'secondDay'] as const).map((which, i) => (
                      <Field key={which} label={i ? 'And on the' : 'On the'} error={i ? undefined : at('days')}>
                        <Select value={form[which]} onChange={(e) => set({ [which]: e.target.value })}>
                          {DAYS.map((d) => (
                            <option key={d} value={d}>
                              {d === 31 ? 'Last day' : ordinal(d)}
                            </option>
                          ))}
                        </Select>
                      </Field>
                    ))}
                  </div>
                )}
              </div>
              {form.frequency !== 'once' && (
                <div className="grid gap-3 sm:grid-cols-3">
                  {canMoveWeekend(form.frequency) && (
                    <Field label="If it falls on a weekend">
                      <Select value={form.weekend} onChange={(e) => set({ weekend: e.target.value as Weekend })}>
                        <option value="keep">Keep the date</option>
                        <option value="before">Friday before</option>
                        <option value="after">Monday after</option>
                      </Select>
                    </Field>
                  )}
                  <Field label="Ends">
                    <Select value={form.ends} onChange={(e) => set({ ends: e.target.value as Form['ends'] })}>
                      <option value="never">Never</option>
                      <option value="date">On a date</option>
                      <option value="count">After a number of times</option>
                    </Select>
                  </Field>
                  {form.ends === 'date' && (
                    <Field label="Last date" error={at('end_date')}>
                      <DateInput value={form.end_date} onChange={(end_date) => set({ end_date })} />
                    </Field>
                  )}
                  {form.ends === 'count' && (
                    <Field label="Number of times" error={at('count')}>
                      <Input inputMode="numeric" className="figures" value={form.count} onChange={(e) => set({ count: e.target.value })} />
                    </Field>
                  )}
                </div>
              )}
            </div>
            <Preview form={form} id={base?.id} fallback={base?.schedule_text} />
          </div>
        </Sheet>

        <Sheet className="space-y-4 px-4 py-4">
          <h2 className="font-semibold">The transaction it makes</h2>
          <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_7rem]">
            <Field label="Description" hint="Leave empty to use the name.">
              <Input value={form.draft.description} onChange={(e) => setDraft({ description: e.target.value })} />
            </Field>
            <Field label="Number">
              <Input value={form.draft.num} onChange={(e) => setDraft({ num: e.target.value })} />
            </Field>
          </div>
          <ScheduledLines lines={form.draft.lines} onChange={(lines) => setDraft({ lines })} currency={form.draft.currency} problems={checked ? read.lines : NO_PROBLEMS} />
          <Field label="Notes" className="max-w-3xl">
            <Textarea value={form.draft.notes} onChange={(e) => setDraft({ notes: e.target.value })} />
          </Field>
        </Sheet>

        <Sheet className="space-y-4 px-4 py-4">
          <h2 className="font-semibold">Posting</h2>
          <Checkbox
            checked={form.auto_create}
            onChange={(e) => set({ auto_create: e.target.checked })}
            label="Post by itself"
            hint="Otherwise it waits under Ready to post until somebody checks it."
          />
          <Field label="Days before the date it is ready" error={at('create_days_before')} className="max-w-60">
            <Input inputMode="numeric" className="figures" value={form.create_days_before} onChange={(e) => set({ create_days_before: e.target.value })} />
          </Field>
        </Sheet>
      </fieldset>

      <div className="space-y-3 px-4 py-4 md:px-0">
        {checked && read.lines.form && <Notice tone="danger">{read.lines.form}</Notice>}
        {error.rest && <Notice tone="danger">{error.rest}</Notice>}
        {stale && base && (
          <StaleNotice
            load={() => api<Scheduled>('GET', `/scheduled/${base.id}`)}
            show={(theirs) => (
              <p>
                {theirs.name}: {describe(theirs, theirs.schedule_text)}
              </p>
            )}
            onUseTheirs={(theirs) => {
              const next = withSpareLine(formFrom(theirs, currency))
              setBase(theirs)
              setForm(next)
              setStart(next)
              setStale(false)
            }}
            onKeepMine={(theirs) => (setBase(theirs), setStale(false))}
          />
        )}
        {canEdit && (
          <div className="flex gap-2">
            <Button type="submit" variant="primary" busy={save.isPending} disabled={stale || Boolean(base && !dirty)}>
              {base ? 'Save changes' : 'Add schedule'}
            </Button>
            <Button onClick={() => void navigate({ to: '/scheduled' })}>Cancel</Button>
          </div>
        )}
      </div>
    </form>
  )
}

/** The rule in words, and its next dates as the engine works them out. */
function Preview({ form, id, fallback }: { form: Form; id?: string; fallback?: string }) {
  const read = readSchedule(form)
  const ok = Object.keys(read.problems).length === 0 && form.frequency !== 'custom'
  const params = useMemo(() => {
    if (!ok) return null
    const { days, ...rest } = read.schedule
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries({ ...rest, id })) if (value !== null && value !== undefined) query.set(key, `${value}`)
    days?.forEach((d) => query.append('days', `${d}`))
    return query.toString()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the schedule is read from the form
  }, [form, id])
  const settled = useDebounced(params, 300)
  const dates = useQuery({
    queryKey: ['scheduled-preview', settled],
    queryFn: () => api<{ dates: string[] }>('GET', `/scheduled/preview?${settled}`),
    enabled: settled !== null,
    placeholderData: (before) => before,
  })
  return (
    <aside aria-label="Preview" className="border-t border-rule pt-3 lg:border-l lg:border-t-0 lg:pl-5 lg:pt-0">
      <p className="font-medium">{ok ? describe(read.schedule as Schedule) : form.frequency === 'custom' ? fallback : 'Finish the schedule to see its dates.'}</p>
      {ok && dates.error && <p className="pt-2 text-sm text-negative">{messageOf(dates.error)}</p>}
      {ok && !dates.error && dates.data && (
        <>
          <p className="pt-3 text-sm text-ink-soft">{dates.data.dates.length ? 'Next dates' : 'No dates are left.'}</p>
          <ol className="figures columns-2 pt-1 lg:columns-1" aria-label="Next dates">
            {dates.data.dates.map((d) => (
              <li key={d}>{dayAndDate(d)}</li>
            ))}
          </ol>
        </>
      )}
    </aside>
  )
}
