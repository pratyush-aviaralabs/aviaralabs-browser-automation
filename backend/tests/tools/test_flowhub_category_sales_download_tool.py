import pytest

from dealercenter_agent.tools.base import ToolStatus
from dealercenter_agent.tools.flowhub_category_sales_download_tool import FlowhubCategorySalesDownloadTool

from ..fakes import FakeBrowserDriver


def test_sets_filters_and_captures_the_download():
    driver = FakeBrowserDriver()
    driver.on_download_via_click = lambda sel, t: ("Category Sales by Day Strawberry Fields - DTC 2026-12-21 2026-12-21.csv", b"category,amount\nFlower,100.00\n")

    result = FlowhubCategorySalesDownloadTool().run(
        driver, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC"
    )

    assert result.status == ToolStatus.SUCCESS
    assert result.data["filename"].startswith("Category Sales by Day")
    assert result.data["csv_bytes"] == b"category,amount\nFlower,100.00\n"
    assert driver.select_prefix_calls[0] == (FlowhubCategorySalesDownloadTool.STORE_SELECT_SELECTOR, "Strawberry Fields - DTC")
    assert driver.select_prefix_calls[1] == (FlowhubCategorySalesDownloadTool.TYPE_SELECT_SELECTOR, "Rec")
    assert driver.filled[FlowhubCategorySalesDownloadTool.START_DATE_SELECTOR] == "2026-12-21"
