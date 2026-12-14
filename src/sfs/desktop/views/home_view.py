"""Home screen view matching the clean Windows File Explorer SmartVault reference."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from sfs.desktop.design import COLORS, DARK_COLORS, fluent_icon, fluent_pixmap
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
        self._resolved_theme = "light"
        self._intent_icons: dict[str, str] = {"filename": "document", "content": "image"}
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
        layout.setContentsMargins(24, 16, 24, 20)
        layout.setSpacing(12)

        # Clean Apple-style monochrome hero header
        hdr = QVBoxLayout()
        hdr.setSpacing(4)
        title = QLabel("Find your files instantly.")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Search across your files using everyday language.")
        subtitle.setObjectName("PageSubtitle")
        hdr.addWidget(title)
        hdr.addWidget(subtitle)
        layout.addLayout(hdr)

        # Unified rounded search bar (left search icon + input + clear X + embedded teal Search button)
        search_bar = QFrame()
        search_bar.setObjectName("UnifiedSearchBar")
        search_row = QHBoxLayout(search_bar)
        search_row.setContentsMargins(12, 6, 6, 6)
        search_row.setSpacing(8)

        search_icon = QLabel()
        search_icon.setPixmap(fluent_pixmap("search", size=18))
        search_icon.setFixedSize(20, 20)
        self._search_icon_lbl = search_icon
        search_row.addWidget(search_icon)

        self._search_input = QLineEdit()
        self._search_input.setObjectName("UnifiedSearchInput")
        self._search_input.setPlaceholderText("Search by filename or what was in the file…")
        self._search_input.setAccessibleName("Search files")
        self._search_input.textChanged.connect(self._on_search_text_changed)
        self._search_input.returnPressed.connect(self.submit_search)
        search_row.addWidget(self._search_input, 1)

        self._btn_clear = QPushButton("")
        self._btn_clear.setObjectName("SearchClearBtn")
        self._btn_clear.setIcon(fluent_icon("x_close", size=14))
        self._btn_clear.setFixedSize(26, 26)
        self._btn_clear.setToolTip("Clear search")
        self._btn_clear.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_clear.clicked.connect(self._search_input.clear)
        self._btn_clear.hide()
        search_row.addWidget(self._btn_clear)

        search_button = QPushButton("Search")
        search_button.setProperty("class", "primaryBtn")
        search_button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        search_button.clicked.connect(self.submit_search)
        search_row.addWidget(search_button)
        layout.addWidget(search_bar)

        intent_row = QHBoxLayout()
        intent_row.setSpacing(8)
        intent_label = QLabel("I remember:")
        intent_label.setObjectName("SearchIntentLabel")
        intent_row.addWidget(intent_label)
        self._intent_group = QButtonGroup(self)
        self._intent_group.setExclusive(True)
        self._intent_buttons: dict[str, QPushButton] = {}
        for value, label, icon_name in (
            ("filename", "Filename", "document"),
            ("content", "What was in the file", "image"),
        ):
            button = QPushButton(label)
            button.setIcon(fluent_icon(icon_name, size=14))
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

        # Slim Quick Index bar matching the reference UI
        self._drop_zone = FolderDropZone(
            "Quick Index",
            "Drag and drop folders here to index them",
            compact=True,
        )
        self._drop_zone.setObjectName("QuickIndexBar")
        self._drop_zone.setFixedHeight(58)
        self._drop_zone.folders_dropped.connect(self.folders_dropped_on_home.emit)
        layout.addWidget(self._drop_zone)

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
        self.apply_theme(self._resolved_theme)
        self.search_intent_changed.emit(intent)
        if self._search_input.text().strip():
            self.submit_search()

    def submit_search(self) -> None:
        self._search_debounce.stop()
        self.search_requested.emit(self._search_input.text(), self._search_intent)

    def _on_search_text_changed(self, text: str) -> None:
        self._btn_clear.setVisible(bool(text))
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

    def apply_theme(self, resolved: str) -> None:
        self._resolved_theme = "dark" if resolved == "dark" else "light"
        c = DARK_COLORS if self._resolved_theme == "dark" else COLORS
        self._search_icon_lbl.setPixmap(fluent_pixmap("search", color=c.text_secondary, size=18))
        self._btn_clear.setIcon(fluent_icon("x_close", color=c.text_secondary, size=14))
        for value, btn in self._intent_buttons.items():
            icon_name = self._intent_icons.get(value, "document")
            icon_col = c.primary if value == self._search_intent else c.text_secondary
            btn.setIcon(fluent_icon(icon_name, color=icon_col, size=14))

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
