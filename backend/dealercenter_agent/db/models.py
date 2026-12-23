"""SQLAlchemy models. Only dialect-agnostic column types are used (String
with explicit lengths, Numeric, Date, DateTime, JSON — never Postgres-only
JSONB) so the same models and Alembic migrations work unmodified against
SQLite (tests), Supabase/Postgres (dev), and MySQL (prod)."""

from datetime import date, datetime, timezone

from fastapi_users_db_sqlalchemy import SQLAlchemyBaseOAuthAccountTable, SQLAlchemyBaseUserTable
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# Plain strings, not a DB enum — same reasoning as Scheduler.target_status
# below: adding a role later is then a pure validation-layer change, zero
# migration needed.
ROLE_ADMIN = "admin"
ROLE_SUPERADMIN = "superadmin"


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"))
    invoice_number: Mapped[str] = mapped_column(String(100), index=True)
    vendor_name: Mapped[str] = mapped_column(String(255))
    grand_total: Mapped[float] = mapped_column(Numeric(10, 2))
    invoice_date: Mapped[date] = mapped_column(Date)
    # Full VIN as received from ingestion — truncation to last-6 for
    # DealerCenter's search box is a SearchInvoiceTool-time concern, not
    # a storage decision.
    vin: Mapped[str | None] = mapped_column(String(17), nullable=True)
    po_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    stock_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Widened to 40 — confirmed required (2026-11-18): the ingestion/
    # workflow-engine status vocabulary includes values up to
    # PROCESSED_BUT_NEED_TO_VALIDATE (30 chars), well past the original
    # String(20). See ingestion/status.py for the full vocabulary.
    status: Mapped[str] = mapped_column(String(40), default="QUEUED")
    # Denormalized from the invoice's most recent WorkflowRun — set
    # whenever a run fails (see workflow/failure_classifier.py), cleared
    # (None) on success. Lets the Invoices page filter by "same type of
    # failure" without joining WorkflowRun/ToolRun per row.
    failure_category: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    # The upstream system's own id for this invoice (a Mongo ObjectId in
    # the webhook ingestion case). NOT unique — confirmed required
    # (2026-11-18): duplicate invoices are accepted deliberately, so
    # the same external_invoice_id can appear on more than one row.
    external_invoice_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True, index=True
    )
    # The trailing path segment of callback_url, extracted once at
    # ingestion time so the status-check endpoint can look a row up by
    # token directly instead of string-matching callback_url every time.
    callback_token: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    local_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    callback_url: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow
    )


class Workflow(Base):
    """A named, versioned tool sequence. The sequence itself lives in
    WorkflowStep rows, not in code — reordering/swapping a step later is
    a data edit, which is what makes this editable from a future UI."""

    __tablename__ = "workflows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"
    __table_args__ = (UniqueConstraint("workflow_id", "step_order"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id"))
    step_order: Mapped[int] = mapped_column(Integer)
    tool_name: Mapped[str] = mapped_column(String(100))
    config_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class WorkflowRun(Base):
    """One per invoice's trip through a Workflow. current_step_order is
    the retry target a future UI points a 'retry this step' action at —
    resuming from here, not from the start of the whole pipeline."""

    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"))
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    current_step_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # See Invoice.failure_category's docstring — same classification,
    # computed from this specific run's failing step.
    failure_category: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)


class ToolRun(Base):
    """One row per tool call — the cost/time ledger. invoice_id is
    denormalized (also reachable via workflow_run_id -> invoice_id) so
    'all tool calls for invoice X' stays a single-table query."""

    __tablename__ = "tool_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"))
    workflow_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_runs.id"), nullable=True
    )
    workflow_step_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_steps.id"), nullable=True
    )
    tool_name: Mapped[str] = mapped_column(String(100))
    input_json: Mapped[dict] = mapped_column(JSON, default=dict)
    output_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20))
    duration_ms: Mapped[int] = mapped_column(Integer)
    llm_cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RecoveryAttempt(Base):
    """Phase 3 (LangGraph recovery layer) writes here; the table exists
    now so this migration is the only schema change it ever needs."""

    __tablename__ = "recovery_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"))
    tool_run_id: Mapped[int] = mapped_column(ForeignKey("tool_runs.id"))
    classification: Mapped[str | None] = mapped_column(String(100), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    action_taken: Mapped[str | None] = mapped_column(String(255), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Join key a future FE uses to deep-link into LangSmith.
    langsmith_run_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Escalation(Base):
    __tablename__ = "escalations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"))
    workflow_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_runs.id"), nullable=True
    )
    reason: Mapped[str] = mapped_column(String(500))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)


