"""Text helpers for the scripts used in Indian legal documents.

Python's `\\w` leaves out vowel signs, so words in Indian scripts must be matched by block.
"""

from __future__ import annotations

import re
import unicodedata

# Devanagari to Sinhala (minus the danda and double danda, which end sentences), Vedic and
# Devanagari extensions, Ol Chiki, Meetei Mayek, and Arabic script letters (Urdu, Kashmiri, Sindhi).
INDIAN = (
    "\u0900-\u0963\u0966-\u0dff\u1c50-\u1c7d\u1cd0-\u1cff\ua8e0-\ua8ff\uaae0-\uaaef\uaaf2-\uaaff\uabc0-\uabea\uabec-\uabff"
    "\u0610-\u061a\u0620-\u0669\u066e-\u06d3\u06d5-\u06ff\u0750-\u077f"
)
SENTENCE_END = ".;:?!\u0964\u0965\u06d4\u061f"

_MEANINGFUL = re.compile(f"[A-Za-z0-9{INDIAN}]")
_JOINERS = re.compile("[\u200b-\u200d\u2060\ufeff]")


def canonical(text: str) -> str:
    """One spelling per word: composed characters, no invisible joiners."""
    return _JOINERS.sub("", unicodedata.normalize("NFC", text))


def ascii_digits(text: str) -> str:
    """२०२१ and ௨௦௨௧ become 2021."""
    if text.isascii():
        return text
    return "".join(str(unicodedata.digit(c)) if c.isdecimal() else c for c in text)


def meaningful_chars(text: str) -> int:
    return len(_MEANINGFUL.findall(text))
