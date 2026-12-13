"""Centralized SmartVault design tokens: typography, colours, spacing, radii, and sizing."""

from __future__ import annotations

from dataclasses import dataclass
import sys
from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication


@dataclass(frozen=True)
class ColorTokens:
    """Reusable Fluent 2 / Linear-inspired light colour tokens (zero purple)."""

    # Brand / interactive
    primary: str = "#2563EB"
    primary_hover: str = "#1D4ED8"
    primary_pressed: str = "#1E40AF"
    primary_soft: str = "#EFF6FF"
    primary_border: str = "#BFDBFE"
    primary_disabled: str = "#93C5FD"
    focus_ring: str = "#2563EB"

    # Surfaces
    bg: str = "#F8FAFC"           # Application background
    sidebar: str = "#F1F5F9"      # Navigation rail surface
    surface: str = "#FFFFFF"      # Cards, dialogs, elevated panels
    surface_subtle: str = "#F8FAFC"
    hover: str = "#F1F5F9"
    pressed: str = "#E2E8F0"

    # Text
    text_primary: str = "#111827"
    text_secondary: str = "#64748B"
    text_body_muted: str = "#475569"
    text_on_primary: str = "#FFFFFF"
    text_disabled: str = "#94A3B8"

    # Borders
    border: str = "#E2E8F0"
    border_strong: str = "#CBD5E1"

    # Semantic status
    success: str = "#15803D"
    success_soft: str = "#F0FDF4"
    success_border: str = "#BBF7D0"

    warning: str = "#B45309"
    warning_soft: str = "#FFFBEB"
    warning_border: str = "#FDE68A"

    error: str = "#DC2626"
    error_text: str = "#B91C1C"   # >= 6.0:1 on error_soft for WCAG AA
    error_soft: str = "#FEF2F2"
    error_border: str = "#FECACA"


@dataclass(frozen=True)
class TypeStyle:
    size_px: int
    weight: int  # CSS / QSS numeric weight (400 Regular, 500 Medium, 600 Semibold)
    line_height_px: int


@dataclass(frozen=True)
class TypographyTokens:
    """Segoe UI Variable typography hierarchy."""

    font_stack: str = '"Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", sans-serif'
    mono_stack: str = '"Cascadia Mono", "Consolas", monospace'

    page_title: TypeStyle = TypeStyle(size_px=28, weight=600, line_height_px=36)
    section_heading: TypeStyle = TypeStyle(size_px=18, weight=600, line_height_px=24)
    card_heading: TypeStyle = TypeStyle(size_px=15, weight=600, line_height_px=22)
    body: TypeStyle = TypeStyle(size_px=14, weight=400, line_height_px=20)
    supporting: TypeStyle = TypeStyle(size_px=12, weight=400, line_height_px=18)
    button: TypeStyle = TypeStyle(size_px=14, weight=500, line_height_px=20)


@dataclass(frozen=True)
class SpacingTokens:
    """4 px base spacing scale."""

    xs: int = 4
    sm: int = 8
    md: int = 12
    lg: int = 16
    xl: int = 20
    xxl: int = 24
    xxxl: int = 32


@dataclass(frozen=True)
class RadiusTokens:
    sm: int = 6
    md: int = 8
    card: int = 12
    pill: int = 999


@dataclass(frozen=True)
class DimensionTokens:
    """Consistent interactive target and icon sizes."""

    button_height: int = 38
    search_height: int = 42
    nav_item_height: int = 40
    min_target: int = 40

    icon_sidebar: int = 20
    icon_button: int = 16
    icon_card: int = 24
    icon_empty: int = 36


COLORS = ColorTokens()
TYPOGRAPHY = TypographyTokens()
SPACE = SpacingTokens()
RADIUS = RadiusTokens()
DIMS = DimensionTokens()


def detect_system_theme() -> Literal["light", "dark"]:
    """Detect Windows light/dark app theme via Registry, falling back to Qt styleHints."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) != 0 else "dark"
        except Exception:
            pass
    try:
        app = QGuiApplication.instance()
        if app is not None and app.styleHints().colorScheme() == Qt.ColorScheme.Dark:
            return "dark"
    except Exception:
        pass
    return "light"


DARK_COLORS = ColorTokens(
    primary="#3B82F6",
    primary_hover="#60A5FA",
    primary_pressed="#2563EB",
    primary_soft="#172554",
    primary_border="#1D4ED8",
    primary_disabled="#1E3A8A",
    focus_ring="#60A5FA",
    bg="#0B1120",
    sidebar="#0F172A",
    surface="#111827",
    surface_subtle="#1E293B",
    hover="#1E293B",
    pressed="#334155",
    text_primary="#F8FAFC",
    text_secondary="#94A3B8",
    text_body_muted="#CBD5E1",
    text_on_primary="#FFFFFF",
    text_disabled="#64748B",
    border="#1E293B",
    border_strong="#334155",
    success="#4ADE80",
    success_soft="#052E16",
    success_border="#166534",
    warning="#FBBF24",
    warning_soft="#451A03",
    warning_border="#92400E",
    error="#F87171",
    error_text="#FCA5A5",
    error_soft="#450A0A",
    error_border="#991B1B",
)


def resolve_ui_font_family() -> str:
    """Return the best available Windows UI font (Segoe UI Variable on Win11, fallback Segoe UI)."""
    try:
        families = set(QFontDatabase.families())
        for candidate in ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"):
            if candidate in families:
                return candidate
    except Exception:
        pass
    return "Segoe UI"


def make_font(style: TypeStyle, *, family: str | None = None) -> QFont:
    """Create a QFont from a TypeStyle token."""
    font = QFont(family or resolve_ui_font_family())
    font.setPixelSize(style.size_px)
    if style.weight >= 600:
        font.setWeight(QFont.Weight.DemiBold)
    elif style.weight >= 500:
        font.setWeight(QFont.Weight.Medium)
    else:
        font.setWeight(QFont.Weight.Normal)
    return font


def relative_luminance(hex_color: str) -> float:
    """WCAG 2.2 relative luminance for a #RRGGBB hex string."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _linearize(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _linearize(r) + 0.7152 * _linearize(g) + 0.0722 * _linearize(b)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Return WCAG 2.2 contrast ratio between foreground and background hex colours."""
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)
