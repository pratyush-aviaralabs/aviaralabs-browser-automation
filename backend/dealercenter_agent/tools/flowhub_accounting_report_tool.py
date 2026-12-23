from ..automation.base import BrowserDriver
from .base import StepFailure, Tool, ToolResult, ToolStatus
from .flowhub_login_tool import ANALYTICS_URL

_CARD_XPATH = (
    "//span[text()='Accounting']"
    "/ancestor::div[.//button[normalize-space()='View'] or .//button[normalize-space()='Download']][1]"
)

ROW_LABELS = (
    "Total Cash After Change/Refunds",
    "Debit Received",
    "ACH Received",
    "Aeropay Received",
    "Total Fees in Dollars",
)


class FlowhubAccountingReportTool(Tool):
    """Sets the Accounting widget's filters (store, Rec/Med, date) and
    reads back the five confirmed row values, computing CASH/DEBIT/
    AEROPAY from them. Selectors confirmed live against the real
    app.flowhub.com on 2026-12-23 (see the design doc)."""

    name = "FlowhubAccountingReportTool"

    # Confirmed live (2026-12-24): the index predicate MUST be on a
    # parenthesized node-set, not appended directly to the step — XPath
    # evaluates "//input[@x][2]" as "the 2nd input[@x] sibling among its
    # OWN parent's children" (almost never true here, since each select
    # is alone in its own wrapper div), not "the 2nd input[@x] overall".
    # The un-parenthesized form silently matched zero elements for index
    # 2+, which surfaced as a 30s Locator.click timeout, not an error at
    # write time.
    STORE_SELECT_SELECTOR = f"xpath=({_CARD_XPATH}//input[@data-testid='single-select'])[1]"
    TYPE_SELECT_SELECTOR = f"xpath=({_CARD_XPATH}//input[@data-testid='single-select'])[2]"
    START_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='start_date']"
    END_DATE_SELECTOR = f"xpath={_CARD_XPATH}//input[@name='end_date']"
    VIEW_BUTTON_SELECTOR = f"xpath={_CARD_XPATH}//button[normalize-space()='View']"
    # A marker that only exists once the detail table has rendered —
    # confirmed live: the first row's own label.
    DETAIL_TABLE_MARKER_SELECTOR = f"xpath=//*[text()='{ROW_LABELS[0]}']"

    def run(self, driver: BrowserDriver, *, date: str, store_name: str, report_type: str, **kwargs) -> ToolResult:
        driver.goto(ANALYTICS_URL)
        driver.select_option_prefix(self.STORE_SELECT_SELECTOR, store_name)
        type_option = "Rec" if report_type == "REC" else "Med"
        driver.select_option_prefix(self.TYPE_SELECT_SELECTOR, type_option)
        driver.fill(self.START_DATE_SELECTOR, date)
        driver.fill(self.END_DATE_SELECTOR, date)
        driver.click(self.VIEW_BUTTON_SELECTOR)

        if not driver.wait_visible(self.DETAIL_TABLE_MARKER_SELECTOR, timeout_ms=15000):
            raise StepFailure(self.name, "Accounting detail table never appeared after View")

        raw: dict[str, float] = {}
        for label in ROW_LABELS:
            selector = f"xpath=//*[text()='{label}']/ancestor::tr[1]/td[last()]"
            try:
                text = driver.get_text(selector)
                raw[label] = float(text.replace("$", "").replace(",", ""))
            except Exception as exc:
                raise StepFailure(self.name, f"could not read/parse the '{label}' row: {exc}") from exc

        cash = raw["Total Cash After Change/Refunds"]
        debit = raw["Debit Received"]
        aeropay = (raw["ACH Received"] + raw["Aeropay Received"]) - raw["Total Fees in Dollars"]

        return ToolResult(
            status=ToolStatus.SUCCESS,
            data={"date": date, "CASH": cash, "DEBIT": debit, "AEROPAY": aeropay, "raw": raw},
        )
