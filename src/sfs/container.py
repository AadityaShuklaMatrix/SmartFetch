"""Dependency wiring container for CLI, FastAPI server, and tests."""

from __future__ import annotations

from sfs.config import Settings
from sfs.docs.embedder import OnnxBgeTextEmbedder, TextEmbedder
from sfs.docs.extractors import OcrBackend, WinRtOcrBackend
from sfs.docs.pipeline import DocIndexingPipeline
from sfs.docs.repository import DocRepository, DocRootRepository
from sfs.docs.search import DocSearchEngine
from sfs.ingestion.pipeline import IndexingPipeline
from sfs.models.base import VisionEmbedder
from sfs.models.vision_clip import MobileClipVisionEmbedder
from sfs.platform.base import PlatformAdapter
from sfs.platform.resources import apply_resource_profile
from sfs.platform.windows import get_platform_adapter
from sfs.search.engine import SearchEngine
from sfs.storage.db import Database
from sfs.storage.repositories import (
    FileRepository,
    SearchRepository,
    VirtualFolderRepository,
    WatchRootRepository,
)
from sfs.watcher.monitor import FileSystemMonitor
from sfs.watcher.reconciler import EventCallback, PathReconciler


class SfsContainer:
    """Holds initialized repositories, vision embedder, pipeline, watcher, and search engine."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        platform: PlatformAdapter | None = None,
        vision_embedder: VisionEmbedder | None = None,
        text_embedder: TextEmbedder | None = None,
        ocr_backend: OcrBackend | None = None,
        on_watcher_event: EventCallback | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.resource_profile = apply_resource_profile(self.settings)
        self.settings.ensure_dirs()
        self.platform = platform or get_platform_adapter()

        self.vision_embedder = vision_embedder or MobileClipVisionEmbedder(
            repo_id=self.settings.vision_repo_id,
            dim=self.settings.vision_dim,
            cache_dir=self.settings.model_cache_dir,
            use_directml=self.settings.use_directml,
            enable_cpu_mem_arena=self.settings.onnx_enable_cpu_mem_arena,
            intra_op_num_threads=self.settings.onnx_intra_op_threads,
        )
        self.text_embedder = text_embedder or OnnxBgeTextEmbedder(
            repo_id=self.settings.doc_repo_id,
            dim=self.settings.doc_dim,
            cache_dir=self.settings.model_cache_dir,
            enable_cpu_mem_arena=self.settings.onnx_enable_cpu_mem_arena,
            intra_op_num_threads=self.settings.onnx_intra_op_threads,
        )
        self.ocr_backend = ocr_backend or WinRtOcrBackend()

        self.db = Database(
            self.settings.db_path,
            vision_dim=self.vision_embedder.dim,
            vision_model_id=self.vision_embedder.model_id,
            doc_dim=self.text_embedder.dim,
        )
        saved_ocr = self.db.get_meta("doc_ocr_images_enabled")
        if saved_ocr is not None:
            self.settings.doc_ocr_images_enabled = saved_ocr == "1"
        saved_profile = self.db.get_meta("resource_profile")
        if saved_profile in ("auto", "light", "balanced", "performance"):
            self.settings.resource_profile = saved_profile
            self.resource_profile = apply_resource_profile(self.settings, force=True)
            self._apply_onnx_thread_budget()
        self.root_repo = WatchRootRepository(self.db)
        self.file_repo = FileRepository(self.db)
        self.search_repo = SearchRepository(self.db)
        self.vfolder_repo = VirtualFolderRepository(self.db)

        self.pipeline = IndexingPipeline(
            settings=self.settings,
            platform=self.platform,
            file_repo=self.file_repo,
            root_repo=self.root_repo,
            vision_embedder=self.vision_embedder,
        )
        self.reconciler = PathReconciler(
            settings=self.settings,
            platform=self.platform,
            file_repo=self.file_repo,
            root_repo=self.root_repo,
            pipeline=self.pipeline,
            on_event=on_watcher_event,
        )
        self.monitor = FileSystemMonitor(
            settings=self.settings,
            platform=self.platform,
            root_repo=self.root_repo,
            reconciler=self.reconciler,
        )
        self.search_engine = SearchEngine(
            platform=self.platform,
            file_repo=self.file_repo,
            search_repo=self.search_repo,
            vision_embedder=self.vision_embedder,
            candidate_pool=self.settings.binary_candidate_pool,
            min_similarity=self.settings.vision_min_similarity,
            relative_dropoff=self.settings.vision_relative_dropoff,
        )

        # Separate Documents & OCR subsystem
        self.doc_root_repo = DocRootRepository(self.db)
        self.doc_repo = DocRepository(self.db)
        self.doc_pipeline = DocIndexingPipeline(
            settings=self.settings,
            platform=self.platform,
            doc_root_repo=self.doc_root_repo,
            doc_repo=self.doc_repo,
            ocr_backend=self.ocr_backend,
            text_embedder=self.text_embedder,
        )
        self.doc_search_engine = DocSearchEngine(
            doc_repo=self.doc_repo,
            text_embedder=self.text_embedder,
            candidate_pool=self.settings.doc_binary_candidate_pool,
            min_semantic_similarity=self.settings.doc_min_semantic_similarity,
        )
        # Restore persisted user Pause decisions across app sessions
        if self.db.get_meta("photos_paused") == "1":
            self.pipeline.pause()
        if self.db.get_meta("docs_paused") == "1":
            self.doc_pipeline.pause()

    def _apply_onnx_thread_budget(self) -> None:
        threads = max(1, int(self.settings.onnx_intra_op_threads))
        if hasattr(self.vision_embedder, "_intra_op_num_threads"):
            self.vision_embedder._intra_op_num_threads = threads
        if hasattr(self.text_embedder, "intra_op_num_threads"):
            self.text_embedder.intra_op_num_threads = threads

    def start_background_services(self, reconcile_on_start: bool = True) -> None:
        self.pipeline.start_worker()
        if reconcile_on_start:
            self.reconciler.reconcile_all_roots()
        self.monitor.start()

    def close(self) -> None:
        self.monitor.stop()
        self.pipeline.stop_worker()
        self.db.close()
