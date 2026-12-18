# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Shared QPainter helpers used by the overlay and the schedule window."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen

from power_monitor.models import STATUS_COLORS
from power_monitor.overlay_style import mix, timeline_segments


def draw_timeline(
    p: QPainter,
    rect: QRectF,
    intervals,
    start: datetime,
    end: datetime,
    radius: Optional[float] = None,
    alpha: int = 255,
    tick_hours: int = 0,
    tick_color: Optional[QColor] = None,
    now: Optional[datetime] = None,
    now_color: Optional[QColor] = None,
    windows=(),
) -> None:
    """Draws a "power on" line with outage segments for the window [start, end).

    Only the line as a whole has rounded ends: segments are plain rectangles cut to the
    line's rounded outline, so no green shows around red/yellow segments.

    ``windows`` are hours when an outage is possible by the supplier's template (power is
    still on): they get a pale yellow tint with stripes under the outage segments.
    """
    radius = rect.height() / 2 if radius is None else min(radius, rect.height() / 2)
    outline = QPainterPath()
    outline.addRoundedRect(rect, radius, radius)

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    on = QColor(STATUS_COLORS["on"])
    on.setAlpha(alpha)
    p.fillPath(outline, on)

    if windows:
        tint = QColor(mix(STATUS_COLORS["on"], STATUS_COLORS["possible"], 0.3))
        tint.setAlpha(alpha)
        stripes = QColor(STATUS_COLORS["possible"])
        stripes.setAlpha(round(alpha * 0.8))
        for x1, x2, _ in timeline_segments(windows, start, end, rect.x(), rect.width()):
            seg = QPainterPath()
            seg.addRect(QRectF(x1, rect.y(), x2 - x1, rect.height()))
            area = outline.intersected(seg)
            p.fillPath(area, tint)
            p.fillPath(area, QBrush(stripes, Qt.BDiagPattern))

    for x1, x2, kind in timeline_segments(intervals, start, end, rect.x(), rect.width()):
        seg = QPainterPath()
        seg.addRect(QRectF(x1, rect.y(), x2 - x1, rect.height()))
        color = QColor(STATUS_COLORS.get(kind, STATUS_COLORS["off"]))
        color.setAlpha(alpha)
        p.fillPath(outline.intersected(seg), color)

    total = (end - start).total_seconds()
    if tick_hours and total > 0:
        p.setPen(QPen(tick_color or QColor(255, 255, 255, 70), 1))
        t = (start + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        while t < end:
            if t.hour % tick_hours == 0:
                x = rect.x() + (t - start).total_seconds() / total * rect.width()
                p.drawLine(QPointF(x, rect.bottom() - rect.height() * 0.3), QPointF(x, rect.bottom()))
            t += timedelta(hours=1)

    if now is not None and start <= now < end and total > 0:
        x = rect.x() + (now - start).total_seconds() / total * rect.width()
        pen = QPen(now_color or QColor("#ffffff"), max(1.5, rect.height() / 6))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(
            QPointF(x, rect.top() - rect.height() * 0.25), QPointF(x, rect.bottom() + rect.height() * 0.25)
        )
    p.restore()
