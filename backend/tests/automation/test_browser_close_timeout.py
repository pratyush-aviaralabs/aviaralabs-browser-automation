"""Confirmed required (2026-12-15): browser.close() has no built-in
timeout and can hang forever when the browser process has already
died/become unresponsive — a single stuck job blocked the entire
single-threaded workflow-run worker for 2+ hours after FileUploadTool's
own overlay-retry failure (see file_upload_tool.py), because close()
never returned. create_playwright_driver's cleanup must never again be
able to block this worker from picking up its next job."""

import time

from dealercenter_agent.automation.playwright_driver import _close_with_timeout


class _FakeBrowser:
    def __init__(self, close_delay_seconds: float = 0.0):
        self._close_delay_seconds = close_delay_seconds
        self.closed = False

    def close(self):
        time.sleep(self._close_delay_seconds)
        self.closed = True


def test_close_with_timeout_returns_true_when_close_completes_quickly():
    browser = _FakeBrowser(close_delay_seconds=0.0)
    assert _close_with_timeout(browser, timeout_seconds=1.0) is True
    assert browser.closed is True


def test_close_with_timeout_returns_false_and_does_not_block_when_close_hangs():
    browser = _FakeBrowser(close_delay_seconds=5.0)  # "hangs" far longer than the timeout below
    start = time.monotonic()
    result = _close_with_timeout(browser, timeout_seconds=0.1)
    elapsed = time.monotonic() - start

    assert result is False
    # The real proof: this call must return promptly, not after the
    # full 5s hang — that's the whole point of the fix.
    assert elapsed < 1.0
