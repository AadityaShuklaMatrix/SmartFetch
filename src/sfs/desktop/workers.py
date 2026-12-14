"""Background search, preview rendering, and 10-minute idle RAM management for the Desktop App."""

from __future__ import annotations

import io
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

from PIL import Image, ImageOps

from sfs.container import SfsContainer
from sfs.core.types import SearchQuery, SearchResult
from sfs.docs.types import DocSearchResult
from sfs.platform.memory import release_unused_memory

SearchMode = Literal["all", "documents", "images", "pdf", "docx", "pptx", "text", "ocr"]
SearchIntent = Literal["filename", "content"]


@dataclass
class SearchBundle:
    query: str
    mode: SearchMode
    seq_id: int
    elapsed_ms: float
    doc_results: list[DocSearchResult] = field(default_factory=list)
    image_results: list[SearchResult] = field(default_factory=list)
    intent: SearchIntent = "content"


def run_desktop_search(
    container: SfsContainer,
    query: str,
    mode: SearchMode = "all",
    intent: SearchIntent = "content",
    *,
    seq_id: int = 0,
    limit: int = 8,
) -> SearchBundle:
    """Execute isolated Document and/or Visual Image search cleanly on a single worker thread.

    - `all`: runs BOTH Documents (excluding image_ocr) and Visual Images separately (never mixing scores).
    - `documents`: Real documents only (PDF, Word, PowerPoint, Text — excludes image_ocr screenshots).
    - `images`: Visual photo search only.
    - `pdf` / `docx` / `pptx` / `text`: Documents filtered to that specific format.
    - `ocr`: Text extracted via OCR from scanned images/screenshots only.
    """
    q = query.strip()
    t0 = time.perf_counter()
    if not q:
        return SearchBundle(query=q, mode=mode, intent=intent, seq_id=seq_id, elapsed_ms=0.0)

    doc_hits: list[DocSearchResult] = []
    img_hits: list[SearchResult] = []

    if mode == "all":
        doc_hits = container.doc_search_engine.search(
            q, limit=limit, exclude_doc_types={"image_ocr"}, intent=intent
        )
        img_hits = container.search_engine.search(SearchQuery(query=q, limit=limit), intent=intent)
    elif mode == "documents":
        doc_hits = container.doc_search_engine.search(
            q, limit=limit, exclude_doc_types={"image_ocr"}, intent=intent
        )
    elif mode in ("pdf", "docx", "pptx", "text"):
        doc_hits = container.doc_search_engine.search(q, limit=limit, doc_type=mode, intent=intent)
    elif mode == "ocr":
        doc_hits = container.doc_search_engine.search(q, limit=limit, doc_type="image_ocr", intent=intent)
    elif mode == "images":
        img_hits = container.search_engine.search(SearchQuery(query=q, limit=limit), intent=intent)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return SearchBundle(
        query=q,
        mode=mode,
        intent=intent,
        seq_id=seq_id,
        elapsed_ms=elapsed_ms,
        doc_results=doc_hits,
        image_results=img_hits,
    )


class IdleModelManager:
    """Keeps lightweight search encoders warm while active and unloads them after idle_seconds."""

    def __init__(self, container: SfsContainer, *, idle_seconds: float = 120.0) -> None:
        self.container = container
        self.idle_seconds = float(idle_seconds)
        self._last_activity = time.monotonic()
        self._unloaded = False

    def touch(self) -> None:
        self._last_activity = time.monotonic()
        self._unloaded = False

    def _is_indexing_active(self) -> bool:
        try:
            if self.container.doc_pipeline.get_status().indexing:
                return True
        except Exception:
            logger.debug("Could not inspect doc_pipeline status during idle check", exc_info=True)
        try:
            p_status = self.container.pipeline.get_status()
            if p_status.queued > 0 or p_status.current_file is not None:
                return True
        except Exception:
            logger.debug("Could not inspect photo pipeline status during idle check", exc_info=True)
        return False

    def check_and_unload(self, *, now: float | None = None) -> bool:
        """Unload vision + text query models if idle past idle_seconds. Returns True if unloaded."""
        if self._unloaded:
            return False
        current = time.monotonic() if now is None else now
        if self._is_indexing_active():
            self._last_activity = current
            return False
        if (current - self._last_activity) < self.idle_seconds:
            return False
        vis = self.container.vision_embedder
        for fn_name in ("unload_all", "unload_image_encoder", "unload"):
            fn = getattr(vis, fn_name, None)
            if callable(fn):
                fn()
                break
        self.container.text_embedder.unload()
        release_unused_memory()
        self._unloaded = True
        return True


