from __future__ import annotations

from collections.abc import Iterable
from typing import Any

VALID_ACTIONS = {
    "login",
    "login_if_needed",
    "navigate",
    "navigate_to_href",
    "click",
    "click_if_present",
    "fill",
    "press",
    "ensure_page_ready",
    "set_date",
    "set_range_calendar_day",
    "wait_for",
    "wait_ms",
    "extract_text",
    "extract_summary",
    "stop_if_summary_zero",
    "select_checkboxes",
    "download",
    "save_current_document",
    "download_history_file",
    "download_qianniu_export_report",
    "download_bill_summary_detail_files",
    "parse_table",
    "paginate_capture_json",
    "assert",
}


def validate_step_actions(steps: Iterable[dict[str, Any]]) -> None:
    for step in steps:
        action = str(step.get("action") or "")
        if action not in VALID_ACTIONS:
            raise ValueError(f"unsupported action: {action}")
