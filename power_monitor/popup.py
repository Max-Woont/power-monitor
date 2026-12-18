# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Schedule window opened from the tray: today / tomorrow outages for the selected group.

It shares the overlay's look (themes, palettes, timeline drawing) but has its own
``popup_*`` settings. :class:`SchedulePanel` is the content; :class:`SchedulePopup` is the
frameless pop-up window around it. The settings dialog embeds a second panel as a preview.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from power_monitor.config import AppConfig
from power_monitor.i18n import tr
from power_monitor.models import (
    STATUS_COLORS,
    Interval,
    compute_status,
    day_from_template,
    status_label,
    status_short_label,
)
from power_monitor.overlay_style import format_countdown, mix, resolve_palette, rgb_to_hex
from power_monitor.painting import draw_timeline
from power_monitor.providers import DATA_SOURCE_URL

MAX_ROWS = 12


def _hex(rgba) -> str:
    return rgb_to_hex(rgba[:3])


def _css_rgba(rgba) -> str:
    return f"rgba({rgba[0]}, {rgba[1]}, {rgba[2]}, {rgba[3]})"


def day_intervals(intervals: list[Interval], day_start: datetime) -> list[Interval]:
    """Intervals overlapping the 24 h from ``day_start``; an outage over midnight shows on both days."""
    day_end = day_start + timedelta(days=1)
    return [iv for iv in intervals if iv.end > day_start and iv.start < day_end]


def day_totals(intervals: list[Interval], day_start: datetime) -> tuple[float, float]:
    """Hours of ``off`` and ``possible`` within the day, clipped to the day's bounds."""
    day_end = day_start + timedelta(days=1)
    totals = {"off": 0.0, "possible": 0.0}
    for iv in day_intervals(intervals, day_start):
        hours = (min(iv.end, day_end) - max(iv.start, day_start)).total_seconds() / 3600
        totals[iv.kind if iv.kind in totals else "off"] += hours
    return totals["off"], totals["possible"]


@dataclass
class SchedulePage:
    """One tracked queue in the schedule window."""

    id: str
    label: str
    intervals: list[Interval] = field(default_factory=list)
    windows: list[Interval] = field(default_factory=list)  # template hours with a possible outage
    notice: str = ""  # the supplier's banner for this queue's region (e.g. DTEK technical works)


class _Scaled:
    """Mixin: scale-aware fonts for widgets that belong to a panel."""

    panel: SchedulePanel

    def font_px(self, size: float, bold: bool = False) -> QFont:
        return self.panel.font_px(size, bold)


class DayBar(QWidget, _Scaled):
    """24-hour line for one day with hour labels and a "now" marker."""

    def __init__(self, panel: SchedulePanel) -> None:
        super().__init__(panel)
        self.panel = panel

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(100, self.panel.px(12) + QFontMetrics(self.font_px(10)).height() + self.panel.px(4))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, event) -> None:  # noqa: N802
        panel = self.panel
        pal = panel.palette_
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bar_h = panel.px(12)
        rect = QRectF(1, 1, self.width() - 2, bar_h)
        start = panel.day_start
        now = panel.now if start <= panel.now < start + timedelta(days=1) else None
        draw_timeline(
            p,
            rect,
            panel.intervals,
            start,
            start + timedelta(days=1),
            tick_hours=3,
            tick_color=QColor(0, 0, 0, 60),
            now=now,
            now_color=QColor(*pal.text[:3]),
            windows=panel.page.windows,
        )
        p.setFont(self.font_px(10))
        p.setPen(QColor(*pal.muted))
        label_y = bar_h + panel.px(4)
        fm = QFontMetrics(p.font())
        for hour in (0, 6, 12, 18, 24):
            x = rect.x() + rect.width() * hour / 24
            text = f"{hour:02d}"
            w = fm.horizontalAdvance(text)
            x = min(max(x - w / 2, 0), self.width() - w)
            p.drawText(QRectF(x, label_y, w + 1, fm.height()), Qt.AlignLeft, text)
        p.end()


