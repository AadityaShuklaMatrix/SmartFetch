"""Fluent UI System Icons (24px Regular style) rendered via QtSvg with HiDPI caching."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from sfs.desktop.design.tokens import COLORS, DIMS

# Consistent 24x24 Fluent 2 Regular vector paths (1.75px rounded strokes, zero emojis)
_ICON_PATHS: dict[str, str] = {
    # Navigation
    "home": (
        '<path d="M3 10.5L12 3l9 7.5"/>'
        '<path d="M5.5 9.5V19a1.5 1.5 0 0 0 1.5 1.5h3.5v-5.5a1.5 1.5 0 0 1 1.5-1.5h0a1.5 1.5 0 0 1 1.5 1.5v5.5H17a1.5 1.5 0 0 0 1.5-1.5V9.5"/>'
    ),
    "search": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="M15.5 15.5L20.5 20.5"/>'
    ),
    "document": (
        '<path d="M6.5 3h7.5L19 8v11.5A1.5 1.5 0 0 1 17.5 21h-11A1.5 1.5 0 0 1 5 19.5v-15A1.5 1.5 0 0 1 6.5 3z"/>'
        '<path d="M14 3v5h5"/>'
        '<path d="M8.5 12h7M8.5 15.5h5"/>'
    ),
    "image": (
        '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/>'
        '<circle cx="8.5" cy="9.5" r="1.5"/>'
        '<path d="M4.5 17.5l4.8-4.8a1.2 1.2 0 0 1 1.7 0l2.2 2.2 2.1-2.1a1.2 1.2 0 0 1 1.7 0l2.5 2.7"/>'
    ),
    "collections": (
        '<rect x="3.5" y="4" width="7" height="7" rx="1.8"/>'
        '<rect x="13.5" y="4" width="7" height="7" rx="1.8"/>'
        '<rect x="3.5" y="13.5" width="7" height="7" rx="1.8"/>'
        '<rect x="13.5" y="13.5" width="7" height="7" rx="1.8"/>'
    ),
    "folder_watch": (
        '<path d="M3 7.5A2 2 0 0 1 5 5.5h4.2l2 2H19a2 2 0 0 1 2 2V13"/>'
        '<path d="M3 9.5v7A2 2 0 0 0 5 18.5h7"/>'
        '<circle cx="16.5" cy="16.5" r="3.2"/>'
        '<path d="M19 19l2 2"/>'
    ),
    "organize": (
        '<path d="M4 7h16M4 12h16M4 17h16"/>'
        '<circle cx="9" cy="7" r="2" fill="{bg}"/>'
        '<circle cx="15" cy="12" r="2" fill="{bg}"/>'
        '<circle cx="11" cy="17" r="2" fill="{bg}"/>'
    ),
    "ocr": (
        '<path d="M4 8V5.5A1.5 1.5 0 0 1 5.5 4H8"/>'
        '<path d="M16 4h2.5A1.5 1.5 0 0 1 20 5.5V8"/>'
        '<path d="M4 16v2.5A1.5 1.5 0 0 0 5.5 20H8"/>'
        '<path d="M16 20h2.5a1.5 1.5 0 0 0 1.5-1.5V16"/>'
        '<path d="M8 10h8M8 14h5.5"/>'
    ),
    # Actions & Navigation Controls
    "arrow_left": (
        '<path d="M15 5l-7 7 7 7"/>'
    ),
    "arrow_right": (
        '<path d="M9 5l7 7-7 7"/>'
    ),
    "folder": (
        '<path d="M3 7.5A2 2 0 0 1 5 5.5h4.2l2 2H19a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-9.5z"/>'
    ),
    "folder_add": (
        '<path d="M3 7.5A2 2 0 0 1 5 5.5h4.2l2 2H19a2 2 0 0 1 2 2v2.5"/>'
        '<path d="M3 9.5v7.5a2 2 0 0 0 2 2h7"/>'
        '<path d="M17.5 14v6M14.5 17h6"/>'
    ),
    "folder_open": (
        '<path d="M3 7.5A2 2 0 0 1 5 5.5h4.2l2 2H18a2 2 0 0 1 2 2v1"/>'
        '<path d="M3 10.5h15.5a1.5 1.5 0 0 1 1.45 1.88l-1.3 5.12A2 2 0 0 1 16.7 19H5a2 2 0 0 1-2-2v-6.5z"/>'
    ),
    "delete": (
        '<path d="M4.5 7h15"/>'
        '<path d="M9.5 4h5"/>'
        '<path d="M6.5 7l1 12.5A1.5 1.5 0 0 0 9 21h6a1.5 1.5 0 0 0 1.5-1.5L17.5 7"/>'
        '<path d="M10 11v6M14 11v6"/>'
    ),
    "refresh": (
        '<path d="M20 12a8 8 0 1 1-2.34-5.66L20 8.5"/>'
        '<path d="M20 4.5v4h-4"/>'
    ),
    "pause": (
        '<rect x="6" y="5" width="4" height="14" rx="1"/>'
        '<rect x="14" y="5" width="4" height="14" rx="1"/>'
    ),
    "play": (
        '<path d="M7 5.5l11.5 6.5L7 18.5V5.5z"/>'
    ),
    "close": (
        '<path d="M6 6l12 12M18 6L6 18"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="11" height="11" rx="2"/>'
        '<path d="M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-8A1.5 1.5 0 0 1 4.5 4h8A1.5 1.5 0 0 1 14 5.5V6"/>'
    ),
    "zoom_in": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="M15.5 15.5L20.5 20.5M10.5 7.5v6M7.5 10.5h6"/>'
    ),
    "zoom_out": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="M15.5 15.5L20.5 20.5M7.5 10.5h6"/>'
    ),
    "list_view": (
        '<path d="M8.5 7h11.5M8.5 12h11.5M8.5 17h11.5"/>'
        '<circle cx="4.5" cy="7" r="1"/>'
        '<circle cx="4.5" cy="12" r="1"/>'
        '<circle cx="4.5" cy="17" r="1"/>'
    ),
    "grid_view": (
        '<rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/>'
        '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/>'
        '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/>'
        '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/>'
    ),
    "filter": (
        '<path d="M4 6h16M7 12h10M10 18h4"/>'
    ),
    "external_open": (
        '<path d="M14 4h6v6"/>'
        '<path d="M20 4l-9 9"/>'
        '<path d="M18 13.5V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4.5"/>'
    ),
    "upload_drop": (
        '<path d="M12 16V5"/>'
        '<path d="M7.5 9.5L12 5l4.5 4.5"/>'
        '<path d="M4 15.5v2A2.5 2.5 0 0 0 6.5 20h11a2.5 2.5 0 0 0 2.5-2.5v-2"/>'
    ),
    # Status & Feedback (always paired with text, never colour alone)
    "check_circle": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M8.5 12.2l2.3 2.3 4.8-5"/>'
    ),
    "warning": (
        '<path d="M10.7 4.2L3.3 17a1.5 1.5 0 0 0 1.3 2.25h14.8a1.5 1.5 0 0 0 1.3-2.25L13.3 4.2a1.5 1.5 0 0 0-2.6 0z"/>'
        '<path d="M12 9.5v4"/>'
        '<circle cx="12" cy="16.2" r="0.8"/>'
    ),
    "error_circle": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M9.2 9.2l5.6 5.6M14.8 9.2l-5.6 5.6"/>'
    ),
    "info": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M12 11v5"/>'
        '<circle cx="12" cy="8.2" r="0.8"/>'
    ),
    "sync": (
        '<path d="M4.5 12a7.5 7.5 0 0 1 13-5.1L19.5 9"/>'
        '<path d="M19.5 5v4h-4"/>'
        '<path d="M19.5 12a7.5 7.5 0 0 1-13 5.1L4.5 15"/>'
        '<path d="M4.5 19v-4h4"/>'
    ),
}

# Friendly aliases for backward compatibility and semantic naming
_ICON_ALIASES: dict[str, str] = {
    "find": "search",
    "docs": "document",
    "images": "image",
    "folders": "folder_watch",
    "back": "arrow_left",
    "forward": "arrow_right",
    "ready": "check_circle",
    "success": "check_circle",
    "error": "error_circle",
    "loading": "sync",
    "busy": "sync",
}


def available_icon_names() -> tuple[str, ...]:
    """Return sorted canonical icon names in the Fluent SVG catalog."""
    return tuple(sorted(_ICON_PATHS.keys()))


def _build_svg(name: str, color: str, bg_fill: str = "#FFFFFF") -> bytes:
    canonical = _ICON_ALIASES.get(name, name)
    body = _ICON_PATHS.get(canonical, _ICON_PATHS["document"]).replace("{bg}", bg_fill)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.75" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    return svg.encode("utf-8")


@lru_cache(maxsize=256)
def fluent_pixmap(
    name: str,
    color: str = COLORS.text_secondary,
    size: int = DIMS.icon_button,
    bg_fill: str = COLORS.surface,
) -> QPixmap:
    """Render a crisp @2x HiDPI QPixmap for a Fluent SVG icon (cached)."""
    dpr = 2
    px_size = max(8, int(size)) * dpr
    pix = QPixmap(px_size, px_size)
    pix.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(_build_svg(name, color, bg_fill=bg_fill)))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, px_size, px_size))
    painter.end()
    pix.setDevicePixelRatio(float(dpr))
    return pix


@lru_cache(maxsize=256)
def fluent_icon(
    name: str,
    color: str = COLORS.text_secondary,
    size: int = DIMS.icon_button,
    bg_fill: str = COLORS.surface,
) -> QIcon:
    """Return a cached Fluent SVG QIcon."""
    return QIcon(fluent_pixmap(name, color=color, size=size, bg_fill=bg_fill))


def make_app_icon() -> QIcon:
    """Return the official Smart Fetch app icon (.ico/.svg), falling back to a vector badge."""
    try:
        from sfs.desktop.platform_win import resolve_app_icon_path

        icon_path = resolve_app_icon_path()
        if icon_path is not None and icon_path.is_file():
            loaded = QIcon(str(icon_path))
            if not loaded.isNull():
                return loaded
    except Exception:
        pass

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(COLORS.primary))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(14, 24, 36, 24, 5, 5)
    p.drawRoundedRect(14, 18, 16, 9, 4, 4)
    p.end()
    return QIcon(pix)


def make_folder_icon(size: int = 36) -> QIcon:
    """Crisp Windows 11-style golden folder icon for watched folder lists."""
    dpr = 2
    px = max(16, int(size)) * dpr
    pix = QPixmap(px, px)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)

    s = float(px)
    p.setBrush(QColor("#EAB308"))
    p.drawRoundedRect(QRectF(s * 0.08, s * 0.18, s * 0.40, s * 0.20), s * 0.07, s * 0.07)
    p.drawRoundedRect(QRectF(s * 0.08, s * 0.26, s * 0.84, s * 0.56), s * 0.10, s * 0.10)
    p.setBrush(QColor("#FACC15"))
    p.drawRoundedRect(QRectF(s * 0.08, s * 0.34, s * 0.84, s * 0.48), s * 0.10, s * 0.10)
    p.setBrush(QColor("#FEF08A"))
    p.drawRoundedRect(QRectF(s * 0.12, s * 0.36, s * 0.76, s * 0.06), s * 0.04, s * 0.04)
    p.end()
    pix.setDevicePixelRatio(float(dpr))
    return QIcon(pix)
