"""Sentence-level detection of heavily rewritten text.

The exact and paraphrase tiers need runs of shared words. A heavy rewrite keeps the
ideas and their order but changes the wording, so few runs survive. This tier compares
sentences instead:

1. Every sentence becomes a set of stemmed content words (long run-on "sentences",
   common in web pages and lists, are cut into windows).
2. Words are weighted by IDF over all sentences in this check (query and sources), so
   the topic words both texts are bound to use ("inheritance", "class") count for
   little and specific words count for a lot.
3. A query sentence is matched to the source sentence that best covers its words, in
   both directions (a long sentence that happens to contain many words is not a
   rewrite of a short one), blended with how many ordered word pairs survive.
4. Coincidence guards: a pair needs several shared distinctive words; the bar rises
   with the number of sentences searched (more chances for a chance match); and a
   source must support at least two sentences, in the same order as in the query, or
   one very strong match, or be matched by another tier already.

Thresholds were tuned on the Clough & Stevenson corpus of plagiarised short answers;
`plagcheck benchmark` reproduces the measurement.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from plagcheck.matcher import Passage, Prepared

THRESHOLD = 0.55  # blended score for a sentence pair to count
STRONG = 0.80  # a single sentence this similar counts on its own
MIN_SHARED = 3  # shared content words a sentence pair needs
MIN_CONTENT = 4  # content words a query sentence needs to be considered
MAX_WINDOW = 40  # content words per source "sentence"; longer runs are windowed
LOOKUP_WORDS = 6  # rarest words of a query sentence used to find candidates
SEARCH_PENALTY = 0.02  # threshold increase per tenfold more source sentences beyond 1,000

_SENT_END = re.compile(r"(?<=[.!?:;])[\"')\]]*\s+|\n\s*\n|\n(?=\s*[A-Z0-9•\-–*])")


@dataclass
class _Sent:
    start: int  # word range, end exclusive
    end: int
    words: list[str]  # stemmed content words in order
    bag: frozenset[str]
    _pairs: set | None = field(default=None, repr=False)

    @property
    def pairs(self) -> set[tuple[str, str]]:
        """Ordered pairs of content words at most three apart: word order, loosely."""
        if self._pairs is None:
            w = self.words
            self._pairs = {(a, b) for i, a in enumerate(w) for b in w[i + 1:i + 4] if a != b}
        return self._pairs


def sentences(p: Prepared, window: int = 0) -> list[_Sent]:
    """Split a prepared document into sentences of stemmed content words."""
    tk = p.tokens
    if not tk.words:
        return []
    starts = [s for s, _ in tk.spans]
    cuts = sorted({bisect.bisect_left(starts, m.end()) for m in _SENT_END.finditer(tk.text)}
                  | {len(tk.words)})
    out: list[_Sent] = []
    ci, prev = 0, 0
    cidx = tk.content_idx
    for cut in cuts:
        if cut <= prev:
            continue
        lo = ci
        while ci < len(cidx) and cidx[ci] < cut:
            ci += 1
        if ci > lo:
            step = window or (ci - lo)
            for a in range(lo, ci, step):
                b = min(ci, a + step)
                w = tk.content[a:b]
                s_word = prev if a == lo else cidx[a]
                e_word = cut if b == ci else cidx[b]
                out.append(_Sent(s_word, e_word, w, frozenset(w)))
        prev = cut
    return out


def find(query: Prepared, sources: list[tuple[int, Prepared]], covered: list[bool],
         other_hits: set[int]) -> dict[int, list[Passage]]:
    """Rewritten-sentence passages per source index.

    `covered` marks query words another tier already explains; `other_hits` are the
    sources the other tiers matched, which need no second sentence as corroboration.
    """
    q_sents = [s for s in sentences(query) if len(s.bag) >= MIN_CONTENT]
    if not q_sents or not sources:
        return {}
    s_sents = [(idx, s) for idx, src in sources for s in sentences(src, MAX_WINDOW)]
    if not s_sents:
        return {}

    df: Counter[str] = Counter()
    for s in q_sents:
        df.update(s.bag)
    for _, s in s_sents:
        df.update(s.bag)
    n = len(q_sents) + len(s_sents)
    idf = {w: math.log((n + 1) / (c + 0.5)) for w, c in df.items()}
    threshold = THRESHOLD + SEARCH_PENALTY * max(0.0, math.log10(len(s_sents) / 1000))

    # Only the query's words are worth indexing.
    q_words = set().union(*(s.bag for s in q_sents))
    postings: dict[str, list[int]] = defaultdict(list)
    for k, (_, s) in enumerate(s_sents):
        for w in s.bag & q_words:
            postings[w].append(k)

    hits: list[tuple[int, float, _Sent, _Sent]] = []  # (source, score, query sent, source sent)
    for q in q_sents:
        free = sum(1 for i in range(q.start, q.end) if not covered[i] and not query.excluded[i])
        if free < (q.end - q.start) * 0.5:
            continue  # mostly explained already, or quoted
        # Candidates share at least two of the sentence's rarest words.
        rare = sorted(q.bag, key=lambda w: df[w])[:LOOKUP_WORDS]
        counts: Counter[int] = Counter()
        for w in rare:
            counts.update(postings.get(w, ()))
        wq = sum(idf[w] for w in q.bag)
        best = (0.0, -1)
        for k, c in counts.items():
            if c < 2:
                continue
            s = s_sents[k][1]
            shared = q.bag & s.bag
            if len(shared) < MIN_SHARED:
                continue
            w_shared = sum(idf[w] for w in shared)
            contain = w_shared / wq  # how much of the query sentence the source has
            ws = sum(idf[w] for w in s.bag)
            back = w_shared / ws  # how much of the source sentence is in the query
            order = len(q.pairs & s.pairs) / max(1, len(q.pairs))
            score = 0.6 * contain + 0.15 * min(1.0, 2 * back) + 0.25 * min(1.0, 2 * order)
            if score > best[0]:
                best = (score, k)
        if best[0] >= threshold:
            idx, s = s_sents[best[1]]
            hits.append((idx, best[0], q, s))

    out: dict[int, list[Passage]] = defaultdict(list)
    by_src: dict[int, list] = defaultdict(list)
    for h in hits:
        by_src[h[0]].append(h)
    for idx, hs in by_src.items():
        ordered = _in_order(hs)
        for _, score, q, s in hs:
            if (id(q), id(s)) in ordered or idx in other_hits or score >= STRONG:
                out[idx].append(Passage(idx, "rewrite", q.start, q.end, s.start, s.end,
                                        len(q.bag & s.bag)))
    return dict(out)


def _in_order(hits: list) -> set:
    """The longest chain of hits whose source positions rise with the query positions
    (longest increasing subsequence, O(n log n))."""
    hs = sorted(hits, key=lambda h: h[2].start)
    tails: list[int] = []  # source start of the last hit of the best chain of each length
    tail_idx: list[int] = []
    prev = [-1] * len(hs)
    for k, h in enumerate(hs):
        pos = bisect.bisect_left(tails, h[3].start)
        if pos == len(tails):
            tails.append(h[3].start)
            tail_idx.append(k)
        else:
            tails[pos] = h[3].start
            tail_idx[pos] = k
        prev[k] = tail_idx[pos - 1] if pos else -1
    if len(tails) < 2:
        return set()
    out, k = set(), tail_idx[-1]
    while k >= 0:
        out.add((id(hs[k][2]), id(hs[k][3])))
        k = prev[k]
    return out