class IntervalList(QWidget, _Scaled):
    """Painted rows: colour chip, time span, status and duration."""

    def __init__(self, panel: SchedulePanel) -> None:
        super().__init__(panel)
        self.panel = panel

    def row_height(self) -> int:
        return QFontMetrics(self.font_px(13, True)).height() + self.panel.px(10)

    def sizeHint(self) -> QSize:  # noqa: N802
        rows = max(1, min(MAX_ROWS, len(self.panel.day_list)))
        return QSize(100, rows * self.row_height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, event) -> None:  # noqa: N802
        panel = self.panel
        pal = panel.palette_
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rows = panel.day_list[:MAX_ROWS]
        rh = self.row_height()
        if not rows:
            p.setFont(self.font_px(12))
            p.setPen(QColor(*pal.muted))
            p.drawText(QRectF(0, 0, self.width(), rh), Qt.AlignCenter, tr("popup.no_outages"))
            p.end()
            return
        day_end = panel.day_start + timedelta(days=1)
        f_time, f_label = self.font_px(13, True), self.font_px(11)
        for i, iv in enumerate(rows):
            y = i * rh
            if i % 2 == 0:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(*pal.text[:3], 14))
                p.drawRoundedRect(QRectF(0, y + 1, self.width(), rh - 2), panel.px(6), panel.px(6))
            chip = QRectF(panel.px(8), y + rh * 0.25, panel.px(4), rh * 0.5)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(STATUS_COLORS.get(iv.kind, STATUS_COLORS["off"])))
            p.drawRoundedRect(chip, chip.width() / 2, chip.width() / 2)

            start = "00:00" if iv.start < panel.day_start else iv.start.strftime("%H:%M")
            end = "24:00" if iv.end > day_end else iv.end.strftime("%H:%M")
            span = f"{start} – {end}"
            x = chip.right() + panel.px(10)
            p.setFont(f_time)
            p.setPen(QColor(*pal.text))
            span_w = QFontMetrics(f_time).horizontalAdvance(span)
            p.drawText(QRectF(x, y, span_w + 2, rh), Qt.AlignLeft | Qt.AlignVCenter, span)

            p.setFont(f_label)
            p.setPen(QColor(*pal.muted))
            right = ""
            if panel.config.popup_show_durations:
                right = tr("popup.minutes", minutes=iv.duration_minutes)
            right_w = QFontMetrics(f_label).horizontalAdvance(right)
            p.drawText(QRectF(0, y, self.width() - panel.px(8), rh), Qt.AlignRight | Qt.AlignVCenter, right)
            label_x = x + span_w + panel.px(10)
            label_w = self.width() - label_x - right_w - panel.px(16)
            label = QFontMetrics(f_label).elidedText(
                status_label(iv.kind), Qt.ElideRight, max(0, int(label_w))
            )
            p.drawText(QRectF(label_x, y, max(0, label_w), rh), Qt.AlignLeft | Qt.AlignVCenter, label)
        p.end()


