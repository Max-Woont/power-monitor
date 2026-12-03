# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QLibraryInfo, QLocale, QThread, QTimer, QTranslator
from PySide6.QtGui import QAction, QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QSystemTrayIcon

from power_monitor import autostart, i18n
from power_monitor.config import AppConfig
from power_monitor.i18n import tr
from power_monitor.models import (
    Interval,
    compute_schedule_hash,
    compute_status,
    find_next_on_window_minutes,
    next_event_text,
    parse_intervals,
    status_label,
    summarize_diff,
)
from power_monitor.notifier import NotificationManager
from power_monitor.overlay import OverlayWidget
from power_monitor.popup import SchedulePopup
from power_monitor.providers import FetchWorker, load_cached_data
from power_monitor.settings_dialog import SettingsDialog
from power_monitor.tray_icons import make_tray_icon

log = logging.getLogger(__name__)


_qt_translator: Optional[QTranslator] = None


def apply_language(setting: str) -> str:
    """Switches the app strings and Qt's own dialogs (colour picker, ...) to the chosen language."""
    global _qt_translator
    code = i18n.resolve_language(setting, QLocale.system().name())
    i18n.set_language(code)
    app = QApplication.instance()
    if app is not None:
        if _qt_translator is not None:
            app.removeTranslator(_qt_translator)
        translator = QTranslator(app)
        if translator.load(f"qtbase_{code}", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(translator)
            _qt_translator = translator
        else:
            _qt_translator = None
    return code


class PowerMonitorApp:
    def __init__(self, qt_app: QApplication, config: Optional[AppConfig] = None, start: bool = True) -> None:
        self.qt_app = qt_app
        self.config = config or AppConfig.load()
        apply_language(self.config.language)
        self.raw_data: dict = load_cached_data(self.config.region) or {}
        self.last_hash: Optional[str] = None
        self.intervals: list[Interval] = []
        self.last_status: Optional[str] = None
        self._thread: Optional[QThread] = None
        self.fetch_error = ""
        self._tooltip = ""

        self.overlay = OverlayWidget(self.config)
        self.overlay.config_changed.connect(self._sync_tray_actions)
        self.overlay.settings_requested.connect(lambda: self.open_settings(SettingsDialog.TAB_OVERLAY_LOOK))
        self.tray = QSystemTrayIcon(make_tray_icon("unknown", self.config.tray_icon_style), self.qt_app)
        self.notifier = NotificationManager(self.tray, self.config)
        self.popup = SchedulePopup(self.config, self.fetch_schedule, self.open_settings)
        self._build_tray_menu()
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        if self.raw_data:
            self._reparse()
            self.last_hash = compute_schedule_hash(self.raw_data, self.config.queue)

        self.poll_timer = QTimer()
        self.poll_timer.timeout.connect(self.fetch_schedule)
        self.ui_timer = QTimer()
        self.ui_timer.timeout.connect(self.tick_ui)
        self.tick_ui()
        if start:
            self._sync_autostart()  # also repairs the entry if the exe was moved
            self.poll_timer.start(self.config.poll_interval_min * 60 * 1000)
            self.ui_timer.start(1000)
            self.fetch_schedule()

    # ------------------------------------------------------------------ tray
    def _build_tray_menu(self) -> None:
        """(Re)creates the tray menu; called again after a language change."""
        old = self.tray.contextMenu()
        menu = QMenu()

        def action(key: str, slot, checkable: bool = False, checked: bool = False) -> QAction:
            act = QAction(tr(key), menu)
            if checkable:
                act.setCheckable(True)
                act.setChecked(checked)
            act.triggered.connect(slot)
            return act

        self.show_schedule_action = action("menu.show_schedule", lambda: self.show_popup())
        self.toggle_overlay_action = action("menu.toggle_overlay", self.toggle_overlay)
        self.click_through_action = action(
            "menu.click_through", self.toggle_click_through, True, self.config.overlay_click_through
        )
        # Quick overlay settings (mode, theme, scale, ...); rebuilt each time so check marks are current.
        self.overlay_menu = QMenu(tr("menu.overlay"), menu)
        self.overlay_menu.aboutToShow.connect(self._rebuild_overlay_menu)

        menu.addAction(self.show_schedule_action)
        menu.addSeparator()
        menu.addAction(self.toggle_overlay_action)
        menu.addAction(self.click_through_action)
        menu.addMenu(self.overlay_menu)
        menu.addSeparator()
        menu.addAction(action("menu.refresh", self.fetch_schedule))
        menu.addAction(action("menu.test_notification", self.send_test_notification))
        menu.addAction(action("menu.settings", lambda: self.open_settings()))
        menu.addSeparator()
        menu.addAction(action("menu.quit", self.qt_app.quit))
        self.tray.setContextMenu(menu)
        self._menu = menu  # QSystemTrayIcon does not take ownership
        if old is not None:
            old.deleteLater()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.show_popup(QCursor.pos())

    def show_popup(self, pos=None) -> None:
        pos = pos or QCursor.pos()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        self.popup.update_schedule(self.intervals, self._now())
        self.popup.show_near(pos.x(), pos.y(), (g.x(), g.y(), g.width(), g.height()))

    def _rebuild_overlay_menu(self) -> None:
        self.overlay_menu.clear()
        self.overlay.populate_menu(self.overlay_menu)

    def _sync_tray_actions(self) -> None:
        self.click_through_action.setChecked(self.config.overlay_click_through)

    def toggle_overlay(self) -> None:
        self.config.overlay_visible = not self.config.overlay_visible
        self.config.save()
        self.overlay.apply_config()

    def toggle_click_through(self, checked: bool) -> None:
        self.config.overlay_click_through = checked
        self.config.save()
        self.overlay.apply_config()
        self._sync_tray_actions()

    # -------------------------------------------------------------- settings
    def open_settings(self, initial_tab: int = 0) -> None:
        dlg = SettingsDialog(
            self.config,
            self.raw_data.get("groups", []),
            preview=self.overlay.apply_config,
            initial_tab=initial_tab,
            notifier=self.notifier,
            schedule=(self.intervals, self._now()) if self.intervals else None,
        )
        if dlg.exec() != QDialog.Accepted:
            self.overlay.apply_config(self.config)  # drop the live preview
            return
        old_language = self.config.language
        region_changed = dlg.apply_to_config()
        self.apply_settings(
            language_changed=self.config.language != old_language, region_changed=region_changed
        )

    def _sync_autostart(self) -> None:
        if not autostart.sync(self.config.autostart):
            self.notifier.send(
                tr("settings.autostart"), tr("notify.autostart_failed"), self._now(), force=True
            )

    def apply_settings(self, language_changed: bool = False, region_changed: bool = False) -> None:
        self._sync_autostart()
        if language_changed:
            apply_language(self.config.language)
            self._build_tray_menu()
            self.popup.retranslate()
            self._tooltip = ""
        self._sync_tray_actions()
        self.overlay.apply_config(self.config)
        self.popup.apply_config(self.config)
        self.poll_timer.setInterval(self.config.poll_interval_min * 60 * 1000)
        self.tray.setIcon(make_tray_icon(self.last_status or "unknown", self.config.tray_icon_style))
        if region_changed:
            self.last_hash = None
            self.fetch_schedule()
        else:
            self._reparse()
            self.tick_ui()

    # ------------------------------------------------------------------ data
    def _reparse(self) -> None:
        self.intervals = parse_intervals(self.raw_data, self.config.queue, self.config.treat_possible_as_off)

    def _now(self) -> datetime:
        if self.intervals:
            return datetime.now(self.intervals[0].start.tzinfo)
        return datetime.now().astimezone()

    def fetch_schedule(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        self._thread = QThread()
        self._worker = FetchWorker(self.config.region)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_fetch_success)
        self._worker.failed.connect(self._on_fetch_error)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.start()

    def _on_fetch_success(self, data: dict) -> None:
        self.fetch_error = ""
        old_intervals = self.intervals
        self.raw_data = data
        self._reparse()
        new_hash = compute_schedule_hash(data, self.config.queue)
        if self.last_hash is not None and new_hash != self.last_hash:
            queue_label = tr("queue.label", queue=self.config.queue)
            self.notifier.send(
                tr("notify.schedule_updated", queue_label=queue_label),
                summarize_diff(old_intervals, self.intervals),
                self._now(),
                kind="info",
            )
        self.last_hash = new_hash
        self.tick_ui()

    def _on_fetch_error(self, err: str) -> None:
        log.warning("Schedule fetch failed: %s", err)
        self.fetch_error = err
        self.tick_ui()

    def _set_tooltip(self, text: str) -> None:
        if self.fetch_error:
            text += "\n" + tr("tooltip.fetch_error", error=self.fetch_error[:80])
        if text != self._tooltip:  # avoid re-sending the tray icon data to the OS every second
            self._tooltip = text
            self.tray.setToolTip(text)

    def send_test_notification(self) -> None:
        channels = self.notifier.send_test()
        log.info("Test notification channels: %s\n%s", channels, self.notifier.diagnostics())

    # ------------------------------------------------------------------ tick
    def tick_ui(self, now: Optional[datetime] = None) -> None:
        now = now or self._now()
        queue_label = tr("queue.label", queue=self.config.queue)
        info = compute_status(self.intervals, now)

        if info.status == "unknown":
            self.overlay.update_state("unknown", None, tr("overlay.no_queue_data"), [], now)
            self._set_tooltip(tr("tooltip.no_data", queue_label=queue_label))
            self.popup.update_schedule([], now)
            return

        next_text = next_event_text(info)
        if self.last_status is not None and info.status != self.last_status:
            self.notifier.send(
                tr("notify.status_changed", status=status_label(info.status), queue_label=queue_label),
                next_text,
                now,
                kind=info.status,
            )
        if info.status != self.last_status:
            self.tray.setIcon(make_tray_icon(info.status, self.config.tray_icon_style))
            self.last_status = info.status

        self._check_reminders(info, now)

        short_warning = ""
        on_win = find_next_on_window_minutes(self.intervals, now)
        if on_win is not None and on_win < self.config.min_charge_window_min:
            short_warning = tr(
                "hint.short_window", minutes=on_win, threshold=self.config.min_charge_window_min
            )

        if info.countdown is not None:
            mins = int(info.countdown.total_seconds() // 60)
            left = f"{mins // 60}:{mins % 60:02d}"
        else:
            left = "--:--"
        self._set_tooltip(
            tr("tooltip.status", queue_label=queue_label, status=status_label(info.status), left=left)
        )
        self.overlay.update_state(info.status, info.countdown, next_text, self.intervals, now, short_warning)
        self.popup.update_schedule(self.intervals, now)

    def _check_reminders(self, info, now: datetime) -> None:
        if info.countdown is None or info.next_change is None:
            return
        mins_left = int(info.countdown.total_seconds() // 60)
        time = info.next_change.strftime("%H:%M")
        key = f"{info.next_change.isoformat()}_{info.next_kind}"
        cfg = self.config
        # A possible outage that runs straight into a definite one is "power goes off soon" too.
        going_off = info.status == "on" or (info.status == "possible" and info.next_kind == "off")
        if going_off and 0 < cfg.remind_before_off_min and mins_left <= cfg.remind_before_off_min:
            self.notifier.send_once(
                f"off_{key}",
                tr("notify.off_soon.title"),
                tr("notify.off_soon.body", minutes=mins_left, time=time, queue=cfg.queue),
                now,
                kind="off",
            )
        elif (
            info.status in ("off", "possible")
            and info.next_kind == "on"
            and 0 < cfg.remind_before_on_min
            and mins_left <= cfg.remind_before_on_min
        ):
            self.notifier.send_once(
                f"on_{key}",
                tr("notify.on_soon.title"),
                tr("notify.on_soon.body", minutes=mins_left, time=time),
                now,
                kind="on",
            )
