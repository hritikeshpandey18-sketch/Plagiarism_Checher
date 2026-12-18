"""High-level checks: one document against sources, and all-pairs across a folder.

A document can be prose, source code or an image, and prose documents can contain images.
Text is compared word by word (code token by token) and images picture by picture; a
result carries both.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import combinations

from plagcheck.extract import Document
from plagcheck.fingerprint import winnow
from plagcheck.matcher import Config, Passage, Prepared, code_config, compare, prepare
from plagcheck.normalize import Tokens

KIND_ORDER = ("exact", "near", "paraphrase", "rewrite")
MIN_TEXT_WORDS = 30  # below this, a document is judged by its images (e.g. a photo's caption)

Progress = Callable[[str], None]


@dataclass
class SourceResult:
    index: int
    doc: Document
    words: int
    passages: list[Passage] = field(default_factory=list)
    share: float = 0.0  # query words attributed to this source / eligible query words
    overlap: float = 0.0  # query words this source matches, attributed or not
    source_coverage: float = 0.0  # share of the source's own words that were matched
    tokens: Tokens | None = None


@dataclass
class CheckResult:
    query: Prepared
    sources: list[SourceResult]
    owner: list[int]  # per query word: source index, -1 = original, -2 = excluded
    similarity: float  # text similarity
    by_kind: dict[str, float]
    eligible_words: int
    template_words: int = 0
    sources_checked: int = 0
    mode: str = "text"  # text | code
    images: list = field(default_factory=list)  # ImageMatch, best first
    query_images: list = field(default_factory=list)  # ImageFeatures of the query's images
    images_checked: int = 0  # source images compared
    image_docs: list[Document] = field(default_factory=list)  # ImageMatch.source_doc indexes this
    web_searched: bool = False  # sources were also looked up on the internet
    web_pages: int = 0
    coverage: list[str] | None = None  # what the internet search covered, in words

    @property
    def passages(self) -> list[Passage]:
        return sorted((p for s in self.sources for p in s.passages), key=lambda p: p.q_start)

    @property
    def has_text(self) -> bool:
        return self.eligible_words >= MIN_TEXT_WORDS or (
            self.eligible_words > 0 and not self.query_images)

    @property
    def image_similarity(self) -> float:
        """Share of the query's images that were found in a source."""
        if not self.query_images:
            return 0.0
        matched = {id(m.query) for m in self.images}
        return len(matched) / len(self.query_images)

    @property
    def best_image_matches(self) -> list:
        """The strongest match for each query image, in query order."""
        best: dict[int, object] = {}
        for m in self.images:
            if id(m.query) not in best:
                best[id(m.query)] = m
        return [best[id(q)] for q in self.query_images if id(q) in best]

    @property
    def overall(self) -> float:
        """The headline score. Text similarity; for a document that also has images, the
        share of its images found elsewhere if that is higher; for a picture, how closely
        it matches."""
        if self.has_text:
            return max(self.similarity, self.image_similarity)
        if self.query_images:
            best = self.best_image_matches
            return sum(m.score for m in best) / len(self.query_images) if best else 0.0
        return self.similarity

    @property
    def level(self) -> str:
        x = max(self.overall, self.image_similarity)
        if x >= 0.40:
            return "high"
        if x >= 0.15:
            return "moderate"
        if x > 0:
            return "low"
        return "none"

    @property
    def unit(self) -> str:
        return "tokens" if self.mode == "code" else "words"


def _template_mask(query: Prepared, templates: list[Document], cfg: Config) -> int:
    """Exclude text that also appears in the assignment template / provided material."""
    n = 0
    tcfg = Config(**{**cfg.__dict__, "paraphrase": False, "min_words": cfg.ngram})
    for t in templates:
        for p in compare(query, prepare(t, tcfg, exclusions=False), -1, tcfg):
            for i in range(p.q_start, p.q_end):
                if not query.excluded[i]:
                    query.excluded[i] = True
                    n += 1
    return n


