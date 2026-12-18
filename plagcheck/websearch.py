"""Find sources on the internet, so one document can be checked on its own.

How it works, like commercial checkers:
1. Pick distinctive sentences from the document (long, specific, spread across the text).
2. Search for them as exact phrases with official search APIs.
3. Download the pages and PDFs that come back and extract their text.
4. Hand those to the normal comparison, which finds and highlights the copied passages.

Search providers (official APIs only, no scraping):
- OpenAlex    free, no key. ~250 million academic papers (abstracts, open-access PDFs).
- Wikipedia   free, no key, but Wikimedia requires automated clients to give contact
              details, so it is used only when a contact email is set (PLAGCHECK_CONTACT).
              Article text comes from the official API as plain text.
- Tavily      whole web, returns page text. Free plan, no card: https://tavily.com
              (TAVILY_API_KEY)
- SerpApi     Google's results. Free plan, no card: https://serpapi.com  (SERPAPI_API_KEY)
- Brave       whole web. Key (card required, monthly free credit):
              https://brave.com/search/api/   (BRAVE_API_KEY)
- Google      Custom Search JSON API: closed to new customers, ends 1 January 2027. Kept
              for existing keys (GOOGLE_API_KEY, GOOGLE_CSE_ID).

Privacy: the search queries (short excerpts of the document) are sent to these services,
and the result pages are downloaded. Nothing else leaves the computer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from plagcheck.extract import Document, ExtractionError, _clean, _html, extract
from plagcheck.normalize import STOPWORDS, tokenize

logging.getLogger("pypdf").setLevel(logging.ERROR)  # downloaded PDFs are often messy

USER_AGENT = "plagcheck/2.0 (local plagiarism checker; python-httpx)"
TIMEOUT = 12.0
# On serverless hosts (Vercel) the whole scan must fit in one request: tighter budgets.
SERVERLESS = bool(os.environ.get("VERCEL") or os.environ.get("PLAGCHECK_SERVERLESS"))
DOWNLOAD_SECONDS = 10.0 if SERVERLESS else 15.0  # per page
DOWNLOAD_BUDGET = 25.0 if SERVERLESS else 45.0  # for all pages together
MAX_PAGE_BYTES = 8 * 1024 * 1024
MAX_PAGE_WORDS = 30_000  # a whole book adds little but time
TOTAL_BUDGET = 60.0 if SERVERLESS else 100.0  # seconds; the second search round is skipped after this
CACHE_DAYS = 7
Progress = Callable[[str], None]


@dataclass
class SearchKeys:
    brave: str = ""
    google_key: str = ""
    google_cx: str = ""
    openalex: bool = True
    openalex_key: str = ""  # optional: OpenAlex's own free daily budget instead of a shared one
    cache_dir: str = ""  # where searched phrases and their results are remembered
    contact: str = ""  # email for Wikimedia's User-Agent policy; enables Wikipedia search
    tavily: str = ""
    serpapi: str = ""

    @classmethod
    def from_env(cls) -> SearchKeys:
        return cls(os.environ.get("BRAVE_API_KEY", ""), os.environ.get("GOOGLE_API_KEY", ""),
                   os.environ.get("GOOGLE_CSE_ID", ""), True,
                   os.environ.get("OPENALEX_API_KEY", ""),
                   os.environ.get("PLAGCHECK_CACHE")
                   or str(Path.home() / ".plagcheck" / "search-cache"),
                   os.environ.get("PLAGCHECK_CONTACT", ""),
                   os.environ.get("TAVILY_API_KEY", ""), os.environ.get("SERPAPI_API_KEY", ""))

    def providers(self) -> list[str]:
        out = []
        if self.serpapi:
            out.append("serpapi")
        if self.tavily:
            out.append("tavily")
        if self.brave:
            out.append("brave")
        if self.google_key and self.google_cx:
            out.append("google")
        if self.contact:
            out.append("wikipedia")
        if self.openalex:
            out.append("openalex")
        return out

    @property
    def whole_web(self) -> bool:
        return bool(self.serpapi or self.tavily or self.brave
                    or (self.google_key and self.google_cx))

    @property
    def coverage(self) -> list[str]:
        """What a search covers, in words, for reports and the page."""
        out = []
        if self.whole_web:
            out.append("the whole web")
        if self.contact:
            out.append("Wikipedia")
        if self.openalex:
            out.append("academic papers")
        return out


@dataclass
class Hit:
    url: str
    title: str
    text: str = ""  # filled for providers that return the content directly (OpenAlex)
    fallback: str = ""  # used if downloading `url` fails (an abstract, for a paper's PDF)
    queries: set[int] = field(default_factory=set)


# ------------------------------------------------------------------ query selection

_SENT_END = re.compile(r"(?<=[.!?])[\"”’)\]]*\s+(?=[\"“‘(\[]?[A-Z0-9])")
_LEAD = re.compile(r"^\s*(?:[-*•●◦▪–—>]+|\(?[0-9ivxIVX]{1,4}[.)\]:]|Q\s*\d+[.):]?|[a-zA-Z][.)])\s*")
_LABEL = re.compile(r"^\s*([A-Z][\w/&()' -]{0,40}?):\s+(?=\S)")
_QUOTED = re.compile(r"[\"“«„][^\"“”«»„]{3,600}[\"”»“]")
_REFS = re.compile(r"\n\s*(?:\d+\.?\s*)?(?:references|bibliography|works cited|sources)\s*:?\s*\n",
                   re.I)


@dataclass
class Candidate:
    start: int  # character span in the document text
    end: int
    words: list[str]  # normalised words of the sentence
    score: float


def _prose_lines(text: str) -> list[tuple[int, str]]:
    """Lines of running text with their offsets: hard line wraps re-joined, list markers,
    question numbers and "Label:" prefixes removed, table rows and short labels dropped."""
    out: list[tuple[int, str]] = []
    pos = 0
    for raw in text.split("\n"):
        start = pos
        pos += len(raw) + 1
        line = raw.strip()
        if not line or " | " in line:
            out.append((start, ""))
            continue
        m = _LEAD.match(line)
        if m:
            line = line[m.end():]
        m = _LABEL.match(line)
        if m and len(m.group(1).split()) <= 5:
            line = line[m.end():]
        out.append((start, line))
    joined: list[tuple[int, str]] = []
    for start, line in out:
        if not line:
            joined.append((start, ""))
        elif (joined and joined[-1][1] and not re.search(r"[.!?:;]$", joined[-1][1])
              and (line[:1].islower() or len(joined[-1][1].split()) >= 6)):
            joined[-1] = (joined[-1][0], joined[-1][1] + " " + line)  # a wrapped line
        else:
            joined.append((start, line))
    return [(s, t) for s, t in joined if t]


def _score(raw: str, words: list[str]) -> float:
    """Distinctiveness: long, specific, numeric and proper-noun words count most."""
    content = [w for w in words if w not in STOPWORDS]
    proper = len(re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}", raw))
    return (sum(min(len(w), 12) for w in content if len(w) >= 6) + 3 * proper
            + 4 * sum(any(c.isdigit() for c in w) for w in content)) / max(8, len(words)) ** 0.5


def candidates(doc: Document) -> list[Candidate]:
    """Every sentence of running prose worth searching for, in document order."""
    text = doc.text
    m = _REFS.search(text)
    if m and m.start() > len(text) * 0.4:
        text = text[:m.start()]  # the bibliography is meant to match its sources
    out = []
    for start, line in _prose_lines(text):
        line = _QUOTED.sub(" ", line)  # quotations are meant to be found
        offset = 0
        for sent in _SENT_END.split(line):
            words = tokenize(sent).words  # normalised: planted tricks are not searched
            offset_here = text.find(sent[:20], start) if sent else start
            offset += len(sent)
            if len(words) < 8 or sum(w not in STOPWORDS for w in words) < 4:
                continue
            a = offset_here if offset_here >= 0 else start
            out.append(Candidate(a, a + len(sent), words, _score(sent, words)))
    return out


def _phrase(words: list[str], size: int = 12) -> str:
    """The most specific window of the sentence (exact-phrase searches need it short)."""
    if len(words) <= size:
        return " ".join(words)
    best = max(range(len(words) - size + 1),
               key=lambda i: sum(len(w) for w in words[i:i + size] if w not in STOPWORDS))
    return " ".join(words[best:best + size])


def pick_queries(doc: Document, n: int = 12, avoid: list[tuple[int, int]] | None = None,
                 skip: set[str] | None = None) -> list[str]:
    """The most distinctive sentence of each of n equal parts of the document.

    `avoid`: character spans already explained by a source (the second search round looks
    for sources of the rest). `skip`: phrases already searched."""
    if doc.kind == "code":
        lines = [ln.strip() for ln in doc.text.splitlines()]
        cands = [ln[:120] for ln in lines if len(ln) >= 35
                 and not ln.startswith(("#", "//", "/*", "*"))
                 and len(set(re.findall(r"\w+", ln))) >= 4]
        if len(cands) <= n:
            return cands
        step = len(cands) / n
        return [cands[int(i * step)] for i in range(n)]
    cands = candidates(doc)
    if avoid:
        cands = [c for c in cands if not any(a < c.end and c.start < b for a, b in avoid)]
    phrases = [(c, _phrase(c.words)) for c in cands]
    seen: set[str] = set(skip or ())
    unique = []
    for c, q in phrases:  # a sentence repeated in the document is searched once
        if q not in seen:
            seen.add(q)
            unique.append((c, q))
    phrases = unique
    if len(phrases) <= n:
        return [q for _, q in phrases]
    out = []
    step = len(phrases) / n
    for i in range(n):
        part = phrases[int(i * step):int((i + 1) * step)] or phrases[int(i * step):int(i * step) + 1]
        q = max(part, key=lambda cq: cq[0].score)[1]
        if q not in out:
            out.append(q)
    return out


# ------------------------------------------------------------------ providers


def _client():
    import httpx

    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT,
                        follow_redirects=True)


def _brave(client, key: str, q: str) -> list[Hit]:
    r = client.get("https://api.search.brave.com/res/v1/web/search",
                   params={"q": f'"{q}"', "count": 10},
                   headers={"X-Subscription-Token": key, "Accept": "application/json"})
    r.raise_for_status()
    return [Hit(x["url"], x.get("title", x["url"]))
            for x in r.json().get("web", {}).get("results", []) if x.get("url")]


def _google(client, key: str, cx: str, q: str) -> list[Hit]:
    r = client.get("https://www.googleapis.com/customsearch/v1",
                   params={"key": key, "cx": cx, "q": f'"{q}"', "num": 10})
    r.raise_for_status()
    return [Hit(x["link"], x.get("title", x["link"])) for x in r.json().get("items", [])]


WIKI_API = "https://en.wikipedia.org/w/api.php"


def _wikipedia(client, q: str, contact: str) -> list[Hit]:
    """Phrase search on English Wikipedia, then each article's plain text (TextExtracts)."""
    ua = {"User-Agent": f"{USER_AGENT.split(' (')[0]} (local plagiarism checker; {contact})"}
    r = client.get(WIKI_API, headers=ua, params={
        "action": "query", "list": "search", "srsearch": f'"{q}"', "srlimit": 2,
        "srprop": "", "format": "json", "formatversion": 2})
    r.raise_for_status()
    out = []
    for item in r.json().get("query", {}).get("search", []):
        title = item.get("title")
        if not title:
            continue
        e = client.get(WIKI_API, headers=ua, params={
            "action": "query", "prop": "extracts", "explaintext": 1, "titles": title,
            "format": "json", "formatversion": 2})
        e.raise_for_status()
        pages = e.json().get("query", {}).get("pages", [])
        text = pages[0].get("extract", "") if pages else ""
        if text:
            url = "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
            out.append(Hit(url, f"{title} - Wikipedia", text))
    return out


