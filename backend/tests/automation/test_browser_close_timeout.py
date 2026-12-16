"""Confirmed required (2026-12-15): browser.close() has no built-in
timeout and can hang forever when the browser process has already
died/become unresponsive — a single stuck job blocked the entire
single-threaded workflow-run worker for 2+ hours after FileUploadTool's
own overlay-retry failure (see file_upload_tool.py), because close()
never returned. create_playwright_driver's cleanup must never again be
able to block this worker from picking up its next job.

A first fix ran browser.close() in a background thread bounded by
concurrent.futures — this broke Playwright's sync API, which requires
close() to be called from the same thread that created the
sync_playwright() context, raising
"greenlet.error: Cannot switch to a different thread" on EVERY job,
not just hung ones. _close_with_timeout must call close() in the
caller's own thread; the timeout is enforced by killing the browser's
underlying OS process (never by calling a Playwright method from
another thread), which is what _descendant_pids/_kill_pids are for."""

import os
import subprocess
import threading
import time

import pytest

from dealercenter_agent.automation.playwright_driver import (
    HardDeadlineExceeded,
    _close_with_timeout,
    _descendant_pids,
    _kill_pids,
)


class _FakeBrowser:
    """dies_when_killed=True models a real Playwright Browser: once its
    underlying OS process is killed (simulated via simulate_kill()),
    close() can no longer block — the broken pipe unblocks it almost
    immediately, same as a real driver-process crash would."""

    def __init__(self, close_delay_seconds: float = 0.0, dies_when_killed: bool = False):
        self._close_delay_seconds = close_delay_seconds
        self._dies_when_killed = dies_when_killed
        self._killed = threading.Event()
        self.closed = False

    def simulate_kill(self):
        self._killed.set()

    def close(self):
        deadline = time.monotonic() + self._close_delay_seconds
        while time.monotonic() < deadline:
            if self._dies_when_killed and self._killed.is_set():
                raise RuntimeError("browser process was killed")
            time.sleep(0.01)
        self.closed = True


def test_close_with_timeout_returns_true_when_close_completes_quickly():
    browser = _FakeBrowser(close_delay_seconds=0.0)
    assert _close_with_timeout(browser, timeout_seconds=1.0) is True
    assert browser.closed is True


def test_close_with_timeout_never_fires_on_timeout_when_close_completes_quickly():
    browser = _FakeBrowser(close_delay_seconds=0.0)
    calls = []
    _close_with_timeout(browser, timeout_seconds=1.0, on_timeout=lambda: calls.append(True))
    assert calls == []


def test_close_with_timeout_kills_and_returns_false_promptly_when_close_hangs_but_reacts_to_the_kill():
    browser = _FakeBrowser(close_delay_seconds=5.0, dies_when_killed=True)
    start = time.monotonic()
    result = _close_with_timeout(browser, timeout_seconds=0.1, on_timeout=browser.simulate_kill)
    elapsed = time.monotonic() - start

    assert result is False
    # The real proof: this call must return promptly once the killed
    # resource reacts, not after the full 5s hang.
    assert elapsed < 1.0


def test_close_with_timeout_reraises_hard_deadline_exceeded_even_if_its_own_timer_already_fired():
    """A HardDeadlineExceeded means an EXTERNAL hard-deadline mechanism
    (jobs.py's SIGALRM wrapper) decided the whole pipeline — not just
    this close() call — ran too long. _close_with_timeout must never
    swallow that, even when its OWN timer already fired first (the
    exact production sequence: our kill-timer fires, close() still
    doesn't react, and only later does the outer SIGALRM interrupt it)
    — which is indistinguishable, by exception type alone, from "close()
    raised because our own kill reached it", the one case that IS
    swallowed."""
    own_timer_fired = threading.Event()

    def _blocks_until_killed_then_raises_hard_deadline():
        own_timer_fired.wait(timeout=2.0)
        raise HardDeadlineExceeded("pipeline exceeded its hard limit")

    browser = _FakeBrowser(close_delay_seconds=0.0)
    browser.close = _blocks_until_killed_then_raises_hard_deadline

    with pytest.raises(HardDeadlineExceeded):
        _close_with_timeout(browser, timeout_seconds=0.1, on_timeout=own_timer_fired.set)


def test_descendant_pids_finds_a_spawned_child_process():
    proc = subprocess.Popen(["sleep", "30"])
    try:
        descendants = _descendant_pids(os.getpid())
        assert proc.pid in descendants
    finally:
        proc.kill()
        proc.wait()


def test_kill_pids_terminates_a_real_process():
    proc = subprocess.Popen(["sleep", "30"])
    try:
        _kill_pids({proc.pid})
        proc.wait(timeout=2)
        assert proc.returncode is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
