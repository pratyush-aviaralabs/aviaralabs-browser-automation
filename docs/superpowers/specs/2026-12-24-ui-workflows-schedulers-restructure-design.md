# Workflows/Schedulers/Run Logs Restructure — Design

## Intent and why

The Integrations page has drifted into doing three unrelated jobs for Flowhub:
credential storage, workflow *configuration* (store name, per-report webhook
URL), and workflow *scheduling* (time of day, timezone). A user trying to
answer "what workflows does this org have, and what do they do" or "when do
they run" has to dig through a single Flowhub tile that is already the
longest thing on the page. Meanwhile DealerCenter's own, more mature
"Workflow Runs" and "Schedulers" pages already model *run history* and
*recurrence* well — they're just DealerCenter-only today.

This restructure gives each concern its own page, generalizes the two
DealerCenter-only pages (renamed "Run Logs" and "Schedulers") to also serve
Flowhub, adds a new "Workflows" page for workflow *definitions* (what a
workflow is and what steps it runs), and replaces the three integration
tiles' generic icons with real product logos.

## Goals

- Integrations page shows only credentials (+ Flowhub's existing
  integration-wide connectivity check) for all three integrations.
- A new "Workflows" page lists every workflow an org has (DealerCenter: its
  one fixed pipeline; Flowhub: its configured report workflows) and, on
  selecting one, shows its ordered steps and — for Flowhub — its editable
  config (store name, webhook URL, signing secret).
- "Workflow Runs" is renamed "Run Logs" in the nav and gains a DealerCenter/
  Flowhub switch, showing Flowhub's `IntegrationRun`/`IntegrationRunStep`
  rows (currently unexposed by any API) in the same list+detail shape the
  page already uses for DealerCenter.
- "Schedulers" gains the same switch; Flowhub mode lists each workflow's
  schedule (time of day, timezone, active/paused) with the ability to set
  and pause one, calling Flowhub's existing endpoints (plus one small
  addition for parity — see Task-level plan).
- Gmail, DealerCenter, and Flowhub tiles show their real logos as bundled
  static assets, not lucide icons.

## Non-goals

- Unifying DealerCenter's `Scheduler`/`SchedulerOccurrence`/`SchedulerRun`
  data model with Flowhub's `IntegrationWorkflowSchedule`. They stay two
  backends; only the frontend page is shared.
- Unifying DealerCenter's `Workflow`/`WorkflowStep` with Flowhub's
  `IntegrationWorkflow`. Same reasoning.
- Any change to DealerCenter's actual pipeline execution, its DB schema, or
  what it means for an org to have "one workflow." DealerCenter stays a
  single global `CostAddPipeline` row — this project doesn't make it
  per-org or plural.
- A "run now" action embedded in the new Workflows page. The existing
  "Live Run" page (a deliberately separate, legacy page — see
  `Layout.tsx`'s own comment) stays the one place that triggers an
  interactive run. The Workflows page's Flowhub detail view links out to
  it instead of re-implementing a run trigger.
- A failure-category filter for Flowhub in Run Logs. `IntegrationRun` has
  no `failure_category` column; Flowhub mode gets a plain status filter.
- Multiple occurrences per Flowhub schedule (DealerCenter's scheduler
  supports several `SchedulerOccurrence` rows per scheduler — e.g. fire at
  9am AND 5pm). Flowhub's schedule stays what it already is: one time of
  day per workflow.

## Anti-goals

- A "Workflows" page that silently reads from DealerCenter's `WorkflowStep`
  table as if it drives real execution. It doesn't (confirmed: `runner.py`'s
  `run_pipeline` hardcodes the call chain; `WorkflowStep` rows are seeded
  once and never read back). The page is allowed to *display* those rows
  because they're currently confirmed accurate, but nothing about this
  project should imply they're load-bearing, and a future drift between
  `WORKFLOW_STEP_NAMES`/`run_pipeline`'s real order and the DB rows is a
  pre-existing risk this project doesn't fix.
- Hotlinking brand logos from an external CDN at runtime. Internal admin
  tool, no business reason to add a third-party runtime dependency or
  leak the viewing admin's IP to that CDN on every page load. Logos are
  downloaded once and committed as static assets.
- Breaking any DealerCenter-only codepath while adding Flowhub support to a
  shared page. Every DealerCenter-mode render/request on Run Logs and
  Schedulers must be provably identical before and after this project
  (covered by existing tests continuing to pass unchanged).

## Constraints

- No schema changes to `Scheduler`, `SchedulerOccurrence`, `SchedulerRun`,
  `Workflow`, or `WorkflowStep`.
- New Flowhub-facing endpoints follow the existing pattern in
  `integrations_flowhub.py`: `require_admin_or_above`, tenant-scoped via
  `_require_effective_tenant_id`.
