import os
import signal
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from playwright.sync_api import Page, sync_playwright

from .base import BrowserDriver

# Confirmed required (2026-12-15): browser.close() has no built-in
# timeout and can hang forever when the browser process has already
# died/become unresponsive — a single stuck job blocked the entire
# single-threaded workflow-run worker for 2+ hours after
# FileUploadTool's own overlay-retry failure, because close() never
# returned. 15s is generous for a real close, tiny next to a multi-hour
# hang.
BROWSER_CLOSE_TIMEOUT_SECONDS = 15.0

MODAL_CLOSE_SELECTORS = (
    "[role='dialog'] button[aria-label='Close'], "
    "[role='dialog'] button:has-text('Got it'), "
    "[role='dialog'] button:has-text('Dismiss'), "
    "[role='dialog'] button:has-text('OK'), "
    "[role='dialog'] .close, [role='dialog'] [class*='close' i], "
    ".k-dialog-close, .k-dialog-titlebar-actions button, "
    ".k-window-titlebar .k-button, button[aria-label='Close'], "
    "button[title='Close']"
)
MODAL_CONTAINER_SELECTOR = "[role='dialog']:visible, .k-dialog:visible, .k-window:visible"
TRUST_BROWSER_BUTTON_SELECTOR = "button:has-text('trust this browser')"