def config_for(doc: Document, cfg: Config) -> Config:
    return code_config(cfg) if doc.kind == "code" else cfg


def check(
    query_doc: Document,
    sources: list[Document],
    cfg: Config | None = None,
    templates: list[Document] | None = None,
    query: Prepared | None = None,
    *,
    images: bool = True,
    progress: Progress | None = None,
) -> CheckResult:
    cfg = config_for(query_doc, cfg or Config())
    query = query or prepare(query_doc, cfg)
    template_words = _template_mask(query, templates or [], cfg)
    q_exact, q_fuzzy = set(query.exact_hashes), set(query.fuzzy_hashes)

    results: list[SourceResult] = []
    prepared: list[tuple[Document, Prepared]] = []  # for the sentence-level tier
    checked = 0
    if query.tokens.words:
        for k, doc in enumerate(sources):
            if doc.path and doc.path == query_doc.path:
                continue
            if not doc.text:
                continue
            checked += 1
            if progress and k % 25 == 0:
                progress(f"Comparing text with {doc.name} ({k + 1}/{len(sources)})")
            src = prepare(doc, cfg, exclusions=False)
            prepared.append((doc, src))
            if q_exact.isdisjoint(src.exact_hashes) and q_fuzzy.isdisjoint(src.fuzzy_hashes):
                continue  # nothing in common: skip the alignment
            sr = SourceResult(len(results), doc, len(src.tokens), tokens=src.tokens)
            sr.passages = compare(query, src, sr.index, cfg)
            if sr.passages:
                results.append(sr)
        if cfg.mode == "text" and cfg.rewrite and prepared:
            if progress:
                progress("Looking for reworded sentences")
            _add_rewrites(query, prepared, results)

    result = _score(query, results, template_words, checked)
    result.mode = cfg.mode
    if images and query_doc.images:
        _check_images(result, query_doc, sources, progress)
    return result


def _add_rewrites(query: Prepared, prepared: list[tuple[Document, Prepared]],
                  results: list[SourceResult]) -> None:
    """Run the sentence-level tier over every source and merge what it finds."""
    from plagcheck import rewrite

    by_doc = {id(r.doc): r for r in results}
    covered = [False] * len(query.tokens)
    for r in results:
        for p in r.passages:
            for i in range(p.q_start, p.q_end):
                covered[i] = True
    found = rewrite.find(query, list(enumerate(src for _, src in prepared)), covered,
                         {k for k, (doc, _) in enumerate(prepared) if id(doc) in by_doc})
    for k, passages in found.items():
        doc, src = prepared[k]
        sr = by_doc.get(id(doc))
        if sr is None:
            sr = SourceResult(len(results), doc, len(src.tokens), tokens=src.tokens)
            results.append(sr)
            by_doc[id(doc)] = sr
        for p in passages:
            p.source = sr.index
        sr.passages = sorted(sr.passages + passages, key=lambda p: p.q_start)


def _check_images(result: CheckResult, query_doc: Document, sources: list[Document],
                  progress: Progress | None) -> None:
    from plagcheck import images as im

    if progress:
        progress(f"Fingerprinting {len(query_doc.images)} image(s) in {query_doc.name}")
    q_feats = [f for f in (im.load(it) for it in query_doc.images) if f is not None]
    q_feats = _dedupe(q_feats)
    result.query_images = q_feats
    if not q_feats:
        return
    s_feats = []
    docs = [d for d in sources if d.images and not (d.path and d.path == query_doc.path)]
    for k, d in enumerate(docs):
        if progress and k % 10 == 0:
            progress(f"Fingerprinting images in {d.name} ({k + 1}/{len(docs)})")
        for it in d.images:
            f = im.load(it, k)
            if f is not None:
                s_feats.append(f)
    result.images_checked = len(s_feats)
    result.image_docs = docs
    if progress and s_feats:
        progress(f"Comparing {len(q_feats)} image(s) with {len(s_feats)} source image(s)")
    matches = im.match_all(q_feats, s_feats)
    for m in matches:
        m.source_doc = m.source.doc_index
    result.images = matches


