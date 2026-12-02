# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Config persistence and the schedule window / language settings."""

import json
from dataclasses import asdict

import pytest

from power_monitor import config
from power_monitor.config import INT_RANGES, AppConfig


def test_save_and_load_round_trip():
    cfg = AppConfig(queue="1.2", language="uk", popup_theme="light", popup_width=420, overlay_mode="ring")
    cfg.save()
    assert config.CONFIG_PATH.exists()
    assert asdict(AppConfig.load()) == asdict(cfg)


def test_saved_file_is_readable_utf8_json():
    AppConfig(popup_font_family="Шрифт").save()
    raw = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    assert raw["popup_font_family"] == "Шрифт"


@pytest.mark.parametrize("content", ["", "{ broken", "[1, 2, 3]", "null"])
def test_load_falls_back_to_defaults(content):
    config.CONFIG_PATH.write_text(content, encoding="utf-8")
    assert asdict(AppConfig.load()) == asdict(AppConfig())


def test_load_without_file():
    assert asdict(AppConfig.load()) == asdict(AppConfig())


def test_old_config_keys_are_ignored():
    """Files from older versions (e.g. with silent_tomorrow_notify) still load."""
    config.CONFIG_PATH.write_text(json.dumps({"silent_tomorrow_notify": True, "queue": "3.1"}), "utf-8")
    assert AppConfig.load().queue == "3.1"


@pytest.mark.parametrize("field", sorted(INT_RANGES))
def test_every_int_range_is_clamped(field):
    lo, hi = INT_RANGES[field]
    assert lo <= getattr(AppConfig(), field) <= hi, "default outside its range"
    assert getattr(AppConfig.from_dict({field: hi + 1000}), field) == hi
    assert getattr(AppConfig.from_dict({field: lo - 1000}), field) == lo


def test_language_and_popup_choices_validated():
    cfg = AppConfig.from_dict({"language": "de", "popup_theme": "neon", "notify_method": "pigeon"})
    assert (cfg.language, cfg.popup_theme, cfg.notify_method) == ("auto", "dark", "system")
    for code in ("auto", "uk", "ru", "en"):
        assert AppConfig.from_dict({"language": code}).language == code


def test_popup_colors_validated():
    cfg = AppConfig.from_dict(
        {"popup_accent_color": "#00FF00", "popup_bg_color": "blue", "popup_text_color": "#123"}
    )
    assert cfg.popup_accent_color == "#00ff00"
    assert cfg.popup_bg_color == ""


def test_empty_queue_falls_back_to_default():
    assert AppConfig.from_dict({"queue": "   "}).queue == AppConfig().queue


def test_reset_popup_look_only_touches_popup_fields():
    cfg = AppConfig(
        popup_theme="light", popup_scale=150, popup_show_summary=False, overlay_mode="ring", queue="2.2"
    )
    cfg.reset_popup_look()
    defaults = AppConfig()
    assert (cfg.popup_theme, cfg.popup_scale, cfg.popup_show_summary) == (
        defaults.popup_theme,
        defaults.popup_scale,
        defaults.popup_show_summary,
    )
    assert (cfg.overlay_mode, cfg.queue) == ("ring", "2.2")


def test_popup_and_overlay_share_look_fields():
    """Every overlay look option has a schedule window twin (same idea, separate values)."""
    names = set(asdict(AppConfig()))
    for suffix in ("theme", "accent_color", "bg_color", "text_color", "bg_opacity", "scale", "corner_radius",
                   "border", "font_family"):  # fmt: skip
        assert f"overlay_{suffix}" in names and f"popup_{suffix}" in names, suffix
