"""
Records which output files a run actually created, so the completion
message can show (and open) exactly what was written.
"""
from __future__ import annotations

from pathlib import Path

_written: list[Path] = []
_links_at_feed: int = 0


def reset() -> None:
    global _links_at_feed
    _written.clear()
    _links_at_feed = 0


def set_links_at_feed(count) -> None:
    """Link moves left at cutting feed. None (unknown) counts as nothing to say."""
    global _links_at_feed
    _links_at_feed = count or 0


def links_at_feed() -> int:
    return _links_at_feed


def record(path: Path) -> None:
    path = Path(path)
    if path not in _written:
        _written.append(path)


def written() -> list[Path]:
    return list(_written)
