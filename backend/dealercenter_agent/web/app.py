"""Dev/ops UI: upload a VIN/stock + invoice PDF, watch the pipeline run
live — left panel is the tool-by-tool execution log, right panel is the
actual browser (via CDP screencast, not a literal embedded window).

Run with: uvicorn dealercenter_agent.web.app:app --reload
"""
import asyncio
import queue
import threading
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select

from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase

from ..auth import users as auth_users_module
from ..auth.backend import current_active_user, user_from_token
from ..auth.tenancy import effective_tenant_id
from ..auth.users import InvalidOAuthLoginError, UserManager
from ..config import DBConfig, StorageConfig
from ..db.engine import get_session_factory
from ..db.models import Invoice, ToolRun, User, Workflow, WorkflowRun
from ..db.seed import seed_superadmin_and_tenant
from ..ingestion import status as s
from ..ingestion.callback import dealercenter_result_for_invoice, sync_dealercenter_result
from ..queue.connection import get_invoice_ingestion_queue, get_workflow_run_queue
from ..queue.session_lock import release_all_held_locks
from ..workflow.jobs import process_workflow_run
from .auth import invalid_oauth_login_handler, router as auth_router
from .oauth_redirect import OAuthCallbackRedirectMiddleware
from .gmail_integration import router as gmail_integration_router
from .integrations_flowhub import router as integrations_flowhub_router
from .organizations import router as organizations_router
from .runner import MfaWaiter, run_inspector_session, run_login_refresh_session, run_pipeline
from .schedulers import router as schedulers_router
from .users import router as users_router
from .webhooks import router as webhooks_router

