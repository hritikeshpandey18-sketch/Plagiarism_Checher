"""Command-line interface.

    plagcheck serve                                         # the web app (drag and drop)
    plagcheck check essay.pdf --against sources/            # one file vs files/folders
    plagcheck check photo.jpg --against portfolio/          # images: edited copies, crops...
    plagcheck check main.py --against other_students/       # source code
    plagcheck check essay.docx --corpus corpus.db           # vs a saved library
    plagcheck compare a.pdf b.docx                          # two files
    plagcheck cross submissions/ --template question.docx   # every file vs every other
    plagcheck corpus add corpus.db papers/ old_submissions/ # build the library
    plagcheck benchmark                                     # measure accuracy on a public corpus
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import webbrowser
from pathlib import Path

from plagcheck import __version__, report
from plagcheck.corpus import Corpus
from plagcheck.engine import check, config_for, cross_check
from plagcheck.extract import (CODE_EXTS, DOC_EXTS, IMAGE_EXTS, TEXT_EXTS, Document,
                               ExtractionError, collect, extract)
from plagcheck.matcher import Config, prepare

EXIT_THRESHOLD = 3


def _err(msg: str) -> None:
    print(f"plagcheck: {msg}", file=sys.stderr)


def _ocr_for_query(a: argparse.Namespace) -> bool:
    if a.no_ocr:
        return False
    if a.ocr:
        return True
    from plagcheck import ocr

    return ocr.available()  # auto: read text in the checked image / scanned PDF if possible


def _load_many(paths: list[str], what: str, a: argparse.Namespace | None = None) -> list[Document]:
    files, skipped = collect(paths)
    for s in skipped:
        _err(f"skipped {s}")
    use_ocr = bool(a and getattr(a, "ocr", False))
    use_images = not (a and getattr(a, "no_images", False))
    docs = []
    for f in files:
        try:
            d = extract(f, images=use_images, ocr=use_ocr)
        except ExtractionError as e:
            _err(f"skipped {f}: {e}")
            continue
        for w in d.warnings:
            _err(f"{f.name}: {w}")
        if d.text or d.images:
            docs.append(d)
    if paths and not docs:
        _err(f"no readable {what} found in: {', '.join(paths)}")
    return docs


def _config(a: argparse.Namespace) -> Config:
    return Config(
        ngram=a.ngram,
        min_words=a.min_words,
        paraphrase=not a.no_paraphrase,
        rewrite=not a.no_rewrite,
        exclude_quotes=not a.include_quotes,
        exclude_references=not a.include_references,
    )


def _write(path: str | None, content: str, label: str, open_it: bool = False) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    print(f"  {label}: {p.resolve()}")
    if open_it:
        webbrowser.open(p.resolve().as_uri())


def _color(a: argparse.Namespace) -> bool:
    return not a.no_color and sys.stdout.isatty() and "NO_COLOR" not in os.environ


def cmd_check(a: argparse.Namespace) -> int:
    cfg = _config(a)
    try:
        doc = extract(a.document, images=not a.no_images, ocr=_ocr_for_query(a))
    except ExtractionError as e:
        _err(str(e))
        return 1
    for w in doc.warnings:
        _err(w)
    if not doc.text and not doc.images:
        return 1
    if not a.against and not a.corpus and not a.web:
        _err("nothing to check against: give --web (search the internet), --against "
             "FILES/FOLDERS and/or --corpus DB")
        return 1

    t0 = time.perf_counter()
    sources = _load_many(a.against or [], "sources", a)
    templates = _load_many(a.template or [], "template files")
    qcfg = config_for(doc, cfg)
    query = prepare(doc, qcfg)
    n_files = len(sources)
    corpus_size = 0
    if a.corpus:
        if not Path(a.corpus).exists():
            _err(f"corpus not found: {a.corpus} (create it with `plagcheck corpus add`)")
            return 1
        try:
            corpus = Corpus(a.corpus, cfg)
        except ValueError as e:
            _err(str(e))
            return 1
        with corpus:
            found, itself = corpus.candidate_documents(doc, cfg, limit=a.max_candidates,
                                                       images=not a.no_images)
            for i in itself:
                print(f"  note: this file is already in the corpus (id {i}); "
                      "it is not compared with itself")
            sources += found
            corpus_size = len(corpus)
        print(f"  corpus: {corpus_size} documents, {len(found)} candidate(s)")

    web_docs: list[Document] = []
    if a.web:
        from plagcheck import websearch

        keys = websearch.SearchKeys.from_env()
        print(f"  searching the internet ({', '.join(keys.providers())})...")
        web_docs, problems = websearch.web_sources(
            doc, keys, progress=None)
        for w in problems:
            _err(w)
        print(f"  {len(web_docs)} web page(s) and paper(s) downloaded")
        sources += web_docs

    result = check(doc, sources, cfg, templates, query=query, images=not a.no_images)
    result.web_searched, result.web_pages = bool(a.web), len(web_docs)
    if a.corpus or a.web:
        result.sources_checked = n_files + corpus_size + len(web_docs)  # the index screened every document
    print(report.terminal_check(result, _color(a)))
    print(f"  checked in {time.perf_counter() - t0:.2f}s")

    html_path = a.html if a.html is not None else f"{Path(doc.name).stem}_similarity_report.html"
    _write(None if a.no_html else html_path, report.check_html(result), "HTML report", a.open)
    _write(a.json, report.to_json(report.check_to_dict(result, qcfg)), "JSON report")

    if a.fail_above is not None and max(result.overall, result.image_similarity) * 100 >= a.fail_above:
        return EXIT_THRESHOLD
    return 0


def cmd_compare(a: argparse.Namespace) -> int:
    a.document, a.against, a.corpus, a.template, a.max_candidates = a.a, [a.b], None, None, 0
    a.web = False
    return cmd_check(a)


def cmd_cross(a: argparse.Namespace) -> int:
    cfg = _config(a)
    docs = _load_many(a.paths, "documents", a)
    if len(docs) < 2:
        _err("cross-checking needs at least two readable documents")
        return 1
    templates = _load_many(a.template or [], "template files")
    t0 = time.perf_counter()
    result = cross_check(docs, cfg, templates, min_similarity=0.0, images=not a.no_images)
    print(report.terminal_cross(result, _color(a), top=a.top))
    print(f"  checked in {time.perf_counter() - t0:.2f}s")
    html_path = a.html if a.html is not None else "cross_check_report.html"
    _write(None if a.no_html else html_path, report.cross_html(result), "HTML report", a.open)
    _write(a.json, report.to_json(report.cross_to_dict(result)), "JSON report")
    if a.fail_above is not None and result.pairs and result.pairs[0].similarity * 100 >= a.fail_above:
        return EXIT_THRESHOLD
    return 0


def cmd_corpus(a: argparse.Namespace) -> int:
    cfg = Config(ngram=a.ngram)
    if a.action != "add" and not Path(a.db).exists():
        _err(f"corpus not found: {a.db}")
        return 1
    try:
        corpus = Corpus(a.db, cfg)
    except ValueError as e:
        _err(str(e))
        return 1
    with corpus:
        if a.action == "add":
            added = dup = 0
            for d in _load_many(a.paths, "documents", a):
                _, new = corpus.add(d)
                added += new
                dup += not new
                print(f"  {'added    ' if new else 'duplicate'}  {d.name}")
            print(f"\n  {added} added, {dup} already present. Corpus now has {len(corpus)} "
                  f"documents and {corpus.image_count()} images.")
        elif a.action == "list":
            for e in corpus.entries():
                size = f"{e.words:>7,} {'tokens' if e.kind == 'code' else 'words '}"
                imgs = f"  {e.images} image(s)" if e.images else ""
                print(f"  {e.id:>5}  {e.kind:<5}  {size}  {e.added_at}  {e.name}{imgs}")
            print(f"\n  {len(corpus)} documents, {corpus.image_count()} images")
        elif a.action == "remove":
            for i in a.ids:
                print(f"  {'removed' if corpus.remove(i) else 'not found'}  {i}")
    return 0


def cmd_serve(a: argparse.Namespace) -> int:
    try:
        from plagcheck.web.app import run
    except ImportError as e:
        _err(f"the web app needs extra packages ({e.name}): pip install fastapi uvicorn "
             "python-multipart")
        return 1
    return run(host=a.host, port=a.port, data_dir=a.data, open_browser=not a.no_browser)


def cmd_benchmark(a: argparse.Namespace) -> int:
    from plagcheck import benchmark

    data = Path(a.data) if a.data else None
    if data and not (data / "file_information.csv").exists():
        _err(f"{data} does not contain the corpus (file_information.csv is missing)")
        return 2
    try:
        if data is None:
            print("Getting the Clough & Stevenson corpus (115 KB, downloaded once)...",
                  file=sys.stderr)
            data = benchmark.download()
        res = benchmark.run(data, Config(paraphrase=not a.no_paraphrase,
                                         rewrite=not a.no_rewrite))
    except Exception as e:  # network or corpus problems: explain, do not dump a traceback
        _err(f"benchmark failed: {e}")
        return 2
    home = Path(os.environ.get("PLAGCHECK_HOME") or Path.home() / ".plagcheck")
    benchmark.save(res, home / "benchmark.json")  # the web app's Accuracy tab shows it
    if a.json:
        _write(a.json, report.to_json(res.to_json()), "results")
    print(benchmark.summary(res))
    return 0


def cmd_formats(a: argparse.Namespace) -> int:
    from plagcheck import ocr

    def show(title: str, exts: set[str]) -> None:
        print(f"  {title}\n    " + " ".join(sorted(exts)) + "\n")

    print()
    show("Documents (text and embedded images)", DOC_EXTS)
    show("Plain text and data", TEXT_EXTS)
    show("Source code (renamed identifiers and reformatting are seen through)", CODE_EXTS)
    show("Images (edited, flipped, rotated, cropped and pasted copies)", IMAGE_EXTS)
    print(f"  OCR for images and scanned PDFs: "
          f"{'available' if ocr.available() else 'not installed (pip install rapidocr-onnxruntime)'}\n")
    return 0


def _common(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("matching")
    g.add_argument("--min-words", type=int, default=8,
                   help="shortest matching passage to report (default 8; x4 in tokens for code)")
    g.add_argument("--ngram", type=int, default=5, help="words per fingerprint (default 5)")
    g.add_argument("--no-paraphrase", action="store_true",
                   help="only report verbatim and near-verbatim copying")
    g.add_argument("--no-rewrite", action="store_true",
                   help="skip the sentence-level search for heavily reworded text")
    g.add_argument("--include-quotes", action="store_true",
                   help="count text inside quotation marks (excluded by default)")
    g.add_argument("--include-references", action="store_true",
                   help="count the bibliography / references section (excluded by default)")
    g.add_argument("--template", nargs="+", metavar="FILE",
                   help="assignment text, starter code or provided material to ignore")
    g.add_argument("--no-images", action="store_true", help="do not compare images")
    g.add_argument("--ocr", action="store_true",
                   help="read text in every image and scanned PDF, sources included (slower)")
    g.add_argument("--no-ocr", action="store_true",
                   help="never OCR (by default the checked file is OCR'd if OCR is installed)")
    o = p.add_argument_group("output")
    o.add_argument("--html", metavar="FILE",
                   help="HTML report path (default: <document>_similarity_report.html)")
    o.add_argument("--no-html", action="store_true", help="do not write an HTML report")
    o.add_argument("--json", metavar="FILE", help="also write a JSON report")
    o.add_argument("--open", action="store_true", help="open the HTML report in a browser")
    o.add_argument("--fail-above", type=float, metavar="PCT",
                   help=f"exit with code {EXIT_THRESHOLD} if similarity is at least PCT percent")
    o.add_argument("--no-color", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="plagcheck",
        description="Find copied text, code and images in documents, source files and pictures. "
                    "Runs locally: nothing leaves your computer.",
    )
    p.add_argument("--version", action="version", version=f"plagcheck {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("serve", help="start the web app in your browser")
    s.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default 127.0.0.1: this computer only)")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--data", metavar="DIR",
                   help="where the library and saved reports live (default ~/.plagcheck)")
    s.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    s.set_defaults(func=cmd_serve)

    c = sub.add_parser("check", help="check one file against files, folders or a corpus")
    c.add_argument("document")
    c.add_argument("--against", nargs="+", metavar="PATH", help="source files or folders")
    c.add_argument("--corpus", metavar="DB", help="corpus database built with `corpus add`")
    c.add_argument("--web", action="store_true",
                   help="also search the internet for sources: academic papers (OpenAlex, free) "
                        "and, with BRAVE_API_KEY or GOOGLE_API_KEY + GOOGLE_CSE_ID set, the whole "
                        "web. Sends short excerpts of the document to these search services.")
    c.add_argument("--max-candidates", type=int, default=50,
                   help="corpus documents to align in full (default 50)")
    _common(c)
    c.set_defaults(func=cmd_check)

    m = sub.add_parser("compare", help="compare two files")
    m.add_argument("a")
    m.add_argument("b")
    _common(m)
    m.set_defaults(func=cmd_compare)

    x = sub.add_parser("cross", help="compare every file with every other (e.g. submissions)")
    x.add_argument("paths", nargs="+", metavar="PATH")
    x.add_argument("--top", type=int, default=20, help="pairs to list in the terminal")
    _common(x)
    x.set_defaults(func=cmd_cross)

    k = sub.add_parser("corpus", help="manage a corpus (library) of files to check against")
    k.add_argument("action", choices=["add", "list", "remove"])
    k.add_argument("db")
    k.add_argument("paths", nargs="*", metavar="PATH_OR_ID")
    k.add_argument("--ngram", type=int, default=5)
    k.add_argument("--ocr", action="store_true", help="read text in images and scanned PDFs")
    k.set_defaults(func=cmd_corpus)

    b = sub.add_parser("benchmark", help="measure accuracy on a public labelled corpus")
    b.add_argument("--data", metavar="DIR", help="corpus folder (default: download it once)")
    b.add_argument("--json", metavar="FILE", help="also write every score to a JSON file")
    b.add_argument("--no-rewrite", action="store_true",
                   help="switch off the sentence-level tier, to see what it adds")
    b.add_argument("--no-paraphrase", action="store_true",
                   help="switch off the paraphrase tier, to see what it adds")
    b.set_defaults(func=cmd_benchmark)

    f = sub.add_parser("formats", help="list supported file types")
    f.set_defaults(func=cmd_formats)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    a = build_parser().parse_args(argv)
    if a.command == "corpus":
        if a.action == "remove":
            try:
                a.ids = [int(x) for x in a.paths]
            except ValueError:
                _err("corpus remove takes document ids (see `corpus list`)")
                return 1
        elif a.action == "add" and not a.paths:
            _err("corpus add needs at least one file or folder")
            return 1
    try:
        return a.func(a)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
