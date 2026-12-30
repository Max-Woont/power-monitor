# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Settings dialog: shared settings, the list of queues, per-queue overlays, previews and saving."""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from power_monitor.config import MAX_QUEUES, AppConfig, QueueConfig
from power_monitor.i18n import set_language, tr

GROUPS = {"mykolaiv": ["4.1", "4.2", "5.1"], "ztoe": ["1.1", "1.2"]}


def select(combo, value):
    combo.setCurrentIndex(combo.findData(value))


def two_queues(**kw):
    return AppConfig(queues=[QueueConfig(queue="4.2", name="Home"), QueueConfig(queue="4.1", **kw)])


@pytest.fixture
def make_dialog(qapp, schedule, day):
    from power_monitor.settings_dialog import SettingsDialog

    def factory(cfg=None, groups=GROUPS, **kw):
        kw.setdefault("schedule", (schedule, day + timedelta(hours=9)))
        return SettingsDialog(cfg or AppConfig(), groups, **kw)

    return factory


def test_untouched_dialog_keeps_config(make_dialog):
    cfg = two_queues(overlay_mode="bar")
    cfg.language, cfg.popup_theme = "ru", "light"
    before = asdict(cfg)
    dlg = make_dialog(cfg)
    assert dlg.apply_to_config() is False
    assert asdict(cfg) == before
    assert asdict(AppConfig.load()) == before, "OK saves the config"


def test_tabs(make_dialog):
    dlg = make_dialog()
    titles = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
    assert titles[dlg.TAB_GENERAL] == tr("settings.tab.general")
    assert titles[dlg.TAB_QUEUES] == tr("settings.tab.queues")
    assert titles[dlg.TAB_POPUP] == tr("settings.tab.popup")
    assert all(titles) and len(titles) == 6


def test_initial_tab_and_queue(make_dialog):
    cfg = two_queues(overlay_mode="ring")
    dlg = make_dialog(cfg, initial_tab=3, queue_id=cfg.queues[1].id)
    assert dlg.tabs.currentIndex() == 3
    assert dlg.current_queue.queue == "4.1"
    assert dlg.mode_combo.currentData() == "ring"
    assert dlg.queue_list.currentRow() == 1 and dlg.look_queue_combo.currentIndex() == 1


def test_shared_values_are_written_back(make_dialog):
    cfg = AppConfig()
    dlg = make_dialog(cfg)
    select(dlg.language_combo, "uk")
    select(dlg.popup_look.theme, "status")
    dlg.popup_look.width.setValue(400)
    dlg.popup_durations_check.setChecked(False)
    select(dlg.notify_method_combo, "both")
    dlg.apply_to_config()
    assert (cfg.language, cfg.popup_theme, cfg.popup_width) == ("uk", "status", 400)
    assert (cfg.popup_show_durations, cfg.notify_method) == (False, "both")


def test_queue_details_are_written_back(make_dialog):
    cfg = AppConfig()
    dlg = make_dialog(cfg)
    dlg.name_edit.setText("  Дача ")
    dlg.queue_combo.setCurrentText(" 5.1 ")
    dlg.notify_check.setChecked(False)
    dlg.rem_off_spin.setValue(30)
    select(dlg.mode_combo, "compact")
    dlg.apply_to_config()
    q = cfg.queues[0]
    assert (q.name, q.queue, q.notify_enabled, q.remind_before_off_min, q.overlay_mode) == (
        "Дача", "5.1", False, 30, "compact",
    )  # fmt: skip


def test_queue_list_shows_names_and_regions(make_dialog):
    dlg = make_dialog(two_queues())
    texts = [dlg.queue_list.item(i).text() for i in range(dlg.queue_list.count())]
    assert texts[0].startswith("Home · ") and texts[1].startswith(tr("queue.label", queue="4.1"))
    dlg.name_edit.setText("Office")
    assert dlg.queue_list.item(0).text().startswith("Office · ")
    assert dlg.look_queue_combo.itemText(0) == "Office"


def test_add_queue_copies_the_look_and_picks_a_free_queue(make_dialog):
    cfg = AppConfig(queues=[QueueConfig(queue="4.1", overlay_theme="light", overlay_mode="ring")])
    dlg = make_dialog(cfg)
    dlg.add_queue()
    new = dlg.current_queue
    assert dlg._current == 1 and dlg.queue_list.count() == 2
    assert (new.queue, new.overlay_theme, new.overlay_mode, new.name) == ("4.2", "light", "ring", "")
    assert not dlg.look_selector.isHidden(), "the overlay tabs now ask which queue"
    dlg.apply_to_config()
    assert [q.queue for q in cfg.queues] == ["4.1", "4.2"]
    assert cfg.queues[0].id != cfg.queues[1].id


