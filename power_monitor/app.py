# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QLibraryInfo, QLocale, QObject, QThread, QTimer, QTranslator, Slot
from PySide6.QtGui import QAction, QActionGroup, QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QSystemTrayIcon

from power_monitor import autostart, i18n
from power_monitor.config import AppConfig, QueueConfig
from power_monitor.i18n import tr
from power_monitor.models import (
    Interval,
    StatusInfo,
    compute_schedule_hash,
    compute_status,
    find_next_on_window_minutes,
    next_event_text,
    notice_text,
    parse_intervals,
    parse_windows,
    status_label,
    summarize_diff,
)
from power_monitor.notifier import NotificationManager
from power_monitor.overlay import OverlayWidget
from power_monitor.popup import SchedulePage, SchedulePopup
from power_monitor.providers import FetchWorker, is_available, load_cached_data
from power_monitor.settings_dialog import SettingsDialog
from power_monitor.tray_icons import make_tray_icon

log = logging.getLogger(__name__)

# The tray icon shows the "worst" status of all tracked queues, in this order.
STATUS_PRIORITY = ("off", "possible", "on", "unknown")
_OVERLAY_GAP = 12  # px between a new overlay and the one above it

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


def worst_status(statuses) -> str:
    present = set(statuses)
    return next((s for s in STATUS_PRIORITY if s in present), "unknown")


class _FetchRelay(QObject):
    """Lives in the GUI thread, so a worker's result is handled there (queued connection)."""

    def __init__(self, region: str, on_ok: Callable[[str, dict], None], on_err: Callable[[str, str], None]):
        super().__init__()
        self.region = region
        self._on_ok = on_ok
        self._on_err = on_err

    @Slot(dict)
    def finished(self, data: dict) -> None:
        self._on_ok(self.region, data)

    @Slot(str)
    def failed(self, err: str) -> None:
        self._on_err(self.region, err)


class QueueMonitor:
    """One tracked queue at runtime: its settings, schedule, overlay and notification memory."""

    def __init__(self, config: QueueConfig, overlay: OverlayWidget) -> None:
        self.config = config
        self.overlay = overlay
        self.intervals: list[Interval] = []
        self.windows: list[Interval] = []  # template hours with a possible outage (drawn only)
        self.has_data = False  # the feed lists this queue (it may have no outages at all)
        self.last_hash: Optional[str] = None
        self.last_status: Optional[str] = None
        self.key = config.key

    def reset(self) -> None:
        """Forget the previous schedule (the queue or its region changed)."""
        self.intervals = []
        self.windows = []
        self.has_data = False
        self.last_hash = None
        self.last_status = None
        self.key = self.config.key


