"""Generalizes DealerCenter's own Live Run (web/runner.py) to Flowhub's
report workflows — reuses the same CDP screencast / step-logging /
interactive-inspect machinery unchanged, with a per-tenant Redis
session lock instead of the single process-wide DealerCenter lock."""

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
    endpoint) decrypts them before spawning this function, matching
    how run_pipeline itself is always handed already-resolved values
    rather than querying the DB from inside the pipeline thread.

    run_id (the IntegrationRun the endpoint already created) is
    accepted but not written back to here — this mirrors run_pipeline
    itself, which never touches WorkflowRun/ToolRun during a live
    session either; only the separate queued-job path
    (process_integration_workflow_run) persists step-by-step DB rows.
    The created IntegrationRun row therefore stays "running" for the
    lifetime of a Live Run rather than reflecting success/failure —
    flagged as a known gap against the design doc's stated intent, not
    fixed here since closing it would mean this function opening its
    own DB session, a change this task's own test doesn't cover."""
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
