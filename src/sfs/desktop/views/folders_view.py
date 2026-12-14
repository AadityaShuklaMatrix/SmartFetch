"""Folder Watch view with one unified Drag-IN sink and simultaneous multi-folder multi-threading."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sfs.container import SfsContainer
from sfs.desktop.design import ConfirmDialog, fluent_icon
from sfs.desktop.drag_drop import FolderDropZone, extract_dropped_folders
from sfs.desktop.workers import (
    make_qt_index_worker,
    make_qt_reconcile_worker,
    shutdown_indexing_workers,
)

_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
_IDS_ROLE = Qt.ItemDataRole.UserRole + 2  # tuple[int | None, int | None] -> (photo_root_id, doc_root_id)


def open_folder_in_explorer(folder_path: str) -> bool:
    """Open the given folder directly in a separate Windows File Explorer window."""
    p = Path(folder_path)
    if not p.is_dir():
        return False
    subprocess.Popen(["explorer", str(p)])
    return True


class _FolderDropList(QListWidget):
    """Watched-folder pane that accepts folder drops and gives a clear hover cue."""

    folders_dropped = Signal(list)
    non_folder_dropped = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setProperty("dragActive", False)
        self._drop_cue = QLabel("Release to add folder", self.viewport())
        self._drop_cue.setObjectName("FolderDropCue")
        self._drop_cue.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._drop_cue.setFixedSize(220, 38)
        self._drop_cue.hide()

    def _set_drag_active(self, active: bool) -> None:
        if self.property("dragActive") == active:
            return
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)
        self._drop_cue.move(
            max(8, (self.viewport().width() - self._drop_cue.width()) // 2),
            12,
        )
        self._drop_cue.setVisible(active)
        self._drop_cue.raise_()

    @staticmethod
    def _contains_folders(event) -> bool:
        return bool(extract_dropped_folders(event.mimeData()))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._contains_folders(event):
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            self._set_drag_active(False)
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self._contains_folders(event):
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            self._set_drag_active(False)
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drag_active(False)
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        folders = extract_dropped_folders(event.mimeData())
        if folders:
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda paths=folders: self.folders_dropped.emit(paths))
        else:
            event.ignore()
            QTimer.singleShot(0, self.non_folder_dropped.emit)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            item = self.currentItem()
            if item is not None:
                item.setSelected(not item.isSelected())
                event.accept()
                return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._drop_cue.isVisible():
            self._drop_cue.move(
                max(8, (self.viewport().width() - self._drop_cue.width()) // 2),
                12,
            )


class FoldersView(QWidget):
    """Unified Folder Watch screen — one sink routes images to Visual Search and docs to OCR/Text concurrently."""

    counts_changed = Signal()
    busy_changed = Signal(bool, str)
    _removal_done = Signal(int, str)

    def __init__(self, container: SfsContainer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.container = container
        self._pool = QThreadPool.globalInstance()
        # Allow multiple dropped folders to run Photo + Document indexing simultaneously
        if self._pool.maxThreadCount() < 8:
            self._pool.setMaxThreadCount(8)

        # Active multi-threaded worker sets (supports simultaneous multi-folder indexing)
        self._active_photo_workers: set = set()
        self._active_doc_workers: set = set()
        self._active_photo_roots: dict[object, str] = {}
        self._active_doc_roots: dict[object, str] = {}
        self._completed_roots: set[str] = set()
        self._root_errors: dict[str, str] = {}
        self._last_sync_at: datetime | None = None
        self._last_sync_error: str | None = None
        self._syncing_selection = False
        self._reconcile_worker = None
        self._last_root_counts: tuple[int, int] = (-1, -1)
        self._last_live_totals: tuple[int, int] = (-1, -1)
        self._folder_rows: dict[str, QWidget] = {}
        self._shutting_down = False
        self._removal_done.connect(self._on_removal_done)

        # Poll live counts, current filename, and progress bars while any worker is active
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(350)
        self._progress_timer.timeout.connect(self._poll_live_progress)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Folder Watch")
        title.setObjectName("PageTitle")
        sub = QLabel("Automatically watch folders and keep your photo and document search up to date.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(sub)
        hdr.addLayout(title_col, 1)

        self._btn_resync = QPushButton("Re-sync All Folders")
        self._btn_resync.setProperty("class", "secondaryBtn")
        self._btn_resync.clicked.connect(self.reconcile_all)
        hdr.addWidget(self._btn_resync)
        self._btn_add = QPushButton("+  Add Folder")
        self._btn_add.setProperty("class", "primaryBtn")
        self._btn_add.clicked.connect(self._pick_folder)
        hdr.addWidget(self._btn_add)
        layout.addLayout(hdr)

        self._banner = QFrame()
        self._banner.setObjectName("InfoBanner")
        banner_lay = QHBoxLayout(self._banner)
        banner_lay.setContentsMargins(14, 9, 14, 9)
        self._banner_text = QLabel("")
        self._banner_text.setObjectName("InfoBannerText")
        banner_lay.addWidget(self._banner_text, 1)
        self._banner.hide()
        layout.addWidget(self._banner)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(16)

        card = QFrame()
        card.setProperty("class", "panelCard")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        counts_hdr = QHBoxLayout()
        w_title = QLabel("Watched Folders")
        w_title.setObjectName("WatchedFoldersTitle")
        self._watched_title = w_title
        counts_hdr.addWidget(w_title)
        counts_hdr.addStretch(1)
        self._chk_ocr_images = QCheckBox("Scan text in images (OCR)")
        self._chk_ocr_images.setChecked(bool(self.container.settings.doc_ocr_images_enabled))
        self._chk_ocr_images.setToolTip(
            "Off by default for faster indexing. Turn on to read text inside PNG/JPG images using Windows OCR."
        )
        self._chk_ocr_images.toggled.connect(self._on_toggle_ocr_images)
        counts_hdr.addWidget(self._chk_ocr_images)
        c_lay.addLayout(counts_hdr)

        # Existing live status labels are retained for compatibility and hidden in the denser table layout.
        self._photo_count_lbl = QLabel("0 photos")
        self._photo_count_lbl.setObjectName("MutedNote")
        self._doc_count_lbl = QLabel("0 docs • 0 chunks")
        self._doc_count_lbl.setObjectName("MutedNote")
        self._photo_count_lbl.hide()
        self._doc_count_lbl.hide()

        # Independent live Photo progress strip + Pause/Resume
        self._photo_prog_wrap = QWidget()
        pp_lay = QVBoxLayout(self._photo_prog_wrap)
        pp_lay.setContentsMargins(0, 0, 0, 0)
        pp_lay.setSpacing(4)
        pp_top = QHBoxLayout()
        pp_top.setContentsMargins(0, 0, 0, 0)
        pp_top.setSpacing(8)
        self._photo_type_badge = QLabel("Images")
        self._photo_type_badge.setProperty("class", "typeBadge")
        self._photo_prog_lbl = QLabel("")
        self._photo_prog_lbl.setProperty("class", "panelProgressText")
        self._btn_pause_photos = QPushButton("Pause")
        self._btn_pause_photos.setProperty("class", "rowActionBtn")
        self._btn_pause_photos.clicked.connect(self._toggle_pause_photos)
        pp_top.addWidget(self._photo_type_badge)
        pp_top.addWidget(self._photo_prog_lbl, 1)
        pp_top.addWidget(self._btn_pause_photos)
        self._photo_prog_bar = QProgressBar()
        self._photo_prog_bar.setProperty("class", "panelProgressBar")
        self._photo_prog_bar.setTextVisible(False)
        pp_lay.addLayout(pp_top)
        pp_lay.addWidget(self._photo_prog_bar)
        self._photo_prog_wrap.hide()
        c_lay.addWidget(self._photo_prog_wrap)

        # Independent live Document progress strip + Pause/Resume
        self._doc_prog_wrap = QWidget()
        dp_lay = QVBoxLayout(self._doc_prog_wrap)
        dp_lay.setContentsMargins(0, 0, 0, 0)
        dp_lay.setSpacing(4)
        dp_top = QHBoxLayout()
        dp_top.setContentsMargins(0, 0, 0, 0)
        dp_top.setSpacing(8)
        self._doc_type_badge = QLabel("Documents")
        self._doc_type_badge.setProperty("class", "typeBadge")
        self._doc_prog_lbl = QLabel("")
        self._doc_prog_lbl.setProperty("class", "panelProgressText")
        self._btn_pause_docs = QPushButton("Pause")
        self._btn_pause_docs.setProperty("class", "rowActionBtn")
        self._btn_pause_docs.clicked.connect(self._toggle_pause_docs)
        dp_top.addWidget(self._doc_type_badge)
        dp_top.addWidget(self._doc_prog_lbl, 1)
        dp_top.addWidget(self._btn_pause_docs)
        self._doc_prog_bar = QProgressBar()
        self._doc_prog_bar.setProperty("class", "panelProgressBar")
        self._doc_prog_bar.setTextVisible(False)
        dp_lay.addLayout(dp_top)
        dp_lay.addWidget(self._doc_prog_bar)
        self._doc_prog_wrap.hide()
        c_lay.addWidget(self._doc_prog_wrap)

        self._folder_list = _FolderDropList()
        self._folder_list.setProperty("class", "folderList")
        self._folder_list.setIconSize(QSize(30, 30))
        self._folder_list.setSpacing(3)
        self._folder_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._folder_list.itemDoubleClicked.connect(self._on_folder_double_clicked)
        self._folder_list.itemSelectionChanged.connect(self._update_selection_footer)
        self._folder_list.folders_dropped.connect(lambda dirs: self.enqueue_folders(dirs, "both"))
        self._folder_list.non_folder_dropped.connect(
            lambda: self._show_banner("Please drop a folder (not an individual file) to watch and index it.")
        )
        c_lay.addWidget(self._folder_list, 1)

        btns = QHBoxLayout()
        self._selection_lbl = QLabel("0 selected")
        self._selection_lbl.setObjectName("MutedNote")
        btns.addWidget(self._selection_lbl)
        btns.addStretch(1)
        self._btn_remove = QPushButton("Remove Selected")
        self._btn_remove.setProperty("class", "dangerBtn")
        self._btn_remove.clicked.connect(self._remove_selected_folder)
        self._btn_remove.setEnabled(False)
        btns.addWidget(self._btn_remove)
        c_lay.addLayout(btns)

        self._drop_zone = FolderDropZone(
            "Drop folders here  ·  or use Add Folder",
            "",
            compact=True,
        )
        self._drop_zone._hint.hide()
        self._drop_zone.setFixedHeight(48)
        self._drop_zone.folders_dropped.connect(lambda dirs: self.enqueue_folders(dirs, "both"))
        self._drop_zone.non_folder_dropped.connect(
            lambda: self._show_banner("Please drop a folder (not an individual file) to watch and index it.")
        )
        c_lay.addWidget(self._drop_zone)

        content.addWidget(card, 3)

        rail_wrap = QWidget()
        rail_wrap.setObjectName("FolderWatchRail")
        rail_wrap.setMaximumWidth(280)
        self._rail_wrap = rail_wrap
        rail = QVBoxLayout(rail_wrap)
        rail.setContentsMargins(0, 0, 0, 0)
        rail.setSpacing(12)
        rail.addWidget(self._build_summary_card())
        rail.addWidget(self._build_help_card())
        rail.addStretch(1)
        content.addWidget(rail_wrap, 1)

        layout.addLayout(content, 1)
        self.refresh_lists()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            item = self.currentItem()
            if item is not None:
                item.setSelected(not item.isSelected())
                event.accept()
                return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_rail_wrap"):
            self._rail_wrap.setVisible(event.size().width() >= 1040)

    def _on_toggle_ocr_images(self, checked: bool) -> None:
        self.container.settings.doc_ocr_images_enabled = bool(checked)
        self.container.db.set_meta("doc_ocr_images_enabled", "1" if checked else "0")
        if checked:
            self._show_banner(
                "Image OCR enabled — click Re-sync All Folders to scan text inside existing PNG/JPG files."
            )
        else:
            self._show_banner(
                "Image OCR disabled — PNG/JPG files will be skipped during document indexing for faster speed."
            )

    def _show_banner(self, text: str, *, is_error: bool = False) -> None:
        self._banner_text.setText(text)
        self._banner.setProperty("error", is_error)
        self._banner.style().unpolish(self._banner)
        self._banner.style().polish(self._banner)
        self._banner_text.setProperty("error", is_error)
        self._banner_text.style().unpolish(self._banner_text)
        self._banner_text.style().polish(self._banner_text)
        self._banner.show()

    def _build_summary_card(self) -> QFrame:
        card = QFrame()
        card.setProperty("class", "panelCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        title = QLabel("Index Summary")
        title.setObjectName("SectionHeading")
        lay.addWidget(title)

        grid = QHBoxLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(10)
        right = QVBoxLayout()
        right.setSpacing(10)

        self._summary_photos = self._summary_metric("image", "0", "Photos")
        self._summary_docs = self._summary_metric("document", "0", "Documents")
        self._summary_roots = self._summary_metric("folder", "0", "Watched Folders")
        self._summary_sync = self._summary_metric("sync", "Never", "Last Indexed")
        left.addWidget(self._summary_photos)
        left.addWidget(self._summary_roots)
        right.addWidget(self._summary_docs)
        right.addWidget(self._summary_sync)
        grid.addLayout(left, 1)
        grid.addLayout(right, 1)
        lay.addLayout(grid)
        return card

    def _summary_metric(self, icon_name: str, value: str, label: str) -> QFrame:
        card = QFrame()
        card.setProperty("class", "summaryMetric")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(fluent_icon(icon_name, size=20).pixmap(20, 20))
        lay.addWidget(icon)
        text = QVBoxLayout()
        text.setSpacing(0)
        value_lbl = QLabel(value)
        value_lbl.setObjectName("SummaryMetricValue")
        label_lbl = QLabel(label)
        label_lbl.setObjectName("SummaryMetricLabel")
        text.addWidget(value_lbl)
        text.addWidget(label_lbl)
        lay.addLayout(text, 1)
        card._value_label = value_lbl
        return card

    def _build_help_card(self) -> QFrame:
        card = QFrame()
        card.setProperty("class", "panelCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        title = QLabel("How Folder Watch Works")
        title.setObjectName("SectionHeading")
        lay.addWidget(title)

        help_items = [
            ("image", "Visual Search", "Indexes your photos for fast, similarity-based search."),
            ("document", "Documents & OCR", "Extracts text from PDFs, DOCX and scans."),
            ("sync", "Auto Sync", "Detects new or renamed files and keeps the index updated."),
        ]
        for icon_name, heading, description in help_items:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            icon = QLabel()
            icon.setFixedSize(28, 28)
            icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon.setPixmap(fluent_icon(icon_name, size=20).pixmap(20, 20))
            row.addWidget(icon)
            copy = QVBoxLayout()
            copy.setSpacing(1)
            h = QLabel(heading)
            h.setObjectName("HelpHeading")
            d = QLabel(description)
            d.setObjectName("HelpDescription")
            d.setWordWrap(True)
            copy.addWidget(h)
            copy.addWidget(d)
            row.addLayout(copy, 1)
            lay.addLayout(row)
        return card

    def _on_row_checkbox_toggled(self, item: QListWidgetItem, checked: bool) -> None:
        if self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            item.setSelected(checked)
        finally:
            self._syncing_selection = False
        self._update_selection_footer()

    def _update_selection_footer(self) -> None:
        if self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            count = len(self._folder_list.selectedItems())
            self._selection_lbl.setText(f"{count} selected")
            self._btn_remove.setEnabled(count > 0)
            for index in range(self._folder_list.count()):
                item = self._folder_list.item(index)
                is_selected = item.isSelected()
                row = self._folder_list.itemWidget(item)
                if row is not None:
                    checkbox = getattr(row, "_checkbox", None)
                    if isinstance(checkbox, QCheckBox) and checkbox.isChecked() != is_selected:
                        checkbox.blockSignals(True)
                        checkbox.setChecked(is_selected)
                        checkbox.blockSignals(False)
                    if row.property("selected") != is_selected:
                        row.setProperty("selected", is_selected)
                        row.style().unpolish(row)
                        row.style().polish(row)
        finally:
            self._syncing_selection = False

    @staticmethod
    def _path_is_under_root(file_path: str | None, root_norm: str) -> bool:
        if not file_path:
            return False
        file_norm = os.path.normcase(os.path.normpath(file_path))
        prefix = root_norm.rstrip("\\/")
        return file_norm == prefix or file_norm.startswith(prefix + os.sep)

    def _folder_state_key(self, path_str: str) -> str:
        return "folder_state:" + os.path.normcase(os.path.normpath(path_str))

    def _set_folder_state(self, path_str: str, state: str) -> None:
        self.container.db.set_meta(self._folder_state_key(path_str), state)

    def _get_folder_state(self, path_str: str) -> str | None:
        return self.container.db.get_meta(self._folder_state_key(path_str))

    def _compute_row_status(
        self,
        path_str: str,
        photo_count: int,
        doc_count: int,
        newest_mtime_ns: int | None,
    ) -> tuple[str, str, str, str | None]:
        """Return (badge_text, badge_state, updated_text, error_detail) derived from live pipeline state."""
        norm = os.path.normcase(os.path.normpath(path_str))
        p_status = self.container.pipeline.get_status()
        d_status = self.container.doc_pipeline.get_status()
        photo_paused = self.container.pipeline.is_paused
        doc_paused = self.container.doc_pipeline.is_paused

        photo_active = norm in self._active_photo_roots.values() or self._path_is_under_root(
            p_status.current_file, norm
        )
        doc_active = norm in self._active_doc_roots.values() or (
            bool(d_status.indexing) and self._path_is_under_root(d_status.current_file, norm)
        )
        reconciling = self._reconcile_worker is not None

        if photo_active or doc_active or reconciling:
            if reconciling and photo_paused and doc_paused:
                return ("Paused", "paused", "Re-sync paused", None)
            if (photo_active and photo_paused and not (doc_active and not doc_paused)) or (
                doc_active and doc_paused and not (photo_active and not photo_paused)
            ):
                return ("Paused", "paused", "Indexing paused", None)
            if reconciling and not (photo_active or doc_active):
                return ("Re-syncing...", "indexing", "Checking for changes...", None)
            return ("Indexing...", "indexing", "Scanning & indexing...", None)

        error_detail = self._root_errors.get(norm)
        if error_detail:
            return ("Needs attention", "error", "Indexing error", error_detail)

        persisted = self._get_folder_state(path_str)
        if persisted == "error":
            return ("Needs attention", "error", "Previous indexing error", None)
        if persisted == "indexing":
            if photo_paused or doc_paused:
                return ("Paused", "paused", "Indexing paused (incomplete)", None)
            return ("Incomplete", "paused", "Stopped early — click Re-sync", None)

        if photo_count > 0 or doc_count > 0:
            return ("Indexed", "ready", self._format_updated(newest_mtime_ns), None)

        if norm in self._completed_roots:
            return ("No matching files", "idle", "0 photos · 0 docs", None)

        return ("Not indexed", "idle", "No indexed files yet", None)

    @staticmethod
    def _apply_row_status(
        row: QWidget,
        badge_text: str,
        badge_state: str,
        updated_text: str,
        error_detail: str | None,
    ) -> None:
        status_badge = getattr(row, "_status_badge", None)
        updated_lbl = getattr(row, "_updated_lbl", None)
        if isinstance(status_badge, QLabel):
            status_badge.setText(badge_text)
            if status_badge.property("state") != badge_state:
                status_badge.setProperty("state", badge_state)
                status_badge.style().unpolish(status_badge)
                status_badge.style().polish(status_badge)
            status_badge.setToolTip(error_detail or badge_text)
        if isinstance(updated_lbl, QLabel):
            updated_lbl.setText(updated_text)
            updated_lbl.setToolTip(error_detail or updated_text)

    def _refresh_row_counts(self) -> None:
        """Update per-folder photo/doc count labels in-place using fast SQL aggregates."""
        for row in self._folder_rows.values():
            path_str = getattr(row, "_path_str", None)
            if not path_str:
                continue
            p_root = getattr(row, "_photo_root_id", None)
            d_root = getattr(row, "_doc_root_id", None)
            if p_root is not None and hasattr(row, "_image_count_lbl"):
                p_cnt, p_mtime = self.container.file_repo.get_prefix_summary(path_str)
                row._photo_count = p_cnt
                row._image_count_lbl.setText(str(p_cnt))
                if p_mtime is not None:
                    prev = getattr(row, "_newest_mtime_ns", None)
                    row._newest_mtime_ns = p_mtime if prev is None else max(prev, p_mtime)
            if d_root is not None and hasattr(row, "_doc_count_lbl"):
                d_cnt, _ocr_cnt, d_mtime = self.container.doc_repo.get_root_summary(int(d_root))
                row._doc_count = d_cnt
                row._doc_count_lbl.setText(str(d_cnt))
                if d_mtime is not None:
                    prev = getattr(row, "_newest_mtime_ns", None)
                    row._newest_mtime_ns = d_mtime if prev is None else max(prev, d_mtime)

    def _refresh_row_statuses(self) -> None:
        for index in range(self._folder_list.count()):
            item = self._folder_list.item(index)
            row = self._folder_list.itemWidget(item)
            if row is None:
                continue
            path_str = getattr(row, "_path_str", None)
            if not path_str:
                continue
            badge_text, badge_state, updated_text, error_detail = self._compute_row_status(
                path_str,
                int(getattr(row, "_photo_count", 0)),
                int(getattr(row, "_doc_count", 0)),
                getattr(row, "_newest_mtime_ns", None),
            )
            self._apply_row_status(row, badge_text, badge_state, updated_text, error_detail)

    @staticmethod
    def _format_sync_time(dt: datetime) -> str:
        today = datetime.now().date()
        if dt.date() == today:
            return dt.strftime("%I:%M %p").lstrip("0")
        if (today - dt.date()).days == 1:
            return "Yesterday"
        return dt.strftime("%b %d").replace(" 0", " ")

    def _format_updated(self, newest_mtime_ns: int | None) -> str:
        if newest_mtime_ns:
            dt = datetime.fromtimestamp(newest_mtime_ns / 1_000_000_000)
        else:
            return "No indexed files yet"
        today = datetime.now().date()
        if dt.date() == today:
            return f"Today, {dt.strftime('%I:%M %p').lstrip('0')}"
        if (today - dt.date()).days == 1:
            return f"Yesterday, {dt.strftime('%I:%M %p').lstrip('0')}"
        return dt.strftime("%b %d, %I:%M %p").replace(" 0", " ")

    def show_error(self, message: str) -> None:
        self._show_banner(message, is_error=True)

    def _emit_busy_state(self) -> None:
        p_status = self.container.pipeline.get_status()
        d_status = self.container.doc_pipeline.get_status()
        photo_busy = bool(self._active_photo_workers) or bool(p_status.current_file) or p_status.queued > 0
        doc_busy = bool(self._active_doc_workers) or bool(d_status.indexing)
        rec_busy = self._reconcile_worker is not None

        if rec_busy:
            if self.container.pipeline.is_paused and self.container.doc_pipeline.is_paused:
                self.busy_changed.emit(False, "Paused")
            else:
                self.busy_changed.emit(True, "Re-syncing...")
        elif photo_busy and doc_busy:
            self.busy_changed.emit(True, "Indexing Photos & Docs...")
        elif photo_busy:
            self.busy_changed.emit(True, "Indexing Photos...")
        elif doc_busy:
            self.busy_changed.emit(True, "Indexing Docs...")
        else:
            self.busy_changed.emit(False, "Ready")

        if photo_busy or doc_busy or rec_busy:
            if not self._progress_timer.isActive():
                self._progress_timer.start()
        elif self._progress_timer.isActive():
            self._progress_timer.stop()

    def _make_folder_item(
        self,
        path_str: str,
        photo_root_id: int | None,
        doc_root_id: int | None,
    ) -> QListWidgetItem:
        p = Path(path_str)
        display_name = p.name or path_str
        item = QListWidgetItem(display_name)
        item.setData(_PATH_ROLE, path_str)
        item.setData(_IDS_ROLE, (photo_root_id, doc_root_id))
        item.setToolTip(f"{path_str}\nDouble-click to open in Windows File Explorer")
        item.setSizeHint(QSize(0, 76))

        photo_count = 0
        photo_newest: int | None = None
        if photo_root_id is not None:
            try:
                photo_count, photo_newest = self.container.file_repo.get_prefix_summary(path_str)
            except Exception as exc:
                logger.exception("Could not read photo metadata for folder: %s", path_str)
                self.show_error(f"Could not read folder metadata: {exc}")

        doc_count = 0
        ocr_count = 0
        newest_mtime_ns: int | None = photo_newest
        if doc_root_id is not None:
            doc_count, ocr_count, doc_newest = self.container.doc_repo.get_root_summary(int(doc_root_id))
            if doc_newest is not None:
                newest_mtime_ns = doc_newest if newest_mtime_ns is None else max(newest_mtime_ns, doc_newest)

        row = QWidget()
        row.setProperty("class", "folderRow")
        row.setProperty("selected", False)
        row.setAutoFillBackground(True)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        checkbox = QCheckBox()
        checkbox.setAccessibleName(f"Select {display_name}")
        checkbox.toggled.connect(lambda checked, i=item: self._on_row_checkbox_toggled(i, checked))
        lay.addWidget(checkbox)

        folder_icon = QLabel()
        folder_icon.setObjectName("FolderTypeIcon")
        folder_icon.setPixmap(fluent_icon("folder", size=30, color="#D97706").pixmap(30, 30))
        folder_icon.setFixedSize(34, 34)
        folder_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(folder_icon)

        identity = QVBoxLayout()
        identity.setSpacing(4)
        name_lbl = QLabel(display_name)
        name_lbl.setObjectName("FolderName")
        path_lbl = QLabel()
        path_lbl.setObjectName("FolderPath")
        path_lbl.setMaximumWidth(260)
        elided_path = path_lbl.fontMetrics().elidedText(
            path_str, Qt.TextElideMode.ElideMiddle, 256
        )
        path_lbl.setText(elided_path)
        path_lbl.setToolTip(path_str)
        identity.addWidget(name_lbl)
        identity.addWidget(path_lbl)
        lay.addLayout(identity, 2)

        badges = QHBoxLayout()
        badges.setSpacing(8)
        if doc_count:
            doc_badge = QLabel("Documents")
            doc_badge.setProperty("class", "folderBadge")
            badges.addWidget(doc_badge)
        if ocr_count:
            ocr_badge = QLabel("OCR")
            ocr_badge.setProperty("class", "folderBadgeOcr")
            badges.addWidget(ocr_badge)
        if photo_count:
            image_badge = QLabel("Images")
            image_badge.setProperty("class", "folderBadgeImage")
            badges.addWidget(image_badge)
        badges.addStretch(1)
        badges_wrap = QWidget()
        badges_wrap.setLayout(badges)
        lay.addWidget(badges_wrap, 2)

        counts = QVBoxLayout()
        counts.setSpacing(6)
        image_row = QHBoxLayout()
        image_row.setSpacing(4)
        image_icon = QLabel()
        image_icon.setPixmap(fluent_icon("image", size=14).pixmap(14, 14))
        image_count = QLabel(str(photo_count))
        image_count.setObjectName("FolderCount")
        image_row.addWidget(image_icon)
        image_row.addWidget(image_count)
        image_row.addStretch(1)
        counts.addLayout(image_row)
        doc_row = QHBoxLayout()
        doc_row.setSpacing(4)
        doc_icon = QLabel()
        doc_icon.setPixmap(fluent_icon("document", size=14).pixmap(14, 14))
        doc_count_lbl = QLabel(str(doc_count))
        doc_count_lbl.setObjectName("FolderCount")
        doc_row.addWidget(doc_icon)
        doc_row.addWidget(doc_count_lbl)
        doc_row.addStretch(1)
        counts.addLayout(doc_row)
        counts_wrap = QWidget()
        counts_wrap.setFixedWidth(64)
        counts_wrap.setLayout(counts)
        lay.addWidget(counts_wrap)

        status = QVBoxLayout()
        status.setSpacing(7)
        badge_text, badge_state, updated_text, error_detail = self._compute_row_status(
            path_str, photo_count, doc_count, newest_mtime_ns
        )
        status_badge = QLabel(badge_text)
        status_badge.setProperty("class", "folderStatus")
        status_badge.setProperty("state", badge_state)
        status_badge.setFixedHeight(22)
        updated = QLabel(updated_text)
        updated.setObjectName("FolderUpdated")
        updated.setFixedHeight(18)
        status.addWidget(status_badge)
        status.addWidget(updated)
        status_wrap = QWidget()
        status_wrap.setFixedWidth(150)
        status_wrap.setLayout(status)
        lay.addWidget(status_wrap)

        row._checkbox = checkbox
        row._image_count_lbl = image_count
        row._doc_count_lbl = doc_count_lbl
        row._photo_root_id = photo_root_id
        row._doc_root_id = doc_root_id
        row._status_badge = status_badge
        row._updated_lbl = updated
        row._path_str = path_str
        row._photo_count = photo_count
        row._doc_count = doc_count
        row._newest_mtime_ns = newest_mtime_ns
        self._apply_row_status(row, badge_text, badge_state, updated_text, error_detail)

        self._folder_rows[os.path.normcase(path_str)] = row
        return item

    def _on_folder_double_clicked(self, item: QListWidgetItem) -> None:
        path_str = item.data(_PATH_ROLE)
        if not path_str:
            return
        try:
            if not open_folder_in_explorer(str(path_str)):
                self.show_error(f"Folder no longer exists on disk: {path_str}")
        except Exception as exc:
            logger.exception("Failed to open folder in Explorer: %s", path_str)
            self.show_error(f"Could not open folder in Explorer: {exc}")

    def refresh_lists(self) -> None:
        photo_roots = self.container.root_repo.list_roots()
        doc_roots = self.container.doc_root_repo.list_roots()
        self._last_root_counts = (len(photo_roots), len(doc_roots))

        # Merge photo + doc roots by normalized path so each watched folder appears once
        merged: dict[str, list] = {}  # norm_path -> [display_path, photo_id, doc_id]
        for r in photo_roots:
            key = os.path.normcase(r.path)
            entry = merged.setdefault(key, [r.path, None, None])
            entry[1] = r.id
        for r in doc_roots:
            key = os.path.normcase(r.path)
            entry = merged.setdefault(key, [r.path, None, None])
            entry[2] = r.id

        self._folder_list.clear()
        self._folder_rows.clear()
        for key in sorted(merged.keys()):
            path_str, p_id, d_id = merged[key]
            item = self._make_folder_item(path_str, p_id, d_id)
            self._folder_list.addItem(item)
            row = self._folder_rows.get(os.path.normcase(path_str))
            if isinstance(row, QWidget):
                self._folder_list.setItemWidget(item, row)

        if hasattr(self, "_watched_title"):
            self._watched_title.setText(f"Watched Folders ({len(merged)})")
        else:
            for child in self.findChildren(QLabel):
                if child.objectName() == "WatchedFoldersTitle":
                    child.setText(f"Watched Folders ({len(merged)})")
                    break
        self._update_selection_footer()
        self._update_count_labels()

    def _update_count_labels(self) -> None:
        p_status = self.container.pipeline.get_status()
        d_status = self.container.doc_pipeline.get_status()

        photos = p_status.total_indexed_files
        photo_paused = self.container.pipeline.is_paused
        self._btn_pause_photos.setText("Resume" if photo_paused else "Pause")
        n_photo_workers = len(self._active_photo_workers)
        photo_reconciling = bool(getattr(self.container.reconciler, "is_reconciling", False))
        if (
            n_photo_workers > 0
            or photo_reconciling
            or p_status.current_file
            or p_status.queued > 0
            or photo_paused
        ):
            self._photo_count_lbl.setText(
                f"{photos} photo{'s' if photos != 1 else ''} • {p_status.processed} processed"
            )
            if photo_paused:
                self._photo_prog_lbl.setText(f"Paused ({photos} indexed)")
                self._photo_prog_bar.setRange(0, 1)
                self._photo_prog_bar.setValue(0)
            else:
                cur_p = Path(p_status.current_file) if p_status.current_file else None
                folder_name = cur_p.parent.name if cur_p and cur_p.parent.name else "Scanning..."
                cur_name = cur_p.name if cur_p else ""
                file_part = f": {cur_name}" if cur_name else ""
                folder_note = f" • {n_photo_workers} folders" if n_photo_workers > 1 else ""
                self._photo_prog_lbl.setText(f"{folder_name}{file_part} ({photos} indexed{folder_note})")
                self._photo_prog_bar.setRange(0, 0)
            self._photo_prog_wrap.show()
        else:
            self._photo_count_lbl.setText(f"{photos} photo{'s' if photos != 1 else ''}")
            self._photo_prog_wrap.hide()

        docs = d_status.total_docs
        chunks = d_status.total_chunks
        doc_paused = self.container.doc_pipeline.is_paused
        self._btn_pause_docs.setText("Resume" if doc_paused else "Pause")
        n_doc_workers = len(self._active_doc_workers)
        if n_doc_workers > 0 or self._reconcile_worker is not None or d_status.indexing or doc_paused:
            folder_note = f" • {n_doc_workers} folders" if n_doc_workers > 1 else ""
            if d_status.total_to_index > 0:
                self._doc_count_lbl.setText(
                    f"{docs} doc{'s' if docs != 1 else ''} • {chunks} chunks ({d_status.processed}/{d_status.total_to_index})"
                )
                self._doc_prog_bar.setRange(0, d_status.total_to_index)
                self._doc_prog_bar.setValue(min(d_status.processed, d_status.total_to_index))
                if doc_paused:
                    self._doc_prog_lbl.setText(
                        f"Paused ({d_status.processed}/{d_status.total_to_index}) • {chunks} chunks"
                    )
                else:
                    cur_d = Path(d_status.current_file) if d_status.current_file else None
                    folder_name = cur_d.parent.name if cur_d and cur_d.parent.name else "Processing"
                    cur_name = cur_d.name if cur_d else "Processing..."
                    self._doc_prog_lbl.setText(
                        f"{folder_name} ({d_status.processed}/{d_status.total_to_index}): {cur_name} • {chunks} chunks{folder_note}"
                    )
            else:
                self._doc_count_lbl.setText(
                    f"{docs} doc{'s' if docs != 1 else ''} • {chunks} chunks"
                )
                if doc_paused:
                    self._doc_prog_bar.setRange(0, 1)
                    self._doc_prog_bar.setValue(0)
                    self._doc_prog_lbl.setText("Paused")
                else:
                    self._doc_prog_bar.setRange(0, 0)
                    scan_folder = Path(d_status.current_file).name if d_status.current_file else ""
                    scan_label = f"Scanning {scan_folder}..." if scan_folder else "Scanning..."
                    self._doc_prog_lbl.setText(f"{scan_label}{folder_note}")
            self._doc_prog_wrap.show()
        else:
            self._doc_count_lbl.setText(
                f"{docs} doc{'s' if docs != 1 else ''} • {chunks} chunks"
            )
            self._doc_prog_wrap.hide()

        any_bg_active = (
            n_photo_workers > 0
            or n_doc_workers > 0
            or self._reconcile_worker is not None
            or bool(d_status.indexing)
            or bool(p_status.current_file)
            or p_status.queued > 0
        )
        if any_bg_active and not self._progress_timer.isActive():
            self._progress_timer.start()
        elif not any_bg_active and self._progress_timer.isActive():
            self._progress_timer.stop()

        self._summary_photos._value_label.setText(str(photos))
        self._summary_docs._value_label.setText(str(docs))
        if (photos, docs) != self._last_live_totals:
            self._last_live_totals = (photos, docs)
            self._refresh_row_counts()
        merged_paths = {
            os.path.normcase(r.path)
            for r in self.container.root_repo.list_roots()
        } | {
            os.path.normcase(r.path)
            for r in self.container.doc_root_repo.list_roots()
        }
        self._summary_roots._value_label.setText(str(len(merged_paths)))
        if self._reconcile_worker is not None:
            self._summary_sync._value_label.setText("Paused" if (photo_paused and doc_paused) else "Re-syncing")
        elif any_bg_active:
            all_active_paused = (
                (n_photo_workers > 0 or bool(p_status.current_file) or p_status.queued > 0)
                and photo_paused
                and not ((n_doc_workers > 0 or bool(d_status.indexing)) and not doc_paused)
            ) or (
                (n_doc_workers > 0 or bool(d_status.indexing))
                and doc_paused
                and not ((n_photo_workers > 0 or bool(p_status.current_file) or p_status.queued > 0) and not photo_paused)
            )
            self._summary_sync._value_label.setText("Paused" if all_active_paused else "Indexing")
        elif self._last_sync_error:
            self._summary_sync._value_label.setText("Error")
        elif self._last_sync_at is not None:
            self._summary_sync._value_label.setText(self._format_sync_time(self._last_sync_at))
        elif photos > 0 or docs > 0:
            self._summary_sync._value_label.setText("Indexed")
        else:
            self._summary_sync._value_label.setText("Never")
        self._refresh_row_statuses()
        self._emit_busy_state()

    def _sync_resync_banner(self) -> None:
        if self._reconcile_worker is None:
            return
        if self.container.pipeline.is_paused and self.container.doc_pipeline.is_paused:
            self._show_banner("Re-syncing paused. Click Resume to continue.")
        else:
            self._show_banner("Re-syncing watched folders in parallel...")

    def _toggle_pause_photos(self) -> None:
        if self.container.pipeline.is_paused:
            self.container.pipeline.resume()
            self.container.db.set_meta("photos_paused", "0")
        else:
            self.container.pipeline.pause()
            self.container.db.set_meta("photos_paused", "1")
        self._sync_resync_banner()
        self._update_count_labels()

    def _toggle_pause_docs(self) -> None:
        if self.container.doc_pipeline.is_paused:
            self.container.doc_pipeline.resume()
            self.container.db.set_meta("docs_paused", "0")
        else:
            self.container.doc_pipeline.pause()
            self.container.db.set_meta("docs_paused", "1")
        self._sync_resync_banner()
        self._update_count_labels()

    def _poll_live_progress(self) -> None:
        cur_counts = (
            len(self.container.root_repo.list_roots()),
            len(self.container.doc_root_repo.list_roots()),
        )
        if cur_counts != self._last_root_counts:
            self.refresh_lists()
        else:
            self._update_count_labels()
        self.counts_changed.emit()

    def _pick_folder(self) -> None:
        was_active = self._progress_timer.isActive()
        if was_active:
            self._progress_timer.stop()
        try:
            folder = QFileDialog.getExistingDirectory(self, "Select Folder to Watch")
        finally:
            if was_active and not self._shutting_down:
                self._progress_timer.start()
        if folder:
            self.enqueue_folders([folder], "both")

    def enqueue_folders(
        self,
        folders: list[str],
        kind: Literal["both", "photos", "docs"] = "both",
    ) -> None:
        """Launch multi-threaded Photo and/or Document workers for all dropped folders simultaneously."""
        if not folders:
            return
        if kind in ("both", "photos") and self.container.pipeline.is_paused:
            self.container.pipeline.resume()
            self.container.db.set_meta("photos_paused", "0")
        if kind in ("both", "docs") and self.container.doc_pipeline.is_paused:
            self.container.doc_pipeline.resume()
            self.container.db.set_meta("docs_paused", "0")
        for folder in folders:
            if kind in ("both", "photos"):
                self._launch_photo_worker(folder)
            if kind in ("both", "docs"):
                self._launch_doc_worker(folder)
        self._update_count_labels()
        self._emit_busy_state()

    def _launch_photo_worker(self, folder: str) -> None:
        norm = os.path.normcase(os.path.normpath(folder))
        self._set_folder_state(folder, "indexing")
        self._root_errors.pop(norm, None)
        self._last_sync_error = None
        worker = make_qt_index_worker(self.container, folder, "photos")
        self._active_photo_workers.add(worker)
        self._active_photo_roots[worker] = norm
        worker.signals.finished.connect(lambda k, s, w=worker: self._on_photo_done(w, k, s))
        worker.signals.failed.connect(lambda err, w=worker: self._on_photo_failed(w, err))
        self._photo_prog_lbl.setText(f"Starting photo index: {Path(folder).name}...")
        self._photo_prog_bar.setRange(0, 0)
        self._photo_prog_wrap.show()
        self._pool.start(worker)

    def _launch_doc_worker(self, folder: str) -> None:
        norm = os.path.normcase(os.path.normpath(folder))
        self._set_folder_state(folder, "indexing")
        self._root_errors.pop(norm, None)
        self._last_sync_error = None
        worker = make_qt_index_worker(self.container, folder, "docs")
        self._active_doc_workers.add(worker)
        self._active_doc_roots[worker] = norm
        worker.signals.finished.connect(lambda k, s, w=worker: self._on_doc_done(w, k, s))
        worker.signals.failed.connect(lambda err, w=worker: self._on_doc_failed(w, err))
        self._doc_prog_lbl.setText(f"Starting document index: {Path(folder).name}...")
        self._doc_prog_bar.setRange(0, 0)
        self._doc_prog_wrap.show()
        self._pool.start(worker)

    def _on_photo_done(self, worker, _kind: str, summary: dict) -> None:
        self._active_photo_workers.discard(worker)
        norm = self._active_photo_roots.pop(worker, None)
        if self._shutting_down:
            return
        if norm:
            self._completed_roots.add(norm)
            self._root_errors.pop(norm, None)
            if not summary.get("cancelled") and not summary.get("failed"):
                if norm not in self._active_doc_roots.values():
                    self._set_folder_state(norm, "indexed")
        self._last_sync_at = datetime.now()
        self._last_sync_error = None
        self.container.monitor.sync_roots()
        indexed = summary.get("indexed", 0)
        skipped = summary.get("skipped", 0)
        self._show_banner(f"Photo indexing complete — {indexed} new, {skipped} unchanged.")
        self.refresh_lists()
        self.counts_changed.emit()
        self._emit_busy_state()

    def _on_photo_failed(self, worker, err: str) -> None:
        self._active_photo_workers.discard(worker)
        norm = self._active_photo_roots.pop(worker, None)
        if self._shutting_down:
            return
        if norm:
            self._root_errors[norm] = err
            self._set_folder_state(norm, "error")
        self._last_sync_error = err
        logger.error("Photo indexing failed: %s", err)
        self.show_error(f"Photo indexing failed: {err}")
        self._update_count_labels()
        self._emit_busy_state()

    def _on_doc_done(self, worker, _kind: str, summary: dict) -> None:
        self._active_doc_workers.discard(worker)
        norm = self._active_doc_roots.pop(worker, None)
        if self._shutting_down:
            return
        indexed = summary.get("indexed", 0)
        skipped = summary.get("skipped", 0)
        failed = summary.get("failed", 0)
        if failed > 0:
            err_msg = f"{failed} file(s) failed to index."
            if norm:
                self._root_errors[norm] = err_msg
            self._last_sync_error = err_msg
            self.show_error(
                f"Document indexing finished with {failed} failed file(s) ({indexed} indexed, {skipped} unchanged)."
            )
        else:
            if norm:
                self._completed_roots.add(norm)
                self._root_errors.pop(norm, None)
                if not summary.get("cancelled") and norm not in self._active_photo_roots.values():
                    self._set_folder_state(norm, "indexed")
            self._last_sync_at = datetime.now()
            self._last_sync_error = None
            self._show_banner(
                f"Document indexing complete — {indexed} indexed, {skipped} unchanged."
            )
        self.refresh_lists()
        self.counts_changed.emit()
        self._emit_busy_state()

    def _on_doc_failed(self, worker, err: str) -> None:
        self._active_doc_workers.discard(worker)
        norm = self._active_doc_roots.pop(worker, None)
        if self._shutting_down:
            return
        if norm:
            self._root_errors[norm] = err
            self._set_folder_state(norm, "error")
        self._last_sync_error = err
        logger.error("Document indexing failed: %s", err)
        self.show_error(f"Document indexing failed: {err}")
        self._update_count_labels()
        self._emit_busy_state()

    def _build_remove_confirmation_dialog(self, folder_names: list[str]) -> ConfirmDialog:
        if len(folder_names) == 1:
            title = "Remove watched folder?"
            message = (
                f'Stop watching "{folder_names[0]}" and remove its photos and documents '
                "from the SmartVault index?\n\n"
                "Your original files on disk will not be deleted or modified."
            )
        else:
            title = f"Remove {len(folder_names)} watched folders?"
            message = (
                f"Stop watching {len(folder_names)} selected folders and remove their photos "
                "and documents from the SmartVault index?\n\n"
                "Your original files on disk will not be deleted or modified."
            )
        return ConfirmDialog(
            title,
            message,
            confirm_text="Remove from Watch",
            cancel_text="Cancel",
            destructive=True,
            parent=self,
        )

    def _confirm_remove_folders(self, folder_names: list[str]) -> bool:
        dlg = self._build_remove_confirmation_dialog(folder_names)
        return dlg.exec() == QDialog.DialogCode.Accepted

    def _remove_selected_folder(self) -> None:
        items = self._folder_list.selectedItems()
        if not items:
            return
        folder_names = [item.text() for item in items]
        if not self._confirm_remove_folders(folder_names):
            return
        to_remove: list[tuple[int | None, int | None, str | None]] = []
        for item in items:
            path_str = item.data(_PATH_ROLE)
            if path_str:
                norm = os.path.normcase(os.path.normpath(str(path_str)))
                self._root_errors.pop(norm, None)
                self._completed_roots.discard(norm)
            ids = item.data(_IDS_ROLE) or (None, None)
            photo_id, doc_id = ids
            if photo_id is not None:
                self.container.pipeline.cancel_root(int(photo_id))
            if doc_id is not None:
                self.container.doc_pipeline.cancel_root(int(doc_id))
            to_remove.append((photo_id, doc_id, str(path_str) if path_str else None))

        bg_active = bool(
            len(to_remove) > 1
            or self._reconcile_worker is not None
            or self._active_photo_workers
            or self._active_doc_workers
            or self.container.doc_pipeline.get_status().indexing
        )

        def _do_purge() -> None:
            for photo_id, doc_id, _p in to_remove:
                if photo_id is not None:
                    self.container.root_repo.remove_root(int(photo_id), purge_files=True)
                    self.container.monitor.sync_roots()
                if doc_id is not None:
                    self.container.doc_pipeline.remove_root(int(doc_id))

        if bg_active:
            # Never block the Qt UI thread on SQLite write lock / watchdog while re-syncing
            for item in items:
                row_idx = self._folder_list.row(item)
                if row_idx >= 0:
                    self._folder_list.takeItem(row_idx)
            self._update_selection_footer()
            self._show_banner("Removing folder(s) from index in background...")

            def _bg_worker() -> None:
                err_msg = ""
                try:
                    _do_purge()
                except Exception as exc:
                    logger.exception("Background folder removal failed")
                    err_msg = str(exc)
                finally:
                    if not self._shutting_down:
                        self._removal_done.emit(len(to_remove), err_msg)

            threading.Thread(target=_bg_worker, name="sfs-remove-folder", daemon=True).start()
        else:
            err_msg = ""
            try:
                _do_purge()
            except Exception as exc:
                logger.exception("Folder removal failed")
                err_msg = str(exc)
            self._on_removal_done(len(to_remove), err_msg)

    def _on_removal_done(self, removed_count: int, error_msg: str = "") -> None:
        if self._shutting_down:
            return
        self.refresh_lists()
        self.counts_changed.emit()
        if error_msg:
            self.show_error(f"Could not finish removing folder(s): {error_msg}")
            return
        self._show_banner(
            f"Removed {removed_count} watched folder{'s' if removed_count != 1 else ''} "
            "from SmartVault (original files on disk were not modified)."
        )

    def reconcile_all(self) -> None:
        if self._reconcile_worker is not None:
            return
        self.container.pipeline.resume()
        self.container.doc_pipeline.resume()
        self.container.db.set_meta("photos_paused", "0")
        self.container.db.set_meta("docs_paused", "0")
        for index in range(self._folder_list.count()):
            path_str = self._folder_list.item(index).data(_PATH_ROLE)
            if path_str:
                self._set_folder_state(str(path_str), "indexing")
        self._last_sync_error = None
        self._root_errors.clear()
        self._btn_resync.setEnabled(False)
        self._show_banner("Re-syncing watched folders in parallel...")
        worker = make_qt_reconcile_worker(self.container)
        self._reconcile_worker = worker
        worker.signals.finished.connect(self._on_reconcile_done)
        worker.signals.failed.connect(self._on_reconcile_failed)
        self._update_count_labels()
        self._emit_busy_state()
        self._pool.start(worker)

    def _on_reconcile_done(self, _summary: dict) -> None:
        self._reconcile_worker = None
        if self._shutting_down:
            return
        self._last_sync_at = datetime.now()
        self._last_sync_error = None
        for index in range(self._folder_list.count()):
            path_str = self._folder_list.item(index).data(_PATH_ROLE)
            if path_str:
                norm = os.path.normcase(os.path.normpath(str(path_str)))
                self._completed_roots.add(norm)
                self._set_folder_state(norm, "indexed")
        self._btn_resync.setEnabled(True)
        self.refresh_lists()
        self.counts_changed.emit()
        self._show_banner("All watched folders are up to date.")
        self._emit_busy_state()

    def _on_reconcile_failed(self, err: str) -> None:
        self._reconcile_worker = None
        if self._shutting_down:
            return
        self._last_sync_error = err
        self._btn_resync.setEnabled(True)
        logger.error("Re-sync failed: %s", err)
        self.show_error(f"Re-sync failed: {err}")
        self._update_count_labels()
        self._emit_busy_state()

    def shutdown(self) -> None:
        """Auto-pause active indexing, stop UI polling, and finish worker activity before DB closes."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._progress_timer.stop()
        was_active = bool(
            self._active_photo_workers
            or self._active_doc_workers
            or self._reconcile_worker is not None
            or self.container.doc_pipeline.get_status().indexing
            or self.container.pipeline.get_status().current_file
            or getattr(self.container.reconciler, "is_reconciling", False)
        )
        if was_active:
            self.container.pipeline.pause()
            self.container.doc_pipeline.pause()
            self.container.db.set_meta("photos_paused", "1")
            self.container.db.set_meta("docs_paused", "1")
            self.container.db.set_meta("auto_paused_on_close", "1")
        shutdown_indexing_workers(self.container)