class SchedulePanel(QWidget):
    def __init__(
        self,
        config: AppConfig,
        on_refresh: Optional[Callable[[], None]] = None,
        on_settings: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._on_refresh = on_refresh
        self._on_settings = on_settings
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.pages: list[SchedulePage] = [SchedulePage("", "")]
        self.page_index = 0
        self.page_buttons: list[QPushButton] = []
        self.now = datetime.now().astimezone()
        self.selected_day = 0  # 0 = today, 1 = tomorrow
        self.palette_ = resolve_palette("dark", STATUS_COLORS["unknown"])
        self._status = "unknown"
        self._build()
        self.apply_config()

    # ---------------------------------------------------------------- helpers
    @property
    def scale(self) -> float:
        return self.config.popup_scale / 100.0

    def px(self, value: float) -> int:
        return max(1, round(value * self.scale))

    def font_px(self, size: float, bold: bool = False) -> QFont:
        font = QFont()
        if self.config.popup_font_family:
            font.setFamily(self.config.popup_font_family)
        font.setPixelSize(self.px(size))
        font.setBold(bold)
        return font

    @property
    def page(self) -> SchedulePage:
        return self.pages[self.page_index]

    @property
    def intervals(self) -> list[Interval]:
        return self.page.intervals

    @property
    def day_start(self) -> datetime:
        base = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        return base + timedelta(days=self.selected_day)

    @property
    def day_list(self) -> list[Interval]:
        return day_intervals(self.intervals, self.day_start)

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        root = QVBoxLayout(self)
        self._root = root

        # One button per tracked queue; hidden when there is only one.
        self.page_row = QWidget()
        self._page_layout = QHBoxLayout(self.page_row)
        self._page_layout.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.page_row)

        header = QHBoxLayout()
        self._header = header
        self.dot = QLabel("●")
        self.title_label = QLabel()
        self.status_label = QLabel()
        self.status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        header.addWidget(self.dot)
        header.addWidget(self.title_label)
        header.addStretch()
        header.addWidget(self.status_label)
        root.addLayout(header)

        # The supplier's banner (DTEK: "technical works, some services are unavailable", ...).
        self.notice_label = QLabel()
        self.notice_label.setWordWrap(True)
        self.notice_label.hide()
        root.addWidget(self.notice_label)

        days = QHBoxLayout()
        days.setSpacing(0)
        self.day_buttons = [QPushButton(), QPushButton()]
        for i, btn in enumerate(self.day_buttons):
            btn.setCheckable(True)
            btn.setObjectName("dayLeft" if i == 0 else "dayRight")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, d=i: self.select_day(d))
            days.addWidget(btn)
        root.addLayout(days)

        self.day_bar = DayBar(self)
        root.addWidget(self.day_bar)
        # Shown for days that only have DTEK's weekly template, not a published schedule.
        self.template_label = QLabel()
        self.template_label.setWordWrap(True)
        self.template_label.hide()
        root.addWidget(self.template_label)
        self.list_widget = IntervalList(self)
        root.addWidget(self.list_widget)

        self.summary_label = QLabel()
        root.addWidget(self.summary_label)

        self.source_label = QLabel()
        self.source_label.setOpenExternalLinks(True)
        self.source_label.setToolTip(DATA_SOURCE_URL)
        root.addWidget(self.source_label)

        buttons = QHBoxLayout()
        self.refresh_btn = QPushButton()
        self.settings_btn = QPushButton()
        for btn, cb in ((self.refresh_btn, self._on_refresh), (self.settings_btn, self._on_settings)):
            btn.setCursor(Qt.PointingHandCursor)
            btn.setEnabled(cb is not None)
            if cb is not None:
                btn.clicked.connect(cb)
            buttons.addWidget(btn)
        root.addLayout(buttons)

    # ----------------------------------------------------------------- config
    def apply_config(self, config: Optional[AppConfig] = None) -> None:
        if config is not None:
            self.config = config
        c = self.config
        pad = self.px(14)
        self._root.setContentsMargins(pad, pad, pad, pad)
        self._root.setSpacing(self.px(8))
        self.setFixedWidth(self.px(c.popup_width))
        self.dot.setVisible(c.popup_show_status)
        self.status_label.setVisible(c.popup_show_status)
        self.day_bar.setVisible(c.popup_show_day_bar)
        self.summary_label.setVisible(c.popup_show_summary)
        self._restyle()
        self.retranslate()

    def _restyle(self) -> None:
        c = self.config
        status_color = STATUS_COLORS.get(self._status, STATUS_COLORS["unknown"])
        pal = resolve_palette(
            c.popup_theme,
            status_color,
            c.popup_bg_opacity,
            c.popup_bg_color,
            c.popup_text_color,
            c.popup_accent_color,
        )
        self.palette_ = pal
        bg, text, muted, accent = _hex(pal.bg), _hex(pal.text), _hex(pal.muted), _hex(pal.accent)
        btn_bg = mix(bg, text, 0.10)
        btn_hover = mix(bg, text, 0.18)
        btn_text_on_accent = "#ffffff" if QColor(accent).lightness() < 170 else "#111827"
        r = self.px(8)
        fs = self.px(12)
        family = f"font-family: '{c.popup_font_family}';" if c.popup_font_family else ""
        self.setStyleSheet(
            f"""
            QLabel {{ color: {text}; background: transparent; font-size: {fs}px; {family} }}
            QPushButton {{
                background: {btn_bg}; color: {text}; border: 1px solid {mix(bg, text, 0.2)};
                border-radius: {r}px; padding: {self.px(6)}px {self.px(10)}px; font-size: {fs}px; {family}
            }}
            QPushButton:hover {{ background: {btn_hover}; }}
            QPushButton:disabled {{ color: {muted}; }}
            QPushButton#dayLeft {{ border-top-right-radius: 0; border-bottom-right-radius: 0; }}
            QPushButton#dayRight {{
                border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: none;
            }}
            QPushButton#page {{
                border-radius: {self.px(9)}px; padding: {self.px(3)}px {self.px(10)}px;
                font-size: {self.px(11)}px; min-height: {self.px(14)}px;
            }}
            QPushButton:checked {{
                background: {accent}; color: {btn_text_on_accent}; border-color: {accent};
            }}
            """
        )
        self.dot.setStyleSheet(f"color: {accent}; font-size: {self.px(12)}px;")
        self.title_label.setFont(self.font_px(14, True))
        self.title_label.setStyleSheet(f"color: {text};")
        self.status_label.setStyleSheet(f"color: {muted}; font-size: {self.px(12)}px;")
        self.summary_label.setStyleSheet(f"color: {muted}; font-size: {self.px(11)}px;")
        warn = STATUS_COLORS["possible"]
        self.notice_label.setStyleSheet(
            f"color: {text}; background: {_css_rgba((*QColor(warn).getRgb()[:3], 40))};"
            f"border-left: {self.px(3)}px solid {warn}; border-radius: {self.px(4)}px;"
            f"padding: {self.px(5)}px {self.px(8)}px; font-size: {self.px(11)}px;"
        )
        self.template_label.setStyleSheet(f"color: {muted}; font-size: {self.px(11)}px; font-style: italic;")
        self.source_label.setText(
            f'<a style="color:{muted}; text-decoration: underline;" href="{DATA_SOURCE_URL}">'
            f"{tr('popup.source')}</a>"
        )
        self.source_label.setStyleSheet(f"font-size: {self.px(10)}px;")
        self.update()

    def retranslate(self) -> None:
        self.refresh_btn.setText(tr("popup.refresh"))
        self.settings_btn.setText(tr("popup.settings"))
        self.source_label.setText(
            f'<a style="color:{_hex(self.palette_.muted)}; text-decoration: underline;" '
            f'href="{DATA_SOURCE_URL}">{tr("popup.source")}</a>'
        )
        self._refresh_texts()

    # ------------------------------------------------------------------ data
    def set_pages(self, pages: list[SchedulePage], now: datetime) -> None:
        """Stores the data without repainting (for a hidden window); keeps the selected queue."""
        pages = pages or [SchedulePage("", "")]
        selected = self.page.id
        self.pages = pages
        self.page_index = next((i for i, pg in enumerate(pages) if pg.id == selected), 0)
        self.now = now

    def update_pages(self, pages: list[SchedulePage], now: datetime) -> None:
        self.set_pages(pages, now)
        self.refresh()

    def update_schedule(self, intervals: list[Interval], now: datetime, label: str = "") -> None:
        """Single-queue shortcut (used by the settings preview)."""
        self.update_pages([SchedulePage(self.page.id, label or self.page.label, intervals)], now)

    def refresh(self) -> None:
        self._rebuild_page_buttons()
        status = compute_status(self.intervals, self.now).status
        if status != self._status:
            self._status = status
            self._restyle()
        self._refresh_texts()

    def select_page(self, index: int) -> None:
        self.page_index = max(0, min(index, len(self.pages) - 1))
        self.refresh()

    def select_day(self, day: int) -> None:
        self.selected_day = day
        self._refresh_texts()

    def _rebuild_page_buttons(self) -> None:
        labels = [pg.label for pg in self.pages] if len(self.pages) > 1 else []
        if [b.text() for b in self.page_buttons] != labels:
            for btn in self.page_buttons:
                self._page_layout.removeWidget(btn)
                btn.deleteLater()
            self.page_buttons = []
            for i, text in enumerate(labels):
                btn = QPushButton(text)
                btn.setObjectName("page")
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda _=False, n=i: self.select_page(n))
                self._page_layout.addWidget(btn)
                self.page_buttons.append(btn)
        for i, btn in enumerate(self.page_buttons):
            btn.setChecked(i == self.page_index)
        self.page_row.setVisible(bool(self.page_buttons))
        # With queue buttons the selected one already names the queue: the status moves next to the dot.
        several = bool(self.page_buttons)
        self.title_label.setVisible(not several)
        self._header.setStretchFactor(self.status_label, 1 if several else 0)
        self.status_label.setAlignment((Qt.AlignLeft if several else Qt.AlignRight) | Qt.AlignVCenter)

    def _refresh_texts(self) -> None:
        info = compute_status(self.intervals, self.now)
        self.title_label.setText(self.page.label)
        left = format_countdown(info.countdown, show_seconds=False) if info.countdown else ""
        short = status_short_label(info.status)
        self.status_label.setText(f"{short} · {left}" if left else short)

        today = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        for i, btn in enumerate(self.day_buttons):
            date = (today + timedelta(days=i)).strftime("%d.%m")
            btn.setText(tr("popup.day_today" if i == 0 else "popup.day_tomorrow", date=date))
            btn.setChecked(i == self.selected_day)

        off, possible = day_totals(self.intervals, self.day_start)
        summary = tr("popup.summary", off=f"{off:.1f}")
        if possible:
            summary += tr("popup.summary_possible", possible=f"{possible:.1f}")
        self.summary_label.setText(summary)

        self.notice_label.setText(self.page.notice)
        self.notice_label.setVisible(bool(self.page.notice))
        from_template = day_from_template(self.intervals, self.day_start)
        self.template_label.setText(tr("popup.from_template") if from_template else "")
        self.template_label.setVisible(from_template)

        self.list_widget.updateGeometry()
        self.day_bar.updateGeometry()
        self.list_widget.update()
        self.day_bar.update()
        self.adjustSize()

    # --------------------------------------------------------------- painting
    def paintEvent(self, event) -> None:  # noqa: N802
        pal = self.palette_
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(self.config.popup_corner_radius * self.scale, rect.height() / 2)
        p.setBrush(QColor(*pal.bg))
        p.setPen(QPen(QColor(*pal.border), 1) if self.config.popup_border else Qt.NoPen)
        p.drawRoundedRect(rect, radius, radius)
        p.end()


