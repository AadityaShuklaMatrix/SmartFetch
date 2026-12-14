"""Main resizable SmartVault Desktop Window (shared application shell built on the design system)."""

from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import sys

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from sfs.__version__ import APP_NAME, __version__
from sfs.container import SfsContainer
from sfs.desktop.about_dialog import AboutDialog
from sfs.desktop.onboarding_dialog import SpotlightGuideOverlay
from sfs.desktop.design import (
    COLORS,
    DARK_COLORS,
    SPACE,
    ConfirmDialog,
    EmptyState,
    FeedbackBanner,
    IconButton,
    NavItemButton,
    StatusBadge,
    build_stylesheet,
    detect_system_theme,
    fluent_icon,
    fluent_pixmap,
    make_app_icon,
)
from sfs.desktop.views.find_view import FindView
from sfs.desktop.views.folders_view import FoldersView
from sfs.desktop.views.home_view import HomeView
from sfs.desktop.views.settings_view import SettingsView
from sfs.desktop.design.tokens import load_bundled_ui_fonts, resolve_ui_font_family
from sfs.desktop.workers import IdleModelManager

logger = logging.getLogger(__name__)

_PAGE_TITLES: dict[str, str] = {
    "home": "Home",
    "collections": "Collections",
    "folders": "Folder Watch",
    "settings": "Settings",
}

# Clean 4-item sidebar navigation (no cluttered section headers)
_NAV_LAYOUT: list[tuple[str, str, str] | str] = [
    ("home", "Home", "home"),
    ("collections", "Collections", "collections"),
    ("folders", "Folder Watch", "folder_watch"),
    ("settings", "Settings", "settings"),
]

SIDEBAR_WIDTH = 224
SIDEBAR_COMPACT_WIDTH = 64
COMPACT_BREAKPOINT = 1000
FEEDBACK_TIMEOUT_MS = 5000

_WM_NCHITTEST = 0x0084
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17
_RESIZE_BORDER_PX = 6

if sys.platform == "win32":
    from ctypes import wintypes as _wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetWindowRect.argtypes = [_wintypes.HWND, ctypes.POINTER(_wintypes.RECT)]
    _user32.GetWindowRect.restype = _wintypes.BOOL
else:
    _wintypes = None
    _user32 = None


class _DraggableBar(QFrame):
    """Top bar / brand header that lets users drag to move and double-click to maximize."""

    def __init__(self, window: SmartVaultWindow, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._win = window

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._win._toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _WinCloseButton(QPushButton):
    """Window close button that switches its X icon to crisp white on red hover."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._normal_color = DARK_COLORS.text_secondary
        self.setObjectName("WinCloseBtn")
        self.setFixedSize(36, 30)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Close")
        self.setAccessibleName("Close window")

    def set_icon_color(self, color: str) -> None:
        self._normal_color = color
        self.setIcon(fluent_icon("win_close", color=color, size=14))

    def enterEvent(self, event) -> None:
        self.setIcon(fluent_icon("win_close", color="#FFFFFF", size=14))
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.setIcon(fluent_icon("win_close", color=self._normal_color, size=14))
        super().leaveEvent(event)


class _PhasePlaceholderView(QWidget):
    """Honest placeholder for views that are not yet available, using the shared EmptyState."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        description: str,
        on_open_folders,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE.xxxl, SPACE.xxxl, SPACE.xxxl, SPACE.xxxl)
        lay.addStretch(1)

        self.empty_state = EmptyState(
            icon_name,
            title,
            description,
            action_text="Open Folder Watch",
        )
        self.empty_state.setMaximumWidth(520)
        self.empty_state.action_clicked.connect(on_open_folders)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.empty_state)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(2)


