# Frontend React Migration — Design

## Intent and why

The current Relay dashboard frontend is 6 standalone server-rendered HTML
files (`login.html`, `index.html` [Live Run], `invoices.html`,
`workflow_runs.html`, `schedulers.html`, `integrations.html`,
`organizations.html` — 7 files, 6 of which are in scope here; Live Run is
excluded, see Non-goals) served directly by FastAPI as static files, each
duplicating the same sidebar/topbar markup and hand-rolling its own
vanilla-JS table/form logic. This works today but will not scale to the
two features planned next: a workflow-builder agent and a
workflow-fix-suggestion agent, both of which need a JSON/schema-driven UI
(dynamic forms, a node-style editor, live validation) that is painful to
hand-roll in raw HTML/JS and a natural fit for a component framework.

This project replaces the 6 in-scope pages with a React single-page app,
built once with a small shared component library (layout, data table,
status badge, form primitives), so the upcoming workflow-engine UI has a
real foundation to build on instead of a 7th copy-pasted HTML file.

This is explicitly a prerequisite the user asked to land *before* the
separate, already-discussed plan to containerize the interactive Live Run
feature per-org — Live Run's frontend will be rebuilt once, after that
backend design is settled, not twice.

## Goals

- Replace `login.html`, `invoices.html`, `workflow_runs.html`,
  `schedulers.html`, `integrations.html`, `organizations.html` with a
  single React SPA, full cutover (all 6 at once, not incremental).
- Preserve the current visual design and branding exactly: same
  `theme.css` tokens, same Tailwind utility classes, same light/dark
  toggle behavior, same logo assets, same Lucide icons.
- Preserve current functionality exactly: every API call, every piece of
  business logic (bulk invoice run, scheduler occurrence editor, webhook
  key management, Gmail OAuth connect flow, organization rename, etc.)
  behaves identically from the user's point of view.
- Build a small set of genuinely reusable components (layout shell, data
  table, status badge, form primitives) used by all 6 pages, so adding a
  7th page later is cheap and consistent — this is the explicit "write
  once, reuse" requirement.
- Senior-production-quality code: typed where it earns its keep,
  consistent patterns across pages, no copy-pasted markup between pages.
- Testable locally end-to-end before any deployment discussion.

## Non-goals

- Live Run (`index.html` / `/app-relay`) is **not** migrated in this
  project. It stays exactly as it is today — untouched route, untouched
  file — until the container-delegation design for Live Run is decided.
  The new app's sidebar links to it as a plain cross-page navigation
  (full browser navigation, not a client-side route).
- The public marketing landing page (`aviara_browserops_landing_v2.html`,
  served at `/`) is out of scope — different audience (unauthenticated,
  public), different purpose, not part of the authenticated dashboard.
- No visual redesign. No new features beyond what the 6 pages already do.
- No workflow-builder or workflow-fix-suggestion UI yet — this project
  only builds the foundation those will later sit on.
- No change to any backend route's request/response shape. The backend
  API is the contract; this project only changes what calls it.

## Anti-goals

