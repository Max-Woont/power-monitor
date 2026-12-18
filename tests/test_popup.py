# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""The schedule window opened from the tray icon."""

from datetime import timedelta

import pytest
from conftest import make_intervals

from power_monitor.config import THEMES, AppConfig
from power_monitor.i18n import set_language, tr
from power_monitor.popup import SchedulePage, day_intervals, day_totals


def test_day_intervals_include_outages_over_midnight(day):
    ivs = make_intervals(day, [(22, 26, "off"), (30, 31, "possible"), (49, 50, "off")])
    assert len(day_intervals(ivs, day)) == 1
    assert len(day_intervals(ivs, day + timedelta(days=1))) == 2


def test_day_totals_clip_to_the_day(day, schedule):
    assert day_totals(schedule, day) == (4.5, 2.0)
    assert day_totals(schedule, day + timedelta(days=1)) == (3.0, 0.0)
    over_midnight = make_intervals(day, [(22, 26, "off")])
    assert day_totals(over_midnight, day) == (2.0, 0.0)
    assert day_totals(over_midnight, day + timedelta(days=1)) == (2.0, 0.0)


@pytest.fixture
def panel(qapp, schedule, day):
    from power_monitor.popup import SchedulePanel

    calls = {"refresh": 0, "settings": 0}

    def bump(name):
        calls[name] += 1

    w = SchedulePanel(AppConfig(), lambda: bump("refresh"), lambda: bump("settings"))
    w.update_schedule(schedule, day + timedelta(hours=9, minutes=20), tr("queue.label", queue="4.2"))
    w.calls = calls
    return w


def test_panel_texts(panel):
    assert panel.title_label.text() == tr("queue.label", queue="4.2")
    assert panel.status_label.text().startswith(tr("status.off"))
    assert panel.day_buttons[0].text() == tr("popup.day_today", date="24.11")
    assert panel.day_buttons[1].text() == tr("popup.day_tomorrow", date="25.11")
    assert "4.5" in panel.summary_label.text() and "2.0" in panel.summary_label.text()


def test_panel_switches_day(panel):
    assert len(panel.day_list) == 3
    panel.day_buttons[1].click()
    assert panel.selected_day == 1
    assert len(panel.day_list) == 1
    assert panel.day_buttons[1].isChecked() and not panel.day_buttons[0].isChecked()


def test_panel_buttons_call_back(panel):
    panel.refresh_btn.click()
    panel.settings_btn.click()
    assert panel.calls == {"refresh": 1, "settings": 1}


def test_panel_elements_can_be_hidden(panel):
    c = panel.config
    c.popup_show_status = c.popup_show_day_bar = c.popup_show_summary = False
    panel.apply_config()
    assert panel.status_label.isHidden()
    assert panel.day_bar.isHidden()
    assert panel.summary_label.isHidden()
    assert not panel.source_label.isHidden(), "the data source credit is always shown"


def test_panel_width_follows_scale(panel):
    panel.config.popup_width = 300
    panel.config.popup_scale = 150
    panel.apply_config()
    assert panel.width() == 450


@pytest.mark.parametrize("theme", THEMES)
def test_panel_renders_every_theme(qapp, panel, theme):
    from PySide6.QtGui import QImage

    panel.config.popup_theme = theme
    panel.config.popup_bg_color = "#312e81" if theme == "custom" else ""
    panel.apply_config()
    img = QImage(panel.size(), QImage.Format_ARGB32)
    panel.render(img)
    assert not img.isNull()


def test_panel_without_data(qapp, day):
    from power_monitor.popup import SchedulePanel

    w = SchedulePanel(AppConfig())
    w.update_schedule([], day)
    assert w.status_label.text() == tr("status.unknown")
    assert w.day_list == []


def test_panel_retranslates(panel):
    set_language("uk")
    panel.retranslate()
    assert panel.refresh_btn.text() == tr("popup.refresh")


def test_popup_stays_on_screen(qapp, schedule, day):
    from power_monitor.popup import SchedulePopup

    popup = SchedulePopup(AppConfig(), lambda: None, lambda: None)
    popup.update_pages([SchedulePage("q1", "Group 4.2", schedule)], day + timedelta(hours=9))
    screen = (0, 0, 1920, 1040)
    for x, y in ((1900, 1035), (5, 1035), (960, 5)):  # tray in the corners / at the top
        popup.show_near(x, y, screen)
        g = popup.geometry()
        assert g.left() >= 0 and g.top() >= 0, (x, y)
        assert g.right() <= 1920 and g.bottom() <= 1040, (x, y)
        popup.hide()


