"""Centralized QSS stylesheet builder driven strictly by SmartVault design tokens."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Literal

from sfs.desktop.design.tokens import (
    COLORS,
    DARK_COLORS,
    RADIUS,
    TYPOGRAPHY,
    detect_system_theme,
    resolve_ui_font_family,
)


def _fluent_qss_url(filename: str) -> str:
    candidates: list[Path] = [Path(__file__).resolve().parent / "fluent_icons" / filename]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "sfs" / "desktop" / "design" / "fluent_icons" / filename)
    for path in candidates:
        if path.is_file():
            return path.as_posix()
    return ""


def build_stylesheet(theme: Literal["light", "dark"] | None = None) -> str:
    """Return the complete SmartVault Apple-inspired monochrome QSS stylesheet (light or dark)."""
    resolved = detect_system_theme() if theme is None else theme
    c = DARK_COLORS if resolved == "dark" else COLORS
    t = TYPOGRAPHY
    r = RADIUS
    ui_font = f'"{resolve_ui_font_family()}"'
    chevron_url = _fluent_qss_url("chevron_down_dark.svg" if resolved == "dark" else "chevron_down_light.svg")
    check_url = _fluent_qss_url("checkbox_check_dark.svg" if resolved == "dark" else "checkbox_check_light.svg")

    return f"""
QWidget {{
    font-family: {ui_font};
}}
QMainWindow, QWidget#MainCentral, QDialog#ConfirmDialog, QDialog#OnboardingDialog {{
    background-color: {c.bg};
    color: {c.text_primary};
    font-family: {ui_font};
    font-size: {t.body.size_px}px;
    font-weight: {t.body.weight};
}}
QWidget#MainCentral {{
    border: 1px solid {c.border_strong};
}}
QWidget#MainCentral[maximized="true"] {{
    border: none;
}}

QLabel, QCheckBox {{
    color: {c.text_primary};
    background-color: transparent;
}}
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1.5px solid {c.primary_border};
    background-color: {c.surface_subtle};
}}
QCheckBox::indicator:hover {{
    border-color: {c.primary};
    background-color: {c.hover};
}}
QCheckBox::indicator:checked {{
    background-color: {c.primary};
    border-color: {c.primary};
    image: url("{check_url}");
}}
QCheckBox::indicator:disabled {{
    border-color: {c.border};
    background-color: {c.bg};
}}

QComboBox {{
    background-color: {c.surface_subtle};
    color: {c.text_primary};
    border: 1px solid {c.border_strong};
    border-radius: {r.md}px;
    padding: 6px 32px 6px 12px;
}}
QComboBox:hover {{
    background-color: {c.hover};
    border-color: {c.primary_border};
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url("{chevron_url}");
    width: 14px;
    height: 14px;
}}
QComboBox QAbstractItemView {{
    background-color: {c.surface};
    color: {c.text_primary};
    border: 1px solid {c.border_strong};
    border-radius: {r.md}px;
    padding: 4px;
    selection-background-color: {c.primary_soft};
    selection-color: {c.text_primary};
    outline: 0;
}}

QPushButton {{
    color: {c.text_primary};
    background-color: {c.surface_subtle};
    border: 1px solid {c.border_strong};
    border-radius: {r.sm}px;
    padding: 6px 12px;
}}
QPushButton:hover {{
    background-color: {c.hover};
    border-color: {c.primary};
}}

QToolTip {{
    background-color: {c.text_primary};
    color: {c.surface};
    border: 1px solid {c.text_primary};
    border-radius: {r.sm}px;
    padding: 6px 10px;
    font-family: {ui_font};
    font-size: {t.supporting.size_px}px;
}}

/* --- Modern Thin Scrollbars --- */
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget,
QWidget#ResultsScrollInner {{
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {c.border_strong};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {c.text_secondary};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {c.border_strong};
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {c.text_secondary};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

