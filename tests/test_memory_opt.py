"""Regression tests for Memory Optimization Phase 1 (lazy startup, idle unload, Windows working-set trim)."""

from __future__ import annotations

from pathlib import Path
import sys

from sfs.config import Settings
from sfs.container import SfsContainer
from sfs.desktop.workers import IdleModelManager
from sfs.docs.embedder import OnnxBgeTextEmbedder
from sfs.models.vision_clip import MobileClipVisionEmbedder
from sfs.platform.memory import get_process_rss_mb, release_unused_memory
from tests.conftest import CountingVisionEmbedder
from tests.test_docs_ocr import MockTextEmbedder


def test_release_unused_memory_and_rss_reporting() -> None:
    rss = get_process_rss_mb()
    trimmed = release_unused_memory()
    if sys.platform == "win32":
        assert rss > 0.0
        assert trimmed is True
    else:
        assert rss >= 0.0
        assert trimmed is False


def test_default_settings_use_lazy_startup_and_two_minute_idle_unload(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    assert settings.preload_models_on_startup is False
    assert settings.idle_unload_seconds == 120.0
    assert settings.onnx_enable_cpu_mem_arena is False


def test_idle_model_manager_skips_unload_while_indexing_is_active(
    tmp_path: Path, monkeypatch
) -> None:
    vision = CountingVisionEmbedder()
    text = MockTextEmbedder()
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    container = SfsContainer(settings=settings, vision_embedder=vision, text_embedder=text)

    trim_calls = {"count": 0}

    def _fake_release() -> bool:
        trim_calls["count"] += 1
        return True

    monkeypatch.setattr("sfs.desktop.workers.release_unused_memory", _fake_release)

    try:
        mgr = IdleModelManager(container, idle_seconds=120.0)
        t0 = mgr._last_activity

        # Simulate active document indexing: must NOT unload even past 120s
        container.doc_pipeline._indexing = True
        assert mgr.check_and_unload(now=t0 + 200.0) is False
        assert vision.unload_calls == 0
        assert text.unload_calls == 0
        assert trim_calls["count"] == 0

        # Indexing finishes; 60s later still warm because activity was refreshed
        container.doc_pipeline._indexing = False
        assert mgr.check_and_unload(now=t0 + 260.0) is False
        assert vision.unload_calls == 0

        # 121s after indexing finished: unloads both models and trims working set
        assert mgr.check_and_unload(now=t0 + 321.0) is True
        assert vision.unload_calls == 1
        assert text.unload_calls == 1
        assert trim_calls["count"] == 1
    finally:
        container.close()


def test_onnx_embedders_unload_triggers_memory_release(monkeypatch) -> None:
    vis_trims = {"count": 0}
    doc_trims = {"count": 0}

    monkeypatch.setattr(
        "sfs.models.vision_clip.release_unused_memory",
        lambda: vis_trims.__setitem__("count", vis_trims["count"] + 1) or True,
    )
    monkeypatch.setattr(
        "sfs.docs.embedder.release_unused_memory",
        lambda: doc_trims.__setitem__("count", doc_trims["count"] + 1) or True,
    )

    vis = MobileClipVisionEmbedder()
    vis._vis_session = object()
    vis._txt_session = object()
    vis.unload_image_encoder()
    assert vis._vis_session is None
    assert vis._txt_session is not None
    assert vis_trims["count"] == 1

    vis.unload_all()
    assert vis._txt_session is None
    assert vis_trims["count"] == 2

    doc = OnnxBgeTextEmbedder()
    doc._session = object()
    doc._tokenizer = object()
    doc.unload()
    assert doc._session is None
    assert doc._tokenizer is None
    assert doc_trims["count"] == 1


def test_empty_ocr_image_is_not_re_ocred_on_startup_reconcile(tmp_path: Path) -> None:
    """Empty-text images must be remembered so startup reconciliation never re-OCRs them."""
    from PIL import Image

    class _CountingEmptyOcr:
        def __init__(self) -> None:
            self.calls = 0

        @property
        def is_available(self) -> bool:
            return True

        def ocr_image(self, image: Image.Image) -> str:
            self.calls += 1
            return ""

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "notes.txt").write_text("Quarterly budget summary 2026\n", encoding="utf-8")
    blank = Image.new("RGB", (200, 200), color=(240, 240, 240))
    blank.save(docs_dir / "wallpaper.png", "PNG")

    ocr = _CountingEmptyOcr()
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    container = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=ocr,
    )
    try:
        container.settings.doc_ocr_images_enabled = True
        first = container.doc_pipeline.index_directory(docs_dir)
        assert first["indexed"] == 1
        assert first["empty"] == 1
        assert ocr.calls == 1
        # Visible doc count only counts searchable docs (char_count > 0)
        assert container.doc_repo.count_files() == 1

        # Re-opening app / startup reconcile must skip both files with ZERO re-OCR calls
        second = container.doc_pipeline.reconcile_all_roots()
        assert second["skipped"] == 2
        assert second["indexed"] == 0
        assert ocr.calls == 1
    finally:
        container.close()


