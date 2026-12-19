import pytest

from dealercenter_agent.tools.login_tool import (
    AUTH_HOST,
    BASE_URL,
    EMAIL_METHOD_OPTION_SELECTOR,
    MFA_CODE_SELECTOR,
    PASSWORD_SELECTOR,
    SEARCH_BOX_SELECTOR,
    TRY_ANOTHER_METHOD_SELECTOR,
    USERNAME_SELECTOR,
)
from dealercenter_agent.tools.search_invoice_tool import (
    DEAL_DETAILS_MODAL_SELECTOR,
    SEARCH_RESULT_ROW_SELECTOR,
    SEARCH_BOX_SELECTOR as SEARCH_INVOICE_BOX_SELECTOR,
)
from dealercenter_agent.tools.cost_add_tool import (
    EXISTING_MEMO_SELECTOR,
    MODAL_OPEN_SELECTOR as COST_ADD_MODAL_OPEN_SELECTOR,
    NEW_ROW_DATE_SELECTOR,
    ROW_SELECTOR,
    VENDOR_RESULT_ROW_SELECTOR,
    VENDOR_SEARCH_INPUT_SELECTOR,
)
from dealercenter_agent.tools.dealercenter_dialogs import SAVE_CONFIRMATION_YES_SELECTOR
from dealercenter_agent.tools.file_upload_tool import (
    DUPLICATE_FILENAME_ERROR_SELECTOR,
    EXISTING_FILE_NAME_SELECTOR,
    NEXT_PAGE_BUTTON_SELECTOR,
)

from ..fakes import FakeBrowserDriver


@pytest.fixture(autouse=True)
def _no_real_sleep_before_save(monkeypatch):
    """CostAddTool.run() sleeps SAVE_SETTLE_DELAY_SECONDS before Save —
    zero it out for every test in this package so the suite doesn't pay
    that real-world timing cushion on every success-path test."""
    import dealercenter_agent.tools.cost_add_tool as cost_add_tool_module

    monkeypatch.setattr(cost_add_tool_module, "SAVE_SETTLE_DELAY_SECONDS", 0)


LOGIN_URL = f"https://{AUTH_HOST}/u/login"
MFA_URL = f"https://{AUTH_HOST}/u/mfa-email-challenge"
DASHBOARD_URL = f"{BASE_URL}/apps/shell/reports/home"


@pytest.fixture
def fake_driver_already_logged_in() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.current_url_value = DASHBOARD_URL
    driver.on_wait_visible = lambda sel, t: "search" in sel.lower() or sel == SEARCH_BOX_SELECTOR
    return driver


def _stage_machine_driver(mfa_accepts: bool) -> FakeBrowserDriver:
    state = {"stage": "login_page"}
    driver = FakeBrowserDriver()

    def current_url() -> str:
        return {"login_page": LOGIN_URL, "mfa_page": MFA_URL, "dashboard": DASHBOARD_URL}[
            state["stage"]
        ]

    def on_submit(_selector: str) -> None:
        if state["stage"] == "login_page":
            state["stage"] = "mfa_page"
        elif state["stage"] == "mfa_page" and mfa_accepts:
            state["stage"] = "dashboard"
        # mfa_accepts=False: stays on mfa_page forever, simulating rejection

    def on_wait_visible(selector: str, _timeout_ms: int) -> bool:
        stage = state["stage"]
        if stage == "dashboard":
            return "search" in selector.lower()
        if stage == "login_page":
            return selector in (USERNAME_SELECTOR, PASSWORD_SELECTOR)
        if stage == "mfa_page":
            return selector == MFA_CODE_SELECTOR
        return False

    driver.current_url = current_url  # type: ignore[method-assign]
    driver.on_click_submit_near = on_submit
    driver.on_wait_visible = on_wait_visible
    return driver


@pytest.fixture
def fake_driver_requires_mfa() -> FakeBrowserDriver:
    return _stage_machine_driver(mfa_accepts=True)


@pytest.fixture
def fake_driver_always_rejects_mfa() -> FakeBrowserDriver:
    return _stage_machine_driver(mfa_accepts=False)


