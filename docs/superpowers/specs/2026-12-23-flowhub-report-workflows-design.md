# Flowhub Report Workflows Design

## Intent and why

The Flowhub integration shipped so far only logs in and lands on the
Analytics page — a deliberate MVP. This design builds the two real
workflows the business actually needs: pull same-day Accounting figures
and a Category Sales CSV from `app.flowhub.com`, for a fixed store, in
either Rec or Med mode, and forward the result to that workflow's own
outbound webhook. Both workflows must be triggerable from a recurring
schedule and from an interactive "Live Run" session — reusing the exact
CDP-screencast infrastructure already built for DealerCenter's own Live
Run, generalized to a second target app rather than forked into a
separate page.

Every selector and interaction pattern below was confirmed live against
the real `app.flowhub.com` (via a Webshare proxy from local dev, not the
production VM) on 2026-12-23 — not guessed from the earlier screenshots.

## Goals

- Two named workflows, `accounting_rec` and `accounting_med`: set the
  Accounting widget's filters (date, store, Rec/Med), read five named
  row values, compute `CASH`/`DEBIT`/`AEROPAY`, then set the same
  filters on the Category Sales by Day widget, download its CSV, and
  POST `{date, CASH, DEBIT, AEROPAY}` plus the CSV to that workflow's
  own configured webhook.
