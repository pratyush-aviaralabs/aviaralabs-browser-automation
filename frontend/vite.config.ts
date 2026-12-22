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
    proxy: Object.fromEntries(
      BACKEND_PROXY_PREFIXES.map((prefix) => [prefix, BACKEND_ORIGIN]),
    ),
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/setupTests.ts',
  },
})