/* --- Left Sidebar --- */
QFrame#Sidebar {{
    background-color: {c.sidebar};
    border-right: 1px solid {c.border};
}}
QLabel#BrandTitle {{
    color: {c.text_primary};
    font-size: {t.card_heading.size_px}px;
    font-weight: {t.card_heading.weight};
    letter-spacing: -0.3px;
}}
QPushButton.navBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {r.md}px;
    color: {c.text_body_muted};
    font-size: {t.button.size_px}px;
    font-weight: {t.button.weight};
    padding: 8px 12px;
    text-align: left;
}}
QPushButton.navBtn:hover {{
    background-color: {c.pressed};
    color: {c.text_primary};
}}
QPushButton.navBtn:pressed {{
    background-color: {c.border_strong};
}}
QPushButton.navBtn:focus {{
    border: 2px solid {c.focus_ring};
}}
QPushButton.navBtn[active="true"] {{
    background-color: {c.primary_soft};
    border: 1px solid {c.primary_border};
    border-left: 3px solid {c.primary};
    color: {c.primary};
    font-weight: 600;
}}
QPushButton.navBtn[compact="true"] {{
    padding: 8px 0px;
    text-align: center;
}}
QLabel#NavGroupLabel {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
    font-weight: 600;
    padding: 0px 12px;
}}
QLabel#BreadcrumbRoot {{
    color: {c.text_secondary};
    font-size: 13px;
    font-weight: 400;
}}
QLabel#SidebarStatusDot {{
    background-color: {c.success};
    border-radius: 4px;
}}
QLabel#MeterCheckBadge {{
    background-color: {c.success_soft};
    border: 1px solid {c.success_border};
    color: {c.success};
    border-radius: 13px;
    font-size: 13px;
    font-weight: 700;
}}
QFrame#UnifiedSearchBar {{
    background-color: {c.surface};
    border: 1px solid {c.border_strong};
    border-radius: {r.md}px;
}}
QFrame#UnifiedSearchBar:hover {{
    border-color: {c.primary_border};
}}
QLineEdit#UnifiedSearchInput {{
    background-color: transparent;
    border: none;
    color: {c.text_primary};
    font-size: 14px;
    padding: 6px 4px;
}}
QPushButton#SearchClearBtn {{
    background-color: transparent;
    border: none;
    border-radius: 13px;
    padding: 0px;
}}
QPushButton#SearchClearBtn:hover {{
    background-color: {c.hover};
}}
QFrame#QuickIndexBar {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.md}px;
}}
QFrame#QuickIndexBar[dragActive="true"] {{
    background-color: {c.primary_soft};
    border: 2px solid {c.primary};
}}
QFrame#FeedbackHost {{
    background-color: transparent;
}}
QFrame#SidebarDivider {{
    background-color: {c.border};
    max-height: 1px;
    min-height: 1px;
}}
QFrame#DevCreditRow {{
    background-color: transparent;
    border: none;
}}
QLabel#DevCreditLabel {{
    color: {c.text_secondary};
    font-size: 11px;
    font-weight: 500;
}}
QFrame#SidebarMeter {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.card}px;
}}
QLabel#MeterTitle {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
    font-weight: 500;
}}
QLabel#MeterCounts {{
    color: {c.text_primary};
    font-size: 13px;
    font-weight: 600;
}}

/* --- Unified Top Navigation & Window Control Bar --- */
QFrame#TopBar {{
    background-color: {c.bg};
    border-bottom: none;
}}
QFrame#TopBarDivider {{
    background-color: {c.border};
    max-width: 1px;
    min-width: 1px;
    margin: 10px 4px;
}}
QPushButton.winCtrlBtn {{
    background-color: transparent;
    border: none;
    border-radius: {r.sm}px;
    padding: 0px;
}}
QPushButton.winCtrlBtn:hover {{
    background-color: {c.hover};
}}
QPushButton.winCtrlBtn:pressed {{
    background-color: {c.pressed};
}}
QPushButton#WinCloseBtn {{
    background-color: transparent;
    border: none;
    border-radius: {r.sm}px;
    padding: 0px;
}}
QPushButton#WinCloseBtn:hover {{
    background-color: #E81123;
}}
QPushButton#WinCloseBtn:pressed {{
    background-color: #C50F1F;
}}
QPushButton.topIconBtn, QPushButton.iconBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {r.md}px;
    color: {c.text_body_muted};
    font-size: {t.button.size_px}px;
    font-weight: {t.button.weight};
}}
QPushButton.topIconBtn {{
    min-width: 32px;
    min-height: 32px;
    max-width: 32px;
    max-height: 32px;
}}
QPushButton.topIconBtn:hover:enabled, QPushButton.iconBtn:hover:enabled {{
    background-color: {c.hover};
    color: {c.text_primary};
}}
QPushButton.topIconBtn:pressed:enabled, QPushButton.iconBtn:pressed:enabled {{
    background-color: {c.pressed};
}}
QPushButton.topIconBtn:focus, QPushButton.iconBtn:focus {{
    border: 2px solid {c.focus_ring};
}}
QPushButton.topIconBtn:disabled, QPushButton.iconBtn:disabled {{
    color: {c.text_disabled};
}}
QFrame#BreadcrumbBox {{
    background-color: {c.bg};
    border: 1px solid {c.border};
    border-radius: {r.md}px;
}}
QLabel#BreadcrumbText {{
    color: {c.text_primary};
    font-size: 13px;
    font-weight: 500;
}}

