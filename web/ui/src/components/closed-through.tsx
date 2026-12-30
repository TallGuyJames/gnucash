import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { api, isStale, messageOf } from '@/lib/api'
import { isIsoDate, today } from '@/lib/dates'
import { useWrite } from '@/lib/queries'
import type { BookSettings } from '@/lib/types'
import { FormDialog } from './dialog'
import { DateText } from './date-text'
import { toast } from './toast'
import { Button, Field, Input } from './ui'

/** The last day on which nothing can be entered or changed. */
export function ClosedThrough({ settings }: { settings: BookSettings & { closed_through: string | null } }) {
  const [asking, setAsking] = useState<'close' | 'open' | null>(null)
  const closed = settings.closed_through
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
      <div>
        <p>{closed ? <>Closed through <DateText date={closed} />. Nothing up to that day can be entered or changed.</> : 'Every period is open.'}</p>
        <p className="text-sm text-ink-soft">Desktop GnuCash does not enforce this date.</p>
      </div>
      <div className="flex gap-2">
        {closed && <Button onClick={() => setAsking('open')}>Open all periods</Button>}
        <Button onClick={() => setAsking('close')}>{closed ? 'Change date' : 'Close a period'}</Button>
      </div>
      {asking && <Ask settings={settings} open={asking === 'open'} onClose={() => setAsking(null)} />}
    </div>
  )
}

function Ask({ settings, open, onClose }: { settings: BookSettings; open: boolean; onClose: () => void }) {
  const client = useQueryClient()
  const [date, setDate] = useState(settings.closed_through ?? '')
  const [problem, setProblem] = useState<string>()
  const save = useWrite(
    (closed_through: string | null) => api<BookSettings>('PATCH', '/settings', { body: { version: settings.version, closed_through } }),
    {
      onSuccess: (saved) => {
        client.setQueryData(['settings'], saved)
        toast(saved.closed_through ? 'Period closed' : 'All periods are open')
        onClose()
      },
      // Fresh settings bring the new version, so trying again works once the person has seen the change.
      onError: (error) => {
        if (isStale(error)) void client.invalidateQueries({ queryKey: ['settings'] })
      },
    },
  )
  const submit = () => {
    if (open) return save.mutate(null)
    if (!isIsoDate(date)) return setProblem('Enter a date.')
    if (date > today()) return setProblem('This date cannot be after today.')
    save.mutate(date)
  }
  return (
    <FormDialog
      open
      onClose={onClose}
      title={open ? 'Open all periods' : 'Close a period'}
      description={
        open
          ? 'Entries in every period can be added and changed again.'
          : 'Nothing dated up to and including this day can then be added, changed or deleted, by anyone. An admin can open it again.'
      }
      submitLabel={open ? 'Open all periods' : 'Close period'}
      busy={save.isPending}
      error={save.error && (isStale(save.error) ? 'Somebody else just changed the settings. Check the date, then try again.' : messageOf(save.error))}
      onSubmit={submit}
    >
      {!open && (
        <Field label="Closed through" error={problem}>
          <Input
            type="date"
            max={today()}
            value={date}
            onChange={(e) => {
              setDate(e.target.value)
              setProblem(undefined)
            }}
          />
        </Field>
      )}
    </FormDialog>
  )
}
