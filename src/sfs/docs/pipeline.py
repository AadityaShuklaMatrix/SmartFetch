"""Separate document & OCR indexing pipeline (never mixes with visual photo search)."""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

logger = logging.getLogger(__name__)


class ModelLoadError(RuntimeError):
    """Raised when the local document embedding model fails to download or load."""

from sfs.config import Settings
from sfs.docs.chunker import chunk_document
from sfs.docs.embedder import TextEmbedder
from sfs.docs.extractors import OcrBackend, extract_document
from sfs.docs.repository import DocRepository, DocRootRepository
from sfs.docs.types import DocStatus
from sfs.platform.base import PlatformAdapter

DocProgressCallback = Callable[[int, int, Path, str], None]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


class DocIndexingPipeline:
    """Indexes PDFs, DOCX, text files, and scanned document images into isolated doc_* tables."""

    def __init__(
        self,
        *,
        settings: Settings,
        platform: PlatformAdapter,
        doc_root_repo: DocRootRepository,
        doc_repo: DocRepository,
        ocr_backend: OcrBackend,
        text_embedder: TextEmbedder,
    ) -> None:
        self.settings = settings
        self.platform = platform
        self.doc_root_repo = doc_root_repo
        self.doc_repo = doc_repo
        self.ocr_backend = ocr_backend
        self.text_embedder = text_embedder
        self._lock = threading.Lock()
        self._active_runs = 0
        self._indexing = False
        self._current_file: str | None = None
        self._processed = 0
        self._total_to_index = 0
        self._cancelled_roots: set[int] = set()
        self._shutdown_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # Set = running, Clear = paused

    def request_shutdown(self) -> None:
        """Stop all active indexing loops cleanly on app exit WITHOUT deleting indexed documents."""
        self._shutdown_event.set()
        self._pause_event.set()

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def pause(self) -> None:
        self._pause_event.clear()

    def resume(self) -> None:
        self._pause_event.set()

    def _wait_if_paused(self, root_id: int | None) -> bool:
        """Block cleanly at 0% CPU while paused; return True if cancelled or shutting down."""
        while not self._pause_event.is_set():
            if self._shutdown_event.is_set() or self.is_root_cancelled(root_id):
                return True
            self._pause_event.wait(timeout=0.1)
        return self._shutdown_event.is_set() or self.is_root_cancelled(root_id)

    def cancel_root(self, root_id: int) -> None:
        with self._lock:
            self._cancelled_roots.add(int(root_id))

    def is_root_cancelled(self, root_id: int | None) -> bool:
        if root_id is None:
            return False
        with self._lock:
            return int(root_id) in self._cancelled_roots

    @property
    def all_supported_exts(self) -> set[str]:
        if self.settings.doc_ocr_images_enabled:
            return self.settings.supported_doc_exts | self.settings.supported_ocr_image_exts
        return set(self.settings.supported_doc_exts)

    def is_supported_file(self, path: Path) -> bool:
        return path.suffix.lower() in self.all_supported_exts

    def _discover_files(self, root_dir: Path, recursive: bool = True) -> list[Path]:
        excluded = self.settings.excluded_dir_names
        discovered: list[Path] = []
        primary_doc_exts = {".pdf", ".docx", ".pptx"}
        note_exts = {".txt", ".md", ".csv", ".tsv"}
        sdk_prefixes = ("java.", "jdk.", "javafx.")

        def _priority_key(p: Path) -> tuple[int, int, int, int, str]:
            try:
                rel_parts = p.relative_to(root_dir).parts[:-1]
            except ValueError:
                rel_parts = ()
            depth = len(rel_parts)
            is_sdk_module = any(part.lower().startswith(sdk_prefixes) for part in rel_parts)
            ext = p.suffix.lower()

            if is_sdk_module or ext in {".json", ".log"} or ext in self.settings.supported_ocr_image_exts:
                tier = 3
            elif ext in primary_doc_exts:
                tier = 0 if depth <= 2 else 2
            elif ext in note_exts:
                tier = 1 if depth <= 2 else 3
            else:
                tier = 3

            try:
                st = p.stat()
                mtime_day = int(st.st_mtime_ns // 86_400_000_000_000)
                size_bytes = int(st.st_size)
            except OSError:
                mtime_day = 0
                size_bytes = 1 << 62
            # Tier -> shallowest -> newest day -> smallest within same day
            return (tier, depth, -mtime_day, size_bytes, str(p).lower())

        if not recursive:
            for item in root_dir.iterdir():
                if item.is_file() and self.is_supported_file(item):
                    discovered.append(item)
            return sorted(discovered, key=_priority_key)

        for cur_root, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [
                d for d in dirnames if d.lower() not in excluded and not d.startswith(".")
            ]
            base = Path(cur_root)
            for fname in filenames:
                p = base / fname
                if self.is_supported_file(p):
                    discovered.append(p)
        return sorted(discovered, key=_priority_key)

    def index_directory(
        self,
        folder: str | Path,
        *,
        recursive: bool = True,
        force: bool = False,
        on_progress: DocProgressCallback | None = None,
    ) -> dict[str, int]:
        canon_root = self.platform.normalize_path(folder)
        root_rec = self.doc_root_repo.add_root(canon_root, recursive=recursive)
        files = self._discover_files(Path(canon_root), recursive=recursive)

        summary = {
            "total": len(files),
            "indexed": 0,
            "deduplicated": 0,
            "skipped": 0,
            "empty": 0,
            "failed": 0,
        }

        with self._lock:
            self._active_runs += 1
            self._indexing = True
            self._total_to_index += len(files)
            if self._active_runs == 1:
                self._processed = 0
                self._current_file = None

        try:
            for idx, fpath in enumerate(files, start=1):
                if self._wait_if_paused(root_rec.id):
                    summary["cancelled"] = 1
                    break
                self._current_file = str(fpath)
                outcome = "skipped"
                try:
                    outcome = self._index_one(fpath, root_id=root_rec.id, force=force)
                    if outcome == "cancelled":
                        summary["cancelled"] = 1
                        break
                    if outcome == "indexed":
                        cooldown_ms = int(getattr(self.settings, "indexing_batch_cooldown_ms", 0))
                        if cooldown_ms > 0 and not self.is_root_cancelled(root_rec.id):
                            time.sleep(cooldown_ms / 1000.0)
                    summary[outcome] = summary.get(outcome, 0) + 1
                except ModelLoadError:
                    raise
                except Exception:
                    logger.exception("Document indexing failed for %s", fpath)
                    outcome = "failed"
                    summary["failed"] += 1
                finally:
                    with self._lock:
                        self._processed += 1
                    if on_progress:
                        on_progress(idx, len(files), fpath, outcome)
        finally:
            if self.is_root_cancelled(root_rec.id):
                # Clean up any chunks committed right as the folder was deleted
                self.doc_repo.delete_files_for_root(root_rec.id)
                self.doc_repo.gc_all_orphan_contents()
            should_unload = False
            with self._lock:
                self._active_runs = max(0, self._active_runs - 1)
                if self._active_runs == 0:
                    self._indexing = False
                    self._current_file = None
                    self._total_to_index = 0
                    self._processed = 0
                    should_unload = self.settings.low_memory_mode
            if should_unload:
                self.text_embedder.unload()

        return summary

    def _index_one(self, fpath: Path, *, root_id: int | None, force: bool) -> str:
        canon = self.platform.normalize_path(fpath)
        try:
            fid = self.platform.get_file_identity(fpath)
        except OSError:
            return "skipped"
        if fid is None or fid.size_bytes == 0:
            return "skipped"

        existing = self.doc_repo.get_file_by_path(canon)
        if (
            not force
            and existing is not None
            and existing["mtime_ns"] == fid.mtime_ns
            and existing["size_bytes"] == fid.size_bytes
        ):
            return "skipped"

        content_hash = _sha256_file(fpath)
        existing_cid = self.doc_repo.get_content_by_hash(content_hash)
        if existing_cid is not None:
            self.doc_repo.upsert_file(
                root_id=root_id,
                content_id=existing_cid,
                path=canon,
                parent_dir=str(Path(canon).parent),
                filename=fpath.name,
                ext=fpath.suffix.lower(),
                size_bytes=fid.size_bytes,
                mtime_ns=fid.mtime_ns,
                volume_id=fid.volume_id,
                file_index=fid.file_index,
            )
            return "deduplicated"

        extracted = extract_document(
            fpath,
            ocr_backend=self.ocr_backend,
            pdf_ocr_min_chars=self.settings.doc_pdf_ocr_min_chars,
            max_pages=self.settings.doc_max_pages_per_pdf,
        )
        chunks = chunk_document(
            extracted,
            filename=fpath.name,
            max_words=self.settings.doc_chunk_words,
            overlap_words=self.settings.doc_chunk_overlap,
        )
        if not chunks:
            # Record an empty-content placeholder (0 chunks, 0 vectors) so future startup
            # reconciliations see (mtime_ns, size_bytes) matched and never re-OCR this file.
            if self.is_root_cancelled(root_id):
                return "cancelled"
            empty_cid = self.doc_repo.insert_content_and_chunks(
                content_hash=content_hash,
                doc_type=extracted.doc_type,
                page_count=extracted.page_count,
                ocr_pages=extracted.ocr_pages,
                full_text="",
                filename=fpath.name,
                chunks=[],
                embeddings=np.zeros((0, self.text_embedder.dim), dtype=np.float32),
            )
            self.doc_repo.upsert_file(
                root_id=root_id,
                content_id=empty_cid,
                path=canon,
                parent_dir=str(Path(canon).parent),
                filename=fpath.name,
                ext=fpath.suffix.lower(),
                size_bytes=fid.size_bytes,
                mtime_ns=fid.mtime_ns,
                volume_id=fid.volume_id,
                file_index=fid.file_index,
            )
            return "empty"
        max_chunks = int(self.settings.doc_max_chunks_per_file)
        if max_chunks > 0 and len(chunks) > max_chunks:
            chunks = chunks[:max_chunks]

        if self.is_root_cancelled(root_id):
            return "cancelled"

        try:
            embeddings = self.text_embedder.embed_documents([c.embed_text for c in chunks])
        except Exception as exc:
            logger.exception("Document text embedder failed while indexing %s", fpath)
            raise ModelLoadError(f"Document AI model failed: {exc}") from exc
        if self.is_root_cancelled(root_id):
            return "cancelled"

        content_id = self.doc_repo.insert_content_and_chunks(
            content_hash=content_hash,
            doc_type=extracted.doc_type,
            page_count=extracted.page_count,
            ocr_pages=extracted.ocr_pages,
            full_text=extracted.full_text,
            filename=fpath.name,
            chunks=chunks,
            embeddings=embeddings,
        )
        if self.is_root_cancelled(root_id):
            self.doc_repo.gc_all_orphan_contents()
            return "cancelled"
        self.doc_repo.upsert_file(
            root_id=root_id,
            content_id=content_id,
            path=canon,
            parent_dir=str(Path(canon).parent),
            filename=fpath.name,
            ext=fpath.suffix.lower(),
            size_bytes=fid.size_bytes,
            mtime_ns=fid.mtime_ns,
            volume_id=fid.volume_id,
            file_index=fid.file_index,
        )
        return "indexed"

    def get_status(self) -> DocStatus:
        return DocStatus(
            indexing=self._indexing,
            current_file=self._current_file,
            processed=self._processed,
            total_to_index=self._total_to_index,
            total_docs=self.doc_repo.count_files(),
            total_chunks=self.doc_repo.count_chunks(),
            embedder_ready=self.text_embedder.is_ready,
            ocr_available=self.ocr_backend.is_available,
            doc_roots=self.doc_root_repo.list_roots(),
        )

    def remove_root(self, root_id: int) -> bool:
        """Cancel any active indexing for root_id and remove all files/chunks belonging to it."""
        self.cancel_root(root_id)
        self.doc_repo.delete_files_for_root(root_id)
        removed = self.doc_root_repo.remove_root(root_id)
        self.doc_repo.gc_all_orphan_contents()
        return removed

    def reconcile_all_roots(self) -> dict[str, int]:
        """Sync offline moves, renames, edits, and deletions across all document roots."""
        totals = {"moved": 0, "deleted": 0, "indexed": 0, "deduplicated": 0, "skipped": 0, "failed": 0}
        for root in self.doc_root_repo.list_roots():
            rpath = Path(root.path)
            if not rpath.is_dir():
                continue
            s = self.reconcile_root(root.id, rpath, recursive=root.recursive)
            for k in totals:
                totals[k] += s.get(k, 0)
        return totals

    def reconcile_root(self, root_id: int, root_dir: Path, *, recursive: bool = True) -> dict[str, int]:
        """Match moved/renamed docs via NTFS identity (zero re-OCR/re-embed) and prune deleted files."""
        summary = {"moved": 0, "deleted": 0, "indexed": 0, "deduplicated": 0, "skipped": 0, "failed": 0}
        if self._shutdown_event.is_set():
            return summary
        self._current_file = str(root_dir)
        db_files = self.doc_repo.list_files_by_root(root_id)
        db_by_path = {f["path"]: f for f in db_files}
        db_by_ntfs: dict[tuple[int, int], dict] = {}
        for f in db_files:
            if f["volume_id"] is not None and f["file_index"] is not None:
                db_by_ntfs[(int(f["volume_id"]), int(f["file_index"]))] = f

        disk_files = self._discover_files(root_dir, recursive=recursive)
        seen_ids: set[int] = set()
        to_index: list[Path] = []
        incomplete_scan = False

        for fpath in disk_files:
            if self._shutdown_event.is_set() or self.is_root_cancelled(root_id):
                return summary
            canon = self.platform.normalize_path(fpath)
            existing = db_by_path.get(canon)
            if existing is not None:
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                if st.st_size == 0:
                    continue
                seen_ids.add(int(existing["id"]))
                if existing["mtime_ns"] == st.st_mtime_ns and existing["size_bytes"] == st.st_size:
                    summary["skipped"] += 1
                else:
                    to_index.append(fpath)
                continue

            try:
                fid = self.platform.get_file_identity(fpath)
            except OSError:
                incomplete_scan = True
                summary["skipped"] += 1
                continue
            if fid is None or fid.size_bytes == 0:
                continue

            # Check if this file was moved or renamed on the same NTFS volume
            ntfs_key = (
                (int(fid.volume_id), int(fid.file_index))
                if fid.volume_id is not None and fid.file_index is not None
                else None
            )
            moved_rec = db_by_ntfs.get(ntfs_key) if ntfs_key else None
            if moved_rec is not None and int(moved_rec["id"]) not in seen_ids:
                seen_ids.add(int(moved_rec["id"]))
                self.doc_repo.update_file_path(
                    file_id=int(moved_rec["id"]),
                    new_path=canon,
                    new_parent_dir=str(Path(canon).parent),
                    new_filename=fpath.name,
                    new_ext=fpath.suffix.lower(),
                    mtime_ns=fid.mtime_ns,
                    size_bytes=fid.size_bytes,
                )
                summary["moved"] += 1
                if moved_rec["mtime_ns"] != fid.mtime_ns or moved_rec["size_bytes"] != fid.size_bytes:
                    to_index.append(fpath)
                continue

            to_index.append(fpath)

        # Delete DB entries for files no longer on disk only on a complete, uninterrupted scan
        if not incomplete_scan and not self._shutdown_event.is_set() and not self.is_root_cancelled(root_id):
            for f in db_files:
                if int(f["id"]) not in seen_ids:
                    if self.doc_repo.delete_file_by_id(int(f["id"])):
                        summary["deleted"] += 1

        # Index any genuinely new or modified documents
        if to_index:
            with self._lock:
                self._active_runs += 1
                self._indexing = True
                self._total_to_index += len(to_index)
                if self._active_runs == 1:
                    self._processed = 0
                    self._current_file = None
            try:
                for idx, fpath in enumerate(to_index, start=1):
                    if self._wait_if_paused(root_id):
                        break
                    self._current_file = str(fpath)
                    try:
                        outcome = self._index_one(fpath, root_id=root_id, force=True)
                        if outcome == "cancelled":
                            break
                        if outcome in summary:
                            summary[outcome] += 1
                    except ModelLoadError:
                        raise
                    except Exception:
                        logger.exception("Document reconciliation failed for %s", fpath)
                        summary["failed"] += 1
                    finally:
                        with self._lock:
                            self._processed += 1
            finally:
                if self.is_root_cancelled(root_id):
                    self.doc_repo.delete_files_for_root(root_id)
                    self.doc_repo.gc_all_orphan_contents()
                should_unload = False
                with self._lock:
                    self._active_runs = max(0, self._active_runs - 1)
                    if self._active_runs == 0:
                        self._indexing = False
                        self._current_file = None
                        self._total_to_index = 0
                        self._processed = 0
                        should_unload = self.settings.low_memory_mode
                if should_unload:
                    self.text_embedder.unload()

        return summary