class SmartVaultWindow(QMainWindow):
    """Standard resizable Windows desktop window for SmartVault (NextGenFS)."""

    def __init__(
        self,
        container: SfsContainer,
        idle_manager: IdleModelManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.container = container
        self.idle_manager = idle_manager
        self._engine_ready = False
        self._engine_error: str | None = None
        self._busy_label: str | None = None
        self._history: list[str] = []
        self._history_idx: int = -1
        self._nav_buttons: dict[str, tuple[NavItemButton, str]] = {}
        self._nav_group_labels: list[QLabel] = []
        self._page_widgets: dict[str, QWidget] = {}
        self._current_key: str = ""
        self._sidebar_compact = False
        self._photo_count = 0
        self._doc_count = 0

        self.setWindowTitle(APP_NAME)
        load_bundled_ui_fonts()
        app = QGuiApplication.instance()
        if app is not None:
            app.setFont(QFont(resolve_ui_font_family()))
        self.setWindowIcon(make_app_icon())
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowSystemMenuHint
        )
        self.setMinimumSize(880, 560)
        self._apply_initial_geometry()
        self.setStyleSheet(build_stylesheet())

        central = QWidget()
        central.setObjectName("MainCentral")
        central.setProperty("maximized", False)
        self._central = central
        self.setCentralWidget(central)

        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # The sidebar stays fixed while the right-hand area swaps between pages.
        root_layout.addWidget(self._build_sidebar())

        # --- Right column: top bar, feedback host, stacked pages ---
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)
        right_col.addWidget(self._build_top_bar())

        feedback_host = QFrame()
        feedback_host.setObjectName("FeedbackHost")
        fh_lay = QVBoxLayout(feedback_host)
        fh_lay.setContentsMargins(SPACE.xxl, SPACE.md, SPACE.xxl, 0)
        fh_lay.setSpacing(0)
        self.feedback_banner = FeedbackBanner(dismissible=True)
        fh_lay.addWidget(self.feedback_banner)
        self._feedback_host = feedback_host
        feedback_host.setVisible(False)
        self.feedback_banner.dismissed.connect(lambda: self._feedback_host.setVisible(False))
        right_col.addWidget(feedback_host)

        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self.clear_feedback)

        self._stack = QStackedWidget()
        right_col.addWidget(self._stack, 1)
        root_layout.addLayout(right_col, 1)

        # --- Pages ---
        self.home_view = HomeView()
        # Pages emit user intent; this shell decides how navigation and cross-page actions work.
        self.home_view.navigate_requested.connect(self.navigate_to)
        self.home_view.search_requested.connect(self._on_search_requested)
        self.home_view.folders_dropped_on_home.connect(self._on_folders_dropped_on_home)

        self.folders_view = FoldersView(self.container)
        self.folders_view.counts_changed.connect(self.refresh_counts)
        self.folders_view.busy_changed.connect(self._on_busy_changed)

        self.find_view = FindView(self.container, self.idle_manager)
        self.find_view.set_embedded_home_mode()
        self.home_view.set_results_view(self.find_view)
        self.home_view.search_intent_changed.connect(
            lambda intent: self.find_view.set_search_intent(intent, trigger_search=False)
        )
        self.find_view.search_busy_changed.connect(self._on_busy_changed)

        self._register_page("home", self.home_view)
        self._register_page("folders", self.folders_view)
        self._register_page(
            "collections",
            _PhasePlaceholderView(
                "collections",
                "Collections — Coming Soon",
                "Smart visual photo collections are coming soon.",
                lambda: self.navigate_to("folders"),
            ),
        )
        self.settings_view = SettingsView(self.container)
        self.settings_view.theme_changed.connect(lambda mode: self.apply_theme(mode, persist=True))
        self.settings_view.ocr_toggled.connect(self._sync_ocr_checkbox_in_folders)
        self.settings_view.guide_requested.connect(self.show_onboarding_dialog)
        self._register_page("settings", self.settings_view)

        self._install_shortcuts()
        self._theme_preference = self.container.db.get_meta("ui_theme") or "system"
        self.apply_theme(self._theme_preference, persist=False)
        try:
            app = QGuiApplication.instance()
            if app is not None:
                app.styleHints().colorSchemeChanged.connect(self._on_system_theme_changed)
        except Exception:
            logger.debug("Could not connect system colorSchemeChanged signal", exc_info=True)

        self.navigate_to("home")
        self.refresh_counts()
        self._apply_responsive_layout(self.width())
        self._maybe_schedule_onboarding()

    # ------------------------------------------------------------------
    # Shell construction
    # ------------------------------------------------------------------

    def _apply_initial_geometry(self) -> None:
        """Open at a comfortable size that never exceeds the available screen area."""
        width, height = 1180, 760
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if avail.width() > 0 and avail.height() > 0:
                width = max(self.minimumWidth(), min(width, int(avail.width() * 0.92)))
                height = max(self.minimumHeight(), min(height, int(avail.height() * 0.92)))
        self.resize(width, height)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setAccessibleName("Main navigation")
        sidebar.setFixedWidth(SIDEBAR_WIDTH)
        self._sidebar = sidebar

        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(SPACE.md, SPACE.lg, SPACE.md, SPACE.lg)
        sb_lay.setSpacing(SPACE.xs)
        self._sidebar_layout = sb_lay

        brand_bar = _DraggableBar(self)
        brand_bar.setStyleSheet("background: transparent; border: none;")
        brand_row = QHBoxLayout(brand_bar)
        brand_row.setContentsMargins(SPACE.sm, 2, SPACE.sm, SPACE.lg)
        brand_row.setSpacing(SPACE.sm + 2)
        brand_icon = QLabel()
        brand_icon.setPixmap(make_app_icon().pixmap(28, 28))
        brand_icon.setAccessibleName(f"{APP_NAME} logo")
        self._brand_title = QLabel(APP_NAME)
        self._brand_title.setObjectName("BrandTitle")
        brand_row.addWidget(brand_icon)
        brand_row.addWidget(self._brand_title)
        brand_row.addStretch(1)
        sb_lay.addWidget(brand_bar)

        self._folders_status_dot: QLabel | None = None
        for entry in _NAV_LAYOUT:
            if isinstance(entry, str):
                sb_lay.addSpacing(SPACE.md)
                group_lbl = QLabel(entry.upper())
                group_lbl.setObjectName("NavGroupLabel")
                sb_lay.addWidget(group_lbl)
                sb_lay.addSpacing(SPACE.xs)
                self._nav_group_labels.append(group_lbl)
                continue
            key, label, icon_name = entry
            btn = NavItemButton(label, icon_name, accessible_name=f"{label} page")
            btn.clicked.connect(lambda _checked=False, k=key: self.navigate_to(k))
            if key == "folders":
                dot = QLabel(btn)
                dot.setObjectName("SidebarStatusDot")
                dot.setFixedSize(8, 8)
                dot.move(SIDEBAR_WIDTH - 46, 16)
                self._folders_status_dot = dot
            sb_lay.addWidget(btn)
            self._nav_buttons[key] = (btn, icon_name)

        sb_lay.addStretch(1)

        # Subtle "Developed by Matrix Software [logo]" credit directly above the index counter
        dev_credit = QFrame()
        dev_credit.setObjectName("DevCreditRow")
        dc_lay = QHBoxLayout(dev_credit)
        dc_lay.setContentsMargins(SPACE.xs, 0, SPACE.xs, SPACE.xs)
        dc_lay.setSpacing(6)
        dc_lbl = QLabel("Developed by Matrix Software")
        dc_lbl.setObjectName("DevCreditLabel")
        dc_logo = QLabel()
        dc_logo.setFixedSize(16, 16)
        dc_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_candidates = [Path(__file__).resolve().parent / "design" / "assets" / "matrix_logo.png"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            logo_candidates.insert(0, Path(meipass) / "sfs" / "desktop" / "design" / "assets" / "matrix_logo.png")
        for logo_path in logo_candidates:
            if logo_path.is_file():
                pix = QPixmap(str(logo_path))
                if not pix.isNull():
                    scaled = pix.scaled(
                        32,
                        32,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    scaled.setDevicePixelRatio(2.0)
                    dc_logo.setPixmap(scaled)
                break
        dc_lay.addWidget(dc_lbl)
        dc_lay.addWidget(dc_logo)
        dc_lay.addStretch(1)
        self._dev_credit = dev_credit
        sb_lay.addWidget(dev_credit)

        # Bottom status & indexed library card matching the reference UI
        meter = QFrame()
        meter.setObjectName("SidebarMeter")
        m_row = QHBoxLayout(meter)
        m_row.setContentsMargins(SPACE.md, SPACE.sm + 2, SPACE.md, SPACE.sm + 2)
        m_row.setSpacing(SPACE.sm + 2)
        self._meter_badge = QLabel()
        self._meter_badge.setObjectName("MeterCheckBadge")
        self._meter_badge.setFixedSize(26, 26)
        self._meter_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._meter_badge.setPixmap(fluent_pixmap("check", color=COLORS.success, size=14))
        m_row.addWidget(self._meter_badge)
        m_text = QVBoxLayout()
        m_text.setContentsMargins(0, 0, 0, 0)
        m_text.setSpacing(1)
        self._meter_title = QLabel("Indexing up to date")
        self._meter_title.setObjectName("MeterTitle")
        self._meter_counts = QLabel("0 photos • 0 docs")
        self._meter_counts.setObjectName("MeterCounts")
        self._meter_counts.setWordWrap(True)
        m_text.addWidget(self._meter_title)
        m_text.addWidget(self._meter_counts)
        m_row.addLayout(m_text, 1)
        self._meter = meter
        sb_lay.addWidget(meter)
        return sidebar

    def _build_top_bar(self) -> QFrame:
        top_bar = _DraggableBar(self)
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(44)
        tb_lay = QHBoxLayout(top_bar)
        tb_lay.setContentsMargins(SPACE.lg, SPACE.xs, SPACE.sm, SPACE.xs)
        tb_lay.setSpacing(SPACE.xs)

        self._btn_back = IconButton("arrow_left", "Back (Alt+Left)", size=32)
        self._btn_back.setAccessibleName("Back")
        self._btn_back.clicked.connect(self.go_back)
        self._btn_fwd = IconButton("arrow_right", "Forward (Alt+Right)", size=32)
        self._btn_fwd.setAccessibleName("Forward")
        self._btn_fwd.clicked.connect(self.go_forward)

        crumb_box = QFrame()
        crumb_box.setObjectName("BreadcrumbBox")
        crumb_box.setStyleSheet("QFrame#BreadcrumbBox { background: transparent; border: none; }")
        crumb_box.setMinimumHeight(32)
        c_lay = QHBoxLayout(crumb_box)
        c_lay.setContentsMargins(SPACE.sm, 0, SPACE.sm, 0)
        c_lay.setSpacing(SPACE.sm)
        root_lbl = QLabel(APP_NAME)
        root_lbl.setObjectName("BreadcrumbRoot")
        chevron = QLabel()
        chevron.setPixmap(fluent_pixmap("arrow_right", color=COLORS.text_secondary, size=12))
        self._crumb_chevron = chevron
        self._crumb_lbl = QLabel("Home")
        self._crumb_lbl.setObjectName("BreadcrumbText")
        self._crumb_lbl.setAccessibleName("Current page")
        c_lay.addWidget(root_lbl)
        c_lay.addWidget(chevron)
        c_lay.addWidget(self._crumb_lbl)
        c_lay.addStretch(1)

        self._status_pill = StatusBadge("Warming up...", state="loading")
        self._theme_btn = QPushButton("")
        self._theme_btn.setObjectName("AboutVersionButton")
        self._theme_btn.setFixedSize(32, 32)
        self._theme_btn.setToolTip("Switch between Light and Dark mode (follows Windows theme by default)")
        self._theme_btn.setAccessibleName("Toggle theme")
        self._theme_btn.clicked.connect(self.toggle_theme)

        self._guide_btn = QPushButton("")
        self._guide_btn.setObjectName("AboutVersionButton")
        self._guide_btn.setFixedSize(32, 32)
        self._guide_btn.setToolTip(f"Open {APP_NAME} Visual Guide")
        self._guide_btn.setAccessibleName("Open tutorial guide")
        self._guide_btn.clicked.connect(self.show_onboarding_dialog)

        self._about_btn = QPushButton(f"v{__version__}")
        self._about_btn.setObjectName("AboutVersionButton")
        self._about_btn.setFixedHeight(32)
        self._about_btn.setToolTip(f"About {APP_NAME}, Logs & Updates")
        self._about_btn.setAccessibleName(f"About {APP_NAME}")
        self._about_btn.clicked.connect(self.show_about_dialog)

        # Unified native-style window controls (Minimize / Maximize-Restore / Close)
        win_divider = QFrame()
        win_divider.setObjectName("TopBarDivider")
        win_divider.setFixedHeight(22)

        self._btn_minimize = QPushButton("")
        self._btn_minimize.setProperty("class", "winCtrlBtn")
        self._btn_minimize.setFixedSize(36, 30)
        self._btn_minimize.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_minimize.setToolTip("Minimize")
        self._btn_minimize.setAccessibleName("Minimize window")
        self._btn_minimize.clicked.connect(self.showMinimized)

        self._btn_maximize = QPushButton("")
        self._btn_maximize.setProperty("class", "winCtrlBtn")
        self._btn_maximize.setFixedSize(36, 30)
        self._btn_maximize.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_maximize.setToolTip("Maximize")
        self._btn_maximize.setAccessibleName("Maximize window")
        self._btn_maximize.clicked.connect(self._toggle_maximize)

        self._btn_close = _WinCloseButton()
        self._btn_close.clicked.connect(self.close)

        tb_lay.addWidget(self._btn_back)
        tb_lay.addWidget(self._btn_fwd)
        tb_lay.addSpacing(SPACE.xs)
        tb_lay.addWidget(crumb_box, 1)
        tb_lay.addSpacing(SPACE.sm)
        tb_lay.addWidget(self._status_pill)
        tb_lay.addWidget(self._theme_btn)
        tb_lay.addWidget(self._guide_btn)
        tb_lay.addWidget(self._about_btn)
        tb_lay.addSpacing(SPACE.xs)
        tb_lay.addWidget(win_divider)
        tb_lay.addWidget(self._btn_minimize)
        tb_lay.addWidget(self._btn_maximize)
        tb_lay.addWidget(self._btn_close)
        return top_bar

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _update_window_ctrl_icons(self) -> None:
        resolved = getattr(self, "_resolved_theme", "dark")
        c = DARK_COLORS if resolved == "dark" else COLORS
        self._btn_minimize.setIcon(fluent_icon("win_minimize", color=c.text_secondary, size=14))
        is_max = self.isMaximized()
        self._btn_maximize.setIcon(
            fluent_icon("win_restore" if is_max else "win_maximize", color=c.text_secondary, size=14)
        )
        self._btn_maximize.setToolTip("Restore" if is_max else "Maximize")
        self._btn_maximize.setAccessibleName("Restore window" if is_max else "Maximize window")
        self._btn_close.set_icon_color(c.text_secondary)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            is_max = self.isMaximized()
            if hasattr(self, "_central"):
                self._central.setProperty("maximized", is_max)
                self._central.style().unpolish(self._central)
                self._central.style().polish(self._central)
            if hasattr(self, "_btn_maximize"):
                self._update_window_ctrl_icons()

    def nativeEvent(self, eventType, message):
        """Enable smooth native Windows edge/corner resizing on the frameless window."""
        if (
            _user32 is not None
            and _wintypes is not None
            and not self.isMaximized()
            and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        ):
            try:
                msg = _wintypes.MSG.from_address(int(message))
                if msg.message == _WM_NCHITTEST:
                    rect = _wintypes.RECT()
                    if _user32.GetWindowRect(msg.hWnd, ctypes.byref(rect)):
                        x = ctypes.c_short(msg.lParam & 0xFFFF).value
                        y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                        border = max(_RESIZE_BORDER_PX, int(_RESIZE_BORDER_PX * self.devicePixelRatioF()))
                        left = x < rect.left + border
                        right = x >= rect.right - border
                        top = y < rect.top + border
                        bottom = y >= rect.bottom - border
                        if top and left:
                            return True, _HTTOPLEFT
                        if top and right:
                            return True, _HTTOPRIGHT
                        if bottom and left:
                            return True, _HTBOTTOMLEFT
                        if bottom and right:
                            return True, _HTBOTTOMRIGHT
                        if left:
                            return True, _HTLEFT
                        if right:
                            return True, _HTRIGHT
                        if top:
                            return True, _HTTOP
                        if bottom:
                            return True, _HTBOTTOM
            except Exception:
                logger.debug("nativeEvent hit-test skipped", exc_info=True)
        return super().nativeEvent(eventType, message)

    def apply_theme(self, mode: str = "system", *, persist: bool = True) -> str:
        """Apply 'system', 'light', or 'dark' theme and return the resolved theme name."""
        self._theme_preference = mode if mode in ("system", "light", "dark") else "system"
        resolved = detect_system_theme() if self._theme_preference == "system" else self._theme_preference
        self._resolved_theme = resolved
        self.setStyleSheet(build_stylesheet(resolved))
        c = DARK_COLORS if resolved == "dark" else COLORS
        btn_style = (
            f"QPushButton#AboutVersionButton {{"
            f" background: {c.surface}; color: {c.text_secondary};"
            f" border: 1px solid {c.border}; border-radius: 8px;"
            f" padding: 0 10px; font-weight: 600; font-size: 12px; }}"
            f"QPushButton#AboutVersionButton:hover {{"
            f" background: {c.hover}; color: {c.text_primary}; }}"
        )
        for btn in (self._theme_btn, self._guide_btn, self._about_btn):
            btn.setStyleSheet(btn_style)
        self._theme_btn.setIcon(fluent_icon("moon" if resolved == "light" else "sun", color=c.text_secondary, size=16))
        self._guide_btn.setIcon(fluent_icon("help_circle", color=c.text_secondary, size=16))
        self._meter_badge.setPixmap(fluent_pixmap("check", color=c.success, size=14))
        self._crumb_chevron.setPixmap(fluent_pixmap("arrow_right", color=c.text_secondary, size=12))
        self._btn_back.set_theme(resolved)
        self._btn_fwd.set_theme(resolved)
        for btn, _icon in self._nav_buttons.values():
            btn.set_theme(resolved)
        if hasattr(self, "home_view"):
            self.home_view.apply_theme(resolved)
        if hasattr(self, "find_view") and hasattr(self.find_view, "apply_theme"):
            self.find_view.apply_theme(resolved)
        self._update_window_ctrl_icons()
        if persist:
            self.container.db.set_meta("ui_theme", self._theme_preference)
        if hasattr(self, "settings_view"):
            self.settings_view.sync_from_state()
        return resolved

    def _sync_ocr_checkbox_in_folders(self, checked: bool) -> None:
        if hasattr(self, "folders_view") and hasattr(self.folders_view, "_chk_ocr_images"):
            chk = self.folders_view._chk_ocr_images
            chk.blockSignals(True)
            chk.setChecked(bool(checked))
            chk.blockSignals(False)

    def toggle_theme(self) -> None:
        next_mode = "dark" if getattr(self, "_resolved_theme", "light") == "light" else "light"
        self.apply_theme(next_mode, persist=True)

    def _on_system_theme_changed(self, *_args) -> None:
        if getattr(self, "_theme_preference", "system") == "system":
            self.apply_theme("system", persist=False)

    def _maybe_schedule_onboarding(self) -> None:
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        if self.container.db.get_meta("onboarding_completed") != "1":
            QTimer.singleShot(250, self.show_onboarding_dialog)
            return
        if self.container.db.get_meta("auto_paused_on_close") == "1":
            QTimer.singleShot(300, self.prompt_resume_indexing)

    def prompt_resume_indexing(self) -> bool:
        """Ask the user whether to check for recently added files first and continue paused indexing."""
        self.container.db.set_meta("auto_paused_on_close", "0")
        dlg = ConfirmDialog(
            "Continue Indexing?",
            "Indexing was automatically paused when Smart Fetch closed.\n\n"
            "Would you like to check for recently added files first and continue indexing in the background?",
            confirm_text="Continue Indexing",
            cancel_text="Keep Paused",
            parent=self,
        )
        dlg.setStyleSheet(self.styleSheet())
        if dlg.exec() == ConfirmDialog.DialogCode.Accepted:
            self.folders_view.reconcile_all()
            return True
        return False

    def show_onboarding_dialog(self) -> SpotlightGuideOverlay:
        existing = getattr(self, "_guide_overlay", None)
        if existing is not None and existing.isVisible():
            existing.raise_()
            return existing
        overlay = SpotlightGuideOverlay(self)
        self._guide_overlay = overlay
        overlay.finished.connect(self._on_onboarding_finished)
        overlay.show()
        overlay.raise_()
        return overlay

    def _on_onboarding_finished(self, completed: bool) -> None:
        self._guide_overlay = None
        self.container.db.set_meta("onboarding_completed", "1")
        if completed and not self.container.root_repo.list_roots() and not self.container.doc_root_repo.list_roots():
            self.navigate_to("folders")

    def show_about_dialog(self) -> None:
        dlg = AboutDialog(self.container.settings.data_dir, self)
        dlg.exec()

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Alt+Left"), self, activated=self.go_back)
        QShortcut(QKeySequence("Alt+Right"), self, activated=self.go_forward)
        # Ctrl+1..7 jump straight to each sidebar page
        for idx, key in enumerate(self._nav_buttons.keys(), start=1):
            QShortcut(
                QKeySequence(f"Ctrl+{idx}"),
                self,
                activated=lambda k=key: self.navigate_to(k),
            )

    # ------------------------------------------------------------------
    # Responsive layout
    # ------------------------------------------------------------------

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_layout(event.size().width())

    def _apply_responsive_layout(self, width: int) -> None:
        compact = width < COMPACT_BREAKPOINT
        if compact == self._sidebar_compact and self._sidebar.width() in (
            SIDEBAR_WIDTH,
            SIDEBAR_COMPACT_WIDTH,
        ):
            return
        self._sidebar_compact = compact
        self._sidebar.setFixedWidth(SIDEBAR_COMPACT_WIDTH if compact else SIDEBAR_WIDTH)
        margin = SPACE.sm if compact else SPACE.md
        self._sidebar_layout.setContentsMargins(margin, SPACE.lg, margin, SPACE.lg)
        self._brand_title.setVisible(not compact)
        self._dev_credit.setVisible(not compact)
        self._meter.setVisible(not compact)
        if self._folders_status_dot is not None:
            self._folders_status_dot.setVisible(not compact)
        for lbl in self._nav_group_labels:
            lbl.setVisible(not compact)
        for btn, _icon in self._nav_buttons.values():
            btn.set_compact(compact)

    def is_sidebar_compact(self) -> bool:
        return self._sidebar_compact

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def _register_page(self, key: str, widget: QWidget) -> None:
        self._page_widgets[key] = widget
        self._stack.addWidget(widget)

    def navigate_to(self, key: str, *, record_history: bool = True) -> None:
        # Legacy deep links and shortcuts converge on Home; type filters now live there.
        if key in ("find", "docs", "images"):
            if key == "docs":
                self.find_view.set_mode("documents", trigger_search=bool(self.find_view._search_input.text().strip()))
            elif key == "images":
                self.find_view.set_mode("images", trigger_search=bool(self.find_view._search_input.text().strip()))
            key = "home"
        if key not in self._page_widgets:
            return
        if record_history:
            if self._history_idx < 0 or self._history[self._history_idx] != key:
                self._history = self._history[: self._history_idx + 1]
                self._history.append(key)
                self._history_idx = len(self._history) - 1

        self._current_key = key
        self._stack.setCurrentWidget(self._page_widgets[key])
        title = _PAGE_TITLES.get(key, key.title())
        self._crumb_lbl.setText(title)
        self.setWindowTitle(f"{title} — {APP_NAME}")

        if key == "folders":
            self.folders_view.refresh_lists()
        for nav_key, (btn, _icon) in self._nav_buttons.items():
            btn.set_active(nav_key == key)

        self._btn_back.setEnabled(self._history_idx > 0)
        self._btn_fwd.setEnabled(self._history_idx < len(self._history) - 1)

    def current_page(self) -> str:
        return self._current_key

    def go_back(self) -> None:
        if self._history_idx > 0:
            self._history_idx -= 1
            self.navigate_to(self._history[self._history_idx], record_history=False)

    def go_forward(self) -> None:
        if self._history_idx < len(self._history) - 1:
            self._history_idx += 1
            self.navigate_to(self._history[self._history_idx], record_history=False)

    def _focus_search(self) -> None:
        if self._current_key != "home":
            self.navigate_to("home")
        self.home_view.focus_search_input()

    def _on_search_requested(self, query: str, intent: str = "filename") -> None:
        q = query.strip()
        self.navigate_to("home")
        if q:
            self.find_view.set_query_and_search(q, intent=intent)
        else:
            self.find_view.clear_search()
            self.home_view.focus_search_input()

    def _on_folders_dropped_on_home(self, folders: list[str]) -> None:
        if not folders:
            return
        self.raise_()
        self.activateWindow()
        self.navigate_to("folders")
        self.folders_view.enqueue_folders(folders, "both")
        n = len(folders)
        self.notify(
            f"Added {n} folder{'s' if n != 1 else ''} to Folder Watch. Indexing has started in the background.",
            tone="success",
        )

    # ------------------------------------------------------------------
    # Application-wide feedback
    # ------------------------------------------------------------------

    def notify(self, message: str, *, tone: str = "info", timeout_ms: int | None = None) -> None:
        """Show consistent app-wide feedback. Errors stay until dismissed; others auto-hide."""
        self.feedback_banner.show_message(message, tone=tone)
        self._feedback_host.setVisible(True)
        self._feedback_timer.stop()
        if tone != "error":
            self._feedback_timer.start(FEEDBACK_TIMEOUT_MS if timeout_ms is None else timeout_ms)

    def clear_feedback(self) -> None:
        self._feedback_timer.stop()
        self.feedback_banner.clear()
        self._feedback_host.setVisible(False)

    def _status_tooltip(self) -> str:
        library = f"{self._photo_count} photos and {self._doc_count} documents indexed."
        if self._engine_error:
            return self._engine_error
        if self._busy_label:
            return f"{self._busy_label} {library}"
        if self._engine_ready:
            return f"Search is ready. {library}"
        return f"Loading search engines... {library}"

    def _set_status(self, state: str, label: str) -> None:
        self._status_pill.set_status(state, label)
        self._status_pill.setToolTip(self._status_tooltip())

    def set_engine_ready(self, ready: bool) -> None:
        self._engine_ready = ready
        self._engine_error = None
        if ready:
            self._set_status("ready", "Ready")
        else:
            self._set_status("loading", "Warming up...")

    def set_engine_error(self, message: str) -> None:
        """Surface startup or background engine failures honestly instead of faking Ready."""
        logger.error("SmartVault engine error: %s", message)
        self._engine_ready = False
        self._engine_error = message
        self._set_status("error", "Error")
        self.folders_view.show_error(message)
        self.notify(message, tone="error")

    def _on_busy_changed(self, busy: bool, label: str) -> None:
        if busy:
            self._busy_label = label
            self._set_status("busy", label)
        else:
            self._busy_label = None
            if self._engine_error:
                self._set_status("error", "Error")
            else:
                self.set_engine_ready(self._engine_ready)

    def refresh_counts(self) -> None:
        self._photo_count = self.container.pipeline.get_status().total_indexed_files
        self._doc_count = self.container.doc_pipeline.get_status().total_docs
        self._meter_counts.setText(f"{self._photo_count:,} photos • {self._doc_count:,} docs")
        self._meter.setToolTip(
            f"{self._photo_count} photos in Visual Photo Search, {self._doc_count} documents in Documents."
        )
        self._status_pill.setToolTip(self._status_tooltip())

    def closeEvent(self, event) -> None:
        self._feedback_timer.stop()
        self.find_view.shutdown()
        self.folders_view.shutdown()
        super().closeEvent(event)