def _email_switch_driver(*, try_another_method_offered: bool) -> FakeBrowserDriver:
    """Confirmed live (2026-12-09): MFA can first present as SMS, with a
    "Try another method" link that leads to a method-selection screen
    (SMS / Email), then an email-challenge screen using the SAME
    MFA_CODE_SELECTOR markup as the SMS screen. Models that full chain
    when try_another_method_offered=True; when False, the SMS screen
    never offers a method switch at all, so the tool must fall through
    to the existing plain-SMS flow rather than erroring."""
    state = {"stage": "login_page"}
    driver = FakeBrowserDriver()
    driver.get_text_value = ""

    def on_submit(_selector: str) -> None:
        if state["stage"] == "login_page":
            state["stage"] = "mfa_sms_page"
            driver.get_text_value = "We've sent a text message to +1 ***-***-0774"
        elif state["stage"] in ("mfa_sms_page", "mfa_email_page"):
            state["stage"] = "dashboard"

    def on_click(selector: str) -> None:
        if state["stage"] == "mfa_sms_page" and selector == TRY_ANOTHER_METHOD_SELECTOR:
            state["stage"] = "mfa_method_select_page"
        elif state["stage"] == "mfa_method_select_page" and selector == EMAIL_METHOD_OPTION_SELECTOR:
            state["stage"] = "mfa_email_page"
            driver.get_text_value = "We've sent an email to case***@tail***"

    def on_wait_visible(selector: str, _timeout_ms: int) -> bool:
        stage = state["stage"]
        if stage == "login_page":
            return selector in (USERNAME_SELECTOR, PASSWORD_SELECTOR)
        if stage == "mfa_sms_page":
            if selector == MFA_CODE_SELECTOR:
                return True
            if selector == TRY_ANOTHER_METHOD_SELECTOR:
                return try_another_method_offered
            return False
        if stage == "mfa_method_select_page":
            return selector == EMAIL_METHOD_OPTION_SELECTOR
        if stage == "mfa_email_page":
            return selector == MFA_CODE_SELECTOR
        if stage == "dashboard":
            return "search" in selector.lower()
        return False

    driver.current_url = lambda: BASE_URL  # type: ignore[method-assign]
    driver.on_click_submit_near = on_submit
    driver.on_click = on_click
    driver.on_wait_visible = on_wait_visible
    return driver


@pytest.fixture
def fake_driver_mfa_switches_sms_to_email() -> FakeBrowserDriver:
    return _email_switch_driver(try_another_method_offered=True)


@pytest.fixture
def fake_driver_mfa_sms_with_no_method_switch_offered() -> FakeBrowserDriver:
    return _email_switch_driver(try_another_method_offered=False)


@pytest.fixture
def fake_driver_url_lags_behind_redirect() -> FakeBrowserDriver:
    """Reproduces the exact live bug: immediately after goto(), a client-
    side redirect to the auth host hasn't happened YET, so current_url()
    lies and still reports the pre-redirect app host — UNTIL something has
    actually waited for the page to settle, at which point it tells the
    truth. wait_visible() always reports "not found" (nothing ever
    appears — this driver never actually gets logged in), but the act of
    calling it is what the real wait_for(state="visible") poll spends
    time on live, letting the redirect catch up.

    A caller that reads current_url() before waiting for anything sees
    the stale "not on auth host" read and wrongly reports success; a
    caller that waits first (even for something that never appears) sees
    the real, by-then-accurate auth-host URL."""
    driver = FakeBrowserDriver()
    state = {"waited": False}

    def current_url() -> str:
        return (BASE_URL + "/") if not state["waited"] else LOGIN_URL

    def on_wait_visible(_sel: str, _timeout_ms: int) -> bool:
        state["waited"] = True
        return False  # nothing ever appears

    driver.current_url = current_url  # type: ignore[method-assign]
    driver.on_wait_visible = on_wait_visible
    return driver


@pytest.fixture
def fake_driver_stale_session_redirects_through_third_party_domain() -> FakeBrowserDriver:
    """Reproduces a second, distinct live bug beyond the one modeled by
    fake_driver_url_lags_behind_redirect above: a stale/expired saved
    session's redirect doesn't land directly on AUTH_HOST — it passes
    through an SSO/identity-provider domain first (confirmed live,
    2026-12-09: a blank DealerCenter login form rendered at a URL that
    never contained "auth.dealercenter.net" at the moment
    _looks_logged_in() read it, so `AUTH_HOST not in current_url()` was
    True and the tool wrongly declared reused_session=True while never
    actually filling in real credentials).

    The username field DOES reliably become visible (it's the actual
    login form rendering) — current_url() never settles on AUTH_HOST at
    all in this fixture, modeling a redirect chain that bypasses it
    entirely. A correct implementation must trust the username field's
    visibility over any current_url() heuristic."""
    driver = FakeBrowserDriver()

    def current_url() -> str:
        return "https://dealercenter.us.auth0.com/u/login?state=abc123"

    def on_wait_visible(selector: str, _timeout_ms: int) -> bool:
        return selector == USERNAME_SELECTOR or selector == PASSWORD_SELECTOR

    driver.current_url = current_url  # type: ignore[method-assign]
    driver.on_wait_visible = on_wait_visible
    return driver


@pytest.fixture
def fake_driver_one_inventory_match() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = ["2022 FORD F150 ... Last 6 VIN: G16336"]
    driver.on_wait_visible = lambda sel, t: True  # vehicle detail page "loads" after the click
    return driver


