"""Single-file SQLite knowledge store: chunks + float32 embeddings + FTS5.

Why SQLite instead of a vector service? A personal literature base is small
(thousands of papers, ~10^5 chunks). One file, zero daemons, easy backups, and
FTS5 gives keyword recall for free. The hybrid query below is deliberately
boring: cosine similarity over an in-memory matrix + FTS5/BM25, fused with
Reciprocal Rank Fusion (k=60). Upgrade path to sqlite-vec is documented but not
required for this scale.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import sqlite3
import struct
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from .chunker import contextualize, strip_references, structured_chunk
from .config import CONFIG


def _normalize_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


class Store:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.path = Path(db_path or CONFIG.db_path)
        self.conn = sqlite3.connect(self.path, timeout=15)
        self._init_schema()
        self._matrix: Optional[np.ndarray] = None
        self._rows: List[Tuple[str, str, str]] = []  # (doc_name, text, text_hash)

    # ------------------------------------------------------------------ schema
    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_name TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                section TEXT DEFAULT '',
                text TEXT NOT NULL,
                text_hash TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_chunk_hash ON chunks(text_hash);
            CREATE INDEX IF NOT EXISTS idx_doc ON chunks(doc_name);

            CREATE TABLE IF NOT EXISTS embeddings (
                text_hash TEXT PRIMARY KEY,
                vector BLOB NOT NULL
            );

            CREATE TABLE IF NOT EXISTS documents (
                doc_name TEXT PRIMARY KEY,
                doi TEXT DEFAULT '',
                title TEXT DEFAULT '',
                year TEXT DEFAULT '',
                venue TEXT DEFAULT '',
                source TEXT DEFAULT '',
                added_at TEXT DEFAULT (datetime('now'))
            );
            """
        )
        has_fts = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunks_fts'"
        ).fetchone()
        if not has_fts:
            self.conn.execute(
                """CREATE VIRTUAL TABLE chunks_fts USING fts5(
                       text, content='chunks', content_rowid='id', tokenize='trigram')"""
            )
        self.conn.commit()

    # -------------------------------------------------------------- embeddings
    def _embed(self, texts: List[str]) -> List[np.ndarray]:
        if not CONFIG.dashscope_key():
            raise RuntimeError(
                f"embedding requires {CONFIG.dashscope_api_key_env}; set it or provide "
                "pre-computed embeddings (see docs/ARCHITECTURE.md)"
            )
        from dashscope import TextEmbedding  # optional dependency

        vectors: List[np.ndarray] = []
        batch = max(1, min(CONFIG.embed_batch, 10))
        for start in range(0, len(texts), batch):
            response = TextEmbedding.call(
                model=CONFIG.embed_model,
                input=texts[start : start + batch],
                dimension=CONFIG.embed_dim,
            )
            if response.status_code != 200 or not response.output:
                raise RuntimeError(f"embedding failed: {response.status_code} {response.message}")
            vectors.extend(np.asarray(item["embedding"], dtype=np.float32)
                           for item in response.output["embeddings"])
        return vectors

    @staticmethod
    def _to_blob(vector: np.ndarray) -> bytes:
        return struct.pack(f"<{len(vector)}f", *vector.tolist())

    @staticmethod
    def _from_blob(blob: bytes) -> np.ndarray:
        return np.frombuffer(blob, dtype="<f4").copy()

    # ------------------------------------------------------------------ ingest
    def find_duplicate(self, doi: str = "", doc_name: str = "") -> Optional[str]:
        """Skip a paper that is already in the store (same DOI or ~same title)."""
        if doi:
            row = self.conn.execute(
                "SELECT doc_name FROM chunks WHERE lower(text) LIKE ? LIMIT 1",
                (f"%{doi.lower()}%",),
            ).fetchone()
            if row:
                return row[0]
        target = _normalize_name(doc_name)
        best: Tuple[float, str] | None = None
        for (name,) in self.conn.execute("SELECT doc_name FROM documents"):
            score = difflib.SequenceMatcher(None, target, _normalize_name(name)).ratio()
            if score >= 0.90 and (best is None or score > best[0]):
                best = (score, name)
        return best[1] if best else None

    def add_document(self, doc_name: str, text: str, meta: Optional[Dict[str, str]] = None,
                     force: bool = False) -> Dict[str, object]:
        meta = meta or {}
        duplicate = self.find_duplicate(meta.get("doi", ""), doc_name)
        if duplicate and not force:
            return {"ok": True, "skipped": True, "duplicate_of": duplicate}
        if force:
            self._delete_doc(doc_name)
        text = strip_references(text)
        chunks = structured_chunk(text, CONFIG.target_chars, CONFIG.overlap_chars)
        if not chunks:
            return {"ok": False, "error": "no chunk produced (empty or unreadable text)"}
        prepared = []
        for index, chunk in enumerate(chunks):
            body = contextualize(chunk, meta.get("title", ""), meta.get("year", ""), meta.get("venue", ""))
            prepared.append((index, body, hashlib.sha256(body.encode()).hexdigest()))
        cached = {row[0] for row in self.conn.execute("SELECT text_hash FROM embeddings")}
        todo = [item for item in prepared if item[2] not in cached]
        if todo:
            vectors = self._embed([item[1] for item in todo])
            for (_, _, text_hash), vector in zip(todo, vectors):
                self.conn.execute("INSERT OR IGNORE INTO embeddings VALUES (?, ?)",
                                  (text_hash, self._to_blob(vector)))
                cached.add(text_hash)
            self.conn.commit()
        written = 0
        for index, body, text_hash in prepared:
            if text_hash not in cached:
                continue
            self.conn.execute(
                "INSERT OR IGNORE INTO chunks (doc_name, chunk_index, text, text_hash) VALUES (?, ?, ?, ?)",
                (doc_name, index, body, text_hash),
            )
            written += 1
        self.conn.execute(
            "INSERT OR REPLACE INTO documents (doc_name, doi, title, year, venue, source) VALUES (?, ?, ?, ?, ?, ?)",
            (doc_name, meta.get("doi", ""), meta.get("title", ""), str(meta.get("year", "")),
             meta.get("venue", ""), meta.get("source", "")),
        )
        self.conn.commit()
        self._index_fts(doc_name)
        self._matrix = None  # invalidate cache
        stats = self._doc_stats(doc_name)
        return {"ok": stats["chunks"] > 0 and stats["chunks"] == stats["vectors"],
                "doc_name": doc_name, "chunks": stats["chunks"], "vectors": stats["vectors"],
                "new_chunks": len(todo), "written": written}

    def _delete_doc(self, doc_name: str) -> None:
        rows = self.conn.execute("SELECT text_hash FROM chunks WHERE doc_name = ?", (doc_name,)).fetchall()
        self.conn.execute("DELETE FROM chunks WHERE doc_name = ?", (doc_name,))
        self.conn.execute("DELETE FROM documents WHERE doc_name = ?", (doc_name,))
        for (text_hash,) in rows:
            still = self.conn.execute("SELECT 1 FROM chunks WHERE text_hash = ? LIMIT 1", (text_hash,)).fetchone()
            if not still:
                self.conn.execute("DELETE FROM embeddings WHERE text_hash = ?", (text_hash,))
        self.conn.commit()
        self._rebuild_fts()

    def _index_fts(self, doc_name: str) -> None:
        self.conn.execute(
            "INSERT INTO chunks_fts(rowid, text) SELECT id, text FROM chunks WHERE doc_name = ?",
            (doc_name,),
        )
        self.conn.commit()

    def _rebuild_fts(self) -> None:
        self.conn.execute("DROP TABLE IF EXISTS chunks_fts")
        self.conn.execute("""CREATE VIRTUAL TABLE chunks_fts USING fts5(
            text, content='chunks', content_rowid='id', tokenize='trigram')""")
        self.conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
        self.conn.commit()

    # ------------------------------------------------------------------ search
    def _load_matrix(self) -> None:
        if self._matrix is not None:
            return
        rows = self.conn.execute(
            """SELECT c.doc_name, c.text, e.vector FROM chunks c
               JOIN embeddings e ON e.text_hash = c.text_hash"""
        ).fetchall()
        self._rows = [(row[0], row[1], "") for row in rows]
        if rows:
            matrix = np.vstack([self._from_blob(row[2]) for row in rows])
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            self._matrix = matrix / np.clip(norms, 1e-9, None)
        else:
            self._matrix = np.zeros((0, CONFIG.embed_dim), dtype=np.float32)

    def search(self, query: str, top_k: int = 8) -> List[Tuple[str, str, float]]:
        if not query.strip():
            return []
        self._load_matrix()
        candidates: Dict[int, float] = {}
        # keyword side
        try:
            fts_rows = self.conn.execute(
                """SELECT c.id FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid
                   WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 50""",
                (query,),
            ).fetchall()
            candidates.update({row[0]: 1.0 / (60 + rank + 1) for rank, row in enumerate(fts_rows)})
        except sqlite3.OperationalError:
            pass
        # vector side
        if self._matrix is not None and len(self._matrix):
            query_vector = self._embed([query])[0]
            query_vector = query_vector / max(float(np.linalg.norm(query_vector)), 1e-9)
            scores = self._matrix @ query_vector
            order = np.argsort(-scores)[:50]
            id_rows = self.conn.execute(
                "SELECT c.id FROM chunks c JOIN embeddings e ON e.text_hash = c.text_hash").fetchall()
            for rank, position in enumerate(order):
                try:
                    chunk_id = id_rows[int(position)][0]
                except IndexError:
                    continue
                candidates[int(chunk_id)] = candidates.get(int(chunk_id), 0.0) + 1.0 / (60 + rank + 1)
        if not candidates:
            return []
        best = sorted(candidates.items(), key=lambda item: item[1], reverse=True)[:top_k]
        ids = [chunk_id for chunk_id, _ in best]
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT id, doc_name, text FROM chunks WHERE id IN ({placeholders})", ids).fetchall()
        by_id = {row[0]: (row[1], row[2]) for row in rows}
        output: List[Tuple[str, str, float]] = []
        for chunk_id, score in best:
            row = by_id.get(chunk_id)
            if row:
                output.append((row[0], row[1], round(score, 6)))
        return output

    # ------------------------------------------------------------------- stats
    def _doc_stats(self, doc_name: str) -> Dict[str, int]:
        chunks = self.conn.execute("SELECT COUNT(*) FROM chunks WHERE doc_name = ?", (doc_name,)).fetchone()[0]
        vectors = self.conn.execute(
            """SELECT COUNT(*) FROM chunks c JOIN embeddings e ON e.text_hash = c.text_hash
               WHERE c.doc_name = ?""", (doc_name,)).fetchone()[0]
        return {"chunks": chunks, "vectors": vectors}

    def stats(self) -> Dict[str, int]:
        return {
            "documents": self.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "vectors": self.conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0],
        }

    def close(self) -> None:
        self.conn.close()
