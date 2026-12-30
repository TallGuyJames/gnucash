import { fileURLToPath, URL } from 'node:url'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

const api = process.env.GNCWEB_API ?? 'http://127.0.0.1:8000'

// The same policy the server is expected to send, so `npm run preview` shows any
// violation in the console before it reaches a real browser.
const csp =
  "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; " +
  "connect-src 'self'; frame-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      // Radix pulls this in to lock page scrolling, and it works by injecting a
      // <style> tag, which the policy above blocks. index.css locks scrolling instead.
      'react-remove-scroll': fileURLToPath(new URL('./src/lib/no-remove-scroll.tsx', import.meta.url)),
    },
  },
  build: { assetsInlineLimit: 0 },
  server: { proxy: { '/api': api } },
  preview: { proxy: { '/api': api }, headers: { 'Content-Security-Policy': csp } },
  test: {
    environment: 'jsdom',
    // Whole-app tests type key by key. On a busy machine that takes far longer than the default 5 s.
    testTimeout: 60_000,
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
    unstubGlobals: true,
  },
})