def _tavily(client, key: str, q: str) -> list[Hit]:
    """Tavily web search. Returns page text with each result, which saves a download."""
    r = client.post("https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"query": f'"{q}"', "max_results": 5, "search_depth": "basic",
                          "include_raw_content": True})
    r.raise_for_status()
    out = []
    for x in r.json().get("results", []):
        url = x.get("url")
        if not url:
            continue
        raw = x.get("raw_content") or ""
        # Full text when Tavily has it; otherwise download the page, with the snippet as backup.
        out.append(Hit(url, x.get("title") or url, raw if len(raw.split()) >= 80 else "",
                       x.get("content") or ""))
    return out


def _serpapi(client, key: str, q: str) -> list[Hit]:
    """Google results through SerpApi."""
    r = client.get("https://serpapi.com/search.json",
                   params={"engine": "google", "q": f'"{q}"', "num": 10, "api_key": key})
    r.raise_for_status()
    data = r.json()
    if data.get("error") and "hasn't returned any results" not in data["error"]:
        raise RuntimeError(data["error"])
    return [Hit(x["link"], x.get("title", x["link"]), "", x.get("snippet", ""))
            for x in data.get("organic_results", []) if x.get("link")]


def _abstract(inverted: dict | None) -> str:
    if not inverted:
        return ""
    pos = [(i, w) for w, idx in inverted.items() for i in idx]
    return " ".join(w for _, w in sorted(pos))


