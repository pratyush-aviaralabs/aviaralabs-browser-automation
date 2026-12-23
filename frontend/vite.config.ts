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
  '/workflows',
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
      // Live Run's own static assets — backend-served, not bundled into
      // this SPA's build (/auth.js is already covered by the /auth prefix
      // above). Only needed so Live Run itself renders correctly when
      // reached through this dev server; in production FastAPI serves
      // every route from one origin, so this gap doesn't exist there.
      '^/theme\\.css$': BACKEND_ORIGIN,
      '^/theme\\.js$': BACKEND_ORIGIN,
      '^/aviara-relay-logo\\.avif$': BACKEND_ORIGIN,
      '^/aviara-relay-light-logo\\.avif$': BACKEND_ORIGIN,
      '^/gmail-logo\\.svg$': BACKEND_ORIGIN,
      '^/dealercenter-logo\\.png$': BACKEND_ORIGIN,
      '^/flowhub-logo\\.svg$': BACKEND_ORIGIN,
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/setupTests.ts',
  },
})
