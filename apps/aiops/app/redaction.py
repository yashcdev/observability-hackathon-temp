"""Deterministic scrubbing for telemetry before it leaves for an LLM or UI."""

from __future__ import annotations

import re

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_API_KEY = re.compile(r"\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[baprs]|AKIA)[_-]?[A-Za-z0-9_-]{12,}\b")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_SECRET_KV = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|password|passwd|pwd|secret|"
    r"token|access[_-]?token|refresh[_-]?token|api[_-]?key|session[_-]?id)\b"
    r"(\s*[:=]\s*)(\"[^\"]{1,256}\"|'[^']{1,256}'|[^\s,;}\]]{1,256})"
)
_CREDIT_CARD = re.compile(r"(?<![A-Za-z0-9])(?:\d[ -]?){12,18}\d(?![A-Za-z0-9])")
_MAX_INPUT = 4000


def _luhn_valid(digits: str) -> bool:
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        value = ord(char) - 48
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _redact_card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if 13 <= len(digits) <= 19 and _luhn_valid(digits):
        return "[REDACTED_CARD]"
    return match.group(0)


def redact_text(text: str) -> tuple[str, int]:
    """Return (scrubbed_text, replacement_count). Safe to call on untrusted logs."""
    if not text:
        return "", 0
    if len(text) > _MAX_INPUT:
        text = text[:_MAX_INPUT] + "…"
    count = 0

    def _sub(pattern: re.Pattern[str], replacement: str | object, value: str) -> str:
        nonlocal count
        if callable(replacement):
            return pattern.sub(replacement, value)
        new_value, n = pattern.subn(replacement, value)
        count += n
        return new_value

    cleaned = _sub(_EMAIL, "[REDACTED_EMAIL]", text)
    cleaned = _sub(_JWT, "[REDACTED_JWT]", cleaned)
    cleaned = _sub(_API_KEY, "[REDACTED_KEY]", cleaned)
    cleaned = _sub(_BEARER, r"\1 [REDACTED_TOKEN]", cleaned)
    cleaned = _sub(_SECRET_KV, r"\1\2[REDACTED]", cleaned)
    cleaned = _CREDIT_CARD.sub(_redact_card, cleaned)
    return cleaned, count


def redact_obj(value):  # type: ignore[no-untyped-def]
    """Recursively scrub strings in JSON-like evidence."""
    if isinstance(value, str):
        return redact_text(value)[0]
    if isinstance(value, list):
        return [redact_obj(item) for item in value]
    if isinstance(value, dict):
        return {str(k): redact_obj(v) for k, v in value.items()}
    return value
