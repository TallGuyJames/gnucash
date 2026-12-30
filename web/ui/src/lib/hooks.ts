import { useBlocker } from '@tanstack/react-router'
import { useEffect, useState, useSyncExternalStore } from 'react'

export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (changed) => {
      const list = window.matchMedia?.(query)
      list?.addEventListener('change', changed)
      return () => list?.removeEventListener('change', changed)
    },
    () => window.matchMedia?.(query).matches ?? false,
  )
}

export const useIsPhone = () => useMediaQuery('(max-width: 767px)')

export function useDebounced<T>(value: T, ms = 250): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return settled
}

/** Ask before typed work is lost, both inside the app and when the tab closes. */
export function useUnsavedWarning(dirty: boolean) {
  useBlocker({
    shouldBlockFn: () => dirty && !window.confirm('Leave without saving? What you typed here will be lost.'),
    enableBeforeUnload: dirty,
    disabled: !dirty,
  })
}

export function useTitle(title: string, business: string | null | undefined) {
  useEffect(() => {
    document.title = business ? `${title} – ${business}` : title
  }, [title, business])
}

/** Single-key shortcuts, ignored while someone is typing or a dialog is open. */
export function useShortcut(key: string, run: () => void) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement
      if (event.key !== key || event.ctrlKey || event.metaKey || event.altKey) return
      if (target.closest('input, select, textarea, [contenteditable], [role="dialog"], [role="menu"]')) return
      event.preventDefault()
      run()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })
}