def _openalex(client, q: str, key: str = "") -> list[Hit]:
    params = {"search": q, "per-page": 4,
              "select": "id,display_name,doi,abstract_inverted_index,best_oa_location,"
                        "publication_year"}
    if key:
        params["api_key"] = key
    r = client.get("https://api.openalex.org/works", params=params)
    r.raise_for_status()
    out = []
    for w in r.json().get("results", []):
        abstract = _abstract(w.get("abstract_inverted_index"))
        oa = (w.get("best_oa_location") or {}).get("pdf_url")
        url = oa or w.get("doi") or w.get("id")
        if not url:
            continue
        year = f" ({w['publication_year']})" if w.get("publication_year") else ""
        title = f"{w.get('display_name') or 'Untitled'}{year}"
        # With an open-access PDF the full text is downloaded; otherwise use the abstract.
        summary = f"{title}\n\n{abstract}" if abstract else ""
        out.append(Hit(url, title, "" if oa else summary, summary if oa else ""))
    return out


class _Cache:
    """Results of earlier searches, so a phrase is not searched twice within CACHE_DAYS.
    Saves the free search quotas and makes re-checks fast."""

    def __init__(self, folder: str):
        self.dir = Path(folder) if folder else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)

    def _file(self, prov: str, q: str) -> Path | None:
        if not self.dir:
            return None
        return self.dir / (hashlib.sha256(f"{prov}\0{q}".encode()).hexdigest()[:32] + ".json")

    def get(self, prov: str, q: str) -> list[Hit] | None:
        f = self._file(prov, q)
        if not f or not f.exists() or time.time() - f.stat().st_mtime > CACHE_DAYS * 86400:
            return None
        try:
            return [Hit(h["url"], h["title"], h.get("text", ""), h.get("fallback", ""))
                    for h in json.loads(f.read_text(encoding="utf-8"))]
        except (OSError, ValueError, KeyError):
            return None

    def put(self, prov: str, q: str, hits: list[Hit]) -> None:
        f = self._file(prov, q)
        if f:
            f.write_text(json.dumps([{"url": h.url, "title": h.title, "text": h.text,
                                      "fallback": h.fallback} for h in hits]), encoding="utf-8")


