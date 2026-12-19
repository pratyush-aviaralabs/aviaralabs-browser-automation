import re
import string
import time

from ..automation.base import BrowserDriver
from .base import StepFailure, Tool, ToolResult, ToolStatus

SEARCH_BOX_SELECTOR = "input[type='search'], input[placeholder*='Search' i]"

# Confirmed live (2026-11-18): Inventory AND Deal rows share the EXACT
# same CSS class — there is NOT a separate per-type selector the way
# DEAL_ROW_SELECTOR previously (wrongly) assumed. A Deal row's text
# always contains "Deal #:" (e.g. "Deal #: 16228 2022 FORD F150
# LIGHTNING Last 6 VIN: G16336 GENE MATTEW PARKER ... Status: Sold -
# Funded"); an Inventory row's never does. Classify by content, not by
# a second selector.
SEARCH_RESULT_ROW_SELECTOR = ".search-result-item"
DEAL_TEXT_MARKER = "Deal #:"
# Confirmed live (2026-11-25): the SAME dropdown/selector can ALSO
# return Customer rows (a third category the original Inventory/Deal
# classification didn't account for — they were silently miscounted as
# Inventory). Reproduced live for query "21762": 3 Customer rows + 1
# Deal row, 0 real Inventory rows, and the old code raised "ambiguous
# match: 3 Inventory rows" because of it. Every Customer row's text
# contains this literal marker (e.g. "ERIN PARIS\nLast 4 SSN:\nStatus:
# Working Deal\nHome: ...\nCell: ...\nWork:"), with nothing dynamic
# before it — same reliable substring-marker pattern as DEAL_TEXT_MARKER.
# Customer rows are never counted toward Inventory or Deal, never raise
# ambiguity, and are never clicked — only Inventory and Deal results
# are ever actionable here.
CUSTOMER_TEXT_MARKER = "Last 4 SSN:"
# Confirmed live (2026-12-09): a FOURTH category, PreQual, can also
# turn up in the same dropdown — reproduced for query "22196"
# (invoice S221258665): 1 real Inventory row + 1 PreQual row, and the
# old code raised "ambiguous match: 2 Inventory rows" because the
# PreQual row had neither the Deal nor Customer marker and fell into
# Inventory by default. Every PreQual row's text contains this literal
# marker (e.g. "PreQ #: 131768059\n2024 CHEVROLET SILVERA...\n538 W
# STATE ST, RAWLINS, WY, 82301\nLast 6 VIN: 339667"), same reliable
# substring-marker pattern as the others. PreQual rows are never
# counted toward Inventory, Deal, or Customer, never raise ambiguity,
# and are never clicked.
PREQUAL_TEXT_MARKER = "PreQ #:"
# Every Deal row reliably carries this — confirmed by every live Deal
# row sample seen so far. Used to tell "multiple Deal records against
# the SAME vehicle" (not real ambiguity — e.g. a trade-in deal and a
# purchase deal on one car) apart from "Deal rows for genuinely
# different vehicles" (a loose query, e.g. customer name, really did
# match more than one car — still a real ambiguity).
DEAL_VIN_RE = re.compile(r"Last 6 VIN:\s*(\S+)")
# Confirms the click actually landed on the vehicle detail page (where
# Cost Info / Cost Adds live) — confirmed live.
VEHICLE_DETAIL_LOADED_SELECTOR = "text=/Cost Info/i"
# Confirmed live (2026-11-18): clicking a Deal row opens a "Deal
# Details" modal (title "Deal Details - <id> <customer name>").
DEAL_DETAILS_MODAL_SELECTOR = "text=/Deal Details/i"
# Confirmed live (2026-11-18): the Deal Details dialog's own content
# (where the vehicle quick-link lives) is rendered inside an
# <iframe id="dc-iframe-dialog"> — a plain page-level selector can
# never reach it regardless of correctness; Playwright requires an
# explicit frame-scoped locator (see PlaywrightDriver._locator's
# "iframe=" convention). The link itself: <a
# dcuisharedstopclickpropagation href="#" target="_blank"
# title="<dynamic vehicle name>"><span class="d-block"><dynamic
# vehicle name></span></a> — anchored on the custom
# dcuisharedstopclickpropagation attribute specifically because the
# vehicle name/title text is dynamic per deal.
DEAL_CONTRACT_IFRAME_SELECTOR = "#dc-iframe-dialog"
# Confirmed live (2026-11-18): even force_click can't click the <a>
# itself — "Element is not visible" persisted even with force=True,
# meaning Playwright can't compute a click point at all (a zero-size
# bounding box, not a skippable actionability check), apparently
# because the <a> wraps a <span class="d-block"> child instead of
# being block-level itself. Click that inner span instead — it's the
# element that actually has real rendered dimensions — a click there
# still bubbles up to the <a>'s own click handler/navigation.
DEAL_DETAILS_VEHICLE_LINK_SELECTOR = (
    f"iframe={DEAL_CONTRACT_IFRAME_SELECTOR} >> a[dcuisharedstopclickpropagation] span.d-block"
)
# Confirmed live (2026-11-18): clicking that link opens a further
# "Edit Vehicle" modal, functionally identical in structure to the
# Inventory page's own vehicle detail view (same Cost Info/Cost Adds
# section, same tabs). It ALSO lives inside the same iframe — checked
# directly via console: document.body.innerText misses it entirely,
# iframe.contentDocument.body.innerText has it. Checked with the
# "iframe=" prefix specifically (not yet via enter_iframe(), which
# only gets switched on AFTER this confirms, so every earlier check in
# this method still correctly targets the top-level page).
EDIT_VEHICLE_MODAL_SELECTOR = f"iframe={DEAL_CONTRACT_IFRAME_SELECTOR} >> text=/Edit Vehicle/i"
# Confirmed live (2026-11-18): "Edit Vehicle"'s own title lives in
# DEAL_CONTRACT_IFRAME_SELECTOR, but its CONTENT (Cost Info/Cost Adds,
# everything CostAddTool/FileUploadTool touch) does not —
# doc.body.innerText there is missing "Cost Adds" entirely. It's one
# level deeper: an id-less nested <iframe> inside that one, whose src
# contains "vehicle/detail" — literally the same route/component the
# Inventory path's own page uses (?sourcePath=2&openInPopup=true
# appended). No static id exists to select it by, so this matches on
# the src substring instead.
DEAL_VEHICLE_DETAIL_IFRAME_SELECTOR = "iframe[src*='vehicle/detail']"


