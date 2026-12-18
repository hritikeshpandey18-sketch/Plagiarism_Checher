"""Measure detection accuracy on a public, labelled plagiarism corpus.

Corpus: Clough & Stevenson (2011), "Developing a corpus of plagiarised short answers",
Language Resources and Evaluation 45(1). 95 short answers to five computer-science
questions, each labelled by how it was written from a Wikipedia article:

    cut    copied and pasted from the article
    light  copied, then lightly edited
    heavy  rewritten in the writer's own words, using the article
    non    written without the article (from textbooks and lecture notes)

Every answer is checked against all five articles, the way a real check runs against
a library. A good checker scores cut > light > heavy > non, with non close to zero.

A second, synthetic suite applies the tricks people use to fool checkers (shuffled
sentences, look-alike letters, invisible characters, deleted words, swapped synonyms)
to the five articles and checks that each disguised copy is still traced to its source.

Both suites are deterministic: the same version and settings give the same numbers.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import random
import time
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from plagcheck import __version__
from plagcheck.engine import check
from plagcheck.extract import from_text
from plagcheck.matcher import Config

# A copy of the corpus as distributed for Udacity's plagiarism-detection course; the
# original host (ir.shef.ac.uk) no longer resolves. Pinned by hash.
CORPUS_URL = ("https://s3.amazonaws.com/video.udacity-data.com/topher/2019/January/"
              "5c4147f9_data/data.zip")
CORPUS_SHA256 = "28a7b734b5b2d85a27c85c5da0885250831bfc6975902bc2b9c270cd21fb9ad3"
CITATION = ("Clough, P. and Stevenson, M. (2011). Developing a corpus of plagiarised short "
            "answers. Language Resources and Evaluation, 45(1), 5-24.")
CATEGORIES = ("cut", "light", "heavy", "non")
CALIBRATION_TOLERANCE = 0.10
# Answers whose label does not match the five articles: checked by hand.
LABEL_NOTES = {
    "g2pE_taskc.txt": "copied from the Wikipedia article on information retrieval, which is "
                      "not one of the five sources",
    "g4pD_taskb.txt": "copied from a PageRank explanation that is not one of the five sources",
}
FLAG_AT = 0.15  # the app's "moderate" level: what a reviewer would act on

Progress = Callable[[str], None]


def default_dir() -> Path:
    base = Path(os.environ.get("PLAGCHECK_HOME") or Path.home() / ".plagcheck")
    return base / "datasets" / "clough-stevenson"


def download(dest: Path | None = None) -> Path:
    """Fetch the corpus once, verify it and unpack it. Returns the folder of .txt files."""
    import httpx

    from plagcheck.websearch import USER_AGENT

    dest = dest or default_dir()
    if (dest / "file_information.csv").exists():
        return dest
    r = httpx.get(CORPUS_URL, headers={"User-Agent": USER_AGENT}, timeout=60,
                  follow_redirects=True)
    r.raise_for_status()
    digest = hashlib.sha256(r.content).hexdigest()
    if digest != CORPUS_SHA256:
        raise RuntimeError(f"corpus download does not match the pinned hash ({digest[:12]}...)")
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for info in z.infolist():
            name = Path(info.filename).name
            if info.filename.startswith("data/") and name and not name.startswith("."):
                (dest / name).write_bytes(z.read(info))
    return dest


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")


@dataclass
class Item:
    file: str
    task: str
    category: str
    score: float = 0.0
    top_source: str = ""
    by_kind: dict = field(default_factory=dict)


@dataclass
class Robust:
    name: str
    description: str
    expect: float  # minimum score to pass
    scores: list[float] = field(default_factory=list)
    traced: int = 0  # how many were attributed to the right article
    passed: int = 0
    targets: list[float] = field(default_factory=list)  # true copied share, where known


@dataclass
class Results:
    version: str
    settings: dict
    corpus: str
    items: list[Item]
    robustness: list[Robust]
    seconds: float
    created: float = field(default_factory=time.time)
    metrics: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return asdict(self)


def _auc(pos: list[float], neg: list[float]) -> float:
    if not pos or not neg:
        return 0.0
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def _at(items: list[Item], t: float, strict: bool) -> dict:
    """Binary metrics when "plagiarised" means a score of at least t (above t if strict)."""
    flag = (lambda s: s > t) if strict else (lambda s: s >= t)
    tp = sum(1 for i in items if i.category != "non" and flag(i.score))
    fn = sum(1 for i in items if i.category != "non" and not flag(i.score))
    fp = sum(1 for i in items if i.category == "non" and flag(i.score))
    tn = sum(1 for i in items if i.category == "non" and not flag(i.score))
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"threshold": t, "tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
            "accuracy": round((tp + tn) / max(1, len(items)), 4),
            "false_positive_rate": round(fp / max(1, fp + tn), 4)}


def compute_metrics(items: list[Item], robustness: list[Robust]) -> dict:
    by_cat = {}
    for c in CATEGORIES:
        v = sorted(i.score for i in items if i.category == c)
        if v:
            by_cat[c] = {"n": len(v), "mean": round(sum(v) / len(v), 4), "min": round(v[0], 4),
                         "median": round(v[len(v) // 2], 4), "max": round(v[-1], 4)}
    pos = [i.score for i in items if i.category != "non"]
    neg = [i.score for i in items if i.category == "non"]
    # Ranking the three kinds of copying: each should score above the next.
    order = {f"{a}>{b}": round(_auc([i.score for i in items if i.category == a],
                                    [i.score for i in items if i.category == b]), 4)
             for a, b in (("cut", "heavy"), ("light", "heavy"), ("heavy", "non"))}
    plag = [i for i in items if i.category != "non" and i.top_source]
    traced = sum(1 for i in plag if i.top_source == f"orig_task{i.task}.txt")
    return {
        "categories": by_cat,
        "auc": round(_auc(pos, neg), 4),
        "ranking_auc": order,
        "any_match": _at(items, 0.0, strict=True),
        "flagged": _at(items, FLAG_AT, strict=False),
        "source_traced": {"traced": traced, "of": len(plag)},
        "robustness_passed": {"passed": sum(r.passed for r in robustness),
                              "of": sum(len(r.scores) for r in robustness)},
    }


# ------------------------------------------------------------------ robustness suite

_HOMO = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х"})
_SYN = {
    "use": "utilise", "used": "utilised", "uses": "utilises", "method": "technique",
    "methods": "techniques", "large": "big", "small": "little", "important": "significant",
    "show": "demonstrate", "shows": "demonstrates", "find": "discover", "help": "assist",
    "begin": "commence", "start": "commence", "often": "frequently", "many": "numerous",
    "also": "additionally", "however": "nevertheless", "because": "since", "get": "obtain",
    "make": "create", "makes": "creates", "called": "termed", "known": "recognised",
    "problem": "issue", "problems": "issues", "way": "manner", "new": "novel",
    "number": "quantity", "different": "distinct", "example": "instance", "simple": "basic",
    "each": "every", "give": "provide", "gives": "provides", "need": "require",
    "needs": "requires", "allows": "permits", "allow": "permit", "main": "principal",
}


def _sentences(text: str) -> list[str]:
    import re

    return [s for s in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ")) if s.strip()]


def _shuffle(text: str, rng: random.Random) -> str:
    s = _sentences(text)
    rng.shuffle(s)
    return " ".join(s)


def _homoglyphs(text: str, rng: random.Random) -> str:
    return "".join(c.translate(_HOMO) if rng.random() < 0.5 else c for c in text)


def _zero_width(text: str, rng: random.Random) -> str:
    return " ".join(w[: len(w) // 2] + "​" + w[len(w) // 2:] if len(w) > 3 else w
                    for w in text.split(" "))


def _drop_words(text: str, rng: random.Random) -> str:
    return " ".join(w for k, w in enumerate(text.split()) if k % 6 != 5)


def _synonyms(text: str, rng: random.Random) -> str:
    out = []
    for w in text.split():
        core = w.strip(".,;:()\"'").lower()
        out.append(w.replace(core, _SYN[core]) if core in _SYN and w.islower() else w)
    return " ".join(out)


def _half(text: str, rng: random.Random, filler: str = "") -> str:
    s = _sentences(text)
    return " ".join(s[: max(1, len(s) // 2)]) + "\n\n" + filler


TRANSFORMS = [
    ("verbatim", "copied unchanged", lambda t, r, f: t, 0.90),
    ("shuffled", "sentences put in a random order", lambda t, r, f: _shuffle(t, r), 0.80),
    ("homoglyphs", "half the letters swapped for Cyrillic look-alikes",
     lambda t, r, f: _homoglyphs(t, r), 0.90),
    ("zero-width", "an invisible character inside every word",
     lambda t, r, f: _zero_width(t, r), 0.90),
    ("dropped-words", "every sixth word deleted", lambda t, r, f: _drop_words(t, r), 0.50),
    ("synonyms", "common words swapped for synonyms", lambda t, r, f: _synonyms(t, r), 0.50),
    ("half-copied", "first half of the article followed by an original answer; the score "
     "must be within 10 points of the share really copied", lambda t, r, f: _half(t, r, f), 0.0),
]


def _robustness(sources: dict[str, str], fillers: dict[str, str], cfg: Config,
                progress: Progress | None) -> list[Robust]:
    docs = [from_text(name, text) for name, text in sources.items()]
    out = []
    for name, desc, fn, expect in TRANSFORMS:
        r = Robust(name, desc, expect)
        for k, (src_name, text) in enumerate(sources.items()):
            rng = random.Random(f"{name}:{k}")  # deterministic
            q = from_text(f"{name}-{k}.txt", fn(text, rng, fillers.get(src_name, "")))
            res = check(q, docs, cfg, images=False)
            r.scores.append(round(res.similarity, 4))
            ok_src = bool(res.sources) and res.sources[0].doc.name == src_name
            r.traced += ok_src
            if name == "half-copied":
                # Calibration: the score should be the share of words actually copied.
                # Quotations are excluded from the score, so leave them out of the truth too.
                cut = len(_half(text, rng).rstrip())
                tk, ex = res.query.tokens, res.query.excluded
                copied = sum(1 for k2, (a, _) in enumerate(tk.spans) if a < cut and not ex[k2])
                truth = copied / max(1, res.eligible_words)
                r.targets.append(round(truth, 4))
                r.passed += ok_src and abs(res.similarity - truth) <= CALIBRATION_TOLERANCE
            else:
                r.passed += ok_src and res.similarity >= expect
        out.append(r)
        if progress:
            progress(f"Robustness: {name} {r.passed}/{len(r.scores)}")
    return out


# ------------------------------------------------------------------ run


def run(data_dir: Path | None = None, cfg: Config | None = None,
        progress: Progress | None = None) -> Results:
    cfg = cfg or Config()
    t0 = time.time()
    if data_dir is None:
        if progress:
            progress("Downloading the Clough & Stevenson corpus (115 KB, once)")
        data_dir = download()
    rows = list(csv.DictReader(io.StringIO(_read(data_dir / "file_information.csv"))))
    tasks = sorted({r["Task"] for r in rows})
    sources = {f"orig_task{t}.txt": _read(data_dir / f"orig_task{t}.txt") for t in tasks}
    src_docs = [from_text(n, t) for n, t in sources.items()]

    items = []
    answers = [r for r in rows if r["Category"] in CATEGORIES]
    for k, r in enumerate(answers):
        if progress and k % 10 == 0:
            progress(f"Checking answer {k + 1}/{len(answers)}")
        q = from_text(r["File"], _read(data_dir / r["File"]))
        res = check(q, src_docs, cfg, images=False)
        items.append(Item(r["File"], r["Task"], r["Category"], round(res.similarity, 4),
                          res.sources[0].doc.name if res.sources else "",
                          {k2: round(v, 4) for k2, v in res.by_kind.items() if v}))

    # Original answers to *other* questions serve as the original half of mixed texts.
    fillers = {}
    for t in tasks:
        other = next((r for r in answers if r["Category"] == "non" and r["Task"] != t), None)
        if other:
            fillers[f"orig_task{t}.txt"] = _read(data_dir / other["File"])
    robust = _robustness(sources, fillers, cfg, progress)

    res = Results(__version__, {k: v for k, v in asdict(cfg).items()}, CITATION, items, robust,
                  round(time.time() - t0, 2))
    res.metrics = compute_metrics(items, robust)
    return res


def save(res: Results, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res.to_json(), indent=1), encoding="utf-8")


def summary(res: Results) -> str:
    m = res.metrics
    lines = [f"plagcheck {res.version} accuracy benchmark ({res.seconds:.1f} s)",
             f"Corpus: {res.corpus}", "",
             "Score by how the answer was written (higher = more copied):"]
    names = {"cut": "copy-paste", "light": "light edit", "heavy": "heavy rewrite",
             "non": "original"}
    for c, v in m["categories"].items():
        lines.append(f"  {names[c]:<14} n={v['n']:<3} mean {v['mean']:6.1%}   "
                     f"median {v['median']:6.1%}   min {v['min']:6.1%}   max {v['max']:6.1%}")
    f, a = m["flagged"], m["any_match"]
    lines += ["",
              f"Separating plagiarised from original (ROC AUC): {m['auc']:.3f}",
              f"Flagged at >= {FLAG_AT:.0%}:  precision {f['precision']:.1%}  recall "
              f"{f['recall']:.1%}  F1 {f['f1']:.3f}  false positives {f['fp']}/{f['fp'] + f['tn']}",
              f"Any match:       precision {a['precision']:.1%}  recall {a['recall']:.1%}  "
              f"F1 {a['f1']:.3f}  false positives {a['fp']}/{a['fp'] + a['tn']}",
              f"Right source named for {m['source_traced']['traced']}/"
              f"{m['source_traced']['of']} detected copies", "",
              "Disguised copies (synthetic suite):"]
    for r in res.robustness:
        need = (f"within {CALIBRATION_TOLERANCE:.0%} of true share" if r.targets
                else f"need >= {r.expect:.0%}")
        got = " ".join(f"{s:.0%}" + (f"/{t:.0%}" if r.targets else "")
                       for s, t in zip(r.scores, r.targets or r.scores))
        lines.append(f"  {r.name:<14} {r.passed}/{len(r.scores)} pass ({need})  {got}")
    misses = [i for i in res.items if i.category in ("cut", "light") and i.score < FLAG_AT]
    if misses:
        lines += ["", "Copied answers scoring below the flag level:"]
        lines += [f"  {i.file} ({i.category}) {i.score:.1%}"
                  + (f"  note: {LABEL_NOTES[i.file]}" if i.file in LABEL_NOTES else "")
                  for i in misses]
    return "\n".join(lines)