class AuthSession(Base):
    """Tenant-scoped browser session persistence — the DB-backed
    successor to the flat .auth_state.json file used in the POC."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"))
    storage_state_json: Mapped[dict] = mapped_column(JSON)
    device_trusted: Mapped[bool] = mapped_column(Boolean, default=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Scheduler(Base):
    """One recurring rule picking up invoices in a given status and
    queueing them for the workflow run. Multiple can be active at
    once, independently. target_status is a plain string, not an
    enum/FK on purpose — confirmed as a deliberate "option" (2026-11-18):
    expanding to FAILED / PROCESSED_BUT_NEED_TO_VALIDATE later is then a
    pure validation-layer change, zero migration needed."""

    __tablename__ = "schedulers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    target_status: Mapped[str] = mapped_column(String(40), default="READY_FOR_PROCESSING")
    # Only meaningful when target_status == FAILED — confirmed required
    # (2026-11-23): Aviara Connect gives up waiting on our callback
    # after ~30h on its own end, so re-queueing a FAILED invoice past
    # that point just burns compute on something the caller has
    # already stopped watching (they'll either resend it fresh or a
    # human will follow up manually). Clock starts at Invoice.created_at
    # (ingestion time), matching when Aviara Connect's own 30h window
    # starts. Nullable/unused for every other target_status.
    failure_cutoff_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frequency_unit: Mapped[str] = mapped_column(String(10))  # HOUR | DAY | WEEK | MONTH
    timezone: Mapped[str] = mapped_column(String(50), default="UTC")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Precomputed earliest upcoming fire time across this scheduler's
    # occurrences — lets the tick loop query
    # "WHERE is_active AND next_run_at <= now()" instead of recomputing
    # cron math for every scheduler on every tick.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class SchedulerOccurrence(Base):
    """One fire-point belonging to a Scheduler. The COUNT of these rows
    for a given scheduler_id is "once/twice/thrice" — no separate
    counter column to keep in sync with the actual rows."""

    __tablename__ = "scheduler_occurrences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scheduler_id: Mapped[int] = mapped_column(ForeignKey("schedulers.id"))
    time_of_day: Mapped[str] = mapped_column(String(5))  # "HH:MM", 24h — for HOUR freq, only MM is used
    # Only meaningful (and set) when frequency_unit == WEEK.
    day_of_week: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0=Mon .. 6=Sun
    # Only meaningful (and set) when frequency_unit == MONTH.
    day_of_month: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1-31
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class SchedulerRun(Base):
    """Execution log — one row per time a scheduler actually fired.
    Same auditable-history pattern as WorkflowRun/ToolRun."""

    __tablename__ = "scheduler_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scheduler_id: Mapped[int] = mapped_column(ForeignKey("schedulers.id"))
    ran_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    target_status: Mapped[str] = mapped_column(String(40))  # snapshot, in case it changes later
    invoice_ids_json: Mapped[list] = mapped_column(JSON, default=list)


class User(SQLAlchemyBaseUserTable[int], Base):
    """email/hashed_password/is_active/is_superuser/is_verified come from
    SQLAlchemyBaseUserTable. is_superuser is fastapi-users' own
    bypass-its-permission-checks flag — NOT our RBAC; role is the
    source of truth for that. tenant_id is NULL for superadmin (global)
    and required (service-layer enforced, not DB-enforced, since the
    column must stay nullable for superadmin) for admin.

    last_used_tenant_id is superadmin-only: which organization a
    superadmin is currently "acting as" in the Users page (and only
    there — it does not scope any other resource). NULL means "viewing
    all organizations," the pre-existing default behavior. Meaningless
    for an admin, whose own tenant_id already fixes their organization."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String(20))
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True)
    last_used_tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # Required by fastapi_users_db_sqlalchemy's SQLAlchemyUserDatabase —
    # add_oauth_account() appends to this collection directly.
    oauth_accounts: Mapped[list["OAuthAccount"]] = relationship("OAuthAccount", lazy="joined")


class OAuthAccount(SQLAlchemyBaseOAuthAccountTable[int], Base):
    """oauth_name/access_token/expires_at/refresh_token/account_id/
    account_email come from SQLAlchemyBaseOAuthAccountTable."""

    __tablename__ = "oauth_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class GmailMfaConnection(Base):
    """Singleton in practice (one shared DealerCenter account, one
    inbox) — enforced by the service layer always operating on the
    single existing row, not a DB constraint, same spirit as the
    single global DEALER_CENTER_USERNAME/PASSWORD."""

    __tablename__ = "gmail_mfa_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connected_email: Mapped[str] = mapped_column(String(320))
    access_token: Mapped[str] = mapped_column(String(2048))
    refresh_token: Mapped[str] = mapped_column(String(2048))
    token_expires_at: Mapped[datetime] = mapped_column(DateTime)
    connected_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    connected_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # Set when a refresh_token call fails (Google revoked/expired it) —
    # surfaced on the Integrations page so an admin knows to reconnect
    # instead of silently losing Gmail MFA automation.
    needs_reconnect: Mapped[bool] = mapped_column(Boolean, default=False)


