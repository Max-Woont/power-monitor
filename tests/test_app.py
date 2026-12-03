# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Application logic: status changes, reminders, tooltip, settings and the tray menu.

The app is created with ``start=False`` (no timers, no network) and a fake notifier.
"""

from datetime import timedelta

import pytest

from power_monitor.config import AppConfig
from power_monitor.i18n import CATALOGS, current_language, tr
from power_monitor.providers import save_cached_data


def raw_feed(intervals, queue="4.2"):
    items = [{"start": iv.start.isoformat(), "end": iv.end.isoformat(), "kind": iv.kind} for iv in intervals]
    return {"schedules": {queue: {"intervals": items}}, "groups": ["4.1", "4.2"]}


class FakeNotifier:
    def __init__(self):
        self.sent = []  # (title, message, kind)
        self.keys = set()

    def send(self, title, message, now, kind="info", force=False):
        self.sent.append((title, message, kind))
        return ["builtin"]

    def send_once(self, key, title, message, now, kind="info", force=False):
        if key in self.keys:
            return []
        self.keys.add(key)
        return self.send(title, message, now, kind)

    def send_test(self):
        return self.send("test", "test", None)

    def diagnostics(self):
        return ""


@pytest.fixture
def make_app(qapp, schedule):
    from power_monitor.app import PowerMonitorApp

    apps = []

    def factory(cached=True, **cfg):
        cfg.setdefault("language", "en")
        cfg.setdefault("queue", "4.2")
        config = AppConfig(**cfg)
        if cached:
            save_cached_data(config.region, raw_feed(schedule))
        app = PowerMonitorApp(qapp, config, start=False)
        app.notifier = FakeNotifier()
        apps.append(app)
        return app

    yield factory
    for app in apps:
        app.tray.hide()
        app.overlay.close()
        app.popup.close()


def at(day, hours):
    return day + timedelta(hours=hours)


def test_starts_from_cache(make_app, schedule):
    app = make_app()
    assert app.intervals == schedule
    assert app.last_hash is not None
    assert not app.poll_timer.isActive() and not app.ui_timer.isActive()


def test_no_data(make_app, day):
    app = make_app(cached=False)
    app.tick_ui(day)
    assert app.tray.toolTip() == tr("tooltip.no_data", queue_label=tr("queue.label", queue="4.2"))
    assert app.overlay._status == "unknown"


def test_status_change_notifies_once(make_app, day):
    app = make_app()
    app.tick_ui(at(day, 7))
    assert app.notifier.sent == [], "no notification for the first status"
    app.tick_ui(at(day, 8.5))
    app.tick_ui(at(day, 8.6))
    assert len(app.notifier.sent) == 1
    title, message, kind = app.notifier.sent[0]
    assert kind == "off"
    assert tr("status.off") in title
    assert message == tr("next.on_at", time="10:00")


def test_tooltip_shows_status_and_errors(make_app, day):
    app = make_app()
    app.tick_ui(at(day, 9))
    tip = app.tray.toolTip()
    assert tr("status.off") in tip and "1:00" in tip
    app.fetch_error = "timeout"
    app.tick_ui(at(day, 9))
    assert tr("tooltip.fetch_error", error="timeout") in app.tray.toolTip()


def test_reminder_before_outage(make_app, day):
    app = make_app(remind_before_off_min=15)
    app.tick_ui(at(day, 7.5))  # 30 min before: too early
    assert app.notifier.sent == []
    app.tick_ui(at(day, 7.8))  # 12 min before
    app.tick_ui(at(day, 7.9))  # same outage: no repeat
    assert [s[0] for s in app.notifier.sent] == [tr("notify.off_soon.title")]
    assert app.notifier.sent[0][1] == tr("notify.off_soon.body", minutes=12, time="08:00", queue="4.2")


def test_reminder_before_power_returns(make_app, day):
    app = make_app(remind_before_on_min=10)
    app.tick_ui(at(day, 9.9))  # inside 08-10 off, 6 min left
    titles = [s[0] for s in app.notifier.sent]
    assert tr("notify.on_soon.title") in titles


def test_reminders_can_be_off(make_app, day):
    app = make_app(remind_before_off_min=0, remind_before_on_min=0)
    for h in (7.9, 9.95):
        app.tick_ui(at(day, h))
    assert all(
        s[0] not in (tr("notify.off_soon.title"), tr("notify.on_soon.title")) for s in app.notifier.sent
    )


def test_schedule_update_notifies_with_diff(make_app, day, schedule):
    app = make_app()
    app._on_fetch_success(raw_feed(schedule))  # same data: silent
    assert app.notifier.sent == []
    changed = schedule[:1]
    app._on_fetch_success(raw_feed(changed))
    title, message, kind = app.notifier.sent[0]
    assert title == tr("notify.schedule_updated", queue_label=tr("queue.label", queue="4.2"))
    assert kind == "info" and message
    assert app.intervals == changed


def test_first_download_is_silent(make_app, schedule):
    app = make_app(cached=False)
    app._on_fetch_success(raw_feed(schedule))
    assert app.notifier.sent == []
    assert app.intervals == schedule


def test_fetch_error_keeps_data(make_app, schedule):
    app = make_app()
    app._on_fetch_error("boom")
    assert app.fetch_error == "boom"
    assert app.intervals == schedule
    app._on_fetch_success(raw_feed(schedule))
    assert app.fetch_error == ""


def menu_texts(app):
    return [a.text() for a in app.tray.contextMenu().actions() if a.text()]


def test_tray_menu(make_app):
    app = make_app()
    texts = menu_texts(app)
    for key in ("menu.show_schedule", "menu.toggle_overlay", "menu.refresh", "menu.settings", "menu.quit"):
        assert tr(key) in texts


def test_show_schedule_from_menu(make_app):
    app = make_app()
    action = next(a for a in app.tray.contextMenu().actions() if a.text() == tr("menu.show_schedule"))
    action.trigger()
    assert app.popup.isVisible()
    assert app.popup.panel.intervals == app.intervals
    app.popup.hide()


def test_language_change_retranslates(make_app):
    app = make_app()
    app.config.language = "uk"
    app.apply_settings(language_changed=True)
    assert current_language() == "uk"
    assert CATALOGS["uk"]["menu.settings"] in menu_texts(app)
    assert app.popup.panel.refresh_btn.text() == CATALOGS["uk"]["popup.refresh"]


def test_queue_change_reparses(make_app):
    app = make_app()
    app.config.queue = "4.1"  # not in the cached feed
    app.apply_settings()
    assert app.intervals == []


def test_possible_as_off(make_app):
    app = make_app()
    app.config.treat_possible_as_off = True
    app.apply_settings()
    assert {iv.kind for iv in app.intervals} == {"off"}


def test_toggle_overlay_and_click_through(make_app):
    app = make_app()
    visible = app.config.overlay_visible
    app.toggle_overlay()
    assert app.config.overlay_visible is not visible
    assert AppConfig.load().overlay_visible is not visible
    app.toggle_click_through(True)
    assert app.click_through_action.isChecked()


def test_apply_language_auto_uses_system_locale(qapp, monkeypatch):
    from power_monitor import app as app_module

    monkeypatch.setattr(app_module.QLocale, "system", lambda: app_module.QLocale("uk_UA"))
    assert app_module.apply_language("auto") == "uk"
    assert app_module.apply_language("ru") == "ru"


def test_autostart_follows_settings(make_app, fake_autostart):
    from power_monitor import autostart

    app = make_app()
    app.config.autostart = True
    app.apply_settings()
    assert fake_autostart.command == autostart.launch_command()
    app.config.autostart = False
    app.apply_settings()
    assert fake_autostart.command is None
    assert app.notifier.sent == []


def test_autostart_failure_is_reported(make_app, fake_autostart):
    app = make_app()
    fake_autostart.fail = True
    app.config.autostart = True
    app.apply_settings()
    assert [s[1] for s in app.notifier.sent] == [tr("notify.autostart_failed")]


def test_no_power_back_reminder_before_outage(make_app, day):
    """Yellow zone into red: remind that the power goes off, never "power is coming back"."""
    from conftest import make_intervals

    app = make_app(remind_before_off_min=15, remind_before_on_min=15)
    app.intervals = make_intervals(day, [(12, 14, "possible"), (14, 16, "off")])
    app.tick_ui(at(day, 13.9))
    titles = [s[0] for s in app.notifier.sent]
    assert tr("notify.on_soon.title") not in titles
    assert tr("notify.off_soon.title") in titles
    assert app.overlay._next_text == tr("next.off_at", time="14:00")
