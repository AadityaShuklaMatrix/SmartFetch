"""Regression tests for search relevance, stop-word filtering, image exclusion, and file-type tabs."""

from __future__ import annotations

import zipfile
from pathlib import Path

from sfs.config import Settings
from sfs.container import SfsContainer
from sfs.core.types import SearchQuery
from sfs.desktop.views.find_view import FindView
from sfs.desktop.workers import run_desktop_search
from sfs.docs.repository import _sanitize_fts_query, extract_query_terms
from tests.conftest import CountingVisionEmbedder
from tests.test_docs_ocr import MockTextEmbedder


class _StubOcr:
    is_available = True

    def __init__(self, text: str) -> None:
        self._text = text

    def ocr_image(self, _image) -> str:
        return self._text


def _make_minimal_pptx(path: Path, slides: list[str]) -> None:
    """Create a valid minimal .pptx archive with slide XML text."""
    with zipfile.ZipFile(str(path), "w") as zf:
        for idx, text in enumerate(slides, start=1):
            xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r>"
                f"<a:t>{text}</a:t>"
                "</a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml)


def test_stop_words_are_stripped_from_fts_queries() -> None:
    terms = extract_query_terms("A formal picture of me in blue suit")
    assert terms == ["formal", "blue", "suit"]
    fts = _sanitize_fts_query("A formal picture of me in blue suit")
    assert '"of"' not in fts
    assert '"in"' not in fts
    assert '"me"' not in fts
    assert '"picture"' not in fts
    assert '"formal"*' in fts and '"blue"*' in fts and '"suit"*' in fts


def test_documents_and_all_strictly_exclude_ocr_images_and_support_pptx_tabs(tmp_path: Path) -> None:
    from PIL import Image

    settings = Settings(
        data_dir=tmp_path / "data",
        models_dir=tmp_path / "models",
        excluded_dir_names=set(),
    )
    ocr = _StubOcr("SmartVault my resume projects screenshot")
    c = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=ocr,
    )
    try:
        docs_dir = tmp_path / "library"
        docs_dir.mkdir()

        # Real resume document, unrelated math note, PowerPoint deck, and a PNG screenshot
        (docs_dir / "Aaditya_Resume.txt").write_text(
            "Software Engineering Resume: social media analytics and distributed systems projects.",
            encoding="utf-8",
        )
        (docs_dir / "math_exam.txt").write_text(
            "If the positions of the first and last letters in each of the given words are interchanged.",
            encoding="utf-8",
        )
        _make_minimal_pptx(
            docs_dir / "Q4_Roadmap.pptx",
            ["Q4 Product Roadmap and Architecture Milestones", "Launch Timeline"],
        )
        Image.new("RGB", (200, 120), (40, 80, 160)).save(docs_dir / "screenshot_ui.png", "PNG")

        c.settings.doc_ocr_images_enabled = True
        c.doc_pipeline.index_directory(docs_dir, recursive=True)

        # 1. All & Documents modes must NEVER return image_ocr PNG screenshots
        all_bundle = run_desktop_search(
            c, "A document with my social media and resume projects", mode="all", limit=10
        )
        assert all(r.doc_type != "image_ocr" for r in all_bundle.doc_results)
        assert len(all_bundle.doc_results) >= 1
        assert all_bundle.doc_results[0].filename == "Aaditya_Resume.txt"

        docs_bundle = run_desktop_search(
            c, "A document with my social media and resume projects", mode="documents", limit=10
        )
        assert all(r.doc_type != "image_ocr" for r in docs_bundle.doc_results)
        assert docs_bundle.doc_results[0].filename == "Aaditya_Resume.txt"

        # 2. OCR tab still returns the OCR'd screenshot when explicitly selected
        ocr_bundle = run_desktop_search(c, "resume projects", mode="ocr", limit=10)
        assert [r.filename for r in ocr_bundle.doc_results] == ["screenshot_ui.png"]

        # 3. Stop-word query must NOT match unrelated math_exam.txt
        suit_bundle = run_desktop_search(c, "A formal picture of me in blue suit", mode="documents", limit=10)
        assert "math_exam.txt" not in [r.filename for r in suit_bundle.doc_results]

        # 4. PowerPoint tab extracts and filters .pptx cleanly
        ppt_bundle = run_desktop_search(c, "Roadmap Architecture", mode="pptx", limit=10)
        assert [r.filename for r in ppt_bundle.doc_results] == ["Q4_Roadmap.pptx"]
        assert ppt_bundle.doc_results[0].doc_type == "pptx"

        # 5. Text tab filters to text files only (no pptx, no ocr)
        txt_bundle = run_desktop_search(c, "Roadmap Resume", mode="text", limit=10)
        assert all(r.doc_type == "text" for r in txt_bundle.doc_results)
    finally:
        c.close()


def test_visual_search_drops_irrelevant_low_similarity_images(
    test_container, sample_images_dir
) -> None:
    test_container.pipeline.index_directory(sample_images_dir["root"], recursive=True)
    # CountingVisionEmbedder gives sim=1.0 to sunset and sim=0.0 to suit & forest
    results = test_container.search_engine.search(SearchQuery(query="sunset beach", limit=10))
    assert len(results) == 1
    assert results[0].filename == "DSC_001.png"


def test_find_view_exposes_all_extension_filter_tabs(test_container) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert app is not None
    fv = FindView(test_container)
    try:
        expected_modes = {"all", "documents", "images", "pdf", "docx", "pptx", "text", "ocr"}
        assert set(fv._mode_buttons.keys()) == expected_modes
        for btn in fv._mode_buttons.values():
            assert btn.isCheckable()
            assert btn.toolTip()
    finally:
        fv.shutdown()
        fv.close()
