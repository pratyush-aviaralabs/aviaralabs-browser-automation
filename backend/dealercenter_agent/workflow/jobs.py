"""RQ job: runs the CostAdd pipeline (Login -> Search -> CostAdd ->
Verify -> FileUpload -> Verify) against one invoice, headless — no
screencast, no interactive loop, no live WebSocket. Confirmed required
(2026-11-18): this is phase 2/3's queued bulk-run feature, processing
one invoice at a time (SimpleWorker, same reasoning as ingestion's
worker) instead of a human clicking Run on the Live Run page per
invoice.

There's no human watching a headless job, so MFA goes through the
connected Gmail inbox only (GmailMfaCodeProvider) — no manual fallback
exists here. If Gmail isn't connected, or doesn't produce a code in
time, the job fails fast with a clear reason pointing at the
Integrations page rather than hanging forever waiting for a code
nobody can supply."""

import signal
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from ..automation.gmail_mfa import GmailMfaCodeProvider
from ..automation.playwright_driver import HardDeadlineExceeded, create_playwright_driver
from ..config import DBConfig
from ..db.dealer_credentials import get_dealercenter_credentials
from ..db.engine import get_session_factory
from ..db.models import Invoice, ToolRun, Workflow, WorkflowRun, WorkflowStep
from ..ingestion import status as s
from ..ingestion.callback import notify_dealercenter_result
from ..queue.session_lock import release_session_lock, try_acquire_session_lock
from ..tools.base import StepFailure, ToolStatus
from ..tools.cost_add_tool import CostAddTool
from ..tools.file_upload_tool import FileUploadTool
from ..tools.login_tool import LoginTool
from ..tools.search_invoice_tool import SearchInvoiceTool
from ..tools.verify_cost_add_tool import VerifyCostAddTool
from ..tools.verify_file_upload_tool import VerifyFileUploadTool
from ..web.runner import MAX_SAVE_ATTEMPTS, _load_saved_state
from .failure_classifier import classify_failure

# Confirmed live (2026-11-18): building a fresh session_factory() per
# job call forces a cold TCP+TLS reconnect to Supabase every time
# (~4s) — see ingestion/jobs.py for the full story. Built once per
# worker process, reused across every job that worker processes.
_SESSION_FACTORY = get_session_factory(DBConfig())

WORKFLOW_NAME = "CostAddPipeline"
WORKFLOW_STEP_NAMES = [
    "LoginTool",
    "SearchInvoiceTool",
    "CostAddTool",
    "VerifyCostAddTool",
    "FileUploadTool",
    "VerifyFileUploadTool",
]

# Confirmed required (2026-12-16): bounding just browser.close() with a
# kill-on-timeout (see playwright_driver._close_with_timeout) was NOT
# enough — in production, the killed OS process still didn't unblock
# the Python call waiting on it, stalling this single-threaded worker
# for 9+ hours with 233 jobs backed up behind it. A real run normally
# finishes in 1-3 minutes (confirmed from production ToolRun timings);
# 300s is generous headroom above that while still bounding the worst
# case far below "hours." SIGALRM works here specifically because this
# function runs in RQ SimpleWorker's own main thread (scripts/
# run_workflow_worker.py) — no threads, no forking — unlike runner.py's
# background-thread usage of the same create_playwright_driver, which
# stays on the softer kill-based bound.
PIPELINE_HARD_TIMEOUT_SECONDS = 300


@contextmanager
def _hard_deadline(seconds: float):
    def _on_alarm(signum, frame):
        raise HardDeadlineExceeded(
            f"pipeline exceeded its {seconds}s hard limit and was forcibly interrupted"
        )

    previous_handler = signal.signal(signal.SIGALRM, _on_alarm)
    signal.alarm(int(seconds))
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_handler)


def _get_or_create_workflow(session) -> Workflow:
    workflow = session.query(Workflow).filter_by(name=WORKFLOW_NAME).first()
    if workflow is not None:
        return workflow

    workflow = Workflow(name=WORKFLOW_NAME, version=1, is_active=True)
    session.add(workflow)
    session.flush()
    for i, tool_name in enumerate(WORKFLOW_STEP_NAMES):
        session.add(WorkflowStep(workflow_id=workflow.id, step_order=i, tool_name=tool_name))
    session.flush()
    return workflow


def _tool_status_label(status: ToolStatus) -> str:
    return status.name.lower()