def test_hidden_popup_keeps_latest_data(qapp, schedule, day):
    from power_monitor.popup import SchedulePopup

    popup = SchedulePopup(AppConfig(), lambda: None, lambda: None)
    popup.update_pages([SchedulePage("q1", "Group 4.2", schedule)], day + timedelta(hours=9))
    assert popup.panel.intervals == schedule
    popup.panel.selected_day = 1
    popup.show_near(100, 100, (0, 0, 800, 600))
    assert popup.panel.selected_day == 0, "opens on today"
    popup.hide()


def test_settings_button_closes_popup(qapp):
    from power_monitor.popup import SchedulePopup

    opened = []
    popup = SchedulePopup(AppConfig(), lambda: None, lambda: opened.append(True))
    popup.show_near(100, 100, (0, 0, 800, 600))
    popup.panel.settings_btn.click()
    assert opened == [True] and not popup.isVisible()


@pytest.fixture
def pages(day, schedule):
    from conftest import make_intervals

    other = make_intervals(day, [(13, 16, "off")])
    return [
        SchedulePage("a", "Home", schedule),
        SchedulePage("b", "Group 4.1", other),
        SchedulePage("c", "Empty"),
    ]


def test_one_page_has_no_queue_buttons(panel):
    assert panel.page_buttons == []
    assert panel.page_row.isHidden()


def test_queue_pages(panel, pages, day):
    now = day + timedelta(hours=9, minutes=20)
    panel.update_pages(pages, now)
    assert [b.text() for b in panel.page_buttons] == ["Home", "Group 4.1", "Empty"]
    assert not panel.page_row.isHidden()
    assert panel.title_label.text() == "Home"
    assert panel.status_label.text().startswith(tr("status_short.off"))

    panel.page_buttons[1].click()
    assert panel.page_index == 1 and panel.page_buttons[1].isChecked()
    assert panel.title_label.text() == "Group 4.1"
    assert panel.status_label.text().startswith(tr("status_short.on"))
    assert len(panel.day_list) == 1

    panel.select_page(2)
    assert panel.status_label.text() == tr("status_short.unknown")
    assert panel.day_list == []


def test_selected_queue_survives_updates(panel, pages, day):
    now = day + timedelta(hours=9)
    panel.update_pages(pages, now)
    panel.select_page(1)
    panel.update_pages([pages[2], pages[1]], now)  # reordered: still the same queue
    assert panel.page.id == "b" and panel.page_index == 1
    panel.update_pages([pages[0]], now)  # that queue was removed: back to the first page
    assert panel.page_index == 0 and panel.page_buttons == []


def test_page_buttons_follow_renames(panel, pages, day):
    panel.update_pages(pages, day)
    pages[0].label = "Дача"
    panel.update_pages(pages, day)
    assert panel.page_buttons[0].text() == "Дача"


def test_hidden_popup_stores_pages(qapp, pages, day):
    from power_monitor.popup import SchedulePopup

    popup = SchedulePopup(AppConfig(), lambda: None, lambda: None)
    popup.update_pages(pages, day + timedelta(hours=9))
    assert popup.panel.page_buttons == [], "nothing is drawn while hidden"
    popup.show_near(100, 100, (0, 0, 1200, 900))
    assert [b.text() for b in popup.panel.page_buttons] == ["Home", "Group 4.1", "Empty"]
    popup.hide()


# ------------------------------------------------- supplier notice and template days
def preset_page(day, notice=""):
    from power_monitor.models import Interval

    ivs = [
        Interval(day + timedelta(hours=1), day + timedelta(hours=3), "possible", "preset"),
        Interval(day + timedelta(hours=26), day + timedelta(hours=27), "off", "fact"),
    ]
    return SchedulePage("a", "Group 4.2", ivs, [], notice)


def test_supplier_notice(panel, day):
    panel.update_pages([preset_page(day, "Технічні роботи")], day + timedelta(hours=9))
    assert not panel.notice_label.isHidden() and panel.notice_label.text() == "Технічні роботи"
    panel.update_pages([preset_page(day)], day + timedelta(hours=9))
    assert panel.notice_label.isHidden()


def test_template_day_is_marked(panel, day):
    panel.update_pages([preset_page(day)], day + timedelta(hours=9))
    assert not panel.template_label.isHidden()
    assert panel.template_label.text() == tr("popup.from_template")
    panel.select_day(1)  # tomorrow has a published schedule
    assert panel.template_label.isHidden()


def test_published_or_empty_day_is_not_marked(panel, day, schedule):
    panel.update_schedule(schedule, day + timedelta(hours=9))
    assert panel.template_label.isHidden()
    panel.update_schedule([], day + timedelta(hours=9))
    assert panel.template_label.isHidden()
