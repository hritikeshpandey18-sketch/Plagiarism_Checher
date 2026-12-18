"""Turn any supported file into a Document: its text, plus any images it contains.

Text documents   .pdf .docx .odt .odp .ods .pptx .xlsx .rtf .epub .html .txt .md .tex .csv ...
Source code      .py .js .ts .java .c .cpp .cs .go .rs .rb .php .swift .kt .sql ... (kind="code")
Images           .png .jpg .jpeg .gif .bmp .webp .tif .tiff                          (kind="image")

Images embedded in PDF, Word, PowerPoint, Excel, OpenDocument and EPUB files are
extracted too, so a copied figure or photo is found even inside a report.
Images and scanned PDFs can be OCR'd (optional `rapidocr-onnxruntime` package).
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".tex", ".csv", ".tsv", ".json", ".xml",
             ".yaml", ".yml", ".log", ".ini", ".srt", ".vtt"}
DOC_EXTS = {".pdf", ".docx", ".docm", ".odt", ".odp", ".ods", ".pptx", ".xlsx", ".rtf",
            ".epub", ".html", ".htm", ".xhtml"}
CODE_EXTS = {".py", ".pyw", ".ipynb", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".java", ".c",
             ".h", ".cpp", ".cc", ".cxx", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift",
             ".kt", ".kts", ".scala", ".m", ".r", ".jl", ".lua", ".pl", ".sh", ".bash", ".ps1",
             ".sql", ".dart", ".vb", ".fs", ".hs", ".ex", ".exs", ".erl", ".clj", ".css",
             ".scss", ".vue", ".svelte", ".asm", ".f90", ".pas", ".groovy", ".sol"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".jfif", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
SUPPORTED = TEXT_EXTS | DOC_EXTS | CODE_EXTS | IMAGE_EXTS

MAX_EMBEDDED_IMAGES = 300
MAX_IMAGE_BYTES = 40 * 1024 * 1024


class ExtractionError(Exception):
    pass


@dataclass(frozen=True)
class ImageItem:
    name: str  # e.g. "photo.jpg" or "report.pdf / page 3 / Im1.png"
    data: bytes  # encoded image file bytes (png, jpeg, ...)
    origin: str = ""  # where in the document it was found
    digest: str = ""  # sha256 of the original file, when `data` is a stored, resized copy
    original_size: tuple[int, int] | None = None  # (w, h) of the original, likewise

    @property
    def sha256(self) -> str:
        return self.digest or hashlib.sha256(self.data).hexdigest()


@dataclass
class Document:
    name: str
    text: str
    path: str = ""
    pages: int | None = None
    warnings: tuple[str, ...] = ()
    kind: str = "text"  # text | code | image
    images: tuple[ImageItem, ...] = ()
    language: str = ""  # for code: the file extension without the dot

    @property
    def sha256(self) -> str:
        h = hashlib.sha256(self.kind.encode() + b"\0" + self.text.encode("utf-8"))
        for im in self.images:
            h.update(im.sha256.encode())
        return h.hexdigest()


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # re-join words hyphenated across lines
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_code(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return text.strip("\n")


def _decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _read_text_file(path: Path) -> str:
    return _decode(path.read_bytes())


# ------------------------------------------------------------------ PDF


def _pdf(path: Path, want_images: bool) -> tuple[str, int, list[str], list[ImageItem]]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as e:  # pragma: no cover
        raise ExtractionError("PDF support needs pypdf: pip install pypdf") from e
    warnings: list[str] = []
    images: list[ImageItem] = []
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("PDF is password-protected")
        pages = []
        for i, page in enumerate(reader.pages):
            try:
                pages.append(page.extract_text() or "")
            except Exception as e:  # one broken page should not sink the document
                warnings.append(f"page {i + 1} could not be read ({type(e).__name__})")
                pages.append("")
            if want_images and len(images) < MAX_EMBEDDED_IMAGES:
                try:
                    for im in page.images:
                        if len(images) >= MAX_EMBEDDED_IMAGES:
                            break
                        if len(im.data) <= MAX_IMAGE_BYTES:
                            images.append(ImageItem(f"{path.name} / page {i + 1} / {im.name}",
                                                    _as_image_file(im), f"page {i + 1}"))
                except Exception:  # unsupported image filters etc.: skip the images only
                    pass
    except PdfReadError as e:
        raise ExtractionError(f"not a readable PDF: {e}") from e
    text = "\n\n".join(pages)
    return text, len(pages), warnings, images


def _as_image_file(im) -> bytes:
    """pypdf gives raw data for some filters; re-encode through Pillow when that happens."""
    data = im.data
    if data[:4] in (b"\x89PNG", b"GIF8") or data[:2] == b"\xff\xd8":
        return data
    try:
        import io

        buf = io.BytesIO()
        im.image.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return data


def _scanned(text: str, pages: int) -> bool:
    return len(re.findall(r"\w+", text)) < 20 * max(1, pages) // 4


# ------------------------------------------------------------------ Office / OpenDocument

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_TEXT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _zip_images(z: zipfile.ZipFile, doc_name: str, folders: tuple[str, ...]) -> list[ImageItem]:
    out = []
    for info in z.infolist():
        n = info.filename
        if (n.startswith(folders) and PurePosixPath(n).suffix.lower() in IMAGE_EXTS
                and info.file_size <= MAX_IMAGE_BYTES):
            out.append(ImageItem(f"{doc_name} / {PurePosixPath(n).name}", z.read(n),
                                 PurePosixPath(n).name))
            if len(out) >= MAX_EMBEDDED_IMAGES:
                break
    return out


def _open_zip(path: Path, what: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ExtractionError(f"not a readable {what} file: {e}") from e


def _docx_para(para) -> str:
    buf = []
    for el in para.iter():
        if el.tag == f"{_W}t" and el.text:
            buf.append(el.text)
        elif el.tag == f"{_W}tab":
            buf.append("\t")
        elif el.tag in (f"{_W}br", f"{_W}cr"):
            buf.append("\n")
    return "".join(buf)


def _docx_block(el, out: list[str]) -> None:
    """Paragraphs in document order; each table row becomes one line, cells joined by " | "."""
    for child in el:
        if child.tag == f"{_W}p":
            out.append(_docx_para(child))
        elif child.tag == f"{_W}tbl":
            for tr in child.iter(f"{_W}tr"):
                cells = [" ".join(t for t in (_docx_para(p).strip() for p in tc.iter(f"{_W}p")) if t)
                         for tc in tr.findall(f"{_W}tc")]
                if any(cells):
                    out.append(" | ".join(cells))
            out.append("")
        else:  # content controls, custom XML, the body itself
            _docx_block(child, out)


def _docx(path: Path) -> tuple[str, list[ImageItem]]:
    with _open_zip(path, ".docx") as z:
        try:
            names = z.namelist()
            parts = ["word/document.xml"] + sorted(
                n for n in names if re.fullmatch(r"word/(footnotes|endnotes)\.xml", n))
            out: list[str] = []
            for part in parts:
                if part in names:
                    _docx_block(ET.fromstring(z.read(part)), out)
            return "\n".join(out), _zip_images(z, path.name, ("word/media/",))
        except (KeyError, ET.ParseError) as e:
            raise ExtractionError(f"not a readable .docx file: {e}") from e


def _num_key(name: str) -> tuple:
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name))


def _pptx(path: Path) -> tuple[str, int, list[ImageItem]]:
    with _open_zip(path, ".pptx") as z:
        try:
            slides = sorted((n for n in z.namelist()
                             if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=_num_key)
            out = []
            for k, s in enumerate(slides, 1):
                root = ET.fromstring(z.read(s))
                paras = ["".join(t.text or "" for t in p.iter(f"{_A}t")) for p in root.iter(f"{_A}p")]
                notes = f"ppt/notesSlides/notesSlide{k}.xml"
                if notes in z.namelist():
                    nroot = ET.fromstring(z.read(notes))
                    paras += ["".join(t.text or "" for t in p.iter(f"{_A}t"))
                              for p in nroot.iter(f"{_A}p")]
                out.append("\n".join(p for p in paras if p.strip()))
            return "\n\n".join(out), len(slides), _zip_images(z, path.name, ("ppt/media/",))
        except (KeyError, ET.ParseError) as e:
            raise ExtractionError(f"not a readable .pptx file: {e}") from e


def _xlsx(path: Path) -> tuple[str, list[ImageItem]]:
    with _open_zip(path, ".xlsx") as z:
        try:
            shared: list[str] = []
            if "xl/sharedStrings.xml" in z.namelist():
                root = ET.fromstring(z.read("xl/sharedStrings.xml"))
                shared = ["".join(t.text or "" for t in si.iter(f"{_S}t"))
                          for si in root.iter(f"{_S}si")]
            sheets = sorted((n for n in z.namelist()
                             if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=_num_key)
            out = []
            for s in sheets:
                root = ET.fromstring(z.read(s))
                for row in root.iter(f"{_S}row"):
                    cells = []
                    for c in row.iter(f"{_S}c"):
                        t = c.get("t")
                        v = c.find(f"{_S}v")
                        if t == "s" and v is not None and v.text and v.text.isdigit():
                            i = int(v.text)
                            cells.append(shared[i] if i < len(shared) else "")
                        elif t == "inlineStr":
                            cells.append("".join(x.text or "" for x in c.iter(f"{_S}t")))
                        elif v is not None and v.text:
                            cells.append(v.text)
                    if any(cells):
                        out.append("\t".join(cells))
                out.append("")
            return "\n".join(out), _zip_images(z, path.name, ("xl/media/",))
        except (KeyError, ET.ParseError) as e:
            raise ExtractionError(f"not a readable .xlsx file: {e}") from e


def _odf(path: Path) -> tuple[str, list[ImageItem]]:
    with _open_zip(path, "OpenDocument") as z:
        try:
            root = ET.fromstring(z.read("content.xml"))
        except (KeyError, ET.ParseError) as e:
            raise ExtractionError(f"not a readable OpenDocument file: {e}") from e
        out = []
        for el in root.iter():
            if el.tag in (f"{_TEXT_NS}p", f"{_TEXT_NS}h"):
                out.append("".join(el.itertext()))
        return "\n".join(out), _zip_images(z, path.name, ("Pictures/",))


def _epub(path: Path) -> tuple[str, list[ImageItem]]:
    with _open_zip(path, ".epub") as z:
        names = z.namelist()
        order: list[str] = []
        try:
            container = ET.fromstring(z.read("META-INF/container.xml"))
            opf_path = next(el.get("full-path") for el in container.iter()
                            if el.tag.endswith("rootfile"))
            opf = ET.fromstring(z.read(opf_path))
            base = str(PurePosixPath(opf_path).parent)
            items = {el.get("id"): el.get("href") for el in opf.iter() if el.tag.endswith("item")}
            for el in opf.iter():
                if el.tag.endswith("itemref") and el.get("idref") in items:
                    href = items[el.get("idref")]
                    order.append(href if base in ("", ".") else f"{base}/{href}")
        except (KeyError, ET.ParseError, StopIteration):
            pass
        order = [n for n in order if n in names] or sorted(
            (n for n in names if n.lower().endswith((".xhtml", ".html", ".htm"))), key=_num_key)
        text = "\n\n".join(_html(_decode(z.read(n))) for n in order)
        return text, _zip_images(z, path.name, ("",))


# ------------------------------------------------------------------ HTML / RTF


class _HTMLText(HTMLParser):
    _SKIP = {"script", "style", "noscript", "template", "svg", "head"}
    _BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section",
              "article", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self.skip += 1
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self.skip:
            self.skip -= 1
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _html(raw: str) -> str:
    p = _HTMLText()
    p.feed(raw)
    return "".join(p.out)


_RTF_SKIP_DESTS = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer",
                   "headerl", "headerr", "footerl", "footerr", "listtable", "listoverridetable",
                   "rsidtbl", "generator", "xmlnstbl", "themedata", "colorschememapping",
                   "latentstyles", "datastore", "object", "fldinst", "filetbl", "revtbl"}
_RTF_TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([^\\{}]+)",
                        re.DOTALL)


def _rtf(raw: str) -> str:
    """Plain text from RTF: enough for prose written in Word, WordPad or TextEdit."""
    out: list[str] = []
    stack: list[tuple[bool, int]] = []
    skip, uc, pending_skip = False, 1, 0
    for word, arg, hexc, sym, brace, text in _RTF_TOKEN.findall(raw):
        if brace == "{":
            stack.append((skip, uc))
        elif brace == "}":
            skip, uc = stack.pop() if stack else (False, 1)
        elif sym:
            if sym == "*":
                skip = True
            elif not skip and sym in "\\{}":
                out.append(sym)
            elif not skip and sym == "~":
                out.append(" ")
            elif not skip and sym in "\n\r":
                out.append("\n")
        elif word:
            if word in _RTF_SKIP_DESTS:
                skip = True
            elif skip:
                continue
            elif word in ("par", "line", "sect", "page", "row"):
                out.append("\n")
            elif word in ("tab", "cell"):
                out.append("\t")
            elif word == "uc":
                uc = int(arg or 1)
            elif word == "u" and arg:
                out.append(chr(int(arg) % 65536))
                pending_skip = uc
            elif word in ("emdash", "endash"):
                out.append("—" if word == "emdash" else "–")
            elif word in ("lquote", "rquote"):
                out.append("'")
            elif word in ("ldblquote", "rdblquote"):
                out.append('"')
        elif hexc:
            if pending_skip:
                pending_skip -= 1
            elif not skip:
                out.append(bytes([int(hexc, 16)]).decode("cp1252", errors="replace"))
        elif text and not skip:
            if pending_skip:
                n = min(pending_skip, len(text))
                text, pending_skip = text[n:], pending_skip - n
            out.append(text.replace("\r", "").replace("\n", ""))
    return "".join(out)


def _ipynb(raw: str) -> str:
    import json

    try:
        nb = json.loads(raw)
    except ValueError as e:
        raise ExtractionError(f"not a readable notebook: {e}") from e
    cells = []
    for c in nb.get("cells", []):
        if c.get("cell_type") == "code":
            src = c.get("source", "")
            cells.append("".join(src) if isinstance(src, list) else str(src))
    return "\n\n".join(cells)


# ------------------------------------------------------------------ entry points


def extract(path: str | Path, *, images: bool = True, ocr: bool = False) -> Document:
    """Read one file. `images`: also collect embedded images. `ocr`: read text from images
    and scanned PDFs (needs the optional OCR package; a warning is added if it is missing)."""
    path = Path(path)
    if not path.is_file():
        raise ExtractionError(f"file not found: {path}")
    ext = path.suffix.lower()
    pages, warnings, imgs = None, [], []
    kind, language = "text", ""

    if ext == ".pdf":
        text, pages, warnings, imgs = _pdf(path, images or ocr)
        if _scanned(text, pages):
            if ocr and imgs:
                from plagcheck import ocr as _ocr

                got, warn = _ocr.read_many([im.data for im in imgs])
                if warn:
                    warnings.append(warn)
                if got.strip():
                    text = got
                    warnings.append("this looks like a scanned PDF; its text was read with OCR, "
                                    "which can contain recognition errors")
            else:
                warnings.append(
                    "very little text could be extracted; this may be a scanned PDF. Turn on OCR "
                    "(--ocr, or the OCR switch in the web app) to read it")
        if not images:
            imgs = []
    elif ext in (".docx", ".docm"):
        text, imgs = _docx(path)
    elif ext == ".pptx":
        text, pages, imgs = _pptx(path)
    elif ext == ".xlsx":
        text, imgs = _xlsx(path)
    elif ext in (".odt", ".odp", ".ods"):
        text, imgs = _odf(path)
    elif ext == ".epub":
        text, imgs = _epub(path)
    elif ext in (".html", ".htm", ".xhtml"):
        text = _html(_read_text_file(path))
    elif ext == ".rtf":
        text = _rtf(_read_text_file(path))
    elif ext in IMAGE_EXTS:
        kind = "image"
        data = path.read_bytes()
        if len(data) > MAX_IMAGE_BYTES:
            raise ExtractionError("image is larger than 40 MB")
        imgs = [ImageItem(path.name, data, "")]
        text = ""
        if ocr:
            from plagcheck import ocr as _ocr

            text, warn = _ocr.read_many([data])
            if warn:
                warnings.append(warn)
    elif ext in CODE_EXTS:
        kind, language = "code", ext[1:]
        raw = _read_text_file(path)
        text = _ipynb(raw) if ext == ".ipynb" else raw
    elif ext in TEXT_EXTS:
        text = _read_text_file(path)
    else:
        raise ExtractionError(
            f"unsupported file type '{ext or path.name}'. Supported: documents "
            f"({', '.join(sorted(DOC_EXTS | TEXT_EXTS))}), code ({len(CODE_EXTS)} languages) "
            f"and images ({', '.join(sorted(IMAGE_EXTS))})"
        )

    text = _clean_code(text) if kind == "code" else _clean(text)
    if not text and not imgs:
        warnings.append("no text or images found in this file")
    return Document(path.name, text, str(path.resolve()), pages, tuple(warnings), kind,
                    tuple(imgs) if images or kind == "image" else (), language)


def from_text(name: str, text: str, kind: str = "text") -> Document:
    if kind == "code":
        return Document(name, _clean_code(text), kind="code",
                        language=Path(name).suffix.lstrip(".").lower())
    return Document(name, _clean(text))


def from_image(name: str, data: bytes) -> Document:
    return Document(name, "", kind="image", images=(ImageItem(name, data),))


def collect(paths: list[str | Path]) -> tuple[list[Path], list[str]]:
    """Expand files and folders (recursively) into supported files. Returns (files, skipped)."""
    files: list[Path] = []
    skipped: list[str] = []
    for p in map(Path, paths):
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if not f.is_file() or f.name.startswith(("~$", ".")):
                    continue
                if any(part in ("__pycache__", "node_modules", ".git", ".venv")
                       for part in f.parts):
                    continue
                if f.suffix.lower() in SUPPORTED:
                    files.append(f)
                else:
                    skipped.append(str(f))
        elif p.is_file():
            files.append(p)
        else:
            skipped.append(f"{p} (not found)")
    seen, unique = set(), []
    for f in files:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique, skipped