def render_pdf_page_png(path: str | Path, page_num: int = 1, *, scale: float = 1.6) -> bytes:
    """Render a single PDF page to crisp PNG bytes via pypdfium2."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(path))
    try:
        if len(doc) == 0:
            return b""
        idx = max(0, min(page_num - 1, len(doc) - 1))
        page = doc[idx]
        try:
            bitmap = page.render(scale=scale)
            try:
                img = bitmap.to_pil()
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        doc.close()

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_image_preview_png(path: str | Path, *, max_size: tuple[int, int] = (900, 900)) -> bytes:
    """Load an image with EXIF auto-rotation and resize cleanly for preview/thumbnails."""
    with Image.open(path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        img.thumbnail(max_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


def make_qt_search_thread(container: SfsContainer):
    """Create a persistent QThread that executes searches reliably without GC/signal drops.

    Keeps a single latest-request slot so rapid typing skips stale queries automatically
    and reuses one warm SQLite connection across unlimited consecutive searches.
    """
    import threading

    from PySide6.QtCore import QThread, Signal

    class _SearchThread(QThread):
        finished_search = Signal(object)
        failed_search = Signal(int, str)

        def __init__(self) -> None:
            super().__init__()
            self._lock = threading.Lock()
            self._event = threading.Event()
            self._stop = False
            self._pending: tuple[str, SearchMode, SearchIntent, int, int] | None = None

        def submit(
            self, query: str, mode: SearchMode, seq_id: int, limit: int = 8,
            intent: SearchIntent = "filename",
        ) -> None:
            with self._lock:
                self._pending = (query, mode, intent, seq_id, limit)
            self._event.set()

        def stop(self) -> None:
            self._stop = True
            self._event.set()
            self.wait()

        def run(self) -> None:
            while not self._stop:
                self._event.wait()
                self._event.clear()
                while not self._stop:
                    with self._lock:
                        req = self._pending
                        self._pending = None
                    if req is None:
                        break
                    query, mode, intent, seq_id, limit = req
                    try:
                        bundle = run_desktop_search(
                            container, query, mode, intent=intent, seq_id=seq_id, limit=limit
                        )
                        self.finished_search.emit(bundle)
                    except Exception as exc:
                        logger.exception("Desktop search failed for query=%r mode=%s", query, mode)
                        self.failed_search.emit(seq_id, str(exc))

    return _SearchThread()


def make_qt_thumb_thread():
    """Create a persistent QThread that decodes small photo thumbnails off the main UI thread."""
    import threading
    from collections import deque

    from PySide6.QtCore import QThread, Signal

    class _ThumbThread(QThread):
        thumb_ready = Signal(str, bytes)

        def __init__(self) -> None:
            super().__init__()
            self._lock = threading.Lock()
            self._event = threading.Event()
            self._stop = False
            self._queue: deque[str] = deque()
            self._queued_set: set[str] = set()

        def request_many(self, paths: list[str]) -> None:
            with self._lock:
                for p in paths:
                    if p not in self._queued_set:
                        self._queued_set.add(p)
                        self._queue.append(p)
            self._event.set()

        def stop(self) -> None:
            self._stop = True
            self._event.set()
            self.wait()

        def run(self) -> None:
            while not self._stop:
                self._event.wait()
                self._event.clear()
                while not self._stop:
                    with self._lock:
                        path = self._queue.popleft() if self._queue else None
                        if path is not None:
                            self._queued_set.discard(path)
                    if path is None:
                        break
                    try:
                        raw = render_image_preview_png(path, max_size=(96, 96))
                        if raw:
                            self.thumb_ready.emit(path, raw)
                    except Exception:
                        logger.warning("Failed to render thumbnail for %s", path, exc_info=True)

    return _ThumbThread()


def make_qt_index_worker(container: SfsContainer, folder: str, kind: Literal["photos", "docs"]):
    """Create a QRunnable that indexes a photo or document folder in the background."""
    from PySide6.QtCore import QObject, QRunnable, Signal

    class _Signals(QObject):
        finished = Signal(str, dict)
        failed = Signal(str)

    class _Worker(QRunnable):
        def __init__(self) -> None:
            super().__init__()
            self.signals = _Signals()

        def run(self) -> None:
            try:
                if kind == "photos":
                    summary = container.pipeline.index_directory(folder, recursive=True)
                else:
                    summary = container.doc_pipeline.index_directory(folder, recursive=True)
                self.signals.finished.emit(kind, summary)
            except Exception as exc:
                logger.exception("Background %s indexing failed for %s", kind, folder)
                self.signals.failed.emit(str(exc))

    return _Worker()


def make_qt_reconcile_worker(container: SfsContainer):
    """Create a QRunnable that reconciles Photo and Document roots in parallel threads."""
    import threading

    from PySide6.QtCore import QObject, QRunnable, Signal

    class _Signals(QObject):
        finished = Signal(dict)
        failed = Signal(str)

    class _Worker(QRunnable):
        def __init__(self) -> None:
            super().__init__()
            self.signals = _Signals()

        def run(self) -> None:
            try:
                summaries: dict[str, dict] = {}
                errors: list[str] = []

                def reconcile(name: str, operation) -> None:
                    try:
                        summaries[name] = operation()
                    except Exception as exc:
                        logger.exception("%s reconciliation failed", name)
                        errors.append(f"{name}: {exc}")

                photo_thread = threading.Thread(
                    target=reconcile,
                    args=("photos", container.reconciler.reconcile_all_roots),
                    name="sfs-photo-reconcile",
                )
                doc_thread = threading.Thread(
                    target=reconcile,
                    args=("docs", container.doc_pipeline.reconcile_all_roots),
                    name="sfs-doc-reconcile",
                )
                photo_thread.start()
                doc_thread.start()
                photo_thread.join()
                doc_thread.join()
                if errors:
                    raise RuntimeError("; ".join(errors))
                self.signals.finished.emit(summaries)
            except Exception as exc:
                logger.exception("Background folder reconciliation failed")
                self.signals.failed.emit(str(exc))

    return _Worker()


def make_qt_preview_thread():
    """Create a persistent QThread that renders PDF pages (multi-page streaming) and high-res images off-thread."""
    import threading

    from PySide6.QtCore import QThread, Signal

    class _PreviewThread(QThread):
        preview_ready = Signal(int, int, bytes)  # (seq_id, page_num, png_bytes)
        preview_failed = Signal(int, str)

        def __init__(self) -> None:
            super().__init__()
            self._lock = threading.Lock()
            self._event = threading.Event()
            self._stop = False
            self._active_seq: int = 0
            self._pending: tuple[int, str, str, list[int], float] | None = None

        def request_preview(
            self,
            seq_id: int,
            kind: Literal["pdf", "image"],
            path: str,
            page_num: int = 1,
            scale: float = 1.6,
            *,
            page_nums: list[int] | None = None,
        ) -> None:
            pages = list(page_nums) if page_nums else [page_num]
            with self._lock:
                self._active_seq = seq_id
                self._pending = (seq_id, kind, path, pages, scale)
            self._event.set()

        def stop(self) -> None:
            self._stop = True
            self._event.set()
            self.wait()

        def run(self) -> None:
            import pypdfium2 as pdfium

            while not self._stop:
                self._event.wait()
                self._event.clear()
                while not self._stop:
                    with self._lock:
                        req = self._pending
                        self._pending = None
                    if req is None:
                        break
                    seq_id, kind, path, pages, scale = req
                    try:
                        p = Path(path)
                        if not p.is_file():
                            raise FileNotFoundError(f"File not found on disk: {path}")
                        if kind == "pdf":
                            doc = pdfium.PdfDocument(str(p))
                            try:
                                total = len(doc)
                                if total == 0:
                                    raise ValueError("PDF has 0 pages.")
                                for pg in pages:
                                    with self._lock:
                                        if self._stop or self._active_seq != seq_id:
                                            break
                                    idx = max(0, min(pg - 1, total - 1))
                                    page = doc[idx]
                                    try:
                                        bitmap = page.render(scale=scale)
                                        try:
                                            img = bitmap.to_pil()
                                        finally:
                                            bitmap.close()
                                    finally:
                                        page.close()
                                    buf = io.BytesIO()
                                    img.save(buf, format="PNG")
                                    self.preview_ready.emit(seq_id, pg, buf.getvalue())
                            finally:
                                doc.close()
                        else:
                            raw = render_image_preview_png(p, max_size=(1400, 1400))
                            if not raw:
                                raise ValueError("Preview renderer produced an empty image.")
                            self.preview_ready.emit(seq_id, 1, raw)
                    except Exception as exc:
                        logger.exception("Preview render failed for %s", path)
                        self.preview_failed.emit(seq_id, str(exc))

    return _PreviewThread()


def shutdown_indexing_workers(container: SfsContainer, *, timeout_ms: int = 3000) -> None:
    """Stop active indexing loops cleanly on app exit (preserving all indexed files) with a bounded timeout."""
    from PySide6.QtCore import QThreadPool

    # Use request_shutdown() — NEVER cancel_root(), which deletes indexed docs for removed folders!
    container.pipeline.request_shutdown()
    container.doc_pipeline.request_shutdown()

    pool = QThreadPool.globalInstance()
    pool.clear()
    pool.waitForDone(int(timeout_ms))
