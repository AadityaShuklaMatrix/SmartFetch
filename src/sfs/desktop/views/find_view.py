"""Find / Documents & OCR / Images search view with List & Grid modes and mandatory native Drag-OUT."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QKeyEvent, QKeySequence, QMouseEvent, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from sfs.container import SfsContainer
from sfs.core.types import SearchResult
from sfs.desktop.design import COLORS, DARK_COLORS, EmptyState, fluent_icon, shell_extension_icon
from sfs.desktop.drag_drop import start_file_drag
from sfs.desktop.preview_pane import PreviewPane
from sfs.desktop.preview_popup import (
    copy_file_to_clipboard,
    open_file_default,
    reveal_in_explorer,
)
from sfs.desktop.workers import (
    IdleModelManager,
    SearchBundle,
    SearchIntent,
    SearchMode,
    make_qt_search_thread,
    make_qt_thumb_thread,
)
from sfs.docs.types import DocSearchResult

logger = logging.getLogger(__name__)

ViewLayoutMode = Literal["list", "grid"]

_MODE_TABS: list[tuple[SearchMode, str, str]] = [
    ("all", "All", "Show Documents and Visual Images side by side"),
    ("documents", "Documents", "Show real documents only (PDF, Word, PowerPoint, Text)"),
    ("images", "Images", "Show visual photo matches only"),
    ("pdf", "PDF", "Filter to PDF files (.pdf)"),
    ("docx", "Word", "Filter to Word documents (.docx)"),
    ("pptx", "PPT", "Filter to PowerPoint presentations (.pptx)"),
    ("text", "Text", "Filter to plain text, notes, CSV, and JSON files"),
    ("ocr", "OCR", "Filter to text extracted from screenshots and scanned images"),
]


def _format_mtime(mtime_ns: int) -> str:
    if not mtime_ns:
        return ""
    try:
        dt = datetime.fromtimestamp(mtime_ns / 1_000_000_000)
        return dt.strftime("%d %b %Y")
    except Exception:
        return ""


def _short_parent(path_str: str) -> str:
    p = Path(path_str)
    parts = p.parent.parts
    if len(parts) <= 2:
        return str(p.parent)
    return " › ".join(parts[-2:])


def _doc_badge(doc_type: str, filename: str) -> tuple[str, str]:
    ext = Path(filename).suffix.lower()
    if doc_type == "pdf" or ext == ".pdf":
        return ("PDF", "pdf")
    if doc_type == "docx" or ext == ".docx":
        return ("DOCX", "docx")
    if doc_type == "pptx" or ext == ".pptx":
        return ("PPT", "pptx")
    if doc_type == "image_ocr":
        return ("OCR", "ocr")
    return (ext.lstrip(".").upper() or "TXT", "text")


def _elide_middle(text: str, max_chars: int = 48) -> str:
    if len(text) <= max_chars:
        return text
    keep = max(8, (max_chars - 3) // 2)
    return f"{text[:keep]}...{text[-keep:]}"


class _DraggableFileFrame(QFrame):
    """Base QFrame supporting native Windows Drag-OUT, keyboard focus/activation, single-click select, and double-click open."""

    selected = Signal(str, object)
    navigate_requested = Signal(object, int)

    def __init__(self, file_path: str, payload: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.file_path = file_path
        self.payload = payload
        self._drag_start_pos: QPoint | None = None
        self.setProperty("selected", False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(Path(file_path).name)
        self.setAccessibleDescription("Press Enter or Space to open preview, or drag out to another app")
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setToolTip(f"{file_path}\nPress Enter/Space to preview • Drag out to another app • Double-click to open")

    def set_selected(self, value: bool) -> None:
        if self.property("selected") != value:
            self.setProperty("selected", value)
            self.style().unpolish(self)
            self.style().polish(self)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.selected.emit(self.file_path, self.payload)
            event.accept()
            return
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Right):
            self.navigate_requested.emit(self, 1)
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Left):
            self.navigate_requested.emit(self, -1)
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._drag_start_pos = event.position().toPoint()
            self.selected.emit(self.file_path, self.payload)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._drag_start_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._drag_start_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._drag_start_pos = None
            start_file_drag(self, self.file_path)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            open_file_default(self.file_path)
        super().mouseDoubleClickEvent(event)


class _DocResultRow(_DraggableFileFrame):
    """Windows File Explorer-style row for a Document / OCR search result with Drag-OUT."""

    def __init__(self, item: DocSearchResult, on_copied, parent: QWidget | None = None) -> None:
        super().__init__(item.path, item, parent)
        self.setProperty("class", "resultRow")
        self.setAccessibleName(f"Document: {item.filename}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)

        badge_text, badge_kind = _doc_badge(item.doc_type, item.filename)
        badge = QLabel(badge_text)
        badge.setProperty("class", "typeBadge")
        badge.setProperty("kind", badge_kind)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedWidth(44)
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)

        title = QLabel(_elide_middle(item.filename, 46))
        title.setProperty("class", "resultTitle")
        title.setToolTip(item.filename)
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        text_col.addWidget(title)

        meta_parts = [_short_parent(item.path)]
        if item.match_kind == "filename":
            meta_parts.append("Filename match")
        elif item.page_count > 1:
            meta_parts.append(f"Page {item.page_num}/{item.page_count}")
        elif item.doc_type == "image_ocr":
            meta_parts.append("OCR scan")
        mtime_str = _format_mtime(item.mtime_ns)
        if mtime_str:
            meta_parts.append(mtime_str)
        meta_lbl = QLabel(" • ".join(meta_parts))
        meta_lbl.setProperty("class", "resultMeta")
        meta_lbl.setWordWrap(True)
        meta_lbl.setMinimumWidth(0)
        text_col.addWidget(meta_lbl)

        snippet = (item.snippet or "").strip().replace("\n", " ")
        if snippet:
            if len(snippet) > 130:
                snippet = snippet[:127] + "..."
            snip_lbl = QLabel(snippet)
            snip_lbl.setProperty("class", "resultSnippet")
            snip_lbl.setWordWrap(True)
            snip_lbl.setMinimumWidth(0)
            text_col.addWidget(snip_lbl)

        top.addLayout(text_col, 1)
        outer.addLayout(top)

        # Quick action buttons across the full row width so they never clip on narrow windows
        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 2, 0, 0)
        actions_row.setSpacing(6)

        btn_open = QPushButton("Open")
        btn_open.setProperty("class", "rowActionBtn")
        btn_open.clicked.connect(lambda: open_file_default(item.path))

        btn_exp = QPushButton("Explorer")
        btn_exp.setProperty("class", "rowActionBtn")
        btn_exp.clicked.connect(lambda: reveal_in_explorer(item.path))

        btn_copy = QPushButton("Copy")
        btn_copy.setProperty("class", "rowActionBtn")
        btn_copy.setToolTip("Copy file to clipboard (paste into WhatsApp, Gmail, Explorer)")
        btn_copy.clicked.connect(lambda: (copy_file_to_clipboard(item.path), on_copied(item.filename)))

        for b in (btn_open, btn_exp, btn_copy):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            actions_row.addWidget(b)
        actions_row.addStretch(1)
        outer.addLayout(actions_row)


class _ImageResultRow(_DraggableFileFrame):
    """List-view row for a Visual Photo search result with async thumbnail and Drag-OUT."""

    def __init__(self, item: SearchResult, on_copied, parent: QWidget | None = None) -> None:
        super().__init__(item.path, item, parent)
        self.setProperty("class", "resultRow")
        pct = int(max(0.0, min(1.0, item.similarity)) * 100)
        match_label = "filename match" if item.match_kind == "filename" else f"visual match {pct} percent"
        self.setAccessibleName(f"Image: {item.filename}, {match_label}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 12, 8)
        outer.setSpacing(6)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)

        self.thumb_lbl = QLabel("IMG")
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setFixedSize(56, 42)
        self.thumb_lbl.setStyleSheet(
            "background-color: #F3F5F8; border: 1px solid #E5E7EB; border-radius: 6px; color: #6B7280; font-size: 10px;"
        )
        top.addWidget(self.thumb_lbl)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title = QLabel(_elide_middle(item.filename, 46))
        title.setProperty("class", "resultTitle")
        title.setToolTip(item.filename)
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        text_col.addWidget(title)

        match_text = "Filename match" if item.match_kind == "filename" else f"Visual match {pct}%"
        meta_parts = [_short_parent(item.path), match_text]
        mtime_str = _format_mtime(item.mtime_ns)
        if mtime_str:
            meta_parts.append(mtime_str)
        meta = QLabel(" • ".join(meta_parts))
        meta.setProperty("class", "resultMeta")
        meta.setWordWrap(True)
        meta.setMinimumWidth(0)
        text_col.addWidget(meta)
        top.addLayout(text_col, 1)
        outer.addLayout(top)

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 2, 0, 0)
        actions_row.setSpacing(6)

        btn_open = QPushButton("Open")
        btn_open.setProperty("class", "rowActionBtn")
        btn_open.clicked.connect(lambda: open_file_default(item.path))

        btn_exp = QPushButton("Explorer")
        btn_exp.setProperty("class", "rowActionBtn")
        btn_exp.clicked.connect(lambda: reveal_in_explorer(item.path))

        btn_copy = QPushButton("Copy")
        btn_copy.setProperty("class", "rowActionBtn")
        btn_copy.clicked.connect(lambda: (copy_file_to_clipboard(item.path), on_copied(item.filename)))

        for b in (btn_open, btn_exp, btn_copy):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            actions_row.addWidget(b)
        actions_row.addStretch(1)
        outer.addLayout(actions_row)

    def set_thumbnail(self, pix: QPixmap) -> None:
        scaled = pix.scaled(
            self.thumb_lbl.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.thumb_lbl.setPixmap(scaled)
        self.thumb_lbl.setText("")


class _ImageResultCard(_DraggableFileFrame):
    """Grid-view card for a Visual Photo search result with crisp thumbnail and Drag-OUT."""

    def __init__(self, item: SearchResult, on_copied, parent: QWidget | None = None) -> None:
        super().__init__(item.path, item, parent)
        self.setProperty("class", "imageCard")
        self.setMinimumWidth(168)
        self.setMaximumWidth(280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        pct_a11y = int(max(0.0, min(1.0, item.similarity)) * 100)
        match_label = "filename match" if item.match_kind == "filename" else f"visual match {pct_a11y} percent"
        self.setAccessibleName(f"Image card: {item.filename}, {match_label}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.thumb_lbl = QLabel("Loading...")
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setMinimumSize(148, 120)
        self.thumb_lbl.setFixedHeight(132)
        self.thumb_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.thumb_lbl.setStyleSheet(
            "background-color: #F3F5F8; border: 1px solid #E5E7EB; border-radius: 8px; color: #6B7280; font-size: 11px;"
        )
        lay.addWidget(self.thumb_lbl)

        title = QLabel(_elide_middle(item.filename, 24))
        title.setProperty("class", "resultTitle")
        title.setToolTip(item.filename)
        title.setMinimumWidth(0)
        lay.addWidget(title)

        pct = int(max(0.0, min(1.0, item.similarity)) * 100)
        match_text = "Filename match" if item.match_kind == "filename" else f"{pct}%"
        meta_txt = f"{_short_parent(item.path)} • {match_text}"
        meta = QLabel(_elide_middle(meta_txt, 28))
        meta.setProperty("class", "resultMeta")
        meta.setToolTip(meta_txt)
        meta.setMinimumWidth(0)
        lay.addWidget(meta)

        btns = QHBoxLayout()
        btns.setContentsMargins(0, 2, 0, 0)
        btns.setSpacing(6)
        btn_open = QPushButton("Open")
        btn_open.setProperty("class", "rowActionBtn")
        btn_open.clicked.connect(lambda: open_file_default(item.path))

        btn_exp = QPushButton("Explorer")
        btn_exp.setProperty("class", "rowActionBtn")
        btn_exp.clicked.connect(lambda: reveal_in_explorer(item.path))

        btn_copy = QPushButton("Copy")
        btn_copy.setProperty("class", "rowActionBtn")
        btn_copy.clicked.connect(lambda: (copy_file_to_clipboard(item.path), on_copied(item.filename)))

        btns.addWidget(btn_open)
        btns.addWidget(btn_exp)
        btns.addWidget(btn_copy)
        lay.addLayout(btns)

    def set_thumbnail(self, pix: QPixmap) -> None:
        target = self.thumb_lbl.size()
        if target.width() < 40 or target.height() < 40:
            target = self.thumb_lbl.minimumSize()
        scaled = pix.scaled(
            target,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.thumb_lbl.setPixmap(scaled)
        self.thumb_lbl.setText("")


class FindView(QWidget):
    """Unified search screen keeping Documents & OCR strictly separated from Visual Photo Search."""

    query_submitted = Signal(str)
    item_selected = Signal(str, object)
    search_busy_changed = Signal(bool, str)

    def __init__(
        self,
        container: SfsContainer,
        idle_manager: IdleModelManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.container = container
        self.idle_manager = idle_manager
        self._mode: SearchMode = "all"
        self._search_intent: SearchIntent = "content"
        self._layout_mode: ViewLayoutMode = "list"
        self._seq_id: int = 0
        self._active_query: str = ""
        self._search_state: Literal["idle", "searching", "results", "error"] = "idle"
        self._last_bundle: SearchBundle | None = None
        self._thumb_cache: dict[str, QPixmap] = {}
        self._thumb_targets: dict[str, list[_ImageResultRow | _ImageResultCard]] = {}
        self._selectable_frames: list[_DraggableFileFrame] = []

        # Background search & thumbnail threads (never block Qt main thread)
        self._search_thread = make_qt_search_thread(self.container)
        self._search_thread.finished_search.connect(self._on_search_finished)
        self._search_thread.failed_search.connect(self._on_search_failed)
        self._search_thread.start()

        self._thumb_thread = make_qt_thumb_thread()
        self._thumb_thread.thumb_ready.connect(self._on_thumb_ready)
        self._thumb_thread.start()

        # Debounce typing by 260ms so rapid typing skips intermediate searches
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(260)
        self._debounce.timeout.connect(self.run_search_now)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        # --- Search intent ---
        intent_row = QHBoxLayout()
        intent_row.setSpacing(8)
        intent_label = QLabel("I remember:")
        self._intent_label = intent_label
        intent_label.setObjectName("SearchIntentLabel")
        intent_row.addWidget(intent_label)
        self._intent_group = QButtonGroup(self)
        self._intent_group.setExclusive(True)
        self._intent_buttons: dict[SearchIntent, QPushButton] = {}
        for intent, label in (("filename", "Filename"), ("content", "What was in the file")):
            button = QPushButton(label)
            button.setProperty("class", "searchIntentBtn")
            button.setCheckable(True)
            button.setChecked(intent == self._search_intent)
            button.setProperty("active", intent == self._search_intent)
            button.setAccessibleName(f"Search by {label.lower()}")
            button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            self._intent_group.addButton(button)
            self._intent_buttons[intent] = button
            button.clicked.connect(lambda _checked=False, value=intent: self.set_search_intent(value))
            intent_row.addWidget(button)
        intent_row.addStretch(1)
        layout.addLayout(intent_row)

        # --- Search Input Row ---
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self._search_input = QLineEdit()
        self._search_input.setObjectName("FindSearchInput")
        self._search_input.setPlaceholderText(
            'Search by filename or what was in the file... e.g. "Qatar ID", "electricity bill"'
        )
        self._search_input.textChanged.connect(self._on_text_changed)
        self._search_input.returnPressed.connect(self.run_search_now)

        btn_search = QPushButton("Search")
        self._search_button = btn_search
        btn_search.setProperty("class", "primaryBtn")
        btn_search.clicked.connect(self.run_search_now)

        btn_clear = QPushButton("Clear")
        self._clear_button = btn_clear
        btn_clear.setProperty("class", "secondaryBtn")
        btn_clear.clicked.connect(self.clear_search)

        search_row.addWidget(self._search_input, 1)
        search_row.addWidget(btn_search)
        search_row.addWidget(btn_clear)
        layout.addLayout(search_row)

        # --- Filter Tabs + List/Grid Toggle ---
        controls_row = QHBoxLayout()
        controls_row.setSpacing(6)

        self._mode_buttons: dict[SearchMode, QPushButton] = {}
        for mode_key, label, tooltip in _MODE_TABS:
            btn = QPushButton(label)
            btn.setProperty("class", "filterPill")
            btn.setCheckable(True)
            btn.setChecked(mode_key == self._mode)
            btn.setProperty("active", mode_key == self._mode)
            btn.setAccessibleName(f"Filter: {label}")
            btn.setToolTip(tooltip)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.clicked.connect(lambda _checked=False, m=mode_key: self.set_mode(m))
            controls_row.addWidget(btn)
            self._mode_buttons[mode_key] = btn

        self._mode_combo = QComboBox()
        self._mode_combo.setObjectName("FilterTypeCombo")
        self._mode_combo.setMinimumWidth(148)
        self._mode_combo.setAccessibleName("Filter by file type")
        for mode_key, label, _tooltip in _MODE_TABS:
            display = "All types" if mode_key == "all" else label
            self._mode_combo.addItem(self._icon_for_mode(mode_key, COLORS.text_secondary), display, mode_key)
        self._mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)
        self._mode_combo.hide()
        controls_row.addWidget(self._mode_combo)

        controls_row.addStretch(1)

        self._btn_list = QPushButton("List")
        self._btn_list.setProperty("class", "viewToggleBtn")
        self._btn_list.setCheckable(True)
        self._btn_list.setChecked(True)
        self._btn_list.setProperty("active", True)
        self._btn_list.setAccessibleName("List layout")
        self._btn_list.setIcon(fluent_icon("list_view", size=14))
        self._btn_list.clicked.connect(lambda: self.set_layout_mode("list"))

        self._btn_grid = QPushButton("Grid")
        self._btn_grid.setProperty("class", "viewToggleBtn")
        self._btn_grid.setCheckable(True)
        self._btn_grid.setChecked(False)
        self._btn_grid.setProperty("active", False)
        self._btn_grid.setAccessibleName("Grid layout")
        self._btn_grid.setIcon(fluent_icon("grid_view", size=14))
        self._btn_grid.clicked.connect(lambda: self.set_layout_mode("grid"))

        controls_row.addWidget(self._btn_list)
        controls_row.addWidget(self._btn_grid)
        layout.addLayout(controls_row)

        self._meta_lbl = QLabel("Type to search • Drag any result directly into WhatsApp, Gmail, or Explorer")
        self._meta_lbl.setObjectName("MutedNote")
        self._meta_lbl.setWordWrap(True)
        layout.addWidget(self._meta_lbl)

        # --- Honest Error / Notice Banner ---
        self._banner = QFrame()
        self._banner.setObjectName("InfoBanner")
        b_lay = QHBoxLayout(self._banner)
        b_lay.setContentsMargins(12, 8, 12, 8)
        self._banner_lbl = QLabel("")
        self._banner_lbl.setObjectName("InfoBannerText")
        b_lay.addWidget(self._banner_lbl, 1)
        self._banner.hide()
        layout.addWidget(self._banner)

        # --- Strictly Separated Results Area + Collapsible Right-Side Preview Pane ---
        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(14)

        results_host = QWidget()
        self._results_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, results_host)
        self._results_layout.setContentsMargins(0, 0, 6, 0)
        self._results_layout.setSpacing(12)

        # Left: Documents & OCR panel
        self._docs_panel = QFrame()
        self._docs_panel.setProperty("class", "panelCard")
        d_lay = QVBoxLayout(self._docs_panel)
        d_lay.setContentsMargins(12, 12, 12, 12)
        d_lay.setSpacing(8)
        d_hdr = QHBoxLayout()
        self._docs_col_title = QLabel("Documents")
        self._docs_col_title.setObjectName("SectionHeading")
        self._docs_col_count = QLabel("0 matches")
        self._docs_col_count.setObjectName("MutedNote")
        d_hdr.addWidget(self._docs_col_title)
        d_hdr.addStretch(1)
        d_hdr.addWidget(self._docs_col_count)
        d_lay.addLayout(d_hdr)

        self._docs_scroll = QScrollArea()
        self._docs_scroll.setWidgetResizable(True)
        self._docs_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._docs_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._docs_scroll.viewport().setAutoFillBackground(False)
        self._docs_inner = QWidget()
        self._docs_inner.setObjectName("ResultsScrollInner")
        self._docs_list_lay = QVBoxLayout(self._docs_inner)
        self._docs_list_lay.setContentsMargins(6, 6, 6, 6)
        self._docs_list_lay.setSpacing(10)
        self._docs_list_lay.addStretch(1)
        self._docs_scroll.setWidget(self._docs_inner)
        d_lay.addWidget(self._docs_scroll, 1)

        # Right: Visual Images panel
        self._images_panel = QFrame()
        self._images_panel.setProperty("class", "panelCard")
        i_lay = QVBoxLayout(self._images_panel)
        i_lay.setContentsMargins(12, 12, 12, 12)
        i_lay.setSpacing(8)
        i_hdr = QHBoxLayout()
        self._images_col_title = QLabel("Visual Images")
        self._images_col_title.setObjectName("SectionHeading")
        self._images_col_count = QLabel("0 matches")
        self._images_col_count.setObjectName("MutedNote")
        i_hdr.addWidget(self._images_col_title)
        i_hdr.addStretch(1)
        i_hdr.addWidget(self._images_col_count)
        i_lay.addLayout(i_hdr)

        self._images_scroll = QScrollArea()
        self._images_scroll.setWidgetResizable(True)
        self._images_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._images_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._images_scroll.viewport().setAutoFillBackground(False)
        self._images_inner = QWidget()
        self._images_inner.setObjectName("ResultsScrollInner")
        self._images_container_lay = QVBoxLayout(self._images_inner)
        self._images_container_lay.setContentsMargins(6, 6, 6, 6)
        self._images_container_lay.setSpacing(10)
        self._images_container_lay.addStretch(1)
        self._images_scroll.setWidget(self._images_inner)
        i_lay.addWidget(self._images_scroll, 1)
        self._last_grid_cols: int = 0

        self._results_layout.addWidget(self._docs_panel, 1)
        self._results_layout.addWidget(self._images_panel, 1)

        self.preview_pane = PreviewPane(self.container)
        self.preview_pane.file_copied.connect(self._on_file_copied)
        self.preview_pane.closed.connect(self._sync_results_orientation)
        self.preview_pane.hide()

        self._splitter.addWidget(results_host)
        self._splitter.addWidget(self.preview_pane)
        self._splitter.setStretchFactor(0, 3)
        self._splitter.setStretchFactor(1, 2)
        layout.addWidget(self._splitter, 1)

        QShortcut(QKeySequence("Escape"), self, activated=self.preview_pane.close_pane)

        self._sync_panel_visibility()
        self._render_empty_states()

    def set_embedded_home_mode(self) -> None:
        """Keep the real search results on Home; Home owns the visible query controls."""
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(8)
        for widget in (
            self._intent_label,
            *self._intent_buttons.values(),
            *self._mode_buttons.values(),
            self._search_input,
            self._search_button,
            self._clear_button,
        ):
            widget.hide()
        self._mode_combo.show()

    def _on_mode_combo_changed(self, index: int) -> None:
        key = self._mode_combo.itemData(index)
        if key and key != self._mode:
            self.set_mode(key)

    @staticmethod
    def _icon_for_mode(mode_key: str, color: str):
        shell_exts = {
            "images": (".jpg", "image"),
            "pdf": (".pdf", "document"),
            "docx": (".docx", "document"),
            "pptx": (".pptx", "document"),
            "text": (".txt", "document"),
        }
        if mode_key in shell_exts:
            ext, fallback = shell_exts[mode_key]
            return shell_extension_icon(ext, fallback=fallback, color=color, size=16)
        fluent_map = {
            "all": "filter",
            "documents": "document",
            "ocr": "ocr",
        }
        return fluent_icon(fluent_map.get(mode_key, "filter"), color=color, size=15)

    def apply_theme(self, resolved: str) -> None:
        c = DARK_COLORS if resolved == "dark" else COLORS
        for idx in range(self._mode_combo.count()):
            mode_key = str(self._mode_combo.itemData(idx) or "all")
            self._mode_combo.setItemIcon(idx, self._icon_for_mode(mode_key, c.text_secondary))
        self._btn_list.setIcon(fluent_icon("list_view", color=c.text_secondary, size=14))
        self._btn_grid.setIcon(fluent_icon("grid_view", color=c.text_secondary, size=14))

    def _show_banner(self, text: str, *, is_error: bool = False) -> None:
        self._banner_lbl.setText(text)
        self._banner.setProperty("error", is_error)
        self._banner_lbl.setProperty("error", is_error)
        self._banner.style().unpolish(self._banner)
        self._banner.style().polish(self._banner)
        self._banner_lbl.style().unpolish(self._banner_lbl)
        self._banner_lbl.style().polish(self._banner_lbl)
        self._banner.setVisible(bool(text))

    def focus_input(self) -> None:
        self._search_input.setFocus()
        self._search_input.selectAll()

    def set_query_and_search(
        self,
        query: str,
        *,
        mode: SearchMode | None = None,
        intent: SearchIntent | None = None,
    ) -> None:
        if mode is not None:
            self.set_mode(mode, trigger_search=False)
        if intent is not None:
            self.set_search_intent(intent, trigger_search=False)
        self._search_input.blockSignals(True)
        self._search_input.setText(query)
        self._search_input.blockSignals(False)
        self.run_search_now()

    def set_mode(self, mode: SearchMode, *, trigger_search: bool = True) -> None:
        self._mode = mode
        for key, btn in self._mode_buttons.items():
            is_active = key == mode
            btn.setChecked(is_active)
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if hasattr(self, "_mode_combo"):
            self._mode_combo.blockSignals(True)
            idx = self._mode_combo.findData(mode)
            if idx >= 0:
                self._mode_combo.setCurrentIndex(idx)
            self._mode_combo.blockSignals(False)
        self._sync_panel_visibility()
        if trigger_search and self._search_input.text().strip():
            self.run_search_now()

    def set_search_intent(self, intent: SearchIntent, *, trigger_search: bool = True) -> None:
        self._search_intent = intent
        for key, button in self._intent_buttons.items():
            active = key == intent
            button.setChecked(active)
            button.setProperty("active", active)
            button.style().unpolish(button)
            button.style().polish(button)
        if trigger_search and self._search_input.text().strip():
            self.run_search_now()

    def set_layout_mode(self, layout_mode: ViewLayoutMode) -> None:
        self._layout_mode = layout_mode
        self._btn_list.setChecked(layout_mode == "list")
        self._btn_grid.setChecked(layout_mode == "grid")
        self._btn_list.setProperty("active", layout_mode == "list")
        self._btn_grid.setProperty("active", layout_mode == "grid")
        for b in (self._btn_list, self._btn_grid):
            b.style().unpolish(b)
            b.style().polish(b)
        if self._last_bundle is not None:
            self._render_bundle(self._last_bundle)

    def _sync_panel_visibility(self) -> None:
        show_docs = self._mode in ("all", "documents", "pdf", "docx", "pptx", "text", "ocr")
        show_images = self._mode in ("all", "images")
        self._docs_panel.setVisible(show_docs)
        self._images_panel.setVisible(show_images)
        self._sync_results_orientation()

    def _sync_results_orientation(self) -> None:
        """Stack Docs above Images whenever PreviewPane is open alongside both panels so buttons never clip."""
        both_visible = self._mode == "all"
        preview_open = not self.preview_pane.isHidden()
        direction = (
            QBoxLayout.Direction.TopToBottom
            if (both_visible and preview_open)
            else QBoxLayout.Direction.LeftToRight
        )
        if self._results_layout.direction() != direction:
            self._results_layout.setDirection(direction)

    def clear_search(self) -> None:
        self._seq_id += 1
        self._debounce.stop()
        self._search_input.blockSignals(True)
        self._search_input.clear()
        self._search_input.blockSignals(False)
        self._active_query = ""
        self._search_state = "idle"
        self._last_bundle = None
        self._show_banner("")
        self._meta_lbl.setText("Type to search • Drag any result directly into WhatsApp, Gmail, or Explorer")
        self._render_empty_states()

    def _on_text_changed(self, text: str) -> None:
        if not text.strip():
            self._seq_id += 1
            self._debounce.stop()
            self._active_query = ""
            self._search_state = "idle"
            self._last_bundle = None
            self._show_banner("")
            self._meta_lbl.setText("Type to search • Drag any result directly into WhatsApp, Gmail, or Explorer")
            self._render_empty_states()
            return
        self._debounce.start()

    def run_search_now(self) -> None:
        self._debounce.stop()
        q = self._search_input.text().strip()
        if not q:
            self._active_query = ""
            self._search_state = "idle"
            self._render_empty_states()
            return
        self._show_banner("")
        self._seq_id += 1
        self._active_query = q
        self._search_state = "searching"
        self._last_bundle = None
        self._render_searching_state(q)
        if self.idle_manager is not None:
            self.idle_manager.touch()
        self.query_submitted.emit(q)
        self.search_busy_changed.emit(True, f'Searching "{q}"...')
        limit = 16 if self._mode != "all" else 10
        self._search_thread.submit(
            q, self._mode, self._seq_id, limit=limit, intent=self._search_intent
        )

    def _on_search_finished(self, bundle: SearchBundle) -> None:
        if bundle.seq_id != self._seq_id:
            return  # Ignore stale response from older keystroke
        self.search_busy_changed.emit(False, "Ready")
        self._search_state = "results"
        self._last_bundle = bundle
        self._render_bundle(bundle)

    def _on_search_failed(self, seq_id: int, err: str) -> None:
        if seq_id != self._seq_id:
            return
        logger.error("Desktop search failed: %s", err)
        self._search_state = "error"
        self._last_bundle = None
        self.search_busy_changed.emit(False, "Ready")
        self._render_error_state(self._active_query, err)
        self._show_banner(f"Search failed: {err}", is_error=True)

    @staticmethod
    def _clear_layout(lay) -> None:
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                FindView._clear_layout(item.layout())

    def _render_searching_state(self, query: str) -> None:
        self._selectable_frames.clear()
        self._thumb_targets.clear()
        self._clear_layout(self._docs_list_lay)
        self._clear_layout(self._images_container_lay)
        self._docs_col_count.setText("Searching...")
        self._images_col_count.setText("Searching...")
        self._meta_lbl.setText(f'Searching for "{query}"...')

        d_lbl = QLabel(f'Searching documents for "{query}"...')
        d_lbl.setObjectName("MutedNote")
        d_lbl.setWordWrap(True)
        self._docs_list_lay.addWidget(d_lbl)
        self._docs_list_lay.addStretch(1)

        i_lbl = QLabel(f'Searching images for "{query}"...')
        i_lbl.setObjectName("MutedNote")
        i_lbl.setWordWrap(True)
        self._images_container_lay.addWidget(i_lbl)
        self._images_container_lay.addStretch(1)

    def _render_error_state(self, query: str, err: str) -> None:
        self._selectable_frames.clear()
        self._thumb_targets.clear()
        self._clear_layout(self._docs_list_lay)
        self._clear_layout(self._images_container_lay)
        self._docs_col_count.setText("Search error")
        self._images_col_count.setText("Search error")
        q_note = f' for "{query}"' if query else ""
        self._meta_lbl.setText(f"Search failed{q_note}. Previous results were cleared.")

        d_lbl = QLabel(f"Could not complete document search{q_note}: {err}")
        d_lbl.setObjectName("MutedNote")
        d_lbl.setWordWrap(True)
        self._docs_list_lay.addWidget(d_lbl)
        self._docs_list_lay.addStretch(1)

        i_lbl = QLabel(f"Could not complete image search{q_note}: {err}")
        i_lbl.setObjectName("MutedNote")
        i_lbl.setWordWrap(True)
        self._images_container_lay.addWidget(i_lbl)
        self._images_container_lay.addStretch(1)

    def _on_frame_navigate(self, current: _DraggableFileFrame, delta: int) -> None:
        visible = [f for f in self._selectable_frames if f.isVisible()]
        if not visible or current not in visible:
            return
        idx = visible.index(current)
        nxt = visible[(idx + delta) % len(visible)]
        nxt.setFocus(Qt.FocusReason.TabFocusReason)
        if self._docs_inner.isAncestorOf(nxt):
            self._docs_scroll.ensureWidgetVisible(nxt)
        elif self._images_inner.isAncestorOf(nxt):
            self._images_scroll.ensureWidgetVisible(nxt)

    def _compute_image_grid_cols(self) -> int:
        avail_w = self._images_scroll.viewport().width()
        if avail_w <= 60:
            avail_w = 560 if self._mode == "images" else 360
        inner_w = max(180, avail_w - 24)
        min_card_w = 196
        spacing = 12
        return max(1, min(4, (inner_w + spacing) // (min_card_w + spacing)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if (
            self._layout_mode == "grid"
            and self._last_bundle is not None
            and self._last_bundle.image_results
            and self._images_panel.isVisible()
        ):
            cols = self._compute_image_grid_cols()
            if cols != self._last_grid_cols:
                self._render_bundle(self._last_bundle)

    def _render_empty_states(self) -> None:
        self._selectable_frames.clear()
        self._thumb_targets.clear()
        self._clear_layout(self._docs_list_lay)
        self._clear_layout(self._images_container_lay)
        self._docs_col_count.setText("0 matches")
        self._images_col_count.setText("0 matches")

        d_empty = EmptyState(
            "document",
            "Search your documents",
            "Find PDFs, Word docs, notes, and OCR scans by meaning or exact ID.",
        )
        self._docs_list_lay.addWidget(d_empty)
        self._docs_list_lay.addStretch(1)

        i_empty = EmptyState(
            "image",
            "Search your photos",
            'Describe what is in a photo, such as "sunset beach", "person in suit", or "whiteboard".',
        )
        self._images_container_lay.addWidget(i_empty)
        self._images_container_lay.addStretch(1)

    def _on_item_selected(self, file_path: str, payload: object) -> None:
        for frame in self._selectable_frames:
            frame.set_selected(frame.file_path == file_path)
        self.preview_pane.load_item(file_path, payload)
        self._sync_results_orientation()
        self.item_selected.emit(file_path, payload)

    def _on_file_copied(self, filename: str) -> None:
        self._show_banner(f"Copied '{filename}' to clipboard — press Ctrl+V in WhatsApp, Gmail, or Explorer.")

    def _render_bundle(self, bundle: SearchBundle) -> None:
        self._selectable_frames.clear()
        self._thumb_targets.clear()
        self._clear_layout(self._docs_list_lay)
        self._clear_layout(self._images_container_lay)

        d_count = len(bundle.doc_results)
        i_count = len(bundle.image_results)
        self._docs_col_count.setText(f"{d_count} match{'es' if d_count != 1 else ''}")
        self._images_col_count.setText(f"{i_count} match{'es' if i_count != 1 else ''}")

        parts: list[str] = []
        if self._docs_panel.isVisible():
            parts.append(f"{d_count} doc{'s' if d_count != 1 else ''}")
        if self._images_panel.isVisible():
            parts.append(f"{i_count} image{'s' if i_count != 1 else ''}")
        self._meta_lbl.setText(f"{' • '.join(parts)} in {bundle.elapsed_ms:.0f} ms — drag any item out to another app")

        # --- Render Documents & OCR ---
        if d_count == 0:
            lbl = EmptyState(
                "document",
                "No matching documents",
                f'No indexed documents matched "{bundle.query}". Try different keywords or check Folder Watch.',
            )
            self._docs_list_lay.addWidget(lbl)
        else:
            for item in bundle.doc_results:
                row = _DocResultRow(item, self._on_file_copied)
                row.selected.connect(self._on_item_selected)
                row.navigate_requested.connect(self._on_frame_navigate)
                self._selectable_frames.append(row)
                self._docs_list_lay.addWidget(row)
        self._docs_list_lay.addStretch(1)

        # --- Render Visual Images (List or Grid) ---
        if i_count == 0:
            lbl = EmptyState(
                "image",
                "No matching images",
                f'No indexed photos matched "{bundle.query}". Try a broader visual description.',
            )
            self._images_container_lay.addWidget(lbl)
            self._images_container_lay.addStretch(1)
        else:
            paths_to_load: list[str] = []
            if self._layout_mode == "grid":
                grid_host = QWidget()
                grid_host.setObjectName("ResultsScrollInner")
                cols = self._compute_image_grid_cols()
                self._last_grid_cols = cols
                grid = QGridLayout(grid_host)
                grid.setContentsMargins(2, 2, 2, 2)
                grid.setHorizontalSpacing(12)
                grid.setVerticalSpacing(12)
                for c in range(cols):
                    grid.setColumnStretch(c, 1)
                for idx, item in enumerate(bundle.image_results):
                    card = _ImageResultCard(item, self._on_file_copied)
                    card.selected.connect(self._on_item_selected)
                    card.navigate_requested.connect(self._on_frame_navigate)
                    self._selectable_frames.append(card)
                    self._bind_thumbnail(item.path, card, paths_to_load)
                    grid.addWidget(card, idx // cols, idx % cols)
                self._images_container_lay.addWidget(grid_host)
                self._images_container_lay.addStretch(1)
            else:
                for item in bundle.image_results:
                    row = _ImageResultRow(item, self._on_file_copied)
                    row.selected.connect(self._on_item_selected)
                    row.navigate_requested.connect(self._on_frame_navigate)
                    self._selectable_frames.append(row)
                    self._bind_thumbnail(item.path, row, paths_to_load)
                    self._images_container_lay.addWidget(row)
                self._images_container_lay.addStretch(1)

            if paths_to_load:
                self._thumb_thread.request_many(paths_to_load)

    def _bind_thumbnail(
        self,
        path: str,
        widget: _ImageResultRow | _ImageResultCard,
        paths_to_load: list[str],
    ) -> None:
        cached = self._thumb_cache.get(path)
        if cached is not None:
            widget.set_thumbnail(cached)
        else:
            self._thumb_targets.setdefault(path, []).append(widget)
            paths_to_load.append(path)

    def _on_thumb_ready(self, path: str, png_bytes: bytes) -> None:
        pix = QPixmap()
        if not pix.loadFromData(png_bytes):
            return
        self._thumb_cache[path] = pix
        targets = self._thumb_targets.pop(path, [])
        for w in targets:
            try:
                w.set_thumbnail(pix)
            except RuntimeError:
                pass  # Widget already replaced by a newer search

    def shutdown(self) -> None:
        """Stop background search, thumbnail, and preview threads cleanly before window destruction."""
        self._debounce.stop()
        self._search_thread.stop()
        self._thumb_thread.stop()
        self.preview_pane.shutdown()
