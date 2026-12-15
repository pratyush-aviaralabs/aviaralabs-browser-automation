from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.webhook_keys import (
    create_webhook_api_key,
    generate_webhook_api_key,
    hash_webhook_api_key,
    revoke_webhook_api_key,
    verify_webhook_api_key,
)
from dealercenter_agent.db.models import Base, WebhookApiKey


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def test_generate_webhook_api_key_has_the_expected_prefix_and_is_long_enough():
    key = generate_webhook_api_key()
    assert key.startswith("whk_live_")
    assert len(key) >= 32  # high-entropy, not brute-forceable


def test_generate_webhook_api_key_is_different_every_time():
    assert generate_webhook_api_key() != generate_webhook_api_key()


def test_hash_webhook_api_key_is_deterministic_and_not_reversible_looking():
    key = "whk_live_abc123"
    h1 = hash_webhook_api_key(key)
    h2 = hash_webhook_api_key(key)
    assert h1 == h2
    assert h1 != key
    assert len(h1) == 64  # sha256 hex digest


def test_create_webhook_api_key_persists_only_the_hash_not_the_raw_key(session_factory):
    with session_factory() as session:
        row, raw_key = create_webhook_api_key(session, label="DealerCenter")
        session.commit()
        row_id = row.id

    with session_factory() as session:
        stored = session.get(WebhookApiKey, row_id)
        assert stored.label == "DealerCenter"
        assert stored.key_hash == hash_webhook_api_key(raw_key)
        assert stored.key_hash != raw_key
        assert stored.revoked_at is None
        assert stored.expires_at is None
        assert stored.last_used_at is None


def test_verify_webhook_api_key_accepts_a_freshly_created_key(session_factory):
    with session_factory() as session:
        _row, raw_key = create_webhook_api_key(session, label="DocuSensa")
        session.commit()

    with session_factory() as session:
        result = verify_webhook_api_key(session, raw_key)
        assert result is not None
        assert result.label == "DocuSensa"


def test_verify_webhook_api_key_rejects_an_unknown_key(session_factory):
    with session_factory() as session:
        assert verify_webhook_api_key(session, "whk_live_not-a-real-key") is None


def test_verify_webhook_api_key_updates_last_used_at(session_factory):
    with session_factory() as session:
        _row, raw_key = create_webhook_api_key(session, label="DealerCenter")
        session.commit()

    with session_factory() as session:
        verify_webhook_api_key(session, raw_key)

    with session_factory() as session:
        stored = session.query(WebhookApiKey).filter_by(label="DealerCenter").first()
        assert stored.last_used_at is not None


def test_verify_webhook_api_key_rejects_a_revoked_key(session_factory):
    with session_factory() as session:
        row, raw_key = create_webhook_api_key(session, label="DealerCenter")
        session.commit()
        key_id = row.id

    with session_factory() as session:
        assert revoke_webhook_api_key(session, key_id) is True

    with session_factory() as session:
        assert verify_webhook_api_key(session, raw_key) is None


def test_revoke_webhook_api_key_returns_false_for_an_unknown_id(session_factory):
    with session_factory() as session:
        assert revoke_webhook_api_key(session, 999999) is False


def test_verify_webhook_api_key_rejects_an_expired_key(session_factory):
    with session_factory() as session:
        _row, raw_key = create_webhook_api_key(
            session, label="DealerCenter", expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        )
        session.commit()

    with session_factory() as session:
        assert verify_webhook_api_key(session, raw_key) is None


def test_verify_webhook_api_key_accepts_a_not_yet_expired_key(session_factory):
    with session_factory() as session:
        _row, raw_key = create_webhook_api_key(
            session, label="DealerCenter", expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        )
        session.commit()

    with session_factory() as session:
        assert verify_webhook_api_key(session, raw_key) is not None
