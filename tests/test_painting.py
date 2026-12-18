# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Timeline geometry and pixels: outage segments are square, only the line's ends are rounded."""

from datetime import timedelta

import pytest
from conftest import make_intervals

from power_monitor.models import STATUS_COLORS
from power_monitor.overlay_style import timeline_segments

W, H = 240, 24  # 24 h window -> 10 px per hour


def test_segments_map_time_to_x(day):
    ivs = make_intervals(day, [(6, 12, "off"), (18, 19, "possible")])
    spans = timeline_segments(ivs, day, day + timedelta(hours=24), 0, W)
    assert spans == [(60.0, 120.0, "off"), (180.0, 190.0, "possible")]


def test_segments_clipped_to_window(day):
    ivs = make_intervals(day, [(-2, 3, "off"), (22, 26, "off"), (30, 31, "off")])
    spans = timeline_segments(ivs, day, day + timedelta(hours=24), 10, W)
    assert spans == [(10.0, 40.0, "off"), (230.0, 250.0, "off")]


def test_tiny_segments_stay_visible(day):
    ivs = [make_intervals(day, [(5, 5.001, "off")])[0]]
    ((x1, x2, _),) = timeline_segments(ivs, day, day + timedelta(hours=24), 0, W, min_width=2)
    assert x2 - x1 == pytest.approx(2)


def test_empty_window(day):
    ivs = make_intervals(day, [(1, 2, "off")])
    assert timeline_segments(ivs, day, day, 0, W) == []
    assert timeline_segments(ivs, day, day + timedelta(hours=1), 0, 0) == []


def render(qapp, intervals, start, end):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from power_monitor.painting import draw_timeline

    img = QImage(W, H, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    draw_timeline(p, QRectF(0, 0, W, H), intervals, start, end)
    p.end()
    return img


def rgb(img, x, y):
    c = img.pixelColor(x, y)
    return c.red(), c.green(), c.blue(), c.alpha()


def hex_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def test_segment_fills_full_height_with_square_corners(qapp, day):
    """The old bug: a rounded red segment let the green line show at its corners."""
    img = render(qapp, make_intervals(day, [(6, 12, "off")]), day, day + timedelta(hours=24))
    red = hex_rgb(STATUS_COLORS["off"])
    for x in (61, 90, 118):  # left edge, middle, right edge of the segment
        for y in (1, H // 2, H - 2):  # top, middle, bottom rows
            assert rgb(img, x, y)[:3] == red, (x, y)
    assert rgb(img, 130, H // 2)[:3] == hex_rgb(STATUS_COLORS["on"])


def test_line_ends_stay_rounded(qapp, day):
    img = render(qapp, make_intervals(day, [(0, 3, "off")]), day, day + timedelta(hours=24))
    assert rgb(img, 0, 0)[3] == 0, "corner outside the rounded end must stay transparent"
    assert rgb(img, W - 1, 0)[3] == 0
    assert rgb(img, 2, H // 2)[:3] == hex_rgb(STATUS_COLORS["off"]), "segment follows the rounded end"


def render_with_windows(qapp, intervals, windows, start, end):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from power_monitor.painting import draw_timeline

    img = QImage(W, H, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    draw_timeline(p, QRectF(0, 0, W, H), intervals, start, end, windows=windows)
    p.end()
    return img


def test_template_windows_are_hatched_under_outages(qapp, day):
    """Window 6-12 h with an outage 9-10 h: hatched yellow-green, the outage stays solid red."""
    end = day + timedelta(hours=24)
    img = render_with_windows(
        qapp, make_intervals(day, [(9, 10, "off")]), make_intervals(day, [(6, 12, "window")]), day, end
    )
    green = hex_rgb(STATUS_COLORS["on"])
    window_pixels = {rgb(img, x, y)[:3] for x in range(62, 88) for y in range(2, H - 2)}
    assert green not in window_pixels, "the window is tinted"
    assert len(window_pixels) >= 2, "and striped"
    assert rgb(img, 95, H // 2)[:3] == hex_rgb(STATUS_COLORS["off"]), "outages are drawn on top"
    assert rgb(img, 150, H // 2)[:3] == green, "outside the window: plain green"


def test_no_windows_means_plain_line(qapp, day):
    end = day + timedelta(hours=24)
    plain = render_with_windows(qapp, [], [], day, end)
    assert rgb(plain, 70, H // 2)[:3] == hex_rgb(STATUS_COLORS["on"])
