"""API-key authentication for /webhooks/invoices — a public endpoint
that production logs showed being actively probed for SSRF (see
ingestion/jobs.py's UnsafeDownloadUrlError). One row per sender
(DealerCenter, DocuSensa, ...), each independently revocable.

Only a key's hash is ever persisted — the raw key is generated, handed
back to the caller exactly once at creation time, and never stored or
retrievable again. Same principle as a password: this module only ever
needs to check a presented key against what's on file, never read one
back out."""

import hashlib
import secrets
from datetime import datetime, timezone

from ..db.models import WebhookApiKey

KEY_PREFIX = "whk_live_"


def generate_webhook_api_key() -> str:
    return f"{KEY_PREFIX}{secrets.token_urlsafe(32)}"


def hash_webhook_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


def create_webhook_api_key(
    session, label: str, expires_at: datetime | None = None, created_by_user_id: int | None = None
) -> tuple[WebhookApiKey, str]:
    raw_key = generate_webhook_api_key()
    row = WebhookApiKey(
        label=label,
        key_hash=hash_webhook_api_key(raw_key),
        expires_at=expires_at,
        created_by_user_id=created_by_user_id,
    )
    session.add(row)
    session.flush()
    return row, raw_key


def verify_webhook_api_key(session, raw_key: str) -> WebhookApiKey | None:
    row = session.query(WebhookApiKey).filter_by(key_hash=hash_webhook_api_key(raw_key)).first()
    if row is None or row.revoked_at is not None:
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if row.expires_at is not None and row.expires_at <= now:
        return None
    row.last_used_at = now
    session.commit()
    return row


def revoke_webhook_api_key(session, key_id: int) -> bool:
    row = session.get(WebhookApiKey, key_id)
    if row is None:
        return False
    row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.commit()
    return True
