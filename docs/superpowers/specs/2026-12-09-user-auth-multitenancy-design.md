# User Auth & Multi-Tenancy Design

## Intent and Why

The app currently has no authentication at all — every route in `app.py`,
`webhooks.py`, and `schedulers.py` is open. As more people get access to
the dashboard and more dealer orgs come on board, we need real login,
Google SSO, and a two-tier permission model (org-scoped admins,
cross-org superadmins) before this can be handed to anyone outside the
current small circle.

## Goals

- Email/password login and Google OAuth login, both issuing a JWT the
  frontend uses for every subsequent request.
- Two roles: `superadmin` (global, not tied to one org) and `admin`
  (tied to exactly one org).
- Organization CRUD, user CRUD, with the permission rules the user
  specified (below).
- A seeder that guarantees `software@aviaralabs.com` exists as
  superadmin and the `Tailgate` org exists, on a fresh/every boot.
- `/webhooks/invoices` and its callback route stay fully unauthenticated.

## Non-Goals

- More than two roles, or per-permission (as opposed to per-role) grants.
- Multi-org membership for admins (one admin = one org, for now).
- Any paid third-party auth service (Auth0, Clerk, etc.) — self-hosted
  only, using free/open-source libraries.
- Rate limiting, account lockout, email verification flows, password
  reset UI — login + the role/org rules above are in scope; the rest
  is future work.
- Changing anything about the existing `/webhooks/invoices` contract.

## Anti-Goals

- A design that makes `/webhooks/invoices` accidentally require auth
  later just because it shares a router prefix with authenticated
  routes — it must be trivially, visibly separate.
- Silently letting an admin create or delete a superadmin.
- A seeder that is only safe to run once (it must be safe on every
  app boot, matching the existing `seed_dummy_invoices.py` style of
  "re-run is a no-op if already seeded").

## Constraints

- FastAPI + SQLAlchemy 2.0 (declarative `Mapped`/`mapped_column`),
  dialect-agnostic column types only (project already targets SQLite
  in tests, Postgres and MySQL in prod — see `db/models.py` docstring).
  No Postgres-only types (no native UUID column, no JSONB).
- Integer primary keys, matching every existing table in
  `db/models.py` (not UUID) — stay consistent with the codebase.
- No paid auth vendor.
- `DATABASE_URL`/`DB_BACKEND` continue to come from `.env` at the repo
  root via the existing `DBConfig` pattern (`config.py`).
- Alembic migrations, matching the existing `alembic/versions/` history.

## Approaches Considered

1. **Hand-rolled auth** (bcrypt/argon2 + manual JWT issuing/verification
   + manual OAuth code exchange). Full control, but reinvents password
   hashing, token refresh, and Google's OAuth dance — exactly the
   "re-inventing the wheel" the user wants to avoid, and the most
   likely place to introduce a real security bug.
2. **fastapi-users + httpx-oauth** (recommended). `fastapi-users`
   gives a batteries-included `User` SQLAlchemy base, password hashing
   (via `pwdlib` internally — no separate install needed), a JWT auth
   backend, and ready-made login/register routers. `httpx-oauth` is
   its companion library for OAuth providers (Google included) and
   plugs straight into fastapi-users' OAuth router. This covers
   "login + password + JWT + Google" entirely with maintained,
   free, open-source libraries — only the multi-tenant RBAC on top is
   custom, because no generic library can know this project's specific
   role rules.
3. **Authlib for OAuth instead of httpx-oauth**: Authlib is a solid
   general OAuth/OIDC toolkit, but it's not what fastapi-users
   integrates with — using it alongside fastapi-users would mean two
   separate, uncoordinated OAuth code paths. Dropped in favor of
   httpx-oauth, which fastapi-users already wires up for you.

**Picked: Approach 2.** New dependencies: `fastapi-users[sqlalchemy,oauth]`,
`fastapi-users-db-sqlalchemy`, `httpx-oauth`. No standalone `pyjwt`,
`pwdlib`, or `Authlib` — all three are already pulled in transitively by
the stack above, and installing them separately risks drift against the
versions fastapi-users expects.

## Data Model

Reuses the existing `Tenant` table as "organization" — no new table for
that concept; seed/rename its row to `"Tailgate"` instead of adding a
parallel concept.

**New `User` table** (`fastapi_users_db_sqlalchemy.SQLAlchemyBaseUserTable`
subclass, Integer PK via the generic `[int]` base, not the UUID base, to
match the rest of the schema):