class PlaywrightDriver(BrowserDriver):
    """Thin wrapper around a Playwright Page. All the DOM-handling logic
    here (duplicate aria-hidden submit buttons, async Kendo modals) was
    proven live against DealerCenter in the POC script before being
    ported here — see tests/automation/test_playwright_driver.py for the
    fixture-based regression coverage of both bugs."""

    def __init__(self, page: Page):
        self.page = page
        # A STACK, not a single value — confirmed live (2026-11-18)
        # that a Deal's "Edit Vehicle" surface is nested TWO iframes
        # deep (#dc-iframe-dialog, then an inner, id-less iframe whose
        # src contains "vehicle/detail" — literally the same
        # vehicle-detail route/component the Inventory path already
        # uses). Each enter_iframe() call pushes one more level.
        self._frame_selectors: list[str] = []

    def enter_iframe(self, selector: str) -> None:
        self._frame_selectors.append(selector)

    def exit_iframe(self) -> None:
        self._frame_selectors = []

    def _scope(self):
        """The current resolution scope: the top-level page, or
        however many iframe levels enter_iframe() has pushed, chained
        via successive frame_locator() calls."""
        scope = self.page
        for frame_selector in self._frame_selectors:
            scope = scope.frame_locator(frame_selector)
        return scope

    def _locator(self, selector: str):
        """Resolves a selector to a Playwright Locator.

        Supports a reserved "iframe=<frame_selector> >> <inner_selector>"
        prefix for a one-off selector that targets a SINGLE iframe
        level regardless of the current enter_iframe() stack.
        Otherwise resolves against whatever the current scope is (see
        _scope()) — the top-level page when no enter_iframe() has been
        called (the Inventory path's behavior, unchanged), or chained
        through however many iframe levels are currently active."""
        if selector.startswith("iframe="):
            frame_selector, inner_selector = selector[len("iframe="):].split(" >> ", 1)
            return self.page.frame_locator(frame_selector).locator(inner_selector)
        return self._scope().locator(selector)

    def goto(self, url: str) -> None:
        self.page.goto(url, wait_until="domcontentloaded")

    def current_url(self) -> str:
        return self.page.url

    def fill(self, selector: str, value: str) -> None:
        self._locator(selector).first.fill(value)

    def type_text(self, selector: str, text: str) -> None:
        locator = self._locator(selector).first
        locator.click()
        locator.press("Control+A")
        locator.press_sequentially(text)

    def press(self, selector: str, key: str) -> None:
        self._locator(selector).first.press(key)

    def click(self, selector: str) -> None:
        self._locator(selector).first.click()

    def click_nth(self, selector: str, index: int) -> None:
        self._locator(selector).nth(index).click()

    def force_click(self, selector: str) -> None:
        # click(force=True), NOT evaluate("el => el.click()") — confirmed
        # live (2026-11-18): the DOM .click() method fires an UNTRUSTED
        # synthetic event (event.isTrusted === false). No automated run
        # using it ever showed the app's own "Inventory Successfully
        # Saved" toast, while a genuine human click always did and
        # always persisted — strong evidence the real save handler
        # requires a trusted event. click(force=True) still dispatches a
        # real CDP-level mouse click (isTrusted: true, same mechanism a
        # human click uses) at the element's coordinates; it only skips
        # Playwright's own pre-click actionability wait. Caller is
        # responsible for waiting out any real blocking overlay first
        # (see CostAddTool's wait_hidden on the dialog's own backdrop)
        # rather than relying on this to skip past a genuine blocker.
        self._locator(selector).first.click(force=True)

    def click_submit_near(self, field_selector: str) -> None:
        field = self.page.locator(field_selector).first
        btn = field.locator(
            "xpath=ancestor::form[1]//button[@type='submit'][not(@aria-hidden='true')]"
        ).last
        btn.wait_for(timeout=10000)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if btn.is_enabled():
                btn.click()
                return
            time.sleep(0.2)
        btn.click()

    def wait_visible(self, selector: str, timeout_ms: int = 2000) -> bool:
        try:
            self._locator(selector).first.wait_for(state="visible", timeout=timeout_ms)
            return True
        except Exception:
            return False

    def wait_hidden(self, selector: str, timeout_ms: int = 2000) -> bool:
        try:
            self._locator(selector).first.wait_for(state="hidden", timeout=timeout_ms)
            return True
        except Exception:
            return False

    def dismiss_blocking_modals(self, max_rounds: int = 5) -> None:
        for _ in range(max_rounds):
            # Confirmed live (2026-11-18): this button can report
            # "visible" while something else (e.g. the Account Security
            # dialog, rendered on top of it) physically covers it —
            # Playwright's click() then retries for its full default
            # 30s timeout and raises ("subtree intercepts pointer
            # events"), which propagated all the way up as an uncaught
            # LoginTool failure instead of being handled here. Caught
            # now, with a short explicit timeout instead of the 30s
            # default, falling through to the modal-closing logic below
            # in the SAME round — whatever is covering it is very
            # likely itself a [role='dialog'] that code already closes,
            # so a later round's click should land cleanly.
            if self.wait_visible(TRUST_BROWSER_BUTTON_SELECTOR, 2500):
                try:
                    self.page.locator(TRUST_BROWSER_BUTTON_SELECTOR).first.click(timeout=3000)
                    self.page.wait_for_timeout(1000)
                    continue
                except Exception:
                    pass

            if not self.wait_visible(MODAL_CONTAINER_SELECTOR, 2500):
                break
            modal = self.page.locator(MODAL_CONTAINER_SELECTOR).first

            # Confirmed live (2026-11-18): DealerCenter's "Account
            # Security" MFA-mandate dialog's own Close button DOES match
            # MODAL_CLOSE_SELECTORS (aria-label="Close", title="Close")
            # — but searching the whole page for that selector and
            # taking .first is wrong, the same bug class as the Cost
            # Adds/vendor-dialog scoping issues elsewhere in this file.
            # The DOM can hold multiple dialog-shaped elements at once
            # (Angular/Kendo leaves stale/hidden ones around — confirmed
            # live: 2 [role='dialog'] + 17 [class*='dialog'] elements
            # present simultaneously), so a page-wide .first can resolve
            # to an unrelated close button elsewhere, click it
            # successfully, and leave THIS modal open while the loop
            # thinks it worked. Scoping to the already-identified
            # visible `modal` locator finds that dialog's OWN close
            # button specifically.
            closed = False
            close_btn = modal.locator(MODAL_CLOSE_SELECTORS).first
            try:
                close_btn.wait_for(state="visible", timeout=1500)
                close_btn.click(timeout=2000)
                closed = True
            except Exception:
                pass

            if not closed:
                self.page.keyboard.press("Escape")

            self.page.wait_for_timeout(800)

        try:
            self.page.locator(".k-overlay").first.wait_for(state="hidden", timeout=5000)
        except Exception:
            pass

    def select_option(self, trigger_selector: str, option_text: str) -> None:
        self._locator(trigger_selector).first.click()
        # Not self.page.get_by_text() directly — must also respect the
        # active enter_iframe() stack, or Category selection breaks for
        # anything inside a Deal's nested iframes (confirmed live
        # 2026-11-18 that this whole surface lives two levels deep).
        self._scope().get_by_text(option_text, exact=True).first.click()

    def upload_via_button(self, trigger_selector: str, file_path: str) -> None:
        with self.page.expect_file_chooser() as fc_info:
            self._locator(trigger_selector).first.click()
        fc_info.value.set_files(file_path)

    def download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]:
        with self.page.expect_download(timeout=timeout_ms) as download_info:
            self._locator(selector).first.click()
        download = download_info.value
        return download.suggested_filename, Path(download.path()).read_bytes()

    def select_option_prefix(self, trigger_selector: str, option_text_prefix: str) -> None:
        try:
            self._locator(trigger_selector).first.click()
            self._scope().get_by_text(option_text_prefix, exact=False).first.click()
            # Confirmed live (2026-12-24): this Mantine combobox's own
            # dropdown can stay mounted/open after the option click
            # registers — the NEXT select's trigger then sits underneath
            # it, and Playwright's own click (which waits for the target
            # to be unobstructed) times out after 30s rather than
            # erroring immediately. Escape forces the dropdown closed
            # before returning control to the caller.
            self.page.keyboard.press("Escape")
        except Exception:
            # TEMPORARY diagnostic (2026-12-24): the above Escape fix did
            # not resolve a real production failure on this exact
            # trigger/option pair — capture hard evidence instead of
            # guessing a second time. Remove once the real cause is
            # identified and fixed.
            try:
                self.page.screenshot(path="/tmp/flowhub_debug_screenshot.png")
                with open("/tmp/flowhub_debug_dom.html", "w") as f:
                    f.write(self.page.content())
            except Exception:
                pass
            raise

    def get_text(self, selector: str) -> str:
        return self._locator(selector).first.inner_text()

    def find_all_text(self, selector: str) -> list[str]:
        return self._locator(selector).all_inner_texts()

    def find_all_values(self, selector: str) -> list[str]:
        return self._locator(selector).evaluate_all("els => els.map(el => el.value)")

    def save_session(self) -> dict:
        return self.page.context.storage_state()

    def screenshot(self, path: str) -> None:
        self.page.screenshot(path=path)


