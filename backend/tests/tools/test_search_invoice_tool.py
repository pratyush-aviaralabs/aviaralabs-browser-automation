import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.search_invoice_tool import (
    DEAL_CONTRACT_IFRAME_SELECTOR,
    DEAL_VEHICLE_DETAIL_IFRAME_SELECTOR,
    SEARCH_BOX_SELECTOR,
    SEARCH_RESULT_ROW_SELECTOR,
    SearchInvoiceTool,
)


def test_search_finds_single_inventory_match_and_clicks_into_it(fake_driver_one_inventory_match):
    result = SearchInvoiceTool().run(
        fake_driver_one_inventory_match, vin="1FTFW1E81NFAG16336", stock_number=None
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert fake_driver_one_inventory_match.filled[SEARCH_BOX_SELECTOR] == "G16336"
    assert SEARCH_RESULT_ROW_SELECTOR in fake_driver_one_inventory_match.clicks


def test_search_waits_for_dropdown_before_reading_it(fake_driver_dropdown_renders_late):
    # Must NOT read find_all_text() before waiting for the dropdown to
    # actually render — see the fixture's docstring for the live bug this
    # models.
    result = SearchInvoiceTool().run(
        fake_driver_dropdown_renders_late, vin="1FTFW1E81NFAG16336", stock_number=None
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"


def test_search_finds_single_deal_match_and_clicks_through_to_edit_vehicle(fake_driver_only_deal_match):
    """Confirmed live (2026-11-18): Inventory and Deal rows share one
    CSS selector — classified by "Deal #:" in the text, not a second
    selector. A single Deal match now clicks through: Deal row ->
    "Deal Details" modal -> vehicle link -> "Edit Vehicle" modal."""
    result = SearchInvoiceTool().run(
        fake_driver_only_deal_match, vin="1FTFW1E81NFAG16336", stock_number=None
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "deal"
    assert SEARCH_RESULT_ROW_SELECTOR in fake_driver_only_deal_match.clicks
    # Confirmed live (2026-11-18): the ENTIRE Edit Vehicle surface
    # (Cost Adds, vendor search, Save Confirmation) is nested TWO
    # iframe levels deep, not just its own title text — every
    # downstream Tool needs the driver switched into both levels to
    # work at all.
    assert fake_driver_only_deal_match.frame_selectors == [
        DEAL_CONTRACT_IFRAME_SELECTOR,
        DEAL_VEHICLE_DETAIL_IFRAME_SELECTOR,
    ]


def test_search_inventory_match_does_not_enter_an_iframe_context(fake_driver_one_inventory_match):
    result = SearchInvoiceTool().run(
        fake_driver_one_inventory_match, vin="1FTFW1E81NFAG16336", stock_number=None
    )
    assert result.data["match_type"] == "inventory"
    assert fake_driver_one_inventory_match.frame_selectors == []


def test_search_fails_when_deal_details_modal_never_opens(fake_driver_deal_details_never_opens):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(
            fake_driver_deal_details_never_opens, vin="1FTFW1E81NFAG16336", stock_number=None
        )
    assert "Deal Details modal did not open" in exc.value.reason


def test_search_fails_when_edit_vehicle_modal_never_opens(fake_driver_edit_vehicle_never_opens):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(
            fake_driver_edit_vehicle_never_opens, vin="1FTFW1E81NFAG16336", stock_number=None
        )
    assert "Edit Vehicle modal did not open" in exc.value.reason


def test_search_takes_inventory_path_when_both_inventory_and_deal_match(
    fake_driver_both_inventory_and_deal_match,
):
    """Confirmed required (2026-11-21): both an Inventory and a Deal
    match for the same query takes the Inventory path, same as a plain
    single-Inventory match — no hold, no new tool."""
    driver = fake_driver_both_inventory_and_deal_match
    result = SearchInvoiceTool().run(driver, vin="1FTFW1E81NFAG16336", stock_number=None)
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert result.data["also_matched_deal"] == "Deal #: 16228 ... Last 6 VIN: G16336"
    assert SEARCH_RESULT_ROW_SELECTOR in driver.clicks


def test_search_falls_back_to_stock_number_when_vin_tier_finds_nothing(
    fake_driver_falls_back_to_stock_number,
):
    result = SearchInvoiceTool().run(
        fake_driver_falls_back_to_stock_number, vin="1FTFW1E81NFAZZZZZZ", stock_number="22421"
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert result.data["query"] == "22421"


def test_search_falls_back_to_po_number_when_vin_and_stock_number_are_missing(
    fake_driver_falls_back_to_po_number,
):
    """VIN and stock number are both unavailable — falls straight to
    the PO-number tier without raising."""
    result = SearchInvoiceTool().run(
        fake_driver_falls_back_to_po_number, vin=None, stock_number=None, po_number="PO-4471"
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert result.data["query"] == "PO-4471"


def test_search_falls_back_to_customer_name_when_po_number_also_finds_nothing(
    fake_driver_falls_back_to_customer_name,
):
    """VIN, stock number, and PO number are all unavailable/empty —
    customer name is the last-resort tier."""
    result = SearchInvoiceTool().run(
        fake_driver_falls_back_to_customer_name,
        vin=None,
        stock_number=None,
        po_number=None,
        customer_name="Monson",
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert result.data["query"] == "Monson"


def test_search_fails_distinctly_on_no_match(fake_driver_no_matches):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(fake_driver_no_matches, vin="ZZZZZZ", stock_number=None)
    assert exc.value.reason == "not found in inventory or deal"


def test_search_fails_distinctly_on_ambiguous_match(fake_driver_two_inventory_matches):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(
            fake_driver_two_inventory_matches, vin="1FTFW1E81NFAG16336", stock_number=None
        )
    assert "ambiguous" in exc.value.reason


def test_search_ambiguous_message_names_both_categories_when_both_are_ambiguous(
    fake_driver_two_inventory_and_two_deal_matches,
):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(
            fake_driver_two_inventory_and_two_deal_matches, vin="1FTFW1E81NFAG16336", stock_number=None
        )
    assert "2 Inventory" in exc.value.reason
    assert "2 Deal" in exc.value.reason


def test_search_ignores_customer_rows_and_still_resolves_the_real_deal_match(
    fake_driver_customer_rows_and_one_deal_match,
):
    """Confirmed required (2026-11-25) — reproduces the exact live bug
    for query "21762": 3 Customer rows must NOT be miscounted as
    Inventory. The single real Deal match should succeed normally."""
    result = SearchInvoiceTool().run(
        fake_driver_customer_rows_and_one_deal_match, vin=None, stock_number=None, po_number="21762"
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "deal"


def test_search_reports_not_found_when_only_customer_rows_match(fake_driver_only_customer_rows):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(fake_driver_only_customer_rows, vin=None, stock_number=None, po_number="21762")
    assert exc.value.reason == "not found in inventory or deal"


def test_search_raises_when_no_search_key_given(fake_driver_no_matches):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(fake_driver_no_matches, vin=None, stock_number=None)
    assert exc.value.reason == "not found in inventory or deal"
