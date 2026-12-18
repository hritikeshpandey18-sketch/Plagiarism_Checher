"""Turn raw text into comparable tokens, keeping character offsets for highlighting.

Two views of every document:
- words:   case-folded word tokens. Catches verbatim and near-verbatim copying.
- content: stopwords dropped and words lightly stemmed. Catches light paraphrase
           ("the results were analysed" vs "results analysed", "methods" vs "method").

It also undoes two common tricks used to fool checkers: invisible zero-width
characters inside words, and look-alike Cyrillic/Greek letters swapped in for
Latin ones. Both are counted and reported as integrity flags.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

ZERO_WIDTH = "​‌‍⁠﻿­"
_ZW_RE = re.compile(f"[{ZERO_WIDTH}]")
_WORD_RE = re.compile(rf"[^\W_]+(?:[{ZERO_WIDTH}]+[^\W_]+)*")

# Cyrillic and Greek letters that render the same as Latin letters.
_HOMOGLYPHS = {
    "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c",
    "т": "t", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w",
    "ɡ": "g", "ӏ": "l",
    "А": "a", "В": "b", "Е": "e", "К": "k", "М": "m", "Н": "h", "О": "o", "Р": "p", "С": "c",
    "Т": "t", "У": "y", "Х": "x", "І": "i", "Ј": "j", "Ѕ": "s",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "u",
    "χ": "x",
    "Α": "a", "Β": "b", "Ε": "e", "Ζ": "z", "Η": "h", "Ι": "i", "Κ": "k", "Μ": "m", "Ν": "n",
    "Ο": "o", "Ρ": "p", "Τ": "t", "Υ": "y", "Χ": "x",
}
_HOMOGLYPH_TABLE = str.maketrans(_HOMOGLYPHS)
_HOMOGLYPH_CHARS = frozenset(_HOMOGLYPHS)

STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before
being below between both but by can could did do does doing down during each either etc few
for from further had has have having he her here hers herself him himself his how however i
if in into is it its itself just me more most my myself no nor not now of off on once only or
other our ours ourselves out over own same she should so some such than that the their theirs
them themselves then there therefore these they this those thus through to too under until up
upon us very via was we were what when where whereas which while who whom whose why will with
within without would yet you your yours yourself yourselves one may might must shall also
""".split())

_DERIVATIONAL = (
    ("izations", "ize"), ("ization", "ize"), ("isation", "ize"), ("ational", "ate"),
    ("fulness", "ful"), ("iveness", "ive"), ("ousness", "ous"), ("ations", "ate"),
    ("ation", "ate"), ("ments", ""), ("ment", ""), ("nesses", ""), ("ness", ""),
    ("ities", "ity"), ("ingly", ""), ("edly", ""), ("ise", "ize"), ("ises", "ize"),
    ("ised", "ize"), ("ising", "ize"),
)


def _cut(word: str, suffix: str, repl: str = "") -> str | None:
    if word.endswith(suffix) and len(word) - len(suffix) >= 3:
        return word[: len(word) - len(suffix)] + repl
    return None


def stem(word: str) -> str:
    """A deliberately light suffix stripper: enough to equate common inflections.

    analysed / analyses / analysing -> analyz ; methods -> method ; studies -> study
    """
    if len(word) <= 3 or not word.isalpha():
        return word
    for suffix, repl in _DERIVATIONAL:
        if (cut := _cut(word, suffix, repl)) is not None:
            word = cut
            break
    if (cut := _cut(word, "ies", "y")) is not None:
        word = cut
    elif word.endswith(("sses", "xes", "zes", "ches", "shes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 4:
        word = word[:-1]
    for suffix in ("ing", "ed", "ly"):
        if (cut := _cut(word, suffix)) is not None:
            word = cut
            break
    if word.endswith("e") and len(word) > 4:
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
        word = word[:-1]  # "planned" -> "plann" -> "plan"
    return word[:-2] + "yz" if word.endswith("ys") else word  # analyse/analyze


@dataclass
class Tokens:
    text: str
    words: list[str]
    spans: list[tuple[int, int]]  # char offsets of each word in `text`
    content: list[str] = field(default_factory=list)  # stemmed content words
    content_idx: list[int] = field(default_factory=list)  # content[i] is words[content_idx[i]]
    zero_width_chars: int = 0
    homoglyph_chars: int = 0

    def __len__(self) -> int:
        return len(self.words)


_LETTER_RE = re.compile(r"[^\W\d_]")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")


def _mostly_latin(text: str) -> bool:
    """Latin-script text, possibly disguised with look-alike letters.

    Look-alikes count as Latin: swapping every a, e, o, p, c for its Cyrillic twin must
    not switch the repair off. Real Cyrillic or Greek text is recognised by its letters
    that have no Latin twin (и, л, д, λ...), which disguised English lacks.
    """
    sample = text[:200_000]
    letters = _LETTER_RE.findall(sample)
    if not letters:
        return True
    ascii_n = sum(1 for c in letters if c.isascii())
    twins = sum(1 for c in letters if c in _HOMOGLYPH_CHARS)
    foreign = len(letters) - ascii_n - twins
    return (ascii_n + twins) / len(letters) > 0.8 and foreign <= 0.02 * len(letters)


@lru_cache(maxsize=200_000)
def _norm(raw: str) -> str:
    return raw.lower() if raw.isascii() else unicodedata.normalize("NFKC", raw).casefold()


_stem = lru_cache(maxsize=200_000)(stem)


def tokenize(text: str) -> Tokens:
    has_zw = _ZW_RE.search(text) is not None
    fix_hg = _mostly_latin(text) and not _HOMOGLYPH_CHARS.isdisjoint(text)
    words: list[str] = []
    spans: list[tuple[int, int]] = []
    zw = hg = 0
    for m in _WORD_RE.finditer(text):
        raw = m.group()
        if has_zw and _ZW_RE.search(raw):
            zw += len(_ZW_RE.findall(raw))
            raw = _ZW_RE.sub("", raw)
        if fix_hg and not raw.isascii():
            n = sum(c in _HOMOGLYPH_CHARS for c in raw)
            if n:
                hg += n
                raw = raw.translate(_HOMOGLYPH_TABLE)
        words.append(_norm(raw))
        spans.append(m.span())

    content, content_idx = [], []
    for i, w in enumerate(words):
        if w not in STOPWORDS and (len(w) > 1 or w.isdigit()):
            content.append(_stem(w))
            content_idx.append(i)
    return Tokens(text, words, spans, content, content_idx, zw, hg)