def _dealercenter_result(
    invoice: Invoice, tracker: "_RunTracker", cost_add_result, cost_verified: bool
) -> tuple[str, str]:
    """Maps this run's outcome onto Aviara Connect's 3-value callback
    contract (created/exists/failed) — judged purely by the cost-add
    step, since that's what their own contract describes ("Cost added
    to stock X"). A FileUploadTool-only hiccup (already reflected in
    invoice.status as PROCESSED_BUT_NEED_TO_VALIDATE) doesn't flip
    this — the cost itself was confirmed added either way.

    Confirmed (2026-11-18): if CostAddTool reports SUCCESS repeatedly
    but VerifyCostAddTool never confirms it, that's reported as
    "failed" rather than trusting the unconfirmed SUCCESS — safe
    either way, since a resend hits CostAddTool's own duplicate check
    and comes back "exists" instead of double-adding."""
    if tracker.failed:
        return "failed", tracker.failure_reason or "the workflow failed for an unknown reason"

    if cost_add_result is not None and cost_add_result.status == ToolStatus.EXISTS:
        return "exists", "DealerCenter already had this entry"

    if cost_add_result is not None and cost_add_result.status == ToolStatus.SUCCESS:
        if cost_verified:
            target = invoice.stock_number or invoice.vin or invoice.invoice_number
            return "created", f"Cost added to stock {target}"
        return (
            "failed",
            "could not confirm the cost was saved in DealerCenter after multiple attempts — please check manually",
        )

    if cost_add_result is not None and cost_add_result.status == ToolStatus.FAILED:
        return "failed", cost_add_result.reason or "could not add the cost in DealerCenter"

    return "failed", "pipeline did not reach the Cost Add step"


class _RunTracker:
    """Times each tool call and writes a ToolRun row for it — the
    persisted equivalent of runner.py's _run_step, which only emits
    over a WebSocket. Tracks whether anything needs validation (a
    Verify* step that never confirmed) or failed outright, so the
    caller can map that to the invoice's final status."""

    def __init__(self, session, invoice_id: int, workflow_run_id: int):
        self.session = session
        self.invoice_id = invoice_id
        self.workflow_run_id = workflow_run_id
        self.failed = False
        self.needs_validation = False
        self.failure_reason: str | None = None
        # The failing step's tool_name/reason kept SEPARATELY from the
        # combined, human-facing failure_reason string above — needed
        # so classify_failure() gets clean inputs instead of having to
        # re-parse "ToolName: reason" back apart.
        self.failure_tool_name: str | None = None
        self.failure_reason_raw: str | None = None
        self.step_order = 0

    def run_step(self, tool_name: str, fn):
        started_at_monotonic = time.monotonic()
        started_at = _utcnow()
        is_verify_step = tool_name.startswith("Verify")
        try:
            result = fn()
            status_label = _tool_status_label(result.status)
            output_json = dict(result.data or {})
        except StepFailure as exc:
            result = None
            status_label = "failed"
            output_json = {}
            self.failed = True
            reason = exc.reason
            if self.failure_reason is None:
                self.failure_reason = f"{tool_name}: {reason}"
                self.failure_tool_name = tool_name
                self.failure_reason_raw = reason
        except HardDeadlineExceeded:
            # Must keep propagating — this step didn't just fail, the
            # WHOLE pipeline's hard deadline fired. Recording it as a
            # normal step failure here would let the code fall through
            # to later steps (and cleanup) with no deadline protection
            # left, since the SIGALRM that raised this is one-shot.
            raise
        except Exception as exc:  # noqa: BLE001 - must not crash the job, same reasoning as runner.py
            result = None
            status_label = "failed"
            output_json = {}
            self.failed = True
            reason = f"unexpected error: {exc}"
            if self.failure_reason is None:
                self.failure_reason = f"{tool_name}: {reason}"
                self.failure_tool_name = tool_name
                self.failure_reason_raw = reason
        else:
            reason = result.reason
            if is_verify_step and result.status != ToolStatus.SUCCESS:
                self.needs_validation = True

        if result is None and is_verify_step:
            # A Verify* step erroring outright is still "couldn't
            # confirm the write," not "the pipeline is broken."
            self.needs_validation = True

        duration_ms = int((time.monotonic() - started_at_monotonic) * 1000)
        self.session.add(
            ToolRun(
                invoice_id=self.invoice_id,
                workflow_run_id=self.workflow_run_id,
                tool_name=tool_name,
                input_json={},
                output_json={**output_json, **({"reason": reason} if reason else {})},
                status=status_label,
                duration_ms=duration_ms,
                started_at=started_at,
                finished_at=_utcnow(),
            )
        )
        self.session.commit()
        self.step_order += 1
        return result


def _utcnow():
    return datetime.now(timezone.utc)


