"""Interactive spotlight visual guide overlay that walks users through Smart Fetch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sfs.__version__ import APP_NAME


@dataclass(frozen=True)
class GuideStep:
    """One step in the interactive spotlight walkthrough."""

    title: str
    subtitle: str
    body: str
    page: str | None = None
    target_getter: Callable[[QWidget], QWidget | list[QWidget] | None] | None = None


def build_default_guide_steps() -> list[GuideStep]:
    """Return the 6-step visual walkthrough covering welcome, folders, OCR, search modes, filters, and settings."""
    return [
        GuideStep(
            title=f"Welcome to {APP_NAME}",
            subtitle="100% offline search for your photos, PDFs, and documents.",
            body=(
                "Let's take a quick 30-second tour of the main pages and buttons so you can "
                "find any file in seconds — without anything ever leaving your PC."
            ),
            page="home",
            target_getter=None,
        ),
        GuideStep(
            title="1. Add Folders to Track",
            subtitle="Start by choosing which folders Smart Fetch should watch.",
            body=(
                "Click '+ Add Folder' (highlighted above) or drag and drop folders like Downloads, "
                "Documents, or Pictures right into Folder Watch. New, moved, or renamed files stay synced automatically."
            ),
            page="folders",
            target_getter=lambda w: getattr(getattr(w, "folders_view", None), "_btn_add", None),
        ),
        GuideStep(
            title="2. Background Indexing & Image OCR",
            subtitle="Indexing runs quietly in the background and won't interfere with your work.",
            body=(
                "Scanning text inside PNG/JPG images (OCR) is optional and off by default for speed. "
                "Turning on this checkbox can take a long time on large photo folders, however it runs "
                "completely in the background and you can pause or keep working anytime."
            ),
            page="folders",
            target_getter=lambda w: getattr(getattr(w, "folders_view", None), "_chk_ocr_images", None),
        ),
        GuideStep(
            title="3. Two Search Modes",
            subtitle="Pick 'Filename' or 'What was in the file' right below the search bar.",
            body=(
                "• Filename: Best when you remember part of the file's name (like 'resume' or 'lecture').\n"
                "• What was in the file: Searches inside PDFs, Word docs, PowerPoints, notes, and photos by meaning."
            ),
            page="home",
            target_getter=lambda w: list(
                getattr(getattr(w, "home_view", None), "_intent_buttons", {}).values()
            ),
        ),
        GuideStep(
            title="4. Narrow Results with Filters",
            subtitle="Click any filter pill to focus on one file type.",
            body=(
                "Switch between All, Documents, Images, PDF, Word, PPT, Text, or OCR anytime. "
                "Click a result to preview it side-by-side, or drag it straight out into another app."
            ),
            page="home",
            target_getter=lambda w: list(
                getattr(getattr(w, "find_view", None), "_mode_buttons", {}).values()
            ),
        ),
        GuideStep(
            title="5. Settings: Performance & Theme",
            subtitle="Adapt indexing to your PC's RAM/CPU and switch Light or Dark mode.",
            body=(
                "Smart Fetch automatically picks a resource profile for 4 GB, 8 GB, or 16 GB+ PCs "
                "and matches your Windows theme. You can change your profile, theme, or OCR anytime right here."
            ),
            page="settings",
            target_getter=lambda w: getattr(getattr(w, "settings_view", None), "_profile_combo", None),
        ),
    ]


class SpotlightGuideOverlay(QWidget):
    """Full-window dimming overlay with a rounded spotlight cutout and floating callout card."""

    finished = Signal(bool)  # True = completed, False = skipped

    def __init__(
        self,
        host_window: QWidget,
        steps: list[GuideStep] | None = None,
    ) -> None:
        super().__init__(host_window)
        self._host = host_window
        self._steps = steps or build_default_guide_steps()
        self._index = 0
        self._highlight_rect: QRect | None = None

        self.setObjectName("SpotlightGuideOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(host_window.rect())
        host_window.installEventFilter(self)

        # Floating callout card
        self._card = QFrame(self)
        self._card.setObjectName("SpotlightCalloutCard")
        self._card.setProperty("class", "panelCard")
        self._card.setFixedWidth(440)
        c_lay = QVBoxLayout(self._card)
        c_lay.setContentsMargins(20, 18, 20, 16)
        c_lay.setSpacing(8)

        self._step_lbl = QLabel("")
        self._step_lbl.setObjectName("MutedNote")
        c_lay.addWidget(self._step_lbl)

        self._title_lbl = QLabel("")
        self._title_lbl.setObjectName("SectionHeading")
        self._title_lbl.setWordWrap(True)
        c_lay.addWidget(self._title_lbl)

        self._sub_lbl = QLabel("")
        self._sub_lbl.setStyleSheet("font-weight: 600;")
        self._sub_lbl.setWordWrap(True)
        c_lay.addWidget(self._sub_lbl)

        self._body_lbl = QLabel("")
        self._body_lbl.setWordWrap(True)
        c_lay.addWidget(self._body_lbl)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._btn_skip = QPushButton("Skip")
        self._btn_skip.clicked.connect(self._skip)
        footer.addWidget(self._btn_skip)
        footer.addStretch(1)

        self._btn_back = QPushButton("Back")
        self._btn_back.clicked.connect(self.go_back)
        footer.addWidget(self._btn_back)

        self._btn_next = QPushButton("Next")
        self._btn_next.setObjectName("PrimaryButton")
        self._btn_next.clicked.connect(self.go_next)
        footer.addWidget(self._btn_next)
        c_lay.addLayout(footer)

        self.show_step(0)

    @property
    def current_step(self) -> int:
        return self._index

    @property
    def step_count(self) -> int:
        return len(self._steps)

    @property
    def highlight_rect(self) -> QRect | None:
        return self._highlight_rect

    def eventFilter(self, watched, event) -> bool:
        if watched is self._host and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._host.rect())
            self._reposition()
        return super().eventFilter(watched, event)

    def show_step(self, index: int) -> None:
        self._index = max(0, min(index, len(self._steps) - 1))
        step = self._steps[self._index]

        if step.page and hasattr(self._host, "navigate_to"):
            self._host.navigate_to(step.page)

        self._step_lbl.setText(f"Step {self._index + 1} of {len(self._steps)}")
        self._title_lbl.setText(step.title)
        self._sub_lbl.setText(step.subtitle)
        self._body_lbl.setText(step.body)
        self._btn_back.setEnabled(self._index > 0)
        self._btn_next.setText("Finish" if self._index == len(self._steps) - 1 else "Next")

        # Reposition immediately and once more after layout settles
        self._reposition()
        QTimer.singleShot(0, self._reposition)

    def go_next(self) -> None:
        if self._index + 1 < len(self._steps):
            self.show_step(self._index + 1)
        else:
            self._finish(True)

    def go_back(self) -> None:
        if self._index > 0:
            self.show_step(self._index - 1)

    def _skip(self) -> None:
        self._finish(False)

    def _finish(self, completed: bool) -> None:
        self._host.removeEventFilter(self)
        self.hide()
        self.finished.emit(completed)
        self.deleteLater()

    def _compute_target_rect(self) -> QRect | None:
        step = self._steps[self._index]
        if step.target_getter is None:
            return None
        raw = step.target_getter(self._host)
        widgets = raw if isinstance(raw, list) else ([raw] if raw is not None else [])
        combined: QRect | None = None
        for w in widgets:
            if w is None or not w.isVisible() or w.width() <= 0 or w.height() <= 0:
                continue
            top_left = w.mapTo(self._host, QPoint(0, 0))
            r = QRect(top_left, w.size())
            combined = r if combined is None else combined.united(r)
        if combined is not None:
            return combined.adjusted(-8, -6, 8, 6)
        return None

    def _reposition(self) -> None:
        self.setGeometry(self._host.rect())
        self._highlight_rect = self._compute_target_rect()
        self._card.adjustSize()
        cw = self._card.width()
        ch = self._card.sizeHint().height()
        self._card.setFixedHeight(ch)
        margin = 18

        if self._highlight_rect is None:
            x = max(margin, (self.width() - cw) // 2)
            y = max(margin, (self.height() - ch) // 2)
        else:
            hr = self._highlight_rect
            x = max(margin, min(hr.center().x() - cw // 2, self.width() - cw - margin))
            if hr.bottom() + 14 + ch <= self.height() - margin:
                y = hr.bottom() + 14
            elif hr.top() - 14 - ch >= margin:
                y = hr.top() - 14 - ch
            else:
                y = max(margin, (self.height() - ch) // 2)

        self._card.move(x, y)
        self.raise_()
        self._card.raise_()
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Dimmed backdrop with a crisp rounded cutout around the highlighted widget
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        path.addRect(QRectF(self.rect()))
        if self._highlight_rect is not None:
            path.addRoundedRect(QRectF(self._highlight_rect), 10.0, 10.0)

        painter.fillPath(path, QColor(15, 23, 42, 155))

        if self._highlight_rect is not None:
            pen = QPen(QColor("#3B82F6"), 2.5)
            painter.setPen(pen)
            painter.drawRoundedRect(QRectF(self._highlight_rect), 10.0, 10.0)
        painter.end()
