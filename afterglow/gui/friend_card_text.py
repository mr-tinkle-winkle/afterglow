"""
The text lines under a friend-library card's title (gui/friends_page.py), also
used by Library cards in the "Same Layout as Friends" Simple Cards style.

Settings > Friends "Simple Friend Cards" (off by default) keeps the short
"length   filters" line; otherwise the card lists length, size and date, then
the filters.
"""
from __future__ import annotations

from datetime import datetime

from .. import config as config_module


def _length(seconds) -> str:
    try:
        s = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    return f"{s // 60}:{s % 60:02d}"


def _date(created_at: str) -> str:
    try:
        dt = datetime.fromisoformat(str(created_at))
    except ValueError:
        return ""
    if config_module.load_readonly().appearance.extended_dates:
        return dt.strftime("%b %d, %Y %I:%M %p")
    return dt.strftime("%b %d, %Y")


def _size(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    from ..units import format_size
    return format_size(n)


def simple() -> bool:
    return bool(getattr(config_module.load_readonly().appearance, "simple_friend_cards", False))


def lines(duration, size_bytes, created_at, tags) -> list[str]:
    """The card's info lines (each one a label), in order."""
    tags_text = ", ".join(tags or [])
    if simple():
        joined = "   ".join(b for b in (_length(duration), tags_text) if b)
        return [joined] if joined else []
    info = "  ·  ".join(b for b in (_length(duration), _size(size_bytes), _date(created_at)) if b)
    return [b for b in (info, tags_text) if b]