app = FastAPI()
app.include_router(webhooks_router)
app.include_router(schedulers_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(organizations_router)
app.include_router(gmail_integration_router)
app.include_router(integrations_flowhub_router)
app.add_exception_handler(InvalidOAuthLoginError, invalid_oauth_login_handler)
app.add_middleware(OAuthCallbackRedirectMiddleware)

STATIC_DIR = Path(__file__).parent / "static"
# The built React SPA (frontend/dist, produced by `npm run build`) —
# the 6 ported pages below all serve its index.html and share its
# bundled assets; Live Run (/app-relay, index.html) stays on the old
# static files and is untouched.
FRONTEND_DIST_DIR = Path(__file__).resolve().parents[3] / "frontend" / "dist"
app.mount(
    "/assets",
    StaticFiles(directory=FRONTEND_DIST_DIR / "assets", check_dir=False),
    name="spa-assets",
)
_SESSION_FACTORY = get_session_factory(DBConfig())

# A real PDF for the UI's "Send test payload" / "Start load test" buttons
# to embed, so those exercise an actual successful ingestion rather than
# always hitting a dead URL. Dev-only — reused as the fixture tests
# already use, not a stand-in for real invoice data.
SAMPLE_INVOICE_PDF_PATH = Path(__file__).resolve().parents[2] / "tests" / "invoices" / "invoice-6ae29dc7ec582be7587b312c.pdf"


@app.get("/dev/sample-invoice.pdf")
async def dev_sample_invoice_pdf():
    return FileResponse(SAMPLE_INVOICE_PDF_PATH, media_type="application/pdf")


# Confirmed required (2026-11-18): every static page/asset here is dev
# tooling that gets edited constantly, and a plain FileResponse (even
# with its own ETag/Last-Modified) only revalidates if the browser
# bothers to ask — a normal navigation/reload often just reuses the
# cached copy and never does, so edits silently stop reaching the
# browser. no-cache forces that revalidation on every load; these are
# tiny files, the extra round-trip is negligible.
def _no_cache_file(path: Path, media_type: str) -> FileResponse:
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-cache"})


@app.get("/theme.css")
async def theme_css():
    return _no_cache_file(STATIC_DIR / "theme.css", "text/css")


@app.get("/auth.js")
async def auth_js():
    return _no_cache_file(STATIC_DIR / "auth.js", "application/javascript")


@app.get("/theme.js")
async def theme_js():
    return _no_cache_file(STATIC_DIR / "theme.js", "application/javascript")


@app.get("/login.html")
@app.get("/login")
async def login_page():
    # Both paths registered: /login is this SPA's own clean URL;
    # /login.html stays as an alias because Live Run's own, untouched
    # auth.js hardcodes window.location.href = "/login.html" for its
    # own 401 handling.
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


@app.get("/favicon.svg")
async def favicon():
    # frontend/dist (gitignored, produced by `npm run build`) is only
    # partially mounted — /assets above, not the directory itself — so
    # index.html's <link rel="icon" href="/favicon.svg"> 404s on every
    # migrated page without this explicit route. Checked at request
    # time, not import time, so a missing build just 404s here instead
    # of crashing the whole app on import (same reasoning as the
    # check_dir=False StaticFiles mount above).
    favicon_path = FRONTEND_DIST_DIR / "favicon.svg"
    if not favicon_path.is_file():
        raise HTTPException(404, "favicon.svg not found — run `npm run build` in frontend/")
    return _no_cache_file(favicon_path, "image/svg+xml")


@app.get("/aviara-relay-logo.avif")
async def relay_logo():
    return _no_cache_file(STATIC_DIR / "aviara-relay-logo.avif", "image/avif")


@app.get("/aviara-relay-light-logo.avif")
async def relay_logo_light():
    return _no_cache_file(STATIC_DIR / "aviara-relay-light-logo.avif", "image/avif")


def _invoice_to_dict(invoice: Invoice) -> dict:
    return {
        "id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "vendor_name": invoice.vendor_name,
        "grand_total": float(invoice.grand_total),
        "invoice_date": invoice.invoice_date.isoformat(),
        "vin": invoice.vin,
        "stock_number": invoice.stock_number,
        "status": invoice.status,
        "failure_category": invoice.failure_category,
        "category": (invoice.payload_json or {}).get("category", "Repair"),
        "local_pdf_path": invoice.local_pdf_path,
    }


class RunState:
    def __init__(self):
        self.clients: list[WebSocket] = []
        self.mfa_waiter: MfaWaiter | None = None
        # Present for every session now, pipeline or Inspector — every
        # run ends by staying open for live click-to-interact/inspect on
        # whatever page it stopped on (see runner.py's _interactive_loop).
        self.commands: "queue.Queue[dict]" = queue.Queue()
        self.stop_event: threading.Event = threading.Event()


RUNS: dict[str, RunState] = {}
_MAIN_LOOP: asyncio.AbstractEventLoop | None = None

# Only one browser session (pipeline run or Inspector) is allowed to be
# active at a time. Running two concurrently against the same account
# was the actual cause of a real bug: both wrote to the same
# .auth_state.json file at once, and the frontend's single screencast
# image/log panel can't tell two sessions' frames/logs apart anyway —
# they just interleaved, which is what looked like a broken login.
_ACTIVE_RUN_ID: str | None = None


def _active_session_running() -> bool:
    if _ACTIVE_RUN_ID is None:
        return False
    state = RUNS.get(_ACTIVE_RUN_ID)
    return state is not None and not state.stop_event.is_set()


@app.on_event("startup")
async def _capture_loop() -> None:
    global _MAIN_LOOP
    _MAIN_LOOP = asyncio.get_running_loop()


@app.on_event("startup")
def _seed_auth_data() -> None:
    with _SESSION_FACTORY() as session:
        seed_superadmin_and_tenant(session)


@app.on_event("shutdown")
def _release_session_locks_on_shutdown() -> None:
    # Confirmed live (2026-12-10): `systemctl restart` sends SIGTERM to
    # this whole process mid-session, abandoning whatever background
    # thread was holding the cross-process Redis session lock without
    # ever reaching its own try/finally release — every other /run,
    # /login/refresh, and /inspect/start then 409s for up to the lock's
    # 30-minute TTL. Uvicorn runs this ASGI shutdown hook on a graceful
    # SIGTERM before the process exits, so release whatever this
    # process is still holding right here instead of waiting on the TTL
    # (a SIGKILL/OOM-kill still has no graceful hook to run at all —
    # the TTL remains the backstop for that case).
    release_all_held_locks()


def _broadcast(run_id: str, payload: dict) -> None:
    """Called from the pipeline's background thread — hops onto the main
    asyncio loop to actually send, since WebSocket.send_json is a
    coroutine and this thread doesn't have its own event loop."""
    state = RUNS.get(run_id)
    if not state or _MAIN_LOOP is None:
        return
    for ws in list(state.clients):
        asyncio.run_coroutine_threadsafe(_safe_send(ws, payload), _MAIN_LOOP)


async def _safe_send(ws: WebSocket, payload: dict) -> None:
    try:
        await ws.send_json(payload)
    except Exception:
        pass  # client may have disconnected mid-run


@app.get("/")
async def landing_page():
    # Marketing landing page. Its own CTAs ("Open Relay", "Start
    # automating", "Get started with Relay") link to /app-relay directly —
    # Live Run's own requireAuth() (auth.js) bounces an unauthenticated
    # visitor to /login from there, so this route needs no auth check of
    # its own.
    return _no_cache_file(STATIC_DIR / "aviara_browserops_landing_v2.html", "text/html")


@app.get("/app-relay")
async def index():
    return _no_cache_file(STATIC_DIR / "index.html", "text/html")


@app.get("/app-relay/invoices.html")
@app.get("/app-relay/invoices")
async def invoices_page():
    # Both paths registered: the clean one is this SPA's own route;
    # .html stays as an alias because Live Run's own, untouched sidebar
    # markup (index.html) hardcodes "/app-relay/invoices.html".
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


# Allow-listed, not interpolated directly into SQL — the UI's sort
# dropdown/column-header clicks send sort_by as a plain string, so this
# mapping is what keeps that from ever becoming an arbitrary-column
# (or injection) risk.
_INVOICE_SORT_COLUMNS = {
    "invoice_date": Invoice.invoice_date,
    "invoice_number": Invoice.invoice_number,
    "vendor_name": Invoice.vendor_name,
    "grand_total": Invoice.grand_total,
    "status": Invoice.status,
}


@app.get("/invoices")
async def list_invoices(
    page: int = 1,
    page_size: int = 10,
    search: str | None = None,
    status: str | None = None,
    failure_category: str | None = None,
    sort_by: str = "invoice_date",
    sort_dir: str = "desc",
    user: User = Depends(current_active_user),
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    sort_column = _INVOICE_SORT_COLUMNS.get(sort_by, Invoice.invoice_date)
    order = sort_column.asc() if sort_dir == "asc" else sort_column.desc()

    with _SESSION_FACTORY() as session:
        query = select(Invoice)
        count_query = select(func.count()).select_from(Invoice)
        tenant_id = effective_tenant_id(user)
        if tenant_id is not None:
            query = query.where(Invoice.tenant_id == tenant_id)
            count_query = count_query.where(Invoice.tenant_id == tenant_id)
        if status:
            query = query.where(Invoice.status == status)
            count_query = count_query.where(Invoice.status == status)
        if failure_category:
            query = query.where(Invoice.failure_category == failure_category)
            count_query = count_query.where(Invoice.failure_category == failure_category)
        if search:
            like = f"%{search}%"
            # Search, not filter — this doesn't affect which invoices are
            # selectable/queueable (that's NOT_QUEUEABLE_STATUSES, applied
            # per-row in the UI regardless of what's currently searched/
            # filtered/sorted) — only which rows the table shows.
            condition = or_(
                Invoice.invoice_number.ilike(like),
                Invoice.vendor_name.ilike(like),
                Invoice.vin.ilike(like),
                Invoice.stock_number.ilike(like),
            )
            query = query.where(condition)
            count_query = count_query.where(condition)
        total = session.scalar(count_query)
        rows = session.scalars(
            query.order_by(order, Invoice.id.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
    return {
        "items": [_invoice_to_dict(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


# Plain def, not async def — confirmed required (2026-11-18): these two
# get polled every ~1.5s by the UI's load-test panel at the same time
# hundreds of webhook POSTs are in flight. async def with a blocking
# SQLAlchemy call inside serializes everything on one event-loop
# thread; def lets FastAPI run it in its worker threadpool instead, so
# polling doesn't queue up behind the burst it's trying to observe.
#
# Registered BEFORE /invoices/{invoice_id} — confirmed required
# (2026-11-18): route matching is registration-order, and
# "status-by-prefix" syntactically matches {invoice_id}'s single-segment
# pattern; once matched there, FastAPI's int conversion fails and
# returns 422 without ever trying this route. Defining this one first
# means literal "status-by-prefix" matches here first instead.
@app.get("/invoices/status-by-prefix")
def invoices_status_by_prefix(prefix: str, user: User = Depends(current_active_user)):
    with _SESSION_FACTORY() as session:
        matches = select(Invoice).where(Invoice.invoice_number.like(f"{prefix}%"))
        tenant_id = effective_tenant_id(user)
        if tenant_id is not None:
            matches = matches.where(Invoice.tenant_id == tenant_id)
        total = session.scalar(select(func.count()).select_from(matches.subquery()))
        ready = session.scalar(
            select(func.count()).select_from(matches.where(Invoice.status == s.READY_FOR_PROCESSING).subquery())
        )
        failed = session.scalar(
            select(func.count()).select_from(
                matches.where(Invoice.status.in_(s.INGESTION_FAILURE_STATUSES)).subquery()
            )
        )
    return {"total": total, "ready": ready, "failed": failed, "in_flight": total - ready - failed}


@app.get("/invoices/failure-categories")
def invoices_failure_categories(user: User = Depends(current_active_user)):
    """Distinct failure categories currently present on FAILED invoices,
    with counts — feeds the Invoices page's "Failure reason" filter
    dropdown. Registered before /invoices/{invoice_id} — same
    registration-order reasoning as status-by-prefix above."""
    with _SESSION_FACTORY() as session:
        query = select(Invoice.failure_category, func.count()).where(Invoice.failure_category.is_not(None))
        tenant_id = effective_tenant_id(user)
        if tenant_id is not None:
            query = query.where(Invoice.tenant_id == tenant_id)
        rows = session.execute(query.group_by(Invoice.failure_category).order_by(func.count().desc())).all()
    return {"categories": [{"category": category, "count": count} for category, count in rows]}


@app.get("/queue/status")
def queue_status(user: User = Depends(current_active_user)):
    return {"depth": get_invoice_ingestion_queue().count}


@app.get("/workflow-queue/status")
def workflow_queue_status(user: User = Depends(current_active_user)):
    return {"depth": get_workflow_run_queue().count}


# Can't select these for (re-)queueing — already in flight. Any other
# status (including FAILED and PROCESSED_BUT_NEED_TO_VALIDATE) is
# fair game to retry; the UI doesn't gatekeep what you choose to retry.
_NOT_QUEUEABLE_STATUSES = {s.QUEUED, s.RUNNING}


@app.post("/invoices/bulk-run")
def bulk_run_invoices(body: dict, user: User = Depends(current_active_user)):
    invoice_ids = body.get("invoice_ids") or []
    if not invoice_ids:
        raise HTTPException(422, "invoice_ids must not be empty")

    queued_ids: list[int] = []
    skipped: list[dict] = []
    tenant_id = effective_tenant_id(user)
    with _SESSION_FACTORY() as session:
        for invoice_id in invoice_ids:
            invoice = session.get(Invoice, invoice_id)
            # A tenant mismatch reads identically to "not found" — a
            # plain admin must not learn another org's invoice exists
            # just by trying to queue its id.
            if invoice is None or (tenant_id is not None and invoice.tenant_id != tenant_id):
                skipped.append({"id": invoice_id, "reason": "not found"})
                continue
            if invoice.status in _NOT_QUEUEABLE_STATUSES:
                skipped.append({"id": invoice_id, "reason": f"already {invoice.status}"})
                continue
            invoice.status = s.QUEUED
            queued_ids.append(invoice_id)
        session.commit()

    workflow_queue = get_workflow_run_queue()
    for invoice_id in queued_ids:
        workflow_queue.enqueue(process_workflow_run, invoice_id)

    return {"queued": queued_ids, "skipped": skipped}


@app.post("/invoices/{invoice_id}/sync-callback")
def sync_invoice_callback(invoice_id: int, user: User = Depends(current_active_user)):
    """Manual "Sync Aviara Connect" button — resends the invoice's
    CURRENT status to its callback_url on demand, for when the
    automated callback never arrived or the sender wants to re-confirm
    without re-running the whole workflow."""
    tenant_id = effective_tenant_id(user)
    with _SESSION_FACTORY() as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is None or (tenant_id is not None and invoice.tenant_id != tenant_id):
            raise HTTPException(404, "invoice not found")

        result = dealercenter_result_for_invoice(session, invoice)
        if result is None:
            raise HTTPException(
                422, f"invoice status {invoice.status!r} has no terminal result to sync yet"
            )
        status, message = result
        sync_result = sync_dealercenter_result(invoice, status=status, message=message)

    if not sync_result.ok:
        raise HTTPException(502, f"callback delivery failed: {sync_result.error}")
    return {"ok": True, "status": sync_result.status, "message": sync_result.message}


@app.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: int, user: User = Depends(current_active_user)):
    tenant_id = effective_tenant_id(user)
    with _SESSION_FACTORY() as session:
        invoice = session.get(Invoice, invoice_id)
    if invoice is None or (tenant_id is not None and invoice.tenant_id != tenant_id):
        raise HTTPException(404, "invoice not found")
    return _invoice_to_dict(invoice)


@app.get("/app-relay/workflow-runs.html")
@app.get("/app-relay/workflow-runs")
async def workflow_runs_page():
    # .html alias kept for Live Run's own hardcoded sidebar link — see
    # invoices_page's comment above.
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


@app.get("/app-relay/schedulers.html")
@app.get("/app-relay/schedulers")
async def schedulers_page():
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


@app.get("/app-relay/integrations.html")
@app.get("/app-relay/integrations")
async def integrations_page():
    # .html alias also kept because gmail_integration.py's own OAuth
    # callback redirect target is hardcoded to this literal path.
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


@app.get("/app-relay/organizations.html")
@app.get("/app-relay/organizations")
async def organizations_page():
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


@app.get("/app-relay/users")
async def users_page():
    # Brand new page — no .html alias needed, nothing outside this SPA
    # ever hardcoded a path to it.
    return _no_cache_file(FRONTEND_DIST_DIR / "index.html", "text/html")


# Same allow-list reasoning as _INVOICE_SORT_COLUMNS.
_WORKFLOW_RUN_SORT_COLUMNS = {
    "started_at": WorkflowRun.started_at,
    "finished_at": WorkflowRun.finished_at,
    "status": WorkflowRun.status,
}


@app.get("/workflow-runs/failure-categories")
def workflow_runs_failure_categories(user: User = Depends(current_active_user)):
    """Same purpose as /invoices/failure-categories, for the Workflow
    Runs page's own filter dropdown. Registered before
    /workflow-runs/{run_id} — same registration-order reasoning as
    status-by-prefix."""
    with _SESSION_FACTORY() as session:
        query = select(WorkflowRun.failure_category, func.count()).where(WorkflowRun.failure_category.is_not(None))
        tenant_id = effective_tenant_id(user)
        if tenant_id is not None:
            # WorkflowRun has no tenant_id of its own — resolve through
            # its invoice, same join style /workflow-runs' own search
            # already uses for invoice_number.
            matching_invoice_ids = select(Invoice.id).where(Invoice.tenant_id == tenant_id)
            query = query.where(WorkflowRun.invoice_id.in_(matching_invoice_ids))
        rows = session.execute(query.group_by(WorkflowRun.failure_category).order_by(func.count().desc())).all()
    return {"categories": [{"category": category, "count": count} for category, count in rows]}


@app.get("/workflow-runs")
async def list_workflow_runs(
    page: int = 1,
    page_size: int = 10,
    search: str | None = None,
    status: str | None = None,
    failure_category: str | None = None,
    sort_by: str = "started_at",
    sort_dir: str = "desc",
    user: User = Depends(current_active_user),
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    sort_column = _WORKFLOW_RUN_SORT_COLUMNS.get(sort_by, WorkflowRun.started_at)
    order = sort_column.asc() if sort_dir == "asc" else sort_column.desc()

    with _SESSION_FACTORY() as session:
        query = select(WorkflowRun)
        count_query = select(func.count()).select_from(WorkflowRun)
        tenant_id = effective_tenant_id(user)
        if tenant_id is not None:
            tenant_invoice_ids = select(Invoice.id).where(Invoice.tenant_id == tenant_id)
            query = query.where(WorkflowRun.invoice_id.in_(tenant_invoice_ids))
            count_query = count_query.where(WorkflowRun.invoice_id.in_(tenant_invoice_ids))
        if status:
            query = query.where(WorkflowRun.status == status)
            count_query = count_query.where(WorkflowRun.status == status)
        if failure_category:
            query = query.where(WorkflowRun.failure_category == failure_category)
            count_query = count_query.where(WorkflowRun.failure_category == failure_category)
        if search:
            # WorkflowRun has no invoice_number of its own — resolve
            # matching invoice ids first, same as how the rest of this
            # endpoint already looks invoices up per-row below.
            matching_invoice_ids = select(Invoice.id).where(Invoice.invoice_number.ilike(f"%{search}%"))
            query = query.where(WorkflowRun.invoice_id.in_(matching_invoice_ids))
            count_query = count_query.where(WorkflowRun.invoice_id.in_(matching_invoice_ids))
        total = session.scalar(count_query)
        rows = session.scalars(
            query.order_by(order, WorkflowRun.id.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        items = []
        for run in rows:
            invoice = session.get(Invoice, run.invoice_id)
            workflow = session.get(Workflow, run.workflow_id)
            items.append(
                {
                    "id": run.id,
                    "invoice_id": run.invoice_id,
                    "invoice_number": invoice.invoice_number if invoice else None,
                    "workflow_name": workflow.name if workflow else None,
                    "status": run.status,
                    "failure_category": run.failure_category,
                    "started_at": run.started_at.isoformat() if run.started_at else None,
                    "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                }
            )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@app.get("/workflow-runs/{run_id}")
async def get_workflow_run(run_id: int, user: User = Depends(current_active_user)):
    tenant_id = effective_tenant_id(user)
    with _SESSION_FACTORY() as session:
        run = session.get(WorkflowRun, run_id)
        if run is None:
            raise HTTPException(404, "workflow run not found")
        invoice = session.get(Invoice, run.invoice_id)
        if tenant_id is not None and (invoice is None or invoice.tenant_id != tenant_id):
            raise HTTPException(404, "workflow run not found")
        workflow = session.get(Workflow, run.workflow_id)
        steps = session.scalars(
            select(ToolRun)
            .where(ToolRun.workflow_run_id == run.id)
            .order_by(ToolRun.started_at.asc(), ToolRun.id.asc())
        ).all()
        return {
            "id": run.id,
            "invoice_number": invoice.invoice_number if invoice else None,
            "workflow_name": workflow.name if workflow else None,
            "status": run.status,
            "failure_category": run.failure_category,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "steps": [
                {
                    "tool_name": step.tool_name,
                    "status": step.status,
                    "duration_ms": step.duration_ms,
                    "started_at": step.started_at.isoformat() if step.started_at else None,
                    "finished_at": step.finished_at.isoformat() if step.finished_at else None,
                    "input_json": step.input_json,
                    "output_json": step.output_json,
                }
                for step in steps
            ],
        }


@app.post("/run")
async def start_run(
    vin: str = Form(""),
    stock_number: str = Form(""),
    vendor_name: str = Form(...),
    invoice_number: str = Form(...),
    category: str = Form(...),
    cost: str = Form(...),
    invoice_date: str = Form(...),
    pdf: UploadFile | None = File(None),
    # Set when the form was prefilled from an invoice that's already
    # been ingested (see invoices.html's prefill banner) — its file was
    # already downloaded by the ingestion job, so Run can use that
    # instead of making the user re-upload a copy of the same PDF.
    existing_pdf_path: str = Form(""),
    user: User = Depends(current_active_user),
):
    global _ACTIVE_RUN_ID
    if _active_session_running():
        raise HTTPException(409, "A session is already active — close it before starting another.")

    storage = StorageConfig()
    storage.storage_local_path.mkdir(parents=True, exist_ok=True)

    if pdf is not None and pdf.filename:
        run_id = uuid.uuid4().hex
        pdf_path = storage.storage_local_path / f"{run_id}.pdf"
        pdf_path.write_bytes(await pdf.read())
    elif existing_pdf_path:
        # existing_pdf_path is client-submitted form data — resolve and
        # confirm it's actually inside storage_local_path before trusting
        # it, so a tampered value can't be used to read an arbitrary file
        # off disk.
        resolved = (storage.storage_local_path / Path(existing_pdf_path).name).resolve()
        if resolved.parent != storage.storage_local_path.resolve() or not resolved.is_file():
            raise HTTPException(422, "existing_pdf_path does not refer to a file in storage")
        run_id = uuid.uuid4().hex
        pdf_path = resolved
    else:
        raise HTTPException(422, "either pdf or existing_pdf_path is required")

    _ACTIVE_RUN_ID = run_id

    state = RunState()
    RUNS[run_id] = state
    mfa_waiter = MfaWaiter(emit=lambda payload: _broadcast(run_id, payload))
    state.mfa_waiter = mfa_waiter

    thread = threading.Thread(
        target=run_pipeline,
        kwargs=dict(
            vin=vin or None,
            stock_number=stock_number or None,
            vendor_name=vendor_name,
            invoice_number=invoice_number,
            category=category,
            cost=Decimal(cost),
            invoice_date=datetime.strptime(invoice_date, "%Y-%m-%d").date(),
            local_pdf_path=str(pdf_path),
            emit=lambda payload: _broadcast(run_id, payload),
            mfa_waiter=mfa_waiter,
            commands=state.commands,
            stop_event=state.stop_event,
        ),
        daemon=True,
    )
    thread.start()
    return {"run_id": run_id}


@app.post("/inspect/start")
async def start_inspector(user: User = Depends(current_active_user)):
    global _ACTIVE_RUN_ID
    if _active_session_running():
        raise HTTPException(409, "A session is already active — close it before starting another.")

    run_id = uuid.uuid4().hex
    _ACTIVE_RUN_ID = run_id
    state = RunState()
    RUNS[run_id] = state
    mfa_waiter = MfaWaiter(emit=lambda payload: _broadcast(run_id, payload))
    state.mfa_waiter = mfa_waiter

    thread = threading.Thread(
        target=run_inspector_session,
        args=(lambda payload: _broadcast(run_id, payload), mfa_waiter, state.commands, state.stop_event),
        daemon=True,
    )
    thread.start()
    return {"run_id": run_id}


def _run_login_refresh_and_release(run_id: str, emit, mfa_waiter: MfaWaiter) -> None:
    """Unlike /run and /inspect/start, login/refresh has no interactive
    loop afterward — run_login_refresh_session() returns the instant
    login finishes, success or failure, with nothing left for a client
    to click/inspect. _active_session_running() otherwise only clears
    on a clean WebSocket disconnect with zero remaining clients, which
    confirmed live never happens here: the page can navigate away, lose
    its tab, or simply never send a close frame, leaving _ACTIVE_RUN_ID
    "active" forever and every future /login/refresh (and /run and
    /inspect/start) permanently 409ing until the process restarts. This
    thread's own completion is a reliable, independent signal — release
    the guard here rather than waiting on the client."""
    try:
        run_login_refresh_session(emit, mfa_waiter)
    finally:
        state = RUNS.get(run_id)
        if state is not None:
            state.stop_event.set()


@app.post("/login/refresh")
async def start_login_refresh(user: User = Depends(current_active_user)):
    """Login-only, no interactive loop afterward — refreshes
    .auth_state.json with a human handling MFA live, so the headless
    workflow-run queue (which can't) has a valid session to load."""
    global _ACTIVE_RUN_ID
    if _active_session_running():
        raise HTTPException(409, "A session is already active — close it before starting another.")

    run_id = uuid.uuid4().hex
    _ACTIVE_RUN_ID = run_id
    state = RunState()
    RUNS[run_id] = state
    mfa_waiter = MfaWaiter(emit=lambda payload: _broadcast(run_id, payload))
    state.mfa_waiter = mfa_waiter

    thread = threading.Thread(
        target=_run_login_refresh_and_release,
        args=(run_id, lambda payload: _broadcast(run_id, payload), mfa_waiter),
        daemon=True,
    )
    thread.start()
    return {"run_id": run_id}


async def _user_from_ws_token(token: str | None):
    """Browsers can't attach a custom Authorization header to a
    WebSocket upgrade request — the JWT travels as a query param
    instead, validated here the same way current_active_user validates
    it for HTTP routes. No Depends() resolution is available on a raw
    WebSocket handler, so the UserManager chain is built by hand,
    mirroring auth/users.py's get_user_db/get_user_manager."""
    if not token:
        return None
    async with auth_users_module._ASYNC_SESSION_FACTORY() as session:
        user_db = SQLAlchemyUserDatabase(session, auth_users_module.User, oauth_account_table=auth_users_module.OAuthAccount)
        user_manager = UserManager(user_db)
        user = await user_from_token(token, user_manager)
        # read_token() has no notion of "active" (unlike
        # current_active_user's HTTP-route equivalent) — without this,
        # a deactivated user's still-unexpired JWT could keep driving a
        # live browser session over this socket.
        if user is not None and not user.is_active:
            return None
        return user


@app.websocket("/ws/{run_id}")
async def ws_endpoint(websocket: WebSocket, run_id: str):
    token = websocket.query_params.get("token")
    user = await _user_from_ws_token(token)
    if user is None:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    state = RUNS.get(run_id)
    if state is None:
        await websocket.close()
        return
    state.clients.append(websocket)
    try:
        while True:
            msg = await websocket.receive_json()
            if msg.get("type") == "mfa_code" and state.mfa_waiter:
                state.mfa_waiter.submit_code(msg.get("code", ""))
            elif msg.get("type") in ("click", "type"):
                state.commands.put(msg)
    except WebSocketDisconnect:
        state.clients.remove(websocket)
        if not state.clients:
            # Last viewer left — stop driving a browser nobody can see
            # or click anymore (works for both a pipeline run and an
            # Inspector session, since both now end in the same
            # interactive loop).
            state.stop_event.set()
