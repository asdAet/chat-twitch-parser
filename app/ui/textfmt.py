"""Pure text formatters shared by UI views (no Flet imports)."""

from __future__ import annotations

from datetime import datetime, timezone


def fmt_time(ts: str | None) -> str:
    """Format an ISO timestamp as local HH:MM:SS (now on invalid input)."""
    try:
        if not ts:
            raise ValueError("empty timestamp")
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            # Existing events may come without timezone, treat them as UTC.
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone()
    except Exception:
        dt = datetime.now().astimezone()
    return dt.strftime("%H:%M:%S")


def nick_count_label(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        word = "ник"
    elif 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        word = "ника"
    else:
        word = "ников"
    return f"{count} {word}"