/* --- Search Inputs --- */
QLineEdit#TopSearchInput, QLineEdit#FindSearchInput, QLineEdit.searchInput {{
    background-color: {c.surface};
    border: 1px solid {c.border_strong};
    border-radius: {r.md}px;
    color: {c.text_primary};
    font-size: {t.body.size_px}px;
    padding: 6px 12px;
    selection-background-color: {c.primary_soft};
    selection-color: {c.primary};
}}
QLineEdit#TopSearchInput:hover, QLineEdit#FindSearchInput:hover, QLineEdit.searchInput:hover {{
    border-color: {c.text_secondary};
}}
QLineEdit#TopSearchInput:focus, QLineEdit#FindSearchInput:focus, QLineEdit.searchInput:focus {{
    background-color: {c.surface};
    border: 2px solid {c.focus_ring};
    padding: 5px 11px;
}}
QLineEdit#TopSearchInput:disabled, QLineEdit#FindSearchInput:disabled, QLineEdit.searchInput:disabled {{
    background-color: {c.hover};
    color: {c.text_disabled};
}}

/* --- Status Indicators (Icon + Text) --- */
QFrame#StatusBadge, QLabel#StatusPill {{
    border-radius: 10px;
}}
QLabel#StatusPill {{
    font-size: {t.supporting.size_px}px;
    font-weight: 600;
    padding: 4px 10px;
}}
QLabel#StatusBadgeText {{
    font-size: {t.supporting.size_px}px;
    font-weight: 600;
}}
QFrame#StatusBadge[state="loading"], QLabel#StatusPill[state="loading"],
QFrame#StatusBadge[state="warning"], QLabel#StatusPill[state="warning"] {{
    background-color: {c.warning_soft};
    border: 1px solid {c.warning_border};
    color: {c.warning};
}}
QLabel#StatusBadgeText[state="loading"], QLabel#StatusBadgeText[state="warning"] {{
    color: {c.warning};
}}
QFrame#StatusBadge[state="ready"], QLabel#StatusPill[state="ready"],
QFrame#StatusBadge[state="success"], QLabel#StatusPill[state="success"] {{
    background-color: {c.success_soft};
    border: 1px solid {c.success_border};
    color: {c.success};
}}
QLabel#StatusBadgeText[state="ready"], QLabel#StatusBadgeText[state="success"] {{
    color: {c.success};
}}
QFrame#StatusBadge[state="busy"], QLabel#StatusPill[state="busy"] {{
    background-color: {c.primary_soft};
    border: 1px solid {c.primary_border};
    color: {c.primary};
}}
QLabel#StatusBadgeText[state="busy"] {{
    color: {c.primary};
}}
QFrame#StatusBadge[state="error"], QLabel#StatusPill[state="error"] {{
    background-color: {c.error_soft};
    border: 1px solid {c.error_border};
    color: {c.error_text};
}}
QLabel#StatusBadgeText[state="error"] {{
    color: {c.error_text};
}}

