# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Renders the README images into docs/images/<lang>/ without a display.

    python scripts/make_screenshots.py

Uses a fixed date and example schedule, so the images are reproducible. Nothing is read from
or written to the real ~/.power_monitor.
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QRegion,
)
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from power_monitor import config as config_module  # noqa: E402
from power_monitor import i18n  # noqa: E402
from power_monitor.config import OVERLAY_MODES, THEMES, AppConfig, QueueConfig  # noqa: E402
from power_monitor.i18n import tr  # noqa: E402
from power_monitor.models import Interval  # noqa: E402

OUT = ROOT / "docs" / "images"
TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 11, 24, 9, 20, 15, tzinfo=TZ)
SCALE = 2  # render at 2x for sharp images on high-DPI screens


def schedule() -> list[Interval]:
    day = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    spans = [(8, 10, "off"), (13, 15, "possible"), (18, 20.5, "off"), (32, 35, "off"), (41, 43, "possible")]
    return [Interval(day + timedelta(hours=a), day + timedelta(hours=b), kind) for a, b, kind in spans]


def windows() -> list[Interval]:
    """Template hours with a possible outage (Mykolaiv style: 4 of every 6 hours)."""
    day = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    return [
        Interval(day + timedelta(hours=h), day + timedelta(hours=h + 4), "window") for h in range(0, 48, 6)
    ]


def schedule_other() -> list[Interval]:
    """A second queue for the multi-queue images."""
    day = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    spans = [(12, 12.5, "possible"), (12.5, 15, "off"), (21, 23, "off")]
    return [Interval(day + timedelta(hours=a), day + timedelta(hours=b), kind) for a, b, kind in spans]


HOME_NAME = {"uk": "Дім", "ru": "Дом", "en": "Home"}  # example queue name in the images
GROUPS = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2"]


def grab(widget, window_background: bool = False) -> QImage:
    widget.adjustSize()
    image = QImage(widget.size() * SCALE, QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(SCALE)
    image.fill(Qt.transparent)
    # Children only: the widgets paint their own rounded background, the corners stay transparent.
    flags = QWidget.DrawChildren | (
        QWidget.DrawWindowBackground if window_background else QWidget.RenderFlag(0)
    )
    widget.render(image, QPoint(), QRegion(), flags)
    return image


def compose(items: list[tuple[str, QImage]], columns: int, path: Path, gap: int = 28) -> None:
    """Places captioned images on a soft "desktop" gradient and saves a PNG."""
    caption_font = QFont()
    caption_font.setPixelSize(13)
    caption_font.setBold(True)
    caption_h = 24 if any(c for c, _ in items) else 0
    fm = QFontMetrics(caption_font)
    sizes = [
        (max(img.width() / SCALE, fm.horizontalAdvance(c) + 4), img.height() / SCALE) for c, img in items
    ]
    rows = [items[i : i + columns] for i in range(0, len(items), columns)]
    row_sizes = [sizes[i : i + columns] for i in range(0, len(sizes), columns)]
    col_w = [max((rs[c][0] for rs in row_sizes if c < len(rs)), default=0) for c in range(columns)]
    row_h = [max(h for _, h in rs) + caption_h for rs in row_sizes]
    width = int(sum(col_w) + gap * (columns + 1))
    height = int(sum(row_h) + gap * (len(rows) + 1))

    canvas = QImage(width * SCALE, height * SCALE, QImage.Format_ARGB32_Premultiplied)
    canvas.setDevicePixelRatio(SCALE)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.Antialiasing)
    grad = QLinearGradient(QPointF(0, 0), QPointF(width, height))
    grad.setColorAt(0, QColor("#4b6584"))
    grad.setColorAt(1, QColor("#7f8fa6"))
    p.fillRect(QRectF(0, 0, width, height), grad)
    p.setFont(caption_font)
    y = gap
    for r, row in enumerate(rows):
        x = gap
        for c, (caption, img) in enumerate(row):
            if caption:
                p.setPen(QColor(255, 255, 255, 230))
                p.drawText(QRectF(x, y, col_w[c], caption_h - 6), Qt.AlignLeft | Qt.AlignBottom, caption)
            p.drawImage(QPointF(x, y + caption_h), img)
            x += col_w[c] + gap
        y += row_h[r] + gap
    p.end()
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(path))
    print("wrote", path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)


