"""The plagcheck web app: drag-and-drop checks, a persistent library and saved reports.

    plagcheck serve            # http://127.0.0.1:8765, opens your browser

Listens on 127.0.0.1 by default, so only this computer can reach it. Uploaded files are
written to a temporary folder for the check and deleted afterwards; only the library
(if you add to it) and the reports are kept, in the data folder (default ~/.plagcheck).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from plagcheck import __version__, ocr, report, websearch
from plagcheck.corpus import Corpus
from plagcheck.engine import check, config_for, cross_check
from plagcheck.extract import (CODE_EXTS, DOC_EXTS, IMAGE_EXTS, SUPPORTED, TEXT_EXTS, Document,
                               ExtractionError, extract, from_text)
from plagcheck.matcher import Config

STATIC = Path(__file__).resolve().parent / "static"
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _safe_name(name: str | None, fallback: str = "file") -> str:
    name = Path(name or fallback).name
    name = re.sub(r"[^\w.\- ()\[\]]+", "_", name).strip(" .") or fallback
    return name[:150]


@dataclass
class Job:
    id: str
    kind: str
    status: str = "queued"  # queued | running | done | error
    messages: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None

    def say(self, msg: str) -> None:
        self.messages.append(msg)
        del self.messages[:-200]

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "status": self.status,
                "message": self.messages[-1] if self.messages else "Waiting to start",
                "log": self.messages[-12:], "result": self.result, "error": self.error,
                "elapsed": round((self.finished or time.time()) - self.started, 1)}


class State:
    def __init__(self, data_dir: Path):
        self.data = data_dir
        self.reports = data_dir / "reports"
        self.uploads = data_dir / "uploads"
        self.reports.mkdir(parents=True, exist_ok=True)
        self.uploads.mkdir(parents=True, exist_ok=True)
        self.library = Corpus(data_dir / "library.db", Config())
        self.jobs: dict[str, Job] = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="plagcheck")
        self.lock = threading.Lock()
        for old in self.uploads.iterdir():  # leftovers from a crash
            shutil.rmtree(old, ignore_errors=True)
        self.settings_file = data_dir / "settings.json"

    def keys(self) -> websearch.SearchKeys:
        """Search keys from Settings, falling back to environment variables."""
        env = websearch.SearchKeys.from_env()
        try:
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        return websearch.SearchKeys(saved.get("brave") or env.brave,
                                    saved.get("google_key") or env.google_key,
                                    saved.get("google_cx") or env.google_cx, True,
                                    saved.get("openalex_key") or env.openalex_key,
                                    str(self.data / "search-cache"),
                                    saved.get("contact") or env.contact,
                                    saved.get("tavily") or env.tavily,
                                    saved.get("serpapi") or env.serpapi)

    # -------------------------------------------------------------- learning

    @property
    def ignore_file(self) -> Path:
        return self.data / "ignored.json"

    def ignored(self) -> list[dict]:
        try:
            return json.loads(self.ignore_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def add_ignored(self, text: str) -> dict:
        with self.lock:
            items = self.ignored()
            text = " ".join(text.split())[:5000]
            for it in items:
                if it["text"] == text:
                    return it
            item = {"id": uuid.uuid4().hex, "text": text,
                    "added": datetime.now().isoformat(timespec="seconds")}
            items.append(item)
            self.ignore_file.write_text(json.dumps(items), encoding="utf-8")
            return item

    def remove_ignored(self, item_id: str) -> bool:
        with self.lock:
            items = self.ignored()
            keep = [it for it in items if it["id"] != item_id]
            self.ignore_file.write_text(json.dumps(keep), encoding="utf-8")
            return len(keep) < len(items)

    def ignored_docs(self) -> list[Document]:
        """Text the user marked "not plagiarism": excluded from every later check."""
        return [from_text("marked as not plagiarism", it["text"]) for it in self.ignored()]

    def remember_sources(self, result) -> int:
        """Web pages that matched go into the library, so later checks find them offline."""
        n = 0
        for s in result.sources:
            if websearch.is_url(s.doc.path) and s.share > 0:
                _, added = self.library.add(Document(s.doc.name, s.doc.text, s.doc.path))
                n += added
        return n

    def save_keys(self, brave: str, google_key: str, google_cx: str,
                  openalex_key: str = "", contact: str = "", tavily: str = "",
                  serpapi: str = "") -> None:
        self.settings_file.write_text(json.dumps(
            {"brave": brave.strip(), "google_key": google_key.strip(),
             "google_cx": google_cx.strip(), "openalex_key": openalex_key.strip(),
             "contact": contact.strip(), "tavily": tavily.strip(),
             "serpapi": serpapi.strip()}),
            encoding="utf-8")

    def submit(self, kind: str, fn, *args) -> Job:
        job = Job(uuid.uuid4().hex, kind)
        with self.lock:
            self.jobs[job.id] = job
            if len(self.jobs) > 200:
                for k in sorted(self.jobs, key=lambda k: self.jobs[k].started)[:50]:
                    if self.jobs[k].status in ("done", "error"):
                        del self.jobs[k]

        def runner():
            job.status = "running"
            try:
                job.result = fn(job, *args)
                job.status = "done"
            except Exception as e:  # report the failure to the page, keep the server up
                job.error = f"{type(e).__name__}: {e}"
                job.say("Failed")
                traceback.print_exc()
                job.status = "error"
            finally:
                job.finished = time.time()

        if websearch.SERVERLESS:
            runner()  # a serverless function stops when it replies: finish the job first
        else:
            self.pool.submit(runner)
        return job

    # -------------------------------------------------------------- reports

    def save_report(self, kind: str, title: str, html: str, data: dict, summary: dict) -> dict:
        rid = uuid.uuid4().hex
        (self.reports / f"{rid}.html").write_text(html, encoding="utf-8")
        (self.reports / f"{rid}.json").write_text(report.to_json(data), encoding="utf-8")
        meta = {"id": rid, "kind": kind, "title": title,
                "created": datetime.now().isoformat(timespec="seconds"), **summary}
        (self.reports / f"{rid}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
        meta["url"] = f"/reports/{rid}"
        return meta

    def history(self) -> list[dict]:
        out = []
        for f in self.reports.glob("*.meta.json"):
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            m["url"] = f"/reports/{m['id']}"
            out.append(m)
        out.sort(key=lambda m: m.get("created", ""), reverse=True)
        return out


# ------------------------------------------------------------------ helpers


async def _save_uploads(state: State, files: list[UploadFile] | None, sub: str) -> list[Path]:
    """Write uploads to disk, keeping names (each in its own folder, so duplicates are fine)."""
    out = []
    for k, f in enumerate(files or []):
        if not f or not f.filename:
            continue
        d = state.uploads / sub / f"{k:04d}"
        d.mkdir(parents=True, exist_ok=True)
        p = d / _safe_name(f.filename)
        with p.open("wb") as fh:
            while chunk := await f.read(1 << 20):
                fh.write(chunk)
        out.append(p)
    return out


def _extract_all(job: Job, paths: list[Path], what: str, ocr_on: bool,
                 images: bool) -> tuple[list[Document], list[str]]:
    docs, problems = [], []
    for k, p in enumerate(paths):
        if k % 5 == 0 or len(paths) < 10:
            job.say(f"Reading {what} {k + 1} of {len(paths)}: {p.name}")
        if p.suffix.lower() not in SUPPORTED:
            problems.append(f"{p.name}: unsupported file type")
            continue
        try:
            d = extract(p, images=images, ocr=ocr_on)
        except ExtractionError as e:
            problems.append(f"{p.name}: {e}")
            continue
        d.path = ""  # the temporary upload path means nothing to the user
        problems += [f"{p.name}: {w}" for w in d.warnings]
        if d.text or d.images:
            docs.append(d)
        else:
            problems.append(f"{p.name}: nothing readable in this file")
    return docs, problems


def _config(min_words: int, paraphrase: bool, include_quotes: bool,
            include_references: bool) -> Config:
    return Config(min_words=max(3, min(min_words, 200)), paraphrase=paraphrase,
                  rewrite=paraphrase, exclude_quotes=not include_quotes, exclude_references=not include_references)


def _summary_check(r) -> dict:
    return {
        "document": r.query.doc.name, "doc_kind": r.query.doc.kind, "overall": r.overall,
        "similarity": r.similarity, "image_similarity": r.image_similarity, "level": r.level,
        "unit": r.unit, "words": len(r.query.tokens), "checked": r.eligible_words,
        "has_text": r.has_text, "by_kind": r.by_kind, "mode": r.mode,
        "sources_checked": r.sources_checked, "images": len(r.query_images),
        "images_matched": len(r.best_image_matches), "images_checked": r.images_checked,
        "top_sources": [{"name": s.doc.name, "share": s.share, "passages": len(s.passages),
                         "url": s.doc.path if websearch.is_url(s.doc.path) else ""}
                        for s in r.sources[:8]],
        "web_searched": r.web_searched, "web_pages": r.web_pages,
        "top_images": [{"image": m.query.name, "source": report._image_source_name(r, m),
                        "score": m.score, "verdict": m.verdict, "detail": m.detail}
                       for m in r.images[:8]],
        "flags": report._flags(r),
        **_text_matches(r),
    }


MAX_TEXT = 300_000  # characters of document text sent back to the page


def _text_matches(r) -> dict:
    """Character ranges of every matched passage, for highlighting in the page's editor."""
    if not r.has_text:
        return {"text": "", "matches": [], "sources": []}
    tk = r.query.tokens
    text = tk.text[:MAX_TEXT]
    sources = []
    for s in r.sources:
        url = s.doc.path if websearch.is_url(s.doc.path) else ""
        sources.append({"name": s.doc.name, "url": url, "share": s.share,
                        "host": url.split("/")[2].removeprefix("www.") if url else "",
                        "passages": len(s.passages)})
    matches = []
    for s in r.sources:
        st = s.tokens
        for p in s.passages:
            # Only the words credited to this source (another source may own the rest).
            owned = [i for i in range(p.q_start, p.q_end) if r.owner[i] == s.index]
            if not owned:
                continue
            a, b = tk.spans[owned[0]][0], tk.spans[owned[-1]][1]
            if a >= MAX_TEXT:
                continue
            snippet = ""
            if st is not None and p.s_end > p.s_start:
                sa, sb = st.spans[p.s_start][0], st.spans[p.s_end - 1][1]
                snippet = st.text[sa:sb]
                if len(snippet) > 700:
                    snippet = snippet[:700] + "…"
            matches.append({"start": a, "end": min(b, MAX_TEXT), "source": s.index,
                            "kind": p.kind, "words": len(owned), "source_text": snippet})
    matches.sort(key=lambda m: m["start"])
    return {"text": text, "matches": matches, "sources": sources}


