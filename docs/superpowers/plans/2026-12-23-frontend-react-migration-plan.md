# Frontend React Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the 6 standalone server-rendered HTML pages (login, invoices, workflow-runs, schedulers, integrations, organizations) with a React SPA built on a small shared component library, with zero behavior/visual change and zero backend API change.

**Architecture:** A new `frontend/` Vite+React+TypeScript project, tested with Vitest + React Testing Library, developed against the existing FastAPI backend via Vite's dev-server proxy. The shared shell (theme/auth providers, Layout, UI primitives, DataTable, routing) is built and proven against one simple page first (Organizations), then each remaining page is ported one at a time. The backend cutover (repoint routes to the built SPA, delete dead static files) happens last, only once every page is migrated.

**Tech Stack:** React 18, TypeScript, Vite, React Router v6, Vitest, @testing-library/react, lucide-react. Backend: FastAPI (existing), no new Python dependencies.

**Spec:** [docs/superpowers/specs/2026-12-23-frontend-react-migration-design.md](../specs/2026-12-23-frontend-react-migration-design.md)

## Global Constraints

- Backend API is unchanged: every request this plan's code makes (method, path, payload shape) matches what the current pages already send — see each task's Interfaces for the exact endpoints it covers.
- Auth: JWT lives in `localStorage` under `auth_token`; every authenticated request sends `Authorization: Bearer <token>`; a `401` response clears the token and redirects to `/login.html`; the Google OAuth callback delivers the token via a `?token=` query param (no cookie), which must be captured and stripped from the URL before any route-guard logic runs.
- Theme: `data-theme` attribute on `<html>`, persisted in `localStorage` under `theme`, default `light`; logo swaps between `/aviara-relay-logo.avif` (light) and `/aviara-relay-light-logo.avif` (dark).
- `theme.css` (`backend/dealercenter_agent/web/static/theme.css`) is reused byte-for-byte — imported into the Vite build, never rewritten.
- Icons: `lucide-react`, same icon names as today (`menu`, `play-circle`, `file-text`, `history`, `calendar-clock`, `plug`, `building-2`, `log-out`, `moon`/`sun`, `pencil`, `ban`, `arrow-right-circle`).
- Both login paths (password form, Google OAuth) land the user on `/app-relay` (Live Run) — unchanged, per the spec's decided behavior.
- Organizations and the **entire** Integrations page are superadmin-only: a `403` on the page's first data call renders a single "Superadmin access required." fallback in place of the whole page.
- Live Run (`/app-relay`, `index.html`) and the public landing page (`/`, `aviara_browserops_landing_v2.html`) are **not touched** by any task in this plan.
- Gmail connect/disconnect/test is only verifiable after `npm run build` (served through FastAPI), not through the Vite dev server — Google's OAuth redirect and the backend's own post-connect redirect both target the FastAPI port.

## Review Focus

- **401 mid-session, not just on page load.** A token that's valid at page-load time but expires/is revoked before a later API call must still redirect to login from that later call, not only from an initial `requireAuth`-style check — exercised in Task 3's `api.ts` tests, used by every later page.
- **OAuth token capture must run before route rendering.** A browser landing on any page fresh from the Google OAuth redirect (with `?token=...` in the URL) must store the token and clean the URL before `AuthProvider`/route guards decide whether to redirect to login — exercised in Task 3.
- **Invoice row selection must survive filtering.** `selectedInvoiceIds`-equivalent state must not be touched by search/status/failure-category filter changes or by pagination — only by explicit checkbox clicks or "select all" — exercised in Task 12 (matches the current page's own comment about this exact invariant).
- **Scheduler occurrence fields must not submit stale values from a previous frequency unit.** Switching `frequency_unit` away from `WEEK`/`MONTH` must hide (and the submit payload must omit) `day_of_week`/`day_of_month` for rows that no longer need them — exercised in Task 11.
- **Superadmin fallback must replace the whole page, not partially render it.** A `403` on Integrations' first load call (Gmail status or DC-credentials status, whichever fires first) must show the fallback for the entire page, never a page with some sections working and others broken — exercised in Task 10 and in `RequireSuperadmin`'s own tests in Task 7.

---

## Task 1: Project scaffold — Vite, React, TypeScript, Vitest, Tailwind/theme.css wiring, dev proxy

**Files:**
- Create: `frontend/package.json`, `frontend/vite.config.ts`, `frontend/tsconfig.json`, `frontend/index.html`, `frontend/src/main.tsx`, `frontend/src/App.tsx`
- Create: `frontend/src/App.test.tsx`
- Copy (not move — the old static file stays until Task 14): `backend/dealercenter_agent/web/static/theme.css` → `frontend/src/theme.css`

**Interfaces:**
- Produces: `frontend/src/App.tsx` exporting default `App` component, rendered by `main.tsx` into `#root`. Later tasks import `App` only from `main.tsx`'s mount call — no other task imports `App` directly yet.
- Produces: `vite.config.ts`'s dev-server proxy rule — any later manual verification against `npm run dev` relies on this proxying `/auth`, `/invoices`, `/organizations`, `/integrations`, `/schedulers`, `/workflow-runs`, `/users`, `/webhook-api-keys`, `/timezones` to `http://localhost:8743`.

- [ ] **Step 1: Scaffold the Vite React-TS project**

Run: `npm create vite@latest frontend -- --template react-ts` from the repo root, then `cd frontend && npm install`.

- [ ] **Step 2: Add Vitest + React Testing Library**

Run: `npm install -D vitest @testing-library/react @testing-library/jest-dom jsdom` from `frontend/`. Add a `test` block to `vite.config.ts` (`environment: 'jsdom'`, `globals: true`, `setupFiles: './src/setupTests.ts'`); create `frontend/src/setupTests.ts` importing `@testing-library/jest-dom`.

- [ ] **Step 3: Write the failing test**

```tsx
// frontend/src/App.test.tsx
import { render, screen } from '@testing-library/react';
import App from './App';

test('renders without crashing', () => {
  render(<App />);
  expect(document.body).toBeTruthy();
});
```

- [ ] **Step 4: Run test to verify it fails**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `App.tsx` doesn't exist yet in the form the test imports (or the scaffold's default template fails this specific assertion shape).

