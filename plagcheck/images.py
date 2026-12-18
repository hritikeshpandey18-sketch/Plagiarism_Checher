"""Find copied images: identical, edited, flipped, rotated, cropped or pasted into another picture.

Two complementary detectors run on every pair of images:

1. Perceptual hashes (pHash: DCT of a 32x32 greyscale; dHash: gradient signs of a 9x8
   greyscale). They survive resizing, recompression, format changes, brightness, contrast
   and colour edits. The query is hashed in all 8 orientations, so mirrored and rotated
   (90/180/270 degree) copies are found too.
2. Local features (ORB keypoints, OpenCV) aligned by a RANSAC similarity transform, then
   confirmed by correlating the aligned pixels. These find a copied *region*: a crop, a
   screenshot of part of an image, an image pasted into a larger figure, or one rotated by an
   arbitrary angle. The matched region is reported and outlined in the report.

Every image is normalised to at most 640 px on its longest side first, so results do not
depend on the resolution of the copy.
"""

from __future__ import annotations

import base64
import io
import math
from dataclasses import dataclass, field

from plagcheck.extract import ImageItem

MAX_SIDE = 640
THUMB_SIDE = 360
MIN_SIDE = 48  # icons, bullets and spacer images are ignored
MIN_STD = 4.0  # blank or near-uniform images are ignored

HASH_MATCH = 10.0  # mean pHash/dHash distance (of 64 bits) accepted without other evidence
MIN_INLIERS = 15
NCC_MATCH = 0.55  # correlation of the aligned images needed to confirm a feature match
MATCH_SCORE = 0.5

ORIENTATIONS = ("original", "mirrored", "rotated 90°", "rotated 90° and mirrored", "rotated 180°",
                "rotated 180° and mirrored", "rotated 270°", "rotated 270° and mirrored")


class ImageError(Exception):
    pass


def _deps():
    try:
        import cv2
        import numpy as np
        from PIL import Image, ImageOps
    except ImportError as e:  # pragma: no cover
        raise ImageError("image checking needs Pillow, numpy and opencv-python-headless: "
                         "pip install pillow numpy opencv-python-headless") from e
    return cv2, np, Image, ImageOps


def _bits(arr) -> int:
    out = 0
    for b in arr.ravel():
        out = (out << 1) | int(bool(b))
    return out


def ham(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _phash(gray) -> int:
    cv2, np, *_ = _deps()
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    d = cv2.dct(small)[:8, :8]
    med = np.median(d.ravel()[1:])
    return _bits(d > med)


def _dhash(gray) -> int:
    cv2, *_ = _deps()
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    return _bits(small[:, 1:] > small[:, :-1])


@dataclass(eq=False)
class ImageFeatures:
    item: ImageItem
    doc_index: int  # which document it belongs to (index into the caller's list)
    width: int  # original size
    height: int
    gray: object  # numpy uint8 array, longest side <= MAX_SIDE
    thumb: bytes  # small JPEG for reports
    phash: int
    dhash: int
    colorful: bool = True
    _orient: list[tuple[int, int]] | None = field(default=None, repr=False)
    _orb: tuple | None = field(default=None, repr=False)
    _orb_flip: tuple | None = field(default=None, repr=False)

    @property
    def name(self) -> str:
        return self.item.name

    @property
    def size(self) -> tuple[int, int]:  # (w, h) of the normalised image
        h, w = self.gray.shape[:2]
        return w, h

    def orientations(self) -> list[tuple[int, int]]:
        """(phash, dhash) in each of the 8 orientations, in ORIENTATIONS order."""
        if self._orient is None:
            _, np, *_ = _deps()
            out = []
            g = self.gray
            for k in range(4):
                r = np.ascontiguousarray(np.rot90(g, -k))
                f = np.ascontiguousarray(np.fliplr(r))
                out.append((_phash(r), _dhash(r)))
                out.append((_phash(f), _dhash(f)))
            self._orient = out
        return self._orient

    def orb(self, flipped: bool = False):
        cv2, np, *_ = _deps()
        attr = "_orb_flip" if flipped else "_orb"
        if getattr(self, attr) is None:
            g = np.ascontiguousarray(np.fliplr(self.gray)) if flipped else self.gray
            detector = cv2.ORB_create(nfeatures=1000, scaleFactor=1.2, nlevels=8, fastThreshold=12)
            kps, desc = detector.detectAndCompute(g, None)
            pts = np.float32([k.pt for k in kps]) if kps else np.zeros((0, 2), np.float32)
            setattr(self, attr, (pts, desc))
        return getattr(self, attr)

    def thumb_uri(self) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(self.thumb).decode("ascii")


def load(item: ImageItem, doc_index: int = 0) -> ImageFeatures | None:
    """Decode and fingerprint an image. None if it is unreadable, tiny or blank."""
    cv2, np, Image, ImageOps = _deps()
    try:
        im = Image.open(io.BytesIO(item.data))
        im.seek(0)
        im = ImageOps.exif_transpose(im)
        width, height = item.original_size or im.size
        if min(width, height) < MIN_SIDE:
            return None
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, im)
        im = im.convert("RGB")
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    except Exception:
        return None
    rgb = np.asarray(im)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if float(gray.std()) < MIN_STD:
        return None
    t = im.copy()
    t.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    t.save(buf, format="JPEG", quality=82)
    return ImageFeatures(item, doc_index, width, height, gray, buf.getvalue(),
                         _phash(gray), _dhash(gray), _colorful(rgb))


