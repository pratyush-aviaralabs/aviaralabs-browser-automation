# Flowhub / Generic Integrations Design

## Intent and why

DealerCenterAgent currently automates one thing (DealerCenter invoice
processing) for one implicit organization. The business now wants a second,
unrelated browser-automation product — "Flowhub" — that logs into
`app.flowhub.com` with an organization's own credentials, navigates to a
fixed page, and reports the result to that organization's own outbound
webhook. Several organizations will each connect their own Flowhub account,
so the data this creates (credentials, run history, webhook config) must be
isolated per organization even though it lives in shared tables.

Flowhub is also explicitly the first of more than one future integration of
this shape. The org/credential/run/webhook abstraction built here is meant
to be reused directly by the next browser-automation integration, not
rebuilt. This design treats "generic integration platform, Flowhub is the
first integration" as the actual deliverable, per the existing per-org
container infrastructure (`docs/superpowers/specs/2026-12-22-browser-automation-containerization-design.md`),
which was already built anticipating this.

## Goals

- An organization (`Tenant`) can store its own Flowhub login email/password,
  isolated from every other organization's.
- A Flowhub run: launches a browser, logs into `app.flowhub.com` with that
  org's stored credentials, navigates to Analytics → Default Reports, and
  records success/failure. No data extraction from that page yet.
- On run completion, POST a JSON result to that organization's configured
  outbound webhook URL. If the org configured a signing secret, sign the
  payload (HMAC-SHA256); if not, send unsigned — never block delivery on
  security being configured.
- The credential/run/webhook schema is integration-type-generic: adding a
  second, unrelated integration later means a new `Tool` implementation and
  new rows, not new tables or a migration.
- Runs are triggered on demand (an authenticated API call), one run per
  request.
- Everything reuses the existing per-org Docker container pattern for
  browser isolation.

## Non-goals

- No data extraction, scraping, or action beyond landing on the Analytics
  page for either of the two initial Flowhub workflows.
- No recurring/scheduled Flowhub runs in this pass (the existing
  `Scheduler` tables are generic enough to extend later; not wired up now).
- No retry/backoff on webhook delivery in this pass (fire-once, logged).
- No retrofit of `Invoice`/`Scheduler`'s existing, unrelated tenant-filtering
  gaps (noted as a pre-existing issue, out of scope for this design).
- No UI beyond what's needed to configure Flowhub credentials and the
  outbound webhook per org (an Integrations-page-style form, not a new app).
- No KMS/secrets-manager integration — encryption key comes from env, same
  trust level as every other secret this app already holds in `.env`.

## Anti-goals

- Do not let one organization's Flowhub session or credentials become
  reachable by another organization's run, even under concurrent load.
- Do not store any new secret (credential, webhook signing key) in
  plaintext at rest.
- Do not couple the new generic tables to `Invoice`-specific concepts
  (`invoice_id`, `failure_category` semantics, DealerCenter callback shape).

## Constraints

- Postgres (Supabase-hosted in prod) via SQLAlchemy sync sessions + Alembic,
  matching the existing `models.py` conventions.
- Browser automation via the existing `Tool`/`BrowserDriver`/`ToolResult`/
  `StepFailure` contract (`backend/dealercenter_agent/tools/base.py`,
  `automation/base.py`) — new Flowhub tools implement against it unchanged.
- RQ + Redis, reusing the existing connection; Flowhub gets its own queue
  name, not `workflow_run`.
- One Docker container per organization for Flowhub runs, following
  `backend/docker-compose.yml`'s existing per-org service pattern
  (`network_mode: host`, `init: true`, `ipc: host`, bind-mounted
  per-org volume).
- `session_lock.py`'s `LOCK_KEY` must be scoped (env-var-driven, defaulting
  to today's literal value) before two orgs' containers can run concurrently
  without needlessly serializing against each other.
- httpx for outbound HTTP (already a dependency), matching
  `ingestion/callback.py`'s existing outbound-POST style.
- fastapi-users JWT auth and the existing `require_admin_or_above`/
  `require_superadmin` dependency pattern for any new endpoints.

## Approaches considered

**Schema genericity — chosen: generic from day one.** Considered building
Flowhub-specific tables (`FlowhubCredential`, `FlowhubRun`) and generalizing
only once a second integration appears. Rejected: the user explicitly wants
this reused by future integrations, and the generic shape costs nothing extra
to build correctly now versus a schema migration later once real data and
code depend on the Flowhub-specific names.

**Fitting into existing `WorkflowRun`/`ToolRun` vs. new tables — chosen: new,
parallel tables.** `WorkflowRun.invoice_id` is a required FK and
`process_workflow_run`'s logic (`workflow/jobs.py`) assumes a real invoice
throughout (status writes, DealerCenter callback). Making `invoice_id`
nullable and threading a discriminator through every existing call site is
far more invasive than a new table set that happens to look similar.

