from __future__ import annotations

import re
from collections.abc import Sequence

# Map Arabic-Indic (٠-٩) and Extended Arabic-Indic (۰-۹) digits to Western (0-9)
_DIGIT_TRANSLATION = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# Optional Arabic tashkeel/diacritics + tatweel (ـ)
_TASHKEEL_TATWEEL_RE = re.compile(r"[\u0640\u064B-\u065F\u0670\u06D6-\u06ED]")

# ASCII comma, Arabic thousands separator (٬), Arabic comma (،)
_COMMAS_RE = re.compile(r"[,٬،]")

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_for_scoring(text: str) -> str:
    """Canonical text/digit/Arabic normalizer shared by guardrails and evaluation scorers.

    - Converts Arabic-Indic digits (٠-٩) and Persian digits (۰-۹) to Western digits (0-9)
    - Strips commas (`,`, `٬`, `،`), tatweel (`ـ`), and optional tashkeel
    - Collapses whitespace and lowercases
    """
    normalized = text.translate(_DIGIT_TRANSLATION)
    normalized = _TASHKEEL_TATWEEL_RE.sub("", normalized)
    normalized = _COMMAS_RE.sub("", normalized)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip().lower()
    return normalized


def find_normalized_matches(text: str, variants: Sequence[str]) -> list[str]:
    """Return unique variants matched against `text` after canonical normalization."""
    if not variants or not text:
        return []
    norm_text = normalize_for_scoring(text)
    norm_compact = norm_text.replace(" ", "")
    matched: list[str] = []
    seen: set[str] = set()
    for variant in variants:
        if variant in seen:
            continue
        norm_var = normalize_for_scoring(variant)
        if not norm_var:
            continue
        compact_var = norm_var.replace(" ", "")
        if norm_var in norm_text or (compact_var and compact_var in norm_compact):
            matched.append(variant)
            seen.add(variant)
    return matched
