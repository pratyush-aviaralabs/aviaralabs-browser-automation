"""Combined, read-mostly view of every workflow an org has — DealerCenter's
single global CostAddPipeline (its real step order, read from WorkflowStep
rows seeded by workflow/jobs.py, confirmed to match runner.py's real call
order) plus Flowhub's per-org configured report workflows (whose steps
have no DB row at all, so they're a fixed constant here instead)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from ..auth.backend import require_admin_or_above
from ..auth.tenancy import effective_tenant_id
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Integration, IntegrationWorkflow, User, Workflow, WorkflowStep

router = APIRouter()

_SESSION_FACTORY = get_session_factory(DBConfig())

DEALERCENTER_WORKFLOW_NAME = "CostAddPipeline"
DEALERCENTER_WORKFLOW_STEPS = [
    "LoginTool",
    "SearchInvoiceTool",
    "CostAddTool",
    "VerifyCostAddTool",
    "FileUploadTool",
    "VerifyFileUploadTool",
]

FLOWHUB_WORKFLOW_STEPS = [
    "FlowhubLoginTool",
    "FlowhubAccountingReportTool",
    "FlowhubCategorySalesDownloadTool",
    "WebhookDelivery",
]


def _require_effective_tenant_id(actor: User) -> int:
    tenant_id = effective_tenant_id(actor)
    if tenant_id is None:
        raise HTTPException(status_code=400, detail="Select an organization first (switch into one from the sidebar)")
    return tenant_id


def _get_or_create_dealercenter_workflow(session) -> Workflow:
    workflow = session.query(Workflow).filter_by(name=DEALERCENTER_WORKFLOW_NAME).first()
    if workflow is not None:
        return workflow

    workflow = Workflow(name=DEALERCENTER_WORKFLOW_NAME, version=1, is_active=True)
    session.add(workflow)
    session.flush()
    for i, tool_name in enumerate(DEALERCENTER_WORKFLOW_STEPS):
        session.add(WorkflowStep(workflow_id=workflow.id, step_order=i, tool_name=tool_name))
    session.flush()
    return workflow


@router.get("/workflows")
def list_workflows(actor: User = Depends(require_admin_or_above)):
    tenant_id = _require_effective_tenant_id(actor)

    with _SESSION_FACTORY() as session:
        dc_workflow = _get_or_create_dealercenter_workflow(session)
        dc_steps = session.scalars(
            select(WorkflowStep).where(WorkflowStep.workflow_id == dc_workflow.id).order_by(WorkflowStep.step_order)
        ).all()

        result = [
            {
                "integration_type": "dealercenter",
                "workflow_key": "costadd_pipeline",
                "display_name": dc_workflow.name,
                "is_active": dc_workflow.is_active,
                "steps": [s.tool_name for s in dc_steps],
                "config": None,
            }
        ]

        integration = session.scalars(
            select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == "flowhub")
        ).first()
        if integration is not None:
            flowhub_workflows = session.scalars(
                select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id)
            ).all()
            for w in flowhub_workflows:
                result.append({
                    "integration_type": "flowhub",
                    "workflow_key": w.workflow_key,
                    "display_name": w.display_name,
                    "is_active": w.is_active,
                    "steps": list(FLOWHUB_WORKFLOW_STEPS),
                    "config": {"store_name": w.store_name, "webhook_url": w.webhook_url, "report_type": w.report_type},
                })

        session.commit()
        return result