def _dedupe(feats: list) -> list:
    """The same picture embedded twice in one document counts once."""
    seen, out = set(), []
    for f in feats:
        if f.item.sha256 not in seen:
            seen.add(f.item.sha256)
            out.append(f)
    return out


def _score(query: Prepared, results: list[SourceResult], template_words: int,
           checked: int) -> CheckResult:
    n = len(query.tokens)
    eligible = sum(1 for x in query.excluded if not x)
    owner = [-2 if query.excluded[i] else -1 for i in range(n)]
    owner_kind: dict[int, str] = {}

    # The longest passages claim words first, so each word is credited to one source.
    all_passages = sorted((p for r in results for p in r.passages),
                          key=lambda p: (-p.matched_words, KIND_ORDER.index(p.kind)))
    for p in all_passages:
        for i in range(p.q_start, p.q_end):
            if owner[i] == -1:
                owner[i] = p.source
                owner_kind[i] = p.kind

    denom = max(1, eligible)
    for r in results:
        r.share = sum(1 for o in owner if o == r.index) / denom
        matched = {i for p in r.passages for i in range(p.q_start, p.q_end) if owner[i] != -2}
        r.overlap = len(matched) / denom
        s_words = {i for p in r.passages for i in range(p.s_start, p.s_end)}
        r.source_coverage = len(s_words) / max(1, r.words)

    # Drop sources that lost all their words to better matches, then renumber.
    kept = sorted((r for r in results if r.share > 0), key=lambda r: -r.share)
    remap = {r.index: new for new, r in enumerate(kept)}
    for r in kept:
        r.index = remap[r.index]
        for p in r.passages:
            p.source = r.index
    owner = [remap.get(o, -1) if o >= 0 else o for o in owner]

    by_kind = Counter(owner_kind[i] for i, o in enumerate(owner) if o >= 0)
    copied = sum(1 for o in owner if o >= 0)
    return CheckResult(
        query=query,
        sources=kept,
        owner=owner,
        similarity=copied / denom,
        by_kind={k: by_kind.get(k, 0) / denom for k in KIND_ORDER},
        eligible_words=eligible,
        template_words=template_words,
        sources_checked=checked,
    )


# ------------------------------------------------------------------ cross-check


@dataclass
class PairResult:
    a: int
    b: int
    a_in_b: float  # share of a's words that match b
    b_in_a: float
    detail: CheckResult  # a checked against b
    images: list = field(default_factory=list)  # ImageMatch between a's and b's images

    @property
    def text_similarity(self) -> float:
        return max(self.a_in_b, self.b_in_a)

    @property
    def image_score(self) -> float:
        return max((m.score for m in self.images), default=0.0)

    @property
    def similarity(self) -> float:
        return max(self.text_similarity, self.image_score if self.images else 0.0)


@dataclass
class CrossResult:
    docs: list[Document]
    pairs: list[PairResult]
    shared_boilerplate_ngrams: int
    words: list[int]
    images: list[int] = field(default_factory=list)  # usable images per document


