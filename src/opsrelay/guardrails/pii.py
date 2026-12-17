"""Deterministic PII and secret detection/redaction prior to any LLM inference."""

from __future__ import annotations

import re

from opsrelay.schemas import PIIMatch, PIIRedactionResult

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\w)"
)
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_API_KEY_RE = re.compile(
    r"(?:"
    r"\bsk-[A-Za-z0-9_-]{12,}\b"
    r"|\bAIza[0-9A-Za-z_-]{16,}\b"
    r"|\bghp_[A-Za-z0-9]{16,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bBearer\s+[A-Za-z0-9._-]{16,}"
    r"|(?:api[_-]?key|secret[_-]?key|access[_-]?token)\s*[:=]\s*['\"]?[A-Za-z0-9._-]{8,}['\"]?"
    r")",
    re.IGNORECASE,
)


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_pii(text: str) -> PIIRedactionResult:
    """Detect and mask PII/secrets in text without retaining raw sensitive values."""
    if not text:
        return PIIRedactionResult(redacted_text="")

    spans: list[tuple[int, int, str, str]] = []

    for m in _API_KEY_RE.finditer(text):
        spans.append((m.start(), m.end(), "API_KEY", "[REDACTED_KEY]"))

    for m in _SSN_RE.finditer(text):
        spans.append((m.start(), m.end(), "SSN", "[REDACTED_SSN]"))

    for m in _EMAIL_RE.finditer(text):
        spans.append((m.start(), m.end(), "EMAIL", "[REDACTED_EMAIL]"))

    for m in _CARD_RE.finditer(text):
        digits = re.sub(r"[ -]", "", m.group(0))
        if _luhn_valid(digits):
            spans.append((m.start(), m.end(), "CREDIT_CARD", "[REDACTED_CARD]"))

    for m in _PHONE_RE.finditer(text):
        spans.append((m.start(), m.end(), "PHONE", "[REDACTED_PHONE]"))

    # Resolve overlapping spans deterministically (earliest start, longest match)
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    filtered: list[tuple[int, int, str, str]] = []
    last_end = -1
    for s, e, ptype, token in spans:
        if s >= last_end:
            filtered.append((s, e, ptype, token))
            last_end = e

    out_parts: list[str] = []
    cursor = 0
    matches: list[PIIMatch] = []
    counts: dict[str, int] = {}
    for s, e, ptype, token in filtered:
        out_parts.append(text[cursor:s])
        out_parts.append(token)
        cursor = e
        matches.append(PIIMatch(pii_type=ptype, masked_token=token, start=s, end=e))
        counts[ptype] = counts.get(ptype, 0) + 1
    out_parts.append(text[cursor:])

    return PIIRedactionResult(
        redacted_text="".join(out_parts),
        matches=matches,
        counts_by_type=counts,
        has_pii=len(matches) > 0,
    )
