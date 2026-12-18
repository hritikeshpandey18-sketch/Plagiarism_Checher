"""Internet search for sources. The search services are replaced by fakes: no network."""

import pytest

from plagcheck import websearch as ws
from plagcheck.cli import main
from plagcheck.extract import Document, from_text


def test_queries_are_distinctive_clean_and_skip_quotes(essay_text):
    qs = ws.pick_queries(from_text("essay", essay_text), n=12)
    assert 5 <= len(qs) <= 12
    assert all(8 <= len(q.split()) <= 14 for q in qs)
    joined = " ".join(qs)
    assert "​" not in joined and "о" not in joined  # evasion tricks are not searched
    quoted = from_text("q", 'He wrote "the quick brown fox jumps over the lazy sleeping dog '
                            'near the old river bank today" in his diary yesterday.')
    assert ws.pick_queries(quoted) == []


def test_code_queries_use_distinctive_lines():
    code = from_text("a.py", "import os\n# a comment that is long enough to be picked up here\n"
                             "def load_inventory(path, delimiter=','):\n    return path\n",
                     kind="code")
    assert ws.pick_queries(code) == ["def load_inventory(path, delimiter=','):"]


def test_keys_and_providers(monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_CSE_ID", raising=False)
    monkeypatch.delenv("PLAGCHECK_CONTACT", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    k = ws.SearchKeys.from_env()
    assert k.providers() == ["openalex"] and not k.whole_web
    monkeypatch.setenv("BRAVE_API_KEY", "x")
    assert ws.SearchKeys.from_env().providers() == ["brave", "openalex"]


def test_openalex_abstract_is_rebuilt():
    assert ws._abstract({"heat": [1], "Urban": [0], "islands": [2]}) == "Urban heat islands"


@pytest.fixture
def fake_web(monkeypatch, sources):
    """OpenAlex 'finds' the urban heat island source for every query; one page fails."""
    target = sources[2]

    def fake_openalex(client, q, key=""):
        return [ws.Hit("https://example.org/uhi.pdf", "Urban heat islands (2020)", "",
                       f"Urban heat islands\n\n{target.text}"),
                ws.Hit("https://example.org/other", "Unrelated page")]

    def fake_fetch(hit):
        return None  # every download fails: the abstract fallback must be used

    monkeypatch.setattr(ws, "_openalex", fake_openalex)
    monkeypatch.setattr(ws, "fetch", fake_fetch)
    return target


def test_web_sources_ranks_hits_and_falls_back_to_abstracts(fake_web, essay_text):
    docs, problems = ws.web_sources(from_text("essay", essay_text), ws.SearchKeys())
    assert [d.path for d in docs] == ["https://example.org/uhi.pdf"]
    assert docs[0].text.startswith("Urban heat islands")
    assert any("academic papers" in p for p in problems)


def test_provider_errors_are_reported_not_raised(monkeypatch, essay_text):
    import httpx

    def broken(client, key, q):
        raise httpx.HTTPStatusError("no", request=httpx.Request("GET", "https://x"),
                                    response=httpx.Response(401))

    monkeypatch.setattr(ws, "_brave", broken)
    monkeypatch.setattr(ws, "_openalex", lambda c, q, k="": [])
    docs, problems = ws.web_sources(from_text("e", essay_text), ws.SearchKeys(brave="bad"))
    assert docs == [] and problems == ["brave search failed: the API key was refused "
                                       "(check it in Settings)"]


def test_cli_check_with_web_only(fake_web, tmp_path, essay_text, capsys, monkeypatch):
    monkeypatch.setenv("PLAGCHECK_CACHE", str(tmp_path / "cache"))
    essay = tmp_path / "essay.txt"
    essay.write_text(essay_text, encoding="utf-8")
    html = tmp_path / "r.html"
    assert main(["check", str(essay), "--web", "--html", str(html), "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "1 web page(s)" in out and "Urban heat islands (2020)" in out
    page = html.read_text(encoding="utf-8")
    assert "href='https://example.org/uhi.pdf'" in page and "The internet was searched" in page


def test_web_app_check_single_file_with_internet(fake_web, tmp_path, essay_text):
    from fastapi.testclient import TestClient

    from plagcheck.web.app import create_app
    from tests.test_web_library import wait

    with TestClient(create_app(tmp_path / "data")) as client:
        r = client.post("/api/check", data={"text": essay_text, "web": "false"})
        assert r.status_code == 400  # no sources, no library, no internet
        job = wait(client, client.post("/api/check", data={"text": essay_text,
                                                           "web": "true"}).json())
        assert job["status"] == "done", job["error"]
        res = job["result"]
        assert res["web_searched"] and res["overall"] > 0.3
        assert res["top_sources"][0]["url"] == "https://example.org/uhi.pdf"

        saved = client.post("/api/settings", data={"brave": "BSA-secret-key-123"}).json()
        assert saved["brave"] == "BSA-…123" and saved["providers"] == ["brave", "openalex"]
        # Sending the masked value back keeps the real key.
        client.post("/api/settings", data={"brave": saved["brave"]})
        assert client.app.state.plag.keys().brave == "BSA-secret-key-123"


def test_fetch_reads_html_and_skips_tiny_pages(monkeypatch):
    class Resp:
        status_code = 200
        encoding = "utf-8"

        def __init__(self, body, ctype):
            self.body, self.headers = body, {"content-type": ctype}

        def iter_bytes(self):
            yield self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    class Client:
        body, ctype = b"", ""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def stream(self, method, url):
            return Resp(Client.body, Client.ctype)

    monkeypatch.setattr(ws, "_client", Client)
    Client.body = ("<html><head><title>t</title><script>x()</script></head><body><p>"
                   + "word " * 50 + "</p></body></html>").encode()
    Client.ctype = "text/html; charset=utf-8"
    d = ws.fetch(ws.Hit("https://e.org/a", "A page"))
    assert isinstance(d, Document) and d.text.split()[0] == "word" and "x()" not in d.text
    Client.body = b"<p>too short</p>"
    assert ws.fetch(ws.Hit("https://e.org/b", "B")) is None


def test_search_results_are_cached(monkeypatch, tmp_path):
    calls = []

    def fake(client, q, key=""):
        calls.append(q)
        return [ws.Hit("https://x.org/" + str(len(calls)), "X")]

    monkeypatch.setattr(ws, "_openalex", fake)
    keys = ws.SearchKeys(cache_dir=str(tmp_path))
    first, _ = ws.search(["one phrase here", "another phrase"], keys)
    again, _ = ws.search(["one phrase here", "another phrase"], keys)
    assert len(calls) == 2 and [h.url for h in again] == [h.url for h in first]


def test_rate_limit_message_explains_what_to_do(monkeypatch):
    import httpx

    def limited(client, q, key=""):
        raise httpx.HTTPStatusError("429", request=httpx.Request("GET", "https://x"),
                                    response=httpx.Response(429))

    monkeypatch.setattr(ws, "_openalex", limited)
    _, problems = ws.search(["a phrase to search"], ws.SearchKeys())
    assert "daily search budget" in problems[0] and "midnight UTC" in problems[0]
