import { useQuery } from '@tanstack/react-query'
import { Paperclip } from 'lucide-react'
import { useId, useRef, useState } from 'react'

import { api, downloadUrl, messageOf } from '@/lib/api'
import { useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Page } from '@/lib/types'
import { DateText } from './date-text'
import { ConfirmDialog } from './dialog'
import { ErrorState, Notice } from './states'
import { toast } from './toast'
import { Button } from './ui'

export type Attached = { id: number; name: string; size: number; at: string; email: string }
type Kind = 'transaction' | 'customer' | 'vendor' | 'invoice' | 'bill' | 'quote'

const MOST = 20 * 1024 * 1024
const sizeOf = (bytes: number) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`)

/** Receipts and other files kept with one record. A payment is a transaction. */
export function Attachments({ kind, id }: { kind: Kind; id: string }) {
  const canEdit = useCan('editor')
  const heading = useId()
  const chooser = useRef<HTMLInputElement>(null)
  const [tooLarge, setTooLarge] = useState('')
  const [removing, setRemoving] = useState<Attached | null>(null)
  const files = useQuery({ queryKey: ['attachments', kind, id], queryFn: () => api<Page<Attached>>('GET', '/attachments', { params: { kind, object_id: id } }) })
  const add = useWrite(async (chosen: File[]) => {
    // One at a time. Sending one again after a failure does not add it twice.
    for (const file of chosen) {
      await api('POST', '/attachments', { params: { kind, object_id: id, name: file.name.slice(0, 200) }, body: file }).catch((error: unknown) => {
        throw new Error(`${file.name}: ${messageOf(error)}`)
      })
    }
    return chosen.length
  }, { onSuccess: (count) => toast(count === 1 ? 'File added' : `${count} files added`), onError: () => void files.refetch() })
  const remove = useWrite((file: Attached) => api('DELETE', `/attachments/${file.id}`), {
    onSuccess: () => {
      toast('File removed')
      setRemoving(null)
    },
  })
  const items = files.data?.items ?? []
  const problem = tooLarge || (add.error && messageOf(add.error))

  return (
    <section aria-labelledby={heading} className="space-y-2 px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={heading} className="font-semibold">
          Files
        </h2>
        {canEdit && (
          <Button size="sm" busy={add.isPending} onClick={() => chooser.current?.click()}>
            <Paperclip aria-hidden />
            Add files
          </Button>
        )}
      </div>
      {files.error && !files.data ? (
        <ErrorState error={files.error} retry={() => void files.refetch()} />
      ) : (
        files.data && !items.length && <p className="text-ink-soft">No files yet.{canEdit && ' Add a receipt, photo or document, up to 20 MB each.'}</p>
      )}
      {items.length > 0 && (
        <ul>
          {items.map((file) => (
            <li key={file.id} className="flex items-center justify-between gap-3 border-b border-rule py-1 last:border-0">
              <span className="min-w-0">
                <a href={downloadUrl(`/attachments/${file.id}/file`, {})} target="_blank" rel="noopener" className="break-words underline underline-offset-2">
                  {file.name}
                </a>
                <span className="block text-sm text-ink-soft">
                  {sizeOf(file.size)}, added <DateText date={file.at.slice(0, 10)} /> by {file.email}
                </span>
              </span>
              {canEdit && (
                <Button size="sm" variant="quiet" aria-label={`Remove ${file.name}`} onClick={() => (remove.reset(), setRemoving(file))}>
                  Remove
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      <input
        ref={chooser}
        type="file"
        multiple
        hidden
        aria-label="Files to add"
        onChange={(e) => {
          const chosen = [...(e.target.files ?? [])]
          // So that choosing the same file again counts as a change.
          e.target.value = ''
          if (!chosen.length) return
          add.reset()
          const large = chosen.find((file) => file.size > MOST)
          setTooLarge(large ? `${large.name} is larger than 20 MB. Nothing was added.` : '')
          if (!large) add.mutate(chosen)
        }}
      />
      {problem && <Notice tone="danger">{problem}</Notice>}
      <ConfirmDialog
        open={removing !== null}
        onClose={() => setRemoving(null)}
        title="Remove this file?"
        description={`${removing?.name ?? 'It'} will no longer be kept here. The accounts do not change.`}
        confirmLabel="Remove file"
        busy={remove.isPending}
        error={remove.error && messageOf(remove.error)}
        onConfirm={() => removing && remove.mutate(removing)}
      />
    </section>
  )
}
