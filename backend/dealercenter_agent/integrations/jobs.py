"""RQ job: runs an org's Flowhub login-and-navigate-to-Analytics pass,
headless, then delivers the result to that org's outbound webhook.
Parallel to workflow/jobs.py's process_workflow_run, but generic across
integration_type rather than DealerCenter-specific — no Invoice
involved at all."""

from datetime import datetime, timedelta, timezone

from ..automation.playwright_driver import create_playwright_driver
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import AuthSession, Integration, IntegrationCredential, IntegrationRun, IntegrationRunStep, IntegrationWorkflow, OutboundWebhook
from ..tools.base import StepFailure
from ..tools.flowhub_accounting_report_tool import FlowhubAccountingReportTool
from ..tools.flowhub_category_sales_download_tool import FlowhubCategorySalesDownloadTool
from ..tools.flowhub_login_tool import FlowhubLoginTool
from ..utils.crypto import decrypt_secret
from .webhook_delivery import deliver_webhook_result, deliver_workflow_webhook

_SESSION_FACTORY = get_session_factory(DBConfig())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def process_integration_run(integration_run_id: int) -> None:
    with _SESSION_FACTORY() as session:
        run = session.get(IntegrationRun, integration_run_id)
        integration = session.get(Integration, run.integration_id)
        cred = session.query(IntegrationCredential).filter_by(integration_id=integration.id).first()
        webhook = session.query(OutboundWebhook).filter_by(integration_id=integration.id).first()
        auth_session = session.query(AuthSession).filter_by(tenant_id=integration.tenant_id).first()
        saved_state = auth_session.storage_state_json if auth_session else None
        password = decrypt_secret(cred.encrypted_password)
        username = cred.username

    step_started_at = _utcnow()
    try:
        with create_playwright_driver(headless=True, storage_state=saved_state) as driver:
            result = FlowhubLoginTool().run(driver, username=username, password=password)
            new_state = driver.save_session()
        step_status = "success"
        failure_reason = None
    except StepFailure as exc:
        step_status = "failed"
        failure_reason = exc.reason
        new_state = None

    with _SESSION_FACTORY() as session:
        run = session.get(IntegrationRun, integration_run_id)
        step = IntegrationRunStep(
            integration_run_id=run.id,
            step_order=1,
            tool_name="FlowhubLoginTool",
            status=step_status,
            output_json={} if step_status == "failed" else dict(result.data),
            started_at=step_started_at,
            finished_at=_utcnow(),
        )
        session.add(step)

        run.status = "success" if step_status == "success" else "failed"
        run.failure_reason = failure_reason
        run.finished_at = _utcnow()

        integration = session.get(Integration, run.integration_id)

        if new_state is not None:
            auth_session = session.query(AuthSession).filter_by(tenant_id=integration.tenant_id).first()
            if auth_session is None:
                auth_session = AuthSession(tenant_id=integration.tenant_id, storage_state_json=new_state)
                session.add(auth_session)
            else:
                auth_session.storage_state_json = new_state

        webhook = session.query(OutboundWebhook).filter_by(integration_id=run.integration_id).first()
        deliver_webhook_result(run, webhook, integration_type=integration.integration_type)
        session.commit()


def process_integration_workflow_run(integration_run_id: int) -> None:
    """Runs a report workflow's full tool chain (Login -> Accounting ->
    Category Sales CSV) headless, then delivers the combined result to
    that workflow's own webhook. report_date is computed fresh from
    "now" at execution time (not threaded through the queue from the
    tick) so it always means "two days before whenever this actually
    runs", even if the job sat queued for a while."""
    with _SESSION_FACTORY() as session:
        run = session.get(IntegrationRun, integration_run_id)
        integration = session.get(Integration, run.integration_id)
        workflow = session.get(IntegrationWorkflow, run.integration_workflow_id)
        cred = session.query(IntegrationCredential).filter_by(integration_id=integration.id).first()
        auth_session = session.query(AuthSession).filter_by(tenant_id=integration.tenant_id).first()
        saved_state = auth_session.storage_state_json if auth_session else None
        password = decrypt_secret(cred.encrypted_password)
        username = cred.username
        store_name = workflow.store_name
        report_type = workflow.report_type
        webhook_url = workflow.webhook_url
        encrypted_webhook_secret = workflow.encrypted_webhook_secret

    report_date = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()

    steps: list[dict] = []
    failure_reason: str | None = None
    new_state = None
    accounting_result = None
    csv_result = None

    try:
        with create_playwright_driver(headless=True, storage_state=saved_state) as driver:
            step_started_at = _utcnow()
            login_result = FlowhubLoginTool().run(driver, username=username, password=password)
            new_state = driver.save_session()
            steps.append({"tool_name": "FlowhubLoginTool", "status": "success", "output_json": dict(login_result.data), "started_at": step_started_at, "finished_at": _utcnow()})

            step_started_at = _utcnow()
            accounting_result = FlowhubAccountingReportTool().run(driver, date=report_date, store_name=store_name, report_type=report_type)
            steps.append({"tool_name": "FlowhubAccountingReportTool", "status": "success", "output_json": dict(accounting_result.data), "started_at": step_started_at, "finished_at": _utcnow()})

            step_started_at = _utcnow()
            csv_result = FlowhubCategorySalesDownloadTool().run(driver, date=report_date, store_name=store_name, report_type=report_type)
            # csv_bytes can't go into a JSON column — log a summary only.
            steps.append({
                "tool_name": "FlowhubCategorySalesDownloadTool", "status": "success",
                "output_json": {"filename": csv_result.data["filename"], "csv_bytes_length": len(csv_result.data["csv_bytes"])},
                "started_at": step_started_at, "finished_at": _utcnow(),
            })
    except StepFailure as exc:
        failure_reason = exc.reason
        steps.append({"tool_name": exc.tool_name, "status": "failed", "output_json": {}, "started_at": step_started_at, "finished_at": _utcnow()})

    with _SESSION_FACTORY() as session:
        run = session.get(IntegrationRun, integration_run_id)
        for step_order, step in enumerate(steps, start=1):
            session.add(IntegrationRunStep(
                integration_run_id=run.id, step_order=step_order, tool_name=step["tool_name"], status=step["status"],
                output_json=step["output_json"], started_at=step["started_at"], finished_at=step["finished_at"],
            ))

        run.finished_at = _utcnow()
        run.failure_reason = failure_reason

        integration = session.get(Integration, run.integration_id)
        if new_state is not None:
            auth_session = session.query(AuthSession).filter_by(tenant_id=integration.tenant_id).first()
            if auth_session is None:
                auth_session = AuthSession(tenant_id=integration.tenant_id, storage_state_json=new_state)
                session.add(auth_session)
            else:
                auth_session.storage_state_json = new_state

        if accounting_result is not None and csv_result is not None:
            run.status = "success"
            delivered, status_code = deliver_workflow_webhook(
                webhook_url, encrypted_webhook_secret,
                fields={
                    "date": accounting_result.data["date"], "CASH": accounting_result.data["CASH"],
                    "DEBIT": accounting_result.data["DEBIT"], "AEROPAY": accounting_result.data["AEROPAY"],
                },
                file_name=csv_result.data["filename"], file_bytes=csv_result.data["csv_bytes"],
            )
            run.webhook_delivered = delivered
            run.webhook_response_status = status_code
        else:
            run.status = "failed"

        session.commit()