- Both workflows run from: (a) a recurring schedule that computes
  `date = today - 2 days` itself, and (b) an interactive Live Run
  session where a human picks date/store/type and watches it execute
  live, same screencast experience as DealerCenter's Live Run today.
  Live Run picks `accounting_rec` vs `accounting_med` from the type the
  human selects (Rec or Med — "Both" has no corresponding workflow and
  isn't offered as a Live Run choice).
- Webhook URL + optional signing secret are configurable per workflow
  through the UI (two different destinations today — confirmed, two
  distinct Make.com URLs — not one shared webhook per integration).
- No CSV or extracted field values persisted in any table — visible
  only in that run's own step log (`IntegrationRunStep.output_json`),
  consistent with the earlier "we can show that in workflow run logs"
  decision.

## Non-goals

- No date ranges — always a single day (same day used as both
  `start_date` and `end_date`).
- No workflows beyond these two in this pass.
- No webhook retry/backoff — fire-once, matching the existing
  `notify_dealercenter_result`/`deliver_webhook_result` convention.
- No queued/Dockerized execution path for Live Run — it stays
  host-native, exactly like DealerCenter's Live Run today; the per-org
  Docker container (already prepared for Stoc Automation) is for
  scheduled/queued runs only.
- No concurrent Live Run sessions — the existing global
  `_ACTIVE_RUN_ID` one-session-at-a-time rule in `app.py` is reused
  as-is; a DealerCenter Live Run and a Flowhub Live Run still can't run
  at the same time. Flagged as a real limitation, not silently dropped.
- No change to Gmail/DealerCenter-credentials/webhook-key tenant
  isolation (shelved per an earlier explicit decision this session).

## Anti-goals

- Don't regress DealerCenter's existing Live Run behavior while
  generalizing it.
- Don't let a webhook delivery failure disappear silently — it must be
  visible on the run's own record, same as the existing
  `IntegrationRun.webhook_delivered`/`webhook_response_status` fields
  already track.
- Don't depend on Mantine's auto-generated `sc-*`/`m_*` class hashes
  where a text- or role-based locator already works just as well
  (confirmed selectors below favor these).

## Constraints

- Reuses, unchanged: `Integration`/`IntegrationCredential` (Flowhub
  creds), `IntegrationRun`/`IntegrationRunStep` (run bookkeeping),
  `FlowhubLoginTool`, `AuthSession` (session persistence),
  `auth/tenancy.py`'s `effective_tenant_id()`, `scheduler/cron.py`'s
  `next_fire_time`, `queue/connection.py`'s
  `get_flowhub_run_queue(tenant_id)`, and `web/runner.py`'s
  `_start_screencast`/`_run_step`/`_interactive_loop` helpers.
- Credentials and webhook secrets stay Fernet-encrypted
  (`utils/crypto.py`).
- New browser interactions only use selectors confirmed live (see
  below) — no guessing on this pass, unlike `FlowhubLoginTool`'s first
  version.

## Confirmed live (2026-12-23) — exact selectors and behavior

**Default Reports list page** (`ANALYTICS_URL`): each report is a card
— locate by its heading text, then scope everything else to the
ancestor that also contains that card's own action buttons, so the
locator never depends on a styled-components/Mantine class hash (the
anti-goals section rules that out explicitly):

```
card = page.locator(
    f"xpath=//span[text()='{widget_name}']"
    "/ancestor::div[.//button[normalize-space()='View'] or .//button[normalize-space()='Download']][1]"
)
```

Re-confirmed live (2026-12-23, after the class-hash-dependency finding
above) against the real authenticated page: `normalize-space()` is
required, not `text()` — the button's label sits in a nested `<span>`,
so `text()` (direct-child text only) matched zero elements while
`normalize-space()` (the element's full string value) correctly
resolves `card.count()` to exactly 1. (Separately confirmed: the class
hash from the earlier pass, `sc-cwBQa`, is in fact the real card
container's class in this account's current build — but the
`normalize-space()` version above is what ships, since it doesn't
regress the moment a deploy changes that hash.)

Within a card: `input[name='start_date']` / `input[name='end_date']`
(native `<input type="date">`, fillable directly with an ISO date
string); a Store select and a Type select, both
`input[data-testid='single-select']` (Mantine combobox, **not** a
native `<select>` — must `.click()` to open, then
`page.get_by_role("option", name=..., exact=True).click()`). Order
within the card: Store is the first `single-select`, Type is the
second — confirmed by reading back `type_select.get_attribute("value")`
before and after. The Type select's real options are exactly `Both`,
`Med`, `Rec`. The Store select's real options (re-confirmed live
2026-12-23, read back the same way) are `All`, `Strawberry Fields`,
`Strawberry Fields - Downieville`, `Strawberry Fields - DTC`,
`Strawberry Fields - Pueblo Central`, `Strawberry Fields - Pueblo
North`, `Strawberry Fields - Sandbox`, `Strawberry Fields - Trinidad`,
`Syl's Lab` — the open dropdown appends a checkmark glyph's own text to
whichever option is currently selected (observed as a literal `"\ncheck"`
suffix in `innerText`), so match on `"Strawberry Fields - DTC"` as a
prefix or via `get_by_role("option", name="Strawberry Fields - DTC",
exact=False)`, not an exact-string match that would break the moment
that option happens to already be selected. Both "Accounting" and
"Category Sales by Day" cards have `View` and
`Download` buttons (plain `<button>`, matched by
`card.get_by_role("button", name="View"/"Download", exact=True)`).
Category Sales by Day additionally has an order-type select (default
`All`) and a plain text `input[name='brand']` — left at their defaults
for this design (not part of what was asked for).

**Accounting "View" → detail page**
(`/analytics/report/view/accounting#start_date=...&end_date=...&store_id=...&purchase_type=REC|MED`):
a clean `<table>` with one `<tr>` per metric. Extraction:

```
label_cell = page.get_by_text(label, exact=True)
row = label_cell.locator("xpath=ancestor::tr[1]")
value = row.locator("td").last.inner_text()
```

Confirmed live against a real day's data: `Total Cash After
Change/Refunds` → `$13,626.92`, `Debit Received` → `$0.00`, `ACH
Received` → `$116.29`, `Aeropay Received` → `$0.00`, `Total Fees in
Dollars` → `$3.79`. Values are `$`-prefixed, comma-separated — parsing
must strip both before converting to a number.

**Category Sales by Day "Download"**: a real browser download, captured
with Playwright's own download-interception:

```
with page.expect_download(timeout=30000) as download_info:
    card.get_by_role("button", name="Download", exact=True).click()
download = download_info.value
```

`download.suggested_filename` is a real, descriptive name (confirmed:
`"Category Sales by Day Strawberry Fields - DTC 2026-12-21
2026-12-21.csv"`); the content is a real CSV with a header row and one
row per category. No `save_as()` to a permanent path needed — read the
bytes directly (via `download.path()`) and hand them straight to the
webhook call; nothing touches disk beyond Playwright's own temp file.

## Approaches considered

**Webhook config granularity — chosen: per-workflow fields, not a
`workflow_key` column on the existing `OutboundWebhook`.** The two
workflows have two genuinely different destinations (confirmed: two
distinct Make.com URLs). A direct `webhook_url`/`encrypted_webhook_secret`
pair on the new `IntegrationWorkflow` row is simpler than a join through
`OutboundWebhook`, and leaves that table exactly as-is for any future
integration that only needs one shared webhook per org.

**Scheduling — chosen: a new `IntegrationWorkflowSchedule` table, not
the existing `Scheduler`/`SchedulerOccurrence`/`SchedulerRun`.** Those
tables are structurally `Invoice.status`-coupled (`target_status`,
`failure_cutoff_hours`) — none of that applies here. The new table
reuses `scheduler/cron.py`'s pure date-math (`next_fire_time`) without
reusing the Invoice-coupled rows themselves.

**Tool granularity — chosen: two new composable `Tool` subclasses, not
one combined tool.** `FlowhubAccountingReportTool` (filters + View +
extract) and `FlowhubCategorySalesDownloadTool` (filters + Download),
run in sequence by a small orchestrating function after
`FlowhubLoginTool` — mirrors the existing `Tool`/`ToolResult`/
`StepFailure` contract and the CostAdd pipeline's own
Login→Search→CostAdd→Verify composition style, and keeps each tool
independently testable via `FakeBrowserDriver`.

**Live Run — chosen: generalize the existing page/backend, not a
separate Flowhub-only Live Run.** Explicitly requested. The WebSocket
broadcast layer (`RunState`, `RUNS`, `/ws/{run_id}`, `_broadcast`) is
already fully generic — it only knows about `run_id`/`emit`/
`commands`/`stop_event`, nothing DealerCenter-specific. Only a new POST
endpoint and a new `run_flowhub_pipeline` function are needed; the
screencast helper (`_start_screencast`) and the live click/inspect loop
(`_interactive_loop`) are reused completely unchanged.

## Data model

```python
class IntegrationWorkflow(Base):
    __tablename__ = "integration_workflows"
    __table_args__ = (UniqueConstraint("integration_id", "workflow_key"),)

    id: int (PK)
    integration_id: int (FK integrations.id)
    workflow_key: str            # "accounting_rec" | "accounting_med"
    display_name: str
    report_type: str             # "REC" | "MED" — maps to the Type select's option text
    store_name: str              # e.g. "Strawberry Fields - DTC"
    webhook_url: str
    encrypted_webhook_secret: str | None   # Fernet, same as OutboundWebhook
    is_active: bool
    created_at: datetime
    updated_at: datetime


class IntegrationWorkflowSchedule(Base):
    __tablename__ = "integration_workflow_schedules"

    id: int (PK)
    integration_workflow_id: int (FK integration_workflows.id, unique)  # one schedule per workflow for now
    frequency_unit: str          # reuse scheduler/cron.py's FREQUENCY_UNITS
    time_of_day: str             # "HH:MM"
    day_of_week: int | None
    day_of_month: int | None
    timezone: str
    next_run_at: datetime | None
    last_run_at: datetime | None
    is_active: bool
```

`IntegrationRun` gets one new nullable column:
`integration_workflow_id: int | None` (FK `integration_workflows.id`) —
nullable so the already-shipped generic "just log in" run path keeps
working unchanged; every new report-workflow run populates it.

**Builder's call, explicit YAGNI**: `store_name`/`report_type` are
plain typed columns, not a generic `params_json` blob. Only two
parameters exist today and both are simple scalars; add `params_json`
alongside these columns if a future, structurally different workflow
needs it — don't build that genericity speculatively now.

## New BrowserDriver primitive

`BrowserDriver` has no download-capture method today (`upload_via_button`
exists as the inverse operation, nothing for the download direction).
Add:

```python
@abstractmethod
def download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]:
    """Clicks selector, waits for the resulting browser download, and
    returns (suggested_filename, file_bytes) — never writes to a
    permanent path itself."""
```

`PlaywrightDriver`'s implementation is exactly the confirmed pattern
above (`expect_download()` + read `download.path()`'s bytes). Add a
corresponding `download_via_click` hook to `FakeBrowserDriver` in
`tests/fakes.py` (returns a canned `(filename, bytes)` pair, same
pattern as its other `on_*` hooks) so the new tool's tests don't need a
real browser.

## Tool chain

```python
class FlowhubAccountingReportTool(Tool):
    name = "FlowhubAccountingReportTool"

    def run(self, driver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult:
        # 1. goto ANALYTICS_URL
        # 2. locate the "Accounting" card
        # 3. if the Store select's current value != store_name: click, pick option
        # 4. click Type select, pick "Rec" or "Med" (report_type-driven)
        # 5. fill start_date/end_date with `date`
        # 6. click "View" (scoped to the card)
        # 7. wait for the detail table (e.g. wait_visible on the first known label)
        # 8. extract the 5 labeled values, parse "$x,xxx.xx" -> float
        # 9. compute CASH/DEBIT/AEROPAY
        # returns ToolResult(SUCCESS, data={"date":, "CASH":, "DEBIT":, "AEROPAY":, "raw": {...}})


class FlowhubCategorySalesDownloadTool(Tool):
    name = "FlowhubCategorySalesDownloadTool"

    def run(self, driver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult:
        # 1. goto ANALYTICS_URL (the previous tool navigated away from the list)
        # 2. locate the "Category Sales by Day" card, same filter-setting as above
        # 3. driver.download_via_click(<card's Download button selector>)
        # returns ToolResult(SUCCESS, data={"filename": ..., "csv_bytes": ...})
```

`report_type` is the single source of truth threaded through both
tools and the webhook payload — `"REC"` maps to clicking the `Rec`
option, `"MED"` to `Med`.

## Webhook delivery

New function in `integrations/webhook_delivery.py`, parallel to (not
replacing) the existing `deliver_webhook_result`:

```python
def deliver_workflow_webhook(
    webhook_url: str,
    encrypted_secret: str | None,
    *,
    fields: dict,
    file_name: str,
    file_bytes: bytes,
) -> tuple[bool, int | None]:
    """multipart/form-data: JSON-serialized `fields` as one form field
    plus the CSV as a file part. HMAC-SHA256 (when a secret is
    configured) signs the JSON-serialized fields only, not the
    multipart body — a multipart boundary is random per request, so
    signing it wouldn't be reproducible on the receiving end; signing
    just the fields matches how most webhook consumers (Make.com
    included) expect to verify a payload."""
```

Builder's call on the exact multipart field name for the JSON blob
(e.g. `payload`) and the file field name (e.g. `file`) — pick something
reasonable and consistent with Make.com's default webhook parsing;
confirm against a real delivery before considering this done.

## Scheduler tick integration

New `integrations/workflow_schedule_tick.py`'s
`run_due_integration_workflow_schedules(now=None) -> list[int]`,
structurally mirroring `scheduler/tick.py`'s `run_due_schedulers`
(`SELECT ... FOR UPDATE SKIP LOCKED` claim, same per-process safety).
On fire: compute `date = (now - 2 days).isoformat()`, create an
`IntegrationRun` row, enqueue `process_integration_workflow_run` (a new
job function in `integrations/jobs.py`, parallel to the existing
`process_integration_run`) onto
`get_flowhub_run_queue(integration.tenant_id)`.

`scripts/run_scheduler_tick.py` gains one more call alongside the
existing `run_due_schedulers()` — same 60s loop, same systemd unit, no
new service.

## Live Run generalization

**Resolving which `IntegrationWorkflow` a Live Run uses.** The
scheduler path always runs against a specific `IntegrationWorkflow`
row and reads its `webhook_url`/`encrypted_webhook_secret` from there.
Live Run must do the same, not invent a separate webhook path: the
endpoint takes `report_type` (`"REC"` or `"MED"`) instead of a raw
`workflow_id`, looks up `IntegrationWorkflow` by
`(integration_id, workflow_key)` where `workflow_key` is
`"accounting_rec"`/`"accounting_med"` for `"REC"`/`"MED"`, and 404s
with a clear message ("No Flowhub workflow configured for Rec/Med —
set one up on the Integrations page first") if that row doesn't exist
yet for this tenant's integration. `store_name` stays a request field
(not resolved from the workflow row), since the UI's whole point is
letting a human pick both per-run — the webhook destination comes
from config, the date/store/type come from the human.

Before spawning the thread, the endpoint creates an `IntegrationRun`
row with `integration_workflow_id` set to the resolved workflow's id —
exactly like the scheduler path's run — so `_run_step` has a run to
log steps against and `deliver_workflow_webhook`'s delivery result
lands on `webhook_delivered`/`webhook_response_status` the same way a
scheduled run's does. A Live Run is not a parallel, unlogged code path;
it is the same `IntegrationRun`/`IntegrationRunStep` bookkeeping,
triggered differently.

**Backend**: new `integrations/live_runner.py`, a
`run_flowhub_pipeline(*, run_id, date, store_name, report_type,
webhook_url, encrypted_webhook_secret, emit, commands, stop_event) ->
None` importing and reusing `web/runner.py`'s `_start_screencast`,
`_run_step`, `_interactive_loop` directly (these are already plain,
non-DealerCenter-specific helpers taking only
`page`/`emit`/`cdp`/`commands`/`stop_event` — no change needed to
`runner.py` itself). `run_id` is the `IntegrationRun.id` created by the
endpoint above — every `_run_step` call logs against it. Runs
`FlowhubLoginTool` → `FlowhubAccountingReportTool` →
`FlowhubCategorySalesDownloadTool` → `deliver_workflow_webhook` (using
the `webhook_url`/`encrypted_webhook_secret` the endpoint already
resolved), logging each step through `_run_step` the same way
DealerCenter's pipeline does, then drops into the same
`_interactive_loop` so a human can inspect the final page.

**New endpoint**: `POST /integrations/flowhub/live-run` (tenant-scoped,
`require_admin_or_above`, same `_require_effective_tenant_id` pattern
as the rest of `integrations_flowhub.py`), taking `{date, store_name,
report_type}`. Resolves the `IntegrationWorkflow` and creates the
`IntegrationRun` as described above, then reuses `app.py`'s existing
`_active_session_running()` / `_ACTIVE_RUN_ID` / `RunState` / `RUNS` /
`/ws/{run_id}` machinery exactly as `/run` does today — spawns a
thread running `run_flowhub_pipeline` instead of `run_pipeline`, passed
the new `IntegrationRun.id` and the resolved webhook fields.

**Frontend**: the Live Run page gains an app selector (DealerCenter |
Flowhub) at the top. Selecting Flowhub swaps DealerCenter's
invoice-search form for a small parameter form: a date picker, a store
selector (free-text or a short preset list — builder's call, "Strawberry
Fields - DTC" is the only store asked for today), and a Rec/Med toggle.
Submitting posts to the new endpoint and connects to the same
`/ws/{run_id}` screencast view already built.

**Builder's call, flagged explicitly — session locking.**
`queue/session_lock.py`'s `try_acquire_session_lock`/
`release_session_lock` read a single module-level `LOCK_KEY` constant
set once from `SESSION_LOCK_KEY` at process start — fine for a
Dockerized per-org worker (one org, one process, one env var), but
Live Run runs host-native in the one shared web process serving every
tenant, so it can't rely on a single process-wide lock key per org.
Before wiring Live Run's session-locking in, `try_acquire_session_lock`/
`release_session_lock` need an optional `lock_key` parameter
(defaulting to the existing `LOCK_KEY` constant for the Dockerized
workers' backward compatibility), and `run_flowhub_pipeline` computes
its own key as `f"dealercenter_agent:flowhub_tenant_{tenant_id}"` per
call — the same scoping convention already used for the Docker
container's own `SESSION_LOCK_KEY`, just parameterized per-request
instead of per-process.

## What's left to the builder

- Exact multipart field names for `deliver_workflow_webhook` (confirm
  against a real Make.com delivery).
- The store selector's exact frontend form control (free-text vs. a
  short preset list) for Live Run's parameter form.
- Whether `FlowhubAccountingReportTool`'s Store-select-matching step
  needs to handle the select already being on the right value (skip
  the click/reopen) vs. always re-selecting — minor, either is fine.
- Exact wording/shape of the new `/integrations/flowhub/*` endpoints
  for managing `IntegrationWorkflow`/`IntegrationWorkflowSchedule` rows
  through the UI (CRUD + webhook URL/secret fields) — follow the
  existing `integrations_flowhub.py` endpoints' shape and auth pattern.
- Dollar-amount parsing edge cases (negative amounts, if Flowhub ever
  shows one in parentheses) — not observed in the one real day of data
  checked; handle defensively but don't over-build for a case never
  seen.