class DealerCenterCredentials(Base):
    """Singleton, same spirit as GmailMfaConnection. Write-only from
    the UI's perspective — the password is never read back out through
    any API response, only ever overwritten."""

    __tablename__ = "dealercenter_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(320))
    password: Mapped[str] = mapped_column(String(1024))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class WebhookApiKey(Base):
    """Authenticates inbound requests to /webhooks/invoices — a public,
    previously-unauthenticated endpoint that production logs showed
    being actively probed for SSRF (see ingestion/jobs.py's
    UnsafeDownloadUrlError). One row per sender (DealerCenter,
    DocuSensa, ...), each independently revocable, so compromising or
    retiring one sender's key never touches another's.

    Only key_hash is ever stored — the raw key is generated, shown to
    the admin exactly once, and never persisted or retrievable again,
    same principle as a password: this table only ever needs to check
    a presented key against what's on file, never read one back out."""

    __tablename__ = "webhook_api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(255))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class Integration(Base):
    """One row per org per integration type (e.g. tenant 7's Flowhub
    connection). Generic on purpose — Flowhub is the first
    integration_type, not a special case; a future, unrelated
    integration reuses this same table with its own type string rather
    than getting a parallel set of tables."""

    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("tenant_id", "integration_type", name="uq_integration_tenant_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"))
    integration_type: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class IntegrationCredential(Base):
    """The org's login for the integration's target app. encrypted_password
    is Fernet ciphertext (see utils/crypto.py) — never plaintext, unlike
    DealerCenterCredentials above, since this holds real third-party
    passwords for many orgs rather than one shared internal account."""

    __tablename__ = "integration_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("integrations.id"), unique=True)
    username: Mapped[str] = mapped_column(String(320))
    encrypted_password: Mapped[str] = mapped_column(String(1024))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)
    updated_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class OutboundWebhook(Base):
    """An org's outbound delivery target for its integration's run
    results. encrypted_signing_secret is Fernet ciphertext when set,
    None when the org hasn't configured one — delivery sends unsigned
    in that case, never blocking on security being configured."""

    __tablename__ = "outbound_webhooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("integrations.id"), unique=True)
    url: Mapped[str] = mapped_column(String(2048))
    encrypted_signing_secret: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class IntegrationRun(Base):
    """One row per run. Deliberately not WorkflowRun — WorkflowRun.invoice_id
    is a required FK baked into workflow/jobs.py's logic, and a Flowhub
    run has no invoice at all."""

    __tablename__ = "integration_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("integrations.id"))
    status: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    webhook_delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    webhook_response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    integration_workflow_id: Mapped[int | None] = mapped_column(
        ForeignKey("integration_workflows.id"), nullable=True
    )


class IntegrationRunStep(Base):
    """One row per tool call within an IntegrationRun — the generic
    analog of ToolRun, which is itself invoice-shaped (required
    invoice_id) and so isn't reused here."""

    __tablename__ = "integration_run_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_run_id: Mapped[int] = mapped_column(ForeignKey("integration_runs.id"))
    step_order: Mapped[int] = mapped_column(Integer)
    tool_name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32))
    output_json: Mapped[dict] = mapped_column(JSON, default=dict)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IntegrationWorkflow(Base):
    """A named, pre-configured report pull for one integration (e.g.
    Flowhub's Accounting-Rec report) — its own webhook destination,
    store, and report type, so two workflows under the same
    Integration row can deliver to two entirely different
    destinations."""

    __tablename__ = "integration_workflows"
    __table_args__ = (UniqueConstraint("integration_id", "workflow_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("integrations.id"))
    workflow_key: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(255))
    report_type: Mapped[str] = mapped_column(String(64))
    store_name: Mapped[str] = mapped_column(String(255))
    webhook_url: Mapped[str] = mapped_column(String(2048))
    encrypted_webhook_secret: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class IntegrationWorkflowSchedule(Base):
    """One recurring schedule per IntegrationWorkflow — structurally
    separate from Scheduler/SchedulerOccurrence/SchedulerRun, which are
    Invoice.status-coupled and don't apply here."""

    __tablename__ = "integration_workflow_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_workflow_id: Mapped[int] = mapped_column(
        ForeignKey("integration_workflows.id"), unique=True
    )
    frequency_unit: Mapped[str] = mapped_column(String(32))
    time_of_day: Mapped[str] = mapped_column(String(8))
    day_of_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    day_of_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