class PowerMonitorApp:
    def __init__(self, qt_app: QApplication, config: Optional[AppConfig] = None, start: bool = True) -> None:
        self.qt_app = qt_app
        self.config = config or AppConfig.load()
        apply_language(self.config.language)
        self.feeds: dict[str, dict] = {}
        for region in self.config.regions:
            cached = load_cached_data(region)
            if cached:
                self.feeds[region] = cached
        self.fetch_errors: dict[str, str] = {}
        self._fetches: dict[str, tuple[QThread, FetchWorker, _FetchRelay]] = {}
        self._tooltip = ""
        self.tray_status: Optional[str] = None
        self.monitors: list[QueueMonitor] = []

        self.tray = QSystemTrayIcon(make_tray_icon("unknown", self.config.tray_icon_style), self.qt_app)
        self.notifier = NotificationManager(self.tray, self.config)
        self.popup = SchedulePopup(self.config, self.fetch_schedule, self.open_settings)
        if self._sync_monitors():
            self.config.save()
        for m in self.monitors:  # cached data counts as "already seen": no "schedule updated" at start
            feed = self.feeds.get(m.config.region)
            m.last_hash = compute_schedule_hash(feed, m.config.queue) if feed else None
        self._build_tray_menu()
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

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

    # -------------------------------------------------------------- queues
    def monitor(self, queue_id: str) -> Optional[QueueMonitor]:
        return next((m for m in self.monitors if m.config.id == queue_id), None)

    def _sync_monitors(self) -> bool:
        """Creates, updates and removes overlays so they match ``config.queues``.

        Returns True if an overlay had to be moved (so the config should be saved).
        """
        existing = {m.config.id: m for m in self.monitors}
        monitors: list[QueueMonitor] = []
        for q in self.config.queues:
            m = existing.pop(q.id, None)
            if m is None:
                m = QueueMonitor(q, self._make_overlay(q))
            else:
                m.config = q
                if m.key != q.key:
                    m.reset()
                m.overlay.apply_config(q)
            monitors.append(m)
        for gone in existing.values():
            gone.overlay.close()
            gone.overlay.deleteLater()
        self.monitors = monitors
        # A new overlay copies the look (and so the position) of another one; an overlay that sits
        # exactly where an earlier one is goes below the others instead of hiding it.
        placed: list[QueueMonitor] = []
        moved = False
        for m in self.monitors:
            if placed and any(o.overlay.pos() == m.overlay.pos() for o in placed):
                self._place_below(m, placed)
                moved = True
            placed.append(m)
        for m in self.monitors:
            self._reparse(m)
        return moved

    def _make_overlay(self, q: QueueConfig) -> OverlayWidget:
        overlay = OverlayWidget(q)
        overlay.config_changed.connect(self._on_overlay_changed)
        overlay.settings_requested.connect(
            lambda qid=q.id: self.open_settings(SettingsDialog.TAB_OVERLAY_LOOK, queue_id=qid)
        )
        return overlay

    def _place_below(self, m: QueueMonitor, others: list[QueueMonitor]) -> None:
        """Moves an overlay under the lowest of ``others`` (it becomes freely positioned)."""
        ref = max((o.overlay for o in others), key=lambda w: w.geometry().bottom())
        g = ref.geometry()
        m.config.overlay_anchor = "free"
        m.config.overlay_x = g.x()
        m.config.overlay_y = g.y() + g.height() + _OVERLAY_GAP
        m.config.sanitize()
        m.overlay.apply_config(m.config)
        # The overlay is clamped to the screen; remember where it really ended up.
        m.config.overlay_x, m.config.overlay_y = m.overlay.x(), m.overlay.y()

    def _on_overlay_changed(self) -> None:
        self.config.save()
        self._sync_tray_actions()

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
            "menu.click_through", self.toggle_click_through, True, self._all_click_through()
        )
        # Quick overlay settings (mode, theme, scale, ...); rebuilt each time so check marks are current.
        self.overlay_menu = QMenu(tr("menu.overlay"), menu)
        self.overlay_menu.aboutToShow.connect(self._rebuild_overlay_menu)
        # Which queue the tray icon follows; only shown when there are several.
        self.tray_queue_menu = QMenu(tr("menu.tray_queue"), menu)
        self.tray_queue_menu.aboutToShow.connect(self._rebuild_tray_queue_menu)

        menu.addAction(self.show_schedule_action)
        menu.addSeparator()
        menu.addAction(self.toggle_overlay_action)
        menu.addAction(self.click_through_action)
        menu.addMenu(self.overlay_menu)
        self.tray_queue_menu_action = menu.addMenu(self.tray_queue_menu)
        self.tray_queue_menu_action.setVisible(len(self.config.queues) > 1)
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

    def _pages(self) -> list[SchedulePage]:
        return [
            SchedulePage(
                m.config.id,
                m.config.label(),
                m.intervals,
                m.windows,
                notice_text(self.feeds.get(m.config.region, {})),
            )
            for m in self.monitors
        ]

    def show_popup(self, pos=None) -> None:
        pos = pos or QCursor.pos()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        self.popup.update_pages(self._pages(), self._now())
        self.popup.show_near(pos.x(), pos.y(), (g.x(), g.y(), g.width(), g.height()))

    def _rebuild_overlay_menu(self) -> None:
        """One queue: its overlay menu directly. Several: a submenu per queue."""
        self.overlay_menu.clear()
        if len(self.monitors) == 1:
            self.monitors[0].overlay.populate_menu(self.overlay_menu)
            return
        for m in self.monitors:
            m.overlay.populate_menu(self.overlay_menu.addMenu(m.config.label()))

    def _rebuild_tray_queue_menu(self) -> None:
        self.tray_queue_menu.clear()
        group = QActionGroup(self.tray_queue_menu)
        choices = [("", tr("tray_queue.all")), *((q.id, q.label()) for q in self.config.queues)]
        for qid, text in choices:
            act = QAction(text, self.tray_queue_menu, checkable=True, checked=self.config.tray_queue == qid)
            act.triggered.connect(lambda _=False, v=qid: self.set_tray_queue(v))
            group.addAction(act)
            self.tray_queue_menu.addAction(act)

    def set_tray_queue(self, queue_id: str) -> None:
        """Makes the tray icon follow one queue ("" = the worst status of all queues)."""
        self.config.tray_queue = queue_id
        self.config.sanitize()
        self.config.save()
        self.tick_ui()

    def _all_click_through(self) -> bool:
        return all(q.overlay_click_through for q in self.config.queues)

    def _sync_tray_actions(self) -> None:
        self.click_through_action.setChecked(self._all_click_through())
        self.tray_queue_menu_action.setVisible(len(self.config.queues) > 1)

    def toggle_overlay(self) -> None:
        """Hides every overlay if any is shown, otherwise shows them all."""
        show = not any(q.overlay_visible for q in self.config.queues)
        for m in self.monitors:
            m.config.overlay_visible = show
            m.overlay.apply_config()
        self.config.save()

    def toggle_click_through(self, checked: bool) -> None:
        for m in self.monitors:
            m.config.overlay_click_through = checked
            m.overlay.apply_config()
        self.config.save()
        self._sync_tray_actions()

    # -------------------------------------------------------------- settings
    def available_groups(self) -> dict[str, list[str]]:
        return {region: list(feed.get("groups") or []) for region, feed in self.feeds.items()}

    def open_settings(self, initial_tab: int = 0, queue_id: Optional[str] = None) -> None:
        first = self.monitors[0] if self.monitors else None
        dlg = SettingsDialog(
            self.config,
            self.available_groups(),
            preview=self._preview_overlays,
            initial_tab=initial_tab,
            notifier=self.notifier,
            schedule=(first.intervals, self._now()) if first and first.intervals else None,
            queue_id=queue_id,
        )
        if dlg.exec() != QDialog.Accepted:
            for m in self.monitors:  # drop the live preview
                m.overlay.apply_config(m.config)
            return
        old_language = self.config.language
        dlg.apply_to_config()
        self.apply_settings(language_changed=self.config.language != old_language)

    def _preview_overlays(self, draft: AppConfig) -> None:
        """Live preview from the settings dialog: shows draft looks on the existing overlays."""
        for q in draft.queues:
            m = self.monitor(q.id)
            if m is not None:
                m.overlay.apply_config(q)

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
        self._sync_monitors()
        self.config.save()  # new overlays may have been placed
        self._sync_tray_actions()
        self.popup.apply_config(self.config)
        self.poll_timer.setInterval(self.config.poll_interval_min * 60 * 1000)
        self.tray_status = None  # redraw the icon (style may have changed)
        if region_changed or any(r not in self.feeds and is_available(r) for r in self.config.regions):
            self.fetch_schedule()
        self.tick_ui()

    # ------------------------------------------------------------------ data
    def _reparse(self, m: QueueMonitor) -> None:
        feed = self.feeds.get(m.config.region, {})
        m.intervals = parse_intervals(feed, m.config.queue, self.config.treat_possible_as_off)
        m.windows = parse_windows(feed, m.config.queue) if self.config.show_outage_windows else []
        m.has_data = m.config.queue in (feed.get("schedules") or {})

    def _now(self) -> datetime:
        for m in self.monitors:
            if m.intervals:
                return datetime.now(m.intervals[0].start.tzinfo)
        return datetime.now().astimezone()

    def fetch_schedule(self) -> None:
        """Downloads the schedule of every tracked region (one download per region).

        Regions without a working source are skipped; their queues show "temporarily unavailable".
        """
        for region in self.config.regions:
            if not is_available(region):
                continue
            running = self._fetches.get(region)
            if running is not None and running[0].isRunning():
                continue
            thread = QThread()
            worker = FetchWorker(region)
            relay = _FetchRelay(region, self._on_fetch_success, self._on_fetch_error)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.finished.connect(relay.finished)
            worker.failed.connect(relay.failed)
            worker.finished.connect(thread.quit)
            worker.failed.connect(thread.quit)
            self._fetches[region] = (thread, worker, relay)
            thread.start()

    def _on_fetch_success(self, region: str, data: dict) -> None:
        self.fetch_errors.pop(region, None)
        self.feeds[region] = data
        for m in self.monitors:
            if m.config.region != region:
                continue
            old_intervals = m.intervals
            self._reparse(m)
            new_hash = compute_schedule_hash(data, m.config.queue)
            if m.last_hash is not None and new_hash != m.last_hash and m.config.notify_enabled:
                self.notifier.send(
                    tr("notify.schedule_updated", queue_label=m.config.label()),
                    summarize_diff(old_intervals, m.intervals),
                    self._now(),
                    kind="info",
                )
            m.last_hash = new_hash
        self.tick_ui()

    def _on_fetch_error(self, region: str, err: str) -> None:
        log.warning("Schedule fetch failed for %s: %s", region, err)
        self.fetch_errors[region] = err
        self.tick_ui()

    def _set_tooltip(self, text: str) -> None:
        if self.fetch_errors:
            text += "\n" + tr("tooltip.fetch_error", error=next(iter(self.fetch_errors.values()))[:80])
        if text != self._tooltip:  # avoid re-sending the tray icon data to the OS every second
            self._tooltip = text
            self.tray.setToolTip(text)

    def send_test_notification(self) -> None:
        channels = self.notifier.send_test()
        log.info("Test notification channels: %s\n%s", channels, self.notifier.diagnostics())

    # ------------------------------------------------------------------ tick
    def tick_ui(self, now: Optional[datetime] = None) -> None:
        now = now or self._now()
        lines: dict[str, str] = {}
        statuses: dict[str, str] = {}
        for m in self.monitors:
            statuses[m.config.id], lines[m.config.id] = self._tick_queue(m, now)
        followed = self.config.tray_queue
        if followed in statuses:  # the icon follows one queue; its line goes first in the tooltip
            status = statuses[followed]
            order = [followed, *(qid for qid in lines if qid != followed)]
        else:
            status = worst_status(statuses.values())
            order = list(lines)
        if status != self.tray_status:
            self.tray.setIcon(make_tray_icon(status, self.config.tray_icon_style))
            self.tray_status = status
        self._set_tooltip("\n".join(lines[qid] for qid in order))
        self.popup.update_pages(self._pages(), now)

    def _tick_queue(self, m: QueueMonitor, now: datetime) -> tuple[str, str]:
        """Updates one queue's overlay and notifications; returns its status and tooltip line."""
        q = m.config
        info = compute_status(m.intervals, now)
        if info.status == "unknown" and m.has_data:  # the queue is in the feed, just no outages
            info = StatusInfo("on", None, "", None)
        if not is_available(q.region):  # its data source stopped working (outages-data)
            m.overlay.update_state("unknown", None, tr("overlay.region_unavailable"), [], now)
            return "unknown", tr("tooltip.region_unavailable", queue_label=q.label())
        if info.status == "unknown":
            m.overlay.update_state("unknown", None, tr("overlay.no_queue_data"), [], now)
            return "unknown", tr("tooltip.no_data", queue_label=q.label())

        next_text = next_event_text(info)
        if m.last_status is not None and info.status != m.last_status and q.notify_enabled:
            self.notifier.send(
                tr("notify.status_changed", status=status_label(info.status), queue_label=q.label()),
                next_text,
                now,
                kind=info.status,
            )
        m.last_status = info.status
        if q.notify_enabled:
            self._check_reminders(m, info, now)
            self._check_window_reminder(m, now)

        short_warning = ""
        on_win = find_next_on_window_minutes(m.intervals, now)
        if on_win is not None and on_win < self.config.min_charge_window_min:
            short_warning = tr(
                "hint.short_window", minutes=on_win, threshold=self.config.min_charge_window_min
            )

        if info.countdown is not None:
            mins = int(info.countdown.total_seconds() // 60)
            left = f"{mins // 60}:{mins % 60:02d}"
        else:
            left = "--:--"
        m.overlay.update_state(
            info.status, info.countdown, next_text, m.intervals, now, short_warning, m.windows
        )
        return info.status, tr(
            "tooltip.status", queue_label=q.label(), status=status_label(info.status), left=left
        )

    def _check_reminders(self, m: QueueMonitor, info: StatusInfo, now: datetime) -> None:
        if info.countdown is None or info.next_change is None:
            return
        q = m.config
        mins_left = int(info.countdown.total_seconds() // 60)
        time = info.next_change.strftime("%H:%M")
        key = f"{q.id}_{info.next_change.isoformat()}_{info.next_kind}"
        # A possible outage that runs straight into a definite one is "power goes off soon" too.
        going_off = info.status == "on" or (info.status == "possible" and info.next_kind == "off")
        if going_off and 0 < q.remind_before_off_min and mins_left <= q.remind_before_off_min:
            self.notifier.send_once(
                f"off_{key}",
                tr("notify.off_soon.title", queue_label=q.label()),
                tr("notify.off_soon.body", minutes=mins_left, time=time),
                now,
                kind="off",
            )
        elif (
            info.status in ("off", "possible")
            and info.next_kind == "on"
            and 0 < q.remind_before_on_min
            and mins_left <= q.remind_before_on_min
        ):
            self.notifier.send_once(
                f"on_{key}",
                tr("notify.on_soon.title", queue_label=q.label()),
                tr("notify.on_soon.body", minutes=mins_left, time=time),
                now,
                kind="on",
            )

    def _check_window_reminder(self, m: QueueMonitor, now: datetime) -> None:
        """Reminds before hours when an outage is possible by the template (Mykolaiv).

        Skipped when the schedule itself has an outage (or a possible one) at that moment: then the
        "outage soon" reminder already covers it.
        """
        q = m.config
        if q.remind_before_window_min <= 0:
            return
        upcoming = next((w for w in m.windows if w.start > now), None)
        if upcoming is None:
            return
        mins_left = int((upcoming.start - now).total_seconds() // 60)
        if mins_left > q.remind_before_window_min:
            return
        if compute_status(m.intervals, upcoming.start).status != "on":
            return
        self.notifier.send_once(
            f"window_{q.id}_{upcoming.start.isoformat()}",
            tr("notify.window_soon.title", queue_label=q.label()),
            tr(
                "notify.window_soon.body",
                minutes=mins_left,
                start=upcoming.start.strftime("%H:%M"),
                end=upcoming.end.strftime("%H:%M"),
            ),
            now,
            kind="possible",
        )
