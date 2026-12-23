"""Tenant-scoped Flowhub integration endpoints. Unlike gmail_integration.py's
endpoints (superadmin-only, process-wide singletons), these are
require_admin_or_above and always scoped to the caller's own tenant_id —
self-serve per org, no org-picker, no cross-tenant access path."""

import threading
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from ..auth.backend import require_admin_or_above
from ..auth.tenancy import effective_tenant_id
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Integration, IntegrationCredential, IntegrationRun, IntegrationRunStep, IntegrationWorkflow, IntegrationWorkflowSchedule, OutboundWebhook, User
from ..integrations.jobs import process_integration_run
from ..integrations.live_runner import run_flowhub_pipeline
from ..queue.connection import get_flowhub_run_queue
from ..scheduler.cron import next_fire_time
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


class FlowhubWorkflowSchedulePauseRequest(BaseModel):
    is_active: bool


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
        workflows_by_id = {
            w.id: w for w in session.scalars(
                select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id)
            ).all()
        }
        return [
            {
                "id": r.id,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "failure_reason": r.failure_reason,
                "webhook_delivered": r.webhook_delivered,
                "workflow_key": workflows_by_id[r.integration_workflow_id].workflow_key if r.integration_workflow_id in workflows_by_id else None,
                "display_name": workflows_by_id[r.integration_workflow_id].display_name if r.integration_workflow_id in workflows_by_id else None,
            }
            for r in runs
        ]


@router.get("/integrations/flowhub/runs/{run_id}")
def flowhub_get_run(run_id: int, actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)
    with _SESSION_FACTORY() as session:
        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == INTEGRATION_TYPE)
        ).first()
        run = session.get(IntegrationRun, run_id) if integration is not None else None
        if run is None or run.integration_id != integration.id:
            raise HTTPException(404, "Run not found")

        workflow = session.get(IntegrationWorkflow, run.integration_workflow_id) if run.integration_workflow_id else None
        steps = session.scalars(
            select(IntegrationRunStep).where(IntegrationRunStep.integration_run_id == run.id).order_by(IntegrationRunStep.step_order)
        ).all()
        return {
            "id": run.id,
            "workflow_key": workflow.workflow_key if workflow else None,
            "display_name": workflow.display_name if workflow else None,
            "status": run.status,
            "steps": [
                {
                    "step_order": s.step_order,
                    "tool_name": s.tool_name,
                    "status": s.status,
                    "output_json": s.output_json,
                    "duration_ms": s.duration_ms,
                    "started_at": s.started_at,
                    "finished_at": s.finished_at,
                }
                for s in steps
            ],
        }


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
        result = []
        for w in workflows:
            schedule = session.scalars(
                select(IntegrationWorkflowSchedule).where(IntegrationWorkflowSchedule.integration_workflow_id == w.id)
            ).first()
            result.append({
                "workflow_key": w.workflow_key, "display_name": w.display_name, "report_type": w.report_type,
                "store_name": w.store_name, "webhook_url": w.webhook_url, "is_active": w.is_active,
                "schedule": (
                    {
                        "frequency_unit": schedule.frequency_unit, "time_of_day": schedule.time_of_day,
                        "timezone": schedule.timezone, "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
                        "is_active": schedule.is_active,
                    }
                    if schedule is not None
                    else None
                ),
            })
        return result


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


@router.patch("/integrations/flowhub/workflows/{workflow_key}/schedule")
def flowhub_pause_workflow_schedule(workflow_key: str, body: FlowhubWorkflowSchedulePauseRequest, actor: User = Depends(require_admin_or_above)):
    """Only ever flips IntegrationWorkflowSchedule.is_active — never
    IntegrationWorkflow.is_active, a separate row on a separate model
    that this route doesn't touch."""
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
        schedule = (
            session.scalars(select(IntegrationWorkflowSchedule).where(IntegrationWorkflowSchedule.integration_workflow_id == workflow.id)).first()
            if workflow
            else None
        )
        if schedule is None:
            raise HTTPException(404, "No schedule configured for this workflow yet")

        schedule.is_active = body.is_active
        session.commit()
        return {"is_active": schedule.is_active}
