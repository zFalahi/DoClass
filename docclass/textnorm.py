"""Language-aware text normalisation (Arabic support).

Two levels:

* :func:`clean_text` - applied to extracted text before anything else sees it.
  Lossless for meaning: it only turns PDF "presentation form" glyphs (the
  shaped letters some PDF producers store, e.g. U+FEB3) back into ordinary
  Arabic letters and removes invisible direction-control marks. The model and
  the reports see this text.

* :func:`fold` - used only for COMPARING text (evidence verification and the
  policy's regex detectors). It removes diacritics (tashkeel) and the tatweel
  stretching character, unifies letter variants (alef forms, alef maqsura /
  yaa, taa marbuta / haa, Persian/Urdu look-alike letters), and converts
  Arabic-Indic digits and Arabic punctuation to ASCII. Text without Arabic is
  returned unchanged, so English behaviour is identical.

Both are built on ``str.translate`` tables, so they run in C and are cheap on
large documents. :func:`fold_with_map` additionally returns, for each folded
character, the index of the original character it came from, so a match found
in folded text can be redacted in the original.
"""

from __future__ import annotations

import re
import unicodedata

# Base Arabic letters (incl. extended letters used in Persian/Urdu loanwords), after folding.
ARABIC_LETTER_CLASS = "\u0621-\u063a\u0641-\u064a\u066e-\u066f\u0671-\u06d3\u06d5\u06ee-\u06ef\u06fa-\u06fc\u06ff"

_ARABIC_ANY = re.compile("[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")
# Characters that clean_text / fold may change even in otherwise non-Arabic text.
_INVISIBLE = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u061c\ufeff"
_NEEDS_CLEAN = re.compile(f"[\ufb50-\ufdff\ufe70-\ufeff{_INVISIBLE}]")
_NEEDS_FOLD = re.compile(f"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff\u200c\u200d{_INVISIBLE}]")


def has_arabic(text: str) -> bool:
    return bool(text) and _ARABIC_ANY.search(text) is not None


def _build_clean_table() -> dict[int, str | None]:
    table: dict[int, str | None] = {ord(c): None for c in _INVISIBLE}
    # Harakat presentation forms (isolated/medial diacritics, shadda ligatures): NFKC would
    # turn them into "space + mark" and split words, so they are dropped instead.
    for cp in list(range(0xFC5E, 0xFC64)) + list(range(0xFE70, 0xFE80)):
        table[cp] = None
    for cp in list(range(0xFB50, 0xFE00)) + list(range(0xFE80, 0xFEFD)):
        if cp in table:
            continue
        ch = chr(cp)
        if unicodedata.category(ch) == "Cn":
            continue  # unassigned
        norm = unicodedata.normalize("NFKC", ch)
        if norm != ch:
            table[cp] = norm
    return table


_CLEAN_TABLE = _build_clean_table()


def clean_text(text: str) -> str:
    """Readable, meaning-preserving cleanup of extracted text (see module docstring)."""
    if not text or not _NEEDS_CLEAN.search(text):
        return text
    return text.translate(_CLEAN_TABLE)


# ------------------------------------------------------------------ folding

_TASHKEEL = list(range(0x064B, 0x0660)) + [0x0670] + list(range(0x06D6, 0x06DD)) + list(range(0x06DF, 0x06E9)) + list(range(0x06EA, 0x06EE))
_LETTER_FOLDS = {
    "\u0622": "\u0627", "\u0623": "\u0627", "\u0625": "\u0627", "\u0671": "\u0627", "\u0672": "\u0627", "\u0673": "\u0627",  # alef forms -> \u0627
    "\u0649": "\u064a", "\u06cc": "\u064a", "\u06d0": "\u064a", "\u0626": "\u064a",   # alef maqsura, Farsi yeh, yeh with hamza -> \u064a
    "\u0624": "\u0648",                                                               # waw with hamza -> \u0648
    "\u0629": "\u0647", "\u06be": "\u0647", "\u06c1": "\u0647", "\u06d5": "\u0647",   # taa marbuta, heh variants -> \u0647
    "\u06a9": "\u0643", "\u06aa": "\u0643",                                           # keheh -> \u0643
}
_PUNCT_FOLDS = {"\u060c": ",", "\u061b": ";", "\u061f": "?", "\u066a": "%", "\u066b": ".", "\u066c": ",", "\u06d4": "."}


