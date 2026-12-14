"""Reusable, accessible SmartVault UI components built on the Phase 1 design system."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from sfs.desktop.design.icons import fluent_icon, fluent_pixmap
from sfs.desktop.design.tokens import COLORS, DARK_COLORS, DIMS, SPACE


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


def apply_tooltip(widget: QWidget, text: str) -> None:
    """Attach a consistent tooltip and accessible description to any widget."""
    widget.setToolTip(text)
    if not widget.accessibleDescription():
        widget.setAccessibleDescription(text)


# ---------------------------------------------------------------------------
# Buttons
# ---------------------------------------------------------------------------


class _BaseActionButton(QPushButton):
    """Shared accessible button base with loading state and Fluent icon support."""

    def __init__(
        self,
        text: str,
        *,
        css_class: str,
        icon_name: str | None = None,
        icon_color: str = COLORS.text_primary,
        accessible_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._base_text = text
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._loading = False
        self.setProperty("class", css_class)
        self.setMinimumHeight(DIMS.button_height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(accessible_name or text)
        if icon_name:
            self.setIcon(fluent_icon(icon_name, color=icon_color, size=DIMS.icon_button))
            self.setIconSize(QSize(DIMS.icon_button, DIMS.icon_button))

    def set_loading(self, loading: bool, loading_text: str | None = None) -> None:
        """Toggle a non-clickable loading state with clear text feedback."""
        self._loading = bool(loading)
        self.setProperty("loading", "true" if self._loading else "false")
        self.setEnabled(not self._loading)
        if self._loading:
            self.setText(loading_text or f"{self._base_text}...")
            self.setIcon(fluent_icon("sync", color=self._icon_color, size=DIMS.icon_button))
        else:
            self.setText(self._base_text)
            if self._icon_name:
                self.setIcon(fluent_icon(self._icon_name, color=self._icon_color, size=DIMS.icon_button))
            else:
                from PySide6.QtGui import QIcon

                self.setIcon(QIcon())
        _repolish(self)


class PrimaryButton(_BaseActionButton):
    def __init__(
        self,
        text: str,
        *,
        icon_name: str | None = None,
        accessible_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            text,
            css_class="primaryBtn",
            icon_name=icon_name,
            icon_color=COLORS.text_on_primary,
            accessible_name=accessible_name,
            parent=parent,
        )


class SecondaryButton(_BaseActionButton):
    def __init__(
        self,
        text: str,
        *,
        icon_name: str | None = None,
        accessible_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            text,
            css_class="secondaryBtn",
            icon_name=icon_name,
            icon_color=COLORS.text_primary,
            accessible_name=accessible_name,
            parent=parent,
        )


class DestructiveButton(_BaseActionButton):
    def __init__(
        self,
        text: str,
        *,
        icon_name: str | None = None,
        accessible_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            text,
            css_class="dangerBtn",
            icon_name=icon_name,
            icon_color=COLORS.error_text,
            accessible_name=accessible_name,
            parent=parent,
        )


class IconButton(QPushButton):
    """Accessible icon-only button that always requires an accessible label."""

    def __init__(
        self,
        icon_name: str,
        accessible_name: str,
        *,
        size: int = 36,
        icon_size: int = DIMS.icon_button,
        icon_color: str = COLORS.text_body_muted,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self.setProperty("class", "iconBtn")
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(accessible_name)
        apply_tooltip(self, accessible_name)
        self.setIcon(fluent_icon(icon_name, color=icon_color, size=icon_size))
        self.setIconSize(QSize(icon_size, icon_size))

    def set_theme(self, resolved: str) -> None:
        c = DARK_COLORS if resolved == "dark" else COLORS
        self.setIcon(fluent_icon(self._icon_name, color=c.text_body_muted, size=self._icon_size))


# ---------------------------------------------------------------------------
# Search Input
# ---------------------------------------------------------------------------


class SearchInput(QLineEdit):
    """42px accessible search input with a built-in Fluent search icon and clear button."""

    def __init__(
        self,
        placeholder: str = "Search files...",
        *,
        accessible_name: str = "Search",
        object_name: str = "DesignSearchInput",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setProperty("class", "searchInput")
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(accessible_name)
        self.setClearButtonEnabled(True)
        self.setMinimumHeight(DIMS.search_height)
        self.addAction(
            fluent_icon("search", color=COLORS.text_secondary, size=DIMS.icon_button),
            QLineEdit.ActionPosition.LeadingPosition,
        )


# ---------------------------------------------------------------------------
# Cards & Panels
# ---------------------------------------------------------------------------


class Card(QFrame):
    """Standard elevated surface card (12px radius, #FFFFFF surface, #E2E8F0 border)."""

    def __init__(
        self,
        *,
        padding: int = SPACE.lg,
        spacing: int = SPACE.md,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("class", "panelCard")
        self.body_layout = QVBoxLayout(self)
        self.body_layout.setContentsMargins(padding, padding, padding, padding)
        self.body_layout.setSpacing(spacing)


# ---------------------------------------------------------------------------
# Sidebar Navigation Item
# ---------------------------------------------------------------------------


class NavItemButton(QPushButton):
    """Consistent 40px sidebar navigation item with 20px Fluent icon and active state."""

    def __init__(
        self,
        label: str,
        icon_name: str,
        *,
        accessible_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(f"  {label}", parent)
        self._label = label
        self._icon_name = icon_name
        self._active = False
        self._compact = False
        self._theme = "light"
        self.setProperty("class", "navBtn")
        self.setProperty("compact", "false")
        self.setProperty("active", "false")
        self.setMinimumHeight(DIMS.nav_item_height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(accessible_name or label)
        self.setIconSize(QSize(DIMS.icon_sidebar, DIMS.icon_sidebar))
        self._sync_icon()

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.setProperty("active", "true" if self._active else "false")
        self.setAccessibleDescription("Current page" if self._active else "")
        self._sync_icon()
        _repolish(self)

    def is_active(self) -> bool:
        return self._active

    def set_compact(self, compact: bool) -> None:
        """Icon-only rail mode for narrow windows (label moves to tooltip + accessible name)."""
        self._compact = bool(compact)
        self.setProperty("compact", "true" if self._compact else "false")
        self.setText("" if self._compact else f"  {self._label}")
        self.setToolTip(self._label if self._compact else "")
        _repolish(self)

    def is_compact(self) -> bool:
        return self._compact

    def label(self) -> str:
        return self._label

    def set_theme(self, resolved: str) -> None:
        self._theme = "dark" if resolved == "dark" else "light"
        self._sync_icon()

    def _sync_icon(self) -> None:
        c = DARK_COLORS if self._theme == "dark" else COLORS
        color = c.primary if self._active else c.text_secondary
        bg = c.primary_soft if self._active else c.sidebar
        self.setIcon(
            fluent_icon(self._icon_name, color=color, size=DIMS.icon_sidebar, bg_fill=bg)
        )


# ---------------------------------------------------------------------------
# Status Indicator (Icon + Text, never colour alone)
# ---------------------------------------------------------------------------


_STATUS_SPECS: dict[str, tuple[str, str]] = {
    "ready": ("check_circle", COLORS.success),
    "success": ("check_circle", COLORS.success),
    "loading": ("sync", COLORS.warning),
    "busy": ("sync", COLORS.primary),
    "warning": ("warning", COLORS.warning),
    "error": ("error_circle", COLORS.error_text),
}


class StatusBadge(QFrame):
    """Accessible application status pill pairing a Fluent icon with text."""

    def __init__(
        self,
        text: str = "Ready",
        state: str = "ready",
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StatusBadge")
        self.setProperty("state", state)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE.md - 2, SPACE.xs + 1, SPACE.md, SPACE.xs + 1)
        layout.setSpacing(SPACE.xs + 2)

        self._icon_label = QLabel()
        self._icon_label.setFixedSize(16, 16)
        self._text_label = QLabel(text)
        self._text_label.setObjectName("StatusBadgeText")
        layout.addWidget(self._icon_label)
        layout.addWidget(self._text_label)

        self._state = state
        self.set_status(state, text)

    def set_status(self, state: str, text: str) -> None:
        self._state = state if state in _STATUS_SPECS else "ready"
        icon_name, icon_color = _STATUS_SPECS[self._state]
        self.setProperty("state", self._state)
        self._text_label.setProperty("state", self._state)
        self._text_label.setText(text)
        self._icon_label.setPixmap(fluent_pixmap(icon_name, color=icon_color, size=14))
        self.setAccessibleName(f"Status: {text}")
        _repolish(self)
        _repolish(self._text_label)

    def text(self) -> str:
        return self._text_label.text()

    def state(self) -> str:
        return self._state


# ---------------------------------------------------------------------------
# Feedback Banner (Success / Info / Warning / Error)
# ---------------------------------------------------------------------------


_BANNER_SPECS: dict[str, tuple[str, str]] = {
    "info": ("info", COLORS.primary),
    "success": ("check_circle", COLORS.success),
    "warning": ("warning", COLORS.warning),
    "error": ("error_circle", COLORS.error_text),
}


class FeedbackBanner(QFrame):
    """Consistent inline feedback banner with Fluent icon, message, and optional dismiss."""

    dismissed = Signal()

    def __init__(
        self,
        *,
        dismissible: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FeedbackBanner")
        self.setProperty("tone", "info")
        self.setVisible(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE.md, SPACE.sm + 2, SPACE.md, SPACE.sm + 2)
        layout.setSpacing(SPACE.sm + 2)

        self._icon_label = QLabel()
        self._icon_label.setFixedSize(18, 18)
        self._message_label = QLabel("")
        self._message_label.setObjectName("FeedbackBannerText")
        self._message_label.setWordWrap(True)
        self._message_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        layout.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self._message_label, 1)

        self._close_btn: IconButton | None = None
        if dismissible:
            self._close_btn = IconButton(
                "close",
                "Dismiss notification",
                size=28,
                icon_size=14,
                icon_color=COLORS.text_secondary,
            )
            self._close_btn.clicked.connect(self._on_dismiss)
            layout.addWidget(self._close_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._tone = "info"

    def show_message(self, message: str, *, tone: str = "info") -> None:
        self._tone = tone if tone in _BANNER_SPECS else "info"
        icon_name, icon_color = _BANNER_SPECS[self._tone]
        self.setProperty("tone", self._tone)
        self._message_label.setProperty("tone", self._tone)
        self._message_label.setText(message)
        self._icon_label.setPixmap(fluent_pixmap(icon_name, color=icon_color, size=18))
        self.setAccessibleName(f"{self._tone.capitalize()}: {message}")
        self.setVisible(True)
        _repolish(self)
        _repolish(self._message_label)

    def clear(self) -> None:
        self.setVisible(False)
        self._message_label.setText("")

    def _on_dismiss(self) -> None:
        self.clear()
        self.dismissed.emit()

    def tone(self) -> str:
        return self._tone

    def message(self) -> str:
        return self._message_label.text()


# ---------------------------------------------------------------------------
# Empty State
# ---------------------------------------------------------------------------


class EmptyState(QFrame):
    """Polished empty state with 36px Fluent icon, heading, description, and optional action."""

    action_clicked = Signal()

    def __init__(
        self,
        icon_name: str,
        title: str,
        description: str,
        *,
        action_text: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyStateCard")
        self.setProperty("class", "emptyState")
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE.xxl, SPACE.xxxl + 8, SPACE.xxl, SPACE.xxxl + 8)
        layout.setSpacing(SPACE.md)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_holder = QLabel()
        icon_holder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_holder.setPixmap(
            fluent_pixmap(icon_name, color=COLORS.text_secondary, size=44)
        )
        layout.addWidget(icon_holder)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("EmptyStateTitle")
        self.title_label.setProperty("class", "cardTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.desc_label = QLabel(description)
        self.desc_label.setObjectName("EmptyStateDesc")
        self.desc_label.setProperty("class", "cardDesc")
        self.desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.desc_label.setWordWrap(True)
        self.desc_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout.addWidget(self.desc_label)

        self.action_button: PrimaryButton | None = None
        if action_text:
            layout.addSpacing(SPACE.xs)
            self.action_button = PrimaryButton(action_text)
            self.action_button.clicked.connect(self.action_clicked.emit)
            layout.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignCenter)

        self.setAccessibleName(title)
        self.setAccessibleDescription(description)


# ---------------------------------------------------------------------------
# Loading Indicator
# ---------------------------------------------------------------------------


class LoadingIndicator(QFrame):
    """Consistent determinate or indeterminate loading indicator with status label."""

    def __init__(self, text: str = "Loading...", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LoadingIndicator")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE.xs + 2)

        self._label = QLabel(text)
        self._label.setProperty("class", "panelProgressText")
        self._bar = QProgressBar()
        self._bar.setProperty("class", "panelProgressBar")
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 0)  # Indeterminate by default

        layout.addWidget(self._label)
        layout.addWidget(self._bar)
        self.setAccessibleName(text)

    def set_progress(self, current: int, total: int, text: str | None = None) -> None:
        if total > 0:
            self._bar.setRange(0, total)
            self._bar.setValue(max(0, min(current, total)))
        else:
            self._bar.setRange(0, 0)
        if text is not None:
            self._label.setText(text)
            self.setAccessibleName(text)

    def text(self) -> str:
        return self._label.text()


# ---------------------------------------------------------------------------
# Accessible Confirmation Dialog
# ---------------------------------------------------------------------------


class ConfirmDialog(QDialog):
    """Themed, keyboard-accessible confirmation dialog (Escape cancels, Enter confirms)."""

    def __init__(
        self,
        title: str,
        message: str,
        *,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        destructive: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ConfirmDialog")
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        self.setAccessibleDescription(message)
        self.setModal(True)
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE.xxl, SPACE.xl, SPACE.xxl, SPACE.xl)
        layout.setSpacing(SPACE.md)

        header = QHBoxLayout()
        header.setSpacing(SPACE.md)
        icon_name = "warning" if destructive else "info"
        icon_color = COLORS.error_text if destructive else COLORS.primary
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(24, 24)
        icon_lbl.setPixmap(fluent_pixmap(icon_name, color=icon_color, size=24))
        title_lbl = QLabel(title)
        title_lbl.setProperty("class", "cardTitle")
        title_lbl.setWordWrap(True)
        header.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
        header.addWidget(title_lbl, 1)
        layout.addLayout(header)

        msg_lbl = QLabel(message)
        msg_lbl.setProperty("class", "bodyText")
        msg_lbl.setWordWrap(True)
        layout.addWidget(msg_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACE.sm)
        btn_row.addStretch(1)

        self.cancel_btn = SecondaryButton(cancel_text)
        self.cancel_btn.clicked.connect(self.reject)
        if destructive:
            self.confirm_btn: _BaseActionButton = DestructiveButton(confirm_text)
        else:
            self.confirm_btn = PrimaryButton(confirm_text)
        self.confirm_btn.setDefault(True)
        self.confirm_btn.clicked.connect(self.accept)

        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.confirm_btn)
        layout.addLayout(btn_row)
