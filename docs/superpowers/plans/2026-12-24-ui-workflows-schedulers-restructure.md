# Workflows/Schedulers/Run Logs Restructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split the Integrations page's Flowhub tile into three focused surfaces (credentials-only Integrations, a new workflow-definition page, and Flowhub-aware Run Logs/Schedulers pages), and replace integration tile icons with real logos.

**Architecture:** Frontend-only unification — one shared Workflows page, one shared Run Logs page, one shared Schedulers page, each gaining a DealerCenter/Flowhub mode switch that points at that integration's own (mostly already-existing) backend endpoints. No DealerCenter schema changes; three small additive Flowhub endpoints (a combined workflow-definitions list, a run-step detail read, and a schedule pause toggle).

**Tech Stack:** FastAPI + SQLAlchemy (backend), React + TypeScript + Vitest (frontend), existing `DataTable`/`Card`/`Button`/`Badge` UI components.

**Spec:** `docs/superpowers/specs/2026-12-24-ui-workflows-schedulers-restructure-design.md`

## Global Constraints

- No schema changes to `Scheduler`, `SchedulerOccurrence`, `SchedulerRun`, `Workflow`, or `WorkflowStep`.
- Every new/modified Flowhub-facing endpoint uses `require_admin_or_above` and `_require_effective_tenant_id` (from `integrations_flowhub.py`), matching every existing endpoint in that file.
- DealerCenter-mode behavior on Run Logs and Schedulers must be provably unchanged — every existing test for `WorkflowRunsPage.tsx`/`SchedulersPage.tsx`/`schedulers.py` passes unmodified.
- Nav route paths are unchanged (`/app-relay/workflow-runs` keeps its URL); only the nav label and page heading change from "Workflow Runs" to "Run Logs".
- `IntegrationRunStep.output_json` is an arbitrary per-tool dict — its "Details" rendering must be derived generically (`", ".join(f"{k}: {v}" ...)`), not a DealerCenter-style bespoke field list.
- Logos are bundled static assets under `frontend/src/assets/logos/`, never hotlinked.

## Review Focus

- A Flowhub run created by the integration-wide connectivity check (`POST /integrations/flowhub/run`) has `integration_workflow_id = None` — Run Logs' Flowhub mode must show it with a fixed "Connectivity Check" label instead of a blank/broken Workflow cell. (Task 6)
- A Flowhub workflow with no schedule configured yet (`schedule: null` from `GET /integrations/flowhub/workflows`) — Schedulers' Flowhub mode must render an "Unscheduled" empty state for that row, not throw on a null nested object. (Task 7)
- An `IntegrationRun` from Live Run (interactive mode) has zero `IntegrationRunStep` rows (Live Run never persists them — confirmed in `live_runner.py`) — the new run-detail endpoint and the Run Logs detail panel must handle an empty `steps: []` list cleanly (empty table, no crash), not assume at least one row exists. (Task 2, Task 6)
- Calling `GET /workflows` with no organization selected (superadmin, no "acting as" org) must 400 the same way every other tenant-scoped Flowhub endpoint does, even though the DealerCenter half of the response is global/not actually tenant-scoped data. (Task 1)
- Pausing a Flowhub schedule (`PATCH .../schedule {is_active: false}`) must only ever change `IntegrationWorkflowSchedule.is_active`, never `IntegrationWorkflow.is_active` — the Workflows page's "Configured" badge must stay unchanged by a schedule pause. (Task 3, Task 4)

---

### Task 1: Backend — `GET /workflows` combined workflow-definitions endpoint

**Files:**
- Create: `backend/dealercenter_agent/web/workflows.py`
- Modify: `backend/dealercenter_agent/web/app.py` (mount the new router)
- Test: `backend/tests/web/test_workflows_router.py`