def _read_rows_with_retry(driver: BrowserDriver, selector: str, attempts: int = 3, delay_ms: int = 300) -> list[str]:
    """Confirmed live (2026-11-17): wait_visible() can succeed, and the
    very next find_all_text() call still reads empty — a brief re-render
    gap in Angular's reactive list, not a wrong selector (the same
    selector read correctly a second later via manual console check).
    A single read right after a wait isn't enough on its own; retry the
    read itself a few times before trusting 'nothing here'."""
    for attempt in range(attempts):
        rows = driver.find_all_text(selector)
        if rows:
            return rows
        if attempt < attempts - 1:
            time.sleep(delay_ms / 1000)
    return []


def _is_deal_row(text: str) -> bool:
    return DEAL_TEXT_MARKER in text


def _is_customer_row(text: str) -> bool:
    return CUSTOMER_TEXT_MARKER in text


def _is_prequal_row(text: str) -> bool:
    return PREQUAL_TEXT_MARKER in text


def _deal_vin(text: str) -> str | None:
    """Despite the name, this works on ANY row carrying "Last 6 VIN:" —
    confirmed live, Inventory rows show it too — _row_matches_query
    below reuses it for both."""
    match = DEAL_VIN_RE.search(text)
    return match.group(1) if match else None


STOCK_NUMBER_RE = re.compile(r"Stock #:\s*(\S+)")


def _row_stock_number(text: str) -> str | None:
    match = STOCK_NUMBER_RE.search(text)
    return match.group(1) if match else None


def _stock_number_matches(row_stock: str, query: str) -> bool:
    """A plain equality check, not a prefix/substring one — confirmed
    required (2026-12-19): dealer stock numbers can carry a trailing
    condition-code letter the invoice's own stock_number value never
    includes (e.g. real DealerCenter data showed "22276W" for an
    invoice whose own stock_number was plain "22276"). Stripping only
    TRAILING LETTERS (never digits) before comparing accepts that case
    while still rejecting an unrelated VIN tail that merely starts
    with the same digits (confirmed live: query "22276" also matched
    an unrelated vehicle's VIN tail "222761" — stripping letters from
    that, since it's not even in the Stock # field, never applies)."""
    return row_stock.strip().rstrip(string.ascii_letters).casefold() == query.strip().casefold()


