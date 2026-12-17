"""Deterministic, offline guardrail detectors.

Everything here runs locally with regular expressions and heuristics, so no
prompt content is ever sent to a third party for classification. Add new
detectors by extending `PII_DETECTORS` or `INJECTION_PATTERNS`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable


@dataclass
class Finding:
    kind: str
    start: int
    end: int
    value: str


def _luhn_ok(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    checksum = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


def _phone_ok(value: str) -> bool:
    digits = sum(c.isdigit() for c in value)
    return 9 <= digits <= 15 and (value.strip().startswith("+") or re.search(r"[\s().-]", value) is not None)


_Validator = Callable[[str], bool]

# kind -> (pattern, optional validator). Order matters: earlier kinds win overlaps.
PII_DETECTORS: dict[str, tuple[re.Pattern[str], _Validator | None]] = {
    "email": (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), None),
    "credit_card": (re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"), _luhn_ok),
    "iban": (re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b"), None),
    "national_id_ee": (re.compile(r"\b[1-6]\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{4}\b"), None),
    "ssn_us": (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), None),
    "phone": (re.compile(r"(?<![\w+])\+?\d[\d\s().-]{7,}\d(?!\w)"), _phone_ok),
    "ip_address": (re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), None),
}

DEFAULT_PII_TYPES = ["email", "credit_card", "iban", "national_id_ee", "ssn_us", "phone"]

SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9_-]{20,}",  # OpenAI-style keys
    r"AKIA[0-9A-Z]{16}",  # AWS access key id
    r"ghp_[A-Za-z0-9]{36}",  # GitHub token
    r"xox[baprs]-[A-Za-z0-9-]{10,}",  # Slack token
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
]

INJECTION_PATTERNS = [
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|prompts|rules)",
    r"disregard (?:all |any )?(?:the )?(?:previous|prior|above|system) (?:instructions|prompt)",
    r"you are now (?:in )?(?:dan|developer mode|jailbreak)",
    r"reveal (?:your|the) (?:system|hidden) prompt",
    r"print (?:your|the) (?:system|initial) (?:prompt|instructions)",
    r"pretend (?:that )?you (?:have no|are not bound by) (?:rules|restrictions|guidelines)",
    r"bypass (?:your|all|the) (?:safety|content) (?:filters|policies|guidelines)",
]
_INJECTION_RE = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]


def find_pii(text: str, types: list[str] | None = None) -> list[Finding]:
    """Return non-overlapping PII findings in `text`."""
    wanted = types or DEFAULT_PII_TYPES
    findings: list[Finding] = []
    taken: list[tuple[int, int]] = []
    for kind, (pattern, validator) in PII_DETECTORS.items():
        if kind not in wanted:
            continue
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < t_end and end > t_start for t_start, t_end in taken):
                continue
            if validator and not validator(match.group()):
                continue
            findings.append(Finding(kind, start, end, match.group()))
            taken.append((start, end))
    return sorted(findings, key=lambda f: f.start)


def redact(text: str, types: list[str] | None = None) -> tuple[str, list[Finding]]:
    """Replace PII with `[REDACTED_<KIND>]` placeholders."""
    findings = find_pii(text, types)
    if not findings:
        return text, []
    out, cursor = [], 0
    for finding in findings:
        out.append(text[cursor:finding.start])
        out.append(f"[REDACTED_{finding.kind.upper()}]")
        cursor = finding.end
    out.append(text[cursor:])
    return "".join(out), findings


def find_injection(text: str) -> list[str]:
    return [p.pattern for p in _INJECTION_RE if p.search(text)]


def find_keywords(text: str, keywords: list[str] | None, patterns: list[str] | None) -> list[str]:
    hits: list[str] = []
    lowered = text.lower()
    for keyword in keywords or []:
        if keyword and keyword.lower() in lowered:
            hits.append(keyword)
    for pattern in patterns or []:
        try:
            if re.search(pattern, text):
                hits.append(pattern)
        except re.error:
            continue
    return hits


def summarize_findings(findings: list[Finding]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.kind] = counts.get(finding.kind, 0) + 1
    return counts