def search(queries: list[str], keys: SearchKeys, progress: Progress | None = None,
           max_results: int = 25) -> tuple[list[Hit], list[str]]:
    """Run the queries on every configured provider. Returns (hits, problems)."""
    hits: dict[str, Hit] = {}
    problems: list[str] = []
    failed: set[str] = set()
    provs = keys.providers()
    cache = _Cache(keys.cache_dir)
    done = 0

    def run(k_q):
        k, q = k_q
        found_all, errs = [], []
        with _client() as client:
            for prov in provs:
                if prov in failed:
                    continue
                found = cache.get(prov, q)
                if found is None:
                    try:
                        if prov == "brave":
                            found = _brave(client, keys.brave, q)
                        elif prov == "tavily":
                            found = _tavily(client, keys.tavily, q)
                        elif prov == "serpapi":
                            found = _serpapi(client, keys.serpapi, q)
                        elif prov == "google":
                            found = _google(client, keys.google_key, keys.google_cx, q)
                        elif prov == "wikipedia":
                            found = _wikipedia(client, q, keys.contact)
                        else:
                            found = _openalex(client, q, keys.openalex_key)
                    except Exception as e:  # one provider failing must not sink the check
                        failed.add(prov)
                        errs.append(f"{prov} search failed: {_why(e, prov)}")
                        continue
                    cache.put(prov, q, found)
                found_all += [(k, h) for h in found]
        return found_all, errs

    with ThreadPoolExecutor(max_workers=4) as pool:
        for found, errs in pool.map(run, enumerate(queries)):
            done += 1
            if progress:
                progress(f"Searching the internet ({done}/{len(queries)} phrases)")
            problems += [e for e in errs if e not in problems]
            for k, h in found:
                h = hits.setdefault(h.url, h)
                h.queries.add(k)
    # Pages matching several of the document's phrases are the likeliest sources.
    ranked = sorted(hits.values(), key=lambda h: -len(h.queries))
    return ranked[:max_results], problems


