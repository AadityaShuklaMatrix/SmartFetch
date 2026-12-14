"""Fluent UI System Icons (24px Regular style) rendered via QtSvg with HiDPI caching."""

from __future__ import annotations

from functools import lru_cache
import logging
from pathlib import Path
import sys

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from sfs.desktop.design.tokens import COLORS, DIMS

logger = logging.getLogger(__name__)

# Refined Apple SF Symbols / Lucide-inspired 24x24 minimalist vector icon palette (1.65px strokes)
_ICON_PATHS: dict[str, str] = {
    # Navigation
    "home": (
        '<path d="M3 10.5L12 3.5l9 7"/>'
        '<path d="M5 9.2V19a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 19V9.2"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="7"/>'
        '<path d="M20 20l-3.8-3.8"/>'
    ),
    "document": (
        '<path d="M6 3.5h8l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 19V5A1.5 1.5 0 0 1 6.5 3.5z"/>'
        '<path d="M14 3.5V8h4"/>'
        '<path d="M8.5 12.5h7M8.5 16h4.5"/>'
    ),
    "image": (
        '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/>'
        '<circle cx="9" cy="9.5" r="1.4"/>'
        '<path d="M4.5 17.5l4.5-4.5a1.2 1.2 0 0 1 1.7 0l2.3 2.3 1.8-1.8a1.2 1.2 0 0 1 1.7 0l3 3"/>'
    ),
    "collections": (
        '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
    ),
    "folder_watch": (
        '<path d="M3.5 7A2 2 0 0 1 5.5 5h4l2 2.2h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7z"/>'
    ),
    "organize": (
        '<path d="M4 7h16M4 12h16M4 17h16"/>'
        '<circle cx="9" cy="7" r="2" fill="{bg}"/>'
        '<circle cx="15" cy="12" r="2" fill="{bg}"/>'
        '<circle cx="11" cy="17" r="2" fill="{bg}"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.604.852.997 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'
    ),
    "moon": (
        '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'
    ),
    "help_circle": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/>'
        '<circle cx="12" cy="17" r="0.6" fill="currentColor"/>'
    ),
    "folder_plus": (
        '<path d="M3 7.5A2 2 0 0 1 5 5.5h4.2l2 2H19a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7.5z"/>'
        '<path d="M12 11v5M9.5 13.5h5"/>'
    ),
    "x_close": (
        '<path d="M18 6L6 18M6 6l12 12"/>'
    ),
    "win_minimize": (
        '<path d="M5 12h14"/>'
    ),
    "win_maximize": (
        '<rect x="5" y="5" width="14" height="14" rx="1.5"/>'
    ),
    "win_restore": (
        '<rect x="5" y="8" width="11" height="11" rx="1.5"/>'
        '<path d="M8 8V6.5A1.5 1.5 0 0 1 9.5 5h8A1.5 1.5 0 0 1 19 6.5v8a1.5 1.5 0 0 1-1.5 1.5H16"/>'
    ),
    "win_close": (
        '<path d="M6 6l12 12M18 6L6 18"/>'
    ),
    "check": (
        '<path d="M5 12.5l4.5 4.5L19 7.5"/>'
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
        '<path d="M14.5 6.5L9 12l5.5 5.5"/>'
    ),
    "arrow_right": (
        '<path d="M9.5 6.5L15 12l-5.5 5.5"/>'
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
        '<path d="M8 7h12M8 12h12M8 17h12"/>'
        '<path d="M4 7h.01M4 12h.01M4 17h.01"/>'
    ),
    "grid_view": (
        '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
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


@lru_cache(maxsize=128)
def _load_fluent_svg_template(canonical: str) -> str | None:
    """Load an official Microsoft Fluent UI System Icon SVG from bundled fluent_icons/."""
    candidates: list[Path] = [Path(__file__).resolve().parent / "fluent_icons" / f"{canonical}.svg"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "sfs" / "desktop" / "design" / "fluent_icons" / f"{canonical}.svg")
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return None


def _build_svg(name: str, color: str, bg_fill: str = "#FFFFFF") -> bytes:
    canonical = _ICON_ALIASES.get(name, name)
    template = _load_fluent_svg_template(canonical)
    if template is not None:
        tinted = (
            template.replace('fill="#212121"', f'fill="{color}"')
            .replace('fill="#000000"', f'fill="{color}"')
            .replace('fill="currentColor"', f'fill="{color}"')
        )
        return tinted.encode("utf-8")
    body = _ICON_PATHS.get(canonical, _ICON_PATHS["document"]).replace("{bg}", bg_fill)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.65" '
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


@lru_cache(maxsize=64)
def _win_shell_extension_pixmap(ext: str, size: int = 16) -> QPixmap | None:
    """Fetch the native Windows File Explorer icon for a file extension (e.g. '.pdf')."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _SHFILEINFOW(ctypes.Structure):
            _fields_ = [
                ("hIcon", wintypes.HICON),
                ("iIcon", ctypes.c_int),
                ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", wintypes.WCHAR * 260),
                ("szTypeName", wintypes.WCHAR * 80),
            ]

        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHGetFileInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(_SHFILEINFOW),
            wintypes.UINT,
            wintypes.UINT,
        ]
        shell32.SHGetFileInfoW.restype = ctypes.c_size_t
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL

        info = _SHFILEINFOW()
        # SHGFI_ICON (0x100) | SHGFI_USEFILEATTRIBUTES (0x10) | SHGFI_LARGEICON (0x0)
        ok = shell32.SHGetFileInfoW(ext, 0x80, ctypes.byref(info), ctypes.sizeof(info), 0x110)
        if not ok or not info.hIcon:
            return None
        try:
            img = QImage.fromHICON(info.hIcon)
            if img.isNull():
                return None
            px = max(16, int(size)) * 2
            scaled = img.scaled(
                px,
                px,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pix = QPixmap.fromImage(scaled)
            pix.setDevicePixelRatio(2.0)
            return pix
        finally:
            user32.DestroyIcon(info.hIcon)
    except Exception:
        logger.debug("Could not load Windows shell icon for %s", ext, exc_info=True)
        return None


def shell_extension_icon(
    ext: str,
    *,
    fallback: str = "document",
    color: str = COLORS.text_secondary,
    size: int = 16,
) -> QIcon:
    """Return the native Windows File Explorer icon for `ext`, falling back to a Fluent SVG."""
    pix = _win_shell_extension_pixmap(ext.lower(), size)
    if pix is not None and not pix.isNull():
        return QIcon(pix)
    return fluent_icon(fallback, color=color, size=size)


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
