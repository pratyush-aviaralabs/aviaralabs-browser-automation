/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const BACKEND_ORIGIN = 'http://localhost:8743'
const BACKEND_PROXY_PREFIXES = [
  '/auth',
  '/invoices',
  '/organizations',
  '/integrations',
  '/schedulers',
  '/workflow-runs',
  '/users',
  '/webhook-api-keys',
  '/timezones',
]

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      ...Object.fromEntries(
        BACKEND_PROXY_PREFIXES.map((prefix) => [prefix, BACKEND_ORIGIN]),
      ),
      // Live Run — a separate, untouched app FastAPI serves directly, not
      // part of this SPA's own routes. Successful login/logout navigate
      // here via window.location.href. Matched as an exact path (plus an
      // optional "?..." query string, e.g. ?invoice_id=123), never as a
      // prefix — "/app-relay/invoices.html" etc. are this SPA's own
      // routes and must be served by Vite, not proxied to the backend.
      '^/app-relay($|\\?)': BACKEND_ORIGIN,
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/setupTests.ts',
  },
})
