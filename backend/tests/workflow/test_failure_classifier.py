from dealercenter_agent.workflow.failure_classifier import classify_failure


def test_classifies_the_file_upload_overlay_block():
    reason = (
        "Files tab click blocked by a lingering overlay after 3 attempts: "
        "Locator.click: Timeout 30000ms exceeded."
    )
    assert classify_failure("FileUploadTool", reason) == "upload.overlay_blocked"


def test_classifies_the_file_upload_never_appeared_in_grid():
    reason = "uploaded but 'invoice-abc123' never appeared in the Files grid (checked all pages)"
    assert classify_failure("FileUploadTool", reason) == "upload.not_in_grid"


def test_classifies_search_ambiguous_match():
    reason = "ambiguous match: 2 Inventory rows for query '22494'"
    assert classify_failure("SearchInvoiceTool", reason) == "search.ambiguous_match"


def test_classifies_search_not_found():
    assert classify_failure("SearchInvoiceTool", "not found in inventory or deal") == "search.not_found"


def test_buckets_retry_attempts_of_the_same_tool_together():
    assert classify_failure("CostAddTool (attempt 1)", "boom") == "CostAddTool.other"
    assert classify_failure("CostAddTool (attempt 2)", "boom") == "CostAddTool.other"


def test_falls_back_to_tool_dot_other_for_an_unrecognized_reason():
    assert classify_failure("LoginTool", "some brand new failure never seen before") == "LoginTool.other"


def test_never_matches_the_wrong_tools_reason_pattern():
    # "ambiguous match" is SearchInvoiceTool's own pattern — must not
    # also match when a different tool happens to produce similar text.
    assert classify_failure("CostAddTool", "ambiguous match: whatever") == "CostAddTool.other"


def test_returns_unknown_when_no_tool_name_is_available():
    assert classify_failure(None, "some reason") == "unknown"
    assert classify_failure("", "some reason") == "unknown"
