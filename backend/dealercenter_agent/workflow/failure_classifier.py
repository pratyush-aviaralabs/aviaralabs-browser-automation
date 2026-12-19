"""Normalizes a failing step's (tool_name, reason) into a stable
category key, so "the same type of failure" can be filtered on across
invoices/workflow runs without reading each one's raw free-text reason.
Confirmed required (2026-12-19): the first version of this grouping was
done by hand, reading 138 ToolRun.output_json rows one at a time, to
see that 79 of them were really the SAME root cause (FileUploadTool's
overlay-blocked click) — this makes that grouping a first-class,
queryable field instead of a one-off exercise."""

import re

_ATTEMPT_SUFFIX_RE = re.compile(r"\s*\(attempt \d+\)$")

# Ordered: checked top to bottom, first match wins. (tool_name, reason
# substring, category) — every category pinned to a reason actually
# confirmed live this session; add a new row here, not a guess, once a
# new failure shape is confirmed.
_PATTERNS = (
    ("FileUploadTool", "lingering overlay", "upload.overlay_blocked"),
    ("FileUploadTool", "never appeared in the Files grid", "upload.not_in_grid"),
    ("SearchInvoiceTool", "ambiguous match", "search.ambiguous_match"),
    ("SearchInvoiceTool", "not found in inventory or deal", "search.not_found"),
)


def _base_tool_name(tool_name: str) -> str:
    """"CostAddTool (attempt 2)" and "CostAddTool (attempt 1)" are the
    same tool failing on a retry — bucket them together, not as
    separate categories per attempt number."""
    return _ATTEMPT_SUFFIX_RE.sub("", tool_name)


def classify_failure(tool_name: str | None, reason: str | None) -> str:
    """Never raises, never returns None — every failure gets SOME
    category, even one never seen before, so the facet dropdown always
    has something sensible to show rather than silently dropping rows
    with no category at all."""
    if not tool_name:
        return "unknown"
    base = _base_tool_name(tool_name)
    if reason:
        for tool, substr, category in _PATTERNS:
            if base == tool and substr in reason:
                return category
    return f"{base}.other"
