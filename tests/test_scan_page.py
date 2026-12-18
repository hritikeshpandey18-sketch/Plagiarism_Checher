"""The scan page: writing checks, match ranges for highlighting, file-to-text extraction."""

import time

from fastapi.testclient import TestClient

from plagcheck import writing
from plagcheck.web.app import create_app

SOURCE = ("Coral reefs cover less than one percent of the ocean floor yet support about a quarter "
          "of all marine species, providing food, coastal protection and income for hundreds of "
          "millions of people living in tropical coastal communities.")
OWN = "My grandmother lived by the sea and every summer we walked along the shore. "


def _issues(text, cat):
    return [text[i["start"]:i["end"]] for i in writing.analyze(text)["issues"]
            if i["category"] == cat]


def test_grammar_rules():
    t = "i saw a apple and an hour later a university called. the the end. this is an unique idea."
    g = _issues(t, "grammar")
    assert "i" in g and "a" in g and "the the" in g
    assert "an" in g  # "an unique"
    assert "this" in g  # sentence start
    assert writing.analyze("An hour passed. A university called. An FBI agent came.")["counts"]["grammar"] == 0


def test_punctuation_conciseness_and_readability():
    t = 'We met , then left.It rained!!! In order to win (we tried.'
    p = _issues(t, "punctuation")
    assert " ," in p and "." in p and "!!!" in p and "(" in p
    assert _issues(t, "conciseness") == ["In order to"]
    long = " ".join(["word"] * 40) + "."
    assert writing.analyze(long)["counts"]["readability"] == 1
    r = writing.readability("The cat sat on the mat. It was happy.")
    assert r["score"] > 80 and r["sentences"] == 2


def test_spelling_when_available():
    r = writing.analyze("We will recieve the results tomorrow.")
    if r["spelling_available"]:
        sp = [i for i in r["issues"] if i["category"] == "spelling"]
        assert sp and sp[0]["suggestion"] == "receive"
    else:
        assert r["counts"]["spelling"] == 0


def _wait(client, job):
    for _ in range(400):
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.05)
        job = client.get(f"/api/jobs/{job['id']}").json()
    return job


def test_scan_returns_highlight_ranges_and_source_text(tmp_path):
    text = OWN + SOURCE + " That is why I want to study them."
    with TestClient(create_app(tmp_path / "data")) as client:
        job = client.post("/api/check", data={"text": text, "use_library": "false"},
                          files=[("sources", ("reef.txt", SOURCE.encode(), "text/plain"))]).json()
        r = _wait(client, job)["result"]
        assert r["text"] == text
        assert r["sources"][0]["name"] == "reef.txt" and r["sources"][0]["url"] == ""
        m = r["matches"][0]
        assert text[m["start"]:m["end"]].startswith("Coral reefs cover")
        assert m["end"] <= len(OWN) + len(SOURCE) + 1
        assert m["source_text"].startswith("Coral reefs cover") and m["source"] == 0
        w = client.post("/api/writing", data={"text": text}).json()
        assert set(w["counts"]) == set(writing.CATEGORIES)


def test_extract_endpoint(tmp_path):
    with TestClient(create_app(tmp_path / "data")) as client:
        r = client.post("/api/extract", files={"file": ("essay.txt", SOURCE.encode(), "text/plain")})
        assert r.status_code == 200 and r.json()["text"].startswith("Coral reefs")
        bad = client.post("/api/extract", files={"file": ("x.xyz", b"data", "application/x")})
        assert bad.status_code == 400
        page = client.get("/").text
        assert 'id="tab-scan"' in page and "Scan for plagiarism" in page