class HardDeadlineExceeded(Exception):
    """Raised by an external hard-deadline mechanism (jobs.py's SIGALRM
    wrapper around the whole pipeline+cleanup) to forcibly interrupt
    whatever Playwright call is currently blocked. _close_with_timeout
    always re-raises this — never swallows it the way it swallows a
    close()-triggered exception that followed its OWN kill — because
    this is confirmed necessary (2026-12-16): killing the browser's OS
    process alone did not reliably unblock a stuck browser.close() in
    production, leaving the worker stuck for 9+ hours anyway. A signal
    delivered to the calling thread is what actually guarantees the
    call unblocks, wherever it's stuck."""


def _direct_children(pid: int) -> set[int]:
    """Direct children of pid, read from /proc (Linux-only — matches
    every environment this runs in, dev and production). Best-effort:
    returns an empty set rather than raising if /proc is unavailable or
    the process has already exited mid-read."""
    children: set[int] = set()
    try:
        for children_file in Path(f"/proc/{pid}/task").glob("*/children"):
            children.update(int(p) for p in children_file.read_text().split())
    except OSError:
        pass
    return children


def _descendant_pids(root_pid: int) -> set[int]:
    """Every PID transitively spawned under root_pid — Playwright's sync
    API launches a Node driver process, which itself launches the
    browser plus its own renderer/GPU/zygote children, none of which
    are direct children of THIS process. Killing just the Node driver
    can leave those orphaned; walking the whole tree is what lets
    _kill_pids actually reclaim everything."""
    descendants: set[int] = set()
    frontier = [root_pid]
    while frontier:
        current = frontier.pop()
        for child in _direct_children(current):
            if child not in descendants:
                descendants.add(child)
                frontier.append(child)
    return descendants