- `IntegrationRunStep.output_json` is an arbitrary JSON dict (tool-specific
  shape) — the Flowhub step-detail "Details" string must be derived
  generically (e.g. `", ".join(f"{k}: {v}" for k, v in output_json.items())`),
  not a bespoke field list like DealerCenter's (whose shape is fixed and
  known).
- Nav route paths stay as they are (`/app-relay/workflow-runs` keeps its
  URL; only its nav label and page heading change to "Run Logs") to avoid
  breaking any bookmarked/linked URL.

## Approaches considered

**Backend unification vs. frontend-only unification for Schedulers/Run
Logs/Workflows.** Already discussed and decided with the user: frontend-only.
One shared page per concern, each with an integration-type switch, each
still calling its own integration's existing (or minimally extended)
backend. Rejected real backend unification because it would touch
DealerCenter's live scheduling/workflow tables for a win that's purely
cosmetic (one page instead of two) — not worth the risk to a system this
session has explicitly been asked to protect from regressions.

**Logo sourcing — bundle vs. hotlink.** Bundle real SVG/PNG assets at build
time, chosen over hotlinking (adds a third-party runtime dependency and a
request-level privacy leak for an internal tool with no such need today).

**Flowhub schedule pause — PATCH `is_active` vs. DELETE.** DealerCenter's
scheduler already models "pause" as `PATCH {is_active: false}`, keeping the
row (and its configured time) around for a quick resume, with `DELETE` as a
separate, more destructive action. Flowhub gets the same `PATCH` addition
for parity; a true `DELETE` isn't requested and isn't added — pausing is
the only control asked for ("configure both time and run it" / nothing
asked about deleting configuration entirely).

## Decided design, by page

### Integrations page (`frontend/src/pages/IntegrationsPage.tsx`)

Remove from the Flowhub tile: the two per-report-type blocks (Rec/Med)
entirely — their store/webhook/signing-secret form and their schedule form.
Keep: the credentials form, and the existing integration-wide webhook +
"Run now" (a login-only connectivity check via `process_integration_run`/
`OutboundWebhook` — not tied to any workflow, analogous to Gmail's "Test
Connection").

Replace each tile's `icon` prop (currently `<Mail/>`, `<Car/>`, `<Wand2/>`
from lucide-react) with an `<img>` pointing at a bundled logo under a new
`frontend/src/assets/logos/` directory (`gmail.svg`, `dealercenter.svg` or
`.png`, `flowhub.svg` or `.png` — whichever format the real downloaded asset
comes in), sized to fit `IntegrationTile`'s existing 2rem icon box.

### New "Workflows" page (`frontend/src/pages/WorkflowsPage.tsx`, route
`/app-relay/workflows`, nav label "Workflows", inserted between "Invoices"
and "Run Logs")

Backend: new router `backend/dealercenter_agent/web/workflows.py`,
mounted in `app.py` like every other router.

`GET /workflows` → tenant-scoped (uses the caller's effective tenant for
Flowhub rows; DealerCenter's row is global and returned for every tenant
unconditionally, matching its actual singleton nature). Returns:

```json
[
  {
    "integration_type": "dealercenter",
    "workflow_key": "costadd_pipeline",
    "display_name": "CostAddPipeline",
    "is_active": true,
    "steps": ["LoginTool", "SearchInvoiceTool", "CostAddTool", "VerifyCostAddTool", "FileUploadTool", "VerifyFileUploadTool"],
    "config": null
  },
  {
    "integration_type": "flowhub",
    "workflow_key": "accounting_rec",
    "display_name": "Accounting (Rec)",
    "is_active": true,
    "steps": ["FlowhubLoginTool", "FlowhubAccountingReportTool", "FlowhubCategorySalesDownloadTool", "WebhookDelivery"],
    "config": {"store_name": "...", "webhook_url": "...", "report_type": "REC"}
  }
]
```

DealerCenter's `steps` come from querying `WorkflowStep` rows (ordered by
`step_order`) for the single `Workflow` row — confirmed accurate against
`runner.py`'s real call order during this design's own research pass (see
Anti-goals). Flowhub's `steps` are a fixed Python constant in the new
router (four tool names, identical for every `IntegrationWorkflow` row) —
there's no DB-backed step list for Flowhub to read.

Frontend: a list (workflow name, integration badge, a "Configured"
badge reflecting `IntegrationWorkflow.is_active`/the DealerCenter row's
own `is_active` — this is record-existence, not schedule state, see
below) with a detail view on selection — steps as a simple ordered list,
and for Flowhub rows, the store name/webhook URL/signing-secret form
(moved verbatim from the old Integrations tile, now `PUT
/integrations/flowhub/workflows/{workflow_key}` called from here instead).
DealerCenter's detail view is read-only (name, version, steps only — it
has no per-org config to edit). A "View in Live Run" link on the Flowhub
detail view points at the existing Live Run page; no run-trigger button is
built here (see Non-goals).

