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
    assert fake_driver_one_inventory_match.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 0)]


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
    assert fake_driver_only_deal_match.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 0)]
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
    # The Inventory row is at index 0 in this fixture (Deal is index 1)
    # — confirms the Inventory row itself was clicked, not just
    # whichever row happens to be .first for the shared selector.
    assert driver.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 0)]


def test_search_inventory_match_wins_even_when_deal_rows_are_ambiguous(
    fake_driver_one_inventory_match_and_two_ambiguous_deal_rows,
):
    """Confirmed required (2026-12-09) — reproduces the exact live bug
    for query "F42116"/invoice 241321: a clean single Inventory match
    must resolve the search even when 2 Deal rows for the same vehicle
    would otherwise be ambiguous on their own. Deal-row ambiguity is
    never evaluated once Inventory has already resolved."""
    driver = fake_driver_one_inventory_match_and_two_ambiguous_deal_rows
    result = SearchInvoiceTool().run(driver, vin="KEF42116", stock_number=None)
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert result.data["also_matched_deal"] == "2 Deal rows (ambiguous, not acted on)"
    # The Inventory row is at index 0 in this fixture.
    assert driver.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 0)]


def test_search_fails_distinctly_on_ambiguous_deal_match_when_no_inventory(
    fake_driver_zero_inventory_and_two_deal_matches,
):
    """Pins the relocated "0 Inventory, ambiguous Deal rows" branch after
    the 2026-12-09 restructuring: with no Inventory row at all, 2 Deal
    rows must still raise ambiguous, not silently pick one."""
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(
            fake_driver_zero_inventory_and_two_deal_matches, vin="1FTFW1E81NFAG16336", stock_number=None
        )
    assert "2 Deal" in exc.value.reason


def test_search_resolves_multiple_deal_rows_for_the_same_vehicle_instead_of_failing(
    fake_driver_zero_inventory_and_two_same_vehicle_deal_matches,
):
    """Confirmed required (2026-12-15): 2+ Deal rows sharing the same
    VIN (e.g. a trade-in deal and a purchase deal on one car) isn't
    real ambiguity — pick either rather than raising."""
    driver = fake_driver_zero_inventory_and_two_same_vehicle_deal_matches
    result = SearchInvoiceTool().run(driver, vin="KEF42116", stock_number=None)
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "deal"
    assert driver.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 0)]


def test_search_still_fails_ambiguous_when_deal_rows_are_different_vehicles(
    fake_driver_zero_inventory_and_two_different_vehicle_deal_matches,
):
    """The same-VIN dedup above must not sweep up genuinely different
    vehicles matched by a loose query (e.g. customer name)."""
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(
            fake_driver_zero_inventory_and_two_different_vehicle_deal_matches,
            vin="1FTFW1E81NFAG16336",
            stock_number=None,
        )
    assert "2 Deal" in exc.value.reason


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
    Inventory. The single real Deal match should succeed normally.

    Also pins the follow-up bug found live (2026-11-26): with the 3
    Customer rows at indices 0-2 and the real Deal row at index 3,
    click()'s plain .first on the shared row selector would always hit
    a Customer row instead — exactly what happened in production
    (landed on "Erin Paris" 's customer page, not the Deal). Asserting
    the exact clicked index is what actually proves this is fixed;
    checking only match_type/status would have passed even with the
    old buggy click(), since this fake driver doesn't care which
    index was clicked — only click_nth_calls does."""
    driver = fake_driver_customer_rows_and_one_deal_match
    result = SearchInvoiceTool().run(driver, vin=None, stock_number=None, po_number="21762")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "deal"
    assert driver.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 3)]


def test_search_reports_not_found_when_only_customer_rows_match(fake_driver_only_customer_rows):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(fake_driver_only_customer_rows, vin=None, stock_number=None, po_number="21762")
    assert exc.value.reason == "not found in inventory or deal"


def test_search_ignores_prequal_row_and_still_resolves_the_real_inventory_match(
    fake_driver_prequal_row_and_one_inventory_match,
):
    """Confirmed required (2026-12-09) — reproduces the exact live bug
    for query "22196" (invoice S221258665): a PreQual row must NOT be
    miscounted as Inventory. The single real Inventory match should
    succeed normally."""
    driver = fake_driver_prequal_row_and_one_inventory_match
    result = SearchInvoiceTool().run(driver, vin=None, stock_number=None, po_number="22196")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    # The real Inventory row is at index 0 in this fixture (PreQual is
    # index 1) — confirms the Inventory row itself was clicked.
    assert driver.click_nth_calls == [(SEARCH_RESULT_ROW_SELECTOR, 0)]


def test_search_reports_not_found_when_only_prequal_rows_match(fake_driver_only_prequal_rows):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(fake_driver_only_prequal_rows, vin=None, stock_number=None, po_number="22196")
    assert exc.value.reason == "not found in inventory or deal"


def test_search_raises_when_no_search_key_given(fake_driver_no_matches):
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(fake_driver_no_matches, vin=None, stock_number=None)
    assert exc.value.reason == "not found in inventory or deal"


def test_search_ignores_an_unrelated_row_matched_only_by_a_vin_substring(
    fake_driver_stock_search_also_matches_unrelated_vin_substring,
):
    """Confirmed required (2026-12-19), reproduced live for invoice 591:
    DealerCenter's own search is a broad substring match across fields —
    searching stock number "22494" also surfaced an unrelated vehicle
    (and its Deal) whose VIN tail merely starts with the same digits.
    Only the row whose OWN Stock # genuinely equals the query should
    count — the unrelated row must never make this look ambiguous."""
    driver = fake_driver_stock_search_also_matches_unrelated_vin_substring
    result = SearchInvoiceTool().run(driver, vin=None, stock_number="22494")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert "Stock #: 22494" in result.data["row_text"]


def test_search_resolves_a_genuine_vin_collision_using_the_invoices_own_stock_number(
    fake_driver_vin_collision_two_real_vehicles,
):
    """Confirmed required (2026-12-19), reproduced live for invoice 616:
    two real, different vehicles can share the exact same last-6 VIN —
    a genuine collision, not a bug. When the invoice also carries its
    own stock_number, use it to pick the one row that's actually THIS
    vehicle instead of giving up as ambiguous."""
    driver = fake_driver_vin_collision_two_real_vehicles
    result = SearchInvoiceTool().run(driver, vin="1FT8W2BT7F80907", stock_number="22553")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["match_type"] == "inventory"
    assert "Stock #: 22553" in result.data["row_text"]


def test_search_still_reports_ambiguous_vin_collision_with_no_stock_number_to_disambiguate(
    fake_driver_vin_collision_two_real_vehicles,
):
    """Same real VIN collision as above, but with no stock_number on
    the invoice to break the tie — this must stay a genuine, honest
    ambiguous-match failure, not silently guess."""
    driver = fake_driver_vin_collision_two_real_vehicles
    with pytest.raises(StepFailure) as exc:
        SearchInvoiceTool().run(driver, vin="1FT8W2BT7F80907", stock_number=None)
    assert "ambiguous match" in exc.value.reason