# ------------------------------------------------------------------ app


def create_app(data_dir: str | Path | None = None) -> FastAPI:
    data_dir = data_dir or os.environ.get("PLAGCHECK_HOME")
    if data_dir:
        data = Path(data_dir).expanduser()
    elif websearch.SERVERLESS:
        data = Path("/tmp/plagcheck")  # the only writable place; it does not persist
    else:
        data = Path.home() / ".plagcheck"
    state = State(data)
    app = FastAPI(title="plagcheck", version=__version__, docs_url="/api/docs", redoc_url=None)
    app.state.plag = state
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    def status():
        keys = state.keys()
        return {"version": __version__, "ocr": ocr.available(), "data_dir": str(state.data),
                "web": {"providers": keys.providers(), "whole_web": keys.whole_web,
                        "coverage": keys.coverage},
                "hosted": websearch.SERVERLESS,
                "library": {"documents": len(state.library),
                            "images": state.library.image_count()},
                "formats": {"documents": sorted(DOC_EXTS), "text": sorted(TEXT_EXTS),
                            "code": sorted(CODE_EXTS), "images": sorted(IMAGE_EXTS)}}

    # -------------------------------------------------------------- settings

    def _mask(v: str) -> str:
        return (v[:4] + "…" + v[-3:]) if len(v) > 10 else ("set" if v else "")

    @app.get("/api/settings")
    def get_settings():
        k = state.keys()
        return {"brave": _mask(k.brave), "google_key": _mask(k.google_key),
                "google_cx": k.google_cx, "openalex_key": _mask(k.openalex_key),
                "contact": k.contact, "tavily": _mask(k.tavily), "serpapi": _mask(k.serpapi),
                "providers": k.providers(), "coverage": k.coverage}

    @app.post("/api/settings")
    def set_settings(
        brave: Annotated[str, Form()] = "",
        google_key: Annotated[str, Form()] = "",
        google_cx: Annotated[str, Form()] = "",
        openalex_key: Annotated[str, Form()] = "",
        contact: Annotated[str, Form()] = "",
        tavily: Annotated[str, Form()] = "",
        serpapi: Annotated[str, Form()] = "",
        keep: Annotated[bool, Form()] = True,
    ):
        contact = contact.strip()
        if contact and not re.fullmatch(r"[^@\s<>()]+@[^@\s<>()]+\.[^@\s<>()]+", contact):
            raise HTTPException(400, "The contact must be an email address.")
        old = state.keys()
        # Masked values sent back unchanged mean "keep the saved key".
        state.save_keys(old.brave if keep and "…" in brave else brave,
                        old.google_key if keep and "…" in google_key else google_key,
                        google_cx,
                        old.openalex_key if keep and "…" in openalex_key else openalex_key,
                        contact,
                        old.tavily if keep and "…" in tavily else tavily,
                        old.serpapi if keep and "…" in serpapi else serpapi)
        return get_settings()

    # -------------------------------------------------------------- learning from feedback

    @app.get("/api/ignore")
    def list_ignored():
        return list(reversed(state.ignored()))

    @app.post("/api/ignore")
    def add_ignored(text: Annotated[str, Form()]):
        if len(text.split()) < 3:
            raise HTTPException(400, "Too short to remember.")
        return state.add_ignored(text)

    @app.delete("/api/ignore/{item_id}")
    def remove_ignored(item_id: str):
        if not state.remove_ignored(item_id):
            raise HTTPException(404, "Not found.")
        return {"removed": item_id}

    # -------------------------------------------------------------- checks

    @app.post("/api/check")
    async def api_check(
        file: Annotated[UploadFile | None, File()] = None,
        text: Annotated[str, Form()] = "",
        text_kind: Annotated[str, Form()] = "text",
        text_name: Annotated[str, Form()] = "",
        sources: Annotated[list[UploadFile] | None, File()] = None,
        templates: Annotated[list[UploadFile] | None, File()] = None,
        use_library: Annotated[bool, Form()] = True,
        web: Annotated[bool, Form()] = False,
        add_to_library: Annotated[bool, Form()] = False,
        min_words: Annotated[int, Form()] = 8,
        paraphrase: Annotated[bool, Form()] = True,
        include_quotes: Annotated[bool, Form()] = False,
        include_references: Annotated[bool, Form()] = False,
        images: Annotated[bool, Form()] = True,
        ocr_on: Annotated[bool, Form(alias="ocr")] = True,
    ):
        if (file is None or not file.filename) and not text.strip():
            raise HTTPException(400, "Choose a file or paste some text to check.")
        sub = uuid.uuid4().hex
        q_paths = await _save_uploads(state, [file] if file and file.filename else [], f"{sub}/q")
        s_paths = await _save_uploads(state, sources, f"{sub}/s")
        t_paths = await _save_uploads(state, templates, f"{sub}/t")
        if not s_paths and not web and not (use_library and len(state.library)):
            shutil.rmtree(state.uploads / sub, ignore_errors=True)
            raise HTTPException(400, "Nothing to compare with: turn on internet search, add "
                                     "source files, or add documents to the library.")
        cfg = _config(min_words, paraphrase, include_quotes, include_references)

        def work(job: Job) -> dict:
            try:
                if q_paths:
                    job.say(f"Reading {q_paths[0].name}")
                    try:
                        doc = extract(q_paths[0], images=images,
                                      ocr=ocr_on and ocr.available())
                    except ExtractionError as e:
                        raise ValueError(str(e)) from None
                    doc.path = ""
                else:
                    kind = "code" if text_kind == "code" else "text"
                    name = _safe_name(text_name, "pasted text") if text_name else (
                        "pasted code.txt" if kind == "code" else "pasted text")
                    doc = from_text(name, text, kind)
                if not doc.text and not doc.images:
                    raise ValueError("Nothing readable was found in this file.")
                # Sources are not OCR'd: it is slow, and text in source pictures rarely matters.
                srcs, problems = _extract_all(job, s_paths, "source", False, images)
                tmpls, p2 = _extract_all(job, t_paths, "template", False, False)
                tmpls += state.ignored_docs()
                problems += p2
                if use_library and len(state.library):
                    job.say(f"Searching the library ({len(state.library)} documents)")
                    found, _ = state.library.candidate_documents(doc, cfg, images=images)
                    srcs += found
                    job.say(f"{len(found)} library document(s) are candidates")
                web_docs: list[Document] = []
                if web:
                    web_docs, wp = websearch.web_sources(doc, state.keys(), progress=job.say,
                                                         cfg=cfg)
                    problems += wp
                    job.say(f"{len(web_docs)} web page(s) and paper(s) downloaded")
                    srcs += web_docs
                result = check(doc, srcs, cfg, tmpls, images=images, progress=job.say)
                result.web_searched, result.web_pages = web, len(web_docs)
                if web:
                    result.coverage = state.keys().coverage
                if use_library or web:
                    result.sources_checked = (len(s_paths) + len(web_docs)
                                              + (len(state.library) if use_library else 0))
                job.say("Writing the report")
                summary = _summary_check(result)
                summary["problems"] = problems
                keys_now = state.keys()
                summary["coverage"] = ((keys_now.coverage if web else [])
                                       + (["your library"] if use_library else [])
                                       + (["your files"] if s_paths else []))
                summary["whole_web"] = bool(web and keys_now.whole_web)
                meta = state.save_report("check", doc.name, report.check_html(result),
                                         report.check_to_dict(result, config_for(doc, cfg)),
                                         {"overall": result.overall, "level": result.level,
                                          "document": doc.name})
                if web:
                    summary["web_sources_saved"] = state.remember_sources(result)
                if add_to_library and result.overall < 0.95:  # not a copy of something already there
                    _, added = state.library.add(doc)
                    summary["added_to_library"] = added
                return {**summary, "report": meta}
            finally:
                shutil.rmtree(state.uploads / sub, ignore_errors=True)

        job = state.submit("check", work)
        return job.public()

    @app.post("/api/extract")
    async def api_extract(file: Annotated[UploadFile, File()]):
        """Read the text out of an uploaded file, for the scan page's editor."""
        sub = uuid.uuid4().hex
        paths = await _save_uploads(state, [file], f"{sub}/x")
        try:
            if not paths or paths[0].suffix.lower() not in SUPPORTED:
                raise HTTPException(400, "This file type is not supported.")
            try:
                doc = extract(paths[0], images=False, ocr=ocr.available())
            except ExtractionError as e:
                raise HTTPException(400, str(e)) from None
            if not doc.text.strip():
                raise HTTPException(400, "No readable text was found in this file.")
            return {"name": paths[0].name, "text": doc.text[:MAX_TEXT], "kind": doc.kind,
                    "truncated": len(doc.text) > MAX_TEXT, "warnings": doc.warnings}
        finally:
            shutil.rmtree(state.uploads / sub, ignore_errors=True)

    @app.post("/api/writing")
    def api_writing(text: Annotated[str, Form()]):
        """Spelling, grammar, punctuation, conciseness and readability."""
        from plagcheck import writing

        return writing.analyze(text[:MAX_TEXT])

    @app.post("/api/compare")
    async def api_compare(
        a: Annotated[UploadFile, File()],
        b: Annotated[UploadFile, File()],
        min_words: Annotated[int, Form()] = 8,
        paraphrase: Annotated[bool, Form()] = True,
        include_quotes: Annotated[bool, Form()] = False,
        include_references: Annotated[bool, Form()] = False,
        images: Annotated[bool, Form()] = True,
        ocr_on: Annotated[bool, Form(alias="ocr")] = True,
    ):
        sub = uuid.uuid4().hex
        pa = await _save_uploads(state, [a], f"{sub}/a")
        pb = await _save_uploads(state, [b], f"{sub}/b")
        if not pa or not pb:
            shutil.rmtree(state.uploads / sub, ignore_errors=True)
            raise HTTPException(400, "Choose two files to compare.")
        cfg = _config(min_words, paraphrase, include_quotes, include_references)

        def work(job: Job) -> dict:
            try:
                docs, problems = _extract_all(job, pa + pb, "file",
                                              ocr_on and ocr.available(), images)
                if len(docs) < 2:
                    raise ValueError("Both files must be readable. " + "; ".join(problems))
                result = check(docs[0], [docs[1]], cfg, state.ignored_docs(), images=images,
                               progress=job.say)
                summary = _summary_check(result)
                summary["problems"] = problems
                meta = state.save_report("compare", f"{docs[0].name} vs {docs[1].name}",
                                         report.check_html(result),
                                         report.check_to_dict(result, config_for(docs[0], cfg)),
                                         {"overall": result.overall, "level": result.level,
                                          "document": docs[0].name})
                return {**summary, "report": meta}
            finally:
                shutil.rmtree(state.uploads / sub, ignore_errors=True)

        return state.submit("compare", work).public()

    @app.post("/api/cross")
    async def api_cross(
        files: Annotated[list[UploadFile], File()],
        templates: Annotated[list[UploadFile] | None, File()] = None,
        min_words: Annotated[int, Form()] = 8,
        paraphrase: Annotated[bool, Form()] = True,
        include_quotes: Annotated[bool, Form()] = False,
        include_references: Annotated[bool, Form()] = False,
        images: Annotated[bool, Form()] = True,
    ):
        sub = uuid.uuid4().hex
        paths = await _save_uploads(state, files, f"{sub}/f")
        t_paths = await _save_uploads(state, templates, f"{sub}/t")
        if len(paths) < 2:
            shutil.rmtree(state.uploads / sub, ignore_errors=True)
            raise HTTPException(400, "Choose at least two files to cross-check.")
        cfg = _config(min_words, paraphrase, include_quotes, include_references)

        def work(job: Job) -> dict:
            try:
                docs, problems = _extract_all(job, paths, "file", False, images)
                tmpls, p2 = _extract_all(job, t_paths, "template", False, False)
                tmpls += state.ignored_docs()
                if len(docs) < 2:
                    raise ValueError("At least two files must be readable. " + "; ".join(problems))
                cr = cross_check(docs, cfg, tmpls, images=images, progress=job.say)
                job.say("Writing the report")
                top = cr.pairs[0].similarity if cr.pairs else 0.0
                level = "high" if top >= .4 else "moderate" if top >= .15 else "low" if top else "none"
                meta = state.save_report("cross", f"Cross-check of {len(docs)} files",
                                         report.cross_html(cr), report.cross_to_dict(cr),
                                         {"overall": top, "level": level,
                                          "document": f"{len(docs)} files"})
                return {"files": len(docs), "problems": problems + p2,
                        "boilerplate": cr.shared_boilerplate_ngrams,
                        "pairs": [{"a": docs[p.a].name, "b": docs[p.b].name,
                                   "similarity": p.similarity, "text": p.text_similarity,
                                   "images": len(p.images)} for p in cr.pairs[:50]],
                        "report": meta}
            finally:
                shutil.rmtree(state.uploads / sub, ignore_errors=True)

        return state.submit("cross", work).public()

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        job = state.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "No such job (the server may have restarted).")
        return job.public()

    # -------------------------------------------------------------- library

    @app.get("/api/library")
    def library():
        return {"documents": [e.__dict__ for e in reversed(list(state.library.entries()))],
                "images": state.library.image_count()}

    @app.post("/api/library")
    async def library_add(
        files: Annotated[list[UploadFile], File()],
        ocr_on: Annotated[bool, Form(alias="ocr")] = False,
    ):
        sub = uuid.uuid4().hex
        paths = await _save_uploads(state, files, f"{sub}/f")
        if not paths:
            raise HTTPException(400, "Choose files to add.")

        def work(job: Job) -> dict:
            try:
                docs, problems = _extract_all(job, paths, "file", ocr_on and ocr.available(), True)
                added = dup = 0
                for k, d in enumerate(docs):
                    job.say(f"Indexing {d.name} ({k + 1}/{len(docs)})")
                    _, new = state.library.add(d)
                    added += new
                    dup += not new
                return {"added": added, "duplicates": dup, "problems": problems,
                        "documents": len(state.library), "images": state.library.image_count()}
            finally:
                shutil.rmtree(state.uploads / sub, ignore_errors=True)

        return state.submit("library", work).public()

    @app.delete("/api/library/{doc_id}")
    def library_remove(doc_id: int):
        if not state.library.remove(doc_id):
            raise HTTPException(404, "No such document in the library.")
        return {"removed": doc_id}

    # -------------------------------------------------------------- accuracy

    @app.get("/api/benchmark")
    def benchmark_latest():
        f = state.data / "benchmark.json"
        if not f.exists():
            return {"available": False}
        return {"available": True, **json.loads(f.read_text(encoding="utf-8"))}

    @app.post("/api/benchmark")
    def benchmark_run():
        from plagcheck import benchmark

        def work(job: Job) -> dict:
            job.say("Getting the Clough & Stevenson corpus (115 KB, downloaded once)")
            data = benchmark.download(state.data / "datasets" / "clough-stevenson")
            res = benchmark.run(data, Config(), progress=job.say)
            benchmark.save(res, state.data / "benchmark.json")
            return {"available": True, **res.to_json()}

        return state.submit("benchmark", work).public()

    # -------------------------------------------------------------- reports

    @app.get("/api/reports")
    def reports():
        return state.history()

    def _report_file(rid: str, suffix: str) -> Path:
        if not _ID_RE.match(rid):
            raise HTTPException(404)
        p = state.reports / f"{rid}{suffix}"
        if not p.exists():
            raise HTTPException(404, "Report not found.")
        return p

    @app.get("/reports/{rid}", response_class=HTMLResponse)
    def report_html(rid: str):
        return FileResponse(_report_file(rid, ".html"), media_type="text/html")

    @app.get("/reports/{rid}/download")
    def report_download(rid: str):
        return FileResponse(_report_file(rid, ".html"), media_type="text/html",
                            filename=f"similarity-report-{rid[:8]}.html")

    @app.get("/api/reports/{rid}")
    def report_json(rid: str):
        return JSONResponse(json.loads(_report_file(rid, ".json").read_text(encoding="utf-8")))

    @app.delete("/api/reports/{rid}")
    def report_delete(rid: str):
        _report_file(rid, ".html")
        for suffix in (".html", ".json", ".meta.json"):
            (state.reports / f"{rid}{suffix}").unlink(missing_ok=True)
        return {"deleted": rid}

    return app


def _is_plagcheck(url: str) -> bool:
    try:
        import httpx

        return httpx.get(url + "/api/status", timeout=3).json().get("version") is not None
    except Exception:
        return False


def run(host: str = "127.0.0.1", port: int = 8765, data_dir: str | None = None,
        open_browser: bool = True) -> int:
    import socket

    import uvicorn

    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}"
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            if _is_plagcheck(url):
                print(f"\n  plagcheck is already running at {url}  (opening it)\n")
                if open_browser:
                    webbrowser.open(url)
                return 0
            print(f"\n  port {port} is used by another program. Try: plagcheck serve --port "
                  f"{port + 1}\n")
            return 1

    app = create_app(data_dir)
    print(f"\n  plagcheck {__version__} is running at {url}")
    print(f"  data folder: {app.state.plag.data}")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("  warning: listening on a network address; anyone who can reach it can use it")
    print("  press Ctrl+C to stop\n")
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":  # pragma: no cover
    run()
