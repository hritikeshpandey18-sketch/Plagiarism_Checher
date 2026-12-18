"""Sentence-level rewrite detection, the accuracy benchmark, and Wikipedia search (faked)."""

import hashlib
import io
import zipfile

import pytest

from plagcheck import benchmark, rewrite
from plagcheck import websearch as ws
from plagcheck.cli import main
from plagcheck.engine import check
from plagcheck.extract import from_text
from plagcheck.matcher import Config

SOURCE = (
    "In object-oriented programming, inheritance is a way to form new classes using classes "
    "that have already been defined. The inheritance concept was invented in 1967 for Simula. "
    "The new classes, known as derived classes, take over attributes and behaviour of the "
    "pre-existing classes, which are referred to as base classes. It is intended to help reuse "
    "existing code with little or no modification. Inheritance provides support for "
    "representation by categorization in computer languages, which is crucial to human learning "
    "by means of generalization and cognitive economy."
)
# Same ideas, same order, own words: few runs of shared words survive.
REWRITE = (
    "Inheritance in object oriented programming lets programmers build new classes out of "
    "classes defined earlier. Simula introduced the inheritance concept back in 1967. "
    "Derived classes, as the new ones are called, take on the behaviour and attributes of the "
    "existing base classes. The aim is to reuse existing code with little modification. "
    "Inheritance also supports categorization in computer languages, mirroring human learning "
    "through generalization and cognitive economy."
)
# Same topic, written independently.
OWN = (
    "When I first learned Java, inheritance confused me. My teacher drew animals on the board: "
    "a dog and a cat both extend an animal and can override its speak method. Later I found "
    "that composition is often a cleaner design than deep class hierarchies, and our project "
    "used interfaces for most of its plug-in system."
)


def test_rewrite_tier_finds_heavy_rewording():
    src = from_text("wiki.txt", SOURCE)
    with_tier = check(from_text("essay.txt", REWRITE), [src], images=False)
    without = check(from_text("essay.txt", REWRITE), [src], Config(rewrite=False), images=False)
    assert with_tier.by_kind["rewrite"] > 0.3
    assert with_tier.similarity > without.similarity + 0.3
    assert with_tier.sources[0].doc.name == "wiki.txt"
    kinds = {p.kind for p in with_tier.passages}
    assert "rewrite" in kinds


def test_rewrite_tier_ignores_independent_text_on_the_same_topic():
    r = check(from_text("own.txt", OWN), [from_text("wiki.txt", SOURCE)], images=False)
    assert r.similarity == 0


def test_rewrite_tier_is_off_for_code():
    code = from_text("a.py", "def f(x):\n    return x + 1\n", kind="code")
    r = check(code, [from_text("b.py", "def g(y):\n    return y * 2\n", kind="code")],
              images=False)
    assert r.mode == "code" and r.by_kind.get("rewrite", 0) == 0


def test_in_order_keeps_the_longest_rising_chain():
    class S:
        def __init__(self, start):
            self.start = start

    q = [S(i) for i in range(5)]
    s = [S(x) for x in (10, 20, 5, 30, 40)]
    hits = [(0, 1.0, q[i], s[i]) for i in range(5)]
    chain = rewrite._in_order(hits)
    assert chain == {(id(q[i]), id(s[i])) for i in (0, 1, 3, 4)}
    assert rewrite._in_order(hits[:1]) == set()


# ------------------------------------------------------------------ benchmark

ANSWERS = {
    "cut": SOURCE[:420],
    "light": SOURCE[:420].replace("a way to form", "how we create").replace("1967", "the 1960s"),
    "heavy": REWRITE,
    "non": OWN,
}


def _corpus(folder):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "orig_taska.txt").write_text(SOURCE, encoding="utf-8")
    rows = ["File,Task,Category", "orig_taska.txt,a,orig"]
    for cat, text in ANSWERS.items():
        (folder / f"g0p{cat}_taska.txt").write_text(text, encoding="utf-8")
        rows.append(f"g0p{cat}_taska.txt,a,{cat}")
    (folder / "file_information.csv").write_text("\n".join(rows), encoding="utf-8")
    return folder


def test_benchmark_scores_and_metrics(tmp_path):
    res = benchmark.run(_corpus(tmp_path / "c"))
    by = {i.category: i.score for i in res.items}
    assert by["cut"] > 0.9 and by["non"] == 0 and by["heavy"] > 0.2
    m = res.metrics
    assert m["auc"] == 1.0 and m["flagged"]["fp"] == 0 and m["flagged"]["recall"] == 1.0
    assert m["source_traced"] == {"traced": 3, "of": 3}
    assert {r.name for r in res.robustness} >= {"verbatim", "homoglyphs", "half-copied"}
    assert all(r.passed == len(r.scores) for r in res.robustness)
    text = benchmark.summary(res)
    assert "ROC AUC" in text and "copy-paste" in text