def _kill_pids(pids: set[int]) -> None:
    """SIGKILLs each pid directly — a pure OS-level operation, never a
    Playwright API call, so it's always safe to run from a thread other
    than the one that created the Playwright session (unlike
    browser.close() itself; see _close_with_timeout)."""
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _close_with_timeout(
    browser, timeout_seconds: float, on_timeout: Callable[[], None] | None = None
) -> bool:
    """Calls browser.close() in the CALLER's own thread — required by
    Playwright's sync API, which only permits closing a browser from
    the thread that created its sync_playwright() context. A prior
    version ran close() in a background thread via
    concurrent.futures.ThreadPoolExecutor to bound it; that violated
    this requirement and raised "greenlet.error: Cannot switch to a
    different thread" on every single call, hung or not — confirmed in
    production (2026-12-15), polluting every job's ToolRun history with
    a spurious extra failure.

    The timeout is instead enforced by a threading.Timer whose callback
    (on_timeout) does only OS-level work (see _kill_pids) — never a
    Playwright call — so it's safe to fire from the timer's own thread.
    Killing the browser's underlying process is what actually unblocks
    a hung close(): the confirmed production incident was a Node driver
    process alive with no Chromium child left, Python blocked forever
    on a dead IPC handshake with no timeout of its own — killing that
    process breaks the pipe close() is blocked on, the same way a real
    crash would.

    Returns False (without raising) if the timer fired before close()
    returned. If close() itself raises after the timer has fired, that
    exception is swallowed — it's an expected side effect of the kill,
    not a new failure. An exception raised before the timer fires is a
    genuine close() error and propagates normally."""
    timed_out = threading.Event()

    def _fire_timeout():
        timed_out.set()
        if on_timeout is not None:
            on_timeout()

    timer = threading.Timer(timeout_seconds, _fire_timeout)
    timer.start()
    try:
        browser.close()
    except HardDeadlineExceeded:
        raise
    except Exception:
        if not timed_out.is_set():
            raise
    finally:
        timer.cancel()
    return not timed_out.is_set()


@contextmanager
def create_playwright_driver(
    headless: bool = True, storage_state: dict | None = None
) -> Iterator[PlaywrightDriver]:
    """The construction point where a saved session actually gets applied
    — Playwright only accepts storage_state when the context is created,
    so this is the one place that can honor it. Usage:

        with create_playwright_driver(headless=True, storage_state=saved) as driver:
            ... use driver ...
    """
    # Fixed to match the web UI's screencast maxWidth/maxHeight (see
    # web/runner.py) — the Inspector maps a click's pixel position on the
    # JPEG frame directly onto real page coordinates, which only lines up
    # if the frame size and the actual viewport size are the same.
    viewport = {"width": 1280, "height": 800}
    own_pid = os.getpid()
    # Captured before sync_playwright() starts anything — its Node
    # driver process spawns on __enter__(), before chromium.launch() is
    # even called.
    pre_launch_pids = _descendant_pids(own_pid)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        context = (
            browser.new_context(storage_state=storage_state, viewport=viewport)
            if storage_state
            else browser.new_context(viewport=viewport)
        )
        page = context.new_page()
        try:
            yield PlaywrightDriver(page)
        finally:
            def _kill_this_sessions_processes():
                _kill_pids(_descendant_pids(own_pid) - pre_launch_pids)

            if not _close_with_timeout(
                browser,
                timeout_seconds=BROWSER_CLOSE_TIMEOUT_SECONDS,
                on_timeout=_kill_this_sessions_processes,
            ):
                print(
                    f"[create_playwright_driver] WARNING: browser.close() did not return within "
                    f"{BROWSER_CLOSE_TIMEOUT_SECONDS}s — killed its underlying OS processes rather "
                    f"than blocking this worker from picking up its next job"
                )
