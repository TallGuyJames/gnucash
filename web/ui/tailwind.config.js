import plugin from 'tailwindcss/plugin'

const c = (name) => `rgb(var(--${name}) / <alpha-value>)`

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    fontFamily: { sans: ['"Encode Sans Variable"', 'system-ui', 'sans-serif'] },
    // One scale for the whole app. 14px body: dense, but readable all day.
    fontSize: {
      xs: ['0.75rem', '1rem'],
      sm: ['0.8125rem', '1.125rem'],
      base: ['0.875rem', '1.25rem'],
      lg: ['1.0625rem', '1.5rem'],
      xl: ['1.375rem', '1.75rem'],
      '2xl': ['1.75rem', '2.125rem'],
    },
    extend: {
      // From here up there is room for the side bar and a full register. Below it, rows are stacked.
      // Keep in step with useIsPhone.
      screens: { md: '1120px' },
      colors: {
        page: c('page'),
        sheet: c('sheet'),
        band: c('band'),
        ink: { DEFAULT: c('ink'), soft: c('ink-soft') },
        rule: { DEFAULT: c('rule'), strong: c('rule-strong') },
        field: c('field'),
        focus: c('focus'),
        negative: c('negative'),
        caution: { DEFAULT: c('caution'), soft: c('caution-soft') },
        danger: { DEFAULT: c('danger'), ink: c('danger-ink') },
        accent: { DEFAULT: 'var(--accent)', ink: 'var(--accent-ink)' },
        spine: { DEFAULT: 'var(--spine)', ink: 'var(--spine-ink)', hover: 'var(--spine-hover)', active: 'var(--spine-active)' },
      },
      borderRadius: { DEFAULT: '3px', lg: '6px' },
    },
  },
  // Bigger targets for fingers, without making the desktop ledger looser.
  plugins: [plugin(({ addVariant }) => addVariant('pointer-coarse', '@media (pointer: coarse)'))],
}