def _build_fold_table() -> dict[int, str | None]:
    table: dict[int, str | None] = {}
    for cp in _TASHKEEL + [0x0640, 0x200C, 0x200D]:  # diacritics, tatweel, zero-width (non-)joiners
        table[cp] = None
    for src, dst in _LETTER_FOLDS.items():
        table[ord(src)] = dst
    for i in range(10):
        table[0x0660 + i] = str(i)  # Arabic-Indic digits
        table[0x06F0 + i] = str(i)  # Extended (Persian) digits
    for src, dst in _PUNCT_FOLDS.items():
        table[ord(src)] = dst
    return table


_FOLD_TABLE = _build_fold_table()


def _fold_value(s: str | None) -> str:
    return "" if not s else s.translate(_FOLD_TABLE)


# Presentation forms are cleaned first, then folded: compose both into one table.
_FULL_TABLE: dict[int, str | None] = dict(_FOLD_TABLE)
for _cp, _val in _CLEAN_TABLE.items():
    _FULL_TABLE[_cp] = None if _val is None else (_fold_value(_val) or None)


# PDF extraction often glues an Arabic word to a number or Latin word ("من10.20.4.15",
# "المديرdb_admin"). Folding puts a space at such a junction so word-boundary rules
# (IP addresses, card numbers, e-mails ...) still see a separate token.
_ARABIC_LETTER = re.compile(f"[{ARABIC_LETTER_CLASS}]")
_LATIN_OR_DIGIT = re.compile("[0-9A-Za-z]")
_GLUE = re.compile(f"(?<=[{ARABIC_LETTER_CLASS}])(?=[0-9A-Za-z])|(?<=[0-9A-Za-z])(?=[{ARABIC_LETTER_CLASS}])")


def _glued(prev: str, cur: str) -> bool:
    return bool((_ARABIC_LETTER.match(prev) and _LATIN_OR_DIGIT.match(cur)) or (_LATIN_OR_DIGIT.match(prev) and _ARABIC_LETTER.match(cur)))


def fold(text: str) -> str:
    """Normalise text for comparison only (see module docstring)."""
    if not text or not _NEEDS_FOLD.search(text):
        return text
    return _GLUE.sub(" ", text.translate(_FULL_TABLE))


def fold_with_map(text: str) -> tuple[str, list[int]]:
    """Fold ``text`` and return (folded, index_map) where index_map[i] is the index in
    ``text`` of the character that produced folded[i]. index_map has one extra entry
    (len(text)) so an end offset can be mapped too. ``folded`` equals ``fold(text)``."""
    if not text or not _NEEDS_FOLD.search(text):
        return text, list(range(len(text) + 1))
    out: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        rep = _FULL_TABLE.get(ord(ch), ch)
        if rep is None:
            continue
        for c in rep:
            if out and _glued(out[-1], c):
                out.append(" ")
                index.append(i)  # the inserted space maps to the character after the junction
            out.append(c)
            index.append(i)
    index.append(len(text))
    return "".join(out), index


# Regex metacharacters that the punctuation folds could otherwise introduce into a pattern.
_PATTERN_PUNCT = {ord(k): re.escape(v) for k, v in _PUNCT_FOLDS.items()}


def fold_pattern(pattern: str) -> str:
    """Fold the Arabic letters in a regex pattern the same way :func:`fold` folds text,
    so a policy author can write natural Arabic (with hamza, taa marbuta, diacritics)
    and it still matches the folded document text. Regex syntax is left untouched."""
    if not pattern or not _NEEDS_FOLD.search(pattern):
        return pattern
    return pattern.translate(_PATTERN_PUNCT).translate(_FULL_TABLE)
