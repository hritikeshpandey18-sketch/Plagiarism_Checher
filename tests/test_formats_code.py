"""More file formats, and plagiarism in source code."""

import json
import zipfile
from pathlib import Path

import pytest
from docgen import make_pptx, make_rtf, make_xlsx

from plagcheck.codetok import tokenize_code
from plagcheck.engine import check, cross_check
from plagcheck.extract import ExtractionError, collect, extract, from_text

CODE = Path(__file__).resolve().parent.parent / "samples" / "code"


def test_office_and_rtf_extraction(tmp_path, essay_text):
    p = extract(make_pptx(tmp_path / "deck.pptx", ["Title slide", "Point one\nPoint two"]))
    assert p.text == "Title slide\n\nPoint one\nPoint two" and p.pages == 2
    x = extract(make_xlsx(tmp_path / "sheet.xlsx", [["Name", "Mark"], ["Ann", "93"]]))
    assert x.text == "Name Mark\nAnn 93"
    r = extract(make_rtf(tmp_path / "essay.rtf", "Café, {braces} and \\ a backslash\nLine two"))
    assert r.text == "Café, {braces} and \\ a backslash\nLine two"
    assert "Hidden title" not in r.text


def test_epub_follows_the_spine(tmp_path):
    path = tmp_path / "book.epub"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<container><rootfiles><rootfile full-path="OEBPS/c.opf"/></rootfiles></container>')
        z.writestr("OEBPS/c.opf", '<package><manifest><item id="a" href="ch2.xhtml"/>'
                                  '<item id="b" href="ch1.xhtml"/></manifest>'
                                  '<spine><itemref idref="b"/><itemref idref="a"/></spine></package>')
        z.writestr("OEBPS/ch1.xhtml", "<html><body><p>First chapter.</p></body></html>")
        z.writestr("OEBPS/ch2.xhtml", "<html><body><p>Second chapter.</p></body></html>")
    assert extract(path).text == "First chapter.\n\nSecond chapter."


def test_unsupported_and_collect_skips_junk(tmp_path):
    (tmp_path / "a.exe").write_bytes(b"MZ")
    with pytest.raises(ExtractionError, match="unsupported"):
        extract(tmp_path / "a.exe")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "x.py").write_text("x = 1")
    (tmp_path / "ok.py").write_text("x = 1")
    files, skipped = collect([tmp_path])
    assert [f.name for f in files] == ["ok.py"] and len(skipped) == 1


def test_code_tokens_ignore_comments_and_layout():
    a = tokenize_code("def f(x):\n    # add one\n    return x + 1  # done\n", "py")
    b = tokenize_code("def f(x): return x+1", "py")
    assert a.words == b.words == ["def", "f", "(", "x", ")", ":", "return", "x", "+", "1"]
    c = tokenize_code("int total = count /* sum */ + 1; // end", "c")
    assert c.words == ["int", "total", "=", "count", "+", "1", ";"]
    assert c.content == ["int", "V", "=", "V", "+", "N", ";"]
    assert tokenize_code('s = "# not a comment"', "py").content == ["V", "=", "S"]


def test_renamed_copy_is_found_and_independent_solution_is_not():
    docs = [extract(p) for p in sorted(CODE.glob("*.py"))]
    names = [d.name for d in docs]
    assert all(d.kind == "code" for d in docs)
    cr = cross_check(docs)
    found = {(cr.docs[p.a].name, cr.docs[p.b].name): p for p in cr.pairs}
    pair = found[("alice_inventory.py", "bob_inventory.py")]
    assert pair.similarity > 0.85
    assert {p.kind for p in pair.detail.passages} == {"paraphrase"}  # identifiers renamed
    assert not any("carol_inventory.py" in k for k in found), names
    assert 0.1 < found[("alice_inventory.py", "dev_inventory.py")].similarity < 0.5


def test_verbatim_code_and_starter_code_template():
    alice = extract(CODE / "alice_inventory.py")
    copied = from_text("copy.py", alice.text.replace("Assignment 4", "My work"), kind="code")
    r = check(copied, [alice])
    assert r.mode == "code" and r.unit == "tokens" and r.similarity > 0.95
    assert r.by_kind["exact"] > 0.95
    # Starter code handed out to everyone is not plagiarism.
    starter = from_text("starter.py", alice.text, kind="code")
    assert check(copied, [alice], templates=[starter]).similarity == 0


def test_notebook_code_cells(tmp_path):
    nb = {"cells": [{"cell_type": "markdown", "source": ["# Title"]},
                    {"cell_type": "code", "source": ["x = 1\n", "print(x)"]}]}
    (tmp_path / "n.ipynb").write_text(json.dumps(nb), encoding="utf-8")
    d = extract(tmp_path / "n.ipynb")
    assert d.kind == "code" and d.text == "x = 1\nprint(x)"
