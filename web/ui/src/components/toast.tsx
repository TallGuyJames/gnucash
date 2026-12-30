import { Check, X } from 'lucide-react'
import { useSyncExternalStore } from 'react'

import { Button } from './ui'

type Toast = { id: number; text: string }

let toasts: Toast[] = []
let next = 1
const listeners = new Set<() => void>()
const set = (value: Toast[]) => {
  toasts = value
  listeners.forEach((run) => run())
}
const remove = (id: number) => set(toasts.filter((t) => t.id !== id))

/** Confirm something that worked. Problems never go here: they stay on screen, next to their cause. */
export function toast(text: string) {
  const id = next++
  set([...toasts.slice(-2), { id, text }])
  setTimeout(() => remove(id), 5000)
}

const subscribe = (run: () => void) => {
  listeners.add(run)
  return () => void listeners.delete(run)
}

export function Toaster() {
  const shown = useSyncExternalStore(subscribe, () => toasts)
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-3 bottom-3 z-50 flex [body:has([data-bottom-bar])_&]:bottom-28 max-sm:[body:has([role=dialog])_&]:bottom-auto max-sm:[body:has([role=dialog])_&]:top-3 flex-col items-center gap-2 sm:items-end">
      {shown.map((t) => (
        <div key={t.id} className="pointer-events-auto flex items-center gap-2 rounded bg-ink py-1 pl-3 pr-1 text-sheet shadow-lg">
          <Check className="size-4" aria-hidden />
          {t.text}
          <Button variant="quiet" size="icon" aria-label="Dismiss" className="text-sheet hover:bg-sheet/15" onClick={() => remove(t.id)}>
            <X />
          </Button>
        </div>
      ))}
    </div>
  )
}
