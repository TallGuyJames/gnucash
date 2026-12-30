import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { api, ApiError, download, messageOf } from '@/lib/api'
import { useWrite } from '@/lib/queries'
import { ConfirmDialog } from './dialog'
import { Notice, QueryState } from './states'
import { toast } from './toast'
import { Button } from './ui'

const MOST = 2 * 1024 * 1024

/** The logo as it is now, or null when there is none. */
const fetchLogo = () =>
  download('/settings/logo').then(({ file }) => file).catch((error: unknown) => {
    if (error instanceof ApiError && error.code === 'not_found') return null
    throw error
  })

/** The picture at the top of printed invoices. */
export function Logo() {
  const logo = useQuery({ queryKey: ['logo'], queryFn: fetchLogo })
  const chooser = useRef<HTMLInputElement>(null)
  const [tooLarge, setTooLarge] = useState(false)
  const [removing, setRemoving] = useState(false)
  const upload = useWrite((file: File) => api('PUT', '/settings/logo', { body: file }), { onSuccess: () => toast('Logo saved') })
  const remove = useWrite(() => api('DELETE', '/settings/logo'), {
    onSuccess: () => {
      toast('Logo removed')
      setRemoving(false)
    },
  })
  const problem = tooLarge ? 'Choose a picture smaller than 2 MB.' : upload.error && messageOf(upload.error)
  return (
    <QueryState query={logo}>
      {(picture) => (
        <div className="space-y-3 px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-2">
              {picture && <Picture file={picture} />}
              <p>{picture ? 'Printed at the top of invoices.' : 'No logo yet. It is printed at the top of invoices.'}</p>
              <p className="text-sm text-ink-soft">PNG or JPEG, up to 2 MB.</p>
            </div>
            <div className="flex gap-2">
              {picture && <Button onClick={() => setRemoving(true)}>Remove logo</Button>}
              <Button busy={upload.isPending} onClick={() => chooser.current?.click()}>
                {picture ? 'Replace logo' : 'Add logo'}
              </Button>
            </div>
          </div>
          <input
            ref={chooser}
            type="file"
            aria-label="Logo file"
            accept="image/png,image/jpeg"
            hidden
            onChange={(e) => {
              const file = e.target.files?.[0]
              // So that choosing the same file again counts as a change.
              e.target.value = ''
              if (!file) return
              upload.reset()
              setTooLarge(file.size > MOST)
              if (file.size <= MOST) upload.mutate(file)
            }}
          />
          {problem && <Notice tone="danger">{problem}</Notice>}
          <ConfirmDialog
            open={removing}
            onClose={() => setRemoving(false)}
            title="Remove the logo?"
            description="Invoices are then printed with the company name only."
            confirmLabel="Remove logo"
            busy={remove.isPending}
            error={remove.error && messageOf(remove.error)}
            onConfirm={() => remove.mutate(undefined)}
          />
        </div>
      )}
    </QueryState>
  )
}

function Picture({ file }: { file: Blob }) {
  const [url, setUrl] = useState<string>()
  useEffect(() => {
    const made = URL.createObjectURL(file)
    setUrl(made)
    return () => URL.revokeObjectURL(made)
  }, [file])
  // On white, as on paper, so that a dark logo shows in the dark theme too.
  return <img src={url} alt="Your logo" className="max-h-24 max-w-64 rounded border border-line bg-white p-2" />
}
