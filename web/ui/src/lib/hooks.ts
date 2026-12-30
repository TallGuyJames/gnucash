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

/** Phones and tablets: too narrow for tables. The same width as `md:` in tailwind.config.js. */
export const useIsPhone = () => useMediaQuery('(max-width: 1119px)')

export function useDebounced<T>(value: T, ms = 250): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return settled
}

/** Ask before throwing away what was typed. */
export const askToLeave = () => window.confirm('Leave without saving? What you typed here will be lost.')
const unsaved = new Set<object>()

/** Call before opening another record where an editor is already open. Asks only if something was typed. */
export const mayCloseEditor = (): boolean => unsaved.size === 0 || askToLeave()

/**
 * Ask before typed work is lost, both inside the app and when the tab closes.
 * `staysOpen`: other records can open on the same screen without closing this form.
 */
export function useUnsavedWarning(dirty: boolean, { staysOpen = false } = {}) {
  useEffect(() => {
    if (!dirty || staysOpen) return
    const form = {}
    unsaved.add(form)
    return () => void unsaved.delete(form)
  }, [dirty, staysOpen])
  useBlocker({
    shouldBlockFn: () => dirty && !askToLeave(),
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