@pytest.fixture
def fake_driver_dropdown_renders_late() -> FakeBrowserDriver:
    """Reproduces the exact live bug: find_all_text() is a single-shot
    read, not a poll — calling it immediately after fill(), with no wait
    in between, can read the dropdown before Angular has rendered it.
    Here, find_all_text() returns nothing UNTIL wait_visible() has been
    called at least once (modeling the real render completing during
    that wait) — a caller that reads before waiting sees an empty
    dropdown and wrongly concludes 'not found'."""
    driver = FakeBrowserDriver()
    state = {"waited": False}

    def on_wait_visible(_sel: str, _timeout_ms: int) -> bool:
        state["waited"] = True
        return True

    def on_find_all_text(selector: str) -> list[str]:
        if not state["waited"]:
            return []
        if selector == SEARCH_RESULT_ROW_SELECTOR:
            return ["2022 FORD F150 ... Last 6 VIN: G16336"]
        return []

    driver.on_wait_visible = on_wait_visible
    driver.on_find_all_text = on_find_all_text
    return driver


@pytest.fixture
def fake_driver_falls_back_to_stock_number() -> FakeBrowserDriver:
    """VIN tier finds nothing; stock-number tier finds a single
    Inventory match. Proves the two-tier fallback actually tries tier 2
    instead of stopping at tier 1's clean zero-match."""
    driver = FakeBrowserDriver()

    def on_find_all_text(selector: str) -> list[str]:
        last_query = driver.filled.get(SEARCH_INVOICE_BOX_SELECTOR)
        if selector == SEARCH_RESULT_ROW_SELECTOR and last_query == "22421":
            return ["2022 FORD F150 ... Stock #: 22421"]
        return []

    driver.on_find_all_text = on_find_all_text
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_only_deal_match() -> FakeBrowserDriver:
    """Confirmed live (2026-11-18): clicking the single Deal row opens
    "Deal Details", then clicking the vehicle link inside it opens
    "Edit Vehicle" — on_wait_visible=True models both succeeding."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = ["Deal #: 16228 ... Last 6 VIN: G16336"]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_deal_details_never_opens() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = ["Deal #: 16228 ... Last 6 VIN: G16336"]
    driver.on_wait_visible = lambda sel, t: False
    return driver


@pytest.fixture
def fake_driver_edit_vehicle_never_opens() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = ["Deal #: 16228 ... Last 6 VIN: G16336"]
    driver.on_wait_visible = lambda sel, t: sel == DEAL_DETAILS_MODAL_SELECTOR
    return driver


@pytest.fixture
def fake_driver_both_inventory_and_deal_match() -> FakeBrowserDriver:
    """Confirmed required (2026-11-21): when both an Inventory and a
    Deal match turn up for the same query, take the Inventory path —
    same as a plain single-Inventory match."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "2022 FORD F150 ... Last 6 VIN: G16336",
        "Deal #: 16228 ... Last 6 VIN: G16336",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_falls_back_to_po_number() -> FakeBrowserDriver:
    """VIN and stock-number tiers find nothing; PO-number tier finds a
    single Inventory match."""
    driver = FakeBrowserDriver()

    def on_find_all_text(selector: str) -> list[str]:
        last_query = driver.filled.get(SEARCH_INVOICE_BOX_SELECTOR)
        if selector == SEARCH_RESULT_ROW_SELECTOR and last_query == "PO-4471":
            return ["2022 FORD F150 ... PO #: PO-4471"]
        return []

    driver.on_find_all_text = on_find_all_text
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_falls_back_to_customer_name() -> FakeBrowserDriver:
    """VIN, stock-number, AND PO-number tiers all find nothing;
    customer-name tier finds a single Inventory match — the last-resort
    tier."""
    driver = FakeBrowserDriver()

    def on_find_all_text(selector: str) -> list[str]:
        last_query = driver.filled.get(SEARCH_INVOICE_BOX_SELECTOR)
        if selector == SEARCH_RESULT_ROW_SELECTOR and last_query == "Monson":
            return ["2022 FORD F150 ... Monson"]
        return []

    driver.on_find_all_text = on_find_all_text
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_no_matches() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = []
    return driver


@pytest.fixture
def fake_driver_two_inventory_matches() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = ["row one", "row two"]
    return driver


@pytest.fixture
def fake_driver_two_inventory_and_two_deal_matches() -> FakeBrowserDriver:
    """Both categories ambiguous at once — the failure message must
    name both, not just whichever check runs first."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "row one",
        "row two",
        "Deal #: 1 ...",
        "Deal #: 2 ...",
    ]
    return driver


@pytest.fixture
def fake_driver_zero_inventory_and_two_deal_matches() -> FakeBrowserDriver:
    """No Inventory row at all — Deal-row ambiguity is the real, final
    answer here, not something to skip past."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "Deal #: 1 ...",
        "Deal #: 2 ...",
    ]
    return driver


