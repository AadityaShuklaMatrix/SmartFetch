"""SQLite repositories for the separate Documents & OCR subsystem."""

from __future__ import annotations

import re
import logging
from datetime import datetime, timezone
from typing import Any

import numpy as np

from sfs.docs.types import DocDetail, DocRoot, TextChunk
from sfs.storage.db import Database

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pack_binary(vec: np.ndarray) -> bytes:
    """Pack a normalized float vector into 1-bit binary bytes (sign > 0)."""
    bits = (np.asarray(vec, dtype=np.float32) > 0.0).astype(np.uint8)
    return np.packbits(bits, bitorder="little").tobytes()


def _pack_f16(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float16).tobytes()


_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "by",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "my",
        "me",
        "i",
        "you",
        "your",
        "our",
        "we",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "and",
        "or",
        "but",
        "not",
        "about",
        "into",
        "all",
        "any",
        "some",
        "show",
        "find",
        "search",
        "get",
        "document",
        "documents",
        "doc",
        "docs",
        "file",
        "files",
        "photo",
        "photos",
        "picture",
        "pictures",
        "image",
        "images",
    }
)


def extract_query_terms(raw: str) -> list[str]:
    """Extract meaningful content terms from a natural-language query, removing filler stop words."""
    tokens = re.findall(r"[A-Za-z0-9_]+", raw)
    # Keep words >= 2 chars or numeric tokens (e.g. "4" in "semester 4")
    base = [t for t in tokens if len(t) >= 2 or t.isdigit()]
    if not base:
        base = tokens
    meaningful = [t for t in base if t.lower() not in _STOP_WORDS]
    return meaningful if meaningful else base


def _sanitize_fts_query(raw: str, *, operator: str = "OR") -> str:
    """Convert a free-form user query into a safe FTS5 query preserving alphanumeric IDs without stop-word noise."""
    filtered = extract_query_terms(raw)
    if not filtered:
        return ""
    joiner = " AND " if operator.upper() == "AND" else " OR "
    parts = []
    for token in filtered[:16]:
        safe_token = token.replace('"', '""')
        parts.append(f'"{safe_token}"*' if len(safe_token) >= 3 else f'"{safe_token}"')
    return joiner.join(parts)


class DocRootRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add_root(self, path: str, recursive: bool = True) -> DocRoot:
        now = _utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO doc_roots(path, recursive, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET recursive = excluded.recursive
                """,
                (path, int(recursive), now),
            )
            row = conn.execute("SELECT * FROM doc_roots WHERE path = ?", (path,)).fetchone()
        return DocRoot(
            id=row["id"],
            path=row["path"],
            recursive=bool(row["recursive"]),
            created_at=row["created_at"],
        )

    def list_roots(self) -> list[DocRoot]:
        rows = self.db.get_conn().execute("SELECT * FROM doc_roots ORDER BY id ASC").fetchall()
        return [
            DocRoot(
                id=r["id"],
                path=r["path"],
                recursive=bool(r["recursive"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def remove_root(self, root_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM doc_roots WHERE id = ?", (root_id,))
            return cur.rowcount > 0


class DocRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get_content_by_hash(self, content_hash: str) -> int | None:
        row = self.db.get_conn().execute(
            "SELECT id FROM doc_contents WHERE content_hash = ?", (content_hash,)
        ).fetchone()
        return int(row["id"]) if row else None

    def get_file_by_path(self, path: str) -> dict[str, Any] | None:
        row = self.db.get_conn().execute(
            "SELECT * FROM doc_files WHERE path = ?", (path,)
        ).fetchone()
        return dict(row) if row else None

    def insert_content_and_chunks(
        self,
        *,
        content_hash: str,
        doc_type: str,
        page_count: int,
        ocr_pages: int,
        full_text: str,
        filename: str,
        chunks: list[TextChunk],
        embeddings: np.ndarray,
    ) -> int:
        now = _utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM doc_contents WHERE content_hash = ?", (content_hash,)
            ).fetchone()
            if existing is not None:
                return int(existing["id"])

            cur = conn.execute(
                """
                INSERT INTO doc_contents(
                    content_hash, doc_type, page_count, char_count, ocr_pages, full_text, indexed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    content_hash,
                    doc_type,
                    int(page_count),
                    len(full_text),
                    int(ocr_pages),
                    full_text,
                    now,
                ),
            )
            content_id = int(cur.lastrowid)

            for idx, chunk in enumerate(chunks):
                vec = embeddings[idx]
                c_cur = conn.execute(
                    """
                    INSERT INTO doc_chunks(content_id, page_num, chunk_index, text, embedding_f16)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        content_id,
                        int(chunk.page_num),
                        int(chunk.chunk_index),
                        chunk.text,
                        _pack_f16(vec),
                    ),
                )
                chunk_id = int(c_cur.lastrowid)
                conn.execute(
                    "INSERT INTO doc_chunks_fts(rowid, text, filename) VALUES (?, ?, ?)",
                    (chunk_id, chunk.text, filename),
                )
                conn.execute(
                    "INSERT INTO vec_doc_bin(chunk_id, embedding) VALUES (?, vec_bit(?))",
                    (chunk_id, _pack_binary(vec)),
                )
            return content_id

    def upsert_file(
        self,
        *,
        root_id: int | None,
        content_id: int,
        path: str,
        parent_dir: str,
        filename: str,
        ext: str,
        size_bytes: int,
        mtime_ns: int,
        volume_id: int | None = None,
        file_index: int | None = None,
    ) -> int:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO doc_files(
                    root_id, content_id, path, parent_dir, filename, ext,
                    size_bytes, mtime_ns, volume_id, file_index, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'indexed')
                ON CONFLICT(path) DO UPDATE SET
                    root_id = COALESCE(excluded.root_id, doc_files.root_id),
                    content_id = excluded.content_id,
                    parent_dir = excluded.parent_dir,
                    filename = excluded.filename,
                    ext = excluded.ext,
                    size_bytes = excluded.size_bytes,
                    mtime_ns = excluded.mtime_ns,
                    volume_id = excluded.volume_id,
                    file_index = excluded.file_index,
                    status = 'indexed'
                """,
                (
                    root_id,
                    content_id,
                    path,
                    parent_dir,
                    filename,
                    ext.lower(),
                    size_bytes,
                    mtime_ns,
                    volume_id,
                    file_index,
                ),
            )
            row = conn.execute("SELECT id FROM doc_files WHERE path = ?", (path,)).fetchone()
            return int(row["id"])

    def get_file_by_id(self, file_id: int) -> dict[str, Any] | None:
        row = self.db.get_conn().execute(
            "SELECT * FROM doc_files WHERE id = ?", (file_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_root_summary(self, root_id: int) -> tuple[int, int, int | None]:
        """Return (doc_count, ocr_count, newest_mtime_ns) for root_id using a single fast SQL aggregate."""
        row = self.db.get_conn().execute(
            """
            SELECT
                COUNT(*) AS cnt,
                SUM(CASE WHEN COALESCE(c.ocr_pages, 0) > 0 THEN 1 ELSE 0 END) AS ocr_cnt,
                MAX(f.mtime_ns) AS max_mtime
            FROM doc_files f
            LEFT JOIN doc_contents c ON c.id = f.content_id
            WHERE f.root_id = ?
            """,
            (root_id,),
        ).fetchone()
        if row is None:
            return (0, 0, None)
        return (
            int(row["cnt"] or 0),
            int(row["ocr_cnt"] or 0),
            int(row["max_mtime"]) if row["max_mtime"] is not None else None,
        )

    def list_files_by_root(self, root_id: int) -> list[dict[str, Any]]:
        rows = self.db.get_conn().execute(
            "SELECT * FROM doc_files WHERE root_id = ?", (root_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_file_by_ntfs(self, volume_id: int, file_index: int) -> dict[str, Any] | None:
        row = self.db.get_conn().execute(
            "SELECT * FROM doc_files WHERE volume_id = ? AND file_index = ?",
            (volume_id, file_index),
        ).fetchone()
        return dict(row) if row else None

    def update_file_path(
        self,
        *,
        file_id: int,
        new_path: str,
        new_parent_dir: str,
        new_filename: str,
        new_ext: str,
        mtime_ns: int,
        size_bytes: int,
    ) -> None:
        """Update a moved/renamed document's path with zero re-OCR or re-embedding."""
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT content_id, filename FROM doc_files WHERE id = ?", (file_id,)
            ).fetchone()
            if row is None:
                return
            conn.execute(
                """
                UPDATE doc_files
                SET path = ?, parent_dir = ?, filename = ?, ext = ?, mtime_ns = ?, size_bytes = ?
                WHERE id = ?
                """,
                (new_path, new_parent_dir, new_filename, new_ext.lower(), mtime_ns, size_bytes, file_id),
            )
            # Keep FTS5 filename column in sync if the file was renamed
            if row["filename"] != new_filename:
                chunk_rows = conn.execute(
                    "SELECT id, text FROM doc_chunks WHERE content_id = ?", (row["content_id"],)
                ).fetchall()
                for cr in chunk_rows:
                    conn.execute("DELETE FROM doc_chunks_fts WHERE rowid = ?", (cr["id"],))
                    conn.execute(
                        "INSERT INTO doc_chunks_fts(rowid, text, filename) VALUES (?, ?, ?)",
                        (cr["id"], cr["text"], new_filename),
                    )

    @staticmethod
    def _gc_orphan_content(conn, content_id: int) -> None:
        ref = conn.execute(
            "SELECT 1 FROM doc_files WHERE content_id = ? LIMIT 1", (content_id,)
        ).fetchone()
        if ref is not None:
            return
        chunk_ids = [
            int(r["id"])
            for r in conn.execute(
                "SELECT id FROM doc_chunks WHERE content_id = ?", (content_id,)
            ).fetchall()
        ]
        for cid in chunk_ids:
            conn.execute("DELETE FROM doc_chunks_fts WHERE rowid = ?", (cid,))
            conn.execute("DELETE FROM vec_doc_bin WHERE chunk_id = ?", (cid,))
        conn.execute("DELETE FROM doc_chunks WHERE content_id = ?", (content_id,))
        conn.execute("DELETE FROM doc_contents WHERE id = ?", (content_id,))

    def delete_file_by_id(self, file_id: int) -> bool:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT content_id FROM doc_files WHERE id = ?", (file_id,)
            ).fetchone()
            if row is None:
                return False
            content_id = int(row["content_id"])
            conn.execute("DELETE FROM doc_files WHERE id = ?", (file_id,))
            self._gc_orphan_content(conn, content_id)
            return True

    def delete_files_for_root(self, root_id: int) -> int:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT id, content_id FROM doc_files WHERE root_id = ?", (root_id,)
            ).fetchall()
            if not rows:
                return 0
            content_ids = {int(r["content_id"]) for r in rows}
            conn.execute("DELETE FROM doc_files WHERE root_id = ?", (root_id,))
            for cid in content_ids:
                self._gc_orphan_content(conn, cid)
            return len(rows)

    def gc_all_orphan_contents(self) -> int:
        """Delete any doc_contents (and their chunks/FTS/vectors) with zero referencing doc_files."""
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT id FROM doc_contents WHERE id NOT IN (SELECT DISTINCT content_id FROM doc_files)"
            ).fetchall()
            for r in rows:
                self._gc_orphan_content(conn, int(r["id"]))
            return len(rows)

    def get_detail(self, file_id: int) -> DocDetail | None:
        row = self.db.get_conn().execute(
            """
            SELECT f.id, f.path, f.filename, f.size_bytes, f.mtime_ns,
                   c.doc_type, c.page_count, c.ocr_pages, c.char_count, c.full_text
            FROM doc_files f
            JOIN doc_contents c ON c.id = f.content_id
            WHERE f.id = ?
            """,
            (file_id,),
        ).fetchone()
        if row is None:
            return None
        return DocDetail(
            file_id=row["id"],
            path=row["path"],
            filename=row["filename"],
            doc_type=row["doc_type"],
            page_count=row["page_count"],
            ocr_pages=row["ocr_pages"],
            char_count=row["char_count"],
            size_bytes=row["size_bytes"],
            mtime_ns=row["mtime_ns"],
            full_text=row["full_text"],
        )

    def count_files(self) -> int:
        row = self.db.get_conn().execute(
            """
            SELECT COUNT(*) AS c
            FROM doc_files f
            JOIN doc_contents c ON c.id = f.content_id
            WHERE c.char_count > 0
            """
        ).fetchone()
        return int(row["c"]) if row else 0

    def count_chunks(self) -> int:
        row = self.db.get_conn().execute("SELECT COUNT(*) AS c FROM doc_chunks").fetchone()
        return int(row["c"]) if row else 0

    def search_fts(self, query: str, limit: int = 40) -> list[dict[str, Any]]:
        terms = extract_query_terms(query)
        if not terms:
            return []

        # Prefer conjunction for multi-term queries; broaden to OR when too few
        # chunks satisfy every term so recall remains useful for short queries.
        if len(terms) >= 2:
            and_query = _sanitize_fts_query(query, operator="AND")
            and_rows = self._run_fts_query(and_query, limit)
            if and_rows is not None and len(and_rows) >= 5:
                return and_rows

        fts_query = _sanitize_fts_query(query, operator="OR")
        if not fts_query:
            return []
        rows = self._run_fts_query(fts_query, limit)
        return rows if rows is not None else []

    def _run_fts_query(self, fts_query: str, limit: int) -> list[dict[str, Any]] | None:
        if not fts_query:
            return []
        try:
            rows = self.db.get_conn().execute(
                """
                SELECT
                    ch.id AS chunk_id,
                    ch.content_id,
                    ch.page_num,
                    ch.text,
                    bm25(doc_chunks_fts) AS bm25_score
                FROM doc_chunks_fts
                JOIN doc_chunks ch ON ch.id = doc_chunks_fts.rowid
                WHERE doc_chunks_fts MATCH ?
                ORDER BY bm25_score ASC
                LIMIT ?
                """,
                (fts_query, int(limit)),
            ).fetchall()
        except Exception:
            logger.warning("FTS5 document keyword query failed", exc_info=True)
            return None
        return [dict(r) for r in rows]

    def search_filename(self, query: str, limit: int = 500) -> list[dict[str, Any]]:
        """Find indexed document files by basename, independently of extracted text."""
        terms = extract_query_terms(query)
        if not terms:
            return []
        terms = terms[:16]
        def like_pattern(value: str) -> str:
            escaped = value.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
            return f"%{escaped}%"

        clauses = ["LOWER(f.filename) LIKE ? ESCAPE '!'" for _ in terms]
        patterns = [like_pattern(term) for term in terms]
        coverage_order = " + ".join(
            "CASE WHEN LOWER(f.filename) LIKE ? ESCAPE '!' THEN 1 ELSE 0 END" for _ in terms
        )
        phrase_pattern = like_pattern(query.strip())
        rows = self.db.get_conn().execute(
            f"""
            SELECT f.id AS file_id, f.path, f.filename, f.size_bytes, f.mtime_ns,
                   c.doc_type, c.page_count, c.ocr_pages
            FROM doc_files f
            JOIN doc_contents c ON c.id = f.content_id
            WHERE ({" OR ".join(clauses)})
            ORDER BY ({coverage_order}) DESC,
                     CASE WHEN LOWER(f.filename) LIKE ? ESCAPE '!' THEN 1 ELSE 0 END DESC,
                     f.filename COLLATE NOCASE
            LIMIT ?
            """,
            (*patterns, *patterns, phrase_pattern, int(limit)),
        ).fetchall()
        return [dict(row) for row in rows]

    def search_vector(
        self, query_vec: np.ndarray, limit: int = 40, candidate_pool: int = 100
    ) -> list[dict[str, Any]]:
        q_f32 = np.asarray(query_vec, dtype=np.float32)
        norm = float(np.linalg.norm(q_f32))
        if norm > 1e-12:
            q_f32 = q_f32 / norm
        q_bin = _pack_binary(q_f32)
        pool_k = max(int(candidate_pool), int(limit))

        conn = self.db.get_conn()
        candidates = conn.execute(
            """
            SELECT chunk_id
            FROM vec_doc_bin
            WHERE embedding MATCH vec_bit(?)
              AND k = ?
            """,
            (q_bin, pool_k),
        ).fetchall()
        if not candidates:
            return []

        chunk_ids = [int(r["chunk_id"]) for r in candidates]
        placeholders = ",".join("?" for _ in chunk_ids)
        rows = conn.execute(
            f"""
            SELECT id AS chunk_id, content_id, page_num, text, embedding_f16
            FROM doc_chunks
            WHERE id IN ({placeholders})
            """,
            chunk_ids,
        ).fetchall()
        if not rows:
            return []

        scored: list[dict[str, Any]] = []
        for r in rows:
            emb = np.frombuffer(r["embedding_f16"], dtype=np.float16).astype(np.float32)
            sim = float(np.dot(emb, q_f32))
            scored.append(
                {
                    "chunk_id": int(r["chunk_id"]),
                    "content_id": int(r["content_id"]),
                    "page_num": int(r["page_num"]),
                    "text": r["text"],
                    "similarity": sim,
                }
            )
        scored.sort(key=lambda x: x["similarity"], reverse=True)
        return scored[:limit]

    def get_files_for_contents(self, content_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        if not content_ids:
            return {}
        placeholders = ",".join("?" for _ in content_ids)
        rows = self.db.get_conn().execute(
            f"""
            SELECT f.id AS file_id, f.content_id, f.path, f.filename, f.size_bytes, f.mtime_ns,
                   c.doc_type, c.page_count, c.ocr_pages
            FROM doc_files f
            JOIN doc_contents c ON c.id = f.content_id
            WHERE f.content_id IN ({placeholders})
            """,
            content_ids,
        ).fetchall()
        out: dict[int, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(int(r["content_id"]), []).append(dict(r))
        return out