**`is_active` means two different things and neither page should imply
they're the same.** `IntegrationWorkflow.is_active` (shown here as
"Configured") is set once at creation and nothing in this project ever
toggles it — it just means the row exists. The Schedulers page's new
pause toggle (below) flips `IntegrationWorkflowSchedule.is_active`
instead, a separate row on a separate model. The Workflows page's badge
must read `IntegrationWorkflow.is_active`/the workflow's own activeness
only — never the nested `schedule.is_active` — so that pausing a
schedule on the Schedulers page has no effect on (and isn't expected to
affect) the Workflows page's badge. If the two need to visually coexist
anywhere, label them distinctly ("Configured" vs. "Schedule: paused") so
nobody reads them as one state.

### "Run Logs" (renamed from "Workflow Runs")

Nav label and page `<h1>` text change from "Workflow Runs" to "Run Logs".
Route path (`/app-relay/workflow-runs`) and the file
(`WorkflowRunsPage.tsx`) are unchanged (only the label changes, to avoid a
URL-breaking rename).

Add a DealerCenter/Flowhub switch at the top of the page (same visual
pattern the Schedulers page below also adopts). DealerCenter mode is
exactly today's behavior, byte-for-byte — existing tests must keep
passing unmodified.

Flowhub mode calls:
- `GET /integrations/flowhub/runs` (exists) for the run list — reuse as
  the list source; map its fields (`id, status, started_at, finished_at,
  failure_reason, webhook_delivered`) onto the same list columns
  DealerCenter uses (Invoice # column becomes "Run #"; Workflow column
  shows the run's `integration_workflow_id`'s `workflow_key`/
  `display_name`, which the endpoint needs to start including — a small,
  additive extension to the existing endpoint's response, not a new one).
  `POST /integrations/flowhub/run`'s connectivity-check runs (kept per
  Non-goals) have `integration_workflow_id = None` and are already mixed
  into this same table today — they stay visible here (not filtered out:
  they're real events an admin triggered and the old Integrations page
  never showed a run log for them at all, so this is a net improvement,
  not a regression) with the Workflow column showing a fixed label like
  "Connectivity Check" instead of blank/broken when `integration_workflow_id`
  is null.
- A new `GET /integrations/flowhub/runs/{run_id}` for step detail — doesn't
  exist today. Returns the run's own fields plus an ordered list of
  `IntegrationRunStep` rows (`step_order, tool_name, status, output_json,
  duration_ms, started_at, finished_at`). The frontend's step-detail panel
  reuses the existing columns (Step, Tool, Status, Duration, Started,
  Details), with "Details" derived generically from `output_json` (see
  Constraints) instead of DealerCenter's bespoke derivation.

### "Schedulers"

Add the same DealerCenter/Flowhub switch. DealerCenter mode: unchanged,
same endpoints, same UI.

Flowhub mode: list of configured workflows (`GET
/integrations/flowhub/workflows`, already returns each workflow's nested
`schedule` — built in the prior session's work) with a simple form per
workflow (time of day, timezone) calling the existing `PUT
/integrations/flowhub/workflows/{workflow_key}/schedule`, plus a pause
toggle calling a new `PATCH /integrations/flowhub/workflows/{workflow_key}/
schedule` body `{"is_active": bool}` (the one backend addition this page
needs for parity with DealerCenter's own pause control — see Approaches).
No occurrence list, no day-of-week/day-of-month UI (Non-goals) — just time
+ timezone + active toggle per workflow, matching what the schedule
actually models today.

## What's left to the builder

- Exact logo assets: which real files to download for Gmail/DealerCenter/
  Flowhub, what format each comes in, and the exact pixel dimensions to
  export/resize to for a crisp fit in the existing 2rem icon box. Use an
  official or well-established source for each brand's logo; if a clean
  SVG isn't available for one, a high-resolution PNG is an acceptable
  fallback — this is a one-time asset acquisition step, not something
  this doc need pin down in advance.
- Exact layout/component choice for the DealerCenter/Flowhub switch on
  Run Logs and Schedulers (tabs vs. a select — whichever matches this
  codebase's existing patterns for a binary mode switch, if one exists;
  otherwise the builder's call, consistent across both pages).
- Whether the new `workflows.py` router's DealerCenter branch needs its
  own `_require_effective_tenant_id` call at all, given the row is
  returned identically for every tenant — likely still call it for
  consistent 400-on-no-org-selected behavior with the rest of this page,
  but this is a judgment call for whoever writes the task-level plan.
