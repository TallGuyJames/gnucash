import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { isStale, messageOf } from '@/lib/api'
import { patch } from '@/lib/landed'
import { useWrite } from '@/lib/queries'
import type { BookSettings } from '@/lib/types'
import { FormDialog } from './dialog'
import { toast } from './toast'
import { Button, Field, Textarea } from './ui'

/** What a new invoice says at the bottom until somebody changes it there, such as how to pay. */
export function DefaultNote({ settings }: { settings: BookSettings }) {
  const [asking, setAsking] = useState(false)
  const note = settings.default_printed_note
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
      <div className="min-w-0 max-w-prose">
        {note ? <p className="whitespace-pre-line break-words">{note}</p> : <p>No note yet. Use it to say how to pay.</p>}
        <p className="pt-1 text-sm text-ink-soft">Printed on each new invoice. You can change it on the invoice. Invoices you already have stay as they are.</p>
      </div>
      <Button onClick={() => setAsking(true)}>{note ? 'Change note' : 'Add note'}</Button>
      {asking && <Ask settings={settings} onClose={() => setAsking(false)} />}
    </div>
  )
}

function Ask({ settings, onClose }: { settings: BookSettings; onClose: () => void }) {
  const client = useQueryClient()
  const [note, setNote] = useState(settings.default_printed_note)
  const save = useWrite((default_printed_note: string) => patch<BookSettings>('/settings', settings.version, { default_printed_note }), {
    onSuccess: (saved) => {
      client.setQueryData(['settings'], saved)
      toast('Note saved')
      onClose()
    },
    // The fresh settings bring the new version, so saving again works. What was typed stays.
    onError: (error) => {
      if (isStale(error)) void client.invalidateQueries({ queryKey: ['settings'] })
    },
  })
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Note on new invoices"
      submitLabel="Save note"
      busy={save.isPending}
      error={save.error && (isStale(save.error) ? 'Someone else just changed the settings. Save again to use what is typed here.' : messageOf(save.error))}
      onSubmit={() => save.mutate(note.trim())}
    >
      <Field label="Printed on the invoice" hint="For example, how to pay.">
        <Textarea rows={5} value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
    </FormDialog>
  )
}