def test_add_queue_limit(make_dialog):
    dlg = make_dialog(AppConfig(), groups={"mykolaiv": [f"{i}.1" for i in range(1, 10)]})
    for _ in range(MAX_QUEUES + 2):
        dlg.add_queue()
    assert len(dlg._queues) == MAX_QUEUES
    assert not dlg.add_queue_btn.isEnabled()


def test_remove_queue(make_dialog):
    cfg = two_queues()
    dlg = make_dialog(cfg)
    dlg._select_queue(1)
    dlg.remove_queue()
    assert [q.queue for q in dlg._queues] == ["4.2"]
    assert not dlg.remove_queue_btn.isEnabled(), "the last queue cannot be removed"
    dlg.remove_queue()
    assert len(dlg._queues) == 1
    dlg.apply_to_config()
    assert [q.name for q in cfg.queues] == ["Home"]


def test_switching_queues_keeps_each_overlay(make_dialog):
    cfg = two_queues()
    dlg = make_dialog(cfg)
    select(dlg.mode_combo, "ring")  # queue 0
    dlg.look_queue_combo.setCurrentIndex(1)
    assert dlg.mode_combo.currentData() == "full", "queue 1 shows its own overlay"
    select(dlg.mode_combo, "bar")
    dlg.overlay_look.scale.setValue(150)
    dlg.behaviour_queue_combo.setCurrentIndex(0)
    assert dlg.mode_combo.currentData() == "ring"
    assert dlg.look_queue_combo.currentIndex() == 0, "both overlay tabs follow the same queue"
    dlg.apply_to_config()
    assert [(q.overlay_mode, q.overlay_scale) for q in cfg.queues] == [("ring", 100), ("bar", 150)]


def test_region_change_offers_that_regions_queues(make_dialog):
    dlg = make_dialog()
    select(dlg.region_combo, "ztoe")
    items = [dlg.queue_combo.itemText(i) for i in range(dlg.queue_combo.count())]
    assert items == GROUPS["ztoe"]
    dlg.queue_combo.setCurrentText("1.2")
    assert dlg.apply_to_config() is True, "a new region has to be downloaded"
    assert dlg.config.queues[0].key == ("ztoe", "1.2")


def test_unknown_region_uses_default_queue_list(make_dialog):
    dlg = make_dialog(groups=None)
    assert dlg.queue_combo.count() == 12


def test_duplicate_queue_is_not_accepted(make_dialog):
    cfg = two_queues()
    dlg = make_dialog(cfg)
    dlg._select_queue(1)
    dlg.queue_combo.setCurrentText("4.2")
    assert not dlg.queue_error_label.isHidden()
    dlg.tabs.setCurrentIndex(0)
    dlg.accept()
    assert dlg.result() == 0 and dlg.tabs.currentIndex() == dlg.TAB_QUEUES
    dlg.queue_combo.setCurrentText("5.1")
    assert dlg.queue_error_label.isHidden()
    dlg.accept()
    assert dlg.result() == 1


def test_empty_queue_is_not_accepted(make_dialog):
    dlg = make_dialog()
    dlg.queue_combo.setCurrentText("  ")
    dlg.accept()
    assert dlg.result() == 0
    assert dlg.queue_error_label.text() == tr("settings.queue_empty")


def test_reminder_spins_follow_notify_checkbox(make_dialog):
    dlg = make_dialog()
    dlg.notify_check.setChecked(False)
    assert not dlg.rem_off_spin.isEnabled() and not dlg.rem_on_spin.isEnabled()


def test_custom_colours_only_for_custom_theme(make_dialog):
    dlg = make_dialog()
    select(dlg.popup_look.theme, "dark")
    assert not dlg.popup_look.bg.isEnabled()
    select(dlg.popup_look.theme, "custom")
    assert dlg.popup_look.bg.isEnabled() and dlg.popup_look.text.isEnabled()


def test_overlay_preview_gets_a_draft_not_the_config(make_dialog):
    seen = []
    cfg = two_queues()
    dlg = make_dialog(cfg, preview=seen.append)
    dlg._select_queue(1)
    select(dlg.mode_combo, "ring")
    draft = seen[-1]
    assert draft is not cfg and draft.queues[1] is not cfg.queues[1]
    assert [q.overlay_mode for q in draft.queues] == ["full", "ring"]
    assert [q.id for q in draft.queues] == [q.id for q in cfg.queues], "the app matches overlays by id"
    assert cfg.queues[1].overlay_mode == "full", "nothing is applied before OK"


def test_loading_a_queue_does_not_trigger_previews(make_dialog):
    seen = []
    dlg = make_dialog(two_queues(), preview=seen.append)
    dlg._select_queue(1)
    dlg._select_queue(0)
    assert seen == []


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
    cfg = AppConfig(popup_theme="light", popup_width=500, popup_show_status=False)
    dlg = make_dialog(cfg)
    dlg._reset_popup_look()
    dlg.apply_to_config()
    d = AppConfig()
    assert (cfg.popup_theme, cfg.popup_width, cfg.popup_show_status) == (
        d.popup_theme,
        d.popup_width,
        d.popup_show_status,
    )


