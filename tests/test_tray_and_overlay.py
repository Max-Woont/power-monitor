# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Tray icons and overlay interactions (menu, wheel, double-click)."""

from datetime import timedelta

import pytest
from conftest import make_intervals

from power_monitor import config
from power_monitor.config import OVERLAY_MODES, TRAY_ICON_STYLES, AppConfig
from power_monitor.i18n import tr
from power_monitor.models import STATUS_COLORS


@pytest.mark.parametrize("style", TRAY_ICON_STYLES)
def test_tray_icon_colour_follows_status(qapp, style):
    from power_monitor.tray_icons import make_tray_icon

    seen = set()
    for status in STATUS_COLORS:
        icon = make_tray_icon(status, style, size=64)
        assert not icon.isNull()
        img = icon.pixmap(64, 64).toImage()
        colours = {img.pixelColor(x, y).name() for x in range(0, 64, 2) for y in range(0, 64, 2)}
        assert STATUS_COLORS[status] in colours, (style, status)
        seen.add(frozenset(colours))
    assert len(seen) == len(STATUS_COLORS), "every status must look different"


def test_tray_icon_unknown_style_falls_back(qapp):
    from power_monitor.tray_icons import make_tray_icon

    assert not make_tray_icon("weird", "no-such-style").isNull()


@pytest.fixture
def overlay(qapp, day):
    from power_monitor.overlay import OverlayWidget

    w = OverlayWidget(AppConfig())
    now = day + timedelta(hours=9)
    w.update_state("off", timedelta(hours=1), "", make_intervals(day, [(8, 10, "off")]), now)
    w.changes = []
    w.config_changed.connect(lambda: w.changes.append(True))
    return w


def _menu_actions(menu):
    for act in menu.actions():
        if act.menu():
            yield from _menu_actions(act.menu())
        else:
            yield act


def test_menu_offers_every_mode_and_saves_choice(qapp, overlay):
    from PySide6.QtWidgets import QMenu

    menu = QMenu()
    overlay.populate_menu(menu)
    actions = {a.text(): a for a in _menu_actions(menu)}
    for mode in OVERLAY_MODES:
        assert tr(f"overlay_mode.{mode}") in actions
    actions[tr("overlay_mode.ring")].trigger()
    assert overlay.config.overlay_mode == "ring"
    assert overlay.changes
    assert AppConfig.load().overlay_mode == "ring", "quick settings are saved"


def test_menu_hide_and_settings(qapp, overlay):
    from PySide6.QtWidgets import QMenu

    asked = []
    overlay.settings_requested.connect(lambda: asked.append(True))
    menu = QMenu()
    overlay.populate_menu(menu)
    actions = {a.text(): a for a in _menu_actions(menu)}
    actions[tr("menu.overlay_settings")].trigger()
    actions[tr("menu.hide_overlay")].trigger()
    assert asked == [True]
    assert overlay.config.overlay_visible is False


def test_menu_toggles(qapp, overlay):
    from PySide6.QtWidgets import QMenu

    menu = QMenu()
    overlay.populate_menu(menu)
    lock = next(a for a in _menu_actions(menu) if a.text() == tr("menu.lock"))
    lock.trigger()  # checkable: triggering flips it
    assert overlay.config.overlay_lock_position is True


def _wheel(widget, up, ctrl):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    ev = QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120 if up else -120),
        Qt.NoButton, Qt.ControlModifier if ctrl else Qt.NoModifier, Qt.NoScrollPhase, False,
    )  # fmt: skip
    widget.wheelEvent(ev)


def test_ctrl_wheel_scales(qapp, overlay):
    _wheel(overlay, up=True, ctrl=True)
    assert overlay.config.overlay_scale == 110
    _wheel(overlay, up=False, ctrl=True)
    _wheel(overlay, up=False, ctrl=True)
    assert overlay.config.overlay_scale == 90
    _wheel(overlay, up=True, ctrl=False)
    assert overlay.config.overlay_scale == 90, "plain wheel does nothing"


def test_scale_is_clamped(qapp, overlay):
    lo, hi = config.INT_RANGES["overlay_scale"]
    for _ in range(50):
        _wheel(overlay, up=True, ctrl=True)
    assert overlay.config.overlay_scale == hi


def test_double_click_cycles_modes(qapp, overlay):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    ev = QMouseEvent(QMouseEvent.MouseButtonDblClick, QPointF(5, 5), QPointF(5, 5), Qt.LeftButton,
                     Qt.LeftButton, Qt.NoModifier)  # fmt: skip
    seen = []
    for _ in OVERLAY_MODES:
        seen.append(overlay.config.overlay_mode)
        overlay.mouseDoubleClickEvent(ev)
    assert seen == list(OVERLAY_MODES)
    assert overlay.config.overlay_mode == OVERLAY_MODES[0]


def test_toasts_stack_and_close(qapp):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from power_monitor.toast import ToastManager

    manager = ToastManager()
    toasts = [manager.show(f"t{i}", "message", duration_ms=60000) for i in range(6)]
    assert manager.visible_count == ToastManager.MAX_VISIBLE, "oldest toasts make room"
    alive = toasts[-ToastManager.MAX_VISIBLE :]
    ys = [t.y() for t in alive]
    assert ys == sorted(ys), "newest toast is at the bottom"
    assert all(not t.grab().isNull() for t in alive)

    click = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(3, 3), QPointF(3, 3), Qt.LeftButton,
                        Qt.LeftButton, Qt.NoModifier)  # fmt: skip
    alive[-1].mousePressEvent(click)  # clicking a toast closes it
    assert manager.visible_count == ToastManager.MAX_VISIBLE - 1
    for t in alive:
        t.close()
    assert manager.visible_count == 0


@pytest.mark.parametrize("lang", ["uk", "ru", "en"])
@pytest.mark.parametrize("mode", OVERLAY_MODES)
def test_possible_status_keeps_overlay_size(qapp, day, lang, mode):
    """The yellow-zone label must not make the overlay wider than the outage label does."""
    from power_monitor.i18n import set_language
    from power_monitor.overlay import OverlayWidget

    set_language(lang)
    ivs = make_intervals(day, [(8, 10, "possible"), (10, 12, "off")])
    sizes = {}
    for status in ("off", "possible"):
        w = OverlayWidget(AppConfig(overlay_mode=mode))
        w.update_state(status, timedelta(minutes=39), "", ivs, day + timedelta(hours=9))
        sizes[status] = w.width()
    assert sizes["possible"] == sizes["off"], sizes
