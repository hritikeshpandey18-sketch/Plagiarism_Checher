"""A persistent repository of documents to check against (a local "Turnitin database").

Stores each document's text (compressed), its winnowed fingerprints, and for every image a
640 px copy with its perceptual hashes. A check looks up the query's fingerprints and image
hashes to find candidate documents in milliseconds, then runs full alignment only on those.
"""

from __future__ import annotations

import sqlite3
import threading
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from plagcheck.extract import Document, ImageItem
from plagcheck.fingerprint import winnow
from plagcheck.matcher import Config, Prepared, code_config, prepare

WINDOW = 4
SCHEMA_VERSION = "2"
ALL_IMAGES_DEEP = 300  # libraries with at most this many images get full crop detection
TIER_TEXT, TIER_FUZZY, TIER_CODE, TIER_CODE_FUZZY = 0, 1, 2, 3


def _s64(x: int) -> int:
    return x - (1 << 64) if x >= 1 << 63 else x


def _u64(x: int) -> int:
    return x + (1 << 64) if x < 0 else x


@dataclass
class CorpusEntry:
    id: int
    name: str
    path: str
    words: int
    added_at: str
    kind: str = "text"
    images: int = 0


class Corpus:
    def __init__(self, path: str | Path, cfg: Config | None = None):
        self.path = Path(path)
        self.cfg = cfg or Config()
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS docs (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE,
                words INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                text BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fps (
                hash INTEGER NOT NULL,
                tier INTEGER NOT NULL,
                doc_id INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS fps_hash ON fps (hash, tier);
            CREATE INDEX IF NOT EXISTS fps_doc ON fps (doc_id);
            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY,
                doc_id INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                phash INTEGER NOT NULL,
                dhash INTEGER NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                data BLOB NOT NULL
            );
            CREATE INDEX IF NOT EXISTS images_doc ON images (doc_id);
            """
        )
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(docs)")}
        if "kind" not in cols:  # libraries made by plagcheck 1.x
            self.db.execute("ALTER TABLE docs ADD COLUMN kind TEXT NOT NULL DEFAULT 'text'")
            self.db.execute("ALTER TABLE docs ADD COLUMN language TEXT NOT NULL DEFAULT ''")
            self.db.commit()
        self._check_params()

    def _check_params(self) -> None:
        want = {"schema": SCHEMA_VERSION, "ngram": str(self.cfg.ngram),
                "fuzzy_ngram": str(self.cfg.fuzzy_ngram), "window": str(WINDOW)}
        have = dict(self.db.execute("SELECT key, value FROM meta"))
        if not have:
            self.db.executemany("INSERT INTO meta VALUES (?, ?)", want.items())
            self.db.commit()
        elif have != want:
            raise ValueError(
                f"{self.path} was built with settings {have}; current settings are {want}. "
                "Use the same --ngram/--fuzzy-ngram values or build a new corpus."
            )

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Corpus:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ----------------------------------------------------------------- writing

    def add(self, doc: Document) -> tuple[int, bool]:
        """Add a document. Returns (id, added); added is False for a duplicate."""
        with self.lock:
            row = self.db.execute("SELECT id FROM docs WHERE sha256 = ?", (doc.sha256,)).fetchone()
            if row:
                return row[0], False
            code = doc.kind == "code"
            p = prepare(doc, code_config(self.cfg) if code else self.cfg, exclusions=False)
            cur = self.db.execute(
                "INSERT INTO docs (name, path, sha256, words, added_at, text, kind, language) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (doc.name, doc.path, doc.sha256, len(p.tokens),
                 datetime.now(UTC).isoformat(timespec="seconds"),
                 zlib.compress(doc.text.encode("utf-8"), 6), doc.kind, doc.language),
            )
            doc_id = cur.lastrowid
            t_exact, t_fuzzy = (TIER_CODE, TIER_CODE_FUZZY) if code else (TIER_TEXT, TIER_FUZZY)
            rows = {(h, t_exact) for h, _ in winnow(p.exact_hashes, WINDOW)}
            rows |= {(h, t_fuzzy) for h, _ in winnow(p.fuzzy_hashes, WINDOW)}
            self.db.executemany("INSERT INTO fps (hash, tier, doc_id) VALUES (?,?,?)",
                                [(h, t, doc_id) for h, t in rows])
            self._add_images(doc, doc_id)
            self.db.commit()
            return doc_id, True

    def _add_images(self, doc: Document, doc_id: int) -> None:
        if not doc.images:
            return
        from plagcheck import images as im

        seen = set()
        for item in doc.images:
            if item.sha256 in seen:
                continue
            seen.add(item.sha256)
            f = im.load(item)
            if f is None:
                continue
            self.db.execute(
                "INSERT INTO images (doc_id, name, sha256, phash, dhash, width, height, data) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (doc_id, item.name, item.sha256, _s64(f.phash), _s64(f.dhash), f.width, f.height,
                 im.stored_copy(item)),
            )

    def remove(self, doc_id: int) -> bool:
        with self.lock:
            self.db.execute("DELETE FROM fps WHERE doc_id = ?", (doc_id,))
            self.db.execute("DELETE FROM images WHERE doc_id = ?", (doc_id,))
            n = self.db.execute("DELETE FROM docs WHERE id = ?", (doc_id,)).rowcount
            self.db.commit()
            return n > 0

    # ----------------------------------------------------------------- reading

    def __len__(self) -> int:
        with self.lock:
            return self.db.execute("SELECT count(*) FROM docs").fetchone()[0]

    def image_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT count(*) FROM images").fetchone()[0]

    def entries(self) -> Iterator[CorpusEntry]:
        with self.lock:
            rows = self.db.execute(
                "SELECT d.id, d.name, d.path, d.words, d.added_at, d.kind, "
                "(SELECT count(*) FROM images i WHERE i.doc_id = d.id) FROM docs d ORDER BY d.id"
            ).fetchall()
        for row in rows:
            yield CorpusEntry(*row)

    def load(self, doc_id: int) -> Document:
        with self.lock:
            name, path, blob, kind, language = self.db.execute(
                "SELECT name, path, text, kind, language FROM docs WHERE id = ?", (doc_id,)
            ).fetchone()
            imgs = tuple(
                ImageItem(n, data, "", sha, (w, h))
                for n, sha, data, w, h in self.db.execute(
                    "SELECT name, sha256, data, width, height FROM images WHERE doc_id = ? "
                    "ORDER BY id", (doc_id,))
            )
        return Document(name, zlib.decompress(blob).decode("utf-8"), path, kind=kind,
                        images=imgs, language=language)

    def candidates(self, query: Prepared, limit: int = 50, min_hits: int = 2) -> list[int]:
        """Documents sharing at least `min_hits` text fingerprints with the query, best first."""
        code = query.doc.kind == "code"
        t_exact, t_fuzzy = (TIER_CODE, TIER_CODE_FUZZY) if code else (TIER_TEXT, TIER_FUZZY)
        keys = [(h, t_exact) for h in set(query.exact_hashes)]
        keys += [(h, t_fuzzy) for h in set(query.fuzzy_hashes)]
        if not keys:
            return []
        with self.lock:
            self.db.execute("CREATE TEMP TABLE IF NOT EXISTS q (hash INTEGER, tier INTEGER)")
            self.db.execute("DELETE FROM q")
            self.db.executemany("INSERT INTO q VALUES (?, ?)", keys)
            rows = self.db.execute(
                """
                SELECT f.doc_id, count(*) AS hits FROM q
                JOIN fps f ON f.hash = q.hash AND f.tier = q.tier
                GROUP BY f.doc_id HAVING hits >= ? ORDER BY hits DESC LIMIT ?
                """,
                (min_hits, limit),
            ).fetchall()
        return [r[0] for r in rows]

    def image_candidates(self, query_images: list, per_image: int = 25) -> list[int]:
        """Documents with images that may match: close by perceptual hash in any orientation.

        In a library of up to ALL_IMAGES_DEEP images every document with images is a candidate,
        so crops and pasted regions (which hashes alone cannot find) are still checked.
        """
        if not query_images:
            return []
        from plagcheck import images as im

        with self.lock:
            rows = self.db.execute("SELECT doc_id, phash, dhash FROM images").fetchall()
        if len(rows) <= ALL_IMAGES_DEEP:
            return sorted({r[0] for r in rows})
        out: set[int] = set()
        for q in query_images:
            orient = q.orientations()
            scored = []
            for doc_id, ph, dh in rows:
                ph, dh = _u64(ph), _u64(dh)
                d = min((im.ham(a, ph) + im.ham(b, dh)) / 2 for a, b in orient)
                scored.append((d, doc_id))
            scored.sort()
            out.update(doc_id for d, doc_id in scored[:per_image])
            out.update(doc_id for d, doc_id in scored if d <= im.HASH_MATCH + 4)
        return sorted(out)

    def candidate_documents(self, doc: Document, cfg: Config, limit: int = 50,
                            images: bool = True) -> tuple[list[Document], list[int]]:
        """Library documents worth comparing with `doc` in full, and the ids of entries that
        are `doc` itself (same file, same content), which are left out."""
        from plagcheck.engine import config_for

        query = prepare(doc, config_for(doc, cfg))
        ids = self.candidates(query, limit=limit) if doc.text else []
        if images and doc.images:
            from plagcheck import images as im

            q_feats = [f for f in (im.load(it) for it in doc.images) if f is not None]
            ids += [i for i in self.image_candidates(q_feats) if i not in ids]
        out, itself = [], []
        for i in ids:
            d = self.load(i)
            if d.path and d.path == doc.path and d.sha256 == doc.sha256:
                itself.append(i)
            else:
                out.append(d)
        return out, itself
