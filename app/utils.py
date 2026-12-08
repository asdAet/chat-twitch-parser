from __future__ import annotations


def normalize_phone(raw: str | None) -> str:
    """Normalize a phone number to +<digits> with the Russian 8 -> +7 heuristic."""
    value = (raw or "").strip()
    if not value:
        return ""
    digits = "".join(ch for ch in value if ch.isdigit())
    if not digits:
        return ""
    if not value.startswith("+") and len(digits) == 11 and digits.startswith("8"):
        return "+7" + digits[1:]
    return f"+{digits}"
