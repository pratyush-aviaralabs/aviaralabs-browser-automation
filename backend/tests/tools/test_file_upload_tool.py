import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.dealercenter_dialogs import SAVE_CONFIRMATION_YES_SELECTOR
from dealercenter_agent.tools.file_upload_tool import (
    BROWSE_BUTTON_SELECTOR,
    DUPLICATE_FILENAME_ERROR_SELECTOR,
    FILES_TAB_CLICK_MAX_ATTEMPTS,
    FILES_TAB_SELECTOR,
    LINGERING_OVERLAY_SELECTOR,
    MAX_FILE_SIZE_BYTES,
    FileUploadTool,
)


@pytest.fixture
def small_pdf(tmp_path):
    p = tmp_path / "invoice.pdf"
    p.write_bytes(b"%PDF-1.4 fake pdf content")
    return p


@pytest.fixture
def oversized_pdf(tmp_path):
    p = tmp_path / "huge.pdf"
    p.write_bytes(b"0" * (MAX_FILE_SIZE_BYTES + 1))
    return p


def test_upload_clicks_browse_with_the_real_file(fake_driver_no_matching_files, small_pdf):
    driver = fake_driver_no_matching_files
    result = FileUploadTool().run(
        driver,
        local_pdf_path=str(small_pdf),
        invoice_number="110011350",
    )
    assert result.status == ToolStatus.SUCCESS
    assert (BROWSE_BUTTON_SELECTOR, str(small_pdf)) in driver.uploaded_files
    assert result.data["uploaded_as"] == "invoice"
    assert result.data["category"] == "Others"


def test_upload_waits_for_the_lingering_save_overlay_before_clicking_files_tab(
    fake_driver_no_matching_files, small_pdf
):
    """Confirmed required (2026-12-09), found in production across 3
    invoices / 11 straight failures: CostAddTool/VerifyCostAddTool had
    already succeeded every time, and the actual cause was a leftover
    .k-overlay backdrop (the save-confirmation dialog's own, still
    mid-closing-animation) blocking the very first click this tool
    makes."""
    driver = fake_driver_no_matching_files
    result = FileUploadTool().run(driver, local_pdf_path=str(small_pdf), invoice_number="110011350")
    assert result.status == ToolStatus.SUCCESS
    assert driver.wait_hidden_calls == [LINGERING_OVERLAY_SELECTOR]
    assert driver.clicks[0] == FILES_TAB_SELECTOR, "the overlay wait isn't itself a click — Files tab is still first"


def test_upload_proceeds_even_if_the_overlay_never_clears(fake_driver_no_matching_files, small_pdf):
    """wait_hidden() returning False on timeout must not block the
    tool outright — it's a best-effort wait, same as every other
    wait_hidden/wait_visible call in this codebase; the click is still
    attempted afterward rather than raising early."""
    driver = fake_driver_no_matching_files
    driver.on_wait_hidden = lambda sel, t: False
    result = FileUploadTool().run(driver, local_pdf_path=str(small_pdf), invoice_number="110011350")
    assert result.status == ToolStatus.SUCCESS
    assert driver.clicks[0] == FILES_TAB_SELECTOR


def test_upload_retries_the_files_tab_click_if_blocked_by_a_lingering_overlay(
    fake_driver_no_matching_files, small_pdf
):
    """Confirmed required (2026-12-15): production evidence (Dec 10-12,
    well after the Dec-9 wait_hidden fix landed) showed the SAME
    Locator.click timeout on this exact click recurring at a high rate
    — the overlay was outlasting a single wait_hidden+click attempt.
    A blocked click must be retried (wait for the overlay again, then
    try again), not treated as fatal on the very first miss."""
    driver = fake_driver_no_matching_files
    state = {"attempts": 0}

    def flaky_files_tab_click(selector):
        if selector == FILES_TAB_SELECTOR:
            state["attempts"] += 1
            if state["attempts"] < 3:
                raise Exception("Locator.click: Timeout 30000ms exceeded.")

    driver.on_click = flaky_files_tab_click
    result = FileUploadTool().run(driver, local_pdf_path=str(small_pdf), invoice_number="110011350")
    assert result.status == ToolStatus.SUCCESS
    assert state["attempts"] == 3
    assert driver.wait_hidden_calls == [LINGERING_OVERLAY_SELECTOR] * 3


