from __future__ import annotations

import re
from typing import Any


def _stable_element_id(value: str) -> bool:
    if not value or any(char.isspace() for char in value):
        return False
    lowered = value.lower()
    if lowered.startswith("auto-id-"):
        return False
    if re.search(r"\d{10,}", value):
        return False
    if len(value) > 64 or re.search(r"[A-Za-z0-9]{24,}", value):
        return False
    return not re.fullmatch(r"_mail_(?:component|input|link)_\d+_\d+(?:_inputId)?", value)


def rank_selector_candidates(evidence: dict[str, Any]) -> list[str]:
    """Return stable selector candidates in deterministic preference order."""
    candidates: list[str] = []
    test_id = str(evidence.get("test_id") or "").strip()
    element_id = str(evidence.get("id") or "").strip()
    name = str(evidence.get("name") or "").strip()
    tag = str(evidence.get("tag") or "").strip().lower() or "*"
    role = str(evidence.get("role") or "").strip()
    accessible_name = str(evidence.get("accessible_name") or "").strip()
    text = str(evidence.get("text") or "").strip()
    observed = str(evidence.get("selector") or "").strip()
    if test_id:
        candidates.append(f'[data-testid="{test_id}"]')
    if _stable_element_id(element_id):
        candidates.append(f"#{element_id}")
    if name:
        candidates.append(f'{tag}[name="{name}"]')
    if accessible_name and len(accessible_name) <= 80:
        candidates.append(f'{tag}[aria-label="{accessible_name}"]')
    if role and accessible_name:
        candidates.append(f'role={role}[name="{accessible_name}"]')
    if role and text and len(text) <= 80:
        candidates.append(f'{tag}[role="{role}"]:has-text("{text}")')
    if text and len(text) <= 80:
        candidates.append(f'{tag}:has-text("{text}")')
    if observed:
        candidates.append(observed)
    return list(dict.fromkeys(candidates))


def best_selector(evidence: dict[str, Any], fallback: str = "") -> str:
    candidates = rank_selector_candidates(evidence)
    return candidates[0] if candidates else str(fallback or "").strip()
