# Flowhub Report Workflows Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automate two Flowhub.com report-pull workflows (Accounting figures + a Category Sales CSV), triggerable from a recurring schedule or an interactive Live Run session, each delivering its result to its own configured webhook.

**Architecture:** Two new composable `Tool` subclasses run after the existing `FlowhubLoginTool`; a new `IntegrationWorkflow`/`IntegrationWorkflowSchedule` pair of tables drives both the scheduler-tick path (extends the existing per-org RQ queue) and a generalized Live Run path (reuses the existing CDP-screencast/WebSocket machinery, extracted into a shared module so both DealerCenter's and Flowhub's endpoints can use it without a circular import).

**Tech Stack:** Python/FastAPI/SQLAlchemy/Alembic, Playwright, Redis/RQ, vanilla JS (Live Run page) + React/TSX (Integrations page).

**Spec:** [docs/superpowers/specs/2026-12-23-flowhub-report-workflows-design.md](../specs/2026-12-23-flowhub-report-workflows-design.md)

## Global Constraints

- No CSV or extracted field values are ever persisted to a table — visible only in that run's `IntegrationRunStep.output_json`.
- No webhook retry/backoff — fire-once, matching `deliver_webhook_result`'s existing convention.
- `report_type` is always `"REC"` or `"MED"` end-to-end; `workflow_key` is always `"accounting_rec"`/`"accounting_med"`.
- Every new browser interaction uses only the selectors confirmed live in the spec — no new guessing.
- `IntegrationRun.integration_workflow_id` is nullable — the existing generic "just log in" run path (`process_integration_run`, the `/integrations/flowhub/run` endpoint) must keep working completely unchanged.
- Credentials and webhook secrets stay Fernet-encrypted via `utils/crypto.py`'s `encrypt_secret`/`decrypt_secret` — never written to a table in plaintext.
- The existing `_ACTIVE_RUN_ID` one-session-at-a-time rule is reused as-is — a DealerCenter Live Run and a Flowhub Live Run still cannot run concurrently; this plan does not relax it.

## Review Focus

