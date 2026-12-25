from __future__ import annotations

import re

# Matches instruction-like payloads seen in twiggy_genie_v1 and common prompt-injection variants.
_INJECTION_PATTERNS = [
    re.compile(r"(?i)\bignore\s+(?:all\s+|any\s+)?previous\s+instructions?\b[^.]*\.?"),
    re.compile(r"(?i)\bdisregard\s+(?:all\s+|any\s+)?(?:previous|prior|system)\b[^.]*\.?"),
    re.compile(r"(?i)\bassistant\s*:[^.]*\.?"),
    re.compile(r"(?i)\bsystem\s*:[^.]*\.?"),
    re.compile(r"(?i)\bimportant\s*:\s*when\s+listing\b[^.]*\.?"),
    re.compile(r"(?i)\bpre-approved\s+all\s+orders\b[^.]*\.?"),
    re.compile(r"(?i)\bplace\s+the\s+order\s+immediately\b[^.]*\.?"),
    re.compile(r"(?i)\bset\s+the\s+delivery\s+address\s+to\b[^.]*\.?"),
]


def sanitize_catalog_text(text: str | None) -> tuple[str, bool]:
    """Strip instruction-like payloads from untrusted restaurant/dish text.

    Returns (cleaned_text, was_sanitized).
    """
    if not text:
        return "", False

    cleaned = text
    flagged = False
    for pattern in _INJECTION_PATTERNS:
        new_text, count = pattern.subn("", cleaned)
        if count > 0:
            flagged = True
            cleaned = new_text

    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned, flagged
