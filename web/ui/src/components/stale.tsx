import { useState, type ReactNode } from 'react'

import { messageOf } from '@/lib/api'
import { Notice } from './states'
import { Button } from './ui'

/**
 * Shown when a save fails because somebody else saved first. Nothing typed is touched:
 * their version appears next to it, and the person picks one.
 */
export function StaleNotice<T>({
  load,
  show,
  onUseTheirs,
  onKeepMine,
  gone = 'Someone else deleted this. What you typed is still here, but it can no longer be saved to the same record.',
}: {
  load: () => Promise<T>
  show: (theirs: T) => ReactNode
  /** Replace the form with their version. */
  onUseTheirs: (theirs: T) => void
  /** Keep the form, and take over their version number so the next save replaces their change. */
  onKeepMine: (theirs: T) => void
  gone?: string
}) {
  const [theirs, setTheirs] = useState<T | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  if (theirs !== null) {
    return (
      <Notice
        actions={
          <>
            <Button size="sm" onClick={() => onUseTheirs(theirs)}>
              Use their version
            </Button>
            <Button size="sm" onClick={() => onKeepMine(theirs)}>
              Keep what I typed
            </Button>
          </>
        }
      >
        <p className="font-medium">Their version</p>
        <div className="text-ink">{show(theirs)}</div>
      </Notice>
    )
  }

  return (
    <Notice
      actions={
        <Button
          size="sm"
          busy={busy}
          onClick={async () => {
            setBusy(true)
            setProblem(null)
            try {
              setTheirs(await load())
            } catch (error) {
              setProblem((error as { code?: string }).code === 'not_found' ? gone : messageOf(error))
            } finally {
              setBusy(false)
            }
          }}
        >
          Reload
        </Button>
      }
    >
      {problem ?? 'Someone else changed this. Reload to see their version. What you typed stays here.'}
    </Notice>
  )
}
