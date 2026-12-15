"""Invoice ingestion webhook + its status-check callback. The webhook
handler always creates a fresh Invoice row and enqueues the slow part —
downloading the PDF — onto Redis/RQ (see ingestion/jobs.py), so the
sender's webhook ack is never held up by a blob-storage download.

Confirmed required (2026-11-18): duplicate invoice_id deliveries are
deliberately NOT deduped at this layer — every delivery, including a
resend of the same invoice_id, creates its own Invoice row and runs
through the full pipeline. A true duplicate still gets caught
downstream, at the point that actually matters: CostAddTool's own
memo-matching check against DealerCenter's live data, which reports
EXISTS instead of adding a second entry (see ingestion/callback.py's
created/exists mapping).

Both handlers are plain `def`, not `async def` — confirmed required
(2026-11-18, found via a 500-request burst load test): `async def` with
synchronous SQLAlchemy calls inside blocks the single event-loop thread
for every concurrent request, which under a webhook burst caused
requests to pile up and time out client-side. A sync `def` endpoint has
FastAPI run it in its worker threadpool instead, so concurrent webhook
deliveries actually run concurrently rather than serializing on one
thread."""

from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from ..auth.backend import require_superadmin
from ..auth.webhook_keys import create_webhook_api_key, revoke_webhook_api_key, verify_webhook_api_key
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Invoice, Tenant, User, WebhookApiKey
from ..ingestion import status as s
from ..ingestion.jobs import process_invoice_ingestion
from ..ingestion.mapper import InvalidWebhookPayload, invoice_fields_from_payload
from ..queue.connection import get_invoice_ingestion_queue

router = APIRouter()

_SESSION_FACTORY = get_session_factory(DBConfig())


def _get_or_create_default_tenant(session) -> Tenant:
    tenant = session.scalar(select(Tenant).limit(1))
    if tenant is None:
        tenant = Tenant(name="Default Tenant")
        session.add(tenant)
        session.flush()
    return tenant


def _require_webhook_api_key(
    x_webhook_api_key: str | None = Header(default=None),
) -> WebhookApiKey:
    # Public, unauthenticated-until-now endpoint — production logs
    # showed it being actively probed for SSRF via file_url (see
    # ingestion/jobs.py's UnsafeDownloadUrlError). One key per sender
    # (DealerCenter, DocuSensa, ...), checked by hash — see
    # auth/webhook_keys.py for why only the hash is ever stored.
    if not x_webhook_api_key:
        raise HTTPException(401, "missing X-Webhook-Api-Key header")
    with _SESSION_FACTORY() as session:
        key = verify_webhook_api_key(session, x_webhook_api_key)
    if key is None:
        raise HTTPException(401, "invalid or revoked API key")
    return key


@router.post("/webhooks/invoices")
def ingest_invoice_webhook(payload: dict, _api_key: WebhookApiKey = Depends(_require_webhook_api_key)):
    try:
        fields = invoice_fields_from_payload(payload)
    except InvalidWebhookPayload as exc:
        raise HTTPException(422, str(exc))

    with _SESSION_FACTORY() as session:
        tenant = _get_or_create_default_tenant(session)
        invoice = Invoice(
            tenant_id=tenant.id,
            invoice_number=fields["invoice_number"],
            vendor_name=fields["vendor_name"],
            grand_total=fields["grand_total"],
            invoice_date=fields["invoice_date"],
            vin=fields["vin"],
            po_number=fields["po_number"],
            stock_number=fields["stock_number"],
            status=s.RECEIVED,
            external_invoice_id=fields["external_invoice_id"],
            callback_url=fields["callback_url"],
            callback_token=fields["callback_token"],
            payload_json={
                "category": fields["category"],
                "file_url": fields["file_url"],
                "attachments": fields["attachments"],
                "raw_data": fields["raw_data"],
            },
        )
        session.add(invoice)
        session.commit()
        invoice_id = invoice.id

        try:
            get_invoice_ingestion_queue().enqueue(process_invoice_ingestion, invoice_id)
        except Exception as exc:
            # Confirmed live (2026-11-18): if enqueue fails (Redis down)
            # after the row's already committed, leaving it behind as a
            # dead row stuck at RECEIVED forever (nothing will ever pick
            # it up) is worse than losing it — roll the insert back so
            # the sender's retry creates a fresh row that actually gets
            # queued, instead of accumulating permanently-stuck rows.
            session.delete(invoice)
            session.commit()
            raise HTTPException(503, f"failed to enqueue ingestion job: {exc}")

    return {"status": "accepted", "invoice_id": invoice_id}


class WebhookApiKeyCreateRequest(BaseModel):
    label: str
    expires_at: datetime | None = None


class WebhookApiKeyCreateResponse(BaseModel):
    id: int
    label: str
    raw_key: str
    created_at: datetime
    expires_at: datetime | None


class WebhookApiKeyResponse(BaseModel):
    id: int
    label: str
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None


def _to_key_response(row: WebhookApiKey) -> WebhookApiKeyResponse:
    return WebhookApiKeyResponse(
        id=row.id, label=row.label, created_at=row.created_at,
        expires_at=row.expires_at, revoked_at=row.revoked_at, last_used_at=row.last_used_at,
    )


@router.post("/webhook-api-keys", status_code=201, response_model=WebhookApiKeyCreateResponse)
def post_webhook_api_key(body: WebhookApiKeyCreateRequest, actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        row, raw_key = create_webhook_api_key(
            session, label=body.label, expires_at=body.expires_at, created_by_user_id=actor.id
        )
        session.commit()
        return WebhookApiKeyCreateResponse(
            id=row.id, label=row.label, raw_key=raw_key, created_at=row.created_at, expires_at=row.expires_at,
        )


@router.get("/webhook-api-keys", response_model=list[WebhookApiKeyResponse])
def list_webhook_api_keys(actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        rows = session.query(WebhookApiKey).order_by(WebhookApiKey.created_at.desc()).all()
        return [_to_key_response(row) for row in rows]


@router.post("/webhook-api-keys/{key_id}/revoke", status_code=204)
def post_revoke_webhook_api_key(key_id: int, actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        if not revoke_webhook_api_key(session, key_id):
            raise HTTPException(404, f"no webhook API key with id {key_id}")


@router.get("/organization/connectors/dealercenter/callback/{token}/")
def invoice_ingestion_status(token: str):
    with _SESSION_FACTORY() as session:
        # Duplicates are now allowed (see module docstring), so more
        # than one row can share the same callback_token — e.g. an
        # exact retry delivered with the same callback_url. Always
        # resolve to the most recently created one.
        invoice = session.scalar(
            select(Invoice).where(Invoice.callback_token == token).order_by(Invoice.id.desc())
        )
    if invoice is None:
        raise HTTPException(404, "unknown callback token")
    return {
        "invoice_id": invoice.external_invoice_id,
        "invoice_number": invoice.invoice_number,
        "status": invoice.status,
        "local_pdf_path": invoice.local_pdf_path,
    }
