"""The library with images and code, the web app, and OCR."""

import sqlite3
import time

import pytest
from imggen import edits, encode, scene

from plagcheck import ocr
from plagcheck.corpus import Corpus
from plagcheck.extract import extract, from_image, from_text
from plagcheck.matcher import Config
from tests.conftest import SOURCES

CODE = SOURCES.parent / "code"


def test_library_stores_images_and_code(tmp_path):
    pic = scene(8)
    with Corpus(tmp_path / "lib.db") as c:
        c.add(from_image("original.png", encode(pic)))
        c.add(extract(CODE / "alice_inventory.py"))
        assert c.image_count() == 1 and len(c) == 2
        kinds = {e.name: (e.kind, e.images) for e in c.entries()}
        assert kinds == {"original.png": ("image", 1), "alice_inventory.py": ("code", 0)}

        q = from_image("copy.jpg", encode(edits(pic)["cropped"], "JPEG", quality=70))
        found, itself = c.candidate_documents(q, Config())
        assert [d.name for d in found] == ["original.png"] and not itself
        assert found[0].images[0].original_size == (800, 600)

        bob = extract(CODE / "bob_inventory.py")
        found, _ = c.candidate_documents(bob, Config())
        assert [d.name for d in found] == ["alice_inventory.py"] and found[0].kind == "code"


def test_library_from_version_1_is_upgraded(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE docs (id INTEGER PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
            sha256 TEXT NOT NULL UNIQUE, words INTEGER NOT NULL, added_at TEXT NOT NULL,
            text BLOB NOT NULL);
        CREATE TABLE fps (hash INTEGER NOT NULL, tier INTEGER NOT NULL, doc_id INTEGER NOT NULL);
        INSERT INTO meta VALUES ('schema','2'),('ngram','5'),('fuzzy_ngram','4'),('window','4');
    """)
    con.close()
    with Corpus(db) as c:
        c.add(from_text("a", "some words " * 20))
        assert [e.kind for e in c.entries()] == ["text"]


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient

    from plagcheck.web.app import create_app

    with TestClient(create_app(tmp_path / "data")) as cl:
        yield cl


def wait(client, job):
    for _ in range(300):
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.1)
        job = client.get(f"/api/jobs/{job['id']}").json()
    raise AssertionError("job did not finish")


def test_web_check_library_and_reports(client, essay_text):
    assert client.get("/").status_code == 200
    st = client.get("/api/status").json()
    assert ".pdf" in st["formats"]["documents"] and ".png" in st["formats"]["images"]

    r = client.post("/api/check", data={"text": "hello", "use_library": "true"})
    assert r.status_code == 400  # nothing to compare with yet

    files = [("files", (p.name, p.read_bytes())) for p in sorted(SOURCES.glob("*.txt"))]
    job = wait(client, client.post("/api/library", files=files).json())
    assert job["status"] == "done" and job["result"]["added"] == 3

    job = wait(client, client.post("/api/check", data={"text": essay_text}).json())
    assert job["status"] == "done", job["error"]
    res = job["result"]
    assert res["overall"] > 0.4 and res["top_sources"][0]["name"] == "urban_heat_islands.txt"

    report = client.get(res["report"]["url"])
    assert report.status_code == 200 and "Similarity report" in report.text
    rid = res["report"]["id"]
    assert client.get(f"/api/reports/{rid}").json()["level"] == "high"
    assert [h["id"] for h in client.get("/api/reports").json()] == [rid]
    assert client.get("/reports/..%2F..%2Fsecret").status_code == 404
    assert client.delete(f"/api/reports/{rid}").status_code == 200
    assert client.get("/api/reports").json() == []

    lib = client.get("/api/library").json()["documents"]
    assert client.delete(f"/api/library/{lib[0]['id']}").status_code == 200
    assert len(client.get("/api/library").json()["documents"]) == 2


def test_web_compare_images_and_cross_code(client):
    pic = scene(9)
    job = wait(client, client.post("/api/compare", files={
        "a": ("mine.jpg", encode(edits(pic)["rotated15"], "JPEG", quality=80)),
        "b": ("theirs.png", encode(pic))}, data={"ocr": "false"}).json())
    assert job["status"] == "done", job["error"]
    assert job["result"]["top_images"][0]["verdict"] == "partial copy"

    files = [("files", (p.name, p.read_bytes())) for p in sorted(CODE.glob("*.py"))]
    job = wait(client, client.post("/api/cross", files=files).json())
    assert job["status"] == "done", job["error"]
    assert job["result"]["pairs"][0]["a"] == "alice_inventory.py"
    assert job["result"]["pairs"][0]["b"] == "bob_inventory.py"


@pytest.mark.skipif(not ocr.available(), reason="OCR package not installed")
def test_ocr_reads_a_screenshot_of_copied_text(tmp_path, sources):
    from PIL import Image, ImageDraw, ImageFont

    copied = " ".join(sources[2].text.split()[8:78])  # 70 words of a source
    im = Image.new("RGB", (1500, 640), "white")
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=26)
    words, line, y = copied.split(), "", 20
    for w in words:
        if d.textlength(line + " " + w, font=font) > 1440:
            d.text((20, y), line, fill="black", font=font)
            line, y = w, y + 40
        else:
            line = (line + " " + w).strip()
    d.text((20, y), line, fill="black", font=font)
    (tmp_path / "screenshot.png").write_bytes(encode(im))

    doc = extract(tmp_path / "screenshot.png", ocr=True)
    assert len(doc.text.split()) > 30
    from plagcheck.engine import check

    r = check(doc, sources)
    assert r.similarity > 0.4 and r.sources[0].doc.name == sources[2].name