def render_language(lang: str) -> None:
    from power_monitor.models import compute_status, next_event_text
    from power_monitor.overlay import OverlayWidget
    from power_monitor.popup import SchedulePage, SchedulePanel
    from power_monitor.settings_dialog import SettingsDialog
    from power_monitor.toast import ToastWidget

    i18n.set_language(lang)
    out = OUT / lang
    ivs = schedule()
    wins = windows()
    countdown = ivs[0].end - NOW
    next_text = tr("next.on_at", time="10:00")
    hint = tr("hint.short_window", minutes=45, threshold=60)

    def overlay(state=None, **kw) -> QImage:
        w = OverlayWidget(QueueConfig(**kw))
        w.update_state(*(state or ("off", countdown, next_text, ivs, NOW, hint)), wins)
        return grab(w)

    compose(
        [(tr(f"overlay_mode.{m}"), overlay(overlay_mode=m)) for m in OVERLAY_MODES],
        3,
        out / "overlay-modes.png",
    )
    compose(
        [
            (tr(f"theme.{t}"), overlay(overlay_theme=t, overlay_bg_color="#312e81" if t == "custom" else ""))
            for t in THEMES
        ],
        4,
        out / "overlay-themes.png",
    )

    home = HOME_NAME[lang]
    other_ivs = schedule_other()
    pages = [
        SchedulePage("a", home, ivs, wins),
        SchedulePage("b", tr("queue.label", queue="4.1"), other_ivs, wins),
    ]

    def panel(**kw) -> QImage:
        w = SchedulePanel(AppConfig(**kw), on_refresh=lambda: None, on_settings=lambda: None)
        w.update_pages(pages, NOW)
        return grab(w)

    compose(
        [
            (tr("theme.dark"), panel()),
            (tr("theme.light"), panel(popup_theme="light")),
            (tr("theme.status"), panel(popup_theme="status")),
        ],
        3,
        out / "schedule-window.png",
    )

    toasts = [
        ToastWidget(tr("notify.off_soon.title", queue_label=home), tr("notify.off_soon.body", minutes=14, time="18:00"),
                    "#ef4444", 60000, lambda _: None),
        ToastWidget(tr("notify.on_soon.title", queue_label=tr("queue.label", queue="4.1")),
                    tr("notify.on_soon.body", minutes=5, time="10:00"), "#22c55e", 60000, lambda _: None),
    ]  # fmt: skip
    compose([("", grab(t)) for t in toasts], 1, out / "notifications.png")

    # Several queues: each with its own overlay (here: a card for home, a compact line for 4.1).
    other = compute_status(other_ivs, NOW)
    compose(
        [
            (home, overlay(name=home)),
            (
                tr("queue.label", queue="4.1"),
                overlay(
                    ("on", other.countdown, next_event_text(other), other_ivs, NOW, ""),
                    queue="4.1",
                    overlay_mode="compact",
                    overlay_theme="light",
                ),
            ),
        ],
        2,
        out / "queues-overlays.png",
    )

    cfg = AppConfig(queues=[QueueConfig(queue="4.2", name=home), QueueConfig(queue="4.1")])
    for tab, name in (
        (SettingsDialog.TAB_QUEUES, "settings-queues.png"),
        (SettingsDialog.TAB_OVERLAY_LOOK, "settings-overlay.png"),
        (SettingsDialog.TAB_POPUP, "settings-schedule-window.png"),
    ):
        dlg = SettingsDialog(cfg, {"mykolaiv": GROUPS}, initial_tab=tab, schedule=(ivs, NOW))
        dlg.show()  # let the layouts settle so the dialog gets its real (minimum) size
        QApplication.processEvents()
        dlg.adjustSize()
        QApplication.processEvents()
        compose([("", grab(dlg, window_background=True))], 1, out / name)


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    config_module.CONFIG_DIR = tmp
    config_module.CONFIG_PATH = tmp / "config.json"
    config_module.STATE_CACHE_PATH = tmp / "state.json"
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    langs = sys.argv[1:] or list(i18n.LANGUAGE_NAMES)
    for lang in langs:
        render_language(lang)


if __name__ == "__main__":
    main()