def _row_matches_query(row_text: str, query: str) -> bool:
    """Confirmed required (2026-12-19), reproduced live for invoices
    591 and 793: DealerCenter's own search is a broad substring match
    across multiple fields (Stock #, VIN tail, even a Customer row's
    phone number) — a query like "22494" can surface an entirely
    unrelated vehicle merely because its VIN tail starts with those
    digits. A row only counts as a real candidate if ITS OWN Stock #
    or VIN tail actually matches what was searched for — checking
    both (not short-circuiting on whichever is present first) matters
    because a stock-number-tier query can genuinely match via VIN and
    vice versa; DealerCenter's search doesn't distinguish by tier.
    Rows with neither field at all (synthetic test fixtures, or any
    row shape not yet seen live) fail OPEN — this only filters out
    rows that fail an identifiable field that's actually present."""
    stock = _row_stock_number(row_text)
    vin_tail = _deal_vin(row_text)
    if stock is None and vin_tail is None:
        return True
    if stock is not None and _stock_number_matches(stock, query):
        return True
    if vin_tail is not None and vin_tail.strip().casefold() == query.strip().casefold():
        return True
    return False


class SearchInvoiceTool(Tool):
    """Four sequential search tiers: VIN last-6, then stock number, then
    PO number, then customer name — each one only tried if its field was
    given and every earlier tier came up empty. The PO-number/customer-
    name tiers exist specifically for invoices with no VIN and no stock
    number (the two more reliable identifiers), per the same identify-
    this-vehicle-however-we-can intent as the VIN->stock fallback. Each
    tier reads every result row (Inventory, Deal, Customer, AND PreQual
    share one selector, confirmed live — see SEARCH_RESULT_ROW_SELECTOR)
    and classifies by content. Only Inventory and Deal rows are ever
    actionable — Customer and PreQual rows are recognized and
    discarded, never counted toward either category (see
    CUSTOMER_TEXT_MARKER, PREQUAL_TEXT_MARKER).

    - Exactly one Inventory match, no Deal match: click through,
      landing on the vehicle detail page (unchanged from before).
    - Exactly one Deal match, no Inventory match: click through the
      Deal -> Deal Details modal -> vehicle link -> Edit Vehicle modal,
      which is functionally the same vehicle-detail surface
      CostAddTool/FileUploadTool already work against.
    - Exactly one Inventory match, ANY number of Deal rows (zero, one,
      or ambiguously many — confirmed required 2026-12-09, reproduced
      live for query "F42116"/invoice 241321: 1 clean Inventory match
      + 2 Deal rows for the same vehicle/customer): always take the
      Inventory path. Deal-row ambiguity is never even evaluated once
      Inventory has resolved — it's recorded in the result data
      (also_matched_deal) but never blocks or gets acted on.
    - More than one Inventory match: ambiguous, regardless of the Deal
      side — the failure message also names the Deal count if that's
      ALSO ambiguous (e.g. "ambiguous match: 2 Inventory rows and 3
      Deal rows for query '21762'"), for transparency, but Inventory's
      own ambiguity is reason enough to stop either way.
    - Zero Inventory matches, more than one Deal match: ambiguous — only
      reached at all once Inventory has nothing to offer.
    - Zero Inventory matches, exactly one Deal match: click through the
      Deal -> Deal Details modal -> vehicle link -> Edit Vehicle modal,
      which is functionally the same vehicle-detail surface
      CostAddTool/FileUploadTool already work against.
    - No Inventory or Deal match at all: "not found in inventory or
      deal" — transparent about having checked both, not just one."""

    name = "SearchInvoiceTool"

    def run(
        self,
        driver: BrowserDriver,
        vin: str | None = None,
        stock_number: str | None = None,
        po_number: str | None = None,
        customer_name: str | None = None,
        **kwargs,
    ) -> ToolResult:
        if vin:
            # stock_number passed as a tie-break hint, not a query of
            # its own — see _search_once's docstring: two different
            # real vehicles can genuinely share the same last-6 VIN.
            result = self._search_once(driver, vin[-6:], stock_number_hint=stock_number)
            if result is not None:
                return result

        if stock_number:
            result = self._search_once(driver, stock_number)
            if result is not None:
                return result

        if po_number:
            result = self._search_once(driver, po_number)
            if result is not None:
                return result

        if customer_name:
            result = self._search_once(driver, customer_name)
            if result is not None:
                return result

        raise StepFailure(self.name, "not found in inventory or deal")

    def _search_once(
        self, driver: BrowserDriver, query: str, stock_number_hint: str | None = None
    ) -> ToolResult | None:
        """stock_number_hint is only ever passed for the VIN tier — see
        run(). It exists purely to break a genuine last-6-VIN
        collision between two different real vehicles (confirmed live,
        invoice 616); every other tier searches BY the invoice's own
        stock_number/po_number/customer_name directly and has no need
        for a separate hint."""
        driver.fill(SEARCH_BOX_SELECTOR, query)

        # The dropdown renders asynchronously after typing — find_all_text()
        # is a single-shot read, not a poll, so calling it immediately after
        # fill() races the render and reads an empty dropdown every time,
        # regardless of whether the row selector is correct. Same bug class
        # as LoginTool's redirect race and dismiss_blocking_modals' async-
        # modal race.
        driver.wait_visible(SEARCH_RESULT_ROW_SELECTOR, timeout_ms=8000)
        all_rows = _read_rows_with_retry(driver, SEARCH_RESULT_ROW_SELECTOR)

        # Customer and PreQual rows are recognized and dropped entirely
        # — never counted toward Inventory or Deal, never part of any
        # ambiguity check, never clicked. See CUSTOMER_TEXT_MARKER's
        # and PREQUAL_TEXT_MARKER's comments for why (live bugs: both
        # were previously miscounted as Inventory). _row_matches_query
        # additionally drops any row DealerCenter's own broad substring
        # search surfaced whose OWN Stock #/VIN doesn't actually match
        # what was searched — see its docstring (confirmed live,
        # invoices 591/793).
        inventory_rows = [
            r
            for r in all_rows
            if not _is_deal_row(r)
            and not _is_customer_row(r)
            and not _is_prequal_row(r)
            and _row_matches_query(r, query)
        ]
        # Deal rows deliberately do NOT get the same _row_matches_query
        # filter — confirmed required (2026-12-19): a Deal's real match
        # can legitimately be via a field this app never sees in the
        # row text at all (PO#, an internal deal reference), so a Deal
        # row's own VIN tail not equaling the query doesn't mean it's
        # irrelevant the way it does for Inventory rows. The existing
        # same-VIN dedup below already handles Deal-row ambiguity on
        # its own terms.
        deal_rows = [r for r in all_rows if _is_deal_row(r)]

        # Confirmed required (2026-12-19), reproduced live for invoice
        # 616: two different real vehicles can share the exact same
        # last-6 VIN — a genuine collision _row_matches_query can't
        # resolve on its own (both rows' own VIN tails really do match
        # the query). When the invoice also carries its own
        # stock_number, use it to pick the one row that's actually
        # THIS vehicle before giving up as ambiguous.
        if len(inventory_rows) > 1 and stock_number_hint:
            narrowed = [r for r in inventory_rows if _row_matches_query(r, stock_number_hint)]
            if len(narrowed) == 1:
                inventory_rows = narrowed

        # Confirmed required (2026-12-09), reproduced live for query
        # "F42116" (invoice 241321): a single, clean Inventory match
        # (Stock #: 22500, matching this invoice's own stock_number)
        # alongside 2 Deal rows for the same vehicle/customer must
        # still resolve via Inventory — the Deal side's ambiguity is
        # never even evaluated once Inventory has already resolved to
        # exactly one row. Only raise Inventory's own ambiguity here;
        # Deal-row ambiguity is checked later, and only reached at all
        # when Inventory found zero matches.
        if len(inventory_rows) > 1:
            ambiguous_parts = [f"{len(inventory_rows)} Inventory"]
            if len(deal_rows) > 1:
                ambiguous_parts.append(f"{len(deal_rows)} Deal")
            raise StepFailure(
                self.name,
                f"ambiguous match: {' and '.join(ambiguous_parts)} rows for query {query!r}",
            )

        if len(inventory_rows) == 1:
            # Confirmed required (2026-11-21, extended 2026-12-09): when
            # Deal row(s) are ALSO present for this same query — even
            # ambiguously so (2+) — still take the Inventory path, don't
            # hold/escalate. also_matched_deal records that for anyone
            # auditing the run; it doesn't change the click path.
            #
            # click_nth, NOT click — confirmed required (2026-11-26):
            # SEARCH_RESULT_ROW_SELECTOR matches every row in the
            # dropdown (Inventory, Customer, AND Deal alike). Plain
            # click()'s .first lands on whichever row happens to render
            # earliest in the DOM — NOT necessarily this one — once
            # Customer rows are in the mix (they render before Deal/
            # Inventory sections). Click the SPECIFIC row this
            # classification identified, by its real index in all_rows.
            driver.click_nth(SEARCH_RESULT_ROW_SELECTOR, all_rows.index(inventory_rows[0]))
            if not driver.wait_visible(VEHICLE_DETAIL_LOADED_SELECTOR, timeout_ms=15000):
                raise StepFailure(
                    self.name, "clicked Inventory match but vehicle detail page did not load"
                )
            return ToolResult(
                status=ToolStatus.SUCCESS,
                data={
                    "match_type": "inventory",
                    "row_text": inventory_rows[0],
                    "query": query,
                    "also_matched_deal": (
                        deal_rows[0]
                        if len(deal_rows) == 1
                        else (f"{len(deal_rows)} Deal rows (ambiguous, not acted on)" if deal_rows else None)
                    ),
                },
            )

        # Only reached when Inventory found zero matches — Deal
        # ambiguity never blocks a resolvable Inventory match (see
        # above), but it's the real, final answer once Inventory can't
        # offer one at all.
        if len(deal_rows) > 1:
            # Confirmed required (2026-12-15): multiple Deal rows for
            # the SAME vehicle (same VIN) aren't a real ambiguity — just
            # duplicate deal records (e.g. a trade-in deal and a
            # purchase deal on one car). Collapse to the first one;
            # only differing VINs are a genuine ambiguous match.
            deal_vins = {_deal_vin(r) for r in deal_rows}
            if len(deal_vins) == 1 and None not in deal_vins:
                deal_rows = deal_rows[:1]
            else:
                raise StepFailure(
                    self.name,
                    f"ambiguous match: {len(deal_rows)} Deal rows for query {query!r}",
                )

        if len(deal_rows) == 1:
            # click_nth, NOT click — same reasoning as the Inventory
            # path above: click the specific row this classification
            # identified as the Deal match, not just whatever renders
            # first for the shared selector.
            driver.click_nth(SEARCH_RESULT_ROW_SELECTOR, all_rows.index(deal_rows[0]))
            if not driver.wait_visible(DEAL_DETAILS_MODAL_SELECTOR, timeout_ms=15000):
                raise StepFailure(self.name, "clicked Deal match but Deal Details modal did not open")
            # force_click, not click — confirmed live (2026-11-18): the
            # locator resolves to exactly the right <a> (confirmed via
            # Playwright's own log), but its plain visibility check
            # disagrees with what's actually on screen — same class of
            # Playwright-heuristic-vs-real-rendering mismatch already
            # hit with the Cost Adds Save button, likely because this
            # <a> wraps a <span class="d-block"> child rather than
            # being block-level itself.
            driver.force_click(DEAL_DETAILS_VEHICLE_LINK_SELECTOR)
            if not driver.wait_visible(EDIT_VEHICLE_MODAL_SELECTOR, timeout_ms=15000):
                raise StepFailure(
                    self.name, "clicked the vehicle link in Deal Details but Edit Vehicle modal did not open"
                )
            # From here on, every downstream Tool (CostAddTool,
            # FileUploadTool, ...) needs to resolve its selectors
            # nested TWO iframe levels deep — confirmed live
            # (2026-11-18) that Edit Vehicle's own title lives in the
            # first level, but its actual content (Cost Info/Cost
            # Adds) is one level deeper still. Each enter_iframe() call
            # pushes one more level; every subsequent selector-based
            # call on this driver becomes transparent to that, with
            # zero changes needed in any other Tool.
            driver.enter_iframe(DEAL_CONTRACT_IFRAME_SELECTOR)
            driver.enter_iframe(DEAL_VEHICLE_DETAIL_IFRAME_SELECTOR)
            if not driver.wait_visible(VEHICLE_DETAIL_LOADED_SELECTOR, timeout_ms=15000):
                raise StepFailure(
                    self.name,
                    "entered the Deal's nested vehicle-detail iframe but its content "
                    "(Cost Info) never loaded",
                )
            return ToolResult(
                status=ToolStatus.SUCCESS,
                data={"match_type": "deal", "row_text": deal_rows[0], "query": query},
            )

        return None
