# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Settings dialog: loading values, live previews, reset buttons and saving."""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from power_monitor.config import AppConfig
from power_monitor.i18n import set_language, tr


def select(combo, value):
    combo.setCurrentIndex(combo.findData(value))


@pytest.fixture
def make_dialog(qapp, schedule, day):
    from power_monitor.settings_dialog import SettingsDialog

    def factory(cfg=None, **kw):
        kw.setdefault("schedule", (schedule, day + timedelta(hours=9)))
        return SettingsDialog(cfg or AppConfig(), ["4.1", "4.2"], **kw)

    return factory


def test_untouched_dialog_keeps_config(make_dialog):
    cfg = AppConfig(queue="4.1", language="ru", popup_theme="light", overlay_mode="bar")
    before = asdict(cfg)
    dlg = make_dialog(cfg)
    assert dlg.apply_to_config() is False
    assert asdict(cfg) == before
    assert asdict(AppConfig.load()) == before, "OK saves the config"


def test_every_tab_is_titled(make_dialog):
    dlg = make_dialog()
    assert dlg.tabs.count() == 5
    titles = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
    assert titles[dlg.TAB_POPUP] == tr("settings.tab.popup")
    assert all(titles)


def test_initial_tab(make_dialog):
    assert make_dialog(initial_tab=3).tabs.currentIndex() == 3


def test_values_are_written_back(make_dialog):
    cfg = AppConfig()
    dlg = make_dialog(cfg)
    select(dlg.language_combo, "uk")
    dlg.queue_combo.setCurrentText(" 4.1 ")
    select(dlg.popup_look.theme, "status")
    dlg.popup_look.width.setValue(400)
    dlg.popup_look.scale.setValue(125)
    dlg.popup_durations_check.setChecked(False)
    select(dlg.mode_combo, "compact")
    select(dlg.notify_method_combo, "both")
    dlg.rem_off_spin.setValue(30)
    assert dlg.apply_to_config() is False
    assert (cfg.language, cfg.queue, cfg.popup_theme) == ("uk", "4.1", "status")
    assert (cfg.popup_width, cfg.popup_scale, cfg.popup_show_durations) == (400, 125, False)
    assert (cfg.overlay_mode, cfg.notify_method, cfg.remind_before_off_min) == ("compact", "both", 30)


def test_region_change_is_reported(make_dialog):
    dlg = make_dialog(AppConfig(region="mykolaiv"))
    select(dlg.region_combo, "ztoe")
    assert dlg.apply_to_config() is True


def test_custom_colours_only_for_custom_theme(make_dialog):
    dlg = make_dialog()
    select(dlg.popup_look.theme, "dark")
    assert not dlg.popup_look.bg.isEnabled()
    select(dlg.popup_look.theme, "custom")
    assert dlg.popup_look.bg.isEnabled() and dlg.popup_look.text.isEnabled()


def test_overlay_preview_gets_a_draft_not_the_config(make_dialog):
    seen = []
    cfg = AppConfig()
    dlg = make_dialog(cfg, preview=seen.append)
    select(dlg.mode_combo, "ring")
    assert seen and seen[-1].overlay_mode == "ring"
    assert seen[-1] is not cfg
    assert cfg.overlay_mode == "full", "nothing is applied before OK"


def test_schedule_preview_follows_controls(make_dialog):
    dlg = make_dialog()
    preview = dlg.popup_preview
    assert len(preview.intervals) > 0, "the preview shows the real schedule"
    dlg.popup_look.width.setValue(300)
    assert preview.width() == 300
    dlg.popup_summary_check.setChecked(False)
    assert preview.summary_label.isHidden()
    select(dlg.popup_look.theme, "light")
    assert preview.config.popup_theme == "light"


def test_schedule_preview_uses_sample_without_data(make_dialog):
    dlg = make_dialog(schedule=None)
    assert len(dlg.popup_preview.intervals) > 0


def test_reset_popup_look(make_dialog):
    cfg = AppConfig(popup_theme="light", popup_width=500, popup_show_status=False, overlay_mode="ring")
    dlg = make_dialog(cfg)
    dlg._reset_popup_look()
    dlg.apply_to_config()
    d = AppConfig()
    assert (cfg.popup_theme, cfg.popup_width, cfg.popup_show_status) == (
        d.popup_theme,
        d.popup_width,
        d.popup_show_status,
    )
    assert cfg.overlay_mode == "ring"


def test_reset_overlay_look(make_dialog):
    cfg = AppConfig(overlay_mode="ring", overlay_scale=180, popup_theme="light")
    dlg = make_dialog(cfg)
    dlg._reset_look()
    dlg.apply_to_config()
    assert (cfg.overlay_mode, cfg.overlay_scale, cfg.popup_theme) == ("full", 100, "light")


def test_system_font_checkbox(make_dialog):
    cfg = AppConfig(popup_font_family="")
    dlg = make_dialog(cfg)
    dlg.popup_look.system_font.setChecked(False)
    assert dlg.popup_look.font.isEnabled()
    dlg.apply_to_config()
    assert cfg.popup_font_family == dlg.popup_look.font.currentFont().family()


class FakeNotifier:
    def __init__(self, config):
        self.config = config
        self.sent_with = []

    def diagnostics(self):
        return "diag"

    def send_test(self):
        self.sent_with.append(replace(self.config))
        return ["builtin"]


def test_test_notification_uses_dialog_values(make_dialog):
    cfg = AppConfig(notify_method="system")
    notifier = FakeNotifier(cfg)
    dlg = make_dialog(cfg, notifier=notifier)
    select(dlg.notify_method_combo, "builtin")
    dlg._send_test_notification()
    assert notifier.sent_with[0].notify_method == "builtin"
    assert notifier.config is cfg, "the notifier gets its real config back"
    assert cfg.notify_method == "system"
    assert tr("channel.builtin") in dlg.notify_diag_label.text()


@pytest.mark.parametrize("lang", ["uk", "ru", "en"])
def test_dialog_builds_in_every_language(make_dialog, lang):
    set_language(lang)
    dlg = make_dialog()
    assert dlg.windowTitle() == tr("settings.title")
    dlg.show()
    dlg.adjustSize()
    tab = dlg.tabs.widget(dlg.TAB_POPUP)
    assert tab.minimumSizeHint().width() <= dlg.tabs.width(), "the schedule window tab is not clipped"
    dlg.close()


def test_autostart_checkbox(make_dialog, monkeypatch):
    from power_monitor import autostart

    cfg = AppConfig(autostart=False)
    dlg = make_dialog(cfg)
    assert dlg.autostart_check.isEnabled()
    dlg.autostart_check.setChecked(True)
    dlg.apply_to_config()
    assert cfg.autostart is True

    monkeypatch.setattr(autostart, "_platform", lambda: "")
    assert not make_dialog().autostart_check.isEnabled()