/* --- Typography Hierarchy --- */
QLabel#PageTitle {{
    color: {c.text_primary};
    font-size: {t.page_title.size_px}px;
    font-weight: {t.page_title.weight};
    letter-spacing: -0.6px;
}}
QLabel#PageSubtitle {{
    color: {c.text_secondary};
    font-size: {t.body.size_px}px;
    font-weight: {t.body.weight};
}}
QLabel#SectionHeading {{
    color: {c.text_primary};
    font-size: {t.section_heading.size_px}px;
    font-weight: {t.section_heading.weight};
    letter-spacing: -0.25px;
}}
QLabel.bodyText {{
    color: {c.text_body_muted};
    font-size: {t.body.size_px}px;
    font-weight: {t.body.weight};
}}
QLabel#MutedNote {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
    font-weight: {t.supporting.weight};
}}
QLabel#SearchIntentLabel {{
    color: {c.text_secondary};
    font-size: {t.button.size_px}px;
    font-weight: 500;
}}
QPushButton.searchIntentBtn {{
    background-color: {c.surface};
    border: 2px solid {c.border};
    border-radius: {r.md}px;
    color: {c.text_primary};
    padding: 7px 14px;
}}
QPushButton.searchIntentBtn:hover:enabled {{
    background-color: {c.hover};
    border-color: {c.primary_border};
}}
QPushButton.searchIntentBtn:focus {{
    border: 2px solid {c.focus_ring};
}}
QPushButton.searchIntentBtn[active="true"] {{
    background-color: {c.primary_soft};
    border: 2px solid {c.primary_border};
    color: {c.primary};
    font-weight: 600;
}}
QLabel.cardTitle {{
    color: {c.text_primary};
    font-size: {t.card_heading.size_px}px;
    font-weight: {t.card_heading.weight};
}}
QLabel.cardDesc {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
    font-weight: {t.supporting.weight};
}}

/* --- Cards, Panels & Empty States --- */
QFrame.panelCard, QPushButton.actionCard, QFrame.emptyState {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.card}px;
}}
QPushButton.actionCard {{
    text-align: left;
}}
QPushButton.actionCard:hover {{
    background-color: {c.surface};
    border-color: {c.primary_border};
}}
QPushButton.actionCard:focus {{
    border: 2px solid {c.focus_ring};
}}
QFrame.emptyState {{
    background-color: {c.surface_subtle};
    border: 1px solid {c.border};
    border-radius: {r.card}px;
}}
QLabel#EmptyStateTitle {{
    color: {c.text_primary};
    font-size: 17px;
    font-weight: 600;
    letter-spacing: -0.25px;
}}
QLabel#EmptyStateDesc {{
    color: {c.text_secondary};
    font-size: 14px;
    font-weight: 400;
}}

/* --- Standard Buttons (36-40px height, clear hover/pressed/focus/disabled) --- */
QPushButton.primaryBtn {{
    background-color: {c.primary};
    border: 1px solid {c.primary};
    border-radius: {r.md}px;
    color: {c.text_on_primary};
    font-size: {t.button.size_px}px;
    font-weight: {t.button.weight};
    padding: 7px 16px;
}}
QPushButton.primaryBtn:hover:enabled {{
    background-color: {c.primary_hover};
    border-color: {c.primary_hover};
}}
QPushButton.primaryBtn:pressed:enabled {{
    background-color: {c.primary_pressed};
    border-color: {c.primary_pressed};
}}
QPushButton.primaryBtn:focus {{
    border: 2px solid {c.text_primary};
}}
QPushButton.primaryBtn:disabled {{
    background-color: {c.primary_disabled};
    border-color: {c.primary_disabled};
    color: {c.text_on_primary};
}}

QPushButton.secondaryBtn {{
    background-color: {c.surface};
    border: 1px solid {c.border_strong};
    border-radius: {r.md}px;
    color: {c.text_primary};
    font-size: {t.button.size_px}px;
    font-weight: {t.button.weight};
    padding: 7px 14px;
}}
QPushButton.secondaryBtn:hover:enabled {{
    background-color: {c.hover};
    border-color: {c.text_secondary};
}}
QPushButton.secondaryBtn:pressed:enabled {{
    background-color: {c.pressed};
}}
QPushButton.secondaryBtn:focus {{
    border: 2px solid {c.focus_ring};
}}
QPushButton.secondaryBtn:disabled {{
    background-color: {c.bg};
    border-color: {c.border};
    color: {c.text_disabled};
}}

QPushButton.dangerBtn {{
    background-color: {c.surface};
    border: 1px solid {c.error_border};
    border-radius: {r.md}px;
    color: {c.error_text};
    font-size: {t.button.size_px}px;
    font-weight: {t.button.weight};
    padding: 7px 14px;
}}
QPushButton.dangerBtn:hover:enabled {{
    background-color: {c.error_soft};
    border-color: {c.error};
}}
QPushButton.dangerBtn:pressed:enabled {{
    background-color: {c.error_border};
}}
QPushButton.dangerBtn:focus {{
    border: 2px solid {c.error};
}}
QPushButton.dangerBtn:disabled {{
    background-color: {c.bg};
    border-color: {c.border};
    color: {c.text_disabled};
}}