def test_photo_reconcile_skips_unchanged_files_without_calling_index_file(
    tmp_path: Path, sample_images_dir: dict[str, Path], monkeypatch
) -> None:
    """Startup photo reconciliation should skip unchanged files via os.stat() without calling index_file."""
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    container = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
    )
    try:
        first = container.pipeline.index_directory(sample_images_dir["root"])
        assert first["indexed"] == 3

        index_file_calls = {"count": 0}
        orig_index_file = container.pipeline.index_file

        def _spy_index_file(*args, **kwargs):
            index_file_calls["count"] += 1
            return orig_index_file(*args, **kwargs)

        monkeypatch.setattr(container.pipeline, "index_file", _spy_index_file)
        rec = container.reconciler.reconcile_all_roots()
        assert rec["skipped"] == 3
        assert index_file_calls["count"] == 0
    finally:
        container.close()


def test_resource_profile_adapts_for_4gb_low_power_pc_and_respects_overrides(tmp_path: Path) -> None:
    """4 GB PCs get 'light' (1 ONNX thread); 16 GB Auto defaults to 'balanced' (~25% CPU) unless Performance is chosen."""
    from sfs.platform.resources import apply_resource_profile, choose_resource_profile, profile_by_name

    light = choose_resource_profile(total_ram_gb=4.0, cpu_cores=2)
    assert light.name == "light"
    assert light.ingest_batch_size == 8
    assert light.idle_unload_seconds == 30.0
    assert light.doc_max_chunks_per_file == 40
    assert light.onnx_intra_op_threads == 1
    assert light.indexing_batch_cooldown_ms == 50

    balanced = choose_resource_profile(total_ram_gb=8.0, cpu_cores=4)
    assert balanced.name == "balanced"
    assert balanced.ingest_batch_size == 16
    assert balanced.onnx_intra_op_threads == 1

    auto_16gb = choose_resource_profile(total_ram_gb=16.0, cpu_cores=16)
    assert auto_16gb.name == "balanced"
    assert auto_16gb.onnx_intra_op_threads == 2

    perf = profile_by_name("performance", total_ram_gb=16.0, cpu_cores=16)
    assert perf.name == "performance"
    assert perf.ingest_batch_size == 32
    assert perf.onnx_intra_op_threads == 4

    s_auto = Settings(data_dir=tmp_path / "d1", models_dir=tmp_path / "m1")
    apply_resource_profile(s_auto, profile=light)
    assert s_auto.ingest_batch_size == 8
    assert s_auto.idle_unload_seconds == 30.0
    assert s_auto.onnx_intra_op_threads == 1

    # Explicit user override is never clobbered
    s_override = Settings(data_dir=tmp_path / "d2", models_dir=tmp_path / "m2", ingest_batch_size=4)
    apply_resource_profile(s_override, profile=light)
    assert s_override.ingest_batch_size == 4
