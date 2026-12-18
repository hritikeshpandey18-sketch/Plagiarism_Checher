"""Generate textured test images and edited copies of them (no downloads needed).

Used by the demo (make_samples.py) and the tests.
"""

from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps


def scene(seed: int, size: tuple[int, int] = (800, 600)) -> Image.Image:
    """A busy, photo-like picture: gradient sky, hills, shapes and labels."""
    rnd = random.Random(seed)
    w, h = size
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    top = tuple(rnd.randint(40, 200) for _ in range(3))
    bottom = tuple(rnd.randint(40, 200) for _ in range(3))
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    for _ in range(3):  # hills
        base = rnd.randint(h // 2, h)
        pts = [(0, h)] + [(x, base - rnd.randint(0, h // 3)) for x in range(0, w + 80, 80)] + [(w, h)]
        d.polygon(pts, fill=tuple(rnd.randint(0, 255) for _ in range(3)))
    for _ in range(45):
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        r = rnd.randint(8, 70)
        col = tuple(rnd.randint(0, 255) for _ in range(3))
        shape = rnd.random()
        if shape < 0.4:
            d.ellipse([x - r, y - r, x + r, y + r], fill=col, outline=(0, 0, 0), width=2)
        elif shape < 0.8:
            d.rectangle([x - r, y - r // 2, x + r, y + r // 2], fill=col, outline=(255, 255, 255))
        else:
            d.polygon([(x, y - r), (x + r, y + r), (x - r, y + r)], fill=col)
    font = ImageFont.load_default()
    for _ in range(12):
        d.text((rnd.randint(0, w - 80), rnd.randint(0, h - 20)),
               "".join(rnd.choice("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789") for _ in range(6)),
               fill=tuple(rnd.randint(0, 255) for _ in range(3)), font=font)
    return im.filter(ImageFilter.SMOOTH)


def encode(im: Image.Image, fmt: str = "PNG", **kw) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format=fmt, **kw)
    return buf.getvalue()


def edits(im: Image.Image) -> dict[str, Image.Image]:
    """Typical ways people disguise a copied image."""
    w, h = im.size
    return {
        "resized_jpeg": im.resize((w // 2, h // 2)),
        "brighter": ImageEnhance.Contrast(ImageEnhance.Brightness(im).enhance(1.25)).enhance(1.2),
        "grayscale": ImageOps.grayscale(im).convert("RGB"),
        "mirrored": ImageOps.mirror(im),
        "rotated90": im.rotate(90, expand=True),
        "cropped": im.crop((w * 0.15, h * 0.2, w * 0.8, h * 0.85)),
        "rotated15": im.rotate(15, expand=True, fillcolor=(255, 255, 255)),
    }


def collage(inner: Image.Image, seed: int) -> Image.Image:
    """`inner` shrunk and pasted into another picture, as in a poster or slide."""
    bg = scene(seed, (1000, 760))
    small = inner.resize((inner.width * 3 // 5, inner.height * 3 // 5))
    bg.paste(small, (380, 300))
    return bg