def test_benchmark_download_checks_the_pinned_hash(monkeypatch, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("data/file_information.csv", "File,Task,Category\n")
    body = buf.getvalue()

    class Resp:
        content = body

        def raise_for_status(self):
            pass

    import httpx

    monkeypatch.setattr(httpx, "get", lambda *a, **k: Resp())
    with pytest.raises(RuntimeError, match="pinned hash"):
        benchmark.download(tmp_path / "bad")
    monkeypatch.setattr(benchmark, "CORPUS_SHA256", hashlib.sha256(body).hexdigest())
    out = benchmark.download(tmp_path / "good")
    assert (out / "file_information.csv").exists()


def test_cli_benchmark(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLAGCHECK_HOME", str(tmp_path / "home"))
    assert main(["benchmark", "--data", str(_corpus(tmp_path / "c")),
                 "--json", str(tmp_path / "b.json")]) == 0
    assert "ROC AUC" in capsys.readouterr().out
    assert (tmp_path / "home" / "benchmark.json").exists() and (tmp_path / "b.json").exists()
    assert main(["benchmark", "--data", str(tmp_path / "nothing")]) == 2


def test_app_runs_and_shows_the_benchmark(tmp_path, monkeypatch):
    import time

    from fastapi.testclient import TestClient

    from plagcheck.web.app import create_app

    corpus = _corpus(tmp_path / "c")
    monkeypatch.setattr(benchmark, "download", lambda dest=None: corpus)
    with TestClient(create_app(tmp_path / "data")) as client:
        assert client.get("/api/benchmark").json() == {"available": False}
        job = client.post("/api/benchmark").json()
        for _ in range(200):
            job = client.get(f"/api/jobs/{job['id']}").json()
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert job["status"] == "done", job
        latest = client.get("/api/benchmark").json()
        assert latest["available"] and latest["metrics"]["auc"] == 1.0
        assert "Accuracy" in client.get("/").text


# ------------------------------------------------------------------ Wikipedia


class FakeWiki:
    def __init__(self):
        self.agents = []

    def get(self, url, headers=None, params=None):
        self.agents.append(headers["User-Agent"])
        outer = self

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                if params.get("list") == "search":
                    assert params["srsearch"].startswith('"')
                    return {"query": {"search": [{"title": "Inheritance (OOP)"}]}}
                return {"query": {"pages": [{"extract": SOURCE}]}}

        return R()


def test_wikipedia_search_identifies_itself_and_returns_article_text():
    fake = FakeWiki()
    hits = ws._wikipedia(fake, "inheritance is a way to form new classes", "me@example.org")
    assert len(hits) == 1
    assert hits[0].url == "https://en.wikipedia.org/wiki/Inheritance_(OOP)"
    assert hits[0].text == SOURCE
    assert all("me@example.org" in a for a in fake.agents)


def test_wikipedia_needs_a_contact(monkeypatch):
    for v in ("BRAVE_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CSE_ID", "PLAGCHECK_CONTACT"):
        monkeypatch.delenv(v, raising=False)
    assert "wikipedia" not in ws.SearchKeys.from_env().providers()
    monkeypatch.setenv("PLAGCHECK_CONTACT", "me@example.org")
    assert ws.SearchKeys.from_env().providers() == ["wikipedia", "openalex"]


def test_settings_store_contact_and_reject_non_emails(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from plagcheck.web.app import create_app

    monkeypatch.delenv("PLAGCHECK_CONTACT", raising=False)
    with TestClient(create_app(tmp_path / "data")) as client:
        assert client.post("/api/settings", data={"contact": "not an email"}).status_code == 400
        r = client.post("/api/settings", data={"contact": "me@example.org"}).json()
        assert r["contact"] == "me@example.org" and "wikipedia" in r["providers"]


def test_fully_disguised_english_is_repaired_but_real_cyrillic_and_greek_are_not():
    from plagcheck.normalize import tokenize

    swap = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р",
                          "c": "с", "x": "х", "y": "у"})
    t = tokenize("The quick brown fox jumps over the lazy dog".translate(swap))
    assert t.words == "the quick brown fox jumps over the lazy dog".split()
    assert t.homoglyph_chars > 10
    russian = tokenize("Привет, как дела? Это обычный русский текст о погоде.")
    assert russian.homoglyph_chars == 0 and russian.words[0] == "привет"
    greek = tokenize("Η γρήγορη καφέ αλεπού πηδάει πάνω από τον τεμπέλη σκύλο")
    assert greek.homoglyph_chars == 0