class SchedulePopup(QWidget):
    """Frameless pop-up window hosting a :class:`SchedulePanel`; closes when it loses focus."""

    def __init__(self, config: AppConfig, on_refresh, on_settings) -> None:
        super().__init__()
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.panel = SchedulePanel(config, on_refresh, self._open_settings, self)
        self._on_settings = on_settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panel)

    def _open_settings(self) -> None:
        self.hide()
        self._on_settings()

    def apply_config(self, config: Optional[AppConfig] = None) -> None:
        self.panel.apply_config(config)
        self.adjustSize()

    def retranslate(self) -> None:
        self.panel.retranslate()
        self.adjustSize()

    def update_pages(self, pages: list[SchedulePage], now: datetime) -> None:
        if self.isVisible():
            self.panel.update_pages(pages, now)
            self.adjustSize()
        else:  # keep the data; the panel is refreshed when the window is shown
            self.panel.set_pages(pages, now)

    def show_near(self, x: int, y: int, screen_rect: tuple[int, int, int, int]) -> None:
        """Shows the window next to the point (the tray icon), kept inside the screen."""
        self.panel.selected_day = 0
        self.panel.refresh()
        self.adjustSize()
        sx, sy, sw, sh = screen_rect
        px = min(max(sx + 8, x - self.width() // 2), sx + sw - self.width() - 8)
        py = y - self.height() - 16 if y - self.height() - 16 >= sy else y + 16
        py = min(max(sy + 8, py), sy + sh - self.height() - 8)
        self.move(px, py)
        self.show()
        self.activateWindow()