QPushButton.chipBtn {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: 16px;
    color: {c.text_body_muted};
    font-size: {t.supporting.size_px}px;
    font-weight: 500;
    padding: 6px 12px;
}}
QPushButton.chipBtn:hover {{
    background-color: {c.primary_soft};
    border-color: {c.primary_border};
    color: {c.primary};
}}
QPushButton.chipBtn:focus {{
    border: 2px solid {c.focus_ring};
}}

/* --- Feedback Banners --- */
QFrame#FeedbackBanner, QFrame#InfoBanner {{
    background-color: {c.primary_soft};
    border: 1px solid {c.primary_border};
    border-radius: {r.md}px;
}}
QFrame#FeedbackBanner[tone="success"] {{
    background-color: {c.success_soft};
    border: 1px solid {c.success_border};
}}
QFrame#FeedbackBanner[tone="warning"] {{
    background-color: {c.warning_soft};
    border: 1px solid {c.warning_border};
}}
QFrame#FeedbackBanner[tone="error"], QFrame#InfoBanner[error="true"] {{
    background-color: {c.error_soft};
    border: 1px solid {c.error_border};
}}
QLabel#FeedbackBannerText, QLabel#InfoBannerText {{
    color: {c.primary};
    font-size: 13px;
    font-weight: 500;
}}
QLabel#FeedbackBannerText[tone="success"] {{
    color: {c.success};
}}
QLabel#FeedbackBannerText[tone="warning"] {{
    color: {c.warning};
}}
QLabel#FeedbackBannerText[tone="error"], QLabel#InfoBannerText[error="true"] {{
    color: {c.error_text};
}}

/* --- Folder Lists & Drop Zones --- */
QLabel#WatchedFoldersTitle {{
    color: {c.text_primary};
    font-size: {t.card_heading.size_px}px;
    font-weight: {t.card_heading.weight};
}}
QListWidget.folderList {{
    background-color: {c.surface};
    border: none;
    border-radius: {r.md}px;
    color: {c.text_primary};
    font-size: 13px;
    outline: none;
    padding: 0px;
}}
QListWidget.folderList[dragActive="true"] {{
    background-color: {c.primary_soft};
    border: 2px dashed {c.primary};
    border-radius: {r.card}px;
}}
QListWidget.folderList:focus {{
    border: 2px solid {c.focus_ring};
}}
QListWidget.folderList::item {{
    border: 1px solid {c.border};
    border-bottom: 1px solid {c.border};
    border-radius: {r.sm}px;
    margin: 2px 0px;
    padding: 0px;
}}
QListWidget.folderList::item:selected {{
    background-color: {c.primary_soft};
    border: 1px solid {c.primary_border};
    color: {c.text_primary};
}}
QListWidget.folderList::item:hover:!selected {{
    background-color: {c.surface_subtle};
}}
QWidget.folderRow {{
    background-color: {c.surface};
    border-radius: {r.sm}px;
}}
QWidget.folderRow[selected="true"] {{
    background-color: {c.primary_soft};
}}
QLabel#FolderDropCue {{
    background-color: {c.primary};
    color: {c.text_on_primary};
    border: 1px solid {c.primary};
    border-radius: {r.card}px;
    font-size: 13px;
    font-weight: 600;
}}
QLabel#FolderName {{
    color: {c.text_primary};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#FolderPath {{
    color: {c.text_secondary};
    font-size: 12px;
}}
QLabel#FolderCount {{
    color: {c.text_secondary};
    font-size: 12px;
}}
QLabel#FolderUpdated {{
    color: {c.text_secondary};
    font-size: 11px;
}}
QLabel.folderBadge,
QLabel.folderBadgeOcr,
QLabel.folderBadgeImage {{
    border-radius: 10px;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel.folderBadge {{
    background-color: {c.primary_soft};
    color: {c.primary};
}}
QLabel.folderBadgeOcr {{
    background-color: {c.success_soft};
    color: {c.success};
}}
QLabel.folderBadgeImage {{
    background-color: {c.primary_soft};
    color: {c.primary};
}}
QLabel.folderStatus {{
    background-color: {c.surface_subtle};
    border: 1px solid {c.border};
    color: {c.text_secondary};
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel.folderStatus[state="ready"] {{
    background-color: {c.success_soft};
    border: 1px solid {c.success_border};
    color: {c.success};
}}
QLabel.folderStatus[state="indexing"] {{
    background-color: {c.primary_soft};
    border: 1px solid {c.primary_border};
    color: {c.primary};
}}
QLabel.folderStatus[state="paused"] {{
    background-color: {c.warning_soft};
    border: 1px solid {c.warning_border};
    color: {c.warning};
}}
QLabel.folderStatus[state="error"] {{
    background-color: {c.error_soft};
    border: 1px solid {c.error_border};
    color: {c.error_text};
}}
QLabel.folderStatus[state="idle"] {{
    background-color: {c.surface_subtle};
    border: 1px solid {c.border};
    color: {c.text_secondary};
}}
QFrame.summaryMetric {{
    background-color: {c.surface_subtle};
    border: 1px solid {c.border};
    border-radius: {r.card}px;
}}
QLabel#SummaryMetricValue {{
    color: {c.text_primary};
    font-size: 16px;
    font-weight: 600;
}}
QLabel#SummaryMetricLabel {{
    color: {c.text_secondary};
    font-size: 11px;
}}
QLabel#HelpHeading {{
    color: {c.text_primary};
    font-size: 12px;
    font-weight: 600;
}}
QLabel#HelpDescription {{
    color: {c.text_secondary};
    font-size: 11px;
}}