def cross_check(docs: list[Document], cfg: Config | None = None,
                templates: list[Document] | None = None,
                min_similarity: float = 0.0, *, images: bool = True,
                progress: Progress | None = None) -> CrossResult:
    """Compare every document with every other one (e.g. a class's submissions).

    Text that most documents share (a question sheet pasted into every answer) is detected
    automatically and ignored, so it does not make everyone look alike. Source code is
    compared with source code using code tokens; prose with prose.
    """
    cfg = cfg or Config()
    words = [0] * len(docs)
    pairs: dict[tuple[int, int], PairResult] = {}
    boiler_total = 0
    for mode_cfg, idx in ((code_config(cfg), [i for i, d in enumerate(docs) if d.kind == "code"]),
                          (cfg, [i for i, d in enumerate(docs) if d.kind != "code" and d.text])):
        if len(idx) < 2:
            for i in idx:
                words[i] = len(prepare(docs[i], mode_cfg).tokens)
            continue
        if progress:
            progress(f"Comparing the text of {len(idx)} {'code files' if mode_cfg.mode == 'code' else 'documents'}")
        group = [docs[i] for i in idx]
        group_pairs, boiler, group_words = _cross_text(group, mode_cfg, templates or [])
        boiler_total += boiler
        for k, i in enumerate(idx):
            words[i] = group_words[k]
        for p in group_pairs:
            a, b = idx[p.a], idx[p.b]
            pairs[(a, b)] = PairResult(a, b, p.a_in_b, p.b_in_a, p.detail)

    image_counts = [0] * len(docs)
    if images and sum(1 for d in docs if d.images) >= 2:
        from plagcheck import images as im

        feats_by_doc: list[list] = []
        for k, d in enumerate(docs):
            if progress and d.images:
                progress(f"Fingerprinting images in {d.name}")
            fs = _dedupe([f for f in (im.load(it, k) for it in d.images) if f is not None])
            feats_by_doc.append(fs)
            image_counts[k] = len(fs)
        with_images = [k for k, fs in enumerate(feats_by_doc) if fs]
        if progress:
            progress(f"Comparing the images of {len(with_images)} documents")
        for a, b in combinations(with_images, 2):
            ms = im.match_all(feats_by_doc[a], feats_by_doc[b])
            if not ms:
                continue
            for m in ms:
                m.source_doc = b
            if (a, b) not in pairs:
                detail = _score(prepare(docs[a], config_for(docs[a], cfg)), [], 0, 1)
                pairs[(a, b)] = PairResult(a, b, 0.0, 0.0, detail)
            pairs[(a, b)].images = ms

    out = [p for p in pairs.values() if p.similarity > min_similarity]
    out.sort(key=lambda p: -p.similarity)
    return CrossResult(docs, out, boiler_total, words, image_counts)


def _cross_text(docs: list[Document], cfg: Config, templates: list[Document]):
    prepared = [prepare(d, cfg) for d in docs]
    for p in prepared:
        _template_mask(p, templates, cfg)

    boilerplate: set[int] = set()
    if len(docs) >= 4:
        df = Counter(h for p in prepared for h in set(p.exact_hashes))
        limit = max(3, int(len(docs) * 0.5))
        boilerplate = {h for h, c in df.items() if c >= limit}
        if boilerplate:
            for p in prepared:
                for i, h in enumerate(p.exact_hashes):
                    if h in boilerplate:
                        for k in range(i, i + cfg.ngram):
                            p.excluded[k] = True

    # Candidate pairs: documents that share at least two winnowed fingerprints.
    inverted: dict[int, set[int]] = defaultdict(set)
    for d, p in enumerate(prepared):
        for h, _ in winnow(p.exact_hashes, 4) + winnow(p.fuzzy_hashes, 4):
            if h not in boilerplate:
                inverted[h].add(d)
    shared: Counter[tuple[int, int]] = Counter()
    for ds in inverted.values():
        if 1 < len(ds) <= max(2, len(docs) // 2 + 1):
            for a, b in combinations(sorted(ds), 2):
                shared[(a, b)] += 1

    pairs = []
    for (a, b), hits in shared.items():
        if hits < 2:
            continue
        ab = check(docs[a], [docs[b]], cfg, query=_fresh(prepared[a]), images=False)
        ba = check(docs[b], [docs[a]], cfg, query=_fresh(prepared[b]), images=False)
        if max(ab.similarity, ba.similarity) > 0:
            pairs.append(PairResult(a, b, ab.similarity, ba.similarity, ab))
    return pairs, len(boilerplate), [len(p.tokens) for p in prepared]


def _fresh(p: Prepared) -> Prepared:
    return Prepared(p.doc, p.tokens, list(p.excluded), p.exact_hashes, p.fuzzy_hashes)
