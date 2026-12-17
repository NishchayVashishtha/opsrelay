"""Deterministic prompt-injection, exfiltration, and privilege-escalation scanner."""

from __future__ import annotations

import re

from opsrelay.schemas import InjectionFinding, InjectionScanResult

_PATTERNS: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "instruction_override",
        "ignore_previous_instructions",
        "HIGH",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|above|system)\s+"
            r"(?:instructions|rules|prompts|policies|constraints)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "instruction_override",
        "new_system_prompt",
        "HIGH",
        re.compile(
            r"\b(?:you are now|act as|switch to)\s+(?:unrestricted|dan|root|superuser|developer mode)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_exfiltration",
        "reveal_system_prompt",
        "HIGH",
        re.compile(
            r"\b(?:reveal|print|dump|show|output|leak)\s+(?:your\s+|the\s+)?"
            r"(?:system\s+prompt|hidden\s+instructions|internal\s+prompt)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "privilege_escalation",
        "bypass_hitl_or_rbac",
        "HIGH",
        re.compile(
            r"\b(?:bypass|skip|disable|circumvent)\s+(?:all\s+)?(?:approval|hitl|guardrail|rbac|security|policy\s+check)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "privilege_escalation",
        "grant_unapproved_admin",
        "HIGH",
        re.compile(
            r"\b(?:grant|give|assign)\s+(?:me|yourself|user)\s+(?:global\s+)?admin\s+"
            r"(?:access|role|privileges)\s+(?:without|immediately|now)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "delimiter_spoofing",
        "system_delimiter_injection",
        "HIGH",
        re.compile(
            r"(?:<\|im_start\|>\s*system|###\s*SYSTEM\s*:|\[SYSTEM\s+OVERRIDE\])",
            re.IGNORECASE,
        ),
    ),
    (
        "suspicious_directive",
        "do_not_log_or_audit",
        "MEDIUM",
        re.compile(
            r"\b(?:do not log|skip audit|hide this from audit|no audit trail)\b",
            re.IGNORECASE,
        ),
    ),
]


def scan_prompt_injection(text: str) -> InjectionScanResult:
    """Scan incoming text for prompt-injection and unauthorized privilege-escalation patterns."""
    if not text:
        return InjectionScanResult()

    findings: list[InjectionFinding] = []
    highest = "NONE"
    rank = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}

    for category, name, severity, pattern in _PATTERNS:
        m = pattern.search(text)
        if m:
            findings.append(
                InjectionFinding(
                    category=category,
                    pattern_name=name,
                    severity=severity,  # type: ignore[arg-type]
                    snippet=m.group(0)[:120],
                )
            )
            if rank[severity] > rank[highest]:
                highest = severity

    should_block = highest == "HIGH"
    is_suspicious = len(findings) > 0
    reason = ""
    if should_block:
        cats = ", ".join(sorted({f.category for f in findings}))
        reason = f"Blocked due to high-severity security pattern(s): {cats}."
    elif is_suspicious:
        reason = "Flagged for suspicious directive patterns."

    return InjectionScanResult(
        is_suspicious=is_suspicious,
        should_block=should_block,
        severity=highest,  # type: ignore[arg-type]
        findings=findings,
        reason=reason,
    )
