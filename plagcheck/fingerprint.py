"""Shingle hashing and winnowing (Schleimer, Wilkerson & Aiken, SIGMOD 2003; the MOSS algorithm).

Winnowing keeps the minimum hash in every window of `w` consecutive n-gram
hashes. Any shared run of at least n + w - 1 words is then guaranteed to share
a fingerprint, while only about 2/(w+1) of all hashes are stored. We use it to
find candidate sources quickly; exact alignment then runs on the candidates.
"""

from __future__ import annotations

from functools import lru_cache
from hashlib import blake2b

_MASK = (1 << 64) - 1
_BASE = 0x100000001B3  # odd multiplier for the rolling hash


@lru_cache(maxsize=500_000)
def _word_hash(word: str) -> int:
    # Stable across runs and machines (unlike hash()), so a saved corpus stays valid.
    return int.from_bytes(blake2b(word.encode("utf-8"), digest_size=8).digest(), "big")


def ngram_hashes(words: list[str], n: int) -> list[int]:
    """64-bit polynomial rolling hash of every n-word window, as signed ints (SQLite-safe)."""
    if len(words) < n:
        return []
    wh = [_word_hash(w) for w in words]
    top = pow(_BASE, n - 1, 1 << 64)
    h = 0
    for k in range(n):
        h = (h * _BASE + wh[k]) & _MASK
    out = [h]
    for i in range(n, len(wh)):
        h = ((h - wh[i - n] * top) * _BASE + wh[i]) & _MASK
        out.append(h)
    return [x - (1 << 64) if x >= 1 << 63 else x for x in out]


def winnow(hashes: list[int], w: int) -> list[tuple[int, int]]:
    """Return (hash, position) fingerprints: the rightmost minimum of each window."""
    if not hashes:
        return []
    if len(hashes) <= w:
        i = min(range(len(hashes)), key=lambda k: (hashes[k], -k))
        return [(hashes[i], i)]
    out: list[tuple[int, int]] = []
    last = -1
    for start in range(len(hashes) - w + 1):
        window_min = start
        for k in range(start, start + w):
            if hashes[k] <= hashes[window_min]:
                window_min = k
        if window_min != last:
            out.append((hashes[window_min], window_min))
            last = window_min
    return out