- [ ] **Step 5: Replace the scaffold's default `App.tsx` with a minimal placeholder, copy `theme.css`, import it in `main.tsx`**

`App.tsx` renders a single `<div>Relay</div>` for now — later tasks replace its contents with the router. Copy `theme.css` into `frontend/src/theme.css` and add `import './theme.css'` to `main.tsx`.

- [ ] **Step 6: Run test to verify it passes**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 7: Add the dev-server proxy**

In `vite.config.ts`'s `server.proxy`, map `/auth`, `/invoices`, `/organizations`, `/integrations`, `/schedulers`, `/workflow-runs`, `/users`, `/webhook-api-keys`, `/timezones` (as prefixes, e.g. `'/invoices': 'http://localhost:8743'`) to the FastAPI backend.

- [ ] **Step 8: Manual check — dev server starts and proxies**

Run: `npm run dev` from `frontend/` (with the FastAPI backend already running on 8743 per `.claude/launch.json`), then `curl http://localhost:5173/timezones` from another shell.
Expected: the same JSON the backend itself returns on `:8743/timezones`, not a Vite 404 — proves the proxy is wired before any page depends on it.

- [ ] **Step 9: Commit**

```bash
git add frontend/
git commit -m "scaffold Vite React frontend with Vitest and dev proxy"
```

---

## Task 2: Theme provider

**Files:**
- Create: `frontend/src/lib/theme.tsx`, `frontend/src/lib/theme.test.tsx`

