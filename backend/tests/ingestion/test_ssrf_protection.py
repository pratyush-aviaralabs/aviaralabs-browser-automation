"""Confirmed required (2026-12-15): production logs showed direct SSRF
probes against process_invoice_ingestion's file download step — the
cloud instance metadata address (169.254.169.254, the standard target
for stealing a VM's managed-identity credentials) plus a battery of
non-http schemes (gopher://, dict://, ftp://) — all fetched with zero
validation since file_url/attachment url come straight from an
unauthenticated public webhook payload. These tests cover the URL/IP
validation added to close that off, and _download's use of it."""

import socket

import httpx
import pytest

from dealercenter_agent.ingestion import jobs


def test_rejects_non_http_schemes():
    for bad_url in [
        "gopher://169.254.169.254/x",
        "dict://127.0.0.1:11211/stat",
        "ftp://example.com/file",
        "file:///etc/passwd",
    ]:
        with pytest.raises(jobs.UnsafeDownloadUrlError, match="scheme"):
            jobs._validate_download_url(bad_url)


def test_rejects_url_with_no_hostname():
    with pytest.raises(jobs.UnsafeDownloadUrlError):
        jobs._validate_download_url("https:///no-host-here")


def test_rejects_hostname_resolving_to_the_cloud_metadata_address(monkeypatch):
    monkeypatch.setattr(jobs, "_resolve_host_ips", lambda host: ["169.254.169.254"])
    with pytest.raises(jobs.UnsafeDownloadUrlError, match="169.254.169.254"):
        jobs._validate_download_url("http://metadata.internal/metadata/instance")


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "172.16.0.5", "192.168.1.1", "::1"])
def test_rejects_hostname_resolving_to_a_private_or_loopback_address(monkeypatch, ip):
    monkeypatch.setattr(jobs, "_resolve_host_ips", lambda host: [ip])
    with pytest.raises(jobs.UnsafeDownloadUrlError):
        jobs._validate_download_url("http://attacker-controlled.example/")


def test_allows_hostname_resolving_to_a_public_address(monkeypatch):
    monkeypatch.setattr(jobs, "_resolve_host_ips", lambda host: ["20.47.42.160"])
    jobs._validate_download_url("https://aviaraconnectstorage.blob.core.windows.net/x")  # must not raise


def test_rejects_hostname_that_fails_to_resolve(monkeypatch):
    def boom(host):
        raise socket.gaierror("nodename nor servname provided")

    monkeypatch.setattr(jobs, "_resolve_host_ips", boom)
    with pytest.raises(jobs.UnsafeDownloadUrlError):
        jobs._validate_download_url("http://this-does-not-exist.invalid/x")


def test_download_rejects_a_disallowed_scheme_before_making_any_request(monkeypatch, tmp_path):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("httpx.stream must not be called — validation must happen first")

    monkeypatch.setattr(httpx, "stream", fail_if_called)
    with pytest.raises(jobs.UnsafeDownloadUrlError):
        jobs._download("gopher://169.254.169.254/x", tmp_path / "out.pdf")


class _FakeRedirectResponse:
    status_code = 302
    headers = {"location": "http://169.254.169.254/metadata/instance"}

    def raise_for_status(self):
        pass


class _FakeSuccessResponse:
    status_code = 200
    headers = {}

    def raise_for_status(self):
        pass

    def iter_bytes(self):
        yield b"%PDF-1.4 ok"


class _FakeStreamContext:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self._response

    def __exit__(self, *args):
        return False


def test_download_revalidates_each_redirect_hop(monkeypatch, tmp_path):
    """A URL whose own host is public can still redirect to an internal
    one — each hop must be checked, not just the first."""

    def resolve(host):
        if host == "aviaraconnectstorage.blob.core.windows.net":
            return ["20.47.42.160"]
        return [host]  # the redirect target is itself a literal IP

    monkeypatch.setattr(jobs, "_resolve_host_ips", resolve)
    monkeypatch.setattr(httpx, "stream", lambda method, url, **k: _FakeStreamContext(_FakeRedirectResponse()))

    with pytest.raises(jobs.UnsafeDownloadUrlError, match="169.254.169.254"):
        jobs._download("https://aviaraconnectstorage.blob.core.windows.net/x", tmp_path / "out.pdf")


def test_download_succeeds_for_a_safe_public_url(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_resolve_host_ips", lambda host: ["20.47.42.160"])
    monkeypatch.setattr(httpx, "stream", lambda method, url, **k: _FakeStreamContext(_FakeSuccessResponse()))

    dest = tmp_path / "out.pdf"
    jobs._download("https://aviaraconnectstorage.blob.core.windows.net/x", dest)
    assert dest.read_bytes() == b"%PDF-1.4 ok"
