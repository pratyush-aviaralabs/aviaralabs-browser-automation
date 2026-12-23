import hashlib
import hmac
import json

import httpx
import pytest

from dealercenter_agent.db.models import IntegrationRun, OutboundWebhook
from dealercenter_agent.integrations.webhook_delivery import deliver_webhook_result


def test_no_webhook_configured_is_a_clean_noop():
    run = IntegrationRun(integration_id=1, status="success")
    deliver_webhook_result(run, None, integration_type="flowhub")
    assert run.webhook_delivered is False
    assert run.webhook_response_status is None


def test_posts_payload_and_records_status(monkeypatch):
    captured = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers)
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(id=7, integration_id=1, status="success")
    webhook = OutboundWebhook(integration_id=1, url="https://acme.example/hook", encrypted_signing_secret=None, is_active=True)
    deliver_webhook_result(run, webhook, integration_type="flowhub")

    assert run.webhook_delivered is True
    assert run.webhook_response_status == 200
    assert captured["url"] == "https://acme.example/hook"
    assert "X-Flowhub-Signature" not in (captured["headers"] or {})


def test_signs_payload_when_secret_configured(monkeypatch):
    from cryptography.fernet import Fernet

    from dealercenter_agent.utils.crypto import encrypt_secret

    monkeypatch.setenv("INTEGRATION_CREDENTIAL_KEY", Fernet.generate_key().decode())

    captured = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(json=json, headers=headers)
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(id=7, integration_id=1, status="success")
    webhook = OutboundWebhook(
        integration_id=1,
        url="https://acme.example/hook",
        encrypted_signing_secret=encrypt_secret("s3cret"),
        is_active=True,
    )
    deliver_webhook_result(run, webhook, integration_type="flowhub")

    body = json.dumps(captured["json"], separators=(",", ":"), sort_keys=True).encode()
    expected = hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert captured["headers"]["X-Flowhub-Signature"] == expected


def test_failed_delivery_is_swallowed_not_raised(monkeypatch):
    def fake_post(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(id=7, integration_id=1, status="success")
    webhook = OutboundWebhook(integration_id=1, url="https://dead.example/hook", is_active=True)
    deliver_webhook_result(run, webhook, integration_type="flowhub")  # must not raise
    assert run.webhook_delivered is False


def test_inactive_webhook_is_a_clean_noop(monkeypatch):
    def fake_post(*a, **k):
        raise AssertionError("must not POST to an inactive webhook")

    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(integration_id=1, status="success")
    webhook = OutboundWebhook(integration_id=1, url="https://acme.example/hook", is_active=False)
    deliver_webhook_result(run, webhook, integration_type="flowhub")
    assert run.webhook_delivered is False
