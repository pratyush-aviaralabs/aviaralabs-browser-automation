import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.flowhub_accounting_report_tool import FlowhubAccountingReportTool

from ..fakes import FakeBrowserDriver

ROW_VALUES = {
    "Total Cash After Change/Refunds": "$13,626.92",
    "Debit Received": "$0.00",
    "ACH Received": "$116.29",
    "Aeropay Received": "$0.00",
    "Total Fees in Dollars": "$3.79",
}


@pytest.fixture
def fake_driver_with_table():
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: True

    def get_text(selector):
        for label, value in ROW_VALUES.items():
            if label in selector:
                return value
        raise AssertionError(f"unexpected selector: {selector}")

    driver.get_text = get_text
    return driver


def test_extracts_and_computes_cash_debit_aeropay(fake_driver_with_table):
    result = FlowhubAccountingReportTool().run(
        fake_driver_with_table, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC"
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["date"] == "2026-12-21"
    assert result.data["CASH"] == 13626.92
    assert result.data["DEBIT"] == 0.0
    assert result.data["AEROPAY"] == pytest.approx(116.29 - 3.79)
    assert fake_driver_with_table.select_prefix_calls[0] == (FlowhubAccountingReportTool.STORE_SELECT_SELECTOR, "Strawberry Fields - DTC")
    assert fake_driver_with_table.select_prefix_calls[1] == (FlowhubAccountingReportTool.TYPE_SELECT_SELECTOR, "Rec")
    assert fake_driver_with_table.filled[FlowhubAccountingReportTool.START_DATE_SELECTOR] == "2026-12-21"
    assert fake_driver_with_table.filled[FlowhubAccountingReportTool.END_DATE_SELECTOR] == "2026-12-21"


def test_med_report_type_selects_med_option(fake_driver_with_table):
    FlowhubAccountingReportTool().run(
        fake_driver_with_table, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="MED"
    )
    assert fake_driver_with_table.select_prefix_calls[1] == (FlowhubAccountingReportTool.TYPE_SELECT_SELECTOR, "Med")


def test_raises_step_failure_when_detail_table_never_appears():
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: False
    with pytest.raises(StepFailure) as exc:
        FlowhubAccountingReportTool().run(driver, date="2026-12-21", store_name="X", report_type="REC")
    assert exc.value.tool_name == "FlowhubAccountingReportTool"


def test_raises_step_failure_with_the_missing_label_named_when_one_row_is_absent():
    """Pins the Review Focus case: the table renders (wait_visible
    succeeds) but one specific labeled row has no data for this
    store/date — a real Playwright TimeoutError on that one row's
    get_text call, not a whole-page failure."""
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: True

    def get_text(selector):
        if "Aeropay Received" in selector:
            raise TimeoutError("locator not found")
        for label, value in ROW_VALUES.items():
            if label in selector:
                return value
        raise AssertionError(f"unexpected selector: {selector}")

    driver.get_text = get_text

    with pytest.raises(StepFailure) as exc:
        FlowhubAccountingReportTool().run(driver, date="2026-12-21", store_name="X", report_type="REC")
    assert exc.value.tool_name == "FlowhubAccountingReportTool"
    assert "Aeropay Received" in exc.value.reason
