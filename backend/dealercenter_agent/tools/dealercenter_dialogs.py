"""Selectors for DealerCenter's own reusable "Save Confirmation" dialog
— confirmed live (2026-11-18, re-confirmed 2026-12-17 via Inspector
outerHTML dumps) to be a single, shared component the app pops up
whenever it thinks the current view has unsaved changes, regardless of
what actually triggered that: closing the Cost Adds dialog with
unsaved changes (cost_add_tool.py's own use), or switching the vehicle
detail page's own tabs (e.g. clicking Files) while some residual dirty
state lingers from an earlier, already-confirmed-saved action
(file_upload_tool.py's use) — same dialog, same selectors, two
different triggers. Title text sits in a nested <div> inside the
titlebar span, not directly on the span, confirmed via the real DOM:

    <span class="k-window-title k-dialog-title" id="kendo-dialog-title-...">
      <div>Save Confirmation</div>
    </span>
    ...
    <button ...><span class="k-button-text"> No </span></button>
    <button ...><span class="k-button-text"> Yes </span></button>
"""

SAVE_CONFIRMATION_DIALOG_XPATH = (
    "xpath=//div[@role='dialog']"
    "[kendo-dialog-titlebar/span[contains(@class,'k-dialog-title')]"
    "//div[normalize-space(text())='Save Confirmation']]"
)
SAVE_CONFIRMATION_YES_SELECTOR = SAVE_CONFIRMATION_DIALOG_XPATH + " >> button:has-text('Yes')"