QFrame#FolderDropZone {{
    background-color: {c.bg};
    border: 1.5px dashed {c.border_strong};
    border-radius: {r.card}px;
}}
QFrame#FolderDropZone[dragActive="true"] {{
    background-color: {c.primary_soft};
    border: 2px dashed {c.primary};
}}
QLabel#DropTitle {{
    color: {c.text_primary};
    font-size: {t.card_heading.size_px}px;
    font-weight: {t.card_heading.weight};
}}
QLabel#DropHint {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
}}

/* --- Progress / Loading Indicators --- */
QLabel.panelProgressText {{
    color: {c.primary};
    font-size: {t.supporting.size_px}px;
    font-weight: 600;
}}
QProgressBar.panelProgressBar {{
    background-color: {c.primary_soft};
    border: none;
    border-radius: 3px;
    max-height: 6px;
    min-height: 6px;
}}
QProgressBar.panelProgressBar::chunk {{
    background-color: {c.primary};
    border-radius: 3px;
}}

/* --- Search Filters, Result Rows & Image Cards --- */
QPushButton.filterPill {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: 16px;
    color: {c.text_body_muted};
    font-size: 13px;
    font-weight: 500;
    padding: 5px 11px;
}}
QPushButton.filterPill:hover {{
    background-color: {c.hover};
    color: {c.text_primary};
}}
QPushButton.filterPill:focus {{
    border: 2px solid {c.focus_ring};
}}
QPushButton.filterPill[active="true"], QPushButton.filterPill:checked {{
    background-color: {c.primary_soft};
    border-color: {c.primary_border};
    color: {c.primary};
    font-weight: 600;
}}
QPushButton.viewToggleBtn {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.sm}px;
    color: {c.text_body_muted};
    font-size: {t.supporting.size_px}px;
    font-weight: 500;
    padding: 5px 10px;
}}
QPushButton.viewToggleBtn:focus {{
    border: 2px solid {c.focus_ring};
}}
QPushButton.viewToggleBtn[active="true"], QPushButton.viewToggleBtn:checked {{
    background-color: {c.primary_soft};
    border-color: {c.primary_border};
    color: {c.primary};
    font-weight: 600;
}}
QFrame.resultRow, QFrame.imageCard {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: 10px;
}}
QFrame.resultRow:hover, QFrame.imageCard:hover {{
    background-color: {c.surface};
    border-color: {c.primary_border};
}}
QFrame.resultRow:focus, QFrame.imageCard:focus {{
    border: 2px solid {c.focus_ring};
}}
QFrame.resultRow[selected="true"], QFrame.imageCard[selected="true"] {{
    background-color: {c.primary_soft};
    border-color: {c.primary};
}}
QLabel.resultTitle {{
    color: {c.text_primary};
    font-size: {t.body.size_px}px;
    font-weight: 600;
}}
QLabel.resultMeta {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
}}
QLabel.resultSnippet {{
    color: {c.text_body_muted};
    font-size: 13px;
}}
QLabel.typeBadge {{
    background-color: {c.bg};
    border: 1px solid {c.border};
    border-radius: 5px;
    color: {c.text_body_muted};
    font-size: 11px;
    font-weight: 600;
    padding: 2px 7px;
}}
QLabel.typeBadge[kind="pdf"] {{
    background-color: {c.error_soft};
    border-color: {c.error_border};
    color: {c.error_text};
}}
QLabel.typeBadge[kind="docx"] {{
    background-color: {c.primary_soft};
    border-color: {c.primary_border};
    color: {c.primary};
}}
QLabel.typeBadge[kind="pptx"] {{
    background-color: {c.warning_soft};
    border-color: {c.warning_border};
    color: {c.warning};
}}
QLabel.typeBadge[kind="ocr"] {{
    background-color: {c.success_soft};
    border-color: {c.success_border};
    color: {c.success};
}}
QLabel.typeBadge[kind="image"] {{
    background-color: {c.warning_soft};
    border-color: {c.warning_border};
    color: {c.warning};
}}
QPushButton.rowActionBtn {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.sm}px;
    color: {c.text_body_muted};
    font-size: {t.supporting.size_px}px;
    font-weight: 500;
    padding: 5px 10px;
}}
QPushButton.rowActionBtn:hover {{
    background-color: {c.primary_soft};
    border-color: {c.primary_border};
    color: {c.primary};
}}
QPushButton.rowActionBtn:focus {{
    border: 2px solid {c.focus_ring};
}}