@pytest.fixture
def fake_driver_zero_inventory_and_two_same_vehicle_deal_matches() -> FakeBrowserDriver:
    """Confirmed required (2026-12-15): 2 Deal rows for the SAME
    vehicle (e.g. a trade-in deal and a purchase deal on one car) isn't
    real ambiguity — every Deal row reliably carries its own
    "Last 6 VIN: ..." marker, so rows sharing one VIN resolve by
    picking the first rather than failing."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "Deal #: 16371\n2019 FORD F250 SUPER DU...\nLast 6 VIN: F42116\nREINALDO FLORES\n"
        "104 STANFORD CIR\nStatus: Pending - Working Lead\nDeal Date: 12/3/2026",
        "Deal #: 16370\n2019 FORD F250 SUPER DU...\nLast 6 VIN: F42116\nREINALDO FLORES\n"
        "104 STANFORD CIR\nStatus: Pending - Working Lead\nDeal Date: 12/3/2026",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_zero_inventory_and_two_different_vehicle_deal_matches() -> FakeBrowserDriver:
    """Two Deal rows with DIFFERING VINs — genuinely different vehicles
    matched by a loose query (e.g. customer name) — must still raise
    ambiguous, not get swept up by the same-VIN dedup above."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "Deal #: 16371\n2019 FORD F250 SUPER DU...\nLast 6 VIN: F42116\nREINALDO FLORES\n"
        "104 STANFORD CIR\nStatus: Pending - Working Lead\nDeal Date: 12/3/2026",
        "Deal #: 16228\n2022 FORD F150 LIGHTNING...\nLast 6 VIN: G16336\nGENE MATTEW PARKER\n"
        "Status: Sold - Funded",
    ]
    return driver


