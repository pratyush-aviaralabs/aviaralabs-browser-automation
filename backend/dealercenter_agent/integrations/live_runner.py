"""Generalizes DealerCenter's own Live Run (web/runner.py) to Flowhub's
report workflows — reuses the same CDP screencast / step-logging /
interactive-inspect machinery unchanged, with a per-tenant Redis
session lock instead of the single process-wide DealerCenter lock."""

from datetime import datetime, timezone

from ..automation.playwright_driver import create_playwright_driver
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import IntegrationRun
from ..queue.session_lock import release_session_lock, try_acquire_session_lock
from ..tools.flowhub_accounting_report_tool import FlowhubAccountingReportTool
from ..tools.flowhub_category_sales_download_tool import FlowhubCategorySalesDownloadTool
from ..tools.flowhub_login_tool import FlowhubLoginTool
from ..web.runner import _interactive_loop, _run_step, _start_screencast
from .webhook_delivery import deliver_workflow_webhook

_SESSION_FACTORY = get_session_factory(DBConfig())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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

    The IntegrationRun the endpoint already created (run_id) gets its
    terminal status written back here — success/failure plus the
    webhook delivery result — the same bookkeeping a scheduled run's
    IntegrationRun gets, just triggered interactively. The interactive
    loop at the end is excluded from that: by the time it's entered,
    the tool chain's own outcome is already final and written."""
    last_failure_reason: list[str | None] = [None]

    def tracking_emit(payload: dict) -> None:
        if payload.get("type") == "log" and payload.get("status") == "failed":
            last_failure_reason[0] = payload.get("reason")
        emit(payload)

    def write_back(status: str, *, webhook_delivered: bool | None = None, webhook_response_status: int | None = None) -> None:
        with _SESSION_FACTORY() as session:
            run = session.get(IntegrationRun, run_id)
            run.status = status
            run.finished_at = _utcnow()
            run.failure_reason = last_failure_reason[0] if status == "failed" else None
            if webhook_delivered is not None:
                run.webhook_delivered = webhook_delivered
            if webhook_response_status is not None:
                run.webhook_response_status = webhook_response_status
            session.commit()

    lock_key = f"dealercenter_agent:flowhub_tenant_{tenant_id}"
    lock_token = try_acquire_session_lock(lock_key=lock_key)
    if lock_token is None:
        last_failure_reason[0] = "another Flowhub session for this organization is already active"
        tracking_emit({"type": "log", "tool": "SessionLock", "status": "failed", "reason": last_failure_reason[0]})
        write_back("failed")
        tracking_emit({"type": "done"})
        return

    try:
        with create_playwright_driver(headless=True) as driver:
            cdp = _start_screencast(driver.page, tracking_emit)

            login_result = _run_step(tracking_emit, "FlowhubLoginTool", lambda: FlowhubLoginTool().run(driver, username=username, password=password))
            if login_result is None:
                write_back("failed")
                tracking_emit({"type": "done"})
                return

            accounting_result = _run_step(
                tracking_emit, "FlowhubAccountingReportTool",
                lambda: FlowhubAccountingReportTool().run(driver, date=date, store_name=store_name, report_type=report_type),
            )
            csv_result = _run_step(
                tracking_emit, "FlowhubCategorySalesDownloadTool",
                lambda: FlowhubCategorySalesDownloadTool().run(driver, date=date, store_name=store_name, report_type=report_type),
            )

            if accounting_result is not None and csv_result is not None:
                delivered, status_code = deliver_workflow_webhook(
                    webhook_url, encrypted_webhook_secret,
                    fields={"date": accounting_result.data["date"], "CASH": accounting_result.data["CASH"], "DEBIT": accounting_result.data["DEBIT"], "AEROPAY": accounting_result.data["AEROPAY"]},
                    file_name=csv_result.data["filename"], file_bytes=csv_result.data["csv_bytes"],
                )
                tracking_emit({"type": "log", "tool": "WebhookDelivery", "status": "success" if delivered else "failed", "data": {"response_status": status_code}})
                write_back("success", webhook_delivered=delivered, webhook_response_status=status_code)
            else:
                write_back("failed")

            _interactive_loop(cdp, tracking_emit, commands, stop_event)
    finally:
        release_session_lock(lock_token, lock_key=lock_key)
