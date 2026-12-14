"""Tests for the separate Documents & OCR subsystem (extractors, chunker, WinRT OCR, hybrid RRF, isolation, API)."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import docx
import numpy as np
import pytest
from PIL import Image

from sfs.config import Settings
from sfs.container import SfsContainer
from sfs.docs.chunker import chunk_document, clean_text
from sfs.docs.extractors import WinRtOcrBackend
from sfs.docs.types import ExtractedDocument, ExtractedPage
from tests.conftest import CountingVisionEmbedder, NoOpOcrBackend


class MockTextEmbedder:
    """Fast deterministic 16-d text embedder for unit tests."""

    dim = 16

    def __init__(self) -> None:
        self.embed_doc_calls = 0
        self.unload_calls = 0
        self._ready = True

    @property
    def is_ready(self) -> bool:
        return self._ready

    def _vec(self, text: str) -> np.ndarray:
        t = text.lower()
        v = np.zeros(self.dim, dtype=np.float32)
        if any(k in t for k in ("electricity", "power", "utility", "bill", "kwh", "invoice")):
            v[0] = 1.0
        if any(k in t for k in ("physics", "marksheet", "semester", "cgpa", "grade", "exam")):
            v[1] = 1.0
        if any(k in t for k in ("flight", "boarding", "mumbai", "airline", "ticket")):
            v[2] = 1.0
        if float(np.linalg.norm(v)) < 1e-6:
            v[3] = 1.0
        return v / np.linalg.norm(v)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        self.embed_doc_calls += 1
        return np.vstack([self._vec(t) for t in texts]).astype(np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        return self._vec(query)

    def unload(self) -> None:
        self.unload_calls += 1


def _make_doc_container(tmp_path: Path) -> SfsContainer:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    return SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=NoOpOcrBackend(),
    )


def test_chunker_cleans_hyphens_and_adds_context_header() -> None:
    raw = "Monthly elec-\ntricity bill for May.\n\n\nTotal payable: INR 2450."
    assert "electricity" in clean_text(raw)

    doc = ExtractedDocument(
        doc_type="pdf",
        pages=[ExtractedPage(page_num=2, text=" ".join([f"word{i}" for i in range(400)]))],
    )
    chunks = chunk_document(doc, filename="Statement.pdf", max_words=200, overlap_words=40)
    assert len(chunks) >= 2
    assert chunks[0].page_num == 2
    assert chunks[0].embed_text.startswith("[Document: Statement.pdf | Page 2]\n")


def test_hybrid_search_exact_id_semantic_meaning_and_photo_isolation(
    tmp_path: Path, sample_images_dir: dict[str, Path]
) -> None:
    container = _make_doc_container(tmp_path)
    try:
        docs_dir = tmp_path / "my_docs"
        docs_dir.mkdir()

        # 1. Plain text invoice with exact alphanumeric ID
        (docs_dir / "bill_may.txt").write_text(
            "Electricity Utility Statement\nInvoice Code: INV-88412\nTotal: 2450 INR\n",
            encoding="utf-8",
        )

        # 2. Word (.docx) college marksheet
        d = docx.Document()
        d.add_paragraph("Semester 4 Physics Marksheet")
        d.add_paragraph("Roll Number: CS2026-091 — Final CGPA 9.4")
        d.save(str(docs_dir / "sem4_marksheet.docx"))

        # 3. Flight ticket note
        (docs_dir / "trip.md").write_text(
            "# Boarding Pass\nIndiGo flight 6E-204 departing for Mumbai at 08:30.\n",
            encoding="utf-8",
        )

        summary = container.doc_pipeline.index_directory(docs_dir)
        assert summary["indexed"] == 3
        assert container.doc_repo.count_files() == 3

        # Isolation check: photo search index MUST still be completely empty!
        assert container.pipeline.get_status().total_indexed_files == 0

        # Exact ID lookup via FTS5 + exact-code boost
        hits_id = container.doc_search_engine.search("INV-88412", limit=5)
        assert len(hits_id) >= 1
        assert hits_id[0].filename == "bill_may.txt"
        assert "INV-88412" in hits_id[0].snippet

        # Semantic meaning lookup (query uses different words: "airline ticket" -> "Boarding Pass")
        hits_sem = container.doc_search_engine.search("airline ticket", limit=5)
        assert len(hits_sem) >= 1
        assert hits_sem[0].filename == "trip.md"

        # Now index photos separately and confirm doc count stays untouched at 3
        container.pipeline.index_directory(sample_images_dir["root"])
        assert container.pipeline.get_status().total_indexed_files == 3
        assert container.doc_repo.count_files() == 3
    finally:
        container.close()


def test_doc_reconcile_move_rename_delete_and_root_gc(tmp_path: Path) -> None:
    """Moving/renaming a doc updates path with ZERO re-embedding; deleting prunes chunks/FTS/vectors."""
    container = _make_doc_container(tmp_path)
    embedder: MockTextEmbedder = container.text_embedder  # type: ignore[assignment]
    try:
        docs_dir = tmp_path / "sync_docs"
        docs_dir.mkdir()
        sub_dir = docs_dir / "Archive"
        sub_dir.mkdir()

        f1 = docs_dir / "may_bill.txt"
        f1.write_text("Electricity Utility Invoice INV-99100\nAmount: 1850 INR\n", encoding="utf-8")
        f2 = docs_dir / "temp_note.txt"
        f2.write_text("Temporary grocery list: milk, bread, coffee.\n", encoding="utf-8")

        summary = container.doc_pipeline.index_directory(docs_dir)
        assert summary["indexed"] == 2
        initial_embed_calls = embedder.embed_doc_calls
        assert container.doc_repo.count_chunks() == 2

        # Move + rename f1 into Archive/, and delete f2 on disk
        moved_f1 = sub_dir / "electricity_may_archived.txt"
        f1.rename(moved_f1)
        f2.unlink()

        rec = container.doc_pipeline.reconcile_all_roots()
        assert rec["moved"] == 1
        assert rec["deleted"] == 1
        assert rec["indexed"] == 0
        # Zero re-embedding happened for the moved/renamed document!
        assert embedder.embed_doc_calls == initial_embed_calls

        # Search still finds the moved file at its NEW path, and deleted file is completely gone
        hits = container.doc_search_engine.search("INV-99100")
        assert len(hits) == 1
        assert hits[0].filename == "electricity_may_archived.txt"
        assert container.doc_repo.count_files() == 1
        assert container.doc_repo.count_chunks() == 1

        # Removing the root garbage-collects all remaining files and chunks
        roots = container.doc_root_repo.list_roots()
        assert len(roots) == 1
        assert container.doc_pipeline.remove_root(roots[0].id) is True
        assert container.doc_repo.count_files() == 0
        assert container.doc_repo.count_chunks() == 0
    finally:
        container.close()


def test_corrupt_pdf_docx_headers_filters_and_filename_boost(tmp_path: Path) -> None:
    """Corrupt PDFs don't crash indexing; DOCX headers, doc_type filters, and filename boost all work."""
    container = _make_doc_container(tmp_path)
    try:
        docs_dir = tmp_path / "edge_docs"
        docs_dir.mkdir()

        # 1. Corrupt PDF (invalid bytes) — should fail gracefully without blocking other files
        (docs_dir / "broken.pdf").write_bytes(b"NOT_A_REAL_PDF_FILE_12345")

        # 2. DOCX with key code stored inside the document HEADER
        d = docx.Document()
        d.sections[0].header.paragraphs[0].text = "CONFIDENTIAL HEADER CODE: HDR-7721"
        d.add_paragraph("Semester 4 Physics laboratory report.")
        d.save(str(docs_dir / "physics_report.docx"))

        # 3. Plain text file whose filename carries a strong hint ("aadhaar_details.txt")
        (docs_dir / "aadhaar_details.txt").write_text(
            "Government identity card record number 1234-5678-9012.\n", encoding="utf-8"
        )

        summary = container.doc_pipeline.index_directory(docs_dir)
        assert summary["failed"] == 1
        assert summary["indexed"] == 2

        # Header code inside DOCX ranks #1 with hybrid match
        hdr_hits = container.doc_search_engine.search("HDR-7721")
        assert len(hdr_hits) >= 1
        assert hdr_hits[0].filename == "physics_report.docx"
        assert hdr_hits[0].match_kind == "hybrid"

        # Filename match finds aadhaar_details.txt even though "aadhaar" isn't in the body text
        fn_hits = container.doc_search_engine.search("aadhaar")
        assert len(fn_hits) >= 1
        assert fn_hits[0].filename == "aadhaar_details.txt"

        # doc_type filter restricts results cleanly
        docx_only = container.doc_search_engine.search("physics", doc_type="docx")
        assert all(h.doc_type == "docx" for h in docx_only) and len(docx_only) == 1
        pdf_only = container.doc_search_engine.search("physics", doc_type="pdf")
        assert pdf_only == []
    finally:
        container.close()


