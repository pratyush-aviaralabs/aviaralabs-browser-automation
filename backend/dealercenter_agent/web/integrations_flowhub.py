"""Tenant-scoped Flowhub integration endpoints. Unlike gmail_integration.py's
endpoints (superadmin-only, process-wide singletons), these are
require_admin_or_above and always scoped to the caller's own tenant_id —
self-serve per org, no org-picker, no cross-tenant access path."""

import threading
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from ..auth.backend import require_admin_or_above
from ..auth.tenancy import effective_tenant_id
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Integration, IntegrationCredential, IntegrationRun, IntegrationWorkflow, OutboundWebhook, User
from ..integrations.jobs import process_integration_run
from ..integrations.live_runner import run_flowhub_pipeline
from ..queue.connection import get_flowhub_run_queue
from ..utils.crypto import decrypt_secret, encrypt_secret
from .run_state import RUNS, RunState, _broadcast, active_session_running, claim_active_run

router = APIRouter()

_SESSION_FACTORY = get_session_factory(DBConfig())

INTEGRATION_TYPE = "flowhub"


class FlowhubStatusResponse(BaseModel):
    configured: bool
    username: str | None = None
    webhook_configured: bool


class FlowhubCredentialsRequest(BaseModel):
    username: str
    password: str


class FlowhubWebhookRequest(BaseModel):
    url: str
    signing_secret: str | None = None


class FlowhubRunResponse(BaseModel):
    run_id: int


class FlowhubLiveRunRequest(BaseModel):
    date: str
    store_name: str
    report_type: str


class FlowhubLiveRunResponse(BaseModel):
    run_id: str


WORKFLOW_KEY_BY_REPORT_TYPE = {"REC": "accounting_rec", "MED": "accounting_med"}


def _require_effective_tenant_id(actor: User) -> int:
    """Flowhub credentials/webhooks/runs must belong to exactly one org
    — unlike a read-only list (where "no org selected" can mean "show
    everything"), there's no sensible tenant to attach a new row to
    without one, so this always requires a concrete org."""
    tenant_id = effective_tenant_id(actor)
    if tenant_id is None:
        raise HTTPException(status_code=400, detail="Select an organization first (switch into one from the sidebar)")
    return tenant_id


def _get_or_create_integration(session, tenant_id: int) -> Integration:
    integration = session.scalars(
        select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
    ).first()
    if integration is None:
        integration = Integration(
            tenant_id=tenant_id, integration_type=INTEGRATION_TYPE, display_name="Flowhub", status="disconnected"
        )
        session.add(integration)
        session.flush()
    return integration


@router.get("/integrations/flowhub/status", response_model=FlowhubStatusResponse)
def flowhub_status(actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        if integration is None:
            return FlowhubStatusResponse(configured=False, webhook_configured=False)

        cred = session.scalars(select(IntegrationCredential).where(IntegrationCredential.integration_id == integration.id)).first()
        webhook = session.scalars(select(OutboundWebhook).where(OutboundWebhook.integration_id == integration.id)).first()

        return FlowhubStatusResponse(
            configured=cred is not None,
            username=cred.username if cred else None,
            webhook_configured=webhook is not None and webhook.is_active,
        )


@router.post("/integrations/flowhub/credentials", status_code=200)
def flowhub_credentials_update(body: FlowhubCredentialsRequest, actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = _get_or_create_integration(session, tenant_id)
        cred = session.scalars(select(IntegrationCredential).where(IntegrationCredential.integration_id == integration.id)).first()
        if cred is None:
            cred = IntegrationCredential(integration_id=integration.id, username=body.username, encrypted_password=encrypt_secret(body.password))
            session.add(cred)
        else:
            cred.username = body.username
            cred.encrypted_password = encrypt_secret(body.password)
        integration.status = "connected"
        session.commit()
    return {"configured": True}


@router.post("/integrations/flowhub/webhook", status_code=200)
def flowhub_webhook_update(body: FlowhubWebhookRequest, actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = _get_or_create_integration(session, tenant_id)
        webhook = session.scalars(select(OutboundWebhook).where(OutboundWebhook.integration_id == integration.id)).first()
        encrypted_secret = encrypt_secret(body.signing_secret) if body.signing_secret else None
        if webhook is None:
            webhook = OutboundWebhook(integration_id=integration.id, url=body.url, encrypted_signing_secret=encrypted_secret, is_active=True)
            session.add(webhook)
        else:
            webhook.url = body.url
            webhook.encrypted_signing_secret = encrypted_secret
            webhook.is_active = True
        session.commit()
    return {"webhook_configured": True}


@router.post("/integrations/flowhub/run", response_model=FlowhubRunResponse)
def flowhub_trigger_run(actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        cred = (
            session.scalars(select(IntegrationCredential).where(IntegrationCredential.integration_id == integration.id)).first()
            if integration
            else None
        )
        if cred is None:
            raise HTTPException(status_code=400, detail="Flowhub credentials are not configured for this organization")

        run = IntegrationRun(integration_id=integration.id, status="running")
        session.add(run)
        session.commit()
        session.refresh(run)
        run_id = run.id

    get_flowhub_run_queue(tenant_id).enqueue(process_integration_run, run_id)
    return FlowhubRunResponse(run_id=run_id)


@router.get("/integrations/flowhub/runs")
def flowhub_list_runs(actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        if integration is None:
            return []
        runs = session.scalars(
            select(IntegrationRun).where(IntegrationRun.integration_id == integration.id).order_by(IntegrationRun.id.desc())
        ).all()
        return [
            {
                "id": r.id,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "failure_reason": r.failure_reason,
                "webhook_delivered": r.webhook_delivered,
            }
            for r in runs
        ]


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
