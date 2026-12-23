from ..automation.base import BrowserDriver
from .base import Tool, ToolResult, ToolStatus
from .flowhub_login_tool import ANALYTICS_URL

_CARD_XPATH = (
    "//span[text()='Category Sales by Day']"
    "/ancestor::div[.//button[normalize-space()='View'] or .//button[normalize-space()='Download']][1]"
)


class FlowhubCategorySalesDownloadTool(Tool):
    """Sets the Category Sales by Day widget's filters (store, Rec/Med,
    date) and captures its CSV download. Selectors confirmed live
    against the real app.flowhub.com on 2026-12-23 (see the design doc)."""

    name = "FlowhubCategorySalesDownloadTool"

    # See FlowhubAccountingReportTool's identical comment — the index
    # predicate must apply to a parenthesized node-set, not the bare
    # step, or it silently matches zero elements for index 2+.
    STORE_SELECT_SELECTOR = f"xpath=({_CARD_XPATH}//input[@data-testid='single-select'])[1]"
    TYPE_SELECT_SELECTOR = f"xpath=({_CARD_XPATH}//input[@data-testid='single-select'])[2]"
    START_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='start_date']"
    END_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='end_date']"
    DOWNLOAD_BUTTON_SELECTOR = f"xpath={_CARD_XPATH}//button[normalize-space()='Download']"

    def run(self, driver: BrowserDriver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult:
        driver.goto(ANALYTICS_URL)
        driver.select_option_prefix(self.STORE_SELECT_SELECTOR, store_name)
        type_option = "Rec" if report_type == "REC" else "Med"
        driver.select_option_prefix(self.TYPE_SELECT_SELECTOR, type_option)
        driver.fill(self.START_DATE_SELECTOR, date)
        driver.fill(self.END_DATE_SELECTOR, date)

        filename, csv_bytes = driver.download_via_click(self.DOWNLOAD_BUTTON_SELECTOR)

        return ToolResult(status=ToolStatus.SUCCESS, data={"filename": filename, "csv_bytes": csv_bytes})
