"""Centralized SmartVault design tokens: typography, colours, spacing, radii, and sizing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication


@dataclass(frozen=True)
class ColorTokens:
    """Monochrome Black / Grey / White light colour tokens."""

    # Brand / interactive (Apple-style Obsidian Black)
    primary: str = "#18181B"
    primary_hover: str = "#27272A"
    primary_pressed: str = "#09090B"
    primary_soft: str = "#EFEFF1"
    primary_border: str = "#A1A1AA"
    primary_disabled: str = "#D4D4D8"
    focus_ring: str = "#18181B"

    # Surfaces
    bg: str = "#FAFAFA"           # Application background
    sidebar: str = "#F4F4F5"      # Navigation rail surface
    surface: str = "#FFFFFF"      # Cards, dialogs, elevated panels
    surface_subtle: str = "#F4F4F5"
    hover: str = "#ECECEF"
    pressed: str = "#E4E4E7"

    # Text
    text_primary: str = "#09090B"
    text_secondary: str = "#71717A"
    text_body_muted: str = "#3F3F46"
    text_on_primary: str = "#FFFFFF"
    text_disabled: str = "#A1A1AA"

    # Borders
    border: str = "#E4E4E7"
    border_strong: str = "#D4D4D8"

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
    """Apple UI typography hierarchy (SF Pro on macOS / bundled Inter optical twin on Windows)."""

    font_stack: str = '"SF Pro Text", "SF Pro Display", "Inter", "Segoe UI Variable Text", "Segoe UI", sans-serif'
    mono_stack: str = '"SF Mono", "Cascadia Mono", "Consolas", monospace'

    page_title: TypeStyle = TypeStyle(size_px=28, weight=600, line_height_px=34)
    section_heading: TypeStyle = TypeStyle(size_px=17, weight=600, line_height_px=22)
    card_heading: TypeStyle = TypeStyle(size_px=15, weight=600, line_height_px=21)
    body: TypeStyle = TypeStyle(size_px=14, weight=400, line_height_px=20)
    supporting: TypeStyle = TypeStyle(size_px=12, weight=400, line_height_px=17)
    button: TypeStyle = TypeStyle(size_px=13, weight=500, line_height_px=19)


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
    primary="#F4F4F5",
    primary_hover="#FFFFFF",
    primary_pressed="#D4D4D8",
    primary_soft="#1F1F24",
    primary_border="#52525B",
    primary_disabled="#3F3F46",
    focus_ring="#E4E4E7",
    bg="#09090B",
    sidebar="#0E0E11",
    surface="#141417",
    surface_subtle="#1B1B1F",
    hover="#222227",
    pressed="#2C2C33",
    text_primary="#FAFAFA",
    text_secondary="#A1A1AA",
    text_body_muted="#D4D4D8",
    text_on_primary="#09090B",
    text_disabled="#63636B",
    border="#26262B",
    border_strong="#383840",
    success="#22C55E",
    success_soft="#0F2417",
    success_border="#1E4D30",
    warning="#FBBF24",
    warning_soft="#261E0A",
    warning_border="#5C4412",
    error="#F87171",
    error_text="#FCA5A5",
    error_soft="#2D1214",
    error_border="#6B2024",
)

_FONTS_LOADED = False


def load_bundled_ui_fonts() -> None:
    """Register bundled SF Pro Text / UI fonts with Qt once a QGuiApplication exists."""
    global _FONTS_LOADED
    if _FONTS_LOADED or QGuiApplication.instance() is None:
        return
    try:
        candidates: list[Path] = [Path(__file__).resolve().parent / "fonts"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.insert(0, Path(meipass) / "sfs" / "desktop" / "design" / "fonts")
        for font_dir in candidates:
            if font_dir.is_dir():
                for ext in ("*.otf", "*.ttf"):
                    for font_file in sorted(font_dir.glob(ext)):
                        QFontDatabase.addApplicationFont(str(font_file))
                _FONTS_LOADED = True
                return
    except Exception:
        pass


def resolve_ui_font_family() -> str:
    """Return SF Pro Text / Display if available, falling back to Segoe UI."""
    if QGuiApplication.instance() is None:
        return "SF Pro Text"
    load_bundled_ui_fonts()
    try:
        families = set(QFontDatabase.families())
        for candidate in ("SF Pro Text", "SF Pro Display", "Segoe UI Variable Text", "Segoe UI"):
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
