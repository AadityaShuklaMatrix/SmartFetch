"""Repositories for binary 1-bit visual search, float16 exact reranking, and dHash near-dup dedup."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
import re
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from sfs.core.types import FileRecord, VirtualFolder, WatchRoot
from sfs.storage.db import Database


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_f32(vec: np.ndarray | Sequence[float]) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        arr = arr / norm
    return arr


def _pack_binary(vec: np.ndarray | Sequence[float]) -> bytes:
    """Quantize a vector to 1-bit sign bits (64 bytes for 512-dim — 32x smaller than float32)."""
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    bits = (arr > 0.0).astype(np.uint8)
    return np.packbits(bits, bitorder="little").tobytes()


def _pack_float16(vec: np.ndarray | Sequence[float]) -> bytes:
    """Serialize L2-normalized vector as compact float16 (1,024 bytes for 512-dim)."""
    return _normalize_f32(vec).astype(np.float16).tobytes()


@dataclass
class NewContentPayload:
    """Unique visual image content saved once in `contents` + `vec_image_bin`."""

    content_hash: str
    dhash: int | None
    size_bytes: int
    width: int | None
    height: int | None
    vision_embedding: np.ndarray


@dataclass
class FileLinkPayload:
    """Image file path on disk pointing to a shared `content_hash` or existing `target_content_id`."""

    root_id: int | None
    path: str
    parent_dir: str
    filename: str
    ext: str
    size_bytes: int
    mtime_ns: int
    volume_id: int | None
    file_index: int | None
    content_hash: str
    target_content_id: int | None = None


class WatchRootRepository:
    """CRUD operations for watched filesystem root directories."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def add_root(self, canonical_path: str, recursive: bool = True) -> WatchRoot:
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO watched_roots(path, recursive, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET recursive = excluded.recursive
                """,
                (canonical_path, int(recursive), now),
            )
            row = conn.execute(
                "SELECT id, path, recursive, created_at FROM watched_roots WHERE path = ?",
                (canonical_path,),
            ).fetchone()
        return WatchRoot(
            id=row["id"],
            path=row["path"],
            recursive=bool(row["recursive"]),
            created_at=row["created_at"],
        )

    def list_roots(self) -> list[WatchRoot]:
        rows = self.db.get_conn().execute(
            "SELECT id, path, recursive, created_at FROM watched_roots ORDER BY id"
        ).fetchall()
        return [
            WatchRoot(
                id=r["id"],
                path=r["path"],
                recursive=bool(r["recursive"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def remove_root(self, root_id: int, purge_files: bool = False) -> bool:
        with self.db.transaction() as conn:
            if purge_files:
                file_ids = [
                    r["id"]
                    for r in conn.execute(
                        "SELECT id FROM files WHERE root_id = ?", (root_id,)
                    ).fetchall()
                ]
                for fid in file_ids:
                    FileRepository._delete_file_in_tx(conn, fid)
            cur = conn.execute("DELETE FROM watched_roots WHERE id = ?", (root_id,))
            return cur.rowcount > 0


class VirtualFolderRepository:
    """CRUD for saved semantic Collections shown in the GUI."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _clean_name(name: str) -> str:
        cleaned = name.strip().strip("\\/")
        # Replace characters illegal in Windows folder names
        for ch in '<>:"/\\|?*':
            cleaned = cleaned.replace(ch, "_")
        if not cleaned or cleaned.startswith("_search"):
            raise ValueError(f"Invalid virtual folder name: {name!r}")
        return cleaned

    def upsert_folder(self, name: str, query: str, top_k: int = 25) -> VirtualFolder:
        clean = self._clean_name(name)
        q = query.strip()
        if not q:
            raise ValueError("Search query cannot be empty")
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO virtual_folders(name, query, top_k, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET query = excluded.query, top_k = excluded.top_k
                """,
                (clean, q, int(top_k), now),
            )
            row = conn.execute(
                "SELECT id, name, query, top_k, created_at FROM virtual_folders WHERE name = ?",
                (clean,),
            ).fetchone()
        return VirtualFolder(
            id=int(row["id"]),
            name=row["name"],
            query=row["query"],
            top_k=int(row["top_k"]),
            created_at=row["created_at"],
        )

    def list_folders(self) -> list[VirtualFolder]:
        rows = self.db.get_conn().execute(
            "SELECT id, name, query, top_k, created_at FROM virtual_folders ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [
            VirtualFolder(
                id=int(r["id"]),
                name=r["name"],
                query=r["query"],
                top_k=int(r["top_k"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_by_name(self, name: str) -> VirtualFolder | None:
        row = self.db.get_conn().execute(
            "SELECT id, name, query, top_k, created_at FROM virtual_folders WHERE lower(name) = lower(?)",
            (name.strip(),),
        ).fetchone()
        if row is None:
            return None
        return VirtualFolder(
            id=int(row["id"]),
            name=row["name"],
            query=row["query"],
            top_k=int(row["top_k"]),
            created_at=row["created_at"],
        )

    def delete_folder(self, folder_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM virtual_folders WHERE id = ?", (folder_id,))
            return cur.rowcount > 0

    def delete_by_name(self, name: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM virtual_folders WHERE lower(name) = lower(?)", (name.strip(),)
            )
            return cur.rowcount > 0


_FILE_JOIN_SQL = """
SELECT
    f.id, f.root_id, f.content_id, f.path, f.parent_dir, f.filename, f.ext,
    f.size_bytes, f.mtime_ns, f.volume_id, f.file_index, f.status,
    c.content_hash, c.dhash, c.width, c.height, c.indexed_at
FROM files f
JOIN contents c ON c.id = f.content_id
"""


class FileRepository:
    """Atomic persistence for shared image contents (dHash + float16 + bit[]) and file paths."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row_to_record(row: Any) -> FileRecord:
        return FileRecord(
            id=int(row["id"]),
            root_id=row["root_id"],
            content_id=int(row["content_id"]),
            path=row["path"],
            parent_dir=row["parent_dir"],
            filename=row["filename"],
            ext=row["ext"],
            size_bytes=int(row["size_bytes"]),
            mtime_ns=int(row["mtime_ns"]),
            volume_id=row["volume_id"],
            file_index=row["file_index"],
            content_hash=row["content_hash"],
            dhash=row["dhash"],
            width=row["width"],
            height=row["height"],
            status=row["status"],
            indexed_at=row["indexed_at"],
        )

    @staticmethod
    def _gc_content_if_unused_in_tx(conn: Any, content_id: int) -> None:
        ref_count = conn.execute(
            "SELECT COUNT(*) AS c FROM files WHERE content_id = ?", (content_id,)
        ).fetchone()["c"]
        if ref_count > 0:
            return
        conn.execute("DELETE FROM vec_image_bin WHERE content_id = ?", (content_id,))
        conn.execute("DELETE FROM contents WHERE id = ?", (content_id,))

    @classmethod
    def _delete_file_in_tx(cls, conn: Any, file_id: int) -> bool:
        row = conn.execute("SELECT content_id FROM files WHERE id = ?", (file_id,)).fetchone()
        if row is None:
            return False
        content_id = int(row["content_id"])
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
        cls._gc_content_if_unused_in_tx(conn, content_id)
        return True

    def get_content_id_by_hash(self, content_hash: str) -> int | None:
        row = self.db.get_conn().execute(
            "SELECT id FROM contents WHERE content_hash = ?", (content_hash,)
        ).fetchone()
        return int(row["id"]) if row else None

    def list_content_dhashes(self) -> list[tuple[int, int]]:
        """Return (content_id, dhash) for all indexed contents for fast near-duplicate lookup."""
        rows = self.db.get_conn().execute(
            "SELECT id, dhash FROM contents WHERE dhash IS NOT NULL"
        ).fetchall()
        return [(int(r["id"]), int(r["dhash"])) for r in rows]

    def commit_batch(
        self,
        new_contents: Sequence[NewContentPayload],
        file_links: Sequence[FileLinkPayload],
    ) -> list[int]:
        """Atomically insert new unique image contents (bit[] + float16) + file path links."""
        now = _utc_now_iso()
        file_ids: list[int] = []

        with self.db.transaction() as conn:
            hash_to_cid: dict[str, int] = {}

            for item in new_contents:
                existing_c = conn.execute(
                    "SELECT id FROM contents WHERE content_hash = ?", (item.content_hash,)
                ).fetchone()
                if existing_c is not None:
                    hash_to_cid[item.content_hash] = int(existing_c["id"])
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO contents(
                        content_hash, dhash, size_bytes, width, height, embedding_f16, indexed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.content_hash,
                        item.dhash,
                        item.size_bytes,
                        item.width,
                        item.height,
                        _pack_float16(item.vision_embedding),
                        now,
                    ),
                )
                cid = int(cur.lastrowid)
                hash_to_cid[item.content_hash] = cid
                conn.execute(
                    "INSERT INTO vec_image_bin(content_id, embedding) VALUES (?, vec_bit(?))",
                    (cid, _pack_binary(item.vision_embedding)),
                )

            for link in file_links:
                cid = link.target_content_id
                if cid is None:
                    cid = hash_to_cid.get(link.content_hash)
                if cid is None:
                    row = conn.execute(
                        "SELECT id FROM contents WHERE content_hash = ?", (link.content_hash,)
                    ).fetchone()
                    if row is None:
                        continue
                    cid = int(row["id"])
                    hash_to_cid[link.content_hash] = cid

                existing_f = conn.execute(
                    "SELECT id, content_id FROM files WHERE path = ?", (link.path,)
                ).fetchone()
                if existing_f is not None:
                    fid = int(existing_f["id"])
                    old_cid = int(existing_f["content_id"])
                    conn.execute(
                        """
                        UPDATE files
                        SET root_id = COALESCE(?, root_id),
                            content_id = ?,
                            parent_dir = ?,
                            filename = ?,
                            ext = ?,
                            size_bytes = ?,
                            mtime_ns = ?,
                            volume_id = ?,
                            file_index = ?,
                            status = 'indexed'
                        WHERE id = ?
                        """,
                        (
                            link.root_id,
                            cid,
                            link.parent_dir,
                            link.filename,
                            link.ext,
                            link.size_bytes,
                            link.mtime_ns,
                            link.volume_id,
                            link.file_index,
                            fid,
                        ),
                    )
                    if old_cid != cid:
                        self._gc_content_if_unused_in_tx(conn, old_cid)
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO files(
                            root_id, content_id, path, parent_dir, filename, ext,
                            size_bytes, mtime_ns, volume_id, file_index, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'indexed')
                        """,
                        (
                            link.root_id,
                            cid,
                            link.path,
                            link.parent_dir,
                            link.filename,
                            link.ext,
                            link.size_bytes,
                            link.mtime_ns,
                            link.volume_id,
                            link.file_index,
                        ),
                    )
                    fid = int(cur.lastrowid)
                file_ids.append(fid)

        return file_ids

    def get_by_id(self, file_id: int) -> FileRecord | None:
        row = self.db.get_conn().execute(
            _FILE_JOIN_SQL + " WHERE f.id = ?", (file_id,)
        ).fetchone()
        return self._row_to_record(row) if row else None

    def get_by_path(self, canonical_path: str) -> FileRecord | None:
        row = self.db.get_conn().execute(
            _FILE_JOIN_SQL + " WHERE f.path = ?", (canonical_path,)
        ).fetchone()
        return self._row_to_record(row) if row else None

    def find_by_ntfs_id(self, volume_id: int | None, file_index: int | None) -> FileRecord | None:
        if not volume_id or not file_index:
            return None
        row = self.db.get_conn().execute(
            _FILE_JOIN_SQL + " WHERE f.volume_id = ? AND f.file_index = ? LIMIT 1",
            (volume_id, file_index),
        ).fetchone()
        return self._row_to_record(row) if row else None

    def find_by_hash_and_size(self, content_hash: str, size_bytes: int) -> list[FileRecord]:
        rows = self.db.get_conn().execute(
            _FILE_JOIN_SQL + " WHERE c.content_hash = ? AND f.size_bytes = ?",
            (content_hash, size_bytes),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_files_for_content_id(self, content_id: int) -> list[FileRecord]:
        rows = self.db.get_conn().execute(
            _FILE_JOIN_SQL + " WHERE f.content_id = ?", (content_id,)
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def search_filename(self, query: str, limit: int = 500) -> list[FileRecord]:
        """Find indexed image files by basename without requiring a visual match."""
        terms = re.findall(r"[A-Za-z0-9_]+", query.lower())[:16]
        if not terms:
            return []
        def like_pattern(value: str) -> str:
            escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            return f"%{escaped}%"

        patterns = [like_pattern(term) for term in terms]
        coverage = " + ".join(
            "CASE WHEN lower(f.filename) LIKE ? ESCAPE '!' THEN 1 ELSE 0 END"
            for _ in terms
        )
        clauses = " OR ".join(
            "lower(f.filename) LIKE ? ESCAPE '!'" for _ in terms
        )
        rows = self.db.get_conn().execute(
            _FILE_JOIN_SQL
            + f" WHERE f.status = 'indexed' AND ({clauses})"
            + f" ORDER BY ({coverage}) DESC, "
            + "CASE WHEN lower(f.filename) LIKE ? ESCAPE '!' THEN 1 ELSE 0 END DESC, "
            + "f.filename COLLATE NOCASE LIMIT ?",
            (*patterns, *patterns, like_pattern(query.strip().lower()), int(limit)),
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def get_prefix_summary(self, root_prefix: str) -> tuple[int, int | None]:
        """Return (photo_count, newest_mtime_ns) under root_prefix using a single fast SQL aggregate."""
        clean = os.path.normcase(root_prefix.rstrip("\\/"))
        like_pat = clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "\\" + os.sep + "%"
        row = self.db.get_conn().execute(
            """
            SELECT COUNT(*) AS cnt, MAX(mtime_ns) AS max_mtime
            FROM files
            WHERE LOWER(path) = ? OR LOWER(path) LIKE ? ESCAPE '\\'
            """,
            (clean, like_pat),
        ).fetchone()
        if row is None:
            return (0, None)
        return (int(row["cnt"] or 0), int(row["max_mtime"]) if row["max_mtime"] is not None else None)

    def list_files_under_prefix(self, root_prefix: str) -> list[FileRecord]:
        norm_prefix = os.path.normcase(root_prefix.rstrip("\\/")) + os.sep
        rows = self.db.get_conn().execute(_FILE_JOIN_SQL).fetchall()
        matched: list[FileRecord] = []
        for r in rows:
            norm_path = os.path.normcase(r["path"])
            if norm_path.startswith(norm_prefix) or norm_path == norm_prefix.rstrip(os.sep):
                matched.append(self._row_to_record(r))
        return matched

    def update_file_path(
        self,
        file_id: int,
        new_path: str,
        new_parent_dir: str,
        new_filename: str,
        *,
        volume_id: int | None = None,
        file_index: int | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            collision = conn.execute(
                "SELECT id FROM files WHERE path = ? AND id != ?", (new_path, file_id)
            ).fetchone()
            if collision is not None:
                self._delete_file_in_tx(conn, int(collision["id"]))

            conn.execute(
                """
                UPDATE files
                SET path = ?,
                    parent_dir = ?,
                    filename = ?,
                    ext = ?,
                    volume_id = COALESCE(?, volume_id),
                    file_index = COALESCE(?, file_index)
                WHERE id = ?
                """,
                (
                    new_path,
                    new_parent_dir,
                    new_filename,
                    Path(new_filename).suffix.lower(),
                    volume_id,
                    file_index,
                    file_id,
                ),
            )

    def batch_rename_directory(self, old_dir: str, new_dir: str) -> int:
        old_clean = old_dir.rstrip("\\/")
        new_clean = new_dir.rstrip("\\/")
        old_prefix_norm = os.path.normcase(old_clean) + os.sep

        updated = 0
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT id, path FROM files").fetchall()
            for r in rows:
                p = r["path"]
                if os.path.normcase(p).startswith(old_prefix_norm):
                    suffix = p[len(old_clean) :]
                    updated_path = new_clean + suffix
                    updated_parent = str(Path(updated_path).parent)
                    collision = conn.execute(
                        "SELECT id FROM files WHERE path = ? AND id != ?",
                        (updated_path, r["id"]),
                    ).fetchone()
                    if collision is not None:
                        self._delete_file_in_tx(conn, int(collision["id"]))
                    conn.execute(
                        "UPDATE files SET path = ?, parent_dir = ? WHERE id = ?",
                        (updated_path, updated_parent, r["id"]),
                    )
                    updated += 1
        return updated

    def delete_file(self, file_id: int) -> bool:
        with self.db.transaction() as conn:
            return self._delete_file_in_tx(conn, file_id)

    def delete_by_path(self, canonical_path: str) -> bool:
        rec = self.get_by_path(canonical_path)
        if rec is None:
            return False
        return self.delete_file(rec.id)

    def get_counts(self) -> dict[str, int]:
        conn = self.db.get_conn()
        total_files = conn.execute("SELECT COUNT(*) AS c FROM files").fetchone()["c"]
        unique_contents = conn.execute("SELECT COUNT(*) AS c FROM contents").fetchone()["c"]
        return {"files": int(total_files), "contents": int(unique_contents)}


class SearchRepository:
    """Two-stage visual search: 1-bit Hamming candidate filter -> exact float16 cosine rerank."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def knn_vision(
        self,
        query_vec: np.ndarray,
        k: int = 30,
        candidate_pool: int = 100,
    ) -> list[dict[str, Any]]:
        conn = self.db.get_conn()
        total = conn.execute("SELECT COUNT(*) AS c FROM vec_image_bin").fetchone()["c"]
        if total == 0:
            return []

        # Stage 1: Ultra-fast 1-bit Hamming KNN over 64-byte binary vectors
        eff_pool = min(max(int(candidate_pool), int(k) * 4), int(total))
        bin_rows = conn.execute(
            """
            SELECT content_id
            FROM vec_image_bin
            WHERE embedding MATCH vec_bit(?) AND k = ?
            ORDER BY distance ASC
            """,
            (_pack_binary(query_vec), eff_pool),
        ).fetchall()
        if not bin_rows:
            return []

        cand_ids = [int(r["content_id"]) for r in bin_rows]
        placeholders = ",".join("?" for _ in cand_ids)

        # Stage 2: Exact float16 cosine rescoring on only the top <= candidate_pool rows
        vec_rows = conn.execute(
            f"SELECT id, embedding_f16 FROM contents WHERE id IN ({placeholders})",
            cand_ids,
        ).fetchall()
        if not vec_rows:
            return []

        q_norm = _normalize_f32(query_vec)
        ids_out: list[int] = []
        mat_rows: list[np.ndarray] = []
        for r in vec_rows:
            ids_out.append(int(r["id"]))
            mat_rows.append(np.frombuffer(r["embedding_f16"], dtype=np.float16).astype(np.float32))

        mat = np.vstack(mat_rows)
        sims = mat @ q_norm  # exact cosine similarity (both query and stored vectors are unit-norm)
        order = np.argsort(-sims)[: int(k)]

        return [
            {
                "content_id": ids_out[int(idx)],
                "similarity": float(sims[int(idx)]),
                "distance": float(1.0 - sims[int(idx)]),
            }
            for idx in order
        ]
