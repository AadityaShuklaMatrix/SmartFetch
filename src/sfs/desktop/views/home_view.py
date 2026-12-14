"""Home screen view matching the clean Windows File Explorer SmartVault reference."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from sfs.__version__ import APP_MOTTO, APP_NAME
from sfs.desktop.drag_drop import FolderDropZone, extract_dropped_folders

class HomeView(QWidget):
    """Home screen with primary search, live results, and folder drop zone."""

    # Signals keep this page independent: the main window handles navigation and app-wide actions.
    navigate_requested = Signal(str)
    search_requested = Signal(str, str)
    search_intent_changed = Signal(str)
    folders_dropped_on_home = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._search_intent = "content"
        self._results_view: QWidget | None = None
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(260)
        self._search_debounce.timeout.connect(self.submit_search)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # Put the page content inside a scroll area so it still fits in a shorter window.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._page_scroll = scroll
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 14, 20, 4)
        layout.setSpacing(12)

        # Header
        hdr = QVBoxLayout()
        hdr.setSpacing(4)
        title = QLabel(f"Welcome to {APP_NAME}")
        title.setObjectName("PageTitle")
        subtitle = QLabel(APP_MOTTO)
        subtitle.setObjectName("PageSubtitle")
        hdr.addWidget(title)
        hdr.addWidget(subtitle)
        layout.addLayout(hdr)

        # Primary search replaces the old navigation cards on Home.
        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self._search_input = QLineEdit()
        self._search_input.setObjectName("FindSearchInput")
        self._search_input.setPlaceholderText("Search by filename or what was in the file…")
        self._search_input.setAccessibleName("Search files")
        self._search_input.textChanged.connect(self._on_search_text_changed)
        self._search_input.returnPressed.connect(self.submit_search)
        search_row.addWidget(self._search_input, 1)

        search_button = QPushButton("Search")
        search_button.setProperty("class", "primaryBtn")
        search_button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        search_button.clicked.connect(self.submit_search)
        search_row.addWidget(search_button)
        layout.addLayout(search_row)

        intent_row = QHBoxLayout()
        intent_row.setSpacing(8)
        intent_label = QLabel("I remember:")
        intent_label.setObjectName("SearchIntentLabel")
        intent_row.addWidget(intent_label)
        self._intent_group = QButtonGroup(self)
        self._intent_group.setExclusive(True)
        self._intent_buttons: dict[str, QPushButton] = {}
        for value, label in (("filename", "Filename"), ("content", "What was in the file")):
            button = QPushButton(label)
            button.setProperty("class", "searchIntentBtn")
            button.setProperty("active", value == self._search_intent)
            button.setCheckable(True)
            button.setChecked(value == self._search_intent)
            button.setAccessibleName(f"Search by {label.lower()}")
            button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            button.clicked.connect(lambda _checked=False, intent=value: self.set_search_intent(intent))
            self._intent_group.addButton(button)
            self._intent_buttons[value] = button
            intent_row.addWidget(button)
        intent_row.addStretch(1)
        layout.addLayout(intent_row)

        self._results_slot = QVBoxLayout()
        self._results_slot.setContentsMargins(0, 0, 0, 0)
        self._results_slot.setSpacing(0)
        layout.addLayout(self._results_slot, 1)

        # Quick Drag-and-Drop Strip
        drop_wrap = QVBoxLayout()
        drop_wrap.setSpacing(8)
        drop_hdr = QLabel("Quick Index — Drag & Drop Folders")
        drop_hdr.setObjectName("SectionHeading")
        drop_wrap.addWidget(drop_hdr)

        self._drop_zone = FolderDropZone(
            "Drop one or more folders from Windows Explorer here to watch & index",
            "Images are indexed for Visual Search and documents for OCR & text automatically in parallel.",
        )
        self._drop_zone.folders_dropped.connect(self.folders_dropped_on_home.emit)
        drop_wrap.addWidget(self._drop_zone)
        layout.addLayout(drop_wrap)

    def set_search_intent(self, intent: str) -> None:
        if intent not in self._intent_buttons:
            return
        self._search_intent = intent
        for value, button in self._intent_buttons.items():
            active = value == intent
            button.setChecked(active)
            button.setProperty("active", active)
            button.style().unpolish(button)
            button.style().polish(button)
        self.search_intent_changed.emit(intent)
        if self._search_input.text().strip():
            self.submit_search()

    def submit_search(self) -> None:
        self._search_debounce.stop()
        self.search_requested.emit(self._search_input.text(), self._search_intent)

    def _on_search_text_changed(self, text: str) -> None:
        if text.strip():
            self._search_debounce.start()
        else:
            self._search_debounce.stop()
            self.submit_search()

    def set_results_view(self, view: QWidget) -> None:
        if self._results_view is not None:
            self._results_slot.removeWidget(self._results_view)
            self._results_view.setParent(None)
        self._results_view = view
        view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        view.setMinimumHeight(320)
        self._results_slot.addWidget(view, 1)

    def focus_search_input(self) -> None:
        self._search_input.setFocus()
        self._search_input.selectAll()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if extract_dropped_folders(event.mimeData()):
            self._drop_zone.setProperty("dragActive", True)
            self._drop_zone.style().unpolish(self._drop_zone)
            self._drop_zone.style().polish(self._drop_zone)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if extract_dropped_folders(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drop_zone.setProperty("dragActive", False)
        self._drop_zone.style().unpolish(self._drop_zone)
        self._drop_zone.style().polish(self._drop_zone)
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._drop_zone.setProperty("dragActive", False)
        self._drop_zone.style().unpolish(self._drop_zone)
        self._drop_zone.style().polish(self._drop_zone)
        folders = extract_dropped_folders(event.mimeData())
        if folders:
            event.acceptProposedAction()
            # Defer via singleShot(0) so Windows Explorer OLE DoDragDrop never freezes
            QTimer.singleShot(0, lambda paths=folders: self.folders_dropped_on_home.emit(paths))
        else:
            event.ignore()
