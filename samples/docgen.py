"""Write small but valid .docx, .pdf, .pptx, .xlsx and .rtf files, optionally with images.

Used to build the demo files and the test fixtures. Not a general-purpose writer.
Images are passed as JPEG or PNG bytes.
"""

from __future__ import annotations

import textwrap
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Default Extension="jpeg" ContentType="image/jpeg"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def _img_size(data: bytes) -> tuple[int, int]:
    import io

    from PIL import Image

    return Image.open(io.BytesIO(data)).size


def _img_ext(data: bytes) -> str:
    return "png" if data[:4] == b"\x89PNG" else "jpeg"


def _drawing(rid: str, k: int, data: bytes, width_emu: int = 5_000_000) -> str:
    w, h = _img_size(data)
    cy = int(width_emu * h / w)
    return (
        '<w:p><w:r><w:drawing><wp:inline><wp:extent cx="%d" cy="%d"/>'
        '<wp:docPr id="%d" name="Picture %d"/><a:graphic><a:graphicData '
        'uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
        '<pic:nvPicPr><pic:cNvPr id="%d" name="image%d"/><pic:cNvPicPr/></pic:nvPicPr>'
        '<pic:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData>'
        '</a:graphic></wp:inline></w:drawing></w:r></w:p>'
        % (width_emu, cy, k, k, k, k, rid, width_emu, cy)
    )


def make_docx(path: str | Path, text: str, images: list[bytes] = ()) -> Path:
    paras = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>'
        for line in text.split("\n")
    )
    rels = []
    for k, data in enumerate(images, 1):
        paras += _drawing(f"rIdImg{k}", k, data)
        rels.append(f'<Relationship Id="rIdImg{k}" Type="http://schemas.openxmlformats.org/'
                    f'officeDocument/2006/relationships/image" Target="media/image{k}.{_img_ext(data)}"/>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
           'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
           'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
           f"<w:body>{paras}</w:body></w:document>")
    path = Path(path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", doc)
        if images:
            z.writestr("word/_rels/document.xml.rels",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships '
                       'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       + "".join(rels) + "</Relationships>")
            for k, data in enumerate(images, 1):
                z.writestr(f"word/media/image{k}.{_img_ext(data)}", data)
    return path


def make_pptx(path: str | Path, slides: list[str], images: list[bytes] = ()) -> Path:
    """Slide text and pictures in PowerPoint's layout. Enough for text and image extraction;
    not a complete deck (no masters or themes), so PowerPoint itself may refuse to open it."""
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    path = Path(path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for k, body in enumerate(slides, 1):
            paras = "".join(f"<a:p><a:r><a:t>{escape(line)}</a:t></a:r></a:p>"
                            for line in body.split("\n"))
            z.writestr(f"ppt/slides/slide{k}.xml",
                       f'<p:sld xmlns:p="{p_ns}" xmlns:a="{a}"><p:cSld><p:spTree><p:sp><p:txBody>'
                       f"{paras}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>")
        for k, data in enumerate(images, 1):
            z.writestr(f"ppt/media/image{k}.{_img_ext(data)}", data)
    return path


def make_xlsx(path: str | Path, rows: list[list[str]]) -> Path:
    """Cells as shared strings (enough for extraction; not a complete workbook)."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    strings: list[str] = []
    xml_rows = []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, val in enumerate(row):
            strings.append(val)
            cells.append(f'<c r="{chr(65 + c)}{r}" t="s"><v>{len(strings) - 1}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    path = Path(path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}">' + "".join(
            f"<si><t>{escape(x)}</t></si>" for x in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   f'<worksheet xmlns="{ns}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>')
    return path


def make_rtf(path: str | Path, text: str) -> Path:
    def enc(ch: str) -> str:
        if ch in "\\{}":
            return "\\" + ch
        if ord(ch) < 128:
            return ch
        return f"\\u{ord(ch) if ord(ch) < 32768 else ord(ch) - 65536}?"

    body = "\\par\n".join("".join(enc(c) for c in line) for line in text.split("\n"))
    Path(path).write_text("{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Times New Roman;}}"
                          "{\\info{\\title Hidden title}}\\f0\\fs24 " + body + "}", encoding="ascii")
    return Path(path)


def _pdf_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(path: str | Path, text: str, chars_per_line: int = 90, lines_per_page: int = 48,
             images: list[bytes] = ()) -> Path:
    """Latin-1 text only (Helvetica / WinAnsi). Non-Latin-1 characters become '?'.
    Each image (JPEG bytes) goes on a page of its own after the text."""
    lines: list[str] = []
    for para in text.split("\n"):
        lines += textwrap.wrap(para, chars_per_line) or [""]
    pages = [lines[i : i + lines_per_page] for i in range(0, len(lines), lines_per_page)] or [[]]

    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # filled in below
    pages_obj = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    kids = []
    for page_lines in pages:
        ops = ["BT", "/F1 11 Tf", "14 TL", "56 790 Td"]
        for line in page_lines:
            ops.append(f"({_pdf_escape(line)}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1", errors="replace")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
            % (pages_obj, font, content)
        ))
    for k, data in enumerate(images, 1):
        w, h = _img_size(data)
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                  b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (w, h, len(data))
                  + data + b"\nendstream")
        dw = 480
        dh = int(dw * h / w)
        ops = b"q %d 0 0 %d 56 %d cm /Im%d Do Q" % (dw, dh, 790 - dh, k)
        content = add(b"<< /Length %d >>\nstream\n" % len(ops) + ops + b"\nendstream")
        kids.append(add(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /XObject << /Im%d %d 0 R >> >> /Contents %d 0 R >>"
            % (pages_obj, k, img, content)
        ))
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_obj
    objects[pages_obj - 1] = (b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids)
                              + b"] /Count %d >>" % len(kids))

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, catalog, xref)
    path = Path(path)
    path.write_bytes(bytes(out))
    return path
