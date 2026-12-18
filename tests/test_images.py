"""Image plagiarism: edited copies are found, different pictures are not."""

import pytest
from imggen import collage, edits, encode, scene

from plagcheck import images as I
from plagcheck.engine import check, cross_check
from plagcheck.extract import ImageItem, extract, from_image


def feat(im, name="x", fmt="PNG", **kw):
    return I.load(ImageItem(name, encode(im, fmt, **kw)))


@pytest.fixture(scope="module")
def original():
    return scene(1)


@pytest.fixture(scope="module")
def orig_feat(original):
    return feat(original, "original")


@pytest.mark.parametrize("edit,verdict,words", [
    ("resized_jpeg", "near-duplicate", "resized"),
    ("brighter", "near-duplicate", "brightness"),
    ("grayscale", "near-duplicate", "greyscale"),
    ("mirrored", "transformed", "mirrored"),
    ("rotated90", "transformed", "rotated 90°"),
    ("cropped", "partial copy", "region"),
    ("rotated15", "partial copy", "rotated 15°"),
])
def test_edited_copies_are_found_both_ways(original, orig_feat, edit, verdict, words):
    im = edits(original)[edit]
    copy = feat(im, edit, "JPEG", quality=60) if "jpeg" in edit else feat(im, edit)
    m = I.compare(copy, orig_feat)
    assert m is not None and m.score >= 0.9
    assert m.verdict == verdict
    assert words in m.detail
    assert I.compare(orig_feat, copy) is not None


def test_picture_pasted_into_another_is_found_and_located(original, orig_feat):
    poster = feat(collage(original, 99), "poster")
    m = I.compare(poster, orig_feat)
    assert m and m.verdict == "partial copy"
    assert 0.15 < m.coverage_q < 0.35 and m.coverage_s > 0.9
    xs = [x for x, _ in m.region_q]
    ys = [y for _, y in m.region_q]
    # the original was pasted at (380, 300) in a 1000x760 picture, at 480x360
    assert min(xs) == pytest.approx(0.38, abs=0.03) and max(xs) == pytest.approx(0.86, abs=0.03)
    assert min(ys) == pytest.approx(0.395, abs=0.03)


def test_identical_file_and_unrelated_pictures(original, orig_feat):
    same = I.load(ImageItem("copy.png", orig_feat.item.data))
    m = I.compare(same, orig_feat)
    assert m.verdict == "identical" and m.score == 1.0
    others = [feat(scene(s), f"s{s}") for s in range(20, 30)]
    for a in others:
        assert I.compare(a, orig_feat) is None
        for b in others:
            if a is not b:
                assert I.compare(a, b) is None, (a.name, b.name)


def test_tiny_and_blank_images_are_ignored():
    from PIL import Image

    assert I.load(ImageItem("icon", encode(Image.new("RGB", (32, 32), "red")))) is None
    assert I.load(ImageItem("blank", encode(Image.new("RGB", (400, 300), "white")))) is None
    assert I.load(ImageItem("broken", b"not an image")) is None


def test_check_image_against_documents_with_embedded_images(tmp_path, original):
    from docgen import make_docx, make_pdf

    pic = encode(original, "JPEG", quality=90)
    make_docx(tmp_path / "with_photo.docx", "A short report with one photo.", [pic])
    make_pdf(tmp_path / "unrelated.pdf", "Nothing to see here. " * 40,
             images=[encode(scene(5), "JPEG", quality=90)])
    sources = [extract(tmp_path / "with_photo.docx"), extract(tmp_path / "unrelated.pdf")]
    assert len(sources[0].images) == 1 and len(sources[1].images) == 1

    query = from_image("submitted.jpg", encode(edits(original)["mirrored"], "JPEG", quality=80))
    r = check(query, sources)
    assert r.overall >= 0.9 and r.level == "high"
    assert len(r.images) == 1 and r.image_docs[r.images[0].source_doc].name == "with_photo.docx"
    assert r.images_checked == 2


def test_document_with_copied_figure_scores_by_its_images(tmp_path, original, essay_text):
    from docgen import make_docx

    make_docx(tmp_path / "report.docx", "My own words about my own garden. " * 12,
              [encode(original, "JPEG", quality=85), encode(scene(77), "JPEG", quality=85)])
    q = extract(tmp_path / "report.docx")
    src = from_image("found_online.png", encode(original.resize((400, 300))))
    r = check(q, [src])
    assert r.similarity == 0 and r.image_similarity == 0.5 and r.overall == 0.5
    assert check(q, [src], images=False).images == []


def test_cross_check_pairs_images_between_submissions(original):
    a = from_image("a.png", encode(original))
    b = from_image("b.jpg", encode(edits(original)["cropped"], "JPEG", quality=80))
    c = from_image("c.png", encode(scene(3)))
    cr = cross_check([a, b, c])
    assert [(cr.docs[p.a].name, cr.docs[p.b].name) for p in cr.pairs] == [("a.png", "b.jpg")]
    assert cr.pairs[0].images[0].verdict == "partial copy"
