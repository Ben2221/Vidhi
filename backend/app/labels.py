"""How a place in a document is named for people.

A Word file has no fixed pages: the page a lawyer sees depends on their fonts and printer. Vidhi splits
such files into parts of its own, so it must not call them pages.
"""

from __future__ import annotations


def has_pages(filename: str | None) -> bool:
    return not (filename or "").lower().endswith(".docx")


def place(filename: str | None, start: int | None, end: int | None = None, *, long: bool = False) -> str:
    """"p.3", "pp.3-4" or "page 3" for a PDF; "part 3" or "parts 3-4" for a Word file."""
    many = end is not None and end != start
    number = f"{start}-{end}" if many else str(start)
    if not has_pages(filename):
        return f"part{'s' if many else ''} {number}"
    if long:
        return f"page{'s' if many else ''} {number}"
    return f"{'pp' if many else 'p'}.{number}"
