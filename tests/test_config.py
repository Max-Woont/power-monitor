# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Validation of settings coming from untrusted JSON (per queue and shared)."""

from power_monitor.config import OVERLAY_MODES, AppConfig, QueueConfig


def test_defaults_are_valid():
    cfg = AppConfig()
    before = AppConfig.from_dict({}).__dict__.keys()
    cfg.sanitize()
    assert cfg.__dict__.keys() == before
    assert len(cfg.queues) == 1


def test_queue_drops_unknown_and_wrong_types():
    q = QueueConfig.from_dict({"bogus": 1, "queue": 42, "overlay_border": "yes", "overlay_scale": 130.7})
    assert q.queue == QueueConfig().queue
    assert q.overlay_border is True
    assert q.overlay_scale == 130


def test_queue_clamps_and_resets_enums():
    q = QueueConfig.from_dict(
        {"overlay_scale": 9999, "overlay_opacity": 1, "overlay_mode": "hologram", "region": "mars"}
    )
    assert (q.overlay_scale, q.overlay_opacity, q.overlay_mode, q.region) == (250, 25, "full", "mykolaiv")


def test_bool_is_not_accepted_as_int():
    assert QueueConfig.from_dict({"overlay_scale": True}).overlay_scale == 100


def test_colors_validated():
    q = QueueConfig.from_dict({"overlay_bg_color": "#ABCDEF", "overlay_text_color": "red"})
    assert (q.overlay_bg_color, q.overlay_text_color) == ("#abcdef", "")


def test_reset_overlay_look_keeps_position_and_behaviour():
    q = QueueConfig(
        overlay_mode="ring", overlay_scale=180, overlay_x=500, overlay_click_through=True, queue="1.1"
    )
    q.reset_overlay_look()
    assert (q.overlay_mode, q.overlay_scale) == ("full", 100)
    assert (q.overlay_x, q.overlay_click_through, q.queue) == (500, True, "1.1")


def test_every_mode_accepted():
    for mode in OVERLAY_MODES:
        assert QueueConfig.from_dict({"overlay_mode": mode}).overlay_mode == mode


def test_name_is_tidied_and_id_kept_safe():
    q = QueueConfig.from_dict({"name": "  Дача \n  у   речки ", "id": "a/b..c!"})
    assert q.name == "Дача у речки"
    assert q.id == "abc"
    assert QueueConfig.from_dict({"name": "x" * 100}).name == "x" * 40
    assert QueueConfig.from_dict({"id": "///"}).id, "an unusable id is replaced"


def test_labels():
    assert QueueConfig(queue="4.2").label() == "Group 4.2"
    assert QueueConfig(queue="4.2").short_label() == "Gr. 4.2"
    assert QueueConfig(queue="4.2", name="Home").label() == "Home"
    assert QueueConfig(queue="4.2", name="Home").short_label() == "Home"


def test_copy_for_new_queue_keeps_look_not_identity():
    base = QueueConfig(
        name="Home", queue="4.2", overlay_mode="ring", overlay_theme="light", remind_before_off_min=30
    )
    new = base.copy_for_new_queue("4.1")
    assert (new.queue, new.region, new.name) == ("4.1", base.region, "")
    assert new.id != base.id
    assert (new.overlay_mode, new.overlay_theme, new.remind_before_off_min) == ("ring", "light", 30)
    assert base.queue == "4.2", "the original is untouched"
