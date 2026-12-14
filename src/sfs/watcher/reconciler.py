"""Zero-re-embedding path reconciler for live OS events and offline startup scans."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

from sfs.config import Settings
from sfs.core.hashing import compute_sha256
from sfs.core.types import FileRecord
from sfs.ingestion.pipeline import IndexingPipeline
from sfs.platform.base import PlatformAdapter
from sfs.storage.repositories import FileRepository, WatchRootRepository

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, str, str | None], None]


class PathReconciler:
    """Resolves moves, renames, folder renames, modifications, and deletes without re-embedding."""

    def __init__(
        self,
        *,
        settings: Settings,
        platform: PlatformAdapter,
        file_repo: FileRepository,
        root_repo: WatchRootRepository,
        pipeline: IndexingPipeline,
        on_event: EventCallback | None = None,
    ) -> None:
        self.settings = settings
        self.platform = platform
        self.file_repo = file_repo
        self.root_repo = root_repo
        self.pipeline = pipeline
        self.on_event = on_event
        self._reconciling = False

        self._lock = threading.Lock()
        # file_id -> Timer waiting to finalize deletion if no matching create arrives
        self._pending_delete_timers: dict[int, threading.Timer] = {}

    def _emit(self, kind: str, src: str, dst: str | None = None) -> None:
        if self.on_event is not None:
            try:
                self.on_event(kind, src, dst)
            except Exception:
                pass

    def _cancel_pending_delete_unlocked(self, file_id: int) -> bool:
        timer = self._pending_delete_timers.pop(file_id, None)
        if timer is not None:
            timer.cancel()
            return True
        return False

    def _schedule_delete(self, rec: FileRecord) -> None:
        grace = max(0.05, float(self.settings.delete_grace_seconds))

        def _finalize_delete() -> None:
            with self._lock:
                if rec.id not in self._pending_delete_timers:
                    return
                self._pending_delete_timers.pop(rec.id, None)

            current = self.file_repo.get_by_id(rec.id)
            if current is not None and not Path(current.path).exists():
                if self.file_repo.delete_file(rec.id):
                    self.pipeline.record_delete_stat(1)
                    self._emit("deleted", current.path, None)

        with self._lock:
            old_timer = self._pending_delete_timers.pop(rec.id, None)
            if old_timer is not None:
                old_timer.cancel()
            timer = threading.Timer(grace, _finalize_delete)
            timer.daemon = True
            self._pending_delete_timers[rec.id] = timer
            timer.start()

    def flush_pending_deletes(self) -> None:
        """Immediately execute any expired/outstanding deletes (useful on shutdown or tests)."""
        with self._lock:
            items = list(self._pending_delete_timers.items())
            self._pending_delete_timers.clear()
        for file_id, timer in items:
            timer.cancel()
            current = self.file_repo.get_by_id(file_id)
            if current is not None and not Path(current.path).exists():
                if self.file_repo.delete_file(file_id):
                    self.pipeline.record_delete_stat(1)
                    self._emit("deleted", current.path, None)

    def handle_moved(
        self,
        src_path: Path | str,
        dst_path: Path | str,
        *,
        is_directory: bool = False,
        root_id: int | None = None,
    ) -> None:
        canon_src = self.platform.normalize_path(src_path)
        canon_dst = self.platform.normalize_path(dst_path)
        dst_p = Path(canon_dst)

        if is_directory or dst_p.is_dir():
            if self.pipeline.is_excluded_path(dst_p):
                # Directory moved into excluded location -> purge indexed descendants
                for child in self.file_repo.list_files_under_prefix(canon_src):
                    if self.file_repo.delete_file(child.id):
                        self.pipeline.record_delete_stat(1)
                return

            updated = self.file_repo.batch_rename_directory(canon_src, canon_dst)
            if updated > 0:
                self.pipeline.record_move_stat(updated)
                self._emit("dir_moved", canon_src, canon_dst)
            return

        # Single file move / rename
        existing = self.file_repo.get_by_path(canon_src)
        if self.pipeline.is_excluded_path(dst_p) or not self.pipeline.is_supported_file(dst_p):
            if existing is not None:
                with self._lock:
                    self._cancel_pending_delete_unlocked(existing.id)
                if self.file_repo.delete_file(existing.id):
                    self.pipeline.record_delete_stat(1)
                    self._emit("deleted", canon_src, None)
            return

        if existing is not None:
            with self._lock:
                self._cancel_pending_delete_unlocked(existing.id)
            vol_id = None
            file_idx = None
            if dst_p.exists():
                ident = self.platform.get_file_identity(dst_p)
                vol_id, file_idx = ident.volume_id, ident.file_index
            self.file_repo.update_file_path(
                existing.id,
                canon_dst,
                str(dst_p.parent),
                dst_p.name,
                volume_id=vol_id,
                file_index=file_idx,
            )
            self.pipeline.record_move_stat(1)
            self._emit("moved", canon_src, canon_dst)
            return

        # File moved into watched root from outside
        if dst_p.is_file():
            self.handle_created_or_modified(dst_p, root_id=root_id)

    def handle_deleted(self, src_path: Path | str, *, is_directory: bool = False) -> None:
        canon_src = self.platform.normalize_path(src_path)
        if is_directory:
            for child in self.file_repo.list_files_under_prefix(canon_src):
                self._schedule_delete(child)
            return

        rec = self.file_repo.get_by_path(canon_src)
        if rec is not None:
            self._schedule_delete(rec)
        else:
            # Might have been a directory delete reported without is_directory flag on Windows
            children = self.file_repo.list_files_under_prefix(canon_src)
            for child in children:
                self._schedule_delete(child)

    def _try_match_moved_record(self, dst_p: Path) -> FileRecord | None:
        """Check NTFS file ID first, then SHA-256 hash against missing/pending-delete records."""
        try:
            ident = self.platform.get_file_identity(dst_p)
        except OSError:
            return None

        by_ntfs = self.file_repo.find_by_ntfs_id(ident.volume_id, ident.file_index)
        if by_ntfs is not None:
            with self._lock:
                is_pending = by_ntfs.id in self._pending_delete_timers
            if is_pending or not Path(by_ntfs.path).exists():
                return by_ntfs

        with self._lock:
            has_pending = bool(self._pending_delete_timers)
        if has_pending:
            try:
                sha256 = compute_sha256(dst_p)
            except OSError:
                return None
            for cand in self.file_repo.find_by_hash_and_size(sha256, ident.size_bytes):
                with self._lock:
                    cand_pending = cand.id in self._pending_delete_timers
                if cand_pending or not Path(cand.path).exists():
                    return cand

        return None

    def handle_created_or_modified(
        self, path: Path | str, *, root_id: int | None = None
    ) -> None:
        canon = self.platform.normalize_path(path)
        p = Path(canon)
        if not p.is_file() or self.pipeline.is_excluded_path(p) or not self.pipeline.is_supported_file(p):
            return

        existing_at_path = self.file_repo.get_by_path(canon)
        if existing_at_path is not None:
            with self._lock:
                self._cancel_pending_delete_unlocked(existing_at_path.id)
            self.pipeline.enqueue_path(p, root_id=root_id)
            return

        # New path: check whether an already-indexed file was moved/renamed here
        moved_rec = self._try_match_moved_record(p)
        if moved_rec is not None:
            with self._lock:
                self._cancel_pending_delete_unlocked(moved_rec.id)
            ident = self.platform.get_file_identity(p)
            old_path = moved_rec.path
            self.file_repo.update_file_path(
                moved_rec.id,
                canon,
                str(p.parent),
                p.name,
                volume_id=ident.volume_id,
                file_index=ident.file_index,
            )
            self.pipeline.record_move_stat(1)
            self._emit("moved", old_path, canon)
            return

        self.pipeline.enqueue_path(p, root_id=root_id)
        self._emit("queued", canon, None)

    def reconcile_root(
        self, root_path: Path | str, *, root_id: int | None = None, recursive: bool = True
    ) -> dict[str, int]:
        """Reconcile offline moves, renames, edits, additions, and deletions for a watched root."""
        canon_root = self.platform.normalize_path(root_path)
        if root_id is None:
            root_rec = self.root_repo.add_root(canon_root, recursive=recursive)
            root_id = root_rec.id

        disk_files = self.pipeline.discover_files(canon_root, recursive=recursive)
        disk_norms = {os.path.normcase(self.platform.normalize_path(p)) for p in disk_files}
        db_records = self.file_repo.list_files_under_prefix(canon_root)
        by_path: dict[str, FileRecord] = {
            os.path.normcase(r.path): r for r in db_records
        }
        # Derive missing records from the disk walk set (0 redundant Path.exists() syscalls)
        missing_by_id: dict[int, FileRecord] = {
            r.id: r for r in db_records if os.path.normcase(r.path) not in disk_norms
        }
        missing_by_ntfs: dict[tuple[int, int], FileRecord] = {
            (r.volume_id, r.file_index): r
            for r in missing_by_id.values()
            if r.volume_id and r.file_index
        }
        summary = {"indexed": 0, "skipped": 0, "moved": 0, "deleted": 0, "failed": 0}
        to_index: list[Path] = []
        incomplete_scan = False

        for fpath in disk_files:
            if self.pipeline._shutdown_event.is_set() or self.pipeline.is_root_cancelled(root_id):
                # Never prune unresolved missing_by_id records on an interrupted/shutdown scan
                return summary
            canon_f = self.platform.normalize_path(fpath)
            norm_f = os.path.normcase(canon_f)

            if norm_f in by_path:
                rec = by_path[norm_f]
                try:
                    st = fpath.stat()
                    if st.st_mtime_ns == rec.mtime_ns and st.st_size == rec.size_bytes:
                        summary["skipped"] = summary.get("skipped", 0) + 1
                        continue
                except OSError:
                    summary["skipped"] = summary.get("skipped", 0) + 1
                    continue
                to_index.append(Path(canon_f))
                continue

            # Unseen path: check if it matches an offline-moved record via NTFS ID or SHA-256
            matched: FileRecord | None = None
            try:
                ident = self.platform.get_file_identity(fpath)
            except OSError:
                incomplete_scan = True
                summary["skipped"] += 1
                continue
            if ident.volume_id and ident.file_index:
                cand = missing_by_ntfs.get((ident.volume_id, ident.file_index))
                if cand is not None and cand.id in missing_by_id:
                    matched = cand

            if matched is None and missing_by_id:
                try:
                    sha = compute_sha256(fpath)
                except OSError:
                    incomplete_scan = True
                    summary["skipped"] += 1
                    continue
                for cand in list(missing_by_id.values()):
                    if cand.size_bytes == ident.size_bytes and cand.content_hash == sha:
                        matched = cand
                        break

            if matched is not None:
                missing_by_id.pop(matched.id, None)
                self.file_repo.update_file_path(
                    matched.id,
                    canon_f,
                    str(Path(canon_f).parent),
                    Path(canon_f).name,
                    volume_id=ident.volume_id,
                    file_index=ident.file_index,
                )
                self.pipeline.record_move_stat(1)
                summary["moved"] += 1
            else:
                to_index.append(Path(canon_f))

        # Index all new/modified photos newest-first in full ONNX batches (5-8x faster than 1-by-1)
        if to_index and not self.pipeline._shutdown_event.is_set() and not self.pipeline.is_root_cancelled(root_id):
            def _newest_first(p: Path) -> int:
                try:
                    st = p.stat()
                    return -max(int(st.st_mtime_ns), int(st.st_ctime_ns))
                except OSError:
                    return 0

            to_index.sort(key=_newest_first)
            batch_sum = self.pipeline.index_paths(to_index, root_id=root_id)
            for k in ("indexed", "deduplicated", "near_duplicate", "skipped", "failed", "cancelled"):
                if k in batch_sum:
                    summary[k] = summary.get(k, 0) + int(batch_sum[k])

        # Purge genuinely deleted files only when the scan completed cleanly without lookup failures
        if not incomplete_scan and not self.pipeline._shutdown_event.is_set() and not self.pipeline.is_root_cancelled(root_id):
            for orphan in missing_by_id.values():
                if self.file_repo.delete_file(orphan.id):
                    self.pipeline.record_delete_stat(1)
                    summary["deleted"] += 1

        return summary

    @property
    def is_reconciling(self) -> bool:
        return self._reconciling

    def reconcile_all_roots(self) -> dict[str, int]:
        totals = {"indexed": 0, "skipped": 0, "moved": 0, "deleted": 0, "failed": 0}
        self._reconciling = True
        try:
            for root in self.root_repo.list_roots():
                if self.pipeline._shutdown_event.is_set():
                    break
                if Path(root.path).exists():
                    sub = self.reconcile_root(root.path, root_id=root.id, recursive=root.recursive)
                    for k, v in sub.items():
                        totals[k] = totals.get(k, 0) + v
        finally:
            self._reconciling = False
        return totals


import os  # noqa: E402