def process_workflow_run(invoice_id: int) -> None:
    with _SESSION_FACTORY() as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is None:
            return

        lock_token = try_acquire_session_lock()
        if lock_token is None:
            invoice.status = s.FAILED
            invoice.payload_json = {
                **(invoice.payload_json or {}),
                "workflow_error": "could not start — another DealerCenter session was active",
            }
            session.commit()
            notify_dealercenter_result(
                invoice, status="failed", message="could not start — another DealerCenter session was active"
            )
            return

        try:
            workflow = _get_or_create_workflow(session)
            workflow_run = WorkflowRun(
                invoice_id=invoice.id,
                workflow_id=workflow.id,
                status="running",
                started_at=_utcnow(),
            )
            session.add(workflow_run)
            invoice.status = s.RUNNING
            session.commit()

            tracker = _RunTracker(session, invoice.id, workflow_run.id)
            cost_add_result = None
            cost_verified = False

            try:
                with _hard_deadline(PIPELINE_HARD_TIMEOUT_SECONDS):
                    with create_playwright_driver(headless=True, storage_state=_load_saved_state()) as driver:
                        username, password = get_dealercenter_credentials(_SESSION_FACTORY)
                        login_result = tracker.run_step(
                            "LoginTool",
                            lambda: LoginTool().run(
                                driver,
                                username=username,
                                password=password,
                                mfa_code_provider=GmailMfaCodeProvider(
                                    emit=lambda payload: None, session_factory=_SESSION_FACTORY
                                ),
                            ),
                        )

                        if login_result is not None:
                            search_result = tracker.run_step(
                                "SearchInvoiceTool",
                                lambda: SearchInvoiceTool().run(
                                    driver,
                                    vin=invoice.vin,
                                    stock_number=invoice.stock_number,
                                    po_number=invoice.po_number,
                                    customer_name=(invoice.payload_json or {})
                                    .get("raw_data", {})
                                    .get("bill_to_name"),
                                ),
                            )

                            if search_result is not None:
                                category = (invoice.payload_json or {}).get("category", "Repair")
                                for attempt in range(1, MAX_SAVE_ATTEMPTS + 1):
                                    cost_add_result = tracker.run_step(
                                        f"CostAddTool (attempt {attempt})",
                                        lambda: CostAddTool().run(
                                            driver,
                                            category=category,
                                            cost=invoice.grand_total,
                                            invoice_date=invoice.invoice_date,
                                            vendor_name=invoice.vendor_name,
                                            memo=invoice.invoice_number,
                                        ),
                                    )
                                    if cost_add_result is None or cost_add_result.status.name != "SUCCESS":
                                        break

                                    verify_cost_result = tracker.run_step(
                                        f"VerifyCostAddTool (attempt {attempt})",
                                        lambda: VerifyCostAddTool().run(
                                            driver, memo=invoice.invoice_number, expected_cost=invoice.grand_total
                                        ),
                                    )
                                    cost_verified = (
                                        verify_cost_result is not None
                                        and verify_cost_result.status.name == "SUCCESS"
                                    )
                                    if cost_verified:
                                        break

                                if invoice.local_pdf_path:
                                    upload_result = tracker.run_step(
                                        "FileUploadTool",
                                        lambda: FileUploadTool().run(
                                            driver,
                                            local_pdf_path=invoice.local_pdf_path,
                                            invoice_number=invoice.invoice_number,
                                        ),
                                    )
                                    if upload_result is not None and upload_result.status == ToolStatus.SUCCESS:
                                        uploaded_as = upload_result.data["uploaded_as"]
                                        tracker.run_step(
                                            "VerifyFileUploadTool",
                                            lambda: VerifyFileUploadTool().run(driver, file_name=uploaded_as),
                                        )
                                else:
                                    tracker.needs_validation = True
            except Exception as exc:
                tracker.failed = True
                if tracker.failure_reason is None:
                    tracker.failure_reason = f"Pipeline: unexpected error: {exc}"
                    tracker.failure_tool_name = "Pipeline"
                    tracker.failure_reason_raw = f"unexpected error: {exc}"
                session.add(
                    ToolRun(
                        invoice_id=invoice.id,
                        workflow_run_id=workflow_run.id,
                        tool_name="Pipeline",
                        input_json={},
                        output_json={"reason": f"unexpected error: {exc}"},
                        status="failed",
                        duration_ms=0,
                        started_at=_utcnow(),
                        finished_at=_utcnow(),
                    )
                )
                session.commit()

            if tracker.failed:
                invoice.status = s.FAILED
                workflow_run.status = "failed"
                category = classify_failure(tracker.failure_tool_name, tracker.failure_reason_raw)
                invoice.failure_category = category
                workflow_run.failure_category = category
            elif tracker.needs_validation:
                invoice.status = s.PROCESSED_BUT_NEED_TO_VALIDATE
                workflow_run.status = "success"
                # Clears a stale category from a PREVIOUS failed attempt
                # of this same invoice — a re-run that now succeeds must
                # stop showing up under its old failure filter.
                invoice.failure_category = None
                workflow_run.failure_category = None
            else:
                invoice.status = s.PROCESSED
                workflow_run.status = "success"
                invoice.failure_category = None
                workflow_run.failure_category = None
            workflow_run.finished_at = _utcnow()
            session.commit()

            dealercenter_status, dealercenter_message = _dealercenter_result(
                invoice, tracker, cost_add_result, cost_verified
            )
            notify_dealercenter_result(invoice, status=dealercenter_status, message=dealercenter_message)
        finally:
            release_session_lock(lock_token)