- `id: int` (PK)
- `email`, `hashed_password`, `is_active`, `is_superuser`,
  `is_verified` — fastapi-users' own fields. `is_superuser` is NOT
  reused as our `superadmin` role (fastapi-users' flag means
  "bypasses fastapi-users' own permission checks," a different
  concept) — a separate `role` column is the source of truth for our
  RBAC.
- `role: str` — `"admin"` or `"superadmin"` (plain `String`, not a DB
  enum, matching the project's existing preference for plain strings
  over enums — see `Scheduler.target_status`'s comment on why).
- `tenant_id: int | None` — FK to `tenants.id`. **NULL for superadmin**
  (they're global), **required (NOT NULL enforced at the service
  layer, not the DB, since the column must stay nullable for
  superadmin) for admin**.

**New `OAuthAccount` table**
(`fastapi_users_db_sqlalchemy.SQLAlchemyBaseOAuthAccountTable`, Integer
PK, FK to `users.id`) — stores the linked Google account per user.

**Seeder** (new `dealercenter_agent/db/seed.py`, called from app
startup, same no-op-if-already-seeded pattern as
`scripts/seed_dummy_invoices.py`):

- Tenant: **do not rename or reconcile any existing Tenant row** (per
  user decision — the project already has two independent
  first-tenant-wins code paths, `webhooks.py`'s "Default Tenant" and
  `seed_dummy_invoices.py`'s "Dev Dealer"; this seeder does not touch
  either). Only if the `tenants` table is completely empty does the
  seeder create one row named `"Tailgate"`. If any Tenant row already
  exists (any name), that row is left as-is and used as the org the
  seeded superadmin's org-scoped test data (if any) would belong to —
  in practice the superadmin itself has `tenant_id=None` regardless, so
  this only matters for any admin users created later against "the"
  org.
- Ensure a `User` with email `software@aviaralabs.com` exists with
  `role="superadmin"`, `tenant_id=None`. If it doesn't exist, create
  it with a random unusable password hash (login is expected to be via
  Google for this account) — do NOT read a plaintext password from
  anywhere.

## Role & Permission Rules (as specified)

- **superadmin**: global. Can create/update/delete users of role
  `admin` or `superadmin`, in any organization. Can create/update/
  delete organizations.
- **admin**: scoped to exactly one organization (`tenant_id`). Can
  only act on that organization's data and that organization's `admin`
  users. Cannot create, update, or delete any `superadmin` user,
  including their own promotion. Cannot act on another org at all.
- **Invariant**: at least one `superadmin` must always exist. Any
  delete (or role-downgrade) that would drop the superadmin count to
  zero is rejected, superadmin-initiated or not.
- These rules live in a `services/user_service.py` function set (e.g.
  `create_user`, `update_user`, `delete_user`), called from the router
  layer — not fastapi-users dependencies, since fastapi-users has no
  concept of "org-scoped role." The dependencies
  (`require_admin_or_above`, `require_superadmin`) only establish
  "is there a valid current user with at least this role" — the
  org-scoping and last-superadmin checks are explicit code in the
  service layer, with their own unit tests.
- **New-user password**: `POST /users` accepts a plaintext
  `initial_password` field, set by the creating admin/superadmin and
  communicated to the new user out-of-band (Slack/email — outside this
  system). There is no password-reset flow in this phase; a user who
  forgets a temp password needs another admin/superadmin to set a new
  one via `PATCH /users/{id}`. Google-login users don't need this field
  to be memorable — it still exists as fastapi-users requires a
  `hashed_password`, but they're expected to always log in via Google.

## Auth Flow

- `POST /auth/jwt/login` (fastapi-users router) — email/password,
  returns a JWT.
- `POST /auth/register` — disabled/removed from the public router;
  user creation only happens through the `/users` admin endpoints
  below (self-registration isn't part of this org model).
- `GET /auth/google/authorize` / `GET /auth/google/callback`
  (fastapi-users' OAuth router, via `httpx-oauth`'s `GoogleOAuth2`
  client) — Google login, auto-associates to an existing `User` row by
  email if one exists; does not auto-create a new `User` (a Google
  login for an email with no existing `User` row is rejected — org
  membership must be provisioned by an admin/superadmin first).
- Every other route gets `Depends(current_active_user)` (or the
  role-specific dependencies above) **except** these two routes in
  `webhooks.py`, confirmed via direct read of the file, which are left
  exactly as they are today — no dependency added, no router-level
  auth middleware that could reach them:
  - `POST /webhooks/invoices`
  - `GET /organization/connectors/dealercenter/callback/{token}/`
- `schedulers.py`'s routes (`GET /timezones`, `GET/POST /schedulers`,
  `PATCH/DELETE /schedulers/{id}`, `GET /schedulers/{id}/runs`) **are**
  included under auth — they're data-mutating management APIs, not
  webhook/callback surface, and nothing in scope exempts them. (My
  call — the user's spec didn't name this file, but it clearly belongs
  with "everything else.")
- Static/dev asset routes in `app.py` (`/theme.css`, `/loading.js`,
  `/dev/sample-invoice.pdf`, `/aviara-relay-logo.avif`,
  `/aviara-relay-light-logo.avif`, and the HTML page routes themselves
  — `/`, `/app-relay`, `/app-relay/*.html`) stay unauthenticated. (My
  call — a JWT-gated stylesheet or a 401 on the login page's own HTML
  would be self-defeating; the *data* endpoints those pages call are
  what get protected, not the page shells.)
- `WS /ws/{run_id}` — browsers can't attach a custom `Authorization`
  header to a WebSocket upgrade request. Auth here is a JWT passed as
  a query parameter on the upgrade URL (`/ws/{run_id}?token=...`),
  validated once at `websocket.accept()` time the same way
  `current_active_user` validates it for HTTP routes. (My call — this
  socket drives a live, authenticated browser session and currently
  takes unauthenticated `click`/`type`/`mfa_code` commands, so leaving
  it open would undercut the rest of this work.)
- No CORS middleware exists today (confirmed) and none is added — the
  frontend fetch calls are same-origin, so a `Authorization: Bearer
  <token>` header needs no CORS changes.

## Frontend Scope (in scope, per user decision)

A minimal login page and JWT wiring into the existing static dashboard
are **in scope** — the dashboard must keep working, not just the API:

- New static page `login.html` — email/password form, posts to
  `/auth/jwt/login`, stores the returned JWT in `localStorage`, then
  redirects to `/app-relay`.
- A small shared script (new `web/static/auth.js`, loaded by every
  existing dashboard page) wraps `fetch()` to attach
  `Authorization: Bearer <token>` from `localStorage` on every request,
  and redirects to `/login.html` on any `401` response.
- The four existing pages (`index.html`, `invoices.html`,
  `workflow_runs.html`, `schedulers.html`) get `auth.js` added as a
  `<script>` include and their existing `fetch(...)` calls swapped for
  the wrapped version — no other UI changes.
- A plain logout affordance (clear `localStorage`, redirect to
  `/login.html`) added to each page's existing header/nav area.
- Google login on the login page is a simple "Sign in with Google" link
  to `/auth/google/authorize` — the OAuth callback redirects back to
  `/app-relay` with the token delivered the same way fastapi-users'
  default OAuth router supports (redirect with token in a query param,
  picked up once by `auth.js` and moved into `localStorage`).
- JWT secret comes from a new `.env` var (`AUTH_JWT_SECRET`), loaded
  through a new `AuthConfig` in `config.py`, same `BaseSettings`
  pattern as `LLMConfig`/`BrowserConfig`. Google client ID/secret come
  from the `secret.json` the user will share — parsed once at startup
  into `AUTH_GOOGLE_CLIENT_ID` / `AUTH_GOOGLE_CLIENT_SECRET` in `.env`
  (not committed; the `secret.json` file itself is never read at
  runtime, only used once to populate `.env`).

## Router Layer

- `dealercenter_agent/web/auth.py` — mounts fastapi-users' JWT router
  + Google OAuth router. New module, included in `app.py` the same way
  `webhooks_router`/`schedulers_router` are today.
- `dealercenter_agent/web/users.py` — `GET/POST /users`,
  `PATCH/DELETE /users/{id}` — role/org-scoped per the rules above.
- `dealercenter_agent/web/organizations.py` — `GET/POST /organizations`,
  `PATCH/DELETE /organizations/{id}` — superadmin only.
- `app.py`'s existing routes (`/invoices`, `/workflow-runs`, `/run`,
  etc.) get `Depends(current_active_user)` added — left as "any
  authenticated user" for this pass (no per-route role distinction
  requested beyond what's specified above); tightening those further
  is future work if asked for.

## What's Left to the Builder

- Exact Pydantic schema field names for request/response bodies on
  `/users` and `/organizations` (the design fixes the permission rules
  and data model, not the wire format).
- Whether `AuthConfig`'s env prefix is `AUTH_` (matching `LLM_`/
  `BROWSER_` convention) — yes, use `AUTH_`, consistent with the
  existing `env_prefix` pattern; not calling this out as open, just
  flagging the one-line convention to follow.
- Alembic migration file naming/content — standard autogenerate
  against the new tables, following the existing migration history's
  style.
