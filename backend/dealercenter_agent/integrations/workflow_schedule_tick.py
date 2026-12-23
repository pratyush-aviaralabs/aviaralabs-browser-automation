"""Scheduler tick for IntegrationWorkflowSchedule rows — structurally
mirrors scheduler/tick.py's run_due_schedulers, but enqueues
process_integration_workflow_run onto the workflow's tenant's own
per-org Flowhub queue instead of the shared workflow_run queue (those
schedulers are Invoice.status-coupled; this one isn't)."""

from datetime import datetime, timezone

from sqlalchemy import select

from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Integration, IntegrationRun, IntegrationWorkflow, IntegrationWorkflowSchedule
from ..queue.connection import get_flowhub_run_queue
from ..scheduler.cron import next_fire_time
from .jobs import process_integration_workflow_run

_SESSION_FACTORY = get_session_factory(DBConfig())


def run_due_integration_workflow_schedules(now: datetime | None = None) -> list[int]:
    """Returns the ids of IntegrationWorkflowSchedule rows that fired
    this tick. Safe to call repeatedly/frequently and from more than
    one process at once — each due schedule is claimed individually
    with SELECT ... FOR UPDATE SKIP LOCKED, re-checking is_active/
    next_run_at at claim time, same safety as run_due_schedulers."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)

    with _SESSION_FACTORY() as session:
        due_ids = session.scalars(
            select(IntegrationWorkflowSchedule.id).where(
                IntegrationWorkflowSchedule.is_active.is_(True),
                IntegrationWorkflowSchedule.next_run_at <= now,
            )
        ).all()

    fired_ids = []
    for schedule_id in due_ids:
        with _SESSION_FACTORY() as session:
            schedule = session.scalars(
                select(IntegrationWorkflowSchedule)
                .where(
                    IntegrationWorkflowSchedule.id == schedule_id,
                    IntegrationWorkflowSchedule.is_active.is_(True),
                    IntegrationWorkflowSchedule.next_run_at <= now,
                )
                .with_for_update(skip_locked=True)
            ).first()
            if schedule is None:
                # Already claimed by another process, deactivated, or
                # rescheduled since the scan above — nothing to do.
                continue

            workflow = session.get(IntegrationWorkflow, schedule.integration_workflow_id)
            integration = session.get(Integration, workflow.integration_id)

            run = IntegrationRun(integration_id=workflow.integration_id, status="running", integration_workflow_id=workflow.id)
            session.add(run)

            schedule.last_run_at = now
            schedule.next_run_at = next_fire_time(
                schedule.frequency_unit, schedule.time_of_day, schedule.day_of_week, schedule.day_of_month,
                after=now, tz_name=schedule.timezone,
            )
            session.commit()
            session.refresh(run)
            run_id = run.id
            tenant_id = integration.tenant_id

        get_flowhub_run_queue(tenant_id).enqueue(process_integration_workflow_run, run_id)
        fired_ids.append(schedule_id)

    return fired_ids