def test_upload_dismisses_a_stray_save_confirmation_dialog_before_the_files_tab_click(
    fake_driver_no_matching_files, small_pdf
):
    """Confirmed live (2026-12-17), via a production live-run screenshot
    and Inspector outerHTML dump: the "lingering overlay" blocking this
    click is sometimes a REAL "Save Confirmation" dialog (DealerCenter's
    own unsaved-changes prompt, popped by switching tabs with some
    residual dirty state left over even after CostAddTool's own save
    was already verified) — not a closing-animation backdrop. Waiting
    for it to vanish on its own (the old behavior) never works, since
    nothing auto-dismisses a real pending confirmation; every production
    failure of this shape burned the full 3-attempt budget for exactly
    that reason. It must be detected and dismissed (clicking "Yes") up
    front, before the Files tab click is ever attempted."""
    driver = fake_driver_no_matching_files
    state = {"dialog_visible": True}

    def on_wait_visible(selector, timeout_ms):
        if selector == SAVE_CONFIRMATION_YES_SELECTOR:
            return state["dialog_visible"]
        return selector != DUPLICATE_FILENAME_ERROR_SELECTOR

    def on_click(selector):
        if selector == SAVE_CONFIRMATION_YES_SELECTOR:
            state["dialog_visible"] = False

    driver.on_wait_visible = on_wait_visible
    driver.on_click = on_click

    result = FileUploadTool().run(driver, local_pdf_path=str(small_pdf), invoice_number="110011350")

    assert result.status == ToolStatus.SUCCESS
    assert SAVE_CONFIRMATION_YES_SELECTOR in driver.clicks
    assert driver.clicks.index(SAVE_CONFIRMATION_YES_SELECTOR) < driver.clicks.index(FILES_TAB_SELECTOR)


def test_upload_fails_clearly_after_exhausting_files_tab_click_retries(
    fake_driver_no_matching_files, small_pdf
):
    driver = fake_driver_no_matching_files

    def always_blocked_files_tab_click(selector):
        if selector == FILES_TAB_SELECTOR:
            raise Exception("Locator.click: Timeout 30000ms exceeded.")

    driver.on_click = always_blocked_files_tab_click
    with pytest.raises(StepFailure) as exc:
        FileUploadTool().run(driver, local_pdf_path=str(small_pdf), invoice_number="110011350")
    assert "lingering overlay" in exc.value.reason.lower()
    assert len(driver.wait_hidden_calls) == FILES_TAB_CLICK_MAX_ATTEMPTS


def test_upload_rejects_file_over_25mb(fake_driver_no_matching_files, oversized_pdf):
    with pytest.raises(StepFailure) as exc:
        FileUploadTool().run(
            fake_driver_no_matching_files,
            local_pdf_path=str(oversized_pdf),
            invoice_number="1",
        )
    assert "25MB" in exc.value.reason


def test_upload_fails_when_file_missing(fake_driver_no_matching_files, tmp_path):
    missing = tmp_path / "does_not_exist.pdf"
    with pytest.raises(StepFailure) as exc:
        FileUploadTool().run(
            fake_driver_no_matching_files,
            local_pdf_path=str(missing),
            invoice_number="1",
        )
    assert "does not exist" in exc.value.reason


def test_upload_skips_when_invoice_number_already_in_a_file_name(
    fake_driver_duplicate_file, small_pdf
):
    driver = fake_driver_duplicate_file
    result = FileUploadTool().run(
        driver,
        local_pdf_path=str(small_pdf),
        invoice_number="276289",
    )
    assert result.status == ToolStatus.EXISTS
    assert driver.uploaded_files == []


def test_upload_finds_duplicate_sitting_only_on_page_two(fake_driver_duplicate_on_page_two, small_pdf):
    # Reproduces the actual live bug: page 1 alone has no match; the
    # duplicate only exists on page 2. Must walk pages, not just read page 1.
    driver = fake_driver_duplicate_on_page_two
    result = FileUploadTool().run(
        driver,
        local_pdf_path=str(small_pdf),
        invoice_number="110011300",
    )
    assert result.status == ToolStatus.EXISTS
    assert driver.uploaded_files == []


def test_upload_treats_server_duplicate_filename_rejection_as_exists(
    fake_driver_duplicate_filename_rejected_by_server, small_pdf
):
    # Reproduces the actual live bug: DealerCenter's own "already a file
    # named X" dialog was being read as a false SUCCESS by a check that
    # matched the filename quoted inside the dialog's own text.
    driver = fake_driver_duplicate_filename_rejected_by_server
    result = FileUploadTool().run(
        driver,
        local_pdf_path=str(small_pdf),
        invoice_number="1",
    )
    assert result.status == ToolStatus.EXISTS
    assert driver.dismiss_called is True


def test_upload_fails_when_files_tab_does_not_load(fake_driver_files_tab_never_loads, small_pdf):
    with pytest.raises(StepFailure) as exc:
        FileUploadTool().run(
            fake_driver_files_tab_never_loads,
            local_pdf_path=str(small_pdf),
            invoice_number="1",
        )
    assert "Files tab did not load" in exc.value.reason


def test_upload_fails_when_file_never_appears_in_grid(fake_driver_upload_never_appears, small_pdf):
    with pytest.raises(StepFailure) as exc:
        FileUploadTool().run(
            fake_driver_upload_never_appears,
            local_pdf_path=str(small_pdf),
            invoice_number="1",
        )
    assert "never appeared in the Files grid" in exc.value.reason
