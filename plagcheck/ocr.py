"""Optional OCR for images and scanned PDFs, using RapidOCR (pip-installable, no system binary).

    pip install rapidocr-onnxruntime

Everything runs locally. If the package is missing, callers get a warning instead of text.
"""

from __future__ import annotations

import io
import threading
from functools import lru_cache

_LOCK = threading.Lock()
MISSING = ("OCR is not installed, so text inside images was not read. "
           "Install it with: pip install rapidocr-onnxruntime")


@lru_cache(maxsize=1)
def _engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return None
    return RapidOCR()


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def _to_array(data: bytes):
    import numpy as np
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    im = im.convert("RGB")
    if max(im.size) > 2400:  # OCR is slow on huge scans and gains nothing
        im.thumbnail((2400, 2400))
    return np.asarray(im)[:, :, ::-1].copy()  # RGB -> BGR for the ONNX pipeline


def read(data: bytes) -> str:
    """Text found in one image, in reading order (top to bottom, left to right)."""
    engine = _engine()
    if engine is None:
        raise RuntimeError(MISSING)
    with _LOCK:  # the ONNX session is not guaranteed to be thread-safe
        result, _ = engine(_to_array(data))
    if not result:
        return ""
    boxes = []
    for box, text, _score in result:
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        boxes.append((min(ys), max(ys), min(xs), text))
    boxes.sort()
    lines: list[list[tuple[float, str]]] = []
    last_mid, last_h = None, 0.0
    for top, bottom, left, text in boxes:
        mid, h = (top + bottom) / 2, bottom - top
        if lines and last_mid is not None and abs(mid - last_mid) < max(h, last_h) * 0.5:
            lines[-1].append((left, text))
        else:
            lines.append([(left, text)])
            last_mid, last_h = mid, h
    return "\n".join(" ".join(t for _, t in sorted(line)) for line in lines)


def read_many(images: list[bytes]) -> tuple[str, str | None]:
    """OCR several images. Returns (text, warning or None)."""
    if not available():
        return "", MISSING
    out = []
    failed = 0
    for data in images:
        try:
            out.append(read(data))
        except Exception:
            failed += 1
    warn = f"OCR failed on {failed} image(s)" if failed else None
    return "\n\n".join(t for t in out if t), warn
