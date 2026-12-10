# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Config persistence, migration from 1.2 and the list of tracked queues."""

import json
from dataclasses import asdict, fields

import pytest

from power_monitor import config
from power_monitor.config import INT_RANGES, MAX_QUEUES, AppConfig, QueueConfig


def without_ids(cfg: AppConfig) -> dict:
    data = asdict(cfg)
    for q in data["queues"]:
        q.pop("id")
    return data


def test_save_and_load_round_trip():
    cfg = AppConfig(
        language="uk",
        popup_theme="light",
        popup_width=420,
        queues=[
            QueueConfig(queue="1.2", overlay_mode="ring"),
            QueueConfig(region="ztoe", queue="3.1", name="Дача"),
        ],
    )
    cfg.save()
    assert config.CONFIG_PATH.exists()
    assert asdict(AppConfig.load()) == asdict(cfg), "ids are kept as well"


def test_saved_file_is_readable_utf8_json():
    AppConfig(popup_font_family="Шрифт", queues=[QueueConfig(name="Дім")]).save()
    raw = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    assert raw["popup_font_family"] == "Шрифт"
    assert raw["queues"][0]["name"] == "Дім"


@pytest.mark.parametrize("content", ["", "{ broken", "[1, 2, 3]", "null"])
def test_load_falls_back_to_defaults(content):
    config.CONFIG_PATH.write_text(content, encoding="utf-8")
    assert without_ids(AppConfig.load()) == without_ids(AppConfig())


def test_load_without_file():
    assert without_ids(AppConfig.load()) == without_ids(AppConfig())


def test_migrates_a_1_2_config():
    """1.2 kept one queue and its overlay at the top level: it becomes the first tracked queue."""
    old = {
        "language": "ru",
        "region": "ztoe",
        "queue": "3.1",
        "remind_before_off_min": 30,
        "remind_before_on_min": 0,
        "overlay_mode": "ring",
        "overlay_x": 500,
        "overlay_anchor": "bottom-right",
        "popup_theme": "light",
        "silent_tomorrow_notify": True,  # from even older versions
    }
    config.CONFIG_PATH.write_text(json.dumps(old), "utf-8")
    cfg = AppConfig.load()
    assert (cfg.language, cfg.popup_theme) == ("ru", "light")
    (q,) = cfg.queues
    assert (q.region, q.queue, q.remind_before_off_min, q.remind_before_on_min) == ("ztoe", "3.1", 30, 0)
    assert (q.overlay_mode, q.overlay_x, q.overlay_anchor) == ("ring", 500, "bottom-right")
    assert q.notify_enabled and q.id


def test_queue_list_is_cleaned():
    raw = {
        "queues": [
            {"region": "mykolaiv", "queue": "4.2", "id": "a"},
            "not a queue",
            {"region": "mykolaiv", "queue": "4.2", "id": "b"},  # duplicate queue: dropped
            {"region": "ztoe", "queue": "4.2", "id": "a"},  # same id: gets a new one
        ]
    }
    cfg = AppConfig.from_dict(raw)
    assert [q.key for q in cfg.queues] == [("mykolaiv", "4.2"), ("ztoe", "4.2")]
    assert cfg.queues[0].id == "a" and cfg.queues[1].id != "a"


def test_queue_count_is_limited_and_never_empty():
    many = {"queues": [{"queue": f"{i}.1"} for i in range(1, 12)]}
    assert len(AppConfig.from_dict(many).queues) == MAX_QUEUES
    assert len(AppConfig.from_dict({"queues": []}).queues) == 1


def test_regions_in_order_without_repeats():
    cfg = AppConfig(
        queues=[QueueConfig(region="ztoe"), QueueConfig(queue="1.1"), QueueConfig(region="ztoe", queue="2.2")]
    )
    assert cfg.regions == ["ztoe", "mykolaiv"]


def test_copy_is_independent():
    cfg = AppConfig()
    draft = cfg.copy()
    draft.queues[0].overlay_mode = "ring"
    draft.queues.append(QueueConfig(queue="1.1"))
    assert cfg.queues[0].overlay_mode == "full" and len(cfg.queues) == 1


def test_queue_by_id():
    cfg = AppConfig(queues=[QueueConfig(queue="1.1"), QueueConfig(queue="2.2")])
    assert cfg.queue_by_id(cfg.queues[1].id) is cfg.queues[1]
    assert cfg.queue_by_id("nope") is None


@pytest.mark.parametrize("field", sorted(INT_RANGES))
def test_every_int_range_is_clamped(field):
    lo, hi = INT_RANGES[field]
    owner = AppConfig if field in {f.name for f in fields(AppConfig)} else QueueConfig
    assert owner is AppConfig or field in {f.name for f in fields(QueueConfig)}, f"{field} is not a setting"
    assert lo <= getattr(owner(), field) <= hi, "default outside its range"
    assert getattr(owner.from_dict({field: hi + 1000}), field) == hi
    assert getattr(owner.from_dict({field: lo - 1000}), field) == lo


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
    assert AppConfig.from_dict({"queue": "   "}).queues[0].queue == QueueConfig().queue


def test_reset_popup_look_only_touches_popup_fields():
    cfg = AppConfig(popup_theme="light", popup_scale=150, popup_show_summary=False)
    cfg.queues[0].overlay_mode = "ring"
    cfg.reset_popup_look()
    defaults = AppConfig()
    assert (cfg.popup_theme, cfg.popup_scale, cfg.popup_show_summary) == (
        defaults.popup_theme,
        defaults.popup_scale,
        defaults.popup_show_summary,
    )
    assert cfg.queues[0].overlay_mode == "ring"


def test_popup_and_overlay_share_look_fields():
    """Every overlay look option has a schedule window twin (same idea, separate values)."""
    app_names = {f.name for f in fields(AppConfig)}
    queue_names = {f.name for f in fields(QueueConfig)}
    for suffix in ("theme", "accent_color", "bg_color", "text_color", "bg_opacity", "scale", "corner_radius",
                   "border", "font_family"):  # fmt: skip
        assert f"overlay_{suffix}" in queue_names and f"popup_{suffix}" in app_names, suffix


def test_tray_queue_must_be_a_tracked_queue():
    cfg = AppConfig(queues=[QueueConfig(queue="1.1"), QueueConfig(queue="2.2")])
    cfg.tray_queue = cfg.queues[1].id
    cfg.sanitize()
    assert cfg.tray_queue == cfg.queues[1].id
    del cfg.queues[1]  # the followed queue is removed: back to all queues
    cfg.sanitize()
    assert cfg.tray_queue == ""
    assert AppConfig.from_dict({"tray_queue": "nope"}).tray_queue == ""
