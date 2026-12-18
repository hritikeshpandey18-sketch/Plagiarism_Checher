"""Whole-web search providers (faked, no network) and honest coverage reporting."""

import pytest

from plagcheck import websearch as ws

ENV = ("BRAVE_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CSE_ID", "PLAGCHECK_CONTACT",
       "TAVILY_API_KEY", "SERPAPI_API_KEY")
LONG = " ".join(["word"] * 120)


class Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class Fake:
    def __init__(self, data):
        self.data, self.calls = data, []

    def post(self, url, headers=None, json=None):
        self.calls.append(("post", url, headers, json))
        return Resp(self.data)

    def get(self, url, params=None, headers=None):
        self.calls.append(("get", url, headers, params))
        return Resp(self.data)


def test_tavily_returns_page_text_or_falls_back_to_download():
    fake = Fake({"results": [
        {"url": "https://a.example/x", "title": "A", "content": "snippet", "raw_content": LONG},
        {"url": "https://b.example/y", "title": "B", "content": "short snippet", "raw_content": ""},
    ]})
    hits = ws._tavily(fake, "tvly-123", "a distinctive phrase from the essay")
    assert [h.url for h in hits] == ["https://a.example/x", "https://b.example/y"]
    assert hits[0].text == LONG and hits[1].text == "" and hits[1].fallback == "short snippet"
    _, url, headers, body = fake.calls[0]
    assert url == "https://api.tavily.com/search" and headers["Authorization"] == "Bearer tvly-123"
    assert body["query"] == '"a distinctive phrase from the essay"'


def test_serpapi_uses_google_exact_phrase_and_reports_errors():
    fake = Fake({"organic_results": [{"link": "https://c.example", "title": "C", "snippet": "s"}]})
    hits = ws._serpapi(fake, "k", "exact phrase")
    assert hits[0].url == "https://c.example" and hits[0].fallback == "s"
    assert fake.calls[0][3]["q"] == '"exact phrase"' and fake.calls[0][3]["engine"] == "google"
    assert ws._serpapi(Fake({"error": "Google hasn't returned any results for this query."}),
                       "q", "k") == []
    with pytest.raises(RuntimeError):
        ws._serpapi(Fake({"error": "Invalid API key."}), "q", "k")


def test_coverage_and_providers(monkeypatch):
    for v in ENV:
        monkeypatch.delenv(v, raising=False)
    k = ws.SearchKeys.from_env()
    assert not k.whole_web and k.coverage == ["academic papers"]
    monkeypatch.setenv("TAVILY_API_KEY", "t")
    monkeypatch.setenv("SERPAPI_API_KEY", "s")
    k = ws.SearchKeys.from_env()
    assert k.whole_web and k.providers()[:2] == ["serpapi", "tavily"]
    assert k.coverage == ["the whole web", "academic papers"]


def test_search_dispatches_to_new_providers(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(ws, "_tavily", lambda c, key, q: seen.append(("tavily", q)) or
                        [ws.Hit("https://t.example", "T")])
    monkeypatch.setattr(ws, "_serpapi", lambda c, key, q: seen.append(("serpapi", q)) or
                        [ws.Hit("https://t.example", "T")])
    monkeypatch.setattr(ws, "_openalex", lambda c, q, key="": [])
    keys = ws.SearchKeys(tavily="t", serpapi="s", cache_dir=str(tmp_path))
    hits, problems = ws.search(["one phrase", "two phrase"], keys)
    assert {p for p, _ in seen} == {"tavily", "serpapi"} and len(seen) == 4
    assert hits[0].url == "https://t.example" and hits[0].queries == {0, 1} and not problems


def test_settings_store_new_keys_masked(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from plagcheck.web.app import create_app

    for v in ENV:
        monkeypatch.delenv(v, raising=False)
    with TestClient(create_app(tmp_path / "data")) as client:
        assert "the whole web" not in client.get("/api/status").json()["web"]["coverage"]
        r = client.post("/api/settings", data={"tavily": "tvly-abcdefghijkl"}).json()
        assert r["tavily"].startswith("tvly") and "…" in r["tavily"]
        assert "tavily" in r["providers"] and r["coverage"][0] == "the whole web"
        # Sending the masked value back keeps the saved key.
        r = client.post("/api/settings", data={"tavily": r["tavily"]}).json()
        assert "tavily" in r["providers"]
