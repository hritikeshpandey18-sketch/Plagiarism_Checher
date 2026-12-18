"""Find copied passages between a document and its sources.

Pipeline for one (query, source) pair:
1. Exact tier: shared word n-grams are seeds; each seed is extended to the
   longest identical run of words.
2. Runs on the same "diagonal" separated by a few edited words are merged into
   one near-verbatim passage (copy, then change a word here and there).
3. Paraphrase tier: the same on stemmed content words with stopwords removed,
   which survives reordered function words, inflection changes and small
   insertions. Only kept where the exact tier found nothing.
4. Passages shorter than `min_words` are discarded as coincidence.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

from plagcheck.codetok import tokenize_code
from plagcheck.extract import Document
from plagcheck.fingerprint import ngram_hashes
from plagcheck.normalize import Tokens, tokenize


@dataclass(frozen=True)
class Config:
    ngram: int = 5  # words per shingle in the exact tier
    fuzzy_ngram: int = 4  # content words per shingle in the paraphrase tier
    min_words: int = 8  # shortest passage reported
    max_gap: int = 4  # edited words tolerated inside a near-verbatim passage
    paraphrase: bool = True
    rewrite: bool = True  # sentence-level tier for heavy rewording (prose only, see rewrite.py)
    exclude_quotes: bool = True
    exclude_references: bool = True
    max_positions: int = 64  # ignore n-grams repeated more often than this in a source
    mode: str = "text"  # text | code: how documents are tokenised (see code_config)


CODE_NGRAM = 10  # tokens per shingle for source code (a token is much smaller than a word)
CODE_FUZZY_NGRAM = 14  # renamed-identifier view: lower entropy, so longer shingles


def code_config(cfg: Config) -> Config:
    """Settings for source code, derived from the prose settings.

    `min_words` counts tokens for code: 8 words become 32 tokens, about four lines.
    Quotation and bibliography exclusion make no sense for code and are switched off.
    """
    if cfg.mode == "code":
        return cfg
    return replace(cfg, mode="code", ngram=CODE_NGRAM, fuzzy_ngram=CODE_FUZZY_NGRAM,
                   min_words=max(16, cfg.min_words * 4), max_gap=6, rewrite=False,
                   exclude_quotes=False,
                   exclude_references=False)


@dataclass
class Passage:
    source: int  # index into Report.sources
    kind: str  # exact | near | paraphrase
    q_start: int  # token range in the query, end exclusive
    q_end: int
    s_start: int  # token range in the source
    s_end: int
    matched_words: int


@dataclass
class Prepared:
    doc: Document
    tokens: Tokens
    excluded: list[bool]  # per word: quotation, bibliography, template text
    exact_hashes: list[int] = field(default_factory=list)
    fuzzy_hashes: list[int] = field(default_factory=list)


# Quotations may wrap onto the next line (PDFs) but never span a blank line (paragraph break).
_IN = r"(?:[^{c}\n]|\n(?!\n)){{3,1500}}?"
_QUOTE_RE = re.compile(
    "|".join([rf"\"{_IN.format(c=chr(34))}\"", rf"“{_IN.format(c='”')}”",
              rf"«{_IN.format(c='»')}»", rf"„{_IN.format(c='“”')}[“”]"])
)
_REFS_RE = re.compile(
    r"^[ \t]*(?:\d+\.?\s*)?(references|bibliography|works cited|literature cited|"
    r"reference list|sources cited)[ \t]*:?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _exclusion_mask(tokens: Tokens, cfg: Config) -> list[bool]:
    mask = [False] * len(tokens)
    if not tokens.words:
        return mask
    starts = [s for s, _ in tokens.spans]
    import bisect

    def cover(a: int, b: int) -> None:
        i = bisect.bisect_left(starts, a)
        while i < len(starts) and starts[i] < b:
            mask[i] = True
            i += 1

    if cfg.exclude_quotes:
        for m in _QUOTE_RE.finditer(tokens.text):
            cover(m.start(), m.end())
    if cfg.exclude_references:
        heads = [m for m in _REFS_RE.finditer(tokens.text) if m.start() > len(tokens.text) * 0.4]
        if heads:
            cover(heads[-1].start(), len(tokens.text))
    return mask


def prepare(doc: Document, cfg: Config, *, exclusions: bool = True) -> Prepared:
    if cfg.mode == "code":
        is_code = doc.kind == "code"
        tokens = tokenize_code(doc.text, doc.language if is_code else "")
        return Prepared(
            doc,
            tokens,
            [False] * len(tokens),
            ngram_hashes(tokens.words, cfg.ngram),
            # The renamed-identifier view only makes sense between two pieces of code.
            ngram_hashes(tokens.content, cfg.fuzzy_ngram) if cfg.paraphrase and is_code else [],
        )
    tokens = tokenize(doc.text)
    mask = _exclusion_mask(tokens, cfg) if exclusions else [False] * len(tokens)
    return Prepared(
        doc,
        tokens,
        mask,
        ngram_hashes(tokens.words, cfg.ngram),
        ngram_hashes(tokens.content, cfg.fuzzy_ngram) if cfg.paraphrase else [],
    )


# ------------------------------------------------------------------ alignment


def _runs(q: list[str], qh: list[int], s: list[str], sh: list[int], n: int, cap: int):
    """Maximal identical runs (q_pos, s_pos, length) of at least n items."""
    index: dict[int, list[int]] = defaultdict(list)
    for j, h in enumerate(sh):
        index[h].append(j)
    runs = []
    for i, h in enumerate(qh):
        positions = index.get(h)
        if not positions or len(positions) > cap:
            continue
        for j in positions:
            if i and j and q[i - 1] == s[j - 1]:
                continue  # inside a run that started earlier
            if q[i : i + n] != s[j : j + n]:
                continue  # hash collision
            k = n
            while i + k < len(q) and j + k < len(s) and q[i + k] == s[j + k]:
                k += 1
            runs.append((i, j, k))
    return runs


def _select(runs, max_gap: int):
    """Keep the longest non-overlapping runs, then merge neighbours into passages."""
    runs = sorted(runs, key=lambda r: -r[2])
    taken: set[int] = set()
    kept = []
    for i, j, k in runs:
        fresh = [p for p in range(i, i + k) if p not in taken]
        if len(fresh) < max(1, k // 2):
            continue
        taken.update(range(i, i + k))
        kept.append((i, j, k))
    kept.sort()

    merged: list[list[int]] = []  # [q_start, q_end, s_start, s_end, matched, pieces]
    for i, j, k in kept:
        if merged:
            m = merged[-1]
            q_gap, s_gap = i - m[1], j - m[3]
            if -2 <= q_gap <= max_gap and -2 <= s_gap <= max_gap:
                m[1] = max(m[1], i + k)
                m[3] = max(m[3], j + k)
                m[4] += k - max(0, -q_gap)
                m[5] += 1
                continue
        merged.append([i, i + k, j, j + k, k, 1])
    return merged


def compare(query: Prepared, source: Prepared, source_index: int, cfg: Config) -> list[Passage]:
    qt, st = query.tokens, source.tokens
    passages: list[Passage] = []
    covered = [False] * len(qt)

    for qs, qe, ss, se, matched, pieces in _select(
        _runs(qt.words, query.exact_hashes, st.words, source.exact_hashes, cfg.ngram,
              cfg.max_positions),
        cfg.max_gap,
    ):
        counted = sum(1 for p in range(qs, qe) if not query.excluded[p])
        if counted < cfg.min_words or matched < cfg.min_words:
            continue
        passages.append(Passage(source_index, "exact" if pieces == 1 else "near", qs, qe, ss, se,
                                matched))
        for p in range(qs, qe):
            covered[p] = True

    if cfg.paraphrase and query.fuzzy_hashes and source.fuzzy_hashes:
        qc, sc = qt.content_idx, st.content_idx
        for cqs, cqe, css, cse, matched, _ in _select(
            _runs(qt.content, query.fuzzy_hashes, st.content, source.fuzzy_hashes,
                  cfg.fuzzy_ngram, cfg.max_positions),
            max(1, cfg.max_gap // 2),
        ):
            qs, qe = qc[cqs], qc[cqe - 1] + 1
            ss, se = sc[css], sc[cse - 1] + 1
            span = range(qs, qe)
            new = [p for p in span if not covered[p] and not query.excluded[p]]
            # Content words are ~half of all words: scale the threshold accordingly.
            if len(new) < cfg.min_words or matched < max(5, cfg.min_words * 2 // 3):
                continue
            if len(new) < (qe - qs) * 0.5:
                continue
            passages.append(Passage(source_index, "paraphrase", qs, qe, ss, se, matched))
            for p in span:
                covered[p] = True

    passages.sort(key=lambda p: p.q_start)
    return passages
