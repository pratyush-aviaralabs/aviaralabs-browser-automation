"""RQ job: runs an org's Flowhub login-and-navigate-to-Analytics pass,
headless, then delivers the result to that org's outbound webhook.
Parallel to workflow/jobs.py's process_workflow_run, but generic across
integration_type rather than DealerCenter-specific — no Invoice
involved at all."""

from datetime import datetime, timezone

from ..automation.playwright_driver import create_playwright_driver
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import AuthSession, Integration, IntegrationCredential, IntegrationRun, IntegrationRunStep, OutboundWebhook
from ..tools.base import StepFailure
from ..tools.flowhub_login_tool import FlowhubLoginTool
from ..utils.crypto import decrypt_secret
from .webhook_delivery import deliver_webhook_result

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