@pytest.fixture
def fake_driver_one_inventory_match_and_two_ambiguous_deal_rows() -> FakeBrowserDriver:
    """Confirmed live (2026-12-09), reproduced for query "F42116"
    (invoice 241321): 1 clean Inventory row (Stock #: 22500, matching
    this invoice's own stock_number) + 2 Deal rows for the same
    vehicle/customer (REINALDO FLORES, both "Pending - Working Lead").
    Before this fix, the Deal side's ambiguity (2 rows) was evaluated
    and raised BEFORE the code ever checked that Inventory had already
    resolved cleanly — this fixture proves Inventory now wins instead."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "2019 FORD F250 SUPER DUTY CREW CAB XLT PICKUP 4D 6 3/4 FT\nLast 6 VIN: F42116\n"
        "Status: In Inventory\nExt. Color: SILVER\nStock #: 22500\nMileage: 127839",
        "Deal #: 16371\n2019 FORD F250 SUPER DU...\nLast 6 VIN: F42116\nREINALDO FLORES\n"
        "104 STANFORD CIR\nStatus: Pending - Working Lead\nDeal Date: 12/3/2026",
        "Deal #: 16370\n2019 FORD F250 SUPER DU...\nLast 6 VIN: F42116\nREINALDO FLORES\n"
        "104 STANFORD CIR\nStatus: Pending - Working Lead\nDeal Date: 12/3/2026",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_customer_rows_and_one_deal_match() -> FakeBrowserDriver:
    """Confirmed live (2026-11-25), reproduced for query "21762": 3
    Customer rows + 1 Deal row, 0 real Inventory rows. Before the
    Customer-row fix, the 3 Customer rows were miscounted as Inventory,
    raising a false "ambiguous match: 3 Inventory rows" — this fixture
    proves the real, single Deal match now succeeds instead."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "ERIN PARIS\nLast 4 SSN:\nStatus: Working Deal\nHome: 2176225223\nCell: 2176225223\nWork:",
        "GARRETT CAMPBELL\nLast 4 SSN:\nStatus: Lost\nHome: 2176213650\nCell: 2176213650\nWork:",
        "ERIN PARIS\nLast 4 SSN:\nStatus: Lost\nHome: 2176225223\nCell: 2176225223\nWork:",
        "Deal #: 16232\n2022 TOYOTA RAV4\nLast 6 VIN: 255126\nJEANETTE OSTRAND\n236 W 9TH ST\n"
        "Co-Buyer: JEFFREY OSTRAND\nStatus: Sold - Contract in Transit\nDeal Date: 11/12/2026",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_only_customer_rows() -> FakeBrowserDriver:
    """All 3 rows are Customer — no real Inventory or Deal match, so
    this must report "not found", not "ambiguous"."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "ERIN PARIS\nLast 4 SSN:\nStatus: Working Deal\nHome: 2176225223\nCell: 2176225223\nWork:",
        "GARRETT CAMPBELL\nLast 4 SSN:\nStatus: Lost\nHome: 2176213650\nCell: 2176213650\nWork:",
        "ERIN PARIS\nLast 4 SSN:\nStatus: Lost\nHome: 2176225223\nCell: 2176225223\nWork:",
    ]
    return driver


@pytest.fixture
def fake_driver_prequal_row_and_one_inventory_match() -> FakeBrowserDriver:
    """Confirmed live (2026-12-09), reproduced for query "22196"
    (invoice S221258665): 1 real Inventory row + 1 PreQual row. Before
    the PreQual-row fix, the PreQual row had neither the Deal nor
    Customer marker and fell into Inventory by default, raising a
    false "ambiguous match: 2 Inventory rows" — this fixture proves
    the real, single Inventory match now succeeds instead."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "2024 CHEVROLET SILVERADO 2500 HD CREW CAB LT PICKUP 4D 6 1...\nLast 6 VIN: 339667\n"
        "Status: In Inventory\nExt. Color: WHITE\nStock #: 22196W\nMileage: 82162",
        "PreQ #: 131768059\n2024 CHEVROLET SILVERA...\nDANIEL CARRASCO\n538 W STATE ST, RAWLINS, WY, 82301\n"
        "Last 6 VIN: 339667",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_only_prequal_rows() -> FakeBrowserDriver:
    """Only a PreQual row — no real Inventory, Deal, or Customer match,
    so this must report "not found", not "ambiguous"."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "PreQ #: 131768059\n2024 CHEVROLET SILVERA...\nDANIEL CARRASCO\n538 W STATE ST, RAWLINS, WY, 82301\n"
        "Last 6 VIN: 339667",
    ]
    return driver


@pytest.fixture
def fake_driver_stock_search_also_matches_unrelated_vin_substring() -> FakeBrowserDriver:
    """Confirmed live (2026-12-19), reproduced for invoice 591: a stock-
    number search ("22494") against real DealerCenter data returned the
    genuine match PLUS an entirely unrelated vehicle (Stock #: 20449AS)
    whose own VIN tail ("224946") merely STARTS WITH the same digits —
    DealerCenter's own search is a broad substring match across fields,
    not an exact one. The code must count only the row whose OWN Stock #
    or VIN tail actually equals the query, not every row DealerCenter's
    search happened to surface."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "2022 FORD BRONCO BADLANDS SPORT UTILITY 4D\n$32,336.00\nLast 6 VIN: B70116\n"
        "Ext. Color: WHITE\nMileage: 51983\nStatus: In Inventory\nStock #: 22494",
        "2005 DODGE DAKOTA QUAD CAB ST PICKUP 4D 5 1/2 FT\n$9,495.00\nLast 6 VIN: 224946\n"
        "Ext. Color: SILVER\nMileage: 92071\nStatus: Sold\nStock #: 20449AS",
        "Deal #: 15279\n2005 DODGE DAKOTA QUAD CAB\nLast 6 VIN: 224946\nBRETT LEWIS\n"
        "1570 29TH AVE APT 3\nStatus: Sold - Funded\nDeal Date: 7/13/2026",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


@pytest.fixture
def fake_driver_vin_collision_two_real_vehicles() -> FakeBrowserDriver:
    """Confirmed live (2026-12-19), reproduced for invoice 616: TWO
    genuinely different physical vehicles (different price, mileage,
    Stock #) can share the exact same last-6 VIN digits by real-world
    coincidence — not a classification bug, a real collision. Used by
    two tests: with a stock_number hint available it must resolve via
    the invoice's own stock number; without one, it must stay a real
    ambiguous failure."""
    driver = FakeBrowserDriver()
    driver.find_all_text_results[SEARCH_RESULT_ROW_SELECTOR] = [
        "2022 FORD F250 SUPER DUTY CREW CAB LARIAT PICKUP 4D 6 3/4 FT\n$43,600.00\n"
        "Last 6 VIN: F80907\nExt. Color: GRAY\nMileage: 134096\nStatus: In Inventory\nStock #: 22553",
        "2022 FORD F250 SUPER DUTY CREW CAB LARIAT PICKUP 4D 6 3/4 FT\n$47,900.00\n"
        "Last 6 VIN: F80907\nExt. Color: GRAY\nMileage: 114037\nStatus: Sold\nStock #: 20023",
    ]
    driver.on_wait_visible = lambda sel, t: True
    return driver


def _install_working_date_field(driver: FakeBrowserDriver) -> callable:
    """Wires a CORRECTLY functioning simulated date mask for
    NEW_ROW_DATE_SELECTOR onto driver — shared by CostAddTool fixtures
    that aren't specifically testing the mask bug. Honors direct
    type_text() for two-digit days and the decoy-day +
    Home/ArrowRight/ArrowDown decrement sequence
    _type_date_avoiding_mask_bug uses for single-digit days, so these
    fixtures behave correctly regardless of which path CostAddTool
    takes. Returns a values(selector) lookup the caller's own
    on_find_all_values should consult first, falling back to its own
    lookup when it returns None (not this selector). Tests about the
    mask corrupting input override on_type_text/on_press/
    on_find_all_values themselves (see fake_driver_cost_add_date_mask_bug)."""
    state = {"month": None, "day": None, "year": None, "segment": None}

    def on_type_text(selector: str, text: str) -> None:
        if selector != NEW_ROW_DATE_SELECTOR or len(text) != 8:
            return
        state["month"], state["day"], state["year"] = int(text[0:2]), int(text[2:4]), int(text[4:8])
        state["segment"] = None

    def on_press(selector: str, key: str) -> None:
        if selector != NEW_ROW_DATE_SELECTOR:
            return
        if key == "Home":
            state["segment"] = "month"
        elif key == "ArrowRight" and state["segment"] == "month":
            state["segment"] = "day"
        elif key == "ArrowDown" and state["segment"] == "day" and state["day"] is not None:
            state["day"] -= 1

    def values(selector: str) -> list[str] | None:
        if selector != NEW_ROW_DATE_SELECTOR:
            return None
        if state["month"] is None:
            return []
        return [f"{state['month']:02d}/{state['day']:02d}/{state['year']:04d}"]

    driver.on_type_text = on_type_text
    driver.on_press = on_press
    return values


def _vendor_dialog_driver(results_by_query) -> FakeBrowserDriver:
    """Models the real dialog end to end:
    - The FIRST read (before typing anything) sees the unfiltered
      ~98-vendor baseline; every read after that is query-dependent —
      same shape as the real async-filter race
      _read_vendor_results_with_retry exists to survive, without
      wasting real retry/sleep time in the test.
    - Clicking a result row (selector containing "mb-2", the result
      row's own class) "closes" the dialog — wait_visible on the search
      input then correctly reports False, letting tests exercise the
      close-verification check instead of always seeing True.

    results_by_query: a static list[str] (same regardless of query) or
    a callable(query: str) -> list[str] for query-dependent scenarios
    (e.g. testing the full-name-fails/first-word-fallback path).

    Also models Add New: CostAddTool now ALWAYS clicks it before
    filling (confirmed live 2026-11-18 that a default blank row can't
    be trusted to exist), so every test driver needs ROW_SELECTOR's
    count to increase by one on the first click of MODAL_OPEN_SELECTOR
    (the "Add New" button) or _click_add_new_and_verify raises."""
    driver = FakeBrowserDriver()
    state = {"calls": 0, "selected": False, "rows": 5}

    def resolve(query: str) -> list[str]:
        return results_by_query(query) if callable(results_by_query) else results_by_query

    def on_find_all_text(selector: str) -> list[str]:
        if selector == ROW_SELECTOR:
            return ["row"] * state["rows"]
        if selector != VENDOR_RESULT_ROW_SELECTOR:
            return []
        state["calls"] += 1
        if state["calls"] == 1:
            return [f"UNFILTERED VENDOR {i}" for i in range(98)]
        return resolve(driver.typed.get(VENDOR_SEARCH_INPUT_SELECTOR, ""))

    def on_click(selector: str) -> None:
        if selector == COST_ADD_MODAL_OPEN_SELECTOR:
            state["rows"] += 1
        if "mb-2" in selector:
            state["selected"] = True

    def on_wait_visible(selector: str, _timeout_ms: int) -> bool:
        if selector == VENDOR_SEARCH_INPUT_SELECTOR:
            return not state["selected"]
        return True

    date_values = _install_working_date_field(driver)

    def on_find_all_values(selector: str) -> list[str]:
        default = date_values(selector)
        return default if default is not None else driver.find_all_values_results.get(selector, [])

    driver.on_find_all_text = on_find_all_text
    driver.on_click = on_click
    driver.on_wait_visible = on_wait_visible
    driver.on_find_all_values = on_find_all_values
    return driver


@pytest.fixture
def fake_driver_cost_add_vendor_found() -> FakeBrowserDriver:
    driver = _vendor_dialog_driver(["JENSEN TIRE & AUTO"])
    driver.find_all_values_results[EXISTING_MEMO_SELECTOR] = ["00294", "", ""]  # no duplicate
    return driver


@pytest.fixture
def fake_driver_cost_add_duplicate_memo() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: True
    # Space in the existing memo on purpose — the check must ignore spaces.
    driver.find_all_values_results[EXISTING_MEMO_SELECTOR] = ["276 289", ""]
    # Not used by the EXISTS-short-circuit tests (they return before Add
    # New), but needed by the skip_duplicate_check tests that reuse this
    # fixture and DO reach Add New.
    state = {"rows": 5}

    def on_click(selector: str) -> None:
        if selector == COST_ADD_MODAL_OPEN_SELECTOR:
            state["rows"] += 1

    def on_find_all_text(selector: str) -> list[str]:
        return ["row"] * state["rows"] if selector == ROW_SELECTOR else []

    date_values = _install_working_date_field(driver)

    def on_find_all_values(selector: str) -> list[str]:
        default = date_values(selector)
        return default if default is not None else driver.find_all_values_results.get(selector, [])

    driver.on_click = on_click
    driver.on_find_all_text = on_find_all_text
    driver.on_find_all_values = on_find_all_values
    return driver


@pytest.fixture
def fake_driver_cost_add_no_vendor_match() -> FakeBrowserDriver:
    return _vendor_dialog_driver([])


@pytest.fixture
def fake_driver_cost_add_ambiguous_vendor() -> FakeBrowserDriver:
    # Neither candidate is an exact match for "Jensen" — must report "no
    # exact match", not silently guess one.
    return _vendor_dialog_driver(["Jensen Tire", "Jensen Auto Body"])


@pytest.fixture
def fake_driver_cost_add_vendor_fallback_to_first_word() -> FakeBrowserDriver:
    """Confirmed live (2026-11-18): the dialog does prefix matching, not
    full-string — a multi-word vendor_name searched in full can return
    zero hits even though the vendor exists under a shorter name match.
    Here the full-name query finds nothing; the first-word fallback
    query returns candidates including the exact full-name match."""

    def results_by_query(query: str) -> list[str]:
        if query == "Jensen Automotive Group":
            return []
        return ["Jensen Automotive Group", "Jensen Tire & Auto"]

    return _vendor_dialog_driver(results_by_query)


@pytest.fixture
def fake_driver_cost_add_vendor_recorded_under_a_shorter_name() -> FakeBrowserDriver:
    """Confirmed live (2026-12-19), invoice 0397-111332: DealerCenter's
    own vendor record can be SHORTER than the invoice's vendor_name
    (here, "O'REILLY" vs the invoice's "O'REILLY AUTO PARTS") — not
    just a different full-name match found via prefix search (that's
    fake_driver_cost_add_vendor_fallback_to_first_word). The full-name
    query finds nothing; the first-word fallback query returns exactly
    one candidate that is an exact match for the fallback word itself,
    but can never equal the original multi-word vendor_name."""

    def results_by_query(query: str) -> list[str]:
        if query == "O'REILLY AUTO PARTS":
            return []
        return ["O'REILLY"]

    return _vendor_dialog_driver(results_by_query)


def _date_mask_bug_driver() -> FakeBrowserDriver:
    """Models the REAL masked Date Added input's confirmed bug
    (isolated live, 2026-12-19, invoice 0397-111332): typing a date
    whose DAY starts with a literal '0' keystroke (any day 01-09) via
    type_text() corrupts the whole field to placeholders, regardless of
    month/year/retry count. Segment-based keyboard navigation
    (Home/ArrowRight to reach the day segment, then ArrowDown to
    decrement it) works correctly and never sends a literal '0'
    keystroke — confirmed live across 5 cases including the exact
    invoice date. This fake models that full mechanism, not just a
    canned pass/fail sequence, so the test exercises the real
    workaround logic."""
    driver = _vendor_dialog_driver(["JENSEN TIRE & AUTO"])
    driver.find_all_values_results[EXISTING_MEMO_SELECTOR] = ["00294", "", ""]
    state = {"month": None, "day": None, "year": None, "segment": None, "corrupted": False}

    def on_type_text(selector: str, text: str) -> None:
        if selector != NEW_ROW_DATE_SELECTOR:
            return
        month, day, year = int(text[0:2]), int(text[2:4]), int(text[4:8])
        if day < 10:
            state["corrupted"] = True
            state["month"] = state["day"] = state["year"] = None
        else:
            state["corrupted"] = False
            state["month"], state["day"], state["year"] = month, day, year
        state["segment"] = None

    def on_press(selector: str, key: str) -> None:
        if selector != NEW_ROW_DATE_SELECTOR or state["corrupted"]:
            return
        if key == "Home":
            state["segment"] = "month"
        elif key == "ArrowRight" and state["segment"] == "month":
            state["segment"] = "day"
        elif key == "ArrowDown" and state["segment"] == "day" and state["day"] is not None:
            state["day"] -= 1

    def on_find_all_values(selector: str) -> list[str]:
        if selector != NEW_ROW_DATE_SELECTOR:
            return driver.find_all_values_results.get(selector, [])
        if state["corrupted"] or state["month"] is None:
            return ["mm/dd/yyyy"]
        return [f"{state['month']:02d}/{state['day']:02d}/{state['year']:04d}"]

    driver.on_type_text = on_type_text
    driver.on_press = on_press
    driver.on_find_all_values = on_find_all_values
    return driver


@pytest.fixture
def fake_driver_cost_add_date_mask_bug() -> FakeBrowserDriver:
    return _date_mask_bug_driver()


@pytest.fixture
def fake_driver_cost_add_modal_never_opens() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: False
    return driver


@pytest.fixture
def fake_driver_no_matching_files() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    # Everything "appears" except the duplicate-filename error dialog
    # and the Save Confirmation dialog — a bare lambda-True-for-everything
    # would wrongly trigger those branches too and turn every "normal
    # success" test into EXISTS or an unwanted dialog-dismiss click.
    driver.on_wait_visible = lambda sel, t: sel not in (
        DUPLICATE_FILENAME_ERROR_SELECTOR,
        SAVE_CONFIRMATION_YES_SELECTOR,
    )
    # The new upload "appears" only after upload_via_button has actually
    # been called — models the real grid, where the row doesn't exist
    # until the upload happens, so wait_for_file_across_pages' first
    # poll (not a 20s real timeout) is what finds it in the success tests.
    def on_find_all_text(selector: str) -> list[str]:
        if selector != EXISTING_FILE_NAME_SELECTOR:
            return []
        if driver.uploaded_files:
            return ["Monson 00294", "invoice"]
        return ["Monson 00294"]

    driver.on_find_all_text = on_find_all_text
    return driver


@pytest.fixture
def fake_driver_duplicate_file() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: sel != DUPLICATE_FILENAME_ERROR_SELECTOR
    driver.find_all_text_results[EXISTING_FILE_NAME_SELECTOR] = ["Omaha Glass 276289"]
    return driver


@pytest.fixture
def fake_driver_duplicate_filename_rejected_by_server() -> FakeBrowserDriver:
    """No invoice-number match in the grid beforehand, but DealerCenter's
    own server rejects the upload itself as a literal-filename
    collision — a different duplicate signal than our invoice-number
    check, confirmed live (2026-11-17). This is what previously produced
    a false SUCCESS: a broad text= check matched the filename quoted
    inside this very error dialog."""
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: sel in (
        EXISTING_FILE_NAME_SELECTOR,
        DUPLICATE_FILENAME_ERROR_SELECTOR,
    )
    driver.find_all_text_results[EXISTING_FILE_NAME_SELECTOR] = ["Monson 00294"]
    return driver


@pytest.fixture
def fake_driver_files_tab_never_loads() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: False
    return driver


@pytest.fixture
def fake_driver_duplicate_on_page_two() -> FakeBrowserDriver:
    """Reproduces exactly the live bug: page 1 has no match at all;
    the duplicate-named file only exists on page 2. A single-page read
    would wrongly report 'not a duplicate' and re-upload — this is what
    actually happened 3 times before pagination-walking was added."""
    driver = FakeBrowserDriver()
    pages = [["Monson 00294", "O'Reilly 103355"], ["Jensen 110011300", "O'Reilly 104253"]]
    state = {"page": 0}

    def on_find_all_text(selector: str) -> list[str]:
        if selector == EXISTING_FILE_NAME_SELECTOR:
            return pages[state["page"]]
        return []

    def on_click(selector: str) -> None:
        if selector == NEXT_PAGE_BUTTON_SELECTOR and state["page"] < len(pages) - 1:
            state["page"] += 1

    def on_wait_visible(selector: str, _timeout_ms: int) -> bool:
        if selector == EXISTING_FILE_NAME_SELECTOR:
            return True
        if selector == NEXT_PAGE_BUTTON_SELECTOR:
            return state["page"] < len(pages) - 1  # no next-page control on the last page
        return False

    driver.on_find_all_text = on_find_all_text
    driver.on_click = on_click
    driver.on_wait_visible = on_wait_visible
    return driver


@pytest.fixture
def fake_driver_upload_never_appears(monkeypatch) -> FakeBrowserDriver:
    """Files tab loads fine (so the duplicate check can run), but the
    post-upload wait for the new filename never finds it — models a
    silent upload failure (wrong trigger element, network hiccup, etc.).
    Shrinks the real poll timeout so this expected-failure path doesn't
    burn 20 real seconds in the test suite."""
    import dealercenter_agent.tools.file_upload_tool as file_upload_tool_module

    monkeypatch.setattr(file_upload_tool_module, "UPLOAD_CONFIRM_TIMEOUT_MS", 50)
    monkeypatch.setattr(file_upload_tool_module, "UPLOAD_CONFIRM_POLL_MS", 10)

    driver = FakeBrowserDriver()

    def on_wait_visible(selector: str, _timeout_ms: int) -> bool:
        return selector == EXISTING_FILE_NAME_SELECTOR

    driver.on_wait_visible = on_wait_visible
    driver.find_all_text_results[EXISTING_FILE_NAME_SELECTOR] = ["Monson 00294"]
    return driver