- A migration that technically works but regresses a small interaction
  (e.g. the invoice table's "select all, run selected" bulk flow, or the
  scheduler's dynamic occurrence-row editor) counts as a failure even if
  the page "loads."
- Introducing a heavy state-management layer (Redux, etc.) or a component
  library that fights the existing Tailwind/`theme.css` styling — both
  would add code and ceremony this app's size doesn't need, working
  against the "fewer lines" goal.
- Silently dropping the OAuth-token-in-query-param mechanics (Google
  sign-in callback, Gmail connect) — these exist because a plain
  navigation can't carry an `Authorization` header; the replacement must
  preserve them, not "simplify" them into something that breaks.

## Constraints

- Backend API is unchanged: every `authFetch`-style call in the current
  pages (listed per-page below) keeps its exact method, path, and
  payload shape.
- Auth mechanics are unchanged: JWT in `localStorage` under
  `auth_token`, `Authorization: Bearer <token>` header, 401 →
  redirect to `/login.html`-equivalent, OAuth callback delivers the
  token via a `?token=` query param (not a cookie) because
  `OAuthCallbackRedirectMiddleware` has no other way to hand it over.
- Theme mechanics are unchanged: `data-theme` attribute on `<html>`,
  persisted in `localStorage` under `theme`, default light, logo swap
  between `/aviara-relay-logo.avif` and `/aviara-relay-light-logo.avif`.
- Visual tokens (`theme.css`, 624 lines) are reused as-is — not rewritten,
  not reinterpreted into a different styling system.
- Icons stay Lucide (currently via `unpkg` CDN script + `lucide.createIcons()`;
  the React app uses the `lucide-react` npm package instead, same icon set).
- Superadmin-only pages (Organizations, and — confirmed on the backend —
  the entire Integrations page, not just its webhook-key section)
  currently detect this via a `403` on their first load call and swap in
  a fallback message — same pattern must be preserved, not an upfront
  role check baked into routing (the backend is still the source of
  truth for who can see what).
- Both login paths (password form, Google OAuth) land the user on
  `/app-relay` (Live Run) today. The new `LoginPage` keeps doing the same
  for password login — user's explicit call, for consistency with the
  OAuth path, whose redirect target is backend code and out of scope to
  change here anyway.

## Approaches

### Framework: React + Vite (decided)

Considered React vs Angular, since the user left this open ("whatever
fits best"). Angular's module/DI/RxJS ceremony is more structure than an
app this size (6 pages, no deep state graph) needs, and works against the
explicit "write less code" goal. React's function-components-plus-hooks
model is leaner here, and is also a more natural fit for the planned
JSON-schema-driven workflow editor than Angular's heavier component
model. **Picked: React 18 + Vite** — Vite needs near-zero config and has
a fast local dev loop, which matters for "test locally first."

### Routing: SPA with client-side routing, FastAPI keeps the same URL paths (decided)

Two options:

- **A — SPA, React Router, same URL paths.** FastAPI's existing named
  routes (`/login.html`, `/app-relay/invoices.html`, etc.) all return the
  same built `index.html`; React Router matches the path client-side and
  renders the right page. No bookmarked/linked URL breaks. One shared
  `<Layout>` renders the sidebar/topbar once instead of 6 copies.
- **B — Vite multi-page build**, one HTML entry per route, mirroring
  today's file-per-page structure almost exactly. Keeps FastAPI routes
  even simpler (still literally one static file per route) but means no
  shared app shell at the JS level — each entry re-mounts its own copy of
  the layout, which is the exact duplication this project exists to
  remove.

**Picked: A.** It's the one that actually buys the "write once, reuse"
goal; B would just move the duplication from HTML into Vite config.

### Migration scope: full cutover now, all 6 pages (user's decision)

Considered incremental (shell + 1-2 pages first, rest later) vs all 6 at
once. User chose full cutover. This is consistent with the pages being
small and mostly independent (no page depends on another's internal
state) — the risk of doing them together is low, and it avoids running
two parallel frontend stacks (old static pages + new SPA) for longer than
necessary.

## Decided how

### Repo layout

```
frontend/                          # new, sibling to backend/
  src/
    main.tsx                       # mounts <App/>, router setup
    App.tsx                        # <AuthProvider><ThemeProvider><Router/></.../>
    lib/
      api.ts                       # authFetch() equivalent: adds Bearer header, 401 → redirect
      auth.tsx                     # AuthProvider + useAuth(): token storage, OAuth-token capture on mount
      theme.tsx                    # ThemeProvider + useTheme(): data-theme attr, localStorage, logo swap
    components/
      Layout.tsx                   # sidebar + mobile topbar + backdrop + theme toggle + logout; wraps all pages except Login
      RequireSuperadmin.tsx        # renders children, or a fallback message on a wrapped call's 403
      ui/
        Button.tsx                 # thin wrapper over sc-btn + variant classes
        Input.tsx / Select.tsx / Label.tsx   # thin wrappers over sc-input / sc-select / sc-label
        Card.tsx                   # sc-card wrapper
        Badge.tsx                  # status→className map, used by Invoices + Workflow Runs + webhook-key status
        DataTable.tsx              # paginated + sortable + searchable table: headers, rows, skeleton, pager
        InlineEditCell.tsx         # click-to-edit text cell (Organizations rename, Schedulers failure-cutoff)
    pages/
      LoginPage.tsx
      InvoicesPage.tsx
      WorkflowRunsPage.tsx
      SchedulersPage.tsx
      IntegrationsPage.tsx
      OrganizationsPage.tsx
  index.html                        # Vite entry
  vite.config.ts                    # dev server proxy: /invoices, /organizations, /auth, etc. → FastAPI
  package.json / tsconfig.json
```

### Local dev setup

`npm run dev` runs Vite's dev server (default port 5173) with a proxy
rule forwarding every non-asset path (`/auth/*`, `/invoices*`,
`/organizations*`, `/integrations*`, `/schedulers*`, `/workflow-runs*`,
`/users/me`, `/webhook-api-keys*`, `/timezones`) to the already-running
FastAPI backend (port 8743, per the existing `.claude/launch.json`). This
is how "test locally first" happens: no backend change needed to develop
against it.

**Known limit of the dev loop:** Gmail connect/disconnect/test cannot be
exercised through the Vite dev server. Google's registered OAuth redirect
URI and the backend's own post-connect `RedirectResponse` both target the
FastAPI port (8743), not Vite's (5173) — and that's backend code, out of
scope to change here. Verify Gmail connect/disconnect/test after
`npm run build` (serving the real built assets through FastAPI), not
through the live-reloading dev server. Every other page/flow is fully
testable through the dev server.

### Production build and serving

`npm run build` outputs `frontend/dist/` (one `index.html` + hashed
`assets/*.js`/`*.css`). `app.py` changes:

- Mount `frontend/dist/assets` via `StaticFiles` at `/assets`.
- The 6 existing routes (`/login.html`, `/app-relay/invoices.html`,
  `/app-relay/workflow-runs.html`, `/app-relay/schedulers.html`,
  `/app-relay/integrations.html`, `/app-relay/organizations.html`) each
  return `FileResponse(frontend/dist/index.html)` instead of their old
  per-page static file.
- `/app-relay` (Live Run) is **not touched** — still returns the old
  `index.html` static file, per Non-goals.
- Delete the 6 old static HTML files once their routes are repointed
  (`login.html`, `invoices.html`, `workflow_runs.html`,
  `schedulers.html`, `integrations.html`, `organizations.html`) — no
  reason to keep dead files around.
- `theme.js`, `auth.js`, `loading.js` become dead code once every page
  that loaded them is migrated — delete them too. `theme.css` is kept
  as-is and imported by the Vite build instead of linked via `<link>`.

### Component mapping from today's pages

- **Layout** (sidebar, mobile topbar + backdrop, brand row, org-name
  fetch via `/users/me`, nav links, logout, theme toggle) — identical
  markup currently duplicated in `index.html`, `invoices.html`,
  `organizations.html`, `integrations.html`, `schedulers.html`,
  `workflow_runs.html`. One `Layout` component, active-link styling
  driven by the current route instead of a hardcoded `active` class per
  file.
- **DataTable** — covers Invoices (search debounce, status + failure
  filters, sortable headers, row-select checkboxes, bulk action button,
  pager, loading skeleton) and Workflow Runs (search, status + failure
  filters, sortable headers, pager, loading skeleton, expandable detail
  panel below the table). Built with props for: columns, sort state,
  page state, optional row-selection, optional loading skeleton —
  Organizations' and Schedulers' and Integrations' simpler
  (unpaginated/unfiltered) tables also render through it with
  pagination/sort/filter props omitted.
- **Badge** — `STATUS_BADGE` maps from `invoices.html` (9 invoice
  statuses) and `workflow_runs.html` (4 run statuses), plus the webhook
  key Active/Expired/Revoked map from `integrations.html` — same
  component, different map passed in per page.
- **InlineEditCell** — Organizations' click-pencil-to-rename-with-Enter/
  Escape pattern, and Schedulers' inline failure-cutoff-hours input —
  same text-field-swap interaction, parameterized by value + save
  callback.
- **RequireSuperadmin** — wraps Organizations' whole page and the
  **entire** `IntegrationsPage` (confirmed via the backend:
  `GET/POST /integrations/gmail/*` and
  `/integrations/dealercenter-credentials*` are superadmin-gated exactly
  like `/webhook-api-keys`, so today a non-superadmin's whole Integrations
  page — not just the webhook-key card — goes blank with the one
  "Superadmin access required." message; `RequireSuperadmin` must
  reproduce that, not gate the webhook-key section alone).
- Page-specific logic with no cross-page reuse, implemented directly in
  each page component: Invoices' "use in Live Run" row action (navigates
  to `/app-relay?invoice_id=...`, a real cross-app navigation, unchanged);
  Schedulers' dynamic occurrence-row editor and timezone-select
  auto-detect; Integrations' Gmail connect/disconnect/test, DC-credentials
  form, webhook URL copy, webhook API key create/revoke;
  Organizations' create-org form.

### What's left to the builder

- Exact TypeScript types for each API response shape (invoice, scheduler,
  webhook key, etc.) — derive from the JSON each endpoint already
  returns; not pinned here since it's mechanical and the plan/tests will
  catch a mismatch.
- Whether `DataTable` takes a full render-prop per cell or a simpler
  `columns: {key, header, render?}[]` shape — an implementation detail
  that doesn't change behavior.
- Exact Tailwind/Vite plugin versions — pick current stable releases at
  implementation time.
- Whether `npm` or `pnpm` — either is fine; default to `npm` unless the
  builder has a reason not to.
