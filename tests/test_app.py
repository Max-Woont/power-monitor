# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Application logic: queues, status changes, reminders, tooltip, settings and the tray menu.

The app is created with ``start=False`` (no timers, no network) and a fake notifier.
"""

from datetime import timedelta

import pytest
from conftest import make_intervals

from power_monitor.config import AppConfig, QueueConfig
from power_monitor.i18n import CATALOGS, current_language, tr


def raw_feed(schedules: dict):
    """``{queue: [Interval, ...]}`` -> a feed in the outages-data format."""
    return {
        "schedules": {
            queue: {
                "intervals": [
                    {"start": iv.start.isoformat(), "end": iv.end.isoformat(), "kind": iv.kind} for iv in ivs
                ]
            }
            for queue, ivs in schedules.items()
        },
        "groups": sorted(schedules),
    }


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

    def titles(self):
        return [s[0] for s in self.sent]


@pytest.fixture
def feeds(day, schedule):
    return {
        "mykolaiv": raw_feed({"4.2": schedule, "4.1": make_intervals(day, [(13, 16, "off")])}),
        "ztoe": raw_feed({"1.1": make_intervals(day, [(0, 2, "off")])}),
    }


@pytest.fixture
def make_app(qapp, feeds, monkeypatch):
    """The app with ``feeds`` as the last downloaded data. ``regions`` adds available regions,
    to test several regions although only Mykolaiv has a working source now."""
    from power_monitor import app as app_module
    from power_monitor import config as config_module
    from power_monitor.app import PowerMonitorApp

    apps = []

    def factory(queues=None, cached=True, regions=(), **cfg):
        cfg.setdefault("language", "en")
        config = AppConfig(queues=queues or [QueueConfig(queue="4.2")], **cfg)
        available = ("mykolaiv", *regions)
        monkeypatch.setattr(config_module, "AVAILABLE_REGIONS", available)
        cache = {r: f for r, f in feeds.items() if r in available} if cached else {}
        monkeypatch.setattr(app_module, "load_cached_data", lambda region: cache.get(region))
        app = PowerMonitorApp(qapp, config, start=False)
        app.notifier = FakeNotifier()
        apps.append(app)
        return app

    yield factory
    for app in apps:
        app.tray.hide()
        for m in app.monitors:
            m.overlay.close()
        app.popup.close()


def at(day, hours):
    return day + timedelta(hours=hours)


def label(queue):
    return tr("queue.label", queue=queue)


# ---------------------------------------------------------------- one queue
def test_starts_from_cache(make_app, schedule):
    app = make_app()
    (m,) = app.monitors
    assert m.intervals == schedule
    assert m.last_hash is not None
    assert not app.poll_timer.isActive() and not app.ui_timer.isActive()


def test_no_data(make_app, day):
    app = make_app(cached=False)
    app.tick_ui(day)
    assert app.tray.toolTip() == tr("tooltip.no_data", queue_label=label("4.2"))
    assert app.monitors[0].overlay._status == "unknown"
    assert app.tray_status == "unknown"


def test_status_change_notifies_once(make_app, day):
    app = make_app()
    app.tick_ui(at(day, 7))
    assert app.notifier.sent == [], "no notification for the first status"
    app.tick_ui(at(day, 8.5))
    app.tick_ui(at(day, 8.6))
    assert len(app.notifier.sent) == 1
    title, message, kind = app.notifier.sent[0]
    assert kind == "off"
    assert title == tr("notify.status_changed", status=tr("status.off"), queue_label=label("4.2"))
    assert message == tr("next.on_at", time="10:00")


def test_tooltip_shows_status_and_errors(make_app, day):
    app = make_app()
    app.tick_ui(at(day, 9))
    tip = app.tray.toolTip()
    assert tr("status.off") in tip and "1:00" in tip
    app._on_fetch_error("mykolaiv", "timeout")
    assert tr("tooltip.fetch_error", error="timeout") in app.tray.toolTip()


def test_reminder_before_outage(make_app, day):
    app = make_app([QueueConfig(queue="4.2", remind_before_off_min=15)])
    app.tick_ui(at(day, 7.5))  # 30 min before: too early
    assert app.notifier.sent == []
    app.tick_ui(at(day, 7.8))  # 12 min before
    app.tick_ui(at(day, 7.9))  # same outage: no repeat
    assert app.notifier.titles() == [tr("notify.off_soon.title", queue_label=label("4.2"))]
    assert app.notifier.sent[0][1] == tr("notify.off_soon.body", minutes=12, time="08:00")


def test_reminder_before_power_returns(make_app, day):
    app = make_app([QueueConfig(queue="4.2", remind_before_on_min=10)])
    app.tick_ui(at(day, 9.9))  # inside 08-10 off, 6 min left
    assert tr("notify.on_soon.title", queue_label=label("4.2")) in app.notifier.titles()


def test_reminders_can_be_off(make_app, day):
    app = make_app([QueueConfig(queue="4.2", remind_before_off_min=0, remind_before_on_min=0)])
    for h in (7.9, 9.95):
        app.tick_ui(at(day, h))
    assert not any("soon" in t or "Скоро" in t for t in app.notifier.titles())
    assert all(kind != "on" or "status" in t for t, _, kind in app.notifier.sent)


def test_no_power_back_reminder_before_outage(make_app, day):
    """Yellow zone into red: remind that the power goes off, never "power is coming back"."""
    app = make_app([QueueConfig(queue="4.2", remind_before_off_min=15, remind_before_on_min=15)])
    m = app.monitors[0]
    m.intervals = make_intervals(day, [(12, 14, "possible"), (14, 16, "off")])
    app.tick_ui(at(day, 13.9))
    titles = app.notifier.titles()
    assert tr("notify.on_soon.title", queue_label=label("4.2")) not in titles
    assert tr("notify.off_soon.title", queue_label=label("4.2")) in titles
    assert m.overlay._next_text == tr("next.off_at", time="14:00")


def test_schedule_update_notifies_with_diff(make_app, feeds, schedule):
    app = make_app()
    app._on_fetch_success("mykolaiv", feeds["mykolaiv"])  # same data: silent
    assert app.notifier.sent == []
    app._on_fetch_success("mykolaiv", raw_feed({"4.2": schedule[:1]}))
    title, message, kind = app.notifier.sent[0]
    assert title == tr("notify.schedule_updated", queue_label=label("4.2"))
    assert kind == "info" and message
    assert app.monitors[0].intervals == schedule[:1]


def test_first_download_is_silent(make_app, feeds, schedule):
    app = make_app(cached=False)
    app._on_fetch_success("mykolaiv", feeds["mykolaiv"])
    assert app.notifier.sent == []
    assert app.monitors[0].intervals == schedule


def test_fetch_error_keeps_data(make_app, feeds, schedule):
    app = make_app()
    app._on_fetch_error("mykolaiv", "boom")
    assert app.fetch_errors == {"mykolaiv": "boom"}
    assert app.monitors[0].intervals == schedule
    app._on_fetch_success("mykolaiv", feeds["mykolaiv"])
    assert app.fetch_errors == {}


def menu_texts(menu):
    return [a.text() for a in menu.actions() if a.text()]


def test_tray_menu(make_app):
    app = make_app()
    texts = menu_texts(app.tray.contextMenu())
    for key in ("menu.show_schedule", "menu.toggle_overlay", "menu.refresh", "menu.settings", "menu.quit"):
        assert tr(key) in texts


def test_show_schedule_from_menu(make_app):
    app = make_app()
    action = next(a for a in app.tray.contextMenu().actions() if a.text() == tr("menu.show_schedule"))
    action.trigger()
    assert app.popup.isVisible()
    assert app.popup.panel.intervals == app.monitors[0].intervals
    assert app.popup.panel.page_buttons == []
    app.popup.hide()


def test_language_change_retranslates(make_app):
    app = make_app()
    app.config.language = "uk"
    app.apply_settings(language_changed=True)
    assert current_language() == "uk"
    assert CATALOGS["uk"]["menu.settings"] in menu_texts(app.tray.contextMenu())
    assert app.popup.panel.refresh_btn.text() == CATALOGS["uk"]["popup.refresh"]


def test_queue_change_reparses(make_app):
    app = make_app()
    app.config.queues[0].queue = "9.9"  # not in the cached feed
    app.apply_settings()
    assert app.monitors[0].intervals == []
    assert app.monitors[0].last_hash is None, "a different queue starts fresh"


def test_possible_as_off(make_app):
    app = make_app()
    app.config.treat_possible_as_off = True
    app.apply_settings()
    assert {iv.kind for iv in app.monitors[0].intervals} == {"off"}


def test_toggle_overlay_and_click_through(make_app):
    app = make_app()
    app.toggle_overlay()
    assert app.config.queues[0].overlay_visible is False
    assert AppConfig.load().queues[0].overlay_visible is False
    app.toggle_click_through(True)
    assert app.click_through_action.isChecked()


def test_overlay_quick_settings_are_saved(make_app):
    from PySide6.QtWidgets import QMenu

    app = make_app()
    menu = QMenu()
    app.monitors[0].overlay.populate_menu(menu)
    ring = next(a for m in [menu] for sub in m.actions() if sub.menu() for a in sub.menu().actions()
                if a.text() == tr("overlay_mode.ring"))  # fmt: skip
    ring.trigger()
    assert AppConfig.load().queues[0].overlay_mode == "ring"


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


# ----------------------------------------------------------- several queues
@pytest.fixture
def three(make_app):
    return make_app(
        [
            QueueConfig(queue="4.2", name="Home"),
            QueueConfig(queue="4.1"),
            QueueConfig(region="ztoe", queue="1.1", name="Dacha"),
        ],
        regions=("ztoe",),
    )


def test_each_queue_has_its_own_overlay_and_schedule(three, day, schedule):
    assert len(three.monitors) == 3
    assert len({id(m.overlay) for m in three.monitors}) == 3
    assert three.monitors[0].intervals == schedule
    assert [(iv.start.hour, iv.end.hour) for iv in three.monitors[1].intervals] == [(13, 16)]
    assert [(iv.start.hour, iv.end.hour) for iv in three.monitors[2].intervals] == [(0, 2)], "another region"
    three.tick_ui(at(day, 9))
    assert [m.overlay._status for m in three.monitors] == ["off", "on", "on"]
    assert three.monitors[1].overlay._queue_text() == tr("queue.short", queue="4.1")
    assert three.monitors[0].overlay._queue_text() == "Home"


def test_tray_icon_shows_the_worst_status(three, day):
    three.tick_ui(at(day, 11))  # all on
    assert three.tray_status == "on"
    three.tick_ui(at(day, 14))  # 4.2 possible, 4.1 off
    assert three.tray_status == "off"
    three.monitors[1].intervals = []
    three.tick_ui(at(day, 14))
    assert three.tray_status == "possible"


def test_worst_status_order():
    from power_monitor.app import worst_status

    assert worst_status(["on", "unknown"]) == "on"
    assert worst_status(["possible", "on"]) == "possible"
    assert worst_status(["on", "off", "possible"]) == "off"
    assert worst_status(["unknown"]) == worst_status([]) == "unknown"


def test_tooltip_lists_every_queue(three, day):
    three.tick_ui(at(day, 9))
    lines = three.tray.toolTip().splitlines()
    assert [ln.split(" · ")[0] for ln in lines] == ["Home", label("4.1"), "Dacha"]


def test_notifications_are_per_queue(three, day):
    three.tick_ui(at(day, 12.9))
    three.tick_ui(at(day, 13.1))  # 4.2: on -> possible, 4.1: on -> off
    titles = three.notifier.titles()
    assert tr("notify.status_changed", status=tr("status.possible"), queue_label="Home") in titles
    assert tr("notify.status_changed", status=tr("status.off"), queue_label=label("4.1")) in titles
    assert not any("Dacha" in t for t in titles)


def test_reminders_are_per_queue(make_app, day):
    app = make_app(
        [
            QueueConfig(queue="4.2", remind_before_off_min=15),
            QueueConfig(queue="4.1", remind_before_off_min=60),
        ]
    )
    app.tick_ui(at(day, 12.3))  # 4.1 goes off at 13:00 (42 min), 4.2 possible at 13:00 too
    titles = app.notifier.titles()
    assert titles == [tr("notify.off_soon.title", queue_label=label("4.1"))]


def test_notifications_can_be_off_for_one_queue(make_app, day):
    app = make_app([QueueConfig(queue="4.2", name="Home"), QueueConfig(queue="4.1", notify_enabled=False)])
    app.tick_ui(at(day, 12.9))
    app.tick_ui(at(day, 13.1))
    assert all(label("4.1") not in t for t in app.notifier.titles())
    assert any("Home" in t for t in app.notifier.titles())


def test_schedule_update_only_for_changed_queue(three, feeds, day):
    changed = raw_feed(
        {"4.2": make_intervals(day, [(1, 2, "off")]), "4.1": make_intervals(day, [(13, 16, "off")])}
    )
    three._on_fetch_success("mykolaiv", changed)
    assert three.notifier.titles() == [tr("notify.schedule_updated", queue_label="Home")]


def test_one_download_per_region(three, monkeypatch):
    started = []
    from power_monitor import app as app_module

    class FakeThread:
        def __init__(self):
            self.started = type("S", (), {"connect": lambda *a: None})()

        def isRunning(self):  # noqa: N802
            return True

        def start(self):
            started.append(True)

        def quit(self):
            pass

    class FakeWorker:
        def __init__(self, region):
            started.append(region)
            self.finished = self.failed = type("S", (), {"connect": lambda *a: None})()

        def moveToThread(self, thread):  # noqa: N802
            pass

        def run(self):
            pass

    monkeypatch.setattr(app_module, "QThread", FakeThread)
    monkeypatch.setattr(app_module, "FetchWorker", FakeWorker)
    three.fetch_schedule()
    assert [s for s in started if isinstance(s, str)] == ["mykolaiv", "ztoe"]
    started.clear()
    three.fetch_schedule()  # still running: not started twice
    assert started == []


def test_popup_has_a_page_per_queue(three, day):
    three.tick_ui(at(day, 9))
    three.show_popup()
    panel = three.popup.panel
    assert [b.text() for b in panel.page_buttons] == ["Home", label("4.1"), "Dacha"]
    panel.select_page(2)
    assert panel.title_label.text() == "Dacha"
    three.popup.hide()


def test_new_overlays_do_not_cover_each_other(three):
    rects = [m.overlay.geometry() for m in three.monitors]
    for i, a in enumerate(rects):
        for b in rects[i + 1 :]:
            assert not a.intersects(b), (a, b)
    assert AppConfig.load().queues[1].overlay_y > AppConfig.load().queues[0].overlay_y, "placement is saved"


def test_adding_and_removing_queues_at_runtime(make_app):
    app = make_app()
    first_overlay = app.monitors[0].overlay
    app.config.queues.append(app.config.queues[0].copy_for_new_queue("4.1"))
    app.apply_settings()
    assert len(app.monitors) == 2
    assert app.monitors[0].overlay is first_overlay, "existing overlays are kept"
    assert not app.monitors[0].overlay.geometry().intersects(app.monitors[1].overlay.geometry())

    removed = app.monitors[0].overlay
    del app.config.queues[0]
    app.apply_settings()
    assert len(app.monitors) == 1 and app.monitors[0].config.queue == "4.1"
    assert not removed.isVisible()


def test_new_region_is_downloaded(make_app, monkeypatch):
    app = make_app(regions=("ztoe",))
    calls = []
    monkeypatch.setattr(app, "fetch_schedule", lambda: calls.append(True))
    app.config.queues.append(QueueConfig(region="ztoe", queue="1.1"))
    app.apply_settings()
    assert calls == [True]


def test_unavailable_region_is_not_downloaded(make_app, monkeypatch):
    app = make_app()
    calls = []
    monkeypatch.setattr(app, "fetch_schedule", lambda: calls.append(True))
    app.config.queues.append(QueueConfig(region="dtek-kem", queue="1.1"))
    app.apply_settings()
    assert calls == [], "nothing to download for a region without a source"


def test_overlay_menu_per_queue(three):
    three._rebuild_overlay_menu()
    subs = [a.text() for a in three.overlay_menu.actions() if a.menu()]
    assert subs == ["Home", label("4.1"), "Dacha"]


def test_toggle_overlay_hides_all_then_shows_all(three):
    three.config.queues[1].overlay_visible = False
    three.toggle_overlay()  # one still visible -> hide all
    assert not any(q.overlay_visible for q in three.config.queues)
    three.toggle_overlay()
    assert all(q.overlay_visible for q in three.config.queues)


def test_settings_preview_and_cancel_per_queue(three):
    draft = three.config.copy()
    draft.queues[1].overlay_mode = "ring"
    three._preview_overlays(draft)
    assert three.monitors[1].overlay.config.overlay_mode == "ring"
    assert three.monitors[0].overlay.config.overlay_mode == "full"
    assert three.config.queues[1].overlay_mode == "full", "the live config is untouched"
    for m in three.monitors:  # what Cancel does
        m.overlay.apply_config(m.config)
    assert all(m.overlay.config is q for m, q in zip(three.monitors, three.config.queues, strict=True))
    assert three.monitors[1].overlay.config.overlay_mode == "full"


# ------------------------------------------------------- tray icon follows a queue
def test_tray_icon_can_follow_one_queue(three, day):
    three.set_tray_queue(three.config.queues[2].id)  # Dacha: on at 14:00
    three.tick_ui(at(day, 14))
    assert three.tray_status == "on", "not the worst status any more"
    assert three.tray.toolTip().splitlines()[0].startswith("Dacha · "), "the followed queue comes first"
    assert AppConfig.load().tray_queue == three.config.queues[2].id

    three.set_tray_queue("")
    three.tick_ui(at(day, 14))
    assert three.tray_status == "off"
    assert three.tray.toolTip().splitlines()[0].startswith("Home · ")


def test_tray_queue_menu(three):
    assert three.tray_queue_menu_action.isVisible()
    three._rebuild_tray_queue_menu()
    actions = three.tray_queue_menu.actions()
    assert [a.text() for a in actions] == [tr("tray_queue.all"), "Home", label("4.1"), "Dacha"]
    assert actions[0].isChecked()
    actions[3].trigger()
    assert three.config.tray_queue == three.config.queues[2].id
    three._rebuild_tray_queue_menu()
    assert [a.isChecked() for a in three.tray_queue_menu.actions()] == [False, False, False, True]


def test_tray_queue_menu_hidden_with_one_queue(make_app):
    assert not make_app().tray_queue_menu_action.isVisible()


def test_removing_the_followed_queue_falls_back_to_all(three, day):
    three.set_tray_queue(three.config.queues[2].id)
    del three.config.queues[2]
    three.config.sanitize()
    three.apply_settings()
    assert three.config.tray_queue == ""
    three.tick_ui(at(day, 14))
    assert three.tray_status == "off"
    assert three.tray_queue_menu_action.isVisible()
    del three.config.queues[1]
    three.apply_settings()
    assert not three.tray_queue_menu_action.isVisible()


# ------------------------------------------------------- outage template windows
def test_template_windows_reach_overlay_and_popup(make_app, day, feeds):
    feed = feeds["mykolaiv"]
    feed["schedules"]["4.2"]["windows"] = [
        {"start": at(day, 6).isoformat(), "end": at(day, 12).isoformat(), "kind": "window"}
    ]
    app = make_app()
    app._on_fetch_success("mykolaiv", feed)
    m = app.monitors[0]
    assert [(w.start.hour, w.end.hour) for w in m.windows] == [(6, 12)]
    app.tick_ui(at(day, 7))
    assert m.overlay._windows == m.windows
    assert app._pages()[0].windows == m.windows
    assert m.overlay._status == "on", "a window alone is not an outage"
    assert app.notifier.sent == []

    app.config.show_outage_windows = False
    app.apply_settings()
    app.tick_ui(at(day, 7))
    assert m.windows == [] and m.overlay._windows == []


def test_queue_without_outages_has_power_not_no_data(make_app, day, feeds):
    feeds["mykolaiv"]["schedules"]["5.1"] = {"intervals": []}
    app = make_app([QueueConfig(queue="5.1"), QueueConfig(queue="9.9")])
    app.tick_ui(at(day, 7))
    assert app.monitors[0].overlay._status == "on"
    assert app.monitors[1].overlay._status == "unknown", "a queue missing from the feed has no data"
    assert app.tray.toolTip().splitlines()[1] == tr("tooltip.no_data", queue_label=label("9.9"))


# ------------------------------------------------- reminder before template hours
def windowed_app(make_app, feeds, day, windows, **queue_kw):
    feeds["mykolaiv"]["schedules"]["4.2"]["windows"] = [
        {"start": at(day, a).isoformat(), "end": at(day, b).isoformat(), "kind": "window"} for a, b in windows
    ]
    return make_app([QueueConfig(queue="4.2", name="Home", **queue_kw)])


def window_notices(app):
    return [s for s in app.notifier.sent if s[0] == tr("notify.window_soon.title", queue_label="Home")]


def test_reminder_before_template_hours(make_app, feeds, day):
    app = windowed_app(make_app, feeds, day, [(2, 6)], remind_before_window_min=10)
    app.tick_ui(at(day, 1.75))  # 15 min before: too early
    assert window_notices(app) == []
    app.tick_ui(at(day, 1.9))  # 6 min before
    app.tick_ui(at(day, 1.95))  # once per window
    (title, body, kind) = window_notices(app)[0]
    assert len(window_notices(app)) == 1 and kind == "possible"
    assert body == tr("notify.window_soon.body", minutes=6, start="02:00", end="06:00")


def test_no_template_reminder_when_an_outage_starts_then(make_app, feeds, day):
    """Window 08-12 starts with the 08-10 outage: "outage soon" covers it, no second notice."""
    app = windowed_app(make_app, feeds, day, [(8, 12)], remind_before_window_min=10, remind_before_off_min=10)
    app.tick_ui(at(day, 7.9))
    assert window_notices(app) == []
    assert tr("notify.off_soon.title", queue_label="Home") in app.notifier.titles()


def test_template_reminder_can_be_off(make_app, feeds, day):
    app = windowed_app(make_app, feeds, day, [(2, 6)], remind_before_window_min=0)
    app.tick_ui(at(day, 1.9))
    assert window_notices(app) == []
    app = windowed_app(make_app, feeds, day, [(2, 6)], notify_enabled=False)
    app.tick_ui(at(day, 1.9))
    assert app.notifier.sent == []


def test_template_reminder_follows_the_windows_setting(make_app, feeds, day):
    app = windowed_app(make_app, feeds, day, [(2, 6)])
    app.config.show_outage_windows = False
    app.apply_settings()
    app.tick_ui(at(day, 1.9))
    assert window_notices(app) == []


def test_template_change_alone_is_not_a_schedule_update(make_app, feeds, day):
    app = windowed_app(make_app, feeds, day, [(2, 6)])
    feed = feeds["mykolaiv"]
    feed["schedules"]["4.2"]["windows"] = []
    app._on_fetch_success("mykolaiv", feed)
    assert app.notifier.sent == []
    assert app.monitors[0].windows == []


def test_template_reminders_on_real_data(make_app, feeds):
    """18 Dec 2026, queue 4.2: template 02-06 has no outage (reminder), 08-12 starts with one (none)."""
    import json
    from pathlib import Path

    from power_monitor.mykolaiv import build_feed

    real = json.loads(
        (Path(__file__).parent / "fixtures" / "mykolaiv_possible_outage.json").read_text("utf-8")
    )
    feeds["mykolaiv"] = build_feed(real["raw"])  # what the app builds from the site's answer
    app = make_app([QueueConfig(queue="4.2", name="Home", remind_before_window_min=10)])
    m = app.monitors[0]
    assert m.windows
    day0 = m.windows[0].start.replace(hour=0)
    for hours in (1.9, 7.9, 13.9):
        app.tick_ui(day0 + timedelta(hours=hours))
    bodies = [body for _, body, _ in window_notices(app)]
    assert len(bodies) == 1 and "02:00" in bodies[0]


def test_pages_carry_the_region_notice(make_app, feeds):
    feeds["ztoe"]["notice"] = {"text": "Технічні роботи", "fetchedAt": "x"}
    app = make_app([QueueConfig(queue="4.2"), QueueConfig(region="ztoe", queue="1.1")], regions=("ztoe",))
    assert [pg.notice for pg in app._pages()] == ["", "Технічні роботи"]
    feed = dict(feeds["ztoe"], notice=None)
    app._on_fetch_success("ztoe", feed)
    assert app._pages()[1].notice == ""


# ------------------------------------------------- regions without a data source
def test_queue_of_unavailable_region(make_app, day, feeds):
    """A Kyiv queue kept from an older config: no download, no notifications, a clear message."""
    app = make_app([QueueConfig(queue="4.2", name="Home"), QueueConfig(region="dtek-kem", queue="1.1")])
    kyiv = app.monitors[1]
    assert kyiv.intervals == [] and "dtek-kem" not in app.feeds
    app.tick_ui(at(day, 9))
    assert kyiv.overlay._status == "unknown"
    assert kyiv.overlay._next_text == tr("overlay.region_unavailable")
    assert app.tray.toolTip().splitlines()[1] == tr("tooltip.region_unavailable", queue_label=label("1.1"))
    assert app.tray_status == "off", "the Mykolaiv queue still sets the icon"
    assert app.config.queues[1].region == "dtek-kem", "the queue is kept for when the region returns"


def test_fetch_skips_unavailable_regions(make_app, monkeypatch):
    from power_monitor import app as app_module

    started = []

    class FakeThread:
        def __init__(self):
            self.started = type("S", (), {"connect": lambda *a: None})()

        def isRunning(self):  # noqa: N802
            return False

        def start(self):
            pass

        def quit(self):
            pass

    class FakeWorker:
        def __init__(self, region):
            started.append(region)
            self.finished = self.failed = type("S", (), {"connect": lambda *a: None})()

        def moveToThread(self, thread):  # noqa: N802
            pass

        def run(self):
            pass

    monkeypatch.setattr(app_module, "QThread", FakeThread)
    monkeypatch.setattr(app_module, "FetchWorker", FakeWorker)
    app = make_app(
        [
            QueueConfig(queue="4.2"),
            QueueConfig(region="ztoe", queue="1.1"),
            QueueConfig(region="dtek-kem", queue="2.1"),
        ]
    )
    app.fetch_schedule()
    assert started == ["mykolaiv"]