**Interfaces:**
- Produces: `ThemeProvider` (React component, wraps children) and `useTheme(): { theme: 'light' | 'dark', toggleTheme(): void }`, both exported from `frontend/src/lib/theme.tsx`. Task 5's `Layout` consumes `useTheme` for the theme-toggle button and logo swap.

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/lib/theme.test.tsx
test('defaults to light and sets data-theme on <html>', () => { /* render a consumer under ThemeProvider, assert document.documentElement.getAttribute('data-theme') === 'light' */ });
test('toggleTheme flips to dark, persists to localStorage, and back', () => { /* call toggleTheme via the consumer, assert data-theme and localStorage.getItem('theme') */ });
test('reads an existing "dark" value from localStorage on mount', () => { /* localStorage.setItem('theme','dark') before render; assert data-theme === 'dark' */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `./theme` has no exports yet.

- [ ] **Step 3: Implement `ThemeProvider` and `useTheme()` in `frontend/src/lib/theme.tsx`**

On mount, read `localStorage.getItem('theme')`, default to `'light'`, set `document.documentElement.setAttribute('data-theme', theme)`. `toggleTheme()` flips the value, re-applies the attribute, and writes it back to `localStorage`. Export a `RELAY_LOGO_LIGHT`/`RELAY_LOGO_DARK` pair of the two asset paths from Global Constraints, and a `logoSrc` value off the current theme for Task 5's `Layout` to consume.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/theme.tsx frontend/src/lib/theme.test.tsx
git commit -m "add theme provider"
```

---

## Task 3: API client + auth provider

**Files:**
- Create: `frontend/src/lib/api.ts`, `frontend/src/lib/api.test.ts`
- Create: `frontend/src/lib/auth.tsx`, `frontend/src/lib/auth.test.tsx`

**Interfaces:**
- Produces: `authFetch(url: string, options?: RequestInit): Promise<Response>` from `api.ts` — adds the `Authorization: Bearer <token>` header from `localStorage.getItem('auth_token')` when present, and on a `401` response clears the token and navigates to `/login.html`. Every page task (7–13) uses this, never raw `fetch`, for any authenticated call.
- Produces: `AuthProvider` and `useAuth(): { isAuthenticated: boolean, logout(): void }` from `auth.tsx`. `AuthProvider` runs the OAuth-token-capture logic (read `?token=` from `window.location.search`, store it, strip it from the URL via `history.replaceState`) once on mount, before anything renders behind it. `logout()` clears `auth_token` and navigates to `/login.html`. Task 5's route-guard wrapper and `Layout`'s logout link consume `useAuth`.

- [ ] **Step 1: Write the failing tests for `api.ts`**

```ts
// frontend/src/lib/api.test.ts
test('adds Authorization header when a token is stored', async () => { /* localStorage.setItem('auth_token','abc'); spy on global.fetch; call authFetch('/x'); assert the captured Headers has Authorization: 'Bearer abc' */ });
test('omits Authorization header when no token is stored', async () => { /* assert captured Headers has no Authorization */ });
test('on a 401 response, clears the token and navigates to /login.html', async () => { /* mock fetch to resolve({status:401}); call authFetch; assert localStorage.getItem('auth_token') is null and window.location.href === '/login.html' */ });
test('on a non-401 response, leaves the token and location alone', async () => { /* mock fetch to resolve({status:200}); assert token untouched, location untouched */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `api.ts` has no exports yet.

- [ ] **Step 3: Implement `authFetch` in `frontend/src/lib/api.ts`**

Direct port of `backend/dealercenter_agent/web/static/auth.js`'s `authFetch` — same header logic, same 401 handling, same redirect target.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Write the failing tests for `auth.tsx`**

```tsx
// frontend/src/lib/auth.test.tsx
test('on mount, captures a ?token= query param into localStorage and strips it from the URL', () => { /* set window.location to '/app-relay?token=xyz&foo=bar' before render; render a consumer under AuthProvider; assert localStorage.getItem('auth_token') === 'xyz' and location.search === '?foo=bar' */ });
test('useAuth().isAuthenticated reflects whether auth_token is present', () => { /* with and without a stored token, assert the consumer's rendered value */ });
test('logout() clears the token and navigates to /login.html', () => { /* call the consumer's logout(); assert token cleared and location.href */ });
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `auth.tsx` has no exports yet.

- [ ] **Step 7: Implement `AuthProvider` and `useAuth()` in `frontend/src/lib/auth.tsx`**

Token-capture IIFE-equivalent runs in a `useEffect` with an empty dependency array, before children render conditionally on auth state (mirrors `auth.js`'s `captureOAuthToken` running ahead of `requireAuth()`). `isAuthenticated` derives from `localStorage.getItem('auth_token') !== null`, re-read via a small internal state so `logout()` and the capture effect both trigger a re-render.

- [ ] **Step 8: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/api.test.ts frontend/src/lib/auth.tsx frontend/src/lib/auth.test.tsx
git commit -m "add authFetch client and auth provider"
```

---

## Task 4: UI primitives — Button, Input, Select, Label, Card, Badge

**Files:**
- Create: `frontend/src/components/ui/Button.tsx`, `Input.tsx`, `Select.tsx`, `Label.tsx`, `Card.tsx`
- Create: `frontend/src/components/ui/Badge.tsx`, `frontend/src/components/ui/Badge.test.tsx`

**Interfaces:**
- Produces: `Button({variant: 'primary'|'secondary'|'outline'|'destructive', size?: 'sm', ...rest}: ButtonHTMLAttributes & {...})` applying `sc-btn sc-btn-<variant>` (+ `sc-btn-sm` when `size==='sm'`) plus `className`/`rest` passthrough. `Input`, `Select`, `Label` apply `sc-input`/`sc-select`/`sc-label` the same way, passthrough-only, no variants. `Card({children, className?})` applies `sc-card` + passthrough `className`. All five exported from `frontend/src/components/ui/`, consumed by every page task (8–13).
- Produces: `Badge({status, map}: {status: string, map: Record<string, string>})` rendering `<span className={\`sc-badge ${map[status] ?? 'sc-badge-muted'}\`}>{status}</span>` — direct port of every page's own `statusBadge()`/`keyStatus()` function, generalized to take the status→class map as a prop so Invoices' 9-status map, Workflow Runs' 4-status map, and Integrations' webhook-key 3-state map all render through the same component. Consumed by Tasks 10, 12, 13.

- [ ] **Step 1: Write the failing test for `Badge`**

```tsx
// frontend/src/components/ui/Badge.test.tsx
test('renders the status text with the mapped class', () => { /* render <Badge status="FAILED" map={{FAILED: 'sc-badge-destructive'}} />; assert screen.getByText('FAILED') has class sc-badge-destructive */ });
test('falls back to sc-badge-muted for an unmapped status', () => { /* render <Badge status="WEIRD" map={{}} />; assert it has class sc-badge-muted */ });
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `Badge.tsx` doesn't exist.

- [ ] **Step 3: Implement `Button`, `Input`, `Select`, `Label`, `Card`, `Badge`**

Each is a small typed wrapper per the Interfaces block above — no behavior beyond class composition and prop passthrough.

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ui/
git commit -m "add UI primitives: Button, Input, Select, Label, Card, Badge"
```

---

## Task 5: Layout, RequireAuth route guard, and routing skeleton

**Files:**
- Create: `frontend/src/components/Layout.tsx`, `frontend/src/components/Layout.test.tsx`
- Create: `frontend/src/components/RequireAuth.tsx`
- Modify: `frontend/src/App.tsx` (install `react-router-dom`, define routes)
- Create: `frontend/src/pages/LoginPage.tsx` (stub — real implementation is Task 8), one stub `<div>` component per remaining page (`InvoicesPage.tsx`, `WorkflowRunsPage.tsx`, `SchedulersPage.tsx`, `IntegrationsPage.tsx`, `OrganizationsPage.tsx`) so routes resolve to something — each stub is replaced in its own later task.

**Interfaces:**
- Consumes: `useTheme()` (Task 2) for the toggle button's current state and `toggleTheme()`; derives the logo `src` itself from `useTheme().theme` plus the `RELAY_LOGO_LIGHT`/`RELAY_LOGO_DARK` constants Task 2 exports from `lib/theme.tsx` (Task 2's `useTheme()` return type carries only `{theme, toggleTheme}` — the logo-path mapping is a plain two-way `theme === 'dark' ? RELAY_LOGO_DARK : RELAY_LOGO_LIGHT`, not part of the hook's return value). Also consumes `useAuth()` (Task 3) for `logout()` and `isAuthenticated`.
- Produces: `Layout` component (renders sidebar/mobile-topbar/backdrop/nav-links/org-name/logout/theme-toggle, children rendered inside `<main>`) wrapping every route except `/login.html`. Nav links' `active` state derives from `useLocation()`'s pathname, not a hardcoded prop. Fetches `/users/me` via `authFetch` on mount for the org name (mirrors `theme.js`'s `initOrgContext`).
- Produces: `RequireAuth` (wraps a route element; renders `<Navigate to="/login.html" />` when `useAuth().isAuthenticated` is false, else renders children) — Task 7's `RequireSuperadmin` composes with this but is a separate, additional check.
- Produces: the route table in `App.tsx`: `/login.html` → `LoginPage` (no `Layout`); `/app-relay/invoices.html`, `/app-relay/workflow-runs.html`, `/app-relay/schedulers.html`, `/app-relay/integrations.html`, `/app-relay/organizations.html` → each wrapped in `RequireAuth` + `Layout`. (`/app-relay` itself is Live Run — out of scope, not a React Router route at all; the `Layout`'s "Live Run" nav link is a plain `<a href="/app-relay">`, a full browser navigation, not a `<Link>`.)

- [ ] **Step 1: Write the failing test for `Layout`**

```tsx
// frontend/src/components/Layout.test.tsx
test('renders all 6 nav links, with the one matching the current route marked active', () => { /* render Layout at route '/app-relay/invoices.html' via MemoryRouter; assert the Invoices link has class sc-sidebar-link active and e.g. Schedulers link does not */ });
test('logout link calls useAuth().logout()', () => { /* click the logout link; assert the mocked logout was called */ });
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `Layout.tsx` doesn't exist.

- [ ] **Step 3: Implement `Layout`**

Port the sidebar/topbar markup identically from any of today's pages (e.g. `invoices.html` lines 16–40) into JSX, swapping the hardcoded `active` class for a `useLocation()`-driven check and the `href`s for `<Link>` (except the Live Run link, per Interfaces above).

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Implement `RequireAuth`, install `react-router-dom`, wire `App.tsx`'s route table, add the 6 page stubs**

Run: `npm install react-router-dom` from `frontend/`. `App.tsx`'s top-level JSX becomes `<AuthProvider><ThemeProvider><BrowserRouter><Routes>...</Routes></BrowserRouter></ThemeProvider></AuthProvider>` — `AuthProvider` (Task 3) and `ThemeProvider` (Task 2) must wrap the router so every page's `useAuth()`/`useTheme()` call has a provider above it; nothing before this step mounts them anywhere. Each stub page is a one-line placeholder (`export default function InvoicesPage() { return <div>Invoices (TODO)</div>; }`), replaced by its own task.

- [ ] **Step 6: Manual check — routing works**

Run: `npm run dev`, navigate to `http://localhost:5173/app-relay/invoices.html` in a browser with a valid `auth_token` already set in `localStorage` (set it manually via devtools for this check).
Expected: Layout renders with Invoices marked active, stub content shows; navigating without a token redirects to `/login.html`.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/Layout.tsx frontend/src/components/Layout.test.tsx frontend/src/components/RequireAuth.tsx frontend/src/App.tsx frontend/src/pages/
git add frontend/package.json frontend/package-lock.json
git commit -m "add Layout, route guard, and routing skeleton with page stubs"
```

---

## Task 6: DataTable

**Files:**
- Create: `frontend/src/components/ui/DataTable.tsx`, `frontend/src/components/ui/DataTable.test.tsx`

**Interfaces:**
- Produces: `DataTable<T>({columns, rows, getRowKey, loading?, pagination?, sort?, onRowClick?}: DataTableProps<T>)` where:
  - `columns: { key: string, header: string, sortable?: boolean, render?: (row: T) => ReactNode }[]`
  - `pagination?: { page: number, pageSize: number, total: number, pageSizeOptions: number[], onPageChange(page: number): void, onPageSizeChange(size: number): void }` — when omitted, no pager renders (covers Organizations/Schedulers/Integrations' unpaginated tables).
  - `sort?: { sortBy: string, sortDir: 'asc'|'desc', onSortChange(sortBy: string, sortDir: 'asc'|'desc'): void }` — when omitted, column headers render without sort indicators or click handlers.
  - `loading?: boolean` — when true, renders a skeleton of `columns.length` columns × a fixed row count instead of `rows` (replaces `loading.js`'s `showTableLoading`).
  - `onRowClick?: (row: T) => void` — when provided, rows get `className="clickable"` and a click handler; clicks on any element carrying `data-no-row-click` are ignored (matches today's pattern of a row-click navigation with an exempted action cell).
- Consumed by Tasks 9 (Organizations, no pagination/sort), 10 (Integrations' webhook-key table, no pagination/sort), 11 (Schedulers, no pagination/sort), 12 (Invoices, full pagination+sort+loading+onRowClick), 13 (Workflow Runs, same as Invoices).

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/components/ui/DataTable.test.tsx
test('renders one row per item using each column\'s render function', () => { /* 2 columns, 3 rows; assert 3 <tr> in tbody and the rendered cell text */ });
test('renders a loading skeleton instead of rows when loading is true', () => { /* assert no real row text present, some skeleton marker present */ });
test('clicking a sortable column header calls onSortChange with the flipped direction', () => { /* sort={{sortBy:'a', sortDir:'asc', onSortChange: fn}}, column a is sortable; click its header; assert fn called with ('a','desc') */ });
test('onRowClick fires for a plain cell but not for a cell marked data-no-row-click', () => { /* render a column whose render() includes a child with data-no-row-click; click it vs click a plain cell; assert handler call counts */ });
test('omitting pagination renders no pager controls', () => { /* assert no prev/next buttons present */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `DataTable.tsx` doesn't exist.

- [ ] **Step 3: Implement `DataTable`**

Table/thead/tbody structure per today's `sc-table-wrap`/`sc-card` markup (e.g. `invoices.html` lines 73–109); sort-indicator text matches today's `updateSortIndicators()` (`▲`/`▼` suffix on the active column's header label).

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ui/DataTable.tsx frontend/src/components/ui/DataTable.test.tsx
git commit -m "add DataTable component"
```

---

## Task 7: InlineEditCell and RequireSuperadmin

**Files:**
- Create: `frontend/src/components/ui/InlineEditCell.tsx`, `frontend/src/components/ui/InlineEditCell.test.tsx`
- Create: `frontend/src/components/RequireSuperadmin.tsx`, `frontend/src/components/RequireSuperadmin.test.tsx`

**Interfaces:**
- Produces: `InlineEditCell({value, onSave}: {value: string, onSave(newValue: string): void | Promise<void>})` — renders `value` as text with an edit-pencil button; clicking it swaps to an input (focused, selected); `Enter` or blur calls `onSave` (skipped if the value is unchanged or empty) and reverts to text; `Escape` reverts without saving. Direct port of `organizations.html`'s rename interaction (lines 85–141) and reused by `schedulers.html`'s failure-cutoff cell. Consumed by Tasks 9 and 11.
- Produces: `RequireSuperadmin({check, children}: {check: () => Promise<boolean>, children: ReactNode})` — on mount, calls `check()` (the caller's own "make the page's first data call and report whether it 403'd" function); while pending, renders nothing; once resolved, renders `children` if `true`, else the fixed fallback markup `<div className="sc-card p-4">Superadmin access required.</div>`. Consumed whole-page by Task 9 (`OrganizationsPage`) and Task 10 (`IntegrationsPage`, wrapping the entire page per Global Constraints).

- [ ] **Step 1: Write the failing tests for `InlineEditCell`**

```tsx
// frontend/src/components/ui/InlineEditCell.test.tsx
test('clicking the pencil shows a focused input pre-filled with the current value', () => { /* ... */ });
test('pressing Enter with a changed, non-empty value calls onSave and reverts to text', async () => { /* ... */ });
test('pressing Enter with an unchanged value does not call onSave', async () => { /* ... */ });
test('pressing Escape reverts without calling onSave', () => { /* ... */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `InlineEditCell.tsx` doesn't exist.

- [ ] **Step 3: Implement `InlineEditCell`**

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Write the failing tests for `RequireSuperadmin`**

```tsx
// frontend/src/components/RequireSuperadmin.test.tsx
test('renders children when check() resolves true', async () => { /* ... */ });
test('renders the fallback message when check() resolves false, and does not render children', async () => { /* ... */ });
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — `RequireSuperadmin.tsx` doesn't exist.

- [ ] **Step 7: Implement `RequireSuperadmin`**

- [ ] **Step 8: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add frontend/src/components/ui/InlineEditCell.tsx frontend/src/components/ui/InlineEditCell.test.tsx frontend/src/components/RequireSuperadmin.tsx frontend/src/components/RequireSuperadmin.test.tsx
git commit -m "add InlineEditCell and RequireSuperadmin"
```

---

## Task 8: LoginPage

**Files:**
- Create: `frontend/src/pages/LoginPage.tsx` (replaces Task 5's stub), `frontend/src/pages/LoginPage.test.tsx`

**Interfaces:**
- Consumes: `Button`, `Input`, `Label`, `Card` (Task 4), `useTheme` (Task 2, for the theme-toggle button login.html also has).
- Endpoints: `POST /auth/jwt/login` (form-urlencoded `username`/`password`, same field names as today) on password submit; `GET /auth/google/authorize` (returns `{authorization_url}`) on the Google button click, then `window.location.href = authorization_url`.
- Produces: on a successful password login, stores the returned `access_token` into `localStorage.auth_token` and navigates to `/app-relay` (per Global Constraints — not a React Router `<Navigate>`, since `/app-relay` is outside this app).

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/LoginPage.test.tsx
test('submitting valid credentials stores the token and navigates to /app-relay', async () => { /* mock fetch to resolve {access_token: 'tok'} for POST /auth/jwt/login; fill email/password; submit; assert localStorage.auth_token === 'tok' and window.location.href === '/app-relay' */ });
test('a non-ok login response shows "Incorrect email or password." and does not navigate', async () => { /* mock fetch to resolve {ok:false}; submit; assert error text visible, no navigation, no token stored */ });
test('clicking "Sign in with Google" navigates to the authorization_url the backend returns', async () => { /* mock fetch to resolve {authorization_url: 'https://accounts.google.com/...'}; click; assert window.location.href */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — still the Task 5 stub.

- [ ] **Step 3: Implement `LoginPage`**

Markup ported from `login.html` (lines 13–54) using `Button`/`Input`/`Label`/`Card`; logic ported from its inline `<script>` (lines 58–93) — same two fetch calls, same field names, same error copy.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/LoginPage.tsx frontend/src/pages/LoginPage.test.tsx
git commit -m "implement LoginPage"
```

---

## Task 9: OrganizationsPage

**Files:**
- Create: `frontend/src/pages/OrganizationsPage.tsx` (replaces Task 5's stub), `frontend/src/pages/OrganizationsPage.test.tsx`

**Interfaces:**
- Consumes: `RequireSuperadmin` (Task 7, wrapping the whole page — `check` makes the `GET /organizations` call and reports `response.status !== 403`), `DataTable` (Task 6, no pagination/sort — just `columns`/`rows`), `InlineEditCell` (Task 7, for the name cell), `Button`/`Input`/`Label`/`Card` (Task 4), `authFetch` (Task 3).
- Endpoints: `GET /organizations`; `POST /organizations` (`{name}`); `PATCH /organizations/:id` (`{name}`).

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/OrganizationsPage.test.tsx
test('renders the Superadmin fallback when GET /organizations 403s', async () => { /* ... */ });
test('renders a row per organization when GET /organizations succeeds', async () => { /* ... */ });
test('submitting the create form POSTs the name and reloads the list', async () => { /* ... */ });
test('saving an inline rename PATCHes the new name', async () => { /* ... */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — still the Task 5 stub.

- [ ] **Step 3: Implement `OrganizationsPage`**

Direct port of `organizations.html`'s create-form + table (lines 48–72, 143–167) onto the shared components.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Manual check against the running backend**

Run: `npm run dev` (backend already running on 8743 per Task 1 Step 8), log in as a superadmin user, visit `/app-relay/organizations.html`.
Expected: list loads, create works, inline rename works — matching `organizations.html`'s current behavior exactly.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/OrganizationsPage.tsx frontend/src/pages/OrganizationsPage.test.tsx
git commit -m "implement OrganizationsPage"
```

---

## Task 10: IntegrationsPage

**Files:**
- Create: `frontend/src/pages/IntegrationsPage.tsx` (replaces Task 5's stub), `frontend/src/pages/IntegrationsPage.test.tsx`

**Interfaces:**
- Consumes: `RequireSuperadmin` (Task 7, wrapping the **entire** page per Global Constraints — `check` makes the `GET /integrations/gmail/status` call and reports `response.status !== 403`), `DataTable` (Task 6, no pagination/sort, for the webhook-keys table), `Badge` (Task 4, for webhook-key status), `Button`/`Input`/`Card` (Task 4), `authFetch` (Task 3).
- Endpoints: `GET /integrations/gmail/status`; `GET /integrations/gmail/connect?token=...` (full navigation, not `authFetch` — same reason as today: a navigation can't carry a header); `POST /integrations/gmail/disconnect`; `POST /integrations/gmail/test`; `GET /integrations/dealercenter-credentials/status`; `POST /integrations/dealercenter-credentials` (`{username, password}`); `GET /webhook-api-keys`; `POST /webhook-api-keys` (`{label}`); `POST /webhook-api-keys/:id/revoke`.

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/IntegrationsPage.test.tsx
test('renders the Superadmin fallback for the whole page when the first call 403s', async () => { /* ... */ });
test('shows "Connected as ..." with a Disconnect/Test Connection pair when Gmail is connected', async () => { /* ... */ });
test('shows "Not connected" with only a Connect button when Gmail is not connected', async () => { /* ... */ });
test('clicking Connect navigates to /integrations/gmail/connect with the stored token as a query param', () => { /* ... */ });
test('submitting the DealerCenter credentials form POSTs username/password and shows "Saved."', async () => { /* ... */ });
test('the webhook URL field shows {origin}/webhooks/invoices and Copy copies it', async () => { /* ... */ });
test('creating a webhook API key shows the raw key once and reloads the key list', async () => { /* ... */ });
test('revoking a key disables its revoke button after reload', async () => { /* ... */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — still the Task 5 stub.

- [ ] **Step 3: Implement `IntegrationsPage`**

Direct port of `integrations.html`'s four cards and inline `<script>` (lines 48–107, 112–297) onto the shared components; the `webhookKeyCard`'s own separate 403-hiding (lines 262–268) is now redundant with the page-level `RequireSuperadmin` and is dropped.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/IntegrationsPage.tsx frontend/src/pages/IntegrationsPage.test.tsx
git commit -m "implement IntegrationsPage"
```

---

## Task 11: SchedulersPage

**Files:**
- Create: `frontend/src/pages/SchedulersPage.tsx` (replaces Task 5's stub), `frontend/src/pages/SchedulersPage.test.tsx`

**Interfaces:**
- Consumes: `DataTable` (Task 6, no pagination/sort, with `loading` during initial fetch), `InlineEditCell` (Task 7, for the failure-cutoff cell), `Button`/`Input`/`Select`/`Label`/`Card` (Task 4), `authFetch` (Task 3).
- Endpoints: `GET /timezones`; `GET /schedulers`; `POST /schedulers` (`{name, frequency_unit, target_status, timezone, occurrences, failure_cutoff_hours?}`); `PATCH /schedulers/:id` (`{is_active?}` or `{failure_cutoff_hours?}`); `DELETE /schedulers/:id`.

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/SchedulersPage.test.tsx
test('the failure-cutoff field is only visible when target_status is FAILED', () => { /* ... */ });
test('choosing WEEK shows a day-of-week select per occurrence row; choosing MONTH shows a day-of-month input instead', () => { /* ... */ });
test('submitting with target_status FAILED and an occurrence list POSTs occurrences without a stray day_of_week/day_of_month for a DAY-frequency row', async () => { /* this is the Review Focus case: build with frequency_unit=DAY, assert the POST body's occurrences have neither key */ });
test('toggling a row\'s Active checkbox PATCHes is_active', async () => { /* ... */ });
test('editing the inline failure-cutoff cell PATCHes failure_cutoff_hours', async () => { /* ... */ });
test('clicking Delete DELETEs the scheduler and reloads the list', async () => { /* ... */ });
test('the timezone select defaults to the browser-detected zone, added to the list if not already present', () => { /* mock Intl.DateTimeFormat().resolvedOptions().timeZone; assert it's selected after GET /timezones resolves */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — still the Task 5 stub.

- [ ] **Step 3: Implement `SchedulersPage`**

Direct port of `schedulers.html`'s form + table + inline `<script>` (lines 48–121, 124–350), including the dynamic occurrence-row logic (`buildOccurrenceRow`/`updateOccurrenceRowVisibility`/`collectOccurrences`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/SchedulersPage.tsx frontend/src/pages/SchedulersPage.test.tsx
git commit -m "implement SchedulersPage"
```

---

## Task 12: InvoicesPage

**Files:**
- Create: `frontend/src/pages/InvoicesPage.tsx` (replaces Task 5's stub), `frontend/src/pages/InvoicesPage.test.tsx`

**Interfaces:**
- Consumes: `DataTable` (Task 6, full pagination+sort+loading+onRowClick), `Badge` (Task 4, 9-status map from `invoices.html` lines 144–155), `Button`/`Input`/`Select` (Task 4), `authFetch` (Task 3).
- Endpoints: `GET /invoices?page&page_size&sort_by&sort_dir&search&status&failure_category`; `GET /invoices/failure-categories`; `POST /invoices/bulk-run` (`{invoice_ids}`); `POST /invoices/:id/sync-callback`.

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/InvoicesPage.test.tsx
test('renders one row per invoice with its status badge and formatted cost', async () => { /* assert "$123.45" formatting matches toFixed(2) */ });
test('changing the search input debounces, then reloads page 1 with the search param', async () => { /* use fake timers; type; advance 300ms; assert the GET call's querystring */ });
test('checking a row checkbox updates "Run selected (N)" without changing the status/search filters', async () => { /* Review Focus case */ });
test('changing the status filter reloads the table but does not clear existing row selections', async () => { /* Review Focus case: select a row, change STATUS_FILTER, assert the selection Set is unchanged */ });
test('a QUEUED or RUNNING row\'s checkbox is disabled', () => { /* ... */ });
test('clicking "Run selected" POSTs the selected ids and shows the queued/skipped summary text', async () => { /* mock response {queued: [...], skipped: [{id, reason}]}; assert summary text */ });
test('clicking the "use in Live Run" action navigates to /app-relay?invoice_id=:id', () => { /* ... */ });
test('clicking a row (not an action cell) navigates to /app-relay?invoice_id=:id; clicking an action cell does not', () => { /* data-no-row-click behavior, via DataTable's onRowClick contract */ });
test('clicking Sync Aviara Connect POSTs to sync-callback and shows "Synced ✓" on success', async () => { /* ... */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — still the Task 5 stub.

- [ ] **Step 3: Implement `InvoicesPage`**

Direct port of `invoices.html`'s filter bar + table + pager + inline `<script>` (lines 42–111, 114–397) onto `DataTable`; selection state (`selectedInvoiceIds`-equivalent) lives in the page component's own state, untouched by any filter/sort/pagination handler — only by checkbox/select-all handlers and the bulk-run success handler (matches today's comment at `invoices.html` lines 117–120).

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/InvoicesPage.tsx frontend/src/pages/InvoicesPage.test.tsx
git commit -m "implement InvoicesPage"
```

---

## Task 13: WorkflowRunsPage

**Files:**
- Create: `frontend/src/pages/WorkflowRunsPage.tsx` (replaces Task 5's stub), `frontend/src/pages/WorkflowRunsPage.test.tsx`

**Interfaces:**
- Consumes: `DataTable` (Task 6, full pagination+sort+loading+onRowClick, plus a second, unpaginated `DataTable` for the step-detail panel), `Badge` (Task 4, 4-status map from `workflow_runs.html` lines 148–153), `Button`/`Input`/`Select` (Task 4), `authFetch` (Task 3).
- Endpoints: `GET /workflow-runs?page&page_size&sort_by&sort_dir&search&status&failure_category`; `GET /workflow-runs/failure-categories`; `GET /workflow-runs/:id`.

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/WorkflowRunsPage.test.tsx
test('renders one row per run with its status badge and formatted started/finished times', async () => { /* ... */ });
test('clicking a row (not the "use in Live Run" action) opens the detail panel and loads its steps', async () => { /* ... */ });
test('the "use in Live Run" action is disabled when invoice_id is null', () => { /* ... */ });
test('the detail panel renders step tool name, status badge, duration, and the stepDetails-derived text', async () => { /* mirrors today's stepDetails(): reason, or memo for an "exists" step, or uploaded_as, or warnings, or vendor, else "—" */ });
test('closing the detail panel hides it', () => { /* ... */ });
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- --run` from `frontend/`.
Expected: FAIL — still the Task 5 stub.

- [ ] **Step 3: Implement `WorkflowRunsPage`**

Direct port of `workflow_runs.html`'s filter bar + table + pager + detail panel + inline `<script>` (lines 42–122, 124–353), including `stepDetails()`'s exact field-precedence logic (lines 169–178).

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- --run` from `frontend/`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/WorkflowRunsPage.tsx frontend/src/pages/WorkflowRunsPage.test.tsx
git commit -m "implement WorkflowRunsPage"
```

---

## Task 14: Local end-to-end verification, production build, and backend cutover

**Files:**
- Modify: `backend/dealercenter_agent/web/app.py` (the 6 named routes; add a `StaticFiles` mount for the built assets)
- Delete: `backend/dealercenter_agent/web/static/login.html`, `invoices.html`, `workflow_runs.html`, `schedulers.html`, `integrations.html`, `organizations.html`, `theme.js`, `auth.js`, `loading.js`
- Keep untouched: `backend/dealercenter_agent/web/static/index.html` (Live Run), `aviara_browserops_landing_v2.html`, `theme.css` (now sourced from `frontend/src/theme.css`, but the backend copy stays since `index.html` still links it), logo assets.
- Create: `backend/tests/web/test_spa_routes.py`

**Interfaces:**
- Consumes: the finished `frontend/dist/` produced by `npm run build` (Task 14 Step 1).

- [ ] **Step 1: Manual end-to-end check against the dev server, every page**

Run: `npm run dev` with the FastAPI backend running. Log in via password, confirm landing on `/app-relay`. Log out, log back in, then separately click through: Invoices (search, each filter, sort, bulk-run, sync, row navigation), Workflow Runs (search, filters, sort, row detail open/close), Schedulers (create with each frequency unit, toggle active, edit cutoff, delete), Organizations (create, rename), Integrations (Gmail status display only — full connect/test deferred to Step 4; DC-credentials save; webhook URL copy; create/revoke a webhook key). Confirm theme toggle and sidebar mobile-collapse still work on every page.
Expected: every interaction matches the equivalent static-HTML page's current behavior, with no console errors.

- [ ] **Step 2: Production build**

Run: `npm run build` from `frontend/`.
Expected: `frontend/dist/index.html` and `frontend/dist/assets/*` exist, build exits 0.

- [ ] **Step 3: Write the failing backend test**

```python
# backend/tests/web/test_spa_routes.py
import pytest
from fastapi.testclient import TestClient
from dealercenter_agent.web.app import app

client = TestClient(app)

@pytest.mark.parametrize("path", [
    "/login.html",
    "/app-relay/invoices.html",
    "/app-relay/workflow-runs.html",
    "/app-relay/schedulers.html",
    "/app-relay/integrations.html",
    "/app-relay/organizations.html",
])
def test_spa_route_serves_built_index_html(path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert "<div id=\"root\">" in resp.text  # Vite's mount point, not the old per-page markup

def test_live_run_route_is_unchanged():
    resp = client.get("/app-relay")
    assert resp.status_code == 200
    assert "<div id=\"root\">" not in resp.text  # still the old static index.html, untouched
```

- [ ] **Step 4: Run test to verify it fails**

Run: `pytest backend/tests/web/test_spa_routes.py -v`.
Expected: FAIL — the 6 routes still return their old per-page static files, which don't contain `<div id="root">`.

- [ ] **Step 5: Repoint the 6 routes in `app.py`, add the assets mount, delete the dead static files**

Each of the 6 routes' handler body becomes `return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")` (reusing the existing `_no_cache_file` helper). Add `app.mount("/assets", StaticFiles(directory=FRONTEND_DIST_DIR / "assets"), name="spa-assets")` near the app's other mounts. Delete the 6 old HTML files and the 3 now-dead JS files listed under Files above — confirm with `grep -rl` across `backend/dealercenter_agent/web/` that nothing still references `theme.js`, `auth.js`, or `loading.js` before deleting them (`index.html`/Live Run must not reference them, or this step would break it — verify first, and if it does, leave the referenced file in place and note it in the plan's ledger instead of deleting it).

- [ ] **Step 6: Run test to verify it passes**

Run: `pytest backend/tests/web/test_spa_routes.py -v`.
Expected: PASS.

- [ ] **Step 7: Run the full backend suite**

Run: `pytest backend/tests/ -v`.
Expected: PASS — confirms deleting the static files and JS didn't break any existing backend test (e.g. the OAuth redirect test, which only asserts on the redirect `Location`, not on page content).

- [ ] **Step 8: Final manual check**

Repeat Step 1's click-through against `npm run build`'s output served through FastAPI directly (no Vite dev server) — this time including the full Gmail connect/disconnect/test flow, per the Global Constraints note that this only works against the built assets.
Expected: identical behavior to Step 1, Gmail connect/test now exercised successfully.

- [ ] **Step 9: Commit**

```bash
git add backend/dealercenter_agent/web/app.py backend/tests/web/test_spa_routes.py
git add frontend/dist -f   # if the team wants the build committed; otherwise add frontend/dist to .gitignore instead and document the build step in deployment docs — builder's call, not pinned here
git rm backend/dealercenter_agent/web/static/login.html backend/dealercenter_agent/web/static/invoices.html backend/dealercenter_agent/web/static/workflow_runs.html backend/dealercenter_agent/web/static/schedulers.html backend/dealercenter_agent/web/static/integrations.html backend/dealercenter_agent/web/static/organizations.html backend/dealercenter_agent/web/static/theme.js backend/dealercenter_agent/web/static/auth.js backend/dealercenter_agent/web/static/loading.js
git commit -m "cut backend over to the built React SPA; remove dead static pages"
```

---

## Plan self-review notes

- **Spec coverage:** every Goal maps to a task (full cutover: Tasks 8–13; reusable components: Tasks 4/6/7; local-first testing: Task 1 Step 8, every page task's manual-check step, Task 14 Steps 1/8; senior-quality/no duplication: shared Layout/DataTable/Badge/InlineEditCell/RequireSuperadmin used across all page tasks instead of per-page copies). Every Constraint has an owning task noted in Global Constraints. Both builder-check findings from the design doc (Integrations' page-wide superadmin gate; Gmail's build-only dev-loop limit) are reflected in Task 10 and Task 14/Global Constraints respectively.
- **Review Focus:** all five items have an owning task and an explicit test, listed above.
- **Deferred to the builder, deliberately:** exact TypeScript response-shape types (derive from each endpoint's real JSON), `DataTable`'s exact column-definition shape beyond what Task 6's Interfaces pins, exact `npm`/`pnpm` choice (plan uses `npm` throughout), whether `frontend/dist` is committed or gitignored (Task 14 Step 9 flags the choice inline rather than picking for the user).