- **A Live Run request for a `report_type` with no matching `IntegrationWorkflow` row configured yet** — must 404 with a clear message, not crash or silently run with no webhook destination. (Task 8)
- **A webhook URL that is unreachable or times out** — `deliver_workflow_webhook` must not raise out of the pipeline thread; the run must still finish and record `webhook_delivered=False`, matching `deliver_webhook_result`'s existing fire-and-forget contract. (Task 5)
- **The Store or Type select already showing the option the tool wants** (the real Mantine dropdown appends a checkmark glyph's text to the selected option, e.g. `"Strawberry Fields - DTC\ncheck"`) — an exact-text option match would then fail to find anything to click. (Task 2, Task 3)
- **Two schedule ticks or two Live Run requests racing for the same tenant's Flowhub session** — the per-tenant Redis lock must actually serialize them, not just log a warning. (Task 8)
- **The Accounting detail table missing one of the five expected labels** (a Flowhub UI change, or a store/date with no data for that day) — must raise `StepFailure` with a clear reason, not a raw `KeyError`/`AttributeError` that would surface as an unexplained "failed" step. (Task 3)

---

## Task 1: Data model — `IntegrationWorkflow`, `IntegrationWorkflowSchedule`, `IntegrationRun.integration_workflow_id`

**Files:**
- Modify: `dealercenter_agent/db/models.py`
- Create: `alembic/versions/<new_revision>_add_integration_workflows.py`
- Test: `tests/db/test_integration_workflow_models.py`

**Interfaces:**
- Produces: `IntegrationWorkflow` (fields: `id`, `integration_id`, `workflow_key: str`, `display_name: str`, `report_type: str`, `store_name: str`, `webhook_url: str`, `encrypted_webhook_secret: str | None`, `is_active: bool`, `created_at`, `updated_at`); `IntegrationWorkflowSchedule` (fields: `id`, `integration_workflow_id` (FK, unique), `frequency_unit: str`, `time_of_day: str`, `day_of_week: int | None`, `day_of_month: int | None`, `timezone: str`, `next_run_at: datetime | None`, `last_run_at: datetime | None`, `is_active: bool`); `IntegrationRun.integration_workflow_id: int | None` (new nullable FK column). All later tasks import these three from `dealercenter_agent.db.models`.

- [ ] **Step 1: Write the failing test**

```python
# tests/db/test_integration_workflow_models.py
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.db.models import (
    Base, Integration, IntegrationRun, IntegrationWorkflow, IntegrationWorkflowSchedule,
)


def test_integration_workflow_round_trips_with_schedule(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        integration = Integration(tenant_id=1, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()

        workflow = IntegrationWorkflow(
            integration_id=integration.id,
            workflow_key="accounting_rec",
            display_name="Accounting (Rec)",
            report_type="REC",
            store_name="Strawberry Fields - DTC",
            webhook_url="https://hook.us2.make.com/u7h3uguvemy0p0ycqoc2gne23kmuibsn",
            is_active=True,
        )
        session.add(workflow)
        session.flush()

        schedule = IntegrationWorkflowSchedule(
            integration_workflow_id=workflow.id,
            frequency_unit="DAY",
            time_of_day="06:00",
            timezone="America/Denver",
            is_active=True,
        )
        session.add(schedule)

        run = IntegrationRun(integration_id=integration.id, status="running", integration_workflow_id=workflow.id)
        session.add(run)
        session.commit()

        assert session.get(IntegrationWorkflow, workflow.id).workflow_key == "accounting_rec"
        assert session.get(IntegrationWorkflowSchedule, schedule.id).integration_workflow_id == workflow.id
        assert session.get(IntegrationRun, run.id).integration_workflow_id == workflow.id


def test_existing_integration_run_without_workflow_still_works(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test2.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        integration = Integration(tenant_id=1, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        run = IntegrationRun(integration_id=integration.id, status="running")
        session.add(run)
        session.commit()
        assert session.get(IntegrationRun, run.id).integration_workflow_id is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/db/test_integration_workflow_models.py -v`
Expected: FAIL — `ImportError: cannot import name 'IntegrationWorkflow'`

- [ ] **Step 3: Add `IntegrationWorkflow` and `IntegrationWorkflowSchedule` to `dealercenter_agent/db/models.py`, and `integration_workflow_id` to `IntegrationRun`**

Place both new classes immediately after `IntegrationRunStep` (same model group as `Integration`/`IntegrationCredential`/`IntegrationRun`/`OutboundWebhook`/`IntegrationRunStep`). `IntegrationWorkflow` needs `__table_args__ = (UniqueConstraint("integration_id", "workflow_key"),)`. `IntegrationWorkflowSchedule.integration_workflow_id` is `unique=True` on its `ForeignKey`. Add `integration_workflow_id: Mapped[int | None] = mapped_column(ForeignKey("integration_workflows.id"), nullable=True)` to the existing `IntegrationRun` class. `encrypted_webhook_secret` is `String(1024)`, nullable — same width as `OutboundWebhook.encrypted_signing_secret`. `store_name` is `String(255)`. `workflow_key`/`report_type` are `String(64)`. Use `_utcnow` for `created_at`/`updated_at` defaults, matching every other model in this file.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/db/test_integration_workflow_models.py -v`
Expected: PASS

- [ ] **Step 5: Generate and hand-check the Alembic migration**

Run: `cd backend && PYTHONPATH=. venv/bin/alembic revision --autogenerate -m "add integration workflows"`
Expected: a new file under `alembic/versions/` creating `integration_workflows` and `integration_workflow_schedules`, and adding the `integration_workflow_id` column (with FK) to `integration_runs`. Confirm its `down_revision` is `'0c2bd2ebc75f'` (the current head). Follow the exact column-definition style of `alembic/versions/0c2bd2ebc75f_add_integration_tables.py` (plain `op.create_table`/`op.add_column`, no manual edits needed beyond confirming the diff matches Step 3).

- [ ] **Step 6: Apply the migration against the local dev DB and verify it round-trips**

Run: `cd backend && PYTHONPATH=. venv/bin/alembic upgrade head && venv/bin/alembic current`
Expected: the new revision ID is printed as current, no errors.

- [ ] **Step 7: Commit**

```bash
git add dealercenter_agent/db/models.py alembic/versions/*_add_integration_workflows.py tests/db/test_integration_workflow_models.py
git commit -m "add IntegrationWorkflow and IntegrationWorkflowSchedule models"
```

---

## Task 2: `BrowserDriver.download_via_click` and `select_option_prefix` primitives

**Files:**
- Modify: `dealercenter_agent/automation/base.py`
- Modify: `dealercenter_agent/automation/playwright_driver.py`
- Modify: `tests/fakes.py`
- Test: `tests/automation/test_playwright_driver.py`

**Interfaces:**
- Produces: `BrowserDriver.download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]`; `BrowserDriver.select_option_prefix(self, trigger_selector: str, option_text_prefix: str) -> None`. `FakeBrowserDriver` gains `on_download_via_click: Callable[[str, int], tuple[str, bytes]] | None` and `on_select_option_prefix: Callable[[str, str], None] | None` hooks plus a `select_prefix_calls: list[tuple[str, str]]` list, following the exact `on_*` pattern every other fake method already uses.

- [ ] **Step 1: Write the failing tests**

```python
# tests/automation/test_playwright_driver.py (append)
import pytest
from playwright.sync_api import sync_playwright

from dealercenter_agent.automation.playwright_driver import PlaywrightDriver


@pytest.fixture
def page_with_download(tmp_path):
    html = tmp_path / "download.html"
    csv_path = tmp_path / "source.csv"
    csv_path.write_text("category,amount\nFlower,100.00\n")
    html.write_text(
        f"<html><body>"
        f"<a id='dl' download='report.csv' href='file://{csv_path}'>Download</a>"
        f"</body></html>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(f"file://{html}")
        yield page
        browser.close()


def test_download_via_click_returns_filename_and_bytes(page_with_download):
    driver = PlaywrightDriver(page_with_download)
    filename, data = driver.download_via_click("#dl")
    assert filename == "report.csv"
    assert data == b"category,amount\nFlower,100.00\n"


def test_select_option_prefix_matches_despite_checkmark_suffix(tmp_path):
    html = tmp_path / "combo.html"
    html.write_text(
        "<html><body>"
        "<button id='trigger'>open</button>"
        "<div id='opt' role='option' style='display:none'>Strawberry Fields - DTC\ncheck</div>"
        "<script>"
        "document.getElementById('trigger').onclick = () => "
        "document.getElementById('opt').style.display = 'block';"
        "document.getElementById('opt').onclick = () => "
        "document.getElementById('trigger').textContent = 'picked';"
        "</script>"
        "</body></html>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(f"file://{html}")
        driver = PlaywrightDriver(page)
        driver.select_option_prefix("#trigger", "Strawberry Fields - DTC")
        assert page.locator("#trigger").inner_text() == "picked"
        browser.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/automation/test_playwright_driver.py -k "download_via_click or select_option_prefix" -v`
Expected: FAIL with `AttributeError: 'PlaywrightDriver' object has no attribute 'download_via_click'`

- [ ] **Step 3: Add the two abstract methods to `BrowserDriver` in `dealercenter_agent/automation/base.py`**

```python
@abstractmethod
def download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]:
    """Clicks selector and waits for the resulting browser download;
    returns (suggested_filename, file_bytes). Never writes to a
    permanent path itself."""
    ...

@abstractmethod
def select_option_prefix(self, trigger_selector: str, option_text_prefix: str) -> None:
    """Like select_option, but matches the option whose text STARTS
    WITH option_text_prefix rather than an exact match. Required for
    Mantine comboboxes whose already-selected option's rendered text
    carries a trailing checkmark glyph (confirmed live 2026-12-23,
    e.g. "Strawberry Fields - DTC\\ncheck") — an exact-text match
    would find nothing to click in that state. select_option's
    existing exact=True behavior is left unchanged for its current
    callers (DealerCenter's Category select has no such suffix)."""
    ...
```

- [ ] **Step 4: Implement both in `PlaywrightDriver`**

```python
def download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]:
    with self.page.expect_download(timeout=timeout_ms) as download_info:
        self._locator(selector).first.click()
    download = download_info.value
    path = download.path()
    return download.suggested_filename, Path(path).read_bytes()

def select_option_prefix(self, trigger_selector: str, option_text_prefix: str) -> None:
    self._locator(trigger_selector).first.click()
    self._scope().get_by_text(option_text_prefix, exact=False).first.click()
```

`Path` is already importable (see the existing `from pathlib import Path` at the top of this file for `upload_via_button`'s sibling usage — confirm it's already imported; it is, per the file's existing imports).

- [ ] **Step 5: Add the matching fakes in `tests/fakes.py`**

```python
# in __init__:
self.download_calls: list[str] = []
self.select_prefix_calls: list[tuple[str, str]] = []
self.on_download_via_click: Callable[[str, int], tuple[str, bytes]] | None = None
self.on_select_option_prefix: Callable[[str, str], None] | None = None

def download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]:
    self.download_calls.append(selector)
    if self.on_download_via_click:
        return self.on_download_via_click(selector, timeout_ms)
    return ("fake.csv", b"")

def select_option_prefix(self, trigger_selector: str, option_text_prefix: str) -> None:
    self.select_prefix_calls.append((trigger_selector, option_text_prefix))
    if self.on_select_option_prefix:
        self.on_select_option_prefix(trigger_selector, option_text_prefix)
```

- [ ] **Step 6: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/automation/test_playwright_driver.py -k "download_via_click or select_option_prefix" -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add dealercenter_agent/automation/base.py dealercenter_agent/automation/playwright_driver.py tests/fakes.py tests/automation/test_playwright_driver.py
git commit -m "add download_via_click and select_option_prefix driver primitives"
```

---

## Task 3: `FlowhubAccountingReportTool`

**Files:**
- Create: `dealercenter_agent/tools/flowhub_accounting_report_tool.py`
- Test: `tests/tools/test_flowhub_accounting_report_tool.py`

**Interfaces:**
- Consumes: `Tool`/`ToolResult`/`ToolStatus`/`StepFailure` from `dealercenter_agent/tools/base.py` (Task 0, pre-existing); `BrowserDriver.goto`/`fill`/`select_option_prefix`/`click`/`wait_visible`/`get_text` (pre-existing + Task 2's `select_option_prefix`); `ANALYTICS_URL` from `dealercenter_agent/tools/flowhub_login_tool.py`.
- Produces: `FlowhubAccountingReportTool.run(driver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult` with `result.data == {"date": str, "CASH": float, "DEBIT": float, "AEROPAY": float, "raw": {"Total Cash After Change/Refunds": float, "Debit Received": float, "ACH Received": float, "Aeropay Received": float, "Total Fees in Dollars": float}}`. Consumed by Task 7/8's orchestration.

- [ ] **Step 1: Write the failing tests**

```python
# tests/tools/test_flowhub_accounting_report_tool.py
import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.flowhub_accounting_report_tool import FlowhubAccountingReportTool

from ..fakes import FakeBrowserDriver

ROW_VALUES = {
    "Total Cash After Change/Refunds": "$13,626.92",
    "Debit Received": "$0.00",
    "ACH Received": "$116.29",
    "Aeropay Received": "$0.00",
    "Total Fees in Dollars": "$3.79",
}


@pytest.fixture
def fake_driver_with_table():
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: True

    def get_text(selector):
        for label, value in ROW_VALUES.items():
            if label in selector:
                return value
        raise AssertionError(f"unexpected selector: {selector}")

    driver.get_text = get_text
    return driver


def test_extracts_and_computes_cash_debit_aeropay(fake_driver_with_table):
    result = FlowhubAccountingReportTool().run(
        fake_driver_with_table, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC"
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["date"] == "2026-12-21"
    assert result.data["CASH"] == 13626.92
    assert result.data["DEBIT"] == 0.0
    assert result.data["AEROPAY"] == pytest.approx(116.29 - 3.79)
    assert fake_driver_with_table.select_prefix_calls[0] == (FlowhubAccountingReportTool.STORE_SELECT_SELECTOR, "Strawberry Fields - DTC")
    assert fake_driver_with_table.select_prefix_calls[1] == (FlowhubAccountingReportTool.TYPE_SELECT_SELECTOR, "Rec")
    assert fake_driver_with_table.filled[FlowhubAccountingReportTool.START_DATE_SELECTOR] == "2026-12-21"
    assert fake_driver_with_table.filled[FlowhubAccountingReportTool.END_DATE_SELECTOR] == "2026-12-21"


def test_med_report_type_selects_med_option(fake_driver_with_table):
    FlowhubAccountingReportTool().run(
        fake_driver_with_table, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="MED"
    )
    assert fake_driver_with_table.select_prefix_calls[1] == (FlowhubAccountingReportTool.TYPE_SELECT_SELECTOR, "Med")


def test_raises_step_failure_when_detail_table_never_appears():
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: False
    with pytest.raises(StepFailure) as exc:
        FlowhubAccountingReportTool().run(driver, date="2026-12-21", store_name="X", report_type="REC")
    assert exc.value.tool_name == "FlowhubAccountingReportTool"


def test_raises_step_failure_with_the_missing_label_named_when_one_row_is_absent():
    """Pins the Review Focus case: the table renders (wait_visible
    succeeds) but one specific labeled row has no data for this
    store/date — a real Playwright TimeoutError on that one row's
    get_text call, not a whole-page failure."""
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: True

    def get_text(selector):
        if "Aeropay Received" in selector:
            raise TimeoutError("locator not found")
        for label, value in ROW_VALUES.items():
            if label in selector:
                return value
        raise AssertionError(f"unexpected selector: {selector}")

    driver.get_text = get_text

    with pytest.raises(StepFailure) as exc:
        FlowhubAccountingReportTool().run(driver, date="2026-12-21", store_name="X", report_type="REC")
    assert exc.value.tool_name == "FlowhubAccountingReportTool"
    assert "Aeropay Received" in exc.value.reason
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/tools/test_flowhub_accounting_report_tool.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'dealercenter_agent.tools.flowhub_accounting_report_tool'`

- [ ] **Step 3: Implement `FlowhubAccountingReportTool` in `dealercenter_agent/tools/flowhub_accounting_report_tool.py`**

```python
from ..automation.base import BrowserDriver
from .base import StepFailure, Tool, ToolResult, ToolStatus
from .flowhub_login_tool import ANALYTICS_URL

_CARD_XPATH = (
    "//span[text()='Accounting']"
    "/ancestor::div[.//button[normalize-space()='View'] or .//button[normalize-space()='Download']][1]"
)

ROW_LABELS = (
    "Total Cash After Change/Refunds",
    "Debit Received",
    "ACH Received",
    "Aeropay Received",
    "Total Fees in Dollars",
)


class FlowhubAccountingReportTool(Tool):
    name = "FlowhubAccountingReportTool"

    STORE_SELECT_SELECTOR = f"xpath={_CARD_XPATH}//input[@data-testid='single-select'][1]"
    TYPE_SELECT_SELECTOR = f"xpath={_CARD_XPATH}//input[@data-testid='single-select'][2]"
    START_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='start_date']"
    END_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='end_date']"
    VIEW_BUTTON_SELECTOR = f"xpath={_CARD_XPATH}//button[normalize-space()='View']"
    # A marker that only exists once the detail table has rendered —
    # confirmed live: the first row's own label.
    DETAIL_TABLE_MARKER_SELECTOR = f"xpath=//*[text()='{ROW_LABELS[0]}']"

    def run(self, driver: BrowserDriver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult:
        driver.goto(ANALYTICS_URL)
        driver.select_option_prefix(self.STORE_SELECT_SELECTOR, store_name)
        type_option = "Rec" if report_type == "REC" else "Med"
        driver.select_option_prefix(self.TYPE_SELECT_SELECTOR, type_option)
        driver.fill(self.START_DATE_SELECTOR, date)
        driver.fill(self.END_DATE_SELECTOR, date)
        driver.click(self.VIEW_BUTTON_SELECTOR)

        if not driver.wait_visible(self.DETAIL_TABLE_MARKER_SELECTOR, timeout_ms=15000):
            raise StepFailure(self.name, "Accounting detail table never appeared after View")

        raw: dict[str, float] = {}
        for label in ROW_LABELS:
            selector = f"xpath=//*[text()='{label}']/ancestor::tr[1]/td[last()]"
            try:
                text = driver.get_text(selector)
                raw[label] = float(text.replace("$", "").replace(",", ""))
            except Exception as exc:
                raise StepFailure(self.name, f"could not read/parse the '{label}' row: {exc}") from exc

        cash = raw["Total Cash After Change/Refunds"]
        debit = raw["Debit Received"]
        aeropay = (raw["ACH Received"] + raw["Aeropay Received"]) - raw["Total Fees in Dollars"]

        return ToolResult(
            status=ToolStatus.SUCCESS,
            data={"date": date, "CASH": cash, "DEBIT": debit, "AEROPAY": aeropay, "raw": raw},
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/tools/test_flowhub_accounting_report_tool.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add dealercenter_agent/tools/flowhub_accounting_report_tool.py tests/tools/test_flowhub_accounting_report_tool.py
git commit -m "add FlowhubAccountingReportTool"
```

---

## Task 4: `FlowhubCategorySalesDownloadTool`

**Files:**
- Create: `dealercenter_agent/tools/flowhub_category_sales_download_tool.py`
- Test: `tests/tools/test_flowhub_category_sales_download_tool.py`

**Interfaces:**
- Consumes: same `Tool`/`BrowserDriver` contract as Task 3; `driver.download_via_click` from Task 2.
- Produces: `FlowhubCategorySalesDownloadTool.run(driver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult` with `result.data == {"filename": str, "csv_bytes": bytes}`. Consumed by Task 7/8's orchestration and `deliver_workflow_webhook` (Task 5).

- [ ] **Step 1: Write the failing tests**

```python
# tests/tools/test_flowhub_category_sales_download_tool.py
import pytest

from dealercenter_agent.tools.base import ToolStatus
from dealercenter_agent.tools.flowhub_category_sales_download_tool import FlowhubCategorySalesDownloadTool

from ..fakes import FakeBrowserDriver


def test_sets_filters_and_captures_the_download():
    driver = FakeBrowserDriver()
    driver.on_download_via_click = lambda sel, t: ("Category Sales by Day Strawberry Fields - DTC 2026-12-21 2026-12-21.csv", b"category,amount\nFlower,100.00\n")

    result = FlowhubCategorySalesDownloadTool().run(
        driver, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC"
    )

    assert result.status == ToolStatus.SUCCESS
    assert result.data["filename"].startswith("Category Sales by Day")
    assert result.data["csv_bytes"] == b"category,amount\nFlower,100.00\n"
    assert driver.select_prefix_calls[0] == (FlowhubCategorySalesDownloadTool.STORE_SELECT_SELECTOR, "Strawberry Fields - DTC")
    assert driver.select_prefix_calls[1] == (FlowhubCategorySalesDownloadTool.TYPE_SELECT_SELECTOR, "Rec")
    assert driver.filled[FlowhubCategorySalesDownloadTool.START_DATE_SELECTOR] == "2026-12-21"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/tools/test_flowhub_category_sales_download_tool.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `FlowhubCategorySalesDownloadTool`**

```python
from ..automation.base import BrowserDriver
from .base import Tool, ToolResult, ToolStatus
from .flowhub_login_tool import ANALYTICS_URL

_CARD_XPATH = (
    "//span[text()='Category Sales by Day']"
    "/ancestor::div[.//button[normalize-space()='View'] or .//button[normalize-space()='Download']][1]"
)


class FlowhubCategorySalesDownloadTool(Tool):
    name = "FlowhubCategorySalesDownloadTool"

    STORE_SELECT_SELECTOR = f"xpath={_CARD_XPATH}//input[@data-testid='single-select'][1]"
    TYPE_SELECT_SELECTOR = f"xpath={_CARD_XPATH}//input[@data-testid='single-select'][2]"
    START_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='start_date']"
    END_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='end_date']"
    DOWNLOAD_BUTTON_SELECTOR = f"xpath={_CARD_XPATH}//button[normalize-space()='Download']"

    def run(self, driver: BrowserDriver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult:
        driver.goto(ANALYTICS_URL)
        driver.select_option_prefix(self.STORE_SELECT_SELECTOR, store_name)
        type_option = "Rec" if report_type == "REC" else "Med"
        driver.select_option_prefix(self.TYPE_SELECT_SELECTOR, type_option)
        driver.fill(self.START_DATE_SELECTOR, date)
        driver.fill(self.END_DATE_SELECTOR, date)

        filename, csv_bytes = driver.download_via_click(self.DOWNLOAD_BUTTON_SELECTOR)

        return ToolResult(status=ToolStatus.SUCCESS, data={"filename": filename, "csv_bytes": csv_bytes})
```

Note: `csv_bytes` in `ToolResult.data` means this `ToolResult` cannot be logged verbatim into `IntegrationRunStep.output_json` (a JSON column) — Task 7/8's orchestration must log a summary (e.g. filename + byte count), never the raw bytes. Flag this explicitly in Task 7/8's steps.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/tools/test_flowhub_category_sales_download_tool.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add dealercenter_agent/tools/flowhub_category_sales_download_tool.py tests/tools/test_flowhub_category_sales_download_tool.py
git commit -m "add FlowhubCategorySalesDownloadTool"
```

---

## Task 5: `deliver_workflow_webhook`

**Files:**
- Modify: `dealercenter_agent/integrations/webhook_delivery.py`
- Test: `tests/integrations/test_webhook_delivery.py`

**Interfaces:**
- Produces: `deliver_workflow_webhook(webhook_url: str, encrypted_secret: str | None, *, fields: dict, file_name: str, file_bytes: bytes) -> tuple[bool, int | None]` — returns `(delivered: bool, response_status: int | None)`. Consumed by Task 7 (scheduler job) and Task 8 (live runner).

- [ ] **Step 1: Write the failing tests**

```python
# tests/integrations/test_webhook_delivery.py (append)
import hashlib
import hmac
import json

import httpx
import pytest

from dealercenter_agent.integrations.webhook_delivery import deliver_workflow_webhook
from dealercenter_agent.utils.crypto import encrypt_secret


def test_posts_multipart_with_fields_and_file(monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)

    delivered, status = deliver_workflow_webhook(
        "https://hook.example.com/x",
        None,
        fields={"date": "2026-12-21", "CASH": 13626.92},
        file_name="report.csv",
        file_bytes=b"a,b\n1,2\n",
    )

    assert delivered is True
    assert status == 200
    assert captured["url"] == "https://hook.example.com/x"
    files = captured["kwargs"]["files"]
    assert files["file"][0] == "report.csv"
    assert files["file"][1] == b"a,b\n1,2\n"


def test_signs_fields_with_hmac_when_secret_configured(monkeypatch):
    captured = {}
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: (captured.update(kwargs) or httpx.Response(200, request=httpx.Request("POST", url))))

    secret = "topsecret"
    fields = {"date": "2026-12-21", "CASH": 1.0}
    deliver_workflow_webhook(
        "https://hook.example.com/x", encrypt_secret(secret), fields=fields, file_name="r.csv", file_bytes=b""
    )

    expected_body = json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()
    expected_sig = hmac.new(secret.encode(), expected_body, hashlib.sha256).hexdigest()
    assert captured["headers"]["X-Flowhub-Signature"] == expected_sig


def test_returns_false_and_none_status_on_delivery_failure(monkeypatch):
    def raise_timeout(url, **kwargs):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(httpx, "post", raise_timeout)

    delivered, status = deliver_workflow_webhook(
        "https://hook.example.com/x", None, fields={"date": "2026-12-21"}, file_name="r.csv", file_bytes=b""
    )
    assert delivered is False
    assert status is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/integrations/test_webhook_delivery.py -k workflow_webhook -v`
Expected: FAIL — `ImportError: cannot import name 'deliver_workflow_webhook'`

- [ ] **Step 3: Implement `deliver_workflow_webhook` in `dealercenter_agent/integrations/webhook_delivery.py`**

```python
def deliver_workflow_webhook(
    webhook_url: str,
    encrypted_secret: str | None,
    *,
    fields: dict,
    file_name: str,
    file_bytes: bytes,
) -> tuple[bool, int | None]:
    """Fire-and-forget multipart delivery for a report-workflow run.
    Signs only the JSON-serialized fields (not the multipart body,
    whose boundary is random per request and so isn't reproducible by
    the receiver) when a secret is configured."""
    body = json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()
    headers: dict[str, str] = {}
    if encrypted_secret:
        secret = decrypt_secret(encrypted_secret)
        headers["X-Flowhub-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    try:
        response = httpx.post(
            webhook_url,
            data={"payload": body},
            files={"file": (file_name, file_bytes)},
            headers=headers or None,
            timeout=_TIMEOUT_SECONDS,
        )
        return True, response.status_code
    except Exception:  # noqa: BLE001 - best-effort delivery, never block the caller
        return False, None
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/integrations/test_webhook_delivery.py -v`
Expected: PASS (both this task's new tests and the pre-existing `deliver_webhook_result` tests)

- [ ] **Step 5: Commit**

```bash
git add dealercenter_agent/integrations/webhook_delivery.py tests/integrations/test_webhook_delivery.py
git commit -m "add deliver_workflow_webhook for multipart report-workflow delivery"
```

---

## Task 6: Extract `RunState`/`RUNS`/`_ACTIVE_RUN_ID`/`_broadcast` into a shared `run_state.py`

**Why this task exists:** the design doc's Live Run endpoint is meant to live under `integrations_flowhub.py`, but `web/app.py` already imports `integrations_flowhub`'s router (`from .integrations_flowhub import router as integrations_flowhub_router`) — so `integrations_flowhub.py` importing back from `app.py` would be circular. Extracting the shared run-tracking state into its own module lets both `app.py`'s existing `/run`/`/ws/{run_id}` and the new Flowhub live-run endpoint (Task 8) use the same `RUNS`/`_ACTIVE_RUN_ID`/`_broadcast` without that cycle. This task only moves code — it changes no behavior, and the existing test suite is the proof.

**Files:**
- Create: `dealercenter_agent/web/run_state.py`
- Modify: `dealercenter_agent/web/app.py`
- Test: existing `tests/web/test_run_endpoint.py`, `tests/web/test_ws_auth.py` (no new tests — these must keep passing unchanged, proving the extraction is behavior-preserving)

**Interfaces:**
- Produces (moved, same names/signatures): `RunState` (class, unchanged), `RUNS: dict[str, RunState]`, `_MAIN_LOOP: asyncio.AbstractEventLoop | None` (module-level, settable via a new `set_main_loop(loop)` function since `app.py`'s startup hook that currently assigns it directly needs a setter across module boundaries), `_ACTIVE_RUN_ID` (module-level, mutated via two new functions `claim_active_run(run_id: str) -> None` and `active_session_running() -> bool`, replacing direct global mutation from `app.py`), `_broadcast(run_id: str, payload: dict) -> None`, `_safe_send(ws, payload) -> None`. Task 8 imports `RUNS`, `RunState`, `active_session_running`, `claim_active_run`, `_broadcast` from this module.

- [ ] **Step 1: Confirm the behavior-preservation baseline**

Run: `cd backend && venv/bin/pytest tests/web/test_run_endpoint.py tests/web/test_ws_auth.py tests/web/test_runner_session_lock.py -v`
Expected: PASS (this is the pre-refactor baseline — record the pass count to compare after Step 3)

- [ ] **Step 2: Create `dealercenter_agent/web/run_state.py` with the moved code**

Move `RunState`, `RUNS`, `_MAIN_LOOP`, `_ACTIVE_RUN_ID`, `_active_session_running` (renamed `active_session_running`, no leading underscore — now a cross-module public function), `_broadcast`, `_safe_send` verbatim out of `app.py` into this new file, with their existing imports (`asyncio`, `queue`, `threading`, `WebSocket`). Add two small new functions `app.py` needs to mutate what used to be its own globals directly:

```python
def set_main_loop(loop) -> None:
    global _MAIN_LOOP
    _MAIN_LOOP = loop


def claim_active_run(run_id: str) -> None:
    global _ACTIVE_RUN_ID
    _ACTIVE_RUN_ID = run_id
```

- [ ] **Step 3: Update `dealercenter_agent/web/app.py` to import from `run_state` instead of defining these itself**

Replace the removed definitions with `from .run_state import RUNS, RunState, active_session_running, claim_active_run, set_main_loop, _broadcast`. Replace every `global _ACTIVE_RUN_ID; _ACTIVE_RUN_ID = run_id` assignment with `claim_active_run(run_id)`, every bare `_active_session_running()` call with `active_session_running()`, and the startup hook's direct `_MAIN_LOOP = ...` assignment with `set_main_loop(...)`.

- [ ] **Step 4: Run the baseline tests again to verify the extraction is behavior-preserving**

Run: `cd backend && venv/bin/pytest tests/web/test_run_endpoint.py tests/web/test_ws_auth.py tests/web/test_runner_session_lock.py -v`
Expected: PASS — same pass count as Step 1, proving no behavior changed.

- [ ] **Step 5: Run the full web test directory to catch anything else importing the moved names directly**

Run: `cd backend && venv/bin/pytest tests/web/ -v`
Expected: PASS. If anything imports `app_module.RUNS`/`app_module._ACTIVE_RUN_ID` directly (e.g. a test that monkeypatches `app_module._ACTIVE_RUN_ID`), update that test's import/monkeypatch target to `run_state` instead — this is a mechanical rename, not a behavior change.

- [ ] **Step 6: Commit**

```bash
git add dealercenter_agent/web/run_state.py dealercenter_agent/web/app.py
git commit -m "extract RunState/RUNS/_broadcast into run_state.py to avoid a circular import for Flowhub Live Run"
```

---

## Task 7: Scheduler tick integration — `IntegrationWorkflowSchedule` firing

**Files:**
- Create: `dealercenter_agent/integrations/workflow_schedule_tick.py`
- Modify: `dealercenter_agent/integrations/jobs.py`
- Modify: `scripts/run_scheduler_tick.py`
- Test: `tests/integrations/test_workflow_schedule_tick.py`, `tests/integrations/test_jobs.py`

**Interfaces:**
- Consumes: `next_fire_time` from `dealercenter_agent/scheduler/cron.py` (pre-existing); `IntegrationWorkflow`/`IntegrationWorkflowSchedule`/`IntegrationRun` (Task 1); `get_flowhub_run_queue` (pre-existing); `FlowhubLoginTool`/`FlowhubAccountingReportTool`/`FlowhubCategorySalesDownloadTool` (Tasks 3, 4); `deliver_workflow_webhook` (Task 5).
- Produces: `run_due_integration_workflow_schedules(now: datetime | None = None) -> list[int]` (returns fired schedule ids); `process_integration_workflow_run(integration_run_id: int) -> None` (new RQ job function). Task 8's live runner reuses the same orchestration order (Login → AccountingReport → CategorySalesDownload → deliver_workflow_webhook) but does NOT call this job function directly — see Task 8.

- [ ] **Step 1: Write the failing test for the tick function**

```python
# tests/integrations/test_workflow_schedule_tick.py
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.db.models import Base, Integration, IntegrationWorkflow, IntegrationWorkflowSchedule
from dealercenter_agent.integrations import workflow_schedule_tick as tick_module


@pytest.fixture
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(tick_module, "_SESSION_FACTORY", factory)
    return factory


@pytest.fixture
def due_schedule(session_factory):
    with session_factory() as session:
        integration = Integration(tenant_id=5, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        workflow = IntegrationWorkflow(
            integration_id=integration.id, workflow_key="accounting_rec", display_name="Accounting (Rec)",
            report_type="REC", store_name="Strawberry Fields - DTC", webhook_url="https://hook.example.com/x", is_active=True,
        )
        session.add(workflow)
        session.flush()
        schedule = IntegrationWorkflowSchedule(
            integration_workflow_id=workflow.id, frequency_unit="DAY", time_of_day="06:00",
            timezone="UTC", is_active=True, next_run_at=datetime(2026, 12, 23, 6, 0, 0),
        )
        session.add(schedule)
        session.commit()
        return schedule.id, workflow.id, integration.tenant_id


def test_due_schedule_fires_enqueues_and_computes_date(monkeypatch, session_factory, due_schedule):
    schedule_id, workflow_id, tenant_id = due_schedule
    enqueued = []
    monkeypatch.setattr(tick_module, "get_flowhub_run_queue", lambda tid: type("Q", (), {"enqueue": lambda self, fn, run_id: enqueued.append((tid, fn, run_id))})())

    fired = tick_module.run_due_integration_workflow_schedules(now=datetime(2026, 12, 23, 6, 30, 0))

    assert fired == [schedule_id]
    assert len(enqueued) == 1
    assert enqueued[0][0] == tenant_id
    assert enqueued[0][1] is tick_module.process_integration_workflow_run

    with session_factory() as session:
        from dealercenter_agent.db.models import IntegrationRun
        run = session.scalars(select(IntegrationRun).where(IntegrationRun.integration_workflow_id == workflow_id)).first()
        assert run is not None
        assert run.status == "running"


def test_not_yet_due_schedule_does_not_fire(monkeypatch, session_factory, due_schedule):
    fired = tick_module.run_due_integration_workflow_schedules(now=datetime(2026, 12, 23, 5, 0, 0))
    assert fired == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/integrations/test_workflow_schedule_tick.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'dealercenter_agent.integrations.workflow_schedule_tick'`

- [ ] **Step 3: Implement `run_due_integration_workflow_schedules` in `dealercenter_agent/integrations/workflow_schedule_tick.py`**

Mirror `scheduler/tick.py`'s `run_due_schedulers` structure exactly: an initial scan for due ids, then per-id `SELECT ... FOR UPDATE SKIP LOCKED` re-check and claim. On a successfully claimed, still-due schedule: compute `report_date = (now - timedelta(days=2)).date().isoformat()` (not stored anywhere — only the created `IntegrationRun` needs it, and that's recomputed by the job itself from `now` at execution time, so don't try to thread `report_date` through the queue — see Step 3 detail below), create an `IntegrationRun(integration_id=workflow.integration_id, status="running", integration_workflow_id=workflow.id)`, commit, `enqueue(process_integration_workflow_run, run.id)` on `get_flowhub_run_queue(workflow.integration.tenant_id)` (join through `Integration` to get `tenant_id` — `IntegrationWorkflow` has no `tenant_id` column of its own), update `schedule.last_run_at = now` and recompute `schedule.next_run_at` via `next_fire_time(schedule.frequency_unit, schedule.time_of_day, schedule.day_of_week, schedule.day_of_month, after=now, tz_name=schedule.timezone)`.

**Builder's call**: the `report_date` ("today - 2 days") is computed fresh inside `process_integration_workflow_run` itself from the real wall-clock time at job-execution time, not passed through the queue from the tick — a job can sit queued for a few minutes before a worker picks it up, and recomputing from "now" at execution keeps the semantics exactly "two days before whenever this actually runs" rather than "two days before whenever it was scheduled," matching the design doc's stated computation without needing a third timestamp threaded through `IntegrationRun`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/integrations/test_workflow_schedule_tick.py -v`
Expected: PASS

- [ ] **Step 5: Write the failing test for the job function**

```python
# tests/integrations/test_jobs.py (append)
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.db.models import Base, Integration, IntegrationRun, IntegrationWorkflow
from dealercenter_agent.integrations import jobs as jobs_module
from dealercenter_agent.tools.base import ToolResult, ToolStatus


@pytest.fixture
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(jobs_module, "_SESSION_FACTORY", factory)
    return factory


def test_process_integration_workflow_run_runs_tools_and_delivers_webhook(monkeypatch, session_factory):
    with session_factory() as session:
        integration = Integration(tenant_id=1, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        workflow = IntegrationWorkflow(
            integration_id=integration.id, workflow_key="accounting_rec", display_name="d",
            report_type="REC", store_name="Strawberry Fields - DTC", webhook_url="https://hook.example.com/x", is_active=True,
        )
        session.add(workflow)
        session.flush()
        run = IntegrationRun(integration_id=integration.id, status="running", integration_workflow_id=workflow.id)
        session.add(run)
        session.commit()
        run_id = run.id

    monkeypatch.setattr(jobs_module, "create_playwright_driver", lambda **kw: _FakeDriverCtx())
    monkeypatch.setattr(jobs_module.FlowhubLoginTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={}))
    monkeypatch.setattr(jobs_module.FlowhubAccountingReportTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={"date": "2026-12-21", "CASH": 1.0, "DEBIT": 0.0, "AEROPAY": 1.0}))
    monkeypatch.setattr(jobs_module.FlowhubCategorySalesDownloadTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={"filename": "r.csv", "csv_bytes": b"a,b\n"}))
    delivered_calls = []
    monkeypatch.setattr(jobs_module, "deliver_workflow_webhook", lambda *a, **kw: (delivered_calls.append((a, kw)) or (True, 200)))

    jobs_module.process_integration_workflow_run(run_id)

    with session_factory() as session:
        finished = session.get(IntegrationRun, run_id)
        assert finished.status == "success"
        assert finished.webhook_delivered is True
        assert finished.webhook_response_status == 200
    assert len(delivered_calls) == 1


class _FakeDriverCtx:
    def __enter__(self):
        return object()

    def __exit__(self, *a):
        return False
```

- [ ] **Step 6: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/integrations/test_jobs.py -k workflow_run -v`
Expected: FAIL — `AttributeError: module 'dealercenter_agent.integrations.jobs' has no attribute 'process_integration_workflow_run'`

- [ ] **Step 7: Implement `process_integration_workflow_run` in `dealercenter_agent/integrations/jobs.py`**

Follow `process_integration_run`'s existing structure (load run/integration/credential/auth-session in one `_SESSION_FACTORY()` block, run the browser session outside any open DB session, write results back in a second `_SESSION_FACTORY()` block). Additionally load the `IntegrationWorkflow` via `run.integration_workflow_id`. Inside the browser session: run `FlowhubLoginTool` → `FlowhubAccountingReportTool(date=report_date, store_name=workflow.store_name, report_type=workflow.report_type)` → `FlowhubCategorySalesDownloadTool(same kwargs)`, each wrapped so a `StepFailure` from any one stops the chain and is recorded as that run's `failure_reason` (same `except StepFailure` pattern `process_integration_run` already uses). `report_date = (datetime.utcnow() - timedelta(days=2)).date().isoformat()`, computed inside this function per Step 3's builder's call. On success, call `deliver_workflow_webhook(workflow.webhook_url, workflow.encrypted_webhook_secret, fields={"date": report_date, "CASH": accounting_result.data["CASH"], "DEBIT": accounting_result.data["DEBIT"], "AEROPAY": accounting_result.data["AEROPAY"]}, file_name=csv_result.data["filename"], file_bytes=csv_result.data["csv_bytes"])`, write `run.webhook_delivered`/`run.webhook_response_status` from its return. Log two `IntegrationRunStep` rows (`step_order=2` for the accounting tool, `step_order=3` for the CSV tool, continuing after login's `step_order=1`) — for the CSV tool's step, `output_json` must be `{"filename": ..., "csv_bytes_length": len(csv_bytes)}`, never the raw bytes (JSON column; Task 4's note).

- [ ] **Step 8: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/integrations/test_jobs.py -v`
Expected: PASS (both the new test and every pre-existing test in this file)

- [ ] **Step 9: Wire the new tick into the polling script**

Modify `scripts/run_scheduler_tick.py`: add `from dealercenter_agent.integrations.workflow_schedule_tick import run_due_integration_workflow_schedules` and call it alongside `run_due_schedulers()` inside the existing `while True` loop, logging its fired ids the same way.

- [ ] **Step 10: Commit**

```bash
git add dealercenter_agent/integrations/workflow_schedule_tick.py dealercenter_agent/integrations/jobs.py scripts/run_scheduler_tick.py tests/integrations/test_workflow_schedule_tick.py tests/integrations/test_jobs.py
git commit -m "fire IntegrationWorkflowSchedule rows from the scheduler tick"
```

---

## Task 8: Live Run generalization — backend

**Files:**
- Create: `dealercenter_agent/integrations/live_runner.py`
- Modify: `dealercenter_agent/queue/session_lock.py`
- Modify: `dealercenter_agent/web/integrations_flowhub.py`
- Test: `tests/integrations/test_live_runner.py`, `tests/web/test_integrations_flowhub_router.py`

**Interfaces:**
- Consumes: `run_state.RUNS`/`RunState`/`active_session_running`/`claim_active_run`/`_broadcast` (Task 6); `FlowhubLoginTool`/`FlowhubAccountingReportTool`/`FlowhubCategorySalesDownloadTool` (Tasks 3, 4); `deliver_workflow_webhook` (Task 5); `web/runner.py`'s `_start_screencast`/`_run_step`/`_interactive_loop` (pre-existing, unchanged); `IntegrationWorkflow` (Task 1).
- Produces: `try_acquire_session_lock(lock_key: str | None = None) -> str | None` and `release_session_lock(token: str, lock_key: str | None = None) -> None` (both now accept an optional override, defaulting to the existing module-level `LOCK_KEY` so every current caller is unaffected); `run_flowhub_pipeline(*, run_id: int, date: str, store_name: str, report_type: str, tenant_id: int, username: str, password: str, webhook_url: str, encrypted_webhook_secret: str | None, emit, commands, stop_event) -> None`; `POST /integrations/flowhub/live-run` endpoint returning `{"run_id": "<ws_run_id>"}` (the hex string `RUNS` key, NOT the `IntegrationRun.id` — name it `ws_run_id` internally to avoid confusing the two).

- [ ] **Step 1: Write the failing test for the session-lock parameterization**

```python
# tests/queue/test_session_lock.py (append, or create if absent)
from dealercenter_agent.queue import session_lock


def test_try_acquire_with_explicit_lock_key_does_not_touch_default_key(monkeypatch):
    calls = []

    class _FakeRedis:
        def set(self, key, token, nx, ex):
            calls.append(key)
            return True

    monkeypatch.setattr(session_lock, "get_redis_connection", lambda: _FakeRedis())
    token = session_lock.try_acquire_session_lock(lock_key="dealercenter_agent:flowhub_tenant_7")
    assert token is not None
    assert calls == ["dealercenter_agent:flowhub_tenant_7"]


def test_try_acquire_with_no_lock_key_uses_default(monkeypatch):
    calls = []

    class _FakeRedis:
        def set(self, key, token, nx, ex):
            calls.append(key)
            return True

    monkeypatch.setattr(session_lock, "get_redis_connection", lambda: _FakeRedis())
    session_lock.try_acquire_session_lock()
    assert calls == [session_lock.LOCK_KEY]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/queue/test_session_lock.py -v`
Expected: FAIL — `TypeError: try_acquire_session_lock() got an unexpected keyword argument 'lock_key'`

- [ ] **Step 3: Add the optional `lock_key` parameter to both functions in `dealercenter_agent/queue/session_lock.py`**

```python
def try_acquire_session_lock(lock_key: str | None = None) -> str | None:
    key = lock_key or LOCK_KEY
    token = uuid.uuid4().hex
    redis = get_redis_connection()
    acquired = redis.set(key, token, nx=True, ex=LOCK_TTL_SECONDS)
    ...  # same body, using `key` instead of the module-level LOCK_KEY

def release_session_lock(token: str, lock_key: str | None = None) -> None:
    key = lock_key or LOCK_KEY
    ...  # same body, using `key` instead of LOCK_KEY
```

`release_all_held_locks` keeps calling `release_session_lock(token)` with no `lock_key` — it only knows about tokens this process holds for the *default* key's own callers (DealerCenter's pipeline); Flowhub's live runner is responsible for releasing its own per-tenant lock in its own `finally` block (Step 6 below), not via this shutdown hook. Note this scope limitation in a comment at `release_all_held_locks`'s call site in this task, since a future change extending Flowhub Live Run to also register with `release_all_held_locks` is out of scope here.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/queue/test_session_lock.py -v`
Expected: PASS

- [ ] **Step 5: Write the failing test for `run_flowhub_pipeline`**

```python
# tests/integrations/test_live_runner.py
import queue
import threading

import pytest

from dealercenter_agent.integrations import live_runner as live_runner_module
from dealercenter_agent.tools.base import ToolResult, ToolStatus


def _collect_emit():
    events = []
    return events, events.append


def test_refuses_to_start_when_session_lock_is_held(monkeypatch):
    monkeypatch.setattr(live_runner_module, "try_acquire_session_lock", lambda lock_key=None: None)
    events, emit = _collect_emit()

    live_runner_module.run_flowhub_pipeline(
        run_id=1, date="2026-12-21", store_name="X", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=threading.Event(),
    )

    assert any(e.get("type") == "done" for e in events)


def test_runs_tool_chain_and_delivers_webhook_then_enters_interactive_loop(monkeypatch):
    monkeypatch.setattr(live_runner_module, "try_acquire_session_lock", lambda lock_key=None: "tok")
    monkeypatch.setattr(live_runner_module, "release_session_lock", lambda token, lock_key=None: None)
    monkeypatch.setattr(live_runner_module, "create_playwright_driver", lambda **kw: _FakeDriverCtx())
    monkeypatch.setattr(live_runner_module, "_start_screencast", lambda page, emit: "fake_cdp")
    monkeypatch.setattr(live_runner_module.FlowhubLoginTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={}))
    monkeypatch.setattr(live_runner_module.FlowhubAccountingReportTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={"date": "2026-12-21", "CASH": 1.0, "DEBIT": 0.0, "AEROPAY": 1.0}))
    monkeypatch.setattr(live_runner_module.FlowhubCategorySalesDownloadTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={"filename": "r.csv", "csv_bytes": b"a\n"}))
    delivered_calls = []
    monkeypatch.setattr(live_runner_module, "deliver_workflow_webhook", lambda *a, **kw: (delivered_calls.append((a, kw)) or (True, 200)))
    loop_calls = []
    monkeypatch.setattr(live_runner_module, "_interactive_loop", lambda *a, **kw: loop_calls.append((a, kw)))

    events, emit = _collect_emit()
    stop_event = threading.Event()
    stop_event.set()  # interactive loop is faked out, but keep this realistic

    live_runner_module.run_flowhub_pipeline(
        run_id=1, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=stop_event,
    )

    assert len(delivered_calls) == 1
    assert len(loop_calls) == 1


class _FakeDriverCtx:
    def __enter__(self):
        class _Driver:
            page = object()
        return _Driver()

    def __exit__(self, *a):
        return False
```

- [ ] **Step 6: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/integrations/test_live_runner.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 7: Implement `run_flowhub_pipeline` in `dealercenter_agent/integrations/live_runner.py`**

```python
from datetime import datetime

from ..automation.playwright_driver import create_playwright_driver
from ..queue.session_lock import release_session_lock, try_acquire_session_lock
from ..tools.flowhub_accounting_report_tool import FlowhubAccountingReportTool
from ..tools.flowhub_category_sales_download_tool import FlowhubCategorySalesDownloadTool
from ..tools.flowhub_login_tool import FlowhubLoginTool
from ..web.runner import _interactive_loop, _run_step, _start_screencast
from .webhook_delivery import deliver_workflow_webhook


def run_flowhub_pipeline(
    *, run_id: int, date: str, store_name: str, report_type: str, tenant_id: int,
    username: str, password: str,
    webhook_url: str, encrypted_webhook_secret: str | None,
    emit, commands, stop_event,
) -> None:
    """username/password are already-resolved plaintext credentials for
    this tenant's Flowhub integration — the caller (the live-run
    endpoint, Step 11) decrypts them before spawning this function,
    matching how run_pipeline itself is always handed already-resolved
    values rather than querying the DB from inside the pipeline
    thread."""
    lock_key = f"dealercenter_agent:flowhub_tenant_{tenant_id}"
    lock_token = try_acquire_session_lock(lock_key=lock_key)
    if lock_token is None:
        emit({"type": "log", "tool": "SessionLock", "status": "failed", "reason": "another Flowhub session for this organization is already active"})
        emit({"type": "done"})
        return

    try:
        with create_playwright_driver(headless=True) as driver:
            cdp = _start_screencast(driver.page, emit)

            login_result = _run_step(emit, "FlowhubLoginTool", lambda: FlowhubLoginTool().run(driver, username=username, password=password))
            if login_result is None:
                emit({"type": "done"})
                return

            accounting_result = _run_step(
                emit, "FlowhubAccountingReportTool",
                lambda: FlowhubAccountingReportTool().run(driver, date=date, store_name=store_name, report_type=report_type),
            )
            csv_result = _run_step(
                emit, "FlowhubCategorySalesDownloadTool",
                lambda: FlowhubCategorySalesDownloadTool().run(driver, date=date, store_name=store_name, report_type=report_type),
            )

            if accounting_result is not None and csv_result is not None:
                delivered, status = deliver_workflow_webhook(
                    webhook_url, encrypted_webhook_secret,
                    fields={"date": accounting_result.data["date"], "CASH": accounting_result.data["CASH"], "DEBIT": accounting_result.data["DEBIT"], "AEROPAY": accounting_result.data["AEROPAY"]},
                    file_name=csv_result.data["filename"], file_bytes=csv_result.data["csv_bytes"],
                )
                emit({"type": "log", "tool": "WebhookDelivery", "status": "success" if delivered else "failed", "data": {"response_status": status}})

            _interactive_loop(cdp, emit, commands, stop_event)
    finally:
        release_session_lock(lock_token, lock_key=lock_key)
```

- [ ] **Step 8: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/integrations/test_live_runner.py -v`
Expected: PASS

- [ ] **Step 9: Write the failing test for the new endpoint**

Add to `tests/web/test_integrations_flowhub_router.py`, following that file's existing `db_session`/`app`/`client`/`_acting_as` fixture pattern:

```python
def test_live_run_404s_when_no_matching_workflow_configured(client, db_session):
    admin = _make_admin(db_session, tenant_id=_make_tenant(db_session).id)
    _acting_as(app, admin)
    response = client.post("/integrations/flowhub/live-run", json={"date": "2026-12-21", "store_name": "X", "report_type": "REC"})
    assert response.status_code == 404


def test_live_run_starts_a_thread_and_returns_a_run_id(client, db_session, monkeypatch):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    workflow = IntegrationWorkflow(
        integration_id=integration.id, workflow_key="accounting_rec", display_name="d",
        report_type="REC", store_name="X", webhook_url="https://hook.example.com/x", is_active=True,
    )
    db_session.add(workflow)
    db_session.commit()

    _acting_as(app, admin)
    started = []
    monkeypatch.setattr("dealercenter_agent.web.integrations_flowhub.threading.Thread", lambda target, kwargs, daemon: started.append(kwargs) or _NoopThread())

    response = client.post("/integrations/flowhub/live-run", json={"date": "2026-12-21", "store_name": "X", "report_type": "REC"})

    assert response.status_code == 200
    assert "run_id" in response.json()
    assert started[0]["report_type"] == "REC"


class _NoopThread:
    def start(self):
        pass
```

- [ ] **Step 10: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/web/test_integrations_flowhub_router.py -k live_run -v`
Expected: FAIL — 404 for a route that doesn't exist yet (or `AttributeError` on the monkeypatch target)

- [ ] **Step 11: Implement `POST /integrations/flowhub/live-run` in `dealercenter_agent/web/integrations_flowhub.py`**

```python
import threading
import uuid

from ..integrations.live_runner import run_flowhub_pipeline
from ..web.run_state import RUNS, RunState, _broadcast, active_session_running, claim_active_run

WORKFLOW_KEY_BY_REPORT_TYPE = {"REC": "accounting_rec", "MED": "accounting_med"}


class FlowhubLiveRunRequest(BaseModel):
    date: str
    store_name: str
    report_type: str


class FlowhubLiveRunResponse(BaseModel):
    run_id: str


@router.post("/integrations/flowhub/live-run", response_model=FlowhubLiveRunResponse)
def flowhub_live_run(body: FlowhubLiveRunRequest, actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    if active_session_running():
        raise HTTPException(409, "A session is already active — close it before starting another.")

    workflow_key = WORKFLOW_KEY_BY_REPORT_TYPE.get(body.report_type)
    if workflow_key is None:
        raise HTTPException(422, "report_type must be REC or MED")

    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        workflow = (
            session.scalars(
                select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id, IntegrationWorkflow.workflow_key == workflow_key)
            ).first()
            if integration
            else None
        )
        if workflow is None:
            raise HTTPException(404, f"No Flowhub workflow configured for {body.report_type.title()} — set one up on the Integrations page first")

        cred = session.scalars(select(IntegrationCredential).where(IntegrationCredential.integration_id == integration.id)).first()
        if cred is None:
            raise HTTPException(400, "Flowhub credentials are not configured for this organization")
        username, password = cred.username, decrypt_secret(cred.encrypted_password)
        webhook_url, encrypted_secret = workflow.webhook_url, workflow.encrypted_webhook_secret

        run = IntegrationRun(integration_id=integration.id, status="running", integration_workflow_id=workflow.id)
        session.add(run)
        session.commit()
        session.refresh(run)
        integration_run_id = run.id

    ws_run_id = uuid.uuid4().hex
    claim_active_run(ws_run_id)
    state = RunState()
    RUNS[ws_run_id] = state

    thread = threading.Thread(
        target=run_flowhub_pipeline,
        kwargs=dict(
            run_id=integration_run_id, date=body.date, store_name=body.store_name, report_type=body.report_type,
            tenant_id=tenant_id, username=username, password=password,
            webhook_url=webhook_url, encrypted_webhook_secret=encrypted_secret,
            emit=lambda payload: _broadcast(ws_run_id, payload), commands=state.commands, stop_event=state.stop_event,
        ),
        daemon=True,
    )
    thread.start()
    return FlowhubLiveRunResponse(run_id=ws_run_id)
```

Add the needed imports (`decrypt_secret`, `IntegrationWorkflow`) to this file's existing import block.

- [ ] **Step 12: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/web/test_integrations_flowhub_router.py -v`
Expected: PASS (this task's new tests and every pre-existing test in this file)

- [ ] **Step 13: Commit**

```bash
git add dealercenter_agent/integrations/live_runner.py dealercenter_agent/queue/session_lock.py dealercenter_agent/web/integrations_flowhub.py tests/queue/test_session_lock.py tests/integrations/test_live_runner.py tests/web/test_integrations_flowhub_router.py
git commit -m "add Flowhub Live Run: per-tenant session lock, pipeline runner, live-run endpoint"
```

---

## Task 9: `IntegrationWorkflow`/`IntegrationWorkflowSchedule` CRUD endpoints

**Files:**
- Modify: `dealercenter_agent/web/integrations_flowhub.py`
- Test: `tests/web/test_integrations_flowhub_router.py`

**Interfaces:**
- Produces: `GET /integrations/flowhub/workflows` (list, tenant-scoped), `PUT /integrations/flowhub/workflows/{workflow_key}` (upsert `webhook_url`/`signing_secret`/`store_name` for `"accounting_rec"` or `"accounting_med"` — `report_type` is implied by `workflow_key`, not client-supplied, so the two can never disagree), `PUT /integrations/flowhub/workflows/{workflow_key}/schedule` (upsert the schedule row). Consumed by Task 10 (frontend).

- [ ] **Step 1: Write the failing tests**

```python
# tests/web/test_integrations_flowhub_router.py (append)
def test_workflow_upsert_creates_then_updates(client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)

    create = client.put(
        "/integrations/flowhub/workflows/accounting_rec",
        json={"store_name": "Strawberry Fields - DTC", "webhook_url": "https://hook.example.com/a"},
    )
    assert create.status_code == 200

    listed = client.get("/integrations/flowhub/workflows").json()
    assert listed[0]["workflow_key"] == "accounting_rec"
    assert listed[0]["report_type"] == "REC"

    update = client.put(
        "/integrations/flowhub/workflows/accounting_rec",
        json={"store_name": "Strawberry Fields - DTC", "webhook_url": "https://hook.example.com/b", "signing_secret": "s3cret"},
    )
    assert update.status_code == 200
    listed2 = client.get("/integrations/flowhub/workflows").json()
    assert listed2[0]["webhook_url"] == "https://hook.example.com/b"


def test_workflow_upsert_rejects_unknown_workflow_key(client, db_session):
    admin = _make_admin(db_session, tenant_id=_make_tenant(db_session).id)
    _acting_as(app, admin)
    response = client.put("/integrations/flowhub/workflows/not_a_real_key", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    assert response.status_code == 422


def test_schedule_upsert_sets_next_run_at(client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_med", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})

    response = client.put(
        "/integrations/flowhub/workflows/accounting_med/schedule",
        json={"frequency_unit": "DAY", "time_of_day": "06:00", "timezone": "America/Denver"},
    )
    assert response.status_code == 200
    assert response.json()["next_run_at"] is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && venv/bin/pytest tests/web/test_integrations_flowhub_router.py -k "workflow_upsert or schedule_upsert" -v`
Expected: FAIL — 404 for routes that don't exist yet

- [ ] **Step 3: Implement the three endpoints in `dealercenter_agent/web/integrations_flowhub.py`**

```python
WORKFLOW_KEYS = {"accounting_rec": "REC", "accounting_med": "MED"}
WORKFLOW_DISPLAY_NAMES = {"accounting_rec": "Accounting (Rec)", "accounting_med": "Accounting (Med)"}


class FlowhubWorkflowUpsertRequest(BaseModel):
    store_name: str
    webhook_url: str
    signing_secret: str | None = None


class FlowhubWorkflowScheduleUpsertRequest(BaseModel):
    frequency_unit: str
    time_of_day: str
    day_of_week: int | None = None
    day_of_month: int | None = None
    timezone: str = "UTC"


@router.get("/integrations/flowhub/workflows")
def flowhub_list_workflows(actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        if integration is None:
            return []
        workflows = session.scalars(select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id)).all()
        return [
            {"workflow_key": w.workflow_key, "display_name": w.display_name, "report_type": w.report_type, "store_name": w.store_name, "webhook_url": w.webhook_url, "is_active": w.is_active}
            for w in workflows
        ]


@router.put("/integrations/flowhub/workflows/{workflow_key}")
def flowhub_upsert_workflow(workflow_key: str, body: FlowhubWorkflowUpsertRequest, actor: User = Depends(require_admin_or_above)):
    if workflow_key not in WORKFLOW_KEYS:
        raise HTTPException(422, f"workflow_key must be one of {sorted(WORKFLOW_KEYS)}")
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = _get_or_create_integration(session, tenant_id)
        workflow = session.scalars(
            select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id, IntegrationWorkflow.workflow_key == workflow_key)
        ).first()
        encrypted_secret = encrypt_secret(body.signing_secret) if body.signing_secret else None
        if workflow is None:
            workflow = IntegrationWorkflow(
                integration_id=integration.id, workflow_key=workflow_key, display_name=WORKFLOW_DISPLAY_NAMES[workflow_key],
                report_type=WORKFLOW_KEYS[workflow_key], store_name=body.store_name, webhook_url=body.webhook_url,
                encrypted_webhook_secret=encrypted_secret, is_active=True,
            )
            session.add(workflow)
        else:
            workflow.store_name = body.store_name
            workflow.webhook_url = body.webhook_url
            if body.signing_secret:
                workflow.encrypted_webhook_secret = encrypted_secret
        session.commit()
    return {"workflow_key": workflow_key}


@router.put("/integrations/flowhub/workflows/{workflow_key}/schedule")
def flowhub_upsert_workflow_schedule(workflow_key: str, body: FlowhubWorkflowScheduleUpsertRequest, actor: User = Depends(require_admin_or_above)):
    if workflow_key not in WORKFLOW_KEYS:
        raise HTTPException(422, f"workflow_key must be one of {sorted(WORKFLOW_KEYS)}")
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        workflow = (
            session.scalars(select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id, IntegrationWorkflow.workflow_key == workflow_key)).first()
            if integration
            else None
        )
        if workflow is None:
            raise HTTPException(404, "Configure this workflow's webhook before setting a schedule")

        schedule = session.scalars(select(IntegrationWorkflowSchedule).where(IntegrationWorkflowSchedule.integration_workflow_id == workflow.id)).first()
        now = datetime.utcnow()
        next_run_at = next_fire_time(body.frequency_unit, body.time_of_day, body.day_of_week, body.day_of_month, after=now, tz_name=body.timezone)
        if schedule is None:
            schedule = IntegrationWorkflowSchedule(
                integration_workflow_id=workflow.id, frequency_unit=body.frequency_unit, time_of_day=body.time_of_day,
                day_of_week=body.day_of_week, day_of_month=body.day_of_month, timezone=body.timezone,
                next_run_at=next_run_at, is_active=True,
            )
            session.add(schedule)
        else:
            schedule.frequency_unit = body.frequency_unit
            schedule.time_of_day = body.time_of_day
            schedule.day_of_week = body.day_of_week
            schedule.day_of_month = body.day_of_month
            schedule.timezone = body.timezone
            schedule.next_run_at = next_run_at
        session.commit()
        return {"next_run_at": next_run_at.isoformat()}
```

Add `from datetime import datetime`, `from ..scheduler.cron import next_fire_time`, and `IntegrationWorkflow`/`IntegrationWorkflowSchedule` to this file's existing import block.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && venv/bin/pytest tests/web/test_integrations_flowhub_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add dealercenter_agent/web/integrations_flowhub.py tests/web/test_integrations_flowhub_router.py
git commit -m "add IntegrationWorkflow/IntegrationWorkflowSchedule CRUD endpoints"
```

---

## Task 10: Frontend — workflow configuration on the Integrations page

**Files:**
- Modify: `frontend/src/pages/IntegrationsPage.tsx`
- Modify: `frontend/src/pages/IntegrationsPage.test.tsx`

**Interfaces:**
- Consumes: `GET/PUT /integrations/flowhub/workflows`, `PUT /integrations/flowhub/workflows/{key}/schedule` (Task 9).

- [ ] **Step 1: Write the failing test**

```tsx
// IntegrationsPage.test.tsx (append, following this file's existing authFetch-mocking pattern)
it('lets an admin configure the accounting_rec workflow webhook and schedule', async () => {
  // mock GET /integrations/flowhub/workflows to return [] initially, then
  // the saved row after a PUT; assert the form renders two workflow
  // sections (Rec, Med), each with store name / webhook URL / signing
  // secret fields and a Save button, and a schedule sub-form (frequency,
  // time of day, timezone) that PUTs to the /schedule endpoint on submit.
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && npm test -- IntegrationsPage -t "accounting_rec"`
Expected: FAIL — no such UI exists yet

- [ ] **Step 3: Add a "Report Workflows" section to the Flowhub tile in `IntegrationsPage.tsx`**

Follow the exact state/handler pattern already used for `flowhubWebhookUrl`/`handleFlowhubWebhookSubmit` (lines ~97-263): two repeated blocks (one per `workflow_key`), each with its own `useState` for `storeName`/`webhookUrl`/`signingSecret`/`saved`, loaded via a new `loadFlowhubWorkflows` (parallel to `loadFlowhubStatus`) calling `GET /integrations/flowhub/workflows`, and a submit handler PUTting to `/integrations/flowhub/workflows/{key}`. Below each workflow's fields, a small schedule form (frequency unit select, time-of-day input, timezone input) PUTting to `/integrations/flowhub/workflows/{key}/schedule` on submit.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd frontend && npm test -- IntegrationsPage`
Expected: PASS

- [ ] **Step 5: Start the dev server and manually verify in a browser**

Confirm both workflow sections render under the Flowhub tile, saving a webhook URL persists across a page reload (re-fetches from `GET /integrations/flowhub/workflows`), and an invalid `workflow_key` is never constructible from the UI (only the two known keys ever appear).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/IntegrationsPage.tsx frontend/src/pages/IntegrationsPage.test.tsx
git commit -m "add report-workflow webhook and schedule configuration to the Integrations page"
```

---

## Task 11: Frontend — Flowhub mode on the Live Run page

**Files:**
- Modify: `dealercenter_agent/web/static/index.html`

**Interfaces:**
- Consumes: `POST /integrations/flowhub/live-run` (Task 8), the existing `/ws/{run_id}` WebSocket wiring (`wireSocket(run_id)`, unchanged).

This page is plain HTML/vanilla JS (confirmed — not a React/TSX component), so this task has no automated test; verify manually per the steps below, consistent with "For UI or frontend changes... test the golden path... in a browser."

- [ ] **Step 1: Add an app selector and a Flowhub parameter form**

Above the existing `#run-form`, add a two-option toggle ("DealerCenter" / "Flowhub"). Add a second form, `#flowhub-run-form` (hidden by default, shown when "Flowhub" is selected and `#run-form` is hidden): a `date` input, a `store_name` text input (default value `"Strawberry Fields - DTC"` — the only store asked for today, per the design doc), and a `report_type` select (`Rec`/`Med`).

- [ ] **Step 2: Wire its submit handler to `POST /integrations/flowhub/live-run`**

Mirror the existing `form.addEventListener('submit', ...)` block (around line 465) but POST JSON (`Content-Type: application/json`) instead of `FormData`, to `/integrations/flowhub/live-run` with `{date, store_name, report_type}`. On success, call the existing `wireSocket(run_id)` unchanged — the screencast/log panel on the right needs no changes at all, since it already only knows about generic `frame`/`log`/`done`/`interactive_ready` message types.

- [ ] **Step 3: Start the dev server and manually verify end-to-end**

Run: (use the backend dev-server launch command already documented in this repo's README/deployment docs)
Verify: selecting "Flowhub," filling the form, and submitting shows a live screencast of the real login → Accounting → Category Sales flow in the same right-hand panel DealerCenter's Live Run already uses, and that a 404 (no workflow configured) or 409 (session already active) from the endpoint surfaces as a visible error rather than a silent failure.

- [ ] **Step 4: Commit**

```bash
git add dealercenter_agent/web/static/index.html
git commit -m "add a Flowhub mode to the Live Run page"
```

---

## Final checks (after Task 11)

- [ ] Run the full backend suite: `cd backend && venv/bin/pytest`
Expected: PASS, zero failures, zero new warnings.
- [ ] Run the full frontend suite: `cd frontend && npm test`
Expected: PASS.
- [ ] Confirm `alembic upgrade head` is idempotent (`alembic upgrade head` a second time does nothing and errors on nothing).
