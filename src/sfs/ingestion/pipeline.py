"""Clean, unified visual image indexing pipeline with exact SHA-256 and dHash near-dup skipping."""

from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from sfs.config import Settings
from sfs.core.hashing import compute_sha256
from sfs.core.types import ImageExtractionResult, IndexStatus
from sfs.ingestion.extractors import ImageExtractor, dhash_hamming_distance
from sfs.models.base import VisionEmbedder
from sfs.platform.base import FileIdentity, PlatformAdapter
from sfs.storage.repositories import (
    FileLinkPayload,
    FileRepository,
    NewContentPayload,
    WatchRootRepository,
)

logger = logging.getLogger(__name__)


@dataclass
class _PreparedImage:
    canon_str: str
    canon_path: Path
    ext: str
    identity: FileIdentity
    content_hash: str
    root_id: int | None


class IndexingPipeline:
    """Indexes images: Skip unchanged -> Exact/dHash dedup -> Thumbnail -> Vision AI -> SQLite."""

    def __init__(
        self,
        *,
        settings: Settings,
        platform: PlatformAdapter,
        file_repo: FileRepository,
        root_repo: WatchRootRepository,
        vision_embedder: VisionEmbedder,
    ) -> None:
        self.settings = settings
        self.platform = platform
        self.file_repo = file_repo
        self.root_repo = root_repo
        self.vision_embedder = vision_embedder
        self.image_extractor = ImageExtractor(settings)

        self._stats_lock = threading.Lock()
        self._active_runs = 0
        self._processed = 0
        self._deduplicated = 0
        self._near_duplicates = 0
        self._skipped = 0
        self._moved = 0
        self._deleted = 0
        self._failed = 0
        self._current_file: str | None = None

        self._queue: queue.Queue[tuple[str, int | None, bool] | None] = queue.Queue()
        self._pending_paths: set[str] = set()
        self._cancelled_roots: set[int] = set()
        self._shutdown_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # Set = running, Clear = paused
        self._worker_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def request_shutdown(self) -> None:
        """Stop all active photo indexing loops cleanly on app exit WITHOUT deleting indexed photos."""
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
        with self._stats_lock:
            self._cancelled_roots.add(int(root_id))

    def is_root_cancelled(self, root_id: int | None) -> bool:
        if root_id is None:
            return False
        with self._stats_lock:
            return int(root_id) in self._cancelled_roots

    def is_supported_file(self, path: Path) -> bool:
        return path.suffix.lower() in self.settings.supported_image_exts

    def is_excluded_path(self, path: Path, root_path: Path | str | None = None) -> bool:
        excluded_lower = {name.lower() for name in self.settings.excluded_dir_names}
        p_norm = os.path.normcase(self.platform.normalize_path(path))

        candidate_roots: list[str] = []
        if root_path is not None:
            candidate_roots.append(self.platform.normalize_path(root_path))
        else:
            candidate_roots.extend(r.path for r in self.root_repo.list_roots())

        for r_str in candidate_roots:
            r_clean = r_str.rstrip("\\/")
            r_norm = os.path.normcase(r_clean)
            if p_norm == r_norm:
                return False
            if p_norm.startswith(r_norm + os.sep):
                rel = p_norm[len(r_norm) + 1 :]
                rel_parts = Path(rel).parts
                dir_parts = rel_parts[:-1] if self.is_supported_file(path) else rel_parts
                return any(
                    seg.lower() in excluded_lower or seg.startswith(".")
                    for seg in dir_parts
                )

        parts_to_check = path.parts[:-1] if self.is_supported_file(path) else path.parts
        return any(seg.lower() in excluded_lower for seg in parts_to_check)

    def discover_files(self, root_dir: Path | str, recursive: bool = True) -> list[Path]:
        root = Path(self.platform.normalize_path(root_dir))
        if not root.exists():
            return []
        if root.is_file():
            return [root] if self.is_supported_file(root) else []

        excluded_lower = {name.lower() for name in self.settings.excluded_dir_names}
        found: list[Path] = []

        for current_root, dirs, filenames in os.walk(root):
            curr_path = Path(current_root)
            if not recursive and curr_path != root:
                dirs[:] = []
                continue

            dirs[:] = [
                d
                for d in dirs
                if d.lower() not in excluded_lower
                and not d.startswith(".")
                and not self.platform.is_hidden_or_system(curr_path / d)
            ]

            for fname in filenames:
                if fname.startswith(".") or fname.startswith("~$"):
                    continue
                fpath = curr_path / fname
                if self.is_supported_file(fpath):
                    found.append(fpath)

        return found

    def record_move_stat(self, count: int = 1) -> None:
        with self._stats_lock:
            self._moved += count

    def record_delete_stat(self, count: int = 1) -> None:
        with self._stats_lock:
            self._deleted += count

    def get_status(self) -> IndexStatus:
        counts = self.file_repo.get_counts()
        roots = self.root_repo.list_roots()
        search_ready = bool(getattr(self.vision_embedder, "is_search_ready", True))
        with self._stats_lock:
            return IndexStatus(
                queued=self._queue.qsize(),
                processed=self._processed,
                deduplicated=self._deduplicated,
                near_duplicates=self._near_duplicates,
                skipped=self._skipped,
                moved=self._moved,
                deleted=self._deleted,
                failed=self._failed,
                current_file=self._current_file,
                total_indexed_files=counts["files"],
                total_unique_contents=counts["contents"],
                search_ready=search_ready,
                watched_roots=roots,
            )

    @staticmethod
    def _find_near_dup_content_id(
        dhash: int | None, existing_dhashes: Sequence[tuple[int, int]], max_hamming: int
    ) -> int | None:
        if dhash is None or max_hamming < 0:
            return None
        for cid, existing_h in existing_dhashes:
            if dhash_hamming_distance(dhash, existing_h) <= max_hamming:
                return cid
        return None

    def index_paths(
        self,
        paths: Sequence[Path | str],
        *,
        root_id: int | None = None,
        force: bool = False,
        batch_size: int | None = None,
        on_progress: Callable[[int, int, Path, str], None] | None = None,
    ) -> dict[str, int]:
        """Unified indexing entry point for 1 image or 100,000 images."""
        eff_batch = max(1, int(batch_size or self.settings.ingest_batch_size))
        total = len(paths)
        counts = {
            "indexed": 0,
            "deduplicated": 0,
            "near_duplicates": 0,
            "skipped": 0,
            "failed": 0,
            "total": total,
        }
        completed = 0
        # Load compact (content_id, dhash) list once per run for < 0.1 ms near-duplicate matching
        known_dhashes = (
            self.file_repo.list_content_dhashes()
            if (not force and self.settings.near_dup_max_hamming >= 0)
            else []
        )

        with self._stats_lock:
            self._active_runs += 1
        try:
            for start in range(0, total, eff_batch):
                if self._wait_if_paused(root_id):
                    counts["cancelled"] = 1
                    break
                slice_paths = paths[start : start + eff_batch]
                batch_results = self._process_batch(
                    slice_paths,
                    root_id=root_id,
                    force=force,
                    known_dhashes=known_dhashes,
                )
                if self.is_root_cancelled(root_id):
                    counts["cancelled"] = 1
                    break
                for fpath, outcome in batch_results:
                    completed += 1
                    if outcome == "deduplicated":
                        counts["deduplicated"] += 1
                        counts["indexed"] += 1
                    elif outcome == "near_duplicate":
                        counts["near_duplicates"] += 1
                        counts["indexed"] += 1
                    else:
                        counts[outcome] = counts.get(outcome, 0) + 1
                    if on_progress is not None:
                        on_progress(completed, total, fpath, outcome)
        finally:
            should_unload = False
            with self._stats_lock:
                self._active_runs = max(0, self._active_runs - 1)
                if self._active_runs == 0 and total > 0 and self.settings.low_memory_mode:
                    should_unload = True
            if should_unload:
                unload_fn = getattr(self.vision_embedder, "unload_image_encoder", None)
                if callable(unload_fn):
                    unload_fn()

        return counts

    def _process_batch(
        self,
        batch_paths: Sequence[Path | str],
        *,
        root_id: int | None,
        force: bool,
        known_dhashes: list[tuple[int, int]],
    ) -> list[tuple[Path, str]]:
        outcomes: list[tuple[Path, str]] = []
        file_links: list[FileLinkPayload] = []
        unique_to_extract: dict[str, _PreparedImage] = {}
        pending_new_links: list[tuple[_PreparedImage, bool]] = []

        for raw_p in batch_paths:
            canon_str = self.platform.normalize_path(raw_p)
            canon_path = Path(canon_str)
            if not canon_path.is_file() or not self.is_supported_file(canon_path):
                with self._stats_lock:
                    self._skipped += 1
                outcomes.append((canon_path, "skipped"))
                continue

            try:
                identity = self.platform.get_file_identity(canon_path)
                existing = self.file_repo.get_by_path(canon_str)
                if (
                    existing is not None
                    and not force
                    and existing.size_bytes == identity.size_bytes
                    and existing.mtime_ns == identity.mtime_ns
                ):
                    with self._stats_lock:
                        self._skipped += 1
                    outcomes.append((canon_path, "skipped"))
                    continue

                sha256 = compute_sha256(canon_path)
                if existing is not None and not force and existing.content_hash == sha256:
                    with self._stats_lock:
                        self._skipped += 1
                    outcomes.append((canon_path, "skipped"))
                    continue

                prep = _PreparedImage(
                    canon_str=canon_str,
                    canon_path=canon_path,
                    ext=canon_path.suffix.lower(),
                    identity=identity,
                    content_hash=sha256,
                    root_id=root_id,
                )

                # Exact SHA-256 duplicate already in `contents` -> zero extraction, zero AI
                if not force and self.file_repo.get_content_id_by_hash(sha256) is not None:
                    file_links.append(
                        FileLinkPayload(
                            root_id=root_id,
                            path=canon_str,
                            parent_dir=str(canon_path.parent),
                            filename=canon_path.name,
                            ext=prep.ext,
                            size_bytes=identity.size_bytes,
                            mtime_ns=identity.mtime_ns,
                            volume_id=identity.volume_id,
                            file_index=identity.file_index,
                            content_hash=sha256,
                        )
                    )
                    with self._stats_lock:
                        self._processed += 1
                        self._deduplicated += 1
                    outcomes.append((canon_path, "deduplicated"))
                    continue

                if sha256 in unique_to_extract:
                    pending_new_links.append((prep, True))
                else:
                    unique_to_extract[sha256] = prep
                    pending_new_links.append((prep, False))
            except Exception as exc:
                logger.exception("Failed preparing %s: %s", canon_str, exc)
                with self._stats_lock:
                    self._failed += 1
                outcomes.append((canon_path, "failed"))

        # Extract thumbnails + 64-bit dHash, and check near-duplicates before running Vision AI
        max_hamming = -1 if force else self.settings.near_dup_max_hamming
        extracted_for_ai: dict[str, tuple[_PreparedImage, ImageExtractionResult]] = {}
        near_dup_target_cid: dict[str, int] = {}       # sha256 -> existing DB content_id
        near_dup_target_hash: dict[str, str] = {}      # sha256 -> intra-batch canonical sha256
        batch_dhashes: list[tuple[str, int]] = []      # (canonical_sha256, dhash) created in this batch

        for sha256, prep in unique_to_extract.items():
            with self._stats_lock:
                self._current_file = prep.canon_str
            try:
                res = self.image_extractor.extract(prep.canon_path)
                if res.skipped_reason or res.thumbnail is None:
                    continue

                # 1. Check against already-indexed DB contents
                matched_cid = self._find_near_dup_content_id(res.dhash, known_dhashes, max_hamming)
                if matched_cid is not None:
                    near_dup_target_cid[sha256] = matched_cid
                    continue

                # 2. Check against earlier images in this same batch
                matched_batch_hash: str | None = None
                if res.dhash is not None and max_hamming >= 0:
                    for b_hash, b_dhash in batch_dhashes:
                        if dhash_hamming_distance(res.dhash, b_dhash) <= max_hamming:
                            matched_batch_hash = b_hash
                            break
                if matched_batch_hash is not None:
                    near_dup_target_hash[sha256] = matched_batch_hash
                    continue

                extracted_for_ai[sha256] = (prep, res)
                if res.dhash is not None:
                    batch_dhashes.append((sha256, res.dhash))
            except Exception as exc:
                logger.exception("Failed extracting %s: %s", prep.canon_str, exc)

        with self._stats_lock:
            self._current_file = None

        # Run MobileCLIP ONLY on genuinely unique, non-near-duplicate images
        ordered_items = list(extracted_for_ai.values())
        new_contents: list[NewContentPayload] = []
        if ordered_items:
            thumbs = [res.thumbnail for _, res in ordered_items if res.thumbnail is not None]
            v_vecs = self.vision_embedder.embed_images(thumbs)
            for (prep, res), v_vec in zip(ordered_items, v_vecs):
                new_contents.append(
                    NewContentPayload(
                        content_hash=prep.content_hash,
                        dhash=res.dhash,
                        size_bytes=prep.identity.size_bytes,
                        width=res.width,
                        height=res.height,
                        vision_embedding=v_vec,
                    )
                )

        for prep, is_intra_exact in pending_new_links:
            if prep.content_hash in near_dup_target_cid:
                file_links.append(
                    FileLinkPayload(
                        root_id=prep.root_id,
                        path=prep.canon_str,
                        parent_dir=str(prep.canon_path.parent),
                        filename=prep.canon_path.name,
                        ext=prep.ext,
                        size_bytes=prep.identity.size_bytes,
                        mtime_ns=prep.identity.mtime_ns,
                        volume_id=prep.identity.volume_id,
                        file_index=prep.identity.file_index,
                        content_hash=prep.content_hash,
                        target_content_id=near_dup_target_cid[prep.content_hash],
                    )
                )
                with self._stats_lock:
                    self._processed += 1
                    self._near_duplicates += 1
                outcomes.append((prep.canon_path, "near_duplicate"))
                continue

            if prep.content_hash in near_dup_target_hash:
                target_hash = near_dup_target_hash[prep.content_hash]
                file_links.append(
                    FileLinkPayload(
                        root_id=prep.root_id,
                        path=prep.canon_str,
                        parent_dir=str(prep.canon_path.parent),
                        filename=prep.canon_path.name,
                        ext=prep.ext,
                        size_bytes=prep.identity.size_bytes,
                        mtime_ns=prep.identity.mtime_ns,
                        volume_id=prep.identity.volume_id,
                        file_index=prep.identity.file_index,
                        content_hash=target_hash,
                    )
                )
                with self._stats_lock:
                    self._processed += 1
                    self._near_duplicates += 1
                outcomes.append((prep.canon_path, "near_duplicate"))
                continue

            if prep.content_hash not in extracted_for_ai:
                with self._stats_lock:
                    self._skipped += 1
                outcomes.append((prep.canon_path, "skipped"))
                continue

            file_links.append(
                FileLinkPayload(
                    root_id=prep.root_id,
                    path=prep.canon_str,
                    parent_dir=str(prep.canon_path.parent),
                    filename=prep.canon_path.name,
                    ext=prep.ext,
                    size_bytes=prep.identity.size_bytes,
                    mtime_ns=prep.identity.mtime_ns,
                    volume_id=prep.identity.volume_id,
                    file_index=prep.identity.file_index,
                    content_hash=prep.content_hash,
                )
            )
            with self._stats_lock:
                self._processed += 1
                if is_intra_exact:
                    self._deduplicated += 1
            outcomes.append((prep.canon_path, "deduplicated" if is_intra_exact else "indexed"))

        if new_contents or file_links:
            if not self.is_root_cancelled(root_id):
                self.file_repo.commit_batch(new_contents, file_links)
            # Refresh known_dhashes with newly committed contents for subsequent batches
            if max_hamming >= 0 and new_contents:
                for item in new_contents:
                    if item.dhash is not None:
                        cid = self.file_repo.get_content_id_by_hash(item.content_hash)
                        if cid is not None:
                            known_dhashes.append((cid, item.dhash))

        return outcomes

    def index_file(
        self, path: Path | str, *, root_id: int | None = None, force: bool = False
    ) -> str:
        summary = self.index_paths([path], root_id=root_id, force=force, batch_size=1)
        if summary["failed"]:
            return "failed"
        if summary["indexed"]:
            return "indexed"
        return "skipped"

    def index_directory(
        self,
        folder: Path | str,
        *,
        recursive: bool = True,
        force: bool = False,
        batch_size: int | None = None,
        on_progress: Callable[[int, int, Path, str], None] | None = None,
    ) -> dict[str, int]:
        canon_root = self.platform.normalize_path(folder)
        root_rec = self.root_repo.add_root(canon_root, recursive=recursive)
        files = self.discover_files(canon_root, recursive=recursive)
        return self.index_paths(
            files,
            root_id=root_rec.id,
            force=force,
            batch_size=batch_size,
            on_progress=on_progress,
        )

    def start_worker(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, name="sfs-index-worker", daemon=True
        )
        self._worker_thread.start()

    def stop_worker(self, timeout: float | None = None) -> None:
        self._stop_event.set()
        self._queue.put(None)
        worker_thread = self._worker_thread
        if worker_thread is not None:
            worker_thread.join(timeout=timeout)
            if worker_thread.is_alive():
                raise TimeoutError("The indexing worker did not stop before the timeout.")
            self._worker_thread = None

    def enqueue_path(
        self, path: Path | str, *, root_id: int | None = None, force: bool = False
    ) -> None:
        canon = self.platform.normalize_path(path)
        with self._stats_lock:
            if canon in self._pending_paths and not force:
                return
            self._pending_paths.add(canon)
        self._queue.put((canon, root_id, force))

    def wait_until_idle(self, timeout: float = 30.0) -> bool:
        done_event = threading.Event()

        def _waiter():
            self._queue.join()
            done_event.set()

        t = threading.Thread(target=_waiter, daemon=True)
        t.start()
        return done_event.wait(timeout=timeout)

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            canon, root_id, force = item
            try:
                if root_id is not None:
                    active_ids = {r.id for r in self.root_repo.list_roots()}
                    if root_id not in active_ids:
                        continue
                self.index_file(canon, root_id=root_id, force=force)
            except Exception as exc:
                logger.warning("Background index_file skipped for %s (root_id=%s): %s", canon, root_id, exc)
            finally:
                with self._stats_lock:
                    self._pending_paths.discard(canon)
                self._queue.task_done()