def _why(e: Exception, prov: str = "") -> str:
    resp = getattr(e, "response", None)
    if resp is not None:
        if resp.status_code in (401, 403):
            return "the API key was refused (check it in Settings)"
        if resp.status_code == 429:
            if prov == "openalex":
                return ("the free daily search budget for your network is used up (it resets at "
                        "midnight UTC). Add a free OpenAlex key in Settings for your own budget")
            return "the search quota for this key is used up for now"
        return f"HTTP {resp.status_code}"
    if type(e).__name__.endswith("Timeout") or "Timeout" in type(e).__name__:
        return "the search service did not answer in time"
    return f"could not connect ({type(e).__name__})"


# ------------------------------------------------------------------ fetching


def fetch(hit: Hit) -> Document | None:
    """Download a result and turn it into a Document (name = title, path = URL)."""
    if hit.text:
        return Document(hit.title, _clean(hit.text), hit.url)
    try:
        with _client() as client, client.stream("GET", hit.url) as r:
            if r.status_code != 200:
                return None
            ctype = r.headers.get("content-type", "").lower()
            data = bytearray()
            t0 = time.monotonic()
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > MAX_PAGE_BYTES or time.monotonic() - t0 > DOWNLOAD_SECONDS:
                    return None
    except Exception:
        return None
    data = bytes(data)
    if "pdf" in ctype or data[:5] == b"%PDF-":
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.pdf"
            p.write_bytes(data)
            try:
                doc = extract(p, images=False)
            except ExtractionError:
                return None
        text = doc.text
    elif "html" in ctype or "xml" in ctype or data.lstrip()[:1] == b"<":
        text = _clean(_html(data.decode(r.encoding or "utf-8", errors="replace")))
    elif ctype.startswith("text/"):
        text = _clean(data.decode(r.encoding or "utf-8", errors="replace"))
    else:
        return None
    words = text.split()
    if len(words) < 30:
        return None
    if len(words) > MAX_PAGE_WORDS:
        text = " ".join(words[:MAX_PAGE_WORDS])
    return Document(hit.title or urlparse(hit.url).netloc, text, hit.url)


