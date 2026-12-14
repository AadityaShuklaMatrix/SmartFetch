"""Settings view for Appearance (Theme), Indexing Resource Profile, and Image OCR."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from sfs.container import SfsContainer
from sfs.platform.resources import apply_resource_profile

_THEME_OPTIONS: list[tuple[str, str]] = [
    ("system", "System Default (Matches Windows)"),
    ("light", "Light Mode"),
    ("dark", "Dark Mode"),
]

_PROFILE_OPTIONS: list[tuple[str, str]] = [
    ("auto", "Auto (Recommended — adapts to your PC)"),
    ("light", "Light (Best for 4 GB RAM / low-power CPUs)"),
    ("balanced", "Balanced (Best for 8 GB RAM)"),
    ("performance", "Performance (Best for 16 GB+ RAM)"),
]


class SettingsView(QWidget):
    """User-friendly settings page for Theme, Resource Management, and OCR."""

    theme_changed = Signal(str)
    ocr_toggled = Signal(bool)
    guide_requested = Signal()

    def __init__(self, container: SfsContainer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.container = container

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(28, 24, 28, 28)
        lay.setSpacing(16)

        title = QLabel("Settings")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Customize appearance, indexing resource usage, and OCR options.")
        subtitle.setObjectName("MutedNote")
        lay.addWidget(title)
        lay.addWidget(subtitle)

        # --- Card 1: Appearance (Theme) ---
        theme_card = self._make_card(
            "Appearance",
            "Choose whether Smart Fetch follows your Windows theme or stays in Light/Dark mode.",
        )
        t_row = QHBoxLayout()
        t_row.addWidget(QLabel("Theme:"))
        self._theme_combo = QComboBox()
        for key, label in _THEME_OPTIONS:
            self._theme_combo.addItem(label, key)
        self._theme_combo.setMinimumWidth(280)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_selected)
        t_row.addWidget(self._theme_combo)
        t_row.addStretch(1)
        theme_card.layout().addLayout(t_row)
        lay.addWidget(theme_card)

        # --- Card 2: Indexing Resource Management ---
        res_card = self._make_card(
            "Indexing Resource Management",
            "Control how much RAM and CPU Smart Fetch uses while indexing so your PC stays smooth.",
        )
        prof = self.container.resource_profile
        self._hw_label = QLabel(
            f"Detected hardware: {prof.total_ram_gb:.1f} GB RAM • {prof.cpu_cores} CPU threads"
        )
        self._hw_label.setObjectName("MutedNote")
        res_card.layout().addWidget(self._hw_label)

        p_row = QHBoxLayout()
        p_row.addWidget(QLabel("Resource Profile:"))
        self._profile_combo = QComboBox()
        for key, label in _PROFILE_OPTIONS:
            self._profile_combo.addItem(label, key)
        self._profile_combo.setMinimumWidth(320)
        self._profile_combo.currentIndexChanged.connect(self._on_profile_selected)
        p_row.addWidget(self._profile_combo)
        p_row.addStretch(1)
        res_card.layout().addLayout(p_row)

        self._profile_summary = QLabel("")
        self._profile_summary.setObjectName("MutedNote")
        self._profile_summary.setWordWrap(True)
        res_card.layout().addWidget(self._profile_summary)
        lay.addWidget(res_card)

        # --- Card 3: Documents & OCR ---
        ocr_card = self._make_card(
            "Documents & Image OCR",
            "Scanning text inside PNG/JPG images is optional. Turning it on can take a long time on large "
            "photo folders, but it runs in the background and won't interfere with your work.",
        )
        self._chk_ocr = QCheckBox("Scan text in images (OCR)")
        self._chk_ocr.toggled.connect(self._on_ocr_toggled)
        ocr_card.layout().addWidget(self._chk_ocr)
        lay.addWidget(ocr_card)

        # --- Card 4: Help & Tutorial ---
        help_card = self._make_card(
            "Quick-Start Tutorial",
            "Review how to add folders, use Filename vs. Content search, and filter results.",
        )
        btn_row = QHBoxLayout()
        self._btn_guide = QPushButton("Open Quick-Start Guide")
        self._btn_guide.clicked.connect(self.guide_requested.emit)
        btn_row.addWidget(self._btn_guide)
        btn_row.addStretch(1)
        help_card.layout().addLayout(btn_row)
        lay.addWidget(help_card)

        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        self.sync_from_state()

    @staticmethod
    def _make_card(heading: str, description: str) -> QFrame:
        card = QFrame()
        card.setProperty("class", "panelCard")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(18, 16, 18, 16)
        c_lay.setSpacing(10)
        lbl_h = QLabel(heading)
        lbl_h.setObjectName("SectionHeading")
        lbl_d = QLabel(description)
        lbl_d.setObjectName("MutedNote")
        lbl_d.setWordWrap(True)
        c_lay.addWidget(lbl_h)
        c_lay.addWidget(lbl_d)
        return card

    def sync_from_state(self) -> None:
        """Refresh controls from current settings and SQLite metadata without re-emitting signals."""
        saved_theme = self.container.db.get_meta("ui_theme") or "system"
        self._theme_combo.blockSignals(True)
        idx_t = self._theme_combo.findData(saved_theme)
        self._theme_combo.setCurrentIndex(idx_t if idx_t >= 0 else 0)
        self._theme_combo.blockSignals(False)

        saved_prof = self.container.db.get_meta("resource_profile") or self.container.settings.resource_profile
        self._profile_combo.blockSignals(True)
        idx_p = self._profile_combo.findData(saved_prof)
        self._profile_combo.setCurrentIndex(idx_p if idx_p >= 0 else 0)
        self._profile_combo.blockSignals(False)
        self._refresh_profile_summary()

        self._chk_ocr.blockSignals(True)
        self._chk_ocr.setChecked(bool(self.container.settings.doc_ocr_images_enabled))
        self._chk_ocr.blockSignals(False)

    def _refresh_profile_summary(self) -> None:
        s = self.container.settings
        p = self.container.resource_profile
        self._profile_summary.setText(
            f"Active profile: {p.name.title()} — {s.onnx_intra_op_threads} ONNX thread(s)/engine, "
            f"photo batch {s.ingest_batch_size}, max {s.doc_max_pages_per_pdf} PDF pages / "
            f"{s.doc_max_chunks_per_file} chunks, {s.indexing_batch_cooldown_ms}ms cooldown, "
            f"auto-unload after {int(s.idle_unload_seconds)}s idle."
        )

    def _on_theme_selected(self, _index: int) -> None:
        mode = str(self._theme_combo.currentData() or "system")
        self.theme_changed.emit(mode)

    def _on_profile_selected(self, _index: int) -> None:
        pref = str(self._profile_combo.currentData() or "auto")
        self.container.settings.resource_profile = pref
        self.container.db.set_meta("resource_profile", pref)
        self.container.resource_profile = apply_resource_profile(self.container.settings, force=True)
        self.container._apply_onnx_thread_budget()
        # Only unload ONNX sessions when idle; never acquire worker locks or unload mid-indexing
        p_status = self.container.pipeline.get_status()
        d_status = self.container.doc_pipeline.get_status()
        indexing_active = bool(
            d_status.indexing
            or p_status.current_file
            or p_status.queued > 0
            or getattr(self.container.reconciler, "is_reconciling", False)
        )
        if not indexing_active:
            for fn_name in ("unload_all", "unload_image_encoder", "unload"):
                fn = getattr(self.container.vision_embedder, fn_name, None)
                if callable(fn):
                    fn()
                    break
            self.container.text_embedder.unload()
        self._refresh_profile_summary()

    def _on_ocr_toggled(self, checked: bool) -> None:
        self.container.settings.doc_ocr_images_enabled = bool(checked)
        self.container.db.set_meta("doc_ocr_images_enabled", "1" if checked else "0")
        self.ocr_toggled.emit(bool(checked))