def _colorful(rgb) -> bool:
    _, np, *_ = _deps()
    small = rgb[::4, ::4].astype(np.int16)
    sat = (small.max(axis=2) - small.min(axis=2)).mean()
    return bool(sat > 12)


def stored_copy(item: ImageItem) -> bytes:
    """A copy small enough to keep in the library: JPEG, at most MAX_SIDE px."""
    _, _, Image, ImageOps = _deps()
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(item.data)))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, (255, 255, 255, 255)), im)
    im = im.convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


# ------------------------------------------------------------------ comparison


@dataclass
class ImageMatch:
    query: ImageFeatures
    source: ImageFeatures
    score: float  # 0..1 confidence that one is a copy of (part of) the other
    verdict: str  # identical | near-duplicate | transformed | partial copy
    detail: str  # human-readable description of the edits found
    hash_distance: float
    inliers: int = 0
    region_q: list[tuple[float, float]] = field(default_factory=list)  # normalised 0..1 polygon
    region_s: list[tuple[float, float]] = field(default_factory=list)
    coverage_q: float = 0.0  # share of the query image found in the source
    coverage_s: float = 0.0
    source_doc: int = -1  # index into the result's source documents


def _hash_stage(q: ImageFeatures, s: ImageFeatures) -> tuple[float, int]:
    best, best_k = 99.0, 0
    for k, (ph, dh) in enumerate(q.orientations()):
        d = (ham(ph, s.phash) + ham(dh, s.dhash)) / 2
        if d < best:
            best, best_k = d, k
    return best, best_k


def _hash_score(d: float) -> float:
    return max(0.0, min(1.0, 1 - (d - 3) / 22))


def _clip(quad, w: int, h: int):
    """Intersection of a projected quadrilateral with the image rectangle."""
    cv2, np, *_ = _deps()
    rect = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    q = np.float32(quad).reshape(-1, 2)
    hull = cv2.convexHull(q)
    area, inter = cv2.intersectConvexConvex(hull.reshape(-1, 2), rect)
    if inter is None or area <= 0:
        return [], 0.0
    return [(float(x) / w, float(y) / h) for x, y in inter.reshape(-1, 2)], area / (w * h)


def _ncc(q_gray, s_gray, M) -> tuple[float, float]:
    """Normalised cross-correlation of the query warped onto the source, over their overlap.

    Returns (ncc, overlap share of the source). Invariant to brightness and contrast changes,
    so edited copies still score high, while coincidentally aligned keypoints do not.
    """
    cv2, np, *_ = _deps()
    sh, sw = s_gray.shape[:2]
    warped = cv2.warpAffine(q_gray, M, (sw, sh), flags=cv2.INTER_LINEAR)
    mask = cv2.warpAffine(np.full(q_gray.shape[:2], 255, np.uint8), M, (sw, sh),
                          flags=cv2.INTER_NEAREST)
    mask = cv2.erode(mask, np.ones((5, 5), np.uint8)) > 0
    overlap = float(mask.mean())
    if mask.sum() < 400:
        return 0.0, overlap
    a = cv2.GaussianBlur(warped, (5, 5), 0)[mask].astype(np.float32)
    b = cv2.GaussianBlur(s_gray, (5, 5), 0)[mask].astype(np.float32)
    a -= a.mean()
    b -= b.mean()
    denom = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return (float((a * b).sum()) / denom if denom > 1e-6 else 0.0), overlap


