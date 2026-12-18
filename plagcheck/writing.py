"""Writing checks shown beside the plagiarism result: spelling, grammar, punctuation,
conciseness and readability.

Rule-based and local: every issue has a character range and a plain explanation, so the
page can underline it. Spelling uses pyspellchecker when installed (pip install
pyspellchecker); without it the spelling check is reported as unavailable.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from functools import lru_cache

CATEGORIES = ("grammar", "spelling", "punctuation", "conciseness", "readability")
MAX_ISSUES = 400


@dataclass
class Issue:
    category: str
    start: int
    end: int
    message: str
    suggestion: str = ""


WORDY = {
    "in order to": "to", "due to the fact that": "because", "owing to the fact that": "because",
    "in spite of the fact that": "although", "despite the fact that": "although",
    "at this point in time": "now", "at the present time": "now", "in the event that": "if",
    "for the purpose of": "to", "with regard to": "about", "with respect to": "about",
    "in regard to": "about", "a large number of": "many", "a majority of": "most",
    "the majority of": "most", "in the near future": "soon", "has the ability to": "can",
    "is able to": "can", "are able to": "can", "it is important to note that": "",
    "it should be noted that": "", "needless to say": "", "each and every": "every",
    "first and foremost": "first", "basic fundamentals": "fundamentals",
    "end result": "result", "past history": "history", "future plans": "plans",
    "completely eliminate": "eliminate", "absolutely essential": "essential",
    "in close proximity to": "near", "on a daily basis": "daily", "on a regular basis":
    "regularly", "make a decision": "decide", "come to a conclusion": "conclude",
    "give consideration to": "consider", "take into consideration": "consider",
    "in the process of": "", "the reason why is that": "because", "as a matter of fact":
    "in fact", "in light of the fact that": "because", "until such time as": "until",
    "prior to": "before", "subsequent to": "after", "in addition to this": "also",
    "very unique": "unique", "really very": "very", "whether or not": "whether",
}
_WORDY_RE = re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(WORDY, key=len,
                                                                       reverse=True)) + r")\b",
                       re.IGNORECASE)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z']*")
_SENT_RE = re.compile(r"[^.!?\n]+(?:[.!?]+|\n|$)")
_REPEAT_RE = re.compile(r"\b(\w+)\s+\1\b", re.IGNORECASE)
_A_AN_RE = re.compile(r"\b(a|an)\s+([A-Za-z][\w-]*)", re.IGNORECASE)
_SPACE_BEFORE_RE = re.compile(r"[ \t]+([,.;:!?])(?!\d)")
_NO_SPACE_AFTER_RE = re.compile(r"(?<=[a-z])([,;:])(?=[A-Za-z])|(?<=[a-z]{2})([.!?])(?=[A-Z][a-z])")
_DOUBLE_PUNCT_RE = re.compile(r"([,;:])\1+|(?<!\.)\.\.(?!\.)|([!?])\2{2,}|,\.|\.,")
_MULTI_SPACE_RE = re.compile(r"(?<=\S)  +(?=\S)")
_LOWER_I_RE = re.compile(r"(?<![\w'])i(?=\s|'m|'ve|'d|'ll)(?![\w])")
_PASSIVE_RE = re.compile(r"\b(?:am|is|are|was|were|be|been|being)\s+(?:\w+ly\s+)?(\w+ed)\b",
                         re.IGNORECASE)

# Words that take "an" despite a consonant letter, or "a" despite a vowel letter.
_AN_EXCEPT = ("hour", "honest", "honor", "honour", "heir", "herb")
_A_EXCEPT = ("uni", "use", "usu", "uti", "eu", "one", "once", "ure", "uro", "ubi", "uga")


def _vowel_sound(word: str) -> bool | None:
    w = word.lower()
    if word.isupper() and len(word) <= 5 and word.isalpha():
        return None  # acronyms: "an FBI", "a NASA" depend on pronunciation
    if w.startswith(_AN_EXCEPT):
        return True
    if w.startswith(_A_EXCEPT):
        return False
    return w[0] in "aeiou"


@lru_cache(maxsize=1)
def _speller():
    try:
        from spellchecker import SpellChecker
    except ImportError:
        return None
    return SpellChecker(distance=1)


def spelling_available() -> bool:
    return _speller() is not None


def _syllables(word: str) -> int:
    w = word.lower().strip("'")
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def readability(text: str) -> dict:
    """Flesch reading ease and Flesch-Kincaid grade."""
    sentences = [s for s in _SENT_RE.findall(text) if _WORD_RE.search(s)]
    words = _WORD_RE.findall(text)
    if not words or not sentences:
        return {"score": 0, "grade": 0, "label": "not enough text", "words": len(words),
                "sentences": len(sentences), "avg_sentence": 0}
    syl = sum(_syllables(w) for w in words)
    wps, spw = len(words) / len(sentences), syl / len(words)
    ease = max(0.0, min(100.0, 206.835 - 1.015 * wps - 84.6 * spw))
    grade = max(0.0, 0.39 * wps + 11.8 * spw - 15.59)
    label = ("very easy" if ease >= 80 else "easy" if ease >= 70 else "fairly easy"
             if ease >= 60 else "standard" if ease >= 50 else "fairly difficult"
             if ease >= 30 else "difficult")
    return {"score": round(ease), "grade": round(grade, 1), "label": label,
            "words": len(words), "sentences": len(sentences), "avg_sentence": round(wps, 1)}


def analyze(text: str) -> dict:
    issues: list[Issue] = []
    add = issues.append

    # ---- grammar
    for m in _REPEAT_RE.finditer(text):
        w = m.group(1).lower()
        if w not in ("had", "that", "is", "do", "very", "bye", "no", "ha", "so") \
                and not w.isdigit():
            add(Issue("grammar", m.start(), m.end(), f'Repeated word "{m.group(1)}"',
                      m.group(1)))
    for m in _A_AN_RE.finditer(text):
        art, nxt = m.group(1), m.group(2)
        vowel = _vowel_sound(nxt)
        if vowel is None:
            continue
        want = "an" if vowel else "a"
        if art.lower() != want:
            fixed = want.capitalize() if art[0].isupper() else want
            add(Issue("grammar", m.start(1), m.end(1),
                      f'Use "{want}" before "{nxt}"', fixed))
    for m in _LOWER_I_RE.finditer(text):
        add(Issue("grammar", m.start(), m.end(), 'The pronoun "I" is always capitalised', "I"))
    for m in re.finditer(r"(?:^|[.!?]\s+)([a-z][a-z]+)", text):
        if m.start() == 0 and m.group(0) != m.group(1):
            continue
        add(Issue("grammar", m.start(1), m.end(1), "Start the sentence with a capital letter",
                  m.group(1).capitalize()))

    # ---- punctuation
    for m in _SPACE_BEFORE_RE.finditer(text):
        add(Issue("punctuation", m.start(), m.end(),
                  f'Remove the space before "{m.group(1)}"', m.group(1)))
    for m in _NO_SPACE_AFTER_RE.finditer(text):
        p = m.group(1) or m.group(2)
        start = m.start(1) if m.group(1) else m.start(2)
        if re.search(r"(?:e\.g|i\.e|etc|www|https?|\w\.\w)$", text[max(0, start - 6):start + 1]):
            continue
        add(Issue("punctuation", start, start + 1, f'Add a space after "{p}"', p + " "))
    for m in _DOUBLE_PUNCT_RE.finditer(text):
        add(Issue("punctuation", m.start(), m.end(), "Repeated punctuation", m.group(0)[0]))
    for m in _MULTI_SPACE_RE.finditer(text):
        add(Issue("punctuation", m.start(), m.end(), "Extra spaces", " "))
    for opener, closer in (("(", ")"), ("[", "]")):
        if text.count(opener) != text.count(closer):
            i = text.rfind(opener if text.count(opener) > text.count(closer) else closer)
            add(Issue("punctuation", i, i + 1, f'Unmatched "{text[i]}"'))
    if text.count('"') % 2:
        i = text.rfind('"')
        add(Issue("punctuation", i, i + 1, "Unmatched quotation mark"))

    # ---- spelling
    sp = _speller()
    if sp is not None:
        words = [(m.start(), m.group()) for m in _WORD_RE.finditer(text)]
        candidates = {w.lower() for _, w in words
                      if len(w) > 2 and w.islower() and "'" not in w}
        unknown = sp.unknown(candidates)
        for start, w in words:
            if w.lower() in unknown and w.islower():
                fix = sp.correction(w.lower()) or ""
                add(Issue("spelling", start, start + len(w), f'Possible spelling mistake: "{w}"',
                          fix if fix != w.lower() else ""))

    # ---- conciseness
    for m in _WORDY_RE.finditer(text):
        better = WORDY[m.group(1).lower()]
        msg = f'Wordy: "{m.group(1)}"' + (f' → "{better}"' if better else " can be removed")
        add(Issue("conciseness", m.start(), m.end(), msg, better))
    for m in _PASSIVE_RE.finditer(text):
        add(Issue("conciseness", m.start(), m.end(),
                  "Passive voice: an active sentence is often clearer"))

    # ---- readability: very long sentences
    for m in _SENT_RE.finditer(text):
        n = len(_WORD_RE.findall(m.group()))
        if n > 35:
            s = m.start() + (len(m.group()) - len(m.group().lstrip()))
            add(Issue("readability", s, m.end(),
                      f"Long sentence ({n} words): consider splitting it"))

    issues.sort(key=lambda i: (i.start, CATEGORIES.index(i.category)))
    # Keep one issue per range and category.
    seen, unique = set(), []
    for i in issues:
        k = (i.category, i.start, i.end)
        if k not in seen:
            seen.add(k)
            unique.append(i)
    counts = {c: sum(1 for i in unique if i.category == c) for c in CATEGORIES}
    return {"counts": counts, "issues": [asdict(i) for i in unique[:MAX_ISSUES]],
            "readability": readability(text), "spelling_available": sp is not None}
