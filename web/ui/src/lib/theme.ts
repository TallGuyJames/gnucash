export type ThemeChoice = 'system' | 'light' | 'dark'
const KEY = 'gncweb-theme'

export const themeChoice = (): ThemeChoice => {
  const saved = localStorage.getItem(KEY)
  return saved === 'light' || saved === 'dark' ? saved : 'system'
}

export function applyTheme(choice: ThemeChoice = themeChoice()) {
  if (choice === 'system') localStorage.removeItem(KEY)
  else localStorage.setItem(KEY, choice)
  const dark = choice === 'dark' || (choice === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
}

export function startTheme() {
  applyTheme()
  window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme())
}

const channel = (hex: string, at: number) => parseInt(hex.slice(at, at + 2), 16) / 255
const linear = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)

/** Black or white, whichever is easier to read on this colour. */
export function inkOn(hex: string): '#000000' | '#ffffff' {
  const l = 0.2126 * linear(channel(hex, 1)) + 0.7152 * linear(channel(hex, 3)) + 0.0722 * linear(channel(hex, 5))
  return 1.05 / (l + 0.05) >= (l + 0.05) / 0.05 ? '#ffffff' : '#000000'
}

/** Colour the app for this business. Set through the CSSOM, which a strict CSP allows. */
export function applyAccent(accent: string | null | undefined) {
  if (!accent || !/^#[0-9a-f]{6}$/i.test(accent)) return
  const root = document.documentElement.style
  root.setProperty('--accent', accent)
  root.setProperty('--accent-ink', inkOn(accent))
  let meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (!meta) {
    meta = document.createElement('meta')
    meta.name = 'theme-color'
    document.head.append(meta)
  }
  meta.content = accent
}
