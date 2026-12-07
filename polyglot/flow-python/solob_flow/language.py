"""Map a free-text language field to a code already used by SOLOB.

The public staffing form stores whatever the person typed. Only codes and names
that already appear in the product (French, English, Spanish, Fon, Yoruba,
Wolof, Hausa) are aliased. Any other 2–3 letter token is kept as a code.
"""
from __future__ import annotations
import re
import unicodedata

ALIASES = {
    "francais": "fra",
    "french": "fra",
    "fra": "fra",
    "anglais": "eng",
    "english": "eng",
    "eng": "eng",
    "espagnol": "spa",
    "spanish": "spa",
    "spa": "spa",
    "fon": "fon",
    "yoruba": "yor",
    "yor": "yor",
    "wolof": "wol",
    "wol": "wol",
    "hausa": "hau",
    "haoussa": "hau",
    "hau": "hau",
}

DISPLAY = {
    "fra": "français",
    "eng": "anglais",
    "spa": "espagnol",
    "fon": "fon",
    "yor": "yoruba",
    "wol": "wolof",
    "hau": "hausa",
}


def _fold(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    return norm.encode("ascii", "ignore").decode().lower()


def parse_language(text: str) -> str | None:
    folded = _fold(text or "")
    parts = re.split(r"[,;/|]|\bet\b|\band\b", folded)
    for part in parts:
        tok = part.strip()
        if not tok:
            continue
        if tok in ALIASES:
            return ALIASES[tok]
        # A bare code ("fon", "ee") counts. A sentence does not: "je" is not a language code.
        if re.fullmatch(r"[a-z]{2,8}", tok) and (tok in ALIASES or re.fullmatch(r"[a-z]{2,3}", tok)):
            return ALIASES.get(tok, tok)
        word = tok.split()[0]
        if word in ALIASES:
            return ALIASES[word]
    return None


def display_name(code: str) -> str:
    return DISPLAY.get(code, code)