def test_multi_word_query_drops_single_word_fts_noise(tmp_path: Path) -> None:
    """Regression: 3+ word queries must not return unrelated docs matching only 1 prefix word."""
    container = _make_doc_container(tmp_path)
    try:
        docs_dir = tmp_path / "noise_docs"
        docs_dir.mkdir()

        # Unrelated textbook (orthogonal semantic vector) that only matches "smart*" via "smartphones"
        (docs_dir / "networking_textbook.txt").write_text(
            "Utility power grid ISPs provide mobile access to our smartphones and routers.\n",
            encoding="utf-8",
        )
        # Real matching document that mentions multiple query terms
        (docs_dir / "smart_fetch_brochure.txt").write_text(
            "Smart Fetch lets you search local files at the speed of thought.\n",
            encoding="utf-8",
        )

        summary = container.doc_pipeline.index_directory(docs_dir)
        assert summary["indexed"] == 2

        hits = container.doc_search_engine.search(
            "smart fetch search at the speed of thought"
        )
        names = [h.filename for h in hits]
        assert "smart_fetch_brochure.txt" in names
        assert "networking_textbook.txt" not in names
    finally:
        container.close()


def test_winrt_ocr_timeout_returns_empty_instead_of_hanging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: a stalled WinRT OCR call must time out cleanly instead of hanging forever."""
    import asyncio
    import time

    ocr = WinRtOcrBackend(timeout_seconds=0.15)
    ocr._checked = True
    ocr._available = True

    async def _stalled_recognize(_png_bytes: bytes) -> str:
        await asyncio.sleep(5.0)
        return "never"

    monkeypatch.setattr(ocr, "_recognize_png_bytes_async", _stalled_recognize)

    t0 = time.monotonic()
    result = ocr.ocr_image(Image.new("RGB", (200, 100), color=(255, 255, 255)))
    elapsed = time.monotonic() - t0

    assert result == ""
    assert elapsed < 2.0, f"Expected quick timeout, took {elapsed:.2f}s"


def test_doc_pipeline_surfaces_embedder_load_failure_instead_of_swallowing(tmp_path: Path) -> None:
    """Regression: embedder download/load failures must abort and surface immediately, not loop silently."""
    from sfs.docs.pipeline import ModelLoadError

    class _FailingTextEmbedder:
        dim = 16
        is_ready = False
        calls = 0

        def embed_documents(self, texts):
            self.calls += 1
            raise RuntimeError("simulated model download failure")

        def embed_query(self, query):
            raise RuntimeError("simulated model download failure")

        def unload(self) -> None:
            pass

    failing = _FailingTextEmbedder()
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    container = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=failing,  # type: ignore[arg-type]
        ocr_backend=NoOpOcrBackend(),
    )
    try:
        docs_dir = tmp_path / "docs"
        docs_dir.mkdir()
        for i in range(5):
            (docs_dir / f"doc_{i}.txt").write_text(f"Sample document number {i} with text.\n", encoding="utf-8")

        with pytest.raises(ModelLoadError, match="simulated model download failure"):
            container.doc_pipeline.index_directory(docs_dir)

        # Aborted on the very first file instead of silently looping through all 5
        assert failing.calls == 1
    finally:
        container.close()


def test_image_ocr_is_optional_and_off_by_default(tmp_path: Path) -> None:
    """PNG/JPG files are skipped by DocIndexingPipeline by default and indexed when doc_ocr_images_enabled=True."""
    from PIL import Image

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "note.txt").write_text("Quarterly budget summary.\n", encoding="utf-8")
    Image.new("RGB", (120, 80), color=(240, 240, 240)).save(docs_dir / "receipt.png")

    class _FakeOcr:
        is_available = True

        def ocr_image(self, img) -> str:
            return "Receipt total 420 rupees"

    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    assert settings.doc_ocr_images_enabled is False
    container = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=_FakeOcr(),  # type: ignore[arg-type]
    )
    try:
        summary_off = container.doc_pipeline.index_directory(docs_dir)
        assert summary_off["total"] == 1
        assert summary_off["indexed"] == 1

        container.settings.doc_ocr_images_enabled = True
        summary_on = container.doc_pipeline.index_directory(docs_dir)
        assert summary_on["total"] == 2
        assert summary_on["indexed"] == 1
        hits = container.doc_search_engine.search("420 rupees")
        assert any(h.filename == "receipt.png" for h in hits)
    finally:
        container.close()


def test_doc_reconcile_tracks_full_path_and_surfaces_model_load_error(tmp_path: Path) -> None:
    """Regression: reconcile_root must store full path in _current_file and propagate ModelLoadError."""
    from sfs.docs.pipeline import ModelLoadError

    seen_current_files: list[str | None] = []

    class _SpyTextEmbedder(MockTextEmbedder):
        def __init__(self, pipeline_ref) -> None:
            super().__init__()
            self._pipeline_ref = pipeline_ref
            self.fail_next = False

        def embed_documents(self, texts):
            seen_current_files.append(self._pipeline_ref()._current_file)
            if self.fail_next:
                raise RuntimeError("reconcile model failure")
            return super().embed_documents(texts)

    holder: list = []
    spy = _SpyTextEmbedder(lambda: holder[0])
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    container = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=spy,
        ocr_backend=NoOpOcrBackend(),
    )
    holder.append(container.doc_pipeline)
    try:
        docs_dir = tmp_path / "docs"
        docs_dir.mkdir()
        f1 = docs_dir / "alpha.txt"
        f1.write_text("Alpha document text.\n", encoding="utf-8")
        root = container.doc_root_repo.add_root(str(docs_dir), recursive=True)

        container.doc_pipeline.reconcile_root(root.id, docs_dir, recursive=True)
        assert seen_current_files and seen_current_files[0] == str(f1)
        assert container.doc_pipeline.get_status().indexing is False

        f2 = docs_dir / "beta.txt"
        f2.write_text("Beta document text.\n", encoding="utf-8")
        spy.fail_next = True
        with pytest.raises(ModelLoadError, match="reconcile model failure"):
            container.doc_pipeline.reconcile_root(root.id, docs_dir, recursive=True)
        assert container.doc_pipeline.get_status().indexing is False
    finally:
        container.close()


def test_shutdown_indexing_workers_preserves_already_indexed_docs(tmp_path: Path) -> None:
    """Regression (P0): closing the app while paused/indexing must NEVER delete already-indexed docs."""
    from sfs.desktop.workers import shutdown_indexing_workers

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "keep_me.txt").write_text("Important indexed document.\n", encoding="utf-8")

    container = _make_doc_container(tmp_path)
    try:
        container.doc_pipeline.index_directory(docs_dir)
        assert container.doc_repo.count_files() == 1

        # Pause and simulate app shutdown
        container.doc_pipeline.pause()
        shutdown_indexing_workers(container)

        # Already-indexed document must still be intact in SQLite
        assert container.doc_repo.count_files() == 1
        assert container.doc_pipeline.is_root_cancelled(1) is False
    finally:
        container.close()


def test_doc_priority_queue_indexes_recent_pdfs_before_deep_sdk_and_json_files(tmp_path: Path) -> None:
    """Smart 4-tier queue indexes shallow PDFs/notes first, pushes java.*/json to the end, and skips site-packages."""
    root = tmp_path / "downloads"
    root.mkdir()
    # Tier 0: shallow PDF (larger than the tiny .md/.json files)
    pdf_path = root / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n" + b"0" * 4096)
    # Tier 1: shallow personal note
    note_path = root / "notes.txt"
    note_path.write_text("Meeting notes", encoding="utf-8")
    # Tier 3: json config & tiny SDK legal markdown inside java.base
    json_path = root / "meta.json"
    json_path.write_text('{"a": 1}', encoding="utf-8")
    sdk_dir = root / "jdk" / "legal" / "java.base"
    sdk_dir.mkdir(parents=True)
    sdk_md = sdk_dir / "siphash.md"
    sdk_md.write_text("License", encoding="utf-8")
    # Excluded package dir: site-packages
    pkg_dir = root / "site-packages" / "somepkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "README.md").write_text("Package readme", encoding="utf-8")

    container = _make_doc_container(tmp_path)
    try:
        ordered = container.doc_pipeline._discover_files(root, recursive=True)
        names = [p.name for p in ordered]
        assert "README.md" not in names  # site-packages excluded
        assert names[0] == "resume.pdf"  # Tier 0 first
        assert names[1] == "notes.txt"   # Tier 1 second
        assert set(names[2:]) == {"meta.json", "siphash.md"}  # Tier 3 at the very end
    finally:
        container.close()


def test_doc_reconcile_oserror_does_not_delete_moved_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: OSError during doc identity lookup must defer pruning so moved docs aren't wiped."""
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    orig = docs_dir / "a.txt"
    orig.write_text("Important moved contract document.\n", encoding="utf-8")

    container = _make_doc_container(tmp_path)
    try:
        container.doc_pipeline.index_directory(docs_dir)
        assert container.doc_repo.count_files() == 1
        root = container.doc_root_repo.list_roots()[0]

        moved = docs_dir / "b.txt"
        orig.rename(moved)

        orig_get_id = container.platform.get_file_identity

        def _raise_oserror(_path):
            raise OSError("simulated path error")

        monkeypatch.setattr(container.platform, "get_file_identity", _raise_oserror)
        container.doc_pipeline.reconcile_root(root.id, docs_dir, recursive=True)
        assert container.doc_repo.count_files() == 1

        # Clean retry matches the moved document without losing chunks
        monkeypatch.setattr(container.platform, "get_file_identity", orig_get_id)
        summary = container.doc_pipeline.reconcile_root(root.id, docs_dir, recursive=True)
        assert summary["moved"] == 1
        assert container.doc_repo.count_files() == 1
    finally:
        container.close()
