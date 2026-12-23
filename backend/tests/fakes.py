"""A single, injectable FakeBrowserDriver reused across tool tests. Rather
than one subclass per scenario, tests wire `on_wait_visible` /
`on_click_submit_near` closures (plus a mutable `current_url_value`) to
build a tiny state machine per scenario — keeps the fake generic while
letting each test's scenario stay readable at the call site."""

from typing import Callable

from dealercenter_agent.automation.base import BrowserDriver


class FakeBrowserDriver(BrowserDriver):
    def __init__(self):
        self.current_url_value = "https://app.dealercenter.net/"
        self.filled: dict[str, str] = {}
        self.typed: dict[str, str] = {}
        self.clicks: list[str] = []
        self.click_nth_calls: list[tuple[str, int]] = []
        self.submit_clicks: list[str] = []
        self.dismiss_called = False
        self.get_text_value = ""
        self.find_all_text_results: dict[str, list[str]] = {}
        self.find_all_values_results: dict[str, list[str]] = {}
        self.select_calls: list[tuple[str, str]] = []
        self.uploaded_files: list[tuple[str, str]] = []
        self.download_calls: list[str] = []
        self.select_prefix_calls: list[tuple[str, str]] = []
        self.on_click_submit_near: Callable[[str], None] | None = None
        self.on_wait_visible: Callable[[str, int], bool] | None = None
        self.on_find_all_text: Callable[[str], list[str]] | None = None
        self.on_find_all_values: Callable[[str], list[str]] | None = None
        self.on_click: Callable[[str], None] | None = None
        self.on_wait_hidden: Callable[[str, int], bool] | None = None
        self.on_type_text: Callable[[str, str], None] | None = None
        self.on_press: Callable[[str, str], None] | None = None
        self.on_download_via_click: Callable[[str, int], tuple[str, bytes]] | None = None
        self.on_select_option_prefix: Callable[[str, str], None] | None = None
        self.key_presses: list[tuple[str, str]] = []
        self.frame_selectors: list[str] = []
        self.wait_hidden_calls: list[str] = []

    @property
    def frame_selector(self) -> str | None:
        """Convenience for single-level tests — the last pushed level,
        or None if the stack is empty."""
        return self.frame_selectors[-1] if self.frame_selectors else None

    def goto(self, url: str) -> None:
        pass

    def enter_iframe(self, selector: str) -> None:
        self.frame_selectors.append(selector)

    def exit_iframe(self) -> None:
        self.frame_selectors = []

    def current_url(self) -> str:
        return self.current_url_value

    def fill(self, selector: str, value: str) -> None:
        self.filled[selector] = value

    def type_text(self, selector: str, text: str) -> None:
        self.typed[selector] = text
        if self.on_type_text:
            self.on_type_text(selector, text)

    def press(self, selector: str, key: str) -> None:
        self.key_presses.append((selector, key))
        if self.on_press:
            self.on_press(selector, key)

    def click(self, selector: str) -> None:
        self.clicks.append(selector)
        if self.on_click:
            self.on_click(selector)

    def click_nth(self, selector: str, index: int) -> None:
        self.clicks.append(selector)
        self.click_nth_calls.append((selector, index))
        if self.on_click:
            self.on_click(selector)

    def force_click(self, selector: str) -> None:
        self.clicks.append(selector)
        if self.on_click:
            self.on_click(selector)

    def click_submit_near(self, field_selector: str) -> None:
        self.submit_clicks.append(field_selector)
        if self.on_click_submit_near:
            self.on_click_submit_near(field_selector)

    def wait_visible(self, selector: str, timeout_ms: int = 2000) -> bool:
        if self.on_wait_visible:
            return self.on_wait_visible(selector, timeout_ms)
        return False

    def dismiss_blocking_modals(self, max_rounds: int = 5) -> None:
        self.dismiss_called = True

    def wait_hidden(self, selector: str, timeout_ms: int = 2000) -> bool:
        self.wait_hidden_calls.append(selector)
        if self.on_wait_hidden:
            return self.on_wait_hidden(selector, timeout_ms)
        return True

    def get_text(self, selector: str) -> str:
        return self.get_text_value

    def find_all_text(self, selector: str) -> list[str]:
        if self.on_find_all_text:
            return self.on_find_all_text(selector)
        return self.find_all_text_results.get(selector, [])

    def find_all_values(self, selector: str) -> list[str]:
        if self.on_find_all_values:
            return self.on_find_all_values(selector)
        return self.find_all_values_results.get(selector, [])

    def select_option(self, trigger_selector: str, option_text: str) -> None:
        self.select_calls.append((trigger_selector, option_text))

    def upload_via_button(self, trigger_selector: str, file_path: str) -> None:
        self.uploaded_files.append((trigger_selector, file_path))

    def download_via_click(self, selector: str, timeout_ms: int = 30000) -> tuple[str, bytes]:
        self.download_calls.append(selector)
        if self.on_download_via_click:
            return self.on_download_via_click(selector, timeout_ms)
        return ("fake.csv", b"")

    def select_option_prefix(self, trigger_selector: str, option_text_prefix: str) -> None:
        self.select_prefix_calls.append((trigger_selector, option_text_prefix))
        if self.on_select_option_prefix:
            self.on_select_option_prefix(trigger_selector, option_text_prefix)

    def save_session(self) -> dict:
        return {"cookies": [], "origins": []}

    def screenshot(self, path: str) -> None:
        pass