def test_reset_overlay_look_only_for_the_selected_queue(make_dialog):
    cfg = AppConfig(
        queues=[
            QueueConfig(queue="4.2", overlay_mode="ring", overlay_scale=180),
            QueueConfig(queue="4.1", overlay_mode="bar", overlay_x=700),
        ]
    )
    dlg = make_dialog(cfg)
    dlg._select_queue(1)
    dlg._reset_look()
    dlg.apply_to_config()
    assert (cfg.queues[0].overlay_mode, cfg.queues[0].overlay_scale) == ("ring", 180)
    assert (cfg.queues[1].overlay_mode, cfg.queues[1].overlay_x) == ("full", 700)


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


def test_accepts_a_plain_group_list(make_dialog):
    """1.2 passed a list of groups for the single region."""
    dlg = make_dialog(groups=["7.1", "7.2"])
    assert [dlg.queue_combo.itemText(i) for i in range(dlg.queue_combo.count())] == ["7.1", "7.2"]


@pytest.mark.parametrize("lang", ["uk", "ru", "en"])
def test_dialog_builds_in_every_language(make_dialog, lang):
    set_language(lang)
    dlg = make_dialog(two_queues())
    assert dlg.windowTitle() == tr("settings.title")
    dlg.show()
    dlg.adjustSize()
    for tab in (dlg.TAB_QUEUES, dlg.TAB_POPUP, dlg.TAB_OVERLAY_LOOK):
        assert dlg.tabs.widget(tab).minimumSizeHint().width() <= dlg.tabs.width(), tab
    dlg.close()


def combo_items(combo):
    return [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]


def test_tray_queue_choice(make_dialog):
    cfg = two_queues()
    cfg.tray_queue = cfg.queues[1].id
    dlg = make_dialog(cfg)
    assert combo_items(dlg.tray_queue_combo) == [
        (tr("tray_queue.all"), ""),
        ("Home", cfg.queues[0].id),
        (tr("queue.label", queue="4.1"), cfg.queues[1].id),
    ]
    assert dlg.tray_queue_combo.currentData() == cfg.queues[1].id
    select(dlg.tray_queue_combo, cfg.queues[0].id)
    dlg.name_edit.setText("Office")  # renaming keeps the choice
    assert dlg.tray_queue_combo.currentText() == "Office"
    dlg.apply_to_config()
    assert cfg.tray_queue == cfg.queues[0].id


def test_tray_queue_choice_follows_queue_list(make_dialog):
    cfg = two_queues()
    cfg.tray_queue = cfg.queues[1].id
    dlg = make_dialog(cfg)
    dlg._select_queue(1)
    dlg.remove_queue()  # the followed queue goes away
    assert dlg.tray_queue_combo.currentData() == ""
    assert not dlg.tray_queue_combo.isEnabled(), "one queue: nothing to choose"
    dlg.add_queue()
    assert dlg.tray_queue_combo.isEnabled() and dlg.tray_queue_combo.count() == 3
    dlg.apply_to_config()
    assert cfg.tray_queue == ""


def test_outage_windows_checkbox(make_dialog):
    cfg = AppConfig()
    assert cfg.show_outage_windows is True
    dlg = make_dialog(cfg)
    assert dlg.windows_check.isChecked()
    dlg.windows_check.setChecked(False)
    dlg.apply_to_config()
    assert cfg.show_outage_windows is False


def test_window_reminder_setting(make_dialog):
    cfg = AppConfig()
    assert cfg.queues[0].remind_before_window_min == 10
    dlg = make_dialog(cfg)
    dlg.rem_window_spin.setValue(0)
    assert dlg.rem_window_spin.text() == tr("common.off")
    dlg.notify_check.setChecked(False)
    assert not dlg.rem_window_spin.isEnabled()
    dlg.apply_to_config()
    assert cfg.queues[0].remind_before_window_min == 0


def test_unavailable_regions_are_greyed_out(make_dialog):
    dlg = make_dialog()
    combo = dlg.region_combo
    for i in range(combo.count()):
        region = combo.itemData(i)
        enabled = combo.model().item(i).isEnabled()
        if region == "mykolaiv":
            assert enabled and combo.itemText(i) == tr("region.mykolaiv")
        else:
            assert not enabled, region
            assert combo.itemText(i) == tr("region.unavailable", region=tr(f"region.{region}"))


def test_queue_of_unavailable_region_stays_until_changed(make_dialog):
    cfg = AppConfig(queues=[QueueConfig(region="dtek-kem", queue="1.1")])
    dlg = make_dialog(cfg)
    assert dlg.region_combo.currentData() == "dtek-kem"
    dlg.apply_to_config()
    assert cfg.queues[0].region == "dtek-kem", "kept, so it works again when the region returns"
