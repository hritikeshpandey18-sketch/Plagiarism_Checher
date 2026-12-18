"""The persistent corpus and the command-line interface, end to end."""

import json

import pytest
from docgen import make_docx

from plagcheck.cli import EXIT_THRESHOLD, main
from plagcheck.corpus import Corpus
from plagcheck.extract import from_text
from plagcheck.matcher import Config, prepare
from tests.conftest import SOURCES


def test_corpus_add_dedupe_candidates_remove(tmp_path, sources, essay_text):
    db = tmp_path / "c.db"
    with Corpus(db) as c:
        ids = [c.add(s) for s in sources]
        assert all(added for _, added in ids) and len(c) == 3
        assert c.add(sources[0]) == (ids[0][0], False)

        q = prepare(from_text("essay", essay_text), Config())
        cands = [c.load(i).name for i in c.candidates(q)]
        assert cands[0] == "urban_heat_islands.txt"
        assert "coffee_history.txt" not in cands

        assert c.load(ids[2][0]).text == sources[2].text
        assert c.remove(ids[2][0]) and len(c) == 2
        assert not c.remove(999)

    with pytest.raises(ValueError, match="settings"):
        Corpus(db, Config(ngram=6))


def test_cli_check_writes_reports_and_respects_threshold(tmp_path, essay_text, capsys):
    essay = make_docx(tmp_path / "essay.docx", essay_text)
    html, js = tmp_path / "r.html", tmp_path / "r.json"
    code = main(["check", str(essay), "--against", str(SOURCES), "--html", str(html),
                 "--json", str(js), "--no-color", "--fail-above", "40"])
    assert code == EXIT_THRESHOLD
    out = capsys.readouterr().out
    assert "Similarity" in out and "urban_heat_islands.txt" in out and "zero-width" in out

    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["level"] == "high" and data["sources"][0]["name"] == "urban_heat_islands.txt"
    p = data["passages"][0]
    a, b = p["document_chars"]
    assert len(p["document_text"]) == b - a

    page = html.read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "<mark class='exact'" in page
    assert "class='ex'" in page  # excluded quotation / references are shown greyed out
    assert "<script>var" not in page

    assert main(["check", str(essay), "--against", str(SOURCES), "--no-html",
                 "--no-color", "--fail-above", "90"]) == 0


def test_cli_corpus_and_compare(tmp_path, capsys):
    db = tmp_path / "corpus.db"
    assert main(["corpus", "add", str(db), str(SOURCES)]) == 0
    assert main(["corpus", "list", str(db)]) == 0
    assert "3 documents" in capsys.readouterr().out
    src = SOURCES / "green_roofs.txt"
    assert main(["check", str(src), "--corpus", str(db), "--no-html", "--no-color"]) == 0
    assert "not compared with itself" in capsys.readouterr().out

    resubmitted = tmp_path / "my_essay.txt"  # same text handed in under another name
    resubmitted.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["check", str(resubmitted), "--corpus", str(db), "--no-html", "--no-color"]) == 0
    assert "100%" in capsys.readouterr().out
    assert main(["compare", str(src), str(SOURCES / "coffee_history.txt"), "--no-html",
                 "--no-color"]) == 0
    assert "(none)" in capsys.readouterr().out


def test_cli_errors(tmp_path, capsys):
    assert main(["check", str(tmp_path / "missing.pdf"), "--against", str(SOURCES)]) == 1
    (tmp_path / "a.txt").write_text("some text here", encoding="utf-8")
    assert main(["check", str(tmp_path / "a.txt")]) == 1
    assert "nothing to check against" in capsys.readouterr().err
    assert main(["corpus", "list", str(tmp_path / "nope.db")]) == 1
    assert main(["cross", str(tmp_path / "a.txt")]) == 1
