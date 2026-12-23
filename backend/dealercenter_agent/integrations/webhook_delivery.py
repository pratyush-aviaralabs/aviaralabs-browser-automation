"""Fire-and-forget outbound delivery of an IntegrationRun's result to
its org's configured OutboundWebhook — same "a slow or dead receiver
must never block the caller" reasoning as
ingestion/callback.py's notify_dealercenter_result, just generic across
every integration_type instead of DealerCenter-specific."""

import hashlib
import hmac
import json

import httpx

from ..db.models import IntegrationRun, OutboundWebhook
from ..utils.crypto import decrypt_secret

_TIMEOUT_SECONDS = 5.0


def _build_payload(run: IntegrationRun, integration_type: str) -> dict:
    return {
        "integration_type": integration_type,
        "run_id": run.id,
        "status": run.status,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "failure_reason": run.failure_reason,
    }


def deliver_webhook_result(run: IntegrationRun, webhook: OutboundWebhook | None, *, integration_type: str) -> None:
    run.webhook_delivered = False
    if webhook is None or not webhook.is_active:
        return

    payload = _build_payload(run, integration_type)
    headers: dict[str, str] = {}
    if webhook.encrypted_signing_secret:
        secret = decrypt_secret(webhook.encrypted_signing_secret)
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        headers["X-Flowhub-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    try:
        response = httpx.post(webhook.url, json=payload, headers=headers or None, timeout=_TIMEOUT_SECONDS)
        run.webhook_delivered = True
        run.webhook_response_status = response.status_code
    except Exception:  # noqa: BLE001 - best-effort delivery, never block the caller
        pass


def deliver_workflow_webhook(
    webhook_url: str,
    encrypted_secret: str | None,
    *,
    fields: dict,
    file_name: str,
    file_bytes: bytes,
) -> tuple[bool, int | None]:
    """Fire-and-forget multipart delivery for a report-workflow run.
    Signs only the JSON-serialized fields (not the multipart body,
    whose boundary is random per request and so isn't reproducible by
    the receiver) when a secret is configured."""
    body = json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()
    headers: dict[str, str] = {}
    if encrypted_secret:
        secret = decrypt_secret(encrypted_secret)
        headers["X-Flowhub-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    try:
        response = httpx.post(
            webhook_url,
            data={"payload": body},
            files={"file": (file_name, file_bytes)},
            headers=headers or None,
            timeout=_TIMEOUT_SECONDS,
        )
        return True, response.status_code
    except Exception:  # noqa: BLE001 - best-effort delivery, never block the caller
        return False, None