/* --- Embedded Visual Preview Pane --- */
QFrame#PreviewPane {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.card}px;
}}
QFrame#PreviewHeader {{
    background-color: {c.bg};
    border-bottom: 1px solid {c.border};
    border-top-left-radius: {r.card}px;
    border-top-right-radius: {r.card}px;
}}
QFrame#PreviewToolbar {{
    background-color: {c.surface};
    border-bottom: 1px solid {c.border};
}}
QScrollArea#PreviewCanvasScroll {{
    background-color: {c.sidebar};
    border: 1px solid {c.border};
    border-radius: {r.md}px;
}}
QPlainTextEdit#PreviewTextView {{
    background-color: {c.surface};
    border: 1px solid {c.border};
    border-radius: {r.md}px;
    color: {c.text_primary};
    font-family: {t.font_stack};
    font-size: 13px;
    padding: 10px;
}}
QLabel#PreviewErrorBox {{
    background-color: {c.error_soft};
    border: 1px solid {c.error_border};
    border-radius: {r.md}px;
    color: {c.error_text};
    font-size: 13px;
    font-weight: 600;
    padding: 12px;
}}
QPushButton.previewTabBtn {{
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: {c.text_secondary};
    font-size: 13px;
    font-weight: 600;
    padding: 8px 12px;
}}
QPushButton.previewTabBtn:hover {{
    color: {c.text_primary};
}}
QPushButton.previewTabBtn:focus {{
    color: {c.primary};
}}
QPushButton.previewTabBtn[active="true"], QPushButton.previewTabBtn:checked {{
    border-bottom: 2px solid {c.primary};
    color: {c.primary};
}}
QLabel.detailKey {{
    color: {c.text_secondary};
    font-size: {t.supporting.size_px}px;
    font-weight: 500;
}}
QLabel.detailVal {{
    color: {c.text_primary};
    font-size: 13px;
    font-weight: 600;
}}
QSpinBox#PageSpinBox {{
    background-color: {c.surface};
    border: 1px solid {c.border_strong};
    border-radius: {r.sm}px;
    color: {c.text_primary};
    font-size: {t.supporting.size_px}px;
    font-weight: 600;
    padding: 2px 6px;
}}
QSpinBox#PageSpinBox:focus {{
    border: 2px solid {c.focus_ring};
}}
QSplitter::handle {{
    background-color: transparent;
    width: 14px;
}}
QSplitter::handle:hover {{
    background-color: {c.primary_soft};
    border-radius: 5px;
}}
"""