def _orb_stage(q: ImageFeatures, s: ImageFeatures, flipped: bool = False):
    cv2, np, *_ = _deps()
    qp, qd = q.orb(flipped)
    sp, sd = s.orb()
    if qd is None or sd is None or len(qd) < 8 or len(sd) < 8:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(qd, sd, k=2)
    good = [m[0] for m in pairs if len(m) == 2 and m[0].distance < 0.78 * m[1].distance]
    if len(good) < MIN_INLIERS:
        return None
    src = qp[[m.queryIdx for m in good]]
    dst = sp[[m.trainIdx for m in good]]
    # Copies are crops, scalings and rotations: a 4-parameter similarity transform. Fitting
    # only that (not a full homography) is faster and rejects far more coincidences.
    M, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=5.0,
                                          maxIters=2000, confidence=0.995)
    if M is None or mask is None:
        return None
    inliers = int(mask.sum())
    if inliers < MIN_INLIERS:
        return None
    scale = math.hypot(M[0, 0], M[1, 0])
    if not 1 / 8 < scale < 8:
        return None
    ip = src[mask.ravel() == 1]
    spread = (np.ptp(ip[:, 0]) * np.ptp(ip[:, 1])) / (q.size[0] * q.size[1])
    if spread < 0.005:  # inliers piled on one spot: a logo or a repeated texture
        return None
    q_gray = np.ascontiguousarray(np.fliplr(q.gray)) if flipped else q.gray
    ncc, _ = _ncc(q_gray, s.gray, M)
    if ncc < NCC_MATCH:
        return None

    H = np.vstack([M, [0, 0, 1]])
    qw, qh = q.size
    sw, sh = s.size
    q_corners = np.float32([[0, 0], [qw, 0], [qw, qh], [0, qh]]).reshape(-1, 1, 2)
    region_s, cov_s = _clip(cv2.perspectiveTransform(q_corners, H), sw, sh)
    s_corners = np.float32([[0, 0], [sw, 0], [sw, sh], [0, sh]]).reshape(-1, 1, 2)
    region_q, cov_q = _clip(cv2.perspectiveTransform(s_corners, np.linalg.inv(H)), qw, qh)
    if flipped:  # the query's keypoints were found in its mirror image
        region_q = [(1 - x, y) for x, y in region_q]
    if cov_q < 0.02 or cov_s < 0.02:
        return None
    angle = math.degrees(math.atan2(M[1, 0], M[0, 0]))
    return inliers, ncc, region_q, region_s, cov_q, cov_s, angle


def compare(q: ImageFeatures, s: ImageFeatures, deep: bool = True) -> ImageMatch | None:
    if q.item.sha256 == s.item.sha256:
        return ImageMatch(q, s, 1.0, "identical", "the same file, byte for byte", 0.0,
                          region_q=_full(), region_s=_full(), coverage_q=1.0, coverage_s=1.0)

    d, k = _hash_stage(q, s)
    score_h = _hash_score(d) if d <= HASH_MATCH else 0.0
    orb = None
    if deep and score_h < 0.97:
        orb = _orb_stage(q, s) or (_orb_stage(q, s, flipped=True) if d > HASH_MATCH else None)

    score_o = 0.0
    if orb:
        ncc = orb[1]
        score_o = 0.55 + 0.45 * min(1.0, (ncc - NCC_MATCH) / 0.3)
    score = max(score_h, score_o)
    if score < MATCH_SCORE:
        return None

    edits = []
    if orb and score_o > score_h:
        inliers, ncc, region_q, region_s, cov_q, cov_s, angle = orb
        if abs(angle) > 3:
            edits.append(f"rotated {abs(angle):.0f}°")
        if cov_q < 0.85:
            edits.append(f"matches a region of this image ({cov_q:.0%} of it)")
        if cov_s < 0.85:
            edits.append(f"matches a region of the source ({cov_s:.0%} of it)")
        verdict = "partial copy" if min(cov_q, cov_s) < 0.85 else (
            "transformed" if edits else "near-duplicate")
        m = ImageMatch(q, s, score, verdict, "", d, inliers, region_q, region_s, cov_q, cov_s)
    else:
        if k:
            edits.append(ORIENTATIONS[k].replace("270°", "90°"))
        verdict = "transformed" if k else "near-duplicate"
        m = ImageMatch(q, s, score, verdict, "", d, region_q=_full(), region_s=_full(),
                       coverage_q=1.0, coverage_s=1.0)
    if q.colorful != s.colorful:
        edits.append("converted to greyscale")
    elif m.verdict == "near-duplicate" and d > 2:
        edits.append("brightness, contrast or colours adjusted")
    if (q.width, q.height) != (s.width, s.height) and \
            (q.width, q.height) != (s.height, s.width):
        edits.append(f"resized ({q.width}×{q.height} vs {s.width}×{s.height})")
    m.detail = "; ".join(edits) or "visually identical (re-saved or recompressed)"
    return m


def _full() -> list[tuple[float, float]]:
    return [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]


def match_all(queries: list[ImageFeatures], sources: list[ImageFeatures],
              max_deep_pairs: int = 2500) -> list[ImageMatch]:
    """Best match per (query image, source image) pair, strongest first.

    Feature matching (crops, arbitrary rotation) is run for every pair while the number of
    pairs is at most `max_deep_pairs`; beyond that only for each query's 40 closest images
    by hash, which keeps very large comparisons fast at some cost in crop recall.
    """
    deep_all = len(queries) * len(sources) <= max_deep_pairs
    out = []
    for q in queries:
        deep_set = None
        if not deep_all:
            ranked = sorted(sources, key=lambda s: _hash_stage(q, s)[0])
            deep_set = {id(s) for s in ranked[:40]}
        for s in sources:
            m = compare(q, s, deep=deep_all or id(s) in deep_set)
            if m:
                out.append(m)
    out.sort(key=lambda m: (-m.score, m.hash_distance))
    return out