**Interfaces:**
- Consumes: `Workflow`, `WorkflowStep`, `IntegrationWorkflow`, `IntegrationWorkflowSchedule`, `Integration` (`backend/dealercenter_agent/db/models.py`); `require_admin_or_above` (`..auth.backend`); `_require_effective_tenant_id`-equivalent tenant resolution (`..auth.tenancy.effective_tenant_id`, same pattern `integrations_flowhub.py` uses).
- Produces: `GET /workflows` → `list[dict]`, each dict shaped
  `{"integration_type": "dealercenter"|"flowhub", "workflow_key": str, "display_name": str, "is_active": bool, "steps": list[str], "config": dict|None}`.
  `config` for a `dealercenter` entry is always `None`; for a `flowhub` entry it's `{"store_name": str, "webhook_url": str, "report_type": str}`.
  Later tasks (4) call this endpoint; none of its shape is renegotiated there.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/web/test_workflows_router.py
def test_returns_dealercenter_singleton_with_its_real_step_order(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    response = client.get("/workflows")
    assert response.status_code == 200
    dc = next(w for w in response.json() if w["integration_type"] == "dealercenter")
    assert dc["workflow_key"] == "costadd_pipeline"
    assert dc["steps"] == ["LoginTool", "SearchInvoiceTool", "CostAddTool", "VerifyCostAddTool", "FileUploadTool", "VerifyFileUploadTool"]
    assert dc["config"] is None

def test_returns_configured_flowhub_workflows_with_fixed_step_chain(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_rec", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    response = client.get("/workflows")
    rec = next(w for w in response.json() if w["workflow_key"] == "accounting_rec")
    assert rec["integration_type"] == "flowhub"
    assert rec["steps"] == ["FlowhubLoginTool", "FlowhubAccountingReportTool", "FlowhubCategorySalesDownloadTool", "WebhookDelivery"]
    assert rec["config"] == {"store_name": "X", "webhook_url": "https://hook.example.com/a", "report_type": "REC"}

def test_unconfigured_flowhub_workflows_are_simply_absent(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    response = client.get("/workflows")
    assert not any(w["integration_type"] == "flowhub" for w in response.json())

def test_requires_an_organization_selected(app, client, db_session):
    admin = _make_admin(db_session, tenant_id=None, is_superadmin=True)
    _acting_as(app, admin)
    response = client.get("/workflows")
    assert response.status_code == 400
```

(Follow `backend/tests/web/test_integrations_flowhub_router.py`'s existing `app`/`client`/`db_session` fixtures and `_make_tenant`/`_make_admin`/`_acting_as` helpers — copy that file's fixture block, or import/share it if this repo already has a shared conftest for these.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/pytest tests/web/test_workflows_router.py -v`
Expected: FAIL — `/workflows` doesn't exist (404s or import error).

- [ ] **Step 3: Implement `backend/dealercenter_agent/web/workflows.py`**

A `router = APIRouter()` with one `GET /workflows` route. Reuse
`_get_or_create_workflow`-equivalent logic by directly querying
`Workflow`/`WorkflowStep` (don't import from `workflow/jobs.py` to avoid a
web→job-worker dependency; query `Workflow` filtered by
`name == "CostAddPipeline"`, creating it via the same
get-or-create shape if absent, then its ordered `WorkflowStep.tool_name`
values). For Flowhub, query `IntegrationWorkflow` rows for the caller's
tenant's Flowhub `Integration`, with a module-level constant
`FLOWHUB_WORKFLOW_STEPS = ["FlowhubLoginTool", "FlowhubAccountingReportTool", "FlowhubCategorySalesDownloadTool", "WebhookDelivery"]`
attached to every row. Call the tenant resolution the same way
`integrations_flowhub.py`'s `_require_effective_tenant_id` does (import
it, or inline the same two-line pattern — builder's call, prefer reuse if
the function is easily importable without a circular import).

- [ ] **Step 4: Mount the router in `app.py`**

```python
from .workflows import router as workflows_router
...
app.include_router(workflows_router)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `venv/bin/pytest tests/web/test_workflows_router.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/web/workflows.py backend/dealercenter_agent/web/app.py backend/tests/web/test_workflows_router.py
git commit -m "add GET /workflows combined workflow-definitions endpoint"
```

---

### Task 2: Backend — Flowhub run-step detail + run-list workflow identity

**Files:**
- Modify: `backend/dealercenter_agent/web/integrations_flowhub.py`
- Test: `backend/tests/web/test_integrations_flowhub_router.py`

**Interfaces:**
- Consumes: `IntegrationRun`, `IntegrationRunStep`, `IntegrationWorkflow` (`db/models.py`).
- Produces: `GET /integrations/flowhub/runs` gains two new fields per item:
  `"workflow_key": str|None`, `"display_name": str|None` (both `None` when
  `integration_workflow_id` is null — the connectivity-check case).
  New `GET /integrations/flowhub/runs/{run_id}` → `404` if the run doesn't
  belong to the caller's tenant's Flowhub integration, else
  `{"id": int, "workflow_key": str|None, "display_name": str|None, "status": str, "steps": [{"step_order": int, "tool_name": str, "status": str, "output_json": dict, "duration_ms": int|None, "started_at": str, "finished_at": str|None}]}`
  ordered by `step_order`. Task 6's frontend calls both of these verbatim.

- [ ] **Step 1: Write the failing tests**

```python
def test_list_runs_includes_workflow_identity_or_none_for_connectivity_checks(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_rec", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    integration = db_session.scalars(select(Integration).where(Integration.tenant_id == tenant.id, Integration.integration_type == "flowhub")).first()
    workflow = db_session.scalars(select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id)).first()
    db_session.add(IntegrationRun(integration_id=integration.id, status="success", integration_workflow_id=workflow.id))
    db_session.add(IntegrationRun(integration_id=integration.id, status="success", integration_workflow_id=None))
    db_session.commit()

    items = client.get("/integrations/flowhub/runs").json()
    workflow_run = next(i for i in items if i["workflow_key"] == "accounting_rec")
    assert workflow_run["display_name"] == "Accounting (Rec)"
    connectivity_run = next(i for i in items if i["workflow_key"] is None)
    assert connectivity_run["display_name"] is None

def test_run_detail_returns_ordered_steps(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    run = IntegrationRun(integration_id=integration.id, status="success")
    db_session.add(run)
    db_session.flush()
    db_session.add(IntegrationRunStep(integration_run_id=run.id, step_order=1, tool_name="FlowhubLoginTool", status="success", output_json={}, duration_ms=100))
    db_session.add(IntegrationRunStep(integration_run_id=run.id, step_order=2, tool_name="FlowhubAccountingReportTool", status="success", output_json={"CASH": 1.0}, duration_ms=200))
    db_session.commit()

    detail = client.get(f"/integrations/flowhub/runs/{run.id}").json()
    assert [s["tool_name"] for s in detail["steps"]] == ["FlowhubLoginTool", "FlowhubAccountingReportTool"]
    assert detail["steps"][1]["output_json"] == {"CASH": 1.0}

def test_run_detail_handles_a_run_with_no_persisted_steps(app, client, db_session):
    # A Live-Run-originated IntegrationRun with zero IntegrationRunStep rows —
    # must return steps: [] without error, not 500.
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    run = IntegrationRun(integration_id=integration.id, status="success")
    db_session.add(run)
    db_session.commit()

    detail = client.get(f"/integrations/flowhub/runs/{run.id}").json()
    assert detail["steps"] == []

def test_run_detail_404s_for_a_run_belonging_to_another_tenant(app, client, db_session):
    other_tenant = _make_tenant(db_session, name="Other")
    other_integration = Integration(tenant_id=other_tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(other_integration)
    db_session.flush()
    other_run = IntegrationRun(integration_id=other_integration.id, status="success")
    db_session.add(other_run)
    db_session.commit()

    admin = _make_admin(db_session, tenant_id=_make_tenant(db_session).id)
    _acting_as(app, admin)
    response = client.get(f"/integrations/flowhub/runs/{other_run.id}")
    assert response.status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/pytest tests/web/test_integrations_flowhub_router.py -v -k "run_detail or workflow_identity"`
Expected: FAIL — detail endpoint 404s (doesn't exist), list endpoint missing the two new keys.

- [ ] **Step 3: Implement**

In `flowhub_list_runs`, join each `IntegrationRun.integration_workflow_id`
to its `IntegrationWorkflow` (a single batched query or a dict lookup by
id — builder's call, this endpoint's row counts are small) and add
`workflow_key`/`display_name` (both `None` when `integration_workflow_id`
is `None`). Add `flowhub_get_run(run_id: int, actor: User = Depends(require_admin_or_above))`
at `GET /integrations/flowhub/runs/{run_id}`: resolve tenant, look up the
run via its `Integration` to confirm it belongs to the caller's tenant
(404 if not, mirroring other per-resource lookups in this file), query its
`IntegrationRunStep` rows ordered by `step_order`, and shape the response
as specified in Interfaces.

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/pytest tests/web/test_integrations_flowhub_router.py -v`
Expected: PASS (full file, to also confirm no regression in existing tests)

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/web/integrations_flowhub.py backend/tests/web/test_integrations_flowhub_router.py
git commit -m "add Flowhub run-step detail endpoint and workflow identity on the run list"
```

---

### Task 3: Backend — Flowhub schedule pause toggle

**Files:**
- Modify: `backend/dealercenter_agent/web/integrations_flowhub.py`
- Test: `backend/tests/web/test_integrations_flowhub_router.py`

**Interfaces:**
- Consumes: `IntegrationWorkflowSchedule` (`db/models.py`).
- Produces: `PATCH /integrations/flowhub/workflows/{workflow_key}/schedule`
  body `{"is_active": bool}` → `404` if no schedule exists yet for that
  workflow, else `{"is_active": bool}`. Task 7's frontend calls this
  verbatim. Never writes `IntegrationWorkflow.is_active` (Review Focus).

- [ ] **Step 1: Write the failing tests**

```python
def test_schedule_pause_toggles_only_the_schedule_not_the_workflow(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_med", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    client.put("/integrations/flowhub/workflows/accounting_med/schedule", json={"frequency_unit": "DAY", "time_of_day": "06:00", "timezone": "UTC"})

    response = client.patch("/integrations/flowhub/workflows/accounting_med/schedule", json={"is_active": False})
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    listed = client.get("/integrations/flowhub/workflows").json()
    med = next(w for w in listed if w["workflow_key"] == "accounting_med")
    assert med["schedule"]["is_active"] is False
    assert med["is_active"] is True  # untouched

def test_schedule_pause_404s_when_no_schedule_exists_yet(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_med", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    response = client.patch("/integrations/flowhub/workflows/accounting_med/schedule", json={"is_active": False})
    assert response.status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/pytest tests/web/test_integrations_flowhub_router.py -v -k schedule_pause`
Expected: FAIL — no `PATCH` route registered (405/404).

- [ ] **Step 3: Implement `PATCH /integrations/flowhub/workflows/{workflow_key}/schedule`**

Mirrors `flowhub_upsert_workflow_schedule`'s tenant/workflow resolution;
looks up the existing `IntegrationWorkflowSchedule` row (404 if absent),
sets only `schedule.is_active = body.is_active`, commits, returns
`{"is_active": schedule.is_active}`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/pytest tests/web/test_integrations_flowhub_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/web/integrations_flowhub.py backend/tests/web/test_integrations_flowhub_router.py
git commit -m "add Flowhub schedule pause/resume endpoint"
```

---

### Task 4: Frontend — New Workflows page

**Files:**
- Create: `frontend/src/pages/WorkflowsPage.tsx`
- Test: `frontend/src/pages/WorkflowsPage.test.tsx`
- Modify: `frontend/src/App.tsx` (new route), `frontend/src/components/Layout.tsx` (new nav entry)

**Interfaces:**
- Consumes: `GET /workflows` (Task 1); `PUT /integrations/flowhub/workflows/{workflow_key}` (existing, body `{store_name, webhook_url, signing_secret?}`).
- Produces: route `/app-relay/workflows`, nav label "Workflows" inserted into `NAV_LINKS` between "Invoices" and "Workflow Runs". No other task consumes this page's own exports.

- [ ] **Step 1: Write the failing tests**

```tsx
// frontend/src/pages/WorkflowsPage.test.tsx
it('lists both integrations\' workflows with their steps', async () => {
  // mock GET /workflows -> [dealercenter entry, flowhub accounting_rec entry]
  // render, click the dealercenter row, assert its 6 steps render in order
  // click the flowhub row, assert its 4 steps render and the store/webhook form is pre-filled
});

it('saving the flowhub config form PUTs the workflow and shows Saved', async () => {
  // mock the PUT, fill store name + webhook url, click Save, assert PUT body and a "Saved." message
});

it('the dealercenter detail view has no editable config form', async () => {
  // select the dealercenter row, assert no store/webhook inputs render
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/pages/WorkflowsPage.test.tsx`
Expected: FAIL — module doesn't exist.

- [ ] **Step 3: Implement `WorkflowsPage.tsx`**

List+detail shape like `WorkflowRunsPage.tsx`'s own list+inline-detail
pattern (a `DataTable` of workflows, row click opens a `Card` below with
the selected workflow's steps as a plain ordered list and, for a `flowhub`
row, the store/webhook/signing-secret form moved verbatim from
`IntegrationsPage.tsx`'s old Rec/Med blocks — same fields, same `PUT`
call, same "Saved." confirmation pattern). A "Configured" `Badge` reflects
`workflow.is_active` only (Review Focus — never a nested schedule field,
since this endpoint's response has no schedule field at all by design).

- [ ] **Step 4: Wire the route and nav entry**

`App.tsx`: new `<Route path="/app-relay/workflows" element={<RequireAuth><Layout><WorkflowsPage /></Layout></RequireAuth>} />`, placed after the `/invoices` route and before `/workflow-runs`, plus a matching `/app-relay/workflows.html` → `Navigate` alias.
`Layout.tsx`: insert `{ to: '/app-relay/workflows', label: 'Workflows', icon: Workflow }` (import `Workflow` from `lucide-react`, or any icon not already used — builder's call) into `NAV_LINKS` between the Invoices and Workflow Runs entries.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/pages/WorkflowsPage.test.tsx`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/WorkflowsPage.tsx frontend/src/pages/WorkflowsPage.test.tsx frontend/src/App.tsx frontend/src/components/Layout.tsx
git commit -m "add Workflows page listing workflow definitions and their steps"
```

---

### Task 5: Frontend — Integrations page cleanup

**Files:**
- Modify: `frontend/src/pages/IntegrationsPage.tsx`, `frontend/src/pages/IntegrationsPage.test.tsx`

**Interfaces:**
- Consumes: nothing new.
- Produces: nothing later tasks consume (this task only removes code and updates its own tests).

- [ ] **Step 1: Update the existing test that exercises the Rec workflow/schedule form**

The test `'lets an admin configure the accounting_rec workflow webhook and
schedule'` (and the new `'shows an already-configured schedule on load...'`
test added in the prior session) assert behavior being deleted. Rewrite/
remove them to match the trimmed page — this is the "write the failing
test" step in spirit: after Step 2 below deletes the code, these old
assertions must already be gone or rewritten, so edit them now to assert
the Rec/Med workflow form and schedule form no longer render (e.g.
`expect(screen.queryByLabelText('Rec Time of Day')).not.toBeInTheDocument()`),
and that the credentials + connectivity-check controls still do.

- [ ] **Step 2: Run the updated test to verify it fails against today's code**

Run: `npx vitest run src/pages/IntegrationsPage.test.tsx`
Expected: FAIL — the Rec/Med blocks still render today.

- [ ] **Step 3: Remove the Rec/Med workflow+schedule blocks from `IntegrationsPage.tsx`**

Delete: the `recStoreName`/`recWebhookUrl`/`recSigningSecret`/
`recTimeOfDay`/`recTimezone`/`recNextRunAt`/`recWorkflowSaved` state (and
their `med*` counterparts), `handleRecWorkflowSubmit`/
`handleMedWorkflowSubmit`/`handleRecScheduleSubmit`/
`handleMedScheduleSubmit`, `loadFlowhubWorkflows`'s state-population logic
for them, and the two JSX blocks rendering those forms. Keep everything
else: credentials form, `flowhubWebhookUrl`/`flowhubWebhookSecret`/
`flowhubRunning`/`flowhubRunResult` and their form/button (the
connectivity check, kept per the design's Non-goals).

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/pages/IntegrationsPage.test.tsx`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/IntegrationsPage.tsx frontend/src/pages/IntegrationsPage.test.tsx
git commit -m "remove per-workflow config/schedule forms from the Integrations page"
```

---

### Task 6: Frontend — Run Logs (DealerCenter/Flowhub)

**Files:**
- Modify: `frontend/src/pages/WorkflowRunsPage.tsx`, `frontend/src/pages/WorkflowRunsPage.test.tsx`, `frontend/src/components/Layout.tsx`

**Interfaces:**
- Consumes: `GET /integrations/flowhub/runs` (extended, Task 2), `GET /integrations/flowhub/runs/{id}` (Task 2).
- Produces: nothing later tasks consume.

- [ ] **Step 1: Write the failing tests**

```tsx
it('defaults to DealerCenter mode and renders exactly as before', async () => {
  // existing DealerCenter mock setup; assert no behavior change
});

it('switching to Flowhub mode lists flowhub runs with workflow names', async () => {
  // mock GET /integrations/flowhub/runs -> [{..., workflow_key: 'accounting_rec', display_name: 'Accounting (Rec)'}, {..., workflow_key: null, display_name: null}]
  // click the Flowhub switch, assert 'Accounting (Rec)' and 'Connectivity Check' both render as Workflow cells
});

it('flowhub run detail shows its persisted steps, or an empty table when none were persisted', async () => {
  // mock GET /integrations/flowhub/runs/{id} -> steps: []
  // click a row, assert the detail panel renders with no rows and no error
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/pages/WorkflowRunsPage.test.tsx`
Expected: FAIL — no mode switch exists yet.

- [ ] **Step 3: Rename the page heading and nav label**

`Layout.tsx`: `NAV_LINKS`'s `/app-relay/workflow-runs` entry's `label`
becomes `'Run Logs'`. `WorkflowRunsPage.tsx`: the `sc-page-title` text
becomes `'Run Logs'`.

- [ ] **Step 4: Add the DealerCenter/Flowhub mode switch**

Two `Button`s (`variant="primary"` when selected, `variant="outline"`
otherwise — matching this codebase's existing `Button` variants, no new
tab component) above the filter bar. DealerCenter mode is today's
component tree, completely unchanged. Flowhub mode renders a separate,
simpler `DataTable` (no pagination/sort/search — `GET /integrations/
flowhub/runs` returns a plain unpaginated list, so don't fake controls an
endpoint doesn't support) with columns Run #, Workflow (`display_name` or
`'Connectivity Check'` when `workflow_key` is null — Review Focus),
Status, Started, Finished; row click calls `GET /integrations/flowhub/
runs/{id}` and renders its `steps` in the same Step/Tool/Status/Duration/
Started/Details shape as DealerCenter's detail table, with "Details"
derived as `Object.entries(output_json).map(([k, v]) => \`${k}: ${v}\`).join(', ')`
(Global Constraints) and an empty `steps` array rendering a plain empty
table (Review Focus), not an error.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/pages/WorkflowRunsPage.test.tsx`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/WorkflowRunsPage.tsx frontend/src/pages/WorkflowRunsPage.test.tsx frontend/src/components/Layout.tsx
git commit -m "rename Workflow Runs to Run Logs and add a Flowhub mode"
```

---

### Task 7: Frontend — Schedulers (DealerCenter/Flowhub)

**Files:**
- Modify: `frontend/src/pages/SchedulersPage.tsx`, `frontend/src/pages/SchedulersPage.test.tsx`

**Interfaces:**
- Consumes: `GET /integrations/flowhub/workflows` (existing, already returns nested `schedule`), `PUT /integrations/flowhub/workflows/{workflow_key}/schedule` (existing), `PATCH /integrations/flowhub/workflows/{workflow_key}/schedule` (Task 3).
- Produces: nothing later tasks consume.

- [ ] **Step 1: Write the failing tests**

```tsx
it('defaults to DealerCenter mode and renders exactly as before', async () => { ... });

it('flowhub mode shows each workflow\'s time/timezone, or "Unscheduled" when schedule is null', async () => {
  // mock GET /integrations/flowhub/workflows -> [{workflow_key: 'accounting_rec', schedule: {...}}, {workflow_key: 'accounting_med', schedule: null}]
  // assert accounting_rec's row shows its time_of_day/timezone, accounting_med's row shows "Unscheduled"
});

it('pausing a flowhub schedule PATCHes is_active:false and reloads', async () => {
  // click the pause toggle on a scheduled row, assert the PATCH call and body
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/pages/SchedulersPage.test.tsx`
Expected: FAIL — no mode switch exists yet.

- [ ] **Step 3: Add the DealerCenter/Flowhub mode switch**

Same two-`Button` pattern as Task 6. DealerCenter mode unchanged. Flowhub
mode: a `DataTable` of configured workflows (not a create form — Flowhub
workflows are created on the Workflows page, this page only schedules
ones that already exist) with columns Workflow, Time of day + Timezone
(an inline edit form or two `Input`s + a "Save" button per row calling the
existing `PUT .../schedule`), Active (a checkbox calling the new `PATCH
.../schedule`, same `handleToggleActive` shape as DealerCenter's own). A
row whose `schedule` is `null` renders "Unscheduled" in place of time/
timezone/active (Review Focus) with just the Save-a-new-schedule form
available, no pause toggle until one exists.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/pages/SchedulersPage.test.tsx`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/SchedulersPage.tsx frontend/src/pages/SchedulersPage.test.tsx
git commit -m "add a Flowhub mode to the Schedulers page"
```

---

### Task 8: Real logos for Gmail, DealerCenter, and Flowhub

**Files:**
- Create: `frontend/src/assets/logos/gmail.svg` (or `.png`), `frontend/src/assets/logos/dealercenter.<ext>`, `frontend/src/assets/logos/flowhub.<ext>`
- Modify: `frontend/src/pages/IntegrationsPage.tsx`, `frontend/src/pages/IntegrationsPage.test.tsx`, `frontend/src/pages/WorkflowsPage.tsx` (if it shows a per-row integration icon)

**Interfaces:**
- Consumes: nothing.
- Produces: nothing later tasks consume (last task).

- [ ] **Step 1: Acquire the three logo assets**

Download each brand's real, current logo (Gmail's icon, DealerCenter's
product logo, Flowhub's product logo) from an official or well-established
source, in SVG where available, otherwise a high-resolution PNG. Save
under `frontend/src/assets/logos/`. (Left to the builder per the design
doc — exact source/format/dimensions are a one-time judgment call, not
pinned in advance.)

- [ ] **Step 2: Write the failing test**

```tsx
it('shows real logo images for all three integration tiles, not lucide icons', async () => {
  // render IntegrationsPage, assert an <img> with alt="Gmail logo" / "DealerCenter logo" / "Flowhub logo" exists for each tile instead of an svg icon
});
```

- [ ] **Step 3: Run test to verify it fails**

Run: `npx vitest run src/pages/IntegrationsPage.test.tsx -t "real logo images"`
Expected: FAIL — tiles still render lucide `<svg>` icons, no `<img alt="... logo">`.

- [ ] **Step 4: Swap each tile's `icon` prop**

Replace `<Mail size={20} .../>`, `<Car size={20} .../>`, `<Wand2 size={20}
.../>` with `<img src={gmailLogo} alt="Gmail logo" width={20} height={20} />`
(import each asset from `../assets/logos/...`), sized to fit
`IntegrationTile`'s existing 2rem icon box. Remove the now-unused
`Mail`/`Car`/`Wand2` imports from `lucide-react` if nothing else in the
file uses them.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/pages/IntegrationsPage.test.tsx`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add frontend/src/assets/logos/ frontend/src/pages/IntegrationsPage.tsx frontend/src/pages/IntegrationsPage.test.tsx
git commit -m "replace integration tile icons with real product logos"
```

---

## Final checks (after the last task)

- [ ] Full backend suite: `cd backend && venv/bin/pytest -q --ignore=tests/automation/test_proxy_config.py` — expect only new tests added, zero regressions.
- [ ] Full frontend suite: `cd frontend && npx vitest run` — same.
- [ ] `cd frontend && npx tsc -b` — no type errors.
- [ ] Manual check in a local dev server: Workflows page lists both integrations' entries; Run Logs and Schedulers both default to DealerCenter mode looking byte-identical to before this plan; Integrations page shows three real logos and no leftover Rec/Med config forms.