def _fetch_all(hits: list[Hit], problems: list[str]) -> list[Document]:
    pool = ThreadPoolExecutor(max_workers=10)
    futures = [pool.submit(fetch, h) for h in hits]
    got: dict[int, Document] = {}
    index = {id(f): k for k, f in enumerate(futures)}
    try:
        for f in as_completed(futures, timeout=DOWNLOAD_BUDGET):
            if (d := f.result()) is not None:
                got[index[id(f)]] = d
    except FutureTimeout:
        pass
    pool.shutdown(wait=False, cancel_futures=True)
    slow = 0
    for k, h in enumerate(hits):
        if k in got:
            continue
        if h.fallback:  # a paper whose PDF did not arrive: use its abstract
            got[k] = Document(h.title, _clean(h.fallback), h.url)
        elif not futures[k].done():
            slow += 1
    if slow:
        problems.append(f"{slow} web page(s) were too slow to download and were skipped")
    return [got[k] for k in sorted(got)]


def web_sources(doc: Document, keys: SearchKeys, progress: Progress | None = None,
                n_queries: int = 12, max_pages: int = 25, cfg=None,
                second_round: bool = True) -> tuple[list[Document], list[str]]:
    """Search the internet for `doc` and download the likely sources.

    Round 1 searches the most distinctive sentence of each part of the document. The pages
    found are compared with it; round 2 then searches the parts that no page explains yet,
    which finds the second and third source of a patchwork of copied passages.
    """
    problems: list[str] = []
    if not doc.text.strip():
        return [], ["internet search needs text; this file has none (for a picture, turn on "
                    "OCR to search for the text in it)"]
    if doc.kind != "code":
        n = len(candidates(doc))
        if n < 3:
            problems.append(
                f"this document has almost no running text ({n} sentence(s) of 8 or more words); "
                "it looks like a table, list or form, so there was little to search the internet for")
    t_start = time.monotonic()
    queries = pick_queries(doc, n_queries)
    if not queries:
        return [], problems or ["the document is too short to search the internet for"]
    hits, p = search(queries, keys, progress, max_results=max_pages)
    problems += p
    if progress:
        progress(f"Downloading {len(hits)} web page(s) and papers")
    docs = _fetch_all(hits, problems)

    if (second_round and doc.kind != "code" and len(queries) >= 4
            and time.monotonic() - t_start < TOTAL_BUDGET / 2):
        from plagcheck.engine import check

        r = check(doc, docs, cfg, images=False)
        t = r.query.tokens
        covered = [(t.spans[x.q_start][0], t.spans[x.q_end - 1][1]) for x in r.passages]
        more = pick_queries(doc, max(4, n_queries // 2), avoid=covered, skip=set(queries))
        if more:
            if progress:
                progress(f"Searching again for the {len(more)} part(s) no source explains yet")
            seen = {h.url for h in hits}
            hits2, p = search(more, keys, None, max_results=max_pages)
            problems += [x for x in p if x not in problems]
            hits2 = [h for h in hits2 if h.url not in seen][:max(5, max_pages // 2)]
            if hits2:
                if progress:
                    progress(f"Downloading {len(hits2)} more page(s)")
                docs += _fetch_all(hits2, problems)

    if not keys.whole_web:
        problems.append("websites were not searched, only " + " and ".join(keys.coverage)
                        + ". Add a free Tavily or SerpApi key in Settings to search the whole "
                          "web")
    return docs, problems


def is_url(path: str) -> bool:
    return path.startswith(("http://", "https://"))