**Webhook delivery robustness — chosen: fire-once, no retry.** Considered
retry-with-backoff and a persisted per-attempt delivery log. Rejected for
this pass: the existing outbound-HTTP precedent in this codebase
(`notify_dealercenter_result`) is already fire-once with no retry, and the
run record already captures success/failure either way — retries can be
layered on later without a schema change, so building them now is scope the
spec didn't ask for.

**Credential storage — chosen: app-level symmetric encryption (Fernet),
key from env.** Considered plaintext (matches `DealerCenterCredentials`'
existing, documented-as-acceptable-for-now precedent) and a KMS-backed
scheme. Plaintext rejected: Flowhub stores real third-party passwords for
multiple external organizations, a materially different risk profile than a
single internal shared account. Full KMS rejected as disproportionate to
this app's current infra (no KMS integration exists anywhere in this stack
today); an env-sourced Fernet key is a proportionate step up from plaintext
without adding new infrastructure dependencies.

## Access model

Flowhub connections are configured self-serve by each org's own admin, not
centrally by a superadmin. Concretely: `POST/GET /integrations/flowhub/*`
use `require_admin_or_above` and always scope to `current_user.tenant_id`
— an admin manages only their own org's Flowhub connection, with no
org-picker. This is a real change to the current Integrations page, whose
other sections are gated behind `RequireSuperadmin`
(`IntegrationsPage.test.tsx`'s "Superadmin access required" fallback) —
the Flowhub tile's own section must render for plain admins even though
the rest of the page stays superadmin-only, so the page-level gate needs
to loosen for this one section (or the Flowhub tile becomes reachable
through a route that only requires `require_admin_or_above`). Builder's
call on the exact mechanics; the requirement is that a non-superadmin
tenant admin can reach and use the Flowhub tile for their own org.

Flowhub login requires no MFA, confirmed against the real target app — no
per-org MFA-code source is needed in `IntegrationCredential`, and
`FlowhubLoginTool` stays a plain username/password flow (`tools/login_tool.py`'s
Auth0/SMS-switch MFA logic has no Flowhub analog to build).

## Data model

New tables (SQLAlchemy models, `backend/dealercenter_agent/db/models.py`):

- **`Integration`** — one row per org per integration type.
  `id`, `tenant_id` (FK, not null), `integration_type` (string, e.g.
  `"flowhub"`), `display_name`, `status` (`"connected"` / `"disconnected"`),
  `created_at`, `updated_at`. Unique on `(tenant_id, integration_type)`.
- **`IntegrationCredential`** — one row per `Integration`.
  `id`, `integration_id` (FK, not null, unique), `username` (string),
  `encrypted_password` (text — Fernet ciphertext, never the raw value),
  `updated_at`, `updated_by_user_id` (FK to `User`, nullable).
- **`OutboundWebhook`** — one row per `Integration` (an org's webhook
  target for that integration's run results). `id`, `integration_id` (FK,
  not null, unique), `url`, `encrypted_signing_secret` (text, nullable —
  Fernet ciphertext; null means send unsigned), `is_active`, `created_at`,
  `updated_at`.
- **`IntegrationRun`** — one row per run. `id`, `integration_id` (FK, not
  null), `status` (`"running"` / `"success"` / `"failed"`), `started_at`,
  `finished_at`, `failure_reason` (text, nullable), `webhook_delivered`
  (bool), `webhook_response_status` (int, nullable).
- **`IntegrationRunStep`** — one row per tool call within a run, mirroring
  `ToolRun`'s shape but generic. `id`, `integration_run_id` (FK, not null),
  `step_order`, `tool_name`, `status`, `output_json`, `duration_ms`,
  `started_at`, `finished_at`.

All four new tables key off `Integration.tenant_id` transitively — every
query for a run, credential, or webhook config filters through
`Integration.tenant_id == <acting org>`, which is the actual multi-tenancy
enforcement this design adds (the existing `Invoice`/`Scheduler` gap is not
retrofitted, see Non-goals).

**Builder's call — this does not use per-org Postgres schemas.** The
containerization design's `DATABASE_SCHEMA`/per-org-schema story
(§"A second organization on the same target app") solves a different
problem: isolating a *second DealerCenter-automating org* whose domain
tables mostly lack `tenant_id` at all. Flowhub's new tables are
`tenant_id`-filtered from the start, so every org's Flowhub container
connects to the **same** database/schema and the **same** tables — the
per-org Docker container exists for browser/process isolation only
(so one org's Playwright session can never touch another's), not for data
isolation. Do not point Flowhub containers at per-org schemas; that would
fight the `tenant_id` filtering instead of complementing it.

## Encryption

A module-level `Fernet` instance built from a new required env var
(`INTEGRATION_CREDENTIAL_KEY`, generated once via
`Fernet.generate_key()` and stored like every other secret in `.env`).
Encrypt on write, decrypt only at the point of use (handing the password to
the `BrowserDriver`); never log or return the decrypted value through any
API response.

## Outbound webhook delivery

A small module (parallel to `ingestion/callback.py`, not a modification of
it) that, given an `IntegrationRun` and its `Integration`'s `OutboundWebhook`
row:

1. Builds a JSON payload: `{integration_type, run_id, status, started_at,
   finished_at, failure_reason}`.
2. If `encrypted_signing_secret` is set, decrypts it and computes
   `HMAC-SHA256(secret, json_body)`, sent as an `X-Flowhub-Signature` header
   (header name generic, not integration-specific, since this module is
   shared).
3. POSTs with `httpx`, a short timeout (matching the existing 5s
   convention), and records `webhook_delivered` / `webhook_response_status`
   on the `IntegrationRun` row regardless of outcome. A failed POST does not
   raise — it's logged and the run's own status stands on its own.

## Flowhub tool implementation

A new `FlowhubLoginTool` (same `Tool` base class, `tools/flowhub_login_tool.py`),
parameterized by `username`/`password` (decrypted at call time, never
persisted in memory longer than the call), implementing: navigate to
`app.flowhub.com`, fill login form, submit, wait for the Analytics page to
load, confirm via a stable selector that Default Reports rendered. Raises
`StepFailure` on anything it can't self-resolve, exactly like
`LoginTool` does today. This is the only integration-specific code in the
whole design — everything else (tables, encryption, webhook delivery,
container plumbing) is generic and shared by any future integration.

## Execution path

1. `POST /integrations/flowhub/run` (new endpoint, `require_admin_or_above`,
   scoped to the caller's own `tenant_id`) creates an `IntegrationRun` row
   and enqueues a job onto a queue named deterministically from the org —
   `f"flowhub_run_{tenant_id}"` — derived at enqueue time from
   `Integration.tenant_id`, not stored anywhere new. The API process (one
   shared process for all orgs) only needs this naming rule to route a run
   to the right org's container; it never needs a lookup table.
2. A new worker entrypoint script (`scripts/run_integration_worker.py`,
   parallel to `run_workflow_worker.py`) processes the job: loads the
   `Integration`/`IntegrationCredential`, runs `FlowhubLoginTool` via the
   existing `PlaywrightDriver`, writes `IntegrationRunStep` rows, sets the
   `IntegrationRun`'s final status, then calls the webhook-delivery module.
   It's started with its org's `tenant_id` as a required env var and only
   ever drains `flowhub_run_{that tenant_id}`.
3. This worker runs inside its own per-org Docker Compose service, copied
   from the existing pattern — one new service block per org, its own
   `.env` (own `tenant_id`, own `SESSION_LOCK_KEY`), pointed at the same
   shared database as every other container (see Data model — no per-org
   schema). **Builder's call:** onboarding a new org today is already a
   manual step in the containerization design (hand-add a Compose service
   block + redeploy) — this design doesn't change that. A templated/
   self-service provisioning flow is a reasonable future improvement but
   isn't required to ship the first org or two.
4. `session_lock.py`'s `LOCK_KEY` becomes `os.environ.get("SESSION_LOCK_KEY",
   "dealercenter_agent:active_dealercenter_session")` — unchanged default
   for DealerCenter's existing container, a distinct value per Flowhub org
   container.

**Builder's call — session persistence reuses `AuthSession`, not a
bind-mounted file.** `AuthSession(tenant_id, storage_state_json)` already
exists, is already `tenant_id`-scoped, and survives container
rebuild/volume loss (unlike a bind-mounted `.auth_state.json`, which is
only as durable as its host volume). `FlowhubLoginTool`'s run loads/saves
Playwright storage state through `AuthSession` filtered by the run's
`tenant_id`, the same mechanism DealerCenter's own session persistence
already uses — no new persistence pattern needed.

## What's left to the builder

- Exact Alembic migration structure and column types/nullability edge
  cases beyond what's specified above.
- Exact request/response schemas for the new `/integrations/flowhub/*`
  endpoints (connect credentials, configure webhook, trigger run, view run
  history) — follow the existing `/integrations/dealercenter-credentials/*`
  endpoints' shape and auth pattern.
- Exact Flowhub login page selectors (not available without a live account
  to inspect against) — the builder confirms these against a real Flowhub
  test account before finalizing `FlowhubLoginTool`.
- Frontend: a Flowhub tile on the existing Integrations page (replacing the
  current disabled "Coming soon" placeholder) with username/password fields
  and a webhook URL + optional secret field — follow the existing
  `IntegrationTile` pattern in `IntegrationsPage.tsx`.
- Whether `IntegrationRunStep.output_json` needs size limits/truncation —
  builder's call, follow `ToolRun.output_json`'s existing precedent if any
  limit exists there.
