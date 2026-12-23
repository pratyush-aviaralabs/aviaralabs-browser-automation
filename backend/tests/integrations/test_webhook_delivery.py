import hashlib
import hmac
import json

import httpx
import pytest

from dealercenter_agent.db.models import IntegrationRun, OutboundWebhook
from dealercenter_agent.integrations.webhook_delivery import deliver_webhook_result, deliver_workflow_webhook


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


def test_posts_multipart_with_fields_and_file(monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)

    delivered, status = deliver_workflow_webhook(
        "https://hook.example.com/x",
        None,
        fields={"date": "2026-12-21", "CASH": 13626.92},
        file_name="report.csv",
        file_bytes=b"a,b\n1,2\n",
    )

    assert delivered is True
    assert status == 200
    assert captured["url"] == "https://hook.example.com/x"
    files = captured["kwargs"]["files"]
    assert files["file"][0] == "report.csv"
    assert files["file"][1] == b"a,b\n1,2\n"


def test_signs_fields_with_hmac_when_secret_configured(monkeypatch):
    from cryptography.fernet import Fernet

    from dealercenter_agent.utils.crypto import encrypt_secret

    monkeypatch.setenv("INTEGRATION_CREDENTIAL_KEY", Fernet.generate_key().decode())

    captured = {}
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: (captured.update(kwargs) or httpx.Response(200, request=httpx.Request("POST", url))))

    secret = "topsecret"
    fields = {"date": "2026-12-21", "CASH": 1.0}
    deliver_workflow_webhook(
        "https://hook.example.com/x", encrypt_secret(secret), fields=fields, file_name="r.csv", file_bytes=b""
    )

    expected_body = json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()
    expected_sig = hmac.new(secret.encode(), expected_body, hashlib.sha256).hexdigest()
    assert captured["headers"]["X-Flowhub-Signature"] == expected_sig


def test_returns_false_and_none_status_on_delivery_failure(monkeypatch):
    def raise_timeout(url, **kwargs):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(httpx, "post", raise_timeout)

    delivered, status = deliver_workflow_webhook(
        "https://hook.example.com/x", None, fields={"date": "2026-12-21"}, file_name="r.csv", file_bytes=b""
    )
    assert delivered is False
    assert status is None
