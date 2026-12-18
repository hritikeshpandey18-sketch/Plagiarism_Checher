"""Accuracy and learning: second search round, saved web sources, user feedback, tables."""

import zipfile

from plagcheck import websearch as ws
from plagcheck.extract import extract, from_text

PARA_A = ("Mangrove forests protect tropical coastlines from storm surges because their dense "
          "roots slow incoming waves and trap sediment carried by the tide. Researchers in "
          "Bangladesh measured wave heights falling by almost two thirds across a single "
          "kilometre of healthy mangrove belt during the 2019 cyclone season.")
PARA_B = ("Seagrass meadows store remarkable quantities of carbon in their waterlogged sediments, "
          "where low oxygen levels slow decomposition for centuries. Surveys along the "
          "Mediterranean found Posidonia beds holding carbon deposits several metres thick that "
          "had accumulated over thousands of years.")
OWN = ("I visited the estuary near my grandmother's village every summer as a child and "
       "watched fishermen repair their nets beside the muddy channels.")


def test_second_round_finds_the_source_of_the_rest(monkeypatch):
    """Round 1 only finds A; the parts A does not explain are searched again and B is found."""
    rounds = {"n": 0}
    real_search = ws.search

    def counting_search(*a, **k):
        rounds["n"] += 1
        return real_search(*a, **k)

    def fake_openalex(client, q, key=""):
        if rounds["n"] == 1:  # round 1 sees only page A, whatever it searches for
            return [ws.Hit("https://a.org", "Mangroves", "", "Mangroves\n\n" + PARA_A)]
        if "seagrass" in q or "posidonia" in q or "carbon" in q:
            return [ws.Hit("https://b.org", "Seagrass", "", "Seagrass\n\n" + PARA_B)]
        return []

    monkeypatch.setattr(ws, "search", counting_search)
    monkeypatch.setattr(ws, "_openalex", fake_openalex)
    monkeypatch.setattr(ws, "fetch", lambda h: None)
    doc = from_text("essay", f"{OWN}\n\n{PARA_A}\n\n{PARA_B}\n\n{OWN}")
    docs, _ = ws.web_sources(doc, ws.SearchKeys(), n_queries=4)
    assert [d.path for d in docs] == ["https://a.org", "https://b.org"]


def test_queries_skip_labels_numbering_and_tables():
    text = ("Q1) Explain the benefits of hybrid cloud computing for large public universities?\n"
            "Answer:\n"
            "Objective: To design a hybrid cloud system integrating public and private resources "
            "for academic databases.\n"
            "1. Presentation Layer: Web and mobile portals serve patients, staff, doctors and "
            "administrators over encrypted connections.\n"
            "SR NO | CLASS | COURSE | Bhagwat Geeta practical record\n")
    qs = ws.pick_queries(from_text("t", text))
    joined = " | ".join(qs)
    assert "objective" not in joined and "answer" not in joined and "q1" not in joined
    assert "presentation layer" not in joined and "sr no" not in joined
    assert any("hybrid cloud system integrating public and private" in q for q in qs)


def test_document_without_prose_says_so(monkeypatch):
    monkeypatch.setattr(ws, "_openalex", lambda c, q, k="": [])
    roll = "\n".join(f"TYIT | A | V | {4300 + i} | Bhagwat Geeta | 3" for i in range(40))
    docs, problems = ws.web_sources(from_text("roll", "Class list\n" + roll), ws.SearchKeys())
    assert docs == [] and "almost no running text" in problems[0]


def test_word_tables_are_read_row_by_row(tmp_path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def p(t):
        return f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"

    def row(*cells):
        return "<w:tr>" + "".join(f"<w:tc>{p(c)}</w:tc>" for c in cells) + "</w:tr>"

    body = p("Class list") + "<w:tbl>" + row("ROLL", "COURSE") + row("4301", "Bhagwat Geeta") \
        + "</w:tbl>" + p("Signed by the head of department.")
    path = tmp_path / "t.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document {w}><w:body>{body}</w:body></w:document>")
    assert extract(path).text == ("Class list\nROLL | COURSE\n4301 | Bhagwat Geeta\n\n"
                                  "Signed by the head of department.")


def test_app_learns_from_feedback_and_remembers_web_sources(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from plagcheck.web.app import create_app
    from tests.test_web_library import wait

    monkeypatch.setattr(ws, "_openalex", lambda c, q, k="": [
        ws.Hit("https://a.org/mangroves", "Mangroves", "", "Mangroves\n\n" + PARA_A)])
    monkeypatch.setattr(ws, "fetch", lambda h: None)
    essay = f"{OWN}\n\n{PARA_A}\n\n{OWN}"
    with TestClient(create_app(tmp_path / "data")) as client:
        first = wait(client, client.post("/api/check", data={"text": essay, "web": "true",
                                                              "add_to_library": "false"}).json())
        r = first["result"]
        assert r["overall"] > 0.4 and r["web_sources_saved"] == 1
        lib = client.get("/api/library").json()["documents"]
        assert [d["path"] for d in lib] == ["https://a.org/mangroves"]

        # Offline now: the library alone finds the same source.
        monkeypatch.setattr(ws, "_openalex", lambda c, q, k="": [])
        again = wait(client, client.post("/api/check", data={"text": essay}).json())
        assert again["result"]["overall"] > 0.4

        # The user says this passage is fine (e.g. it is properly cited): it is learned.
        page = client.get(r["report"]["url"]).text
        assert "class='nap'" in page
        client.post("/api/ignore", data={"text": PARA_A})
        assert len(client.get("/api/ignore").json()) == 1
        third = wait(client, client.post("/api/check", data={"text": essay}).json())
        assert third["result"]["overall"] == 0

        item = client.get("/api/ignore").json()[0]
        assert client.delete(f"/api/ignore/{item['id']}").status_code == 200
        fourth = wait(client, client.post("/api/check", data={"text": essay}).json())
        assert fourth["result"]["overall"] > 0.4
