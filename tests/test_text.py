"""Tokenization, normalization, fingerprinting and extraction."""

import random

import pytest
from docgen import make_docx, make_pdf

from plagcheck.extract import ExtractionError, collect, extract
from plagcheck.fingerprint import ngram_hashes, winnow
from plagcheck.normalize import stem, tokenize


def test_offsets_point_back_into_original_text():
    text = "Hello,  World! It's 2026."
    t = tokenize(text)
    assert t.words == ["hello", "world", "it", "s", "2026"]
    assert [text[a:b] for a, b in t.spans] == ["Hello", "World", "It", "s", "2026"]


def test_zero_width_and_homoglyph_tricks_are_undone_and_counted():
    clean = tokenize("particularly the risk of heat stroke")
    tricky = tokenize("partic​ularly the risk of heat strоke")  # ZWSP + Cyrillic o
    assert tricky.words == clean.words
    assert tricky.zero_width_chars == 1 and tricky.homoglyph_chars == 1


def test_real_cyrillic_text_is_left_alone():
    t = tokenize("Москва является столицей России")
    assert t.words[0] == "москва" and t.homoglyph_chars == 0


@pytest.mark.parametrize("a,b", [
    ("methods", "method"), ("studies", "study"), ("analysed", "analyzed"), ("analyses", "analyze"),
    ("planned", "plan"), ("running", "run"), ("organisation", "organization"),
    ("absorbed", "absorb"), ("releases", "release"), ("costs", "cost"), ("classes", "class"),
])
def test_light_stemming_equates_inflections(a, b):
    assert stem(a) == stem(b)


def test_stopwords_are_dropped_from_content_view():
    t = tokenize("The plants and the soil absorb the rainwater")
    assert t.content == [stem("plants"), "soil", "absorb", "rainwater"]
    assert [t.words[i] for i in t.content_idx] == ["plants", "soil", "absorb", "rainwater"]


def test_winnowing_guarantee():
    """Any shared run of n + w - 1 words must share at least one fingerprint."""
    rng = random.Random(7)
    vocab = [f"w{i}" for i in range(500)]
    n, w = 5, 4
    for _ in range(50):
        shared = rng.choices(vocab, k=n + w - 1)
        a = rng.choices(vocab, k=rng.randint(0, 60)) + shared + rng.choices(vocab, k=30)
        b = rng.choices(vocab, k=rng.randint(0, 60)) + shared + rng.choices(vocab, k=30)
        fa = {h for h, _ in winnow(ngram_hashes(a, n), w)}
        fb = {h for h, _ in winnow(ngram_hashes(b, n), w)}
        assert fa & fb


def test_winnow_small_inputs():
    assert winnow([], 4) == []
    assert winnow([5, 3, 9], 4) == [(3, 1)]


# ----------------------------------------------------------------- extraction


def test_docx_and_pdf_round_trip(tmp_path, essay_text):
    docx = extract(make_docx(tmp_path / "e.docx", essay_text))
    assert docx.text.startswith("Keeping Our Cities Cool")
    assert "​" in docx.text  # raw text kept; the tokenizer handles it

    pdf = extract(make_pdf(tmp_path / "e.pdf", "First line.\n\n" + "word " * 1000))
    assert pdf.pages == 2 and pdf.text.startswith("First line.")
    assert not pdf.warnings


def test_pdf_hyphenation_rejoined(tmp_path):
    doc = extract(make_pdf(tmp_path / "h.pdf", "an extraordi-\nnary result " * 20))
    assert "extraordinary" in doc.text


def test_scanned_pdf_warns(tmp_path):
    doc = extract(make_pdf(tmp_path / "scan.pdf", ""))
    assert any("OCR" in w for w in doc.warnings)


def test_html_and_odt(tmp_path):
    (tmp_path / "p.html").write_text(
        "<html><head><style>p{}</style><script>var x=1</script></head>"
        "<body><h1>Title</h1><p>Body &amp; text</p></body></html>", encoding="utf-8")
    assert extract(tmp_path / "p.html").text == "Title\n\nBody & text"

    import zipfile
    with zipfile.ZipFile(tmp_path / "d.odt", "w") as z:
        z.writestr("content.xml", '<office:document-content xmlns:office="urn:oasis:names:tc:'
                   'opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:'
                   'xmlns:text:1.0"><office:body><office:text><text:h>Heading</text:h>'
                   '<text:p>Para <text:span>one</text:span></text:p></office:text></office:body>'
                   '</office:document-content>')
    assert extract(tmp_path / "d.odt").text == "Heading\nPara one"


def test_errors_and_collection(tmp_path):
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "b.exe").write_bytes(b"MZ")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.md").write_text("# hi", encoding="cp1252")
    (tmp_path / "~$lock.docx").write_bytes(b"")
    files, skipped = collect([tmp_path, tmp_path / "a.txt", tmp_path / "missing.pdf"])
    assert [f.name for f in files] == ["a.txt", "c.md"]
    assert len(skipped) == 2
    with pytest.raises(ExtractionError):
        extract(tmp_path / "b.exe")
    (tmp_path / "bad.docx").write_bytes(b"not a zip")
    with pytest.raises(ExtractionError):
        extract(tmp_path / "bad.docx")
    (tmp_path / "w.txt").write_bytes("caf\xe9".encode("cp1252"))
    assert extract(tmp_path / "w.txt").text == "café"
