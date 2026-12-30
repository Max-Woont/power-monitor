# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Persistent application settings (``~/.power_monitor/config.json``)."""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Optional

from power_monitor.i18n import LANGUAGE_CHOICES, tr

CONFIG_DIR = Path.home() / ".power_monitor"
CONFIG_PATH = CONFIG_DIR / "config.json"
STATE_CACHE_PATH = CONFIG_DIR / "state_cache.json"

# Option keys; their display names are translated with i18n.labels("<prefix>", KEYS).
REGIONS = ("mykolaiv", "dtek-kem", "dtek-krem", "dtek-dnem", "dtek-oem", "ztoe")  # prefix "region"
# Regions with a working data source. The others stay selectable in old configs but show as
# temporarily unavailable: their schedules came from outages-data, which stopped working.
AVAILABLE_REGIONS = ("mykolaiv",)
OVERLAY_MODES = ("full", "compact", "minimal", "ring", "bar")  # prefix "overlay_mode"
THEMES = ("dark", "light", "status", "custom")  # prefix "theme" (overlay and schedule window)
OVERLAY_THEMES = THEMES
OVERLAY_ANCHORS = (
    "free",
    "top-left",
    "top-center",
    "top-right",
    "bottom-left",
    "bottom-center",
    "bottom-right",
)  # prefix "anchor"
NOTIFY_METHODS = ("system", "builtin", "both")  # prefix "notify_method"
TRAY_ICON_STYLES = ("bolt_badge", "battery")  # prefix "tray_style"

MAX_QUEUES = 6  # tracked queues, each with its own overlay

# Field name -> (min, max) for integer settings; out-of-range values are clamped on load.
# Covers both AppConfig and QueueConfig fields (the names do not overlap).
INT_RANGES: dict[str, tuple[int, int]] = {
    "poll_interval_min": (1, 60),
    "remind_before_off_min": (0, 60),
    "remind_before_on_min": (0, 60),
    "remind_before_window_min": (0, 60),
    "quiet_start_hour": (0, 23),
    "quiet_end_hour": (0, 23),
    "min_charge_window_min": (15, 240),
    "overlay_opacity": (25, 100),
    "overlay_bg_opacity": (0, 100),
    "overlay_scale": (50, 250),
    "overlay_width": (160, 640),
    "overlay_corner_radius": (0, 32),
    "overlay_margin": (0, 200),
    "overlay_timeline_hours": (3, 24),
    "overlay_warn_min": (0, 120),
    "overlay_auto_hide_min": (0, 720),
    "notify_duration_sec": (3, 60),
    "popup_bg_opacity": (40, 100),
    "popup_scale": (75, 200),
    "popup_width": (280, 560),
    "popup_corner_radius": (0, 24),
    "overlay_x": (-10000, 10000),
    "overlay_y": (-10000, 10000),
}

# Field name -> allowed values for enumerated settings; unknown values fall back to the default.
_CHOICES: dict[str, tuple[str, ...]] = {
    "language": LANGUAGE_CHOICES,
    "region": REGIONS,
    "tray_icon_style": TRAY_ICON_STYLES,
    "notify_method": NOTIFY_METHODS,
    "overlay_mode": OVERLAY_MODES,
    "overlay_theme": THEMES,
    "overlay_anchor": OVERLAY_ANCHORS,
    "popup_theme": THEMES,
}

# Colour fields accept "#rrggbb" or "" (= use the theme / status colour).
_COLOR_FIELDS = (
    "overlay_bg_color",
    "overlay_text_color",
    "overlay_accent_color",
    "popup_bg_color",
    "popup_text_color",
    "popup_accent_color",
)
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _new_id() -> str:
    return secrets.token_hex(4)


def _assign_from_dict(obj, raw: dict) -> None:
    """Copies values of the right type from untrusted JSON into a dataclass, ignoring the rest."""
    for f in fields(obj):
        if f.name not in raw:
            continue
        default = getattr(obj, f.name)
        value = raw[f.name]
        if isinstance(default, bool):
            if isinstance(value, bool):
                setattr(obj, f.name, value)
        elif isinstance(default, int):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                setattr(obj, f.name, int(value))
        elif isinstance(default, str):
            if isinstance(value, str):
                setattr(obj, f.name, value)


def _sanitize_fields(obj) -> None:
    """Clamps ranges, resets unknown choices and invalid colours of the fields ``obj`` has."""
    defaults = type(obj)()
    names = {f.name for f in fields(obj)}
    for name, (lo, hi) in INT_RANGES.items():
        if name in names:
            setattr(obj, name, max(lo, min(hi, int(getattr(obj, name)))))
    for name, choices in _CHOICES.items():
        if name in names and getattr(obj, name) not in choices:
            setattr(obj, name, getattr(defaults, name))
    for name in _COLOR_FIELDS:
        if name in names:
            value = getattr(obj, name).strip()
            setattr(obj, name, value.lower() if _HEX_RE.match(value) else "")


# Overlay fields that describe where/how the overlay behaves rather than how it looks.
_OVERLAY_BEHAVIOUR = frozenset(
    {
        "overlay_visible",
        "overlay_always_on_top",
        "overlay_click_through",
        "overlay_lock_position",
        "overlay_anchor",
        "overlay_margin",
        "overlay_x",
        "overlay_y",
        "overlay_auto_hide_min",
    }
)


@dataclass
class QueueConfig:
    """One tracked queue: where its schedule comes from, its notifications and its own overlay."""

    # Stable key, so overlays and notifications survive renames and reordering.
    id: str = field(default_factory=_new_id)
    name: str = ""  # optional label such as "Home"; "" = "Queue 4.2"
    region: str = "mykolaiv"
    queue: str = "4.2"

    # Notifications for this queue
    notify_enabled: bool = True  # status changes, schedule changes and reminders
    remind_before_off_min: int = 15
    remind_before_on_min: int = 5
    remind_before_window_min: int = 10  # before hours when an outage is possible by the template; 0 = off

    # Overlay: behaviour
    overlay_visible: bool = True
    overlay_always_on_top: bool = True
    overlay_click_through: bool = False
    overlay_lock_position: bool = False
    overlay_anchor: str = "free"
    overlay_margin: int = 24
    overlay_x: int = 40
    overlay_y: int = 40
    overlay_auto_hide_min: int = 0  # 0 = off; hide while power is on and the outage is further away

    # Overlay: look
    overlay_mode: str = "full"
    overlay_theme: str = "dark"
    overlay_opacity: int = 92  # whole window, 25..100
    overlay_bg_opacity: int = 90  # background only, 0..100
    overlay_scale: int = 100  # percent
    overlay_width: int = 264  # px at 100 % (full / bar modes)
    overlay_corner_radius: int = 12
    overlay_border: bool = True
    overlay_font_family: str = ""  # "" = system default
    overlay_bg_color: str = ""
    overlay_text_color: str = ""
    overlay_accent_color: str = ""  # "" = colour of current status

    # Overlay: elements
    overlay_show_status: bool = True
    overlay_show_queue: bool = True
    overlay_show_next: bool = True
    overlay_show_hint: bool = True
    overlay_show_timeline: bool = True
    overlay_show_seconds: bool = True
    overlay_timeline_hours: int = 12
    overlay_warn_min: int = 10  # highlight the timer during the last N minutes; 0 = off

    @classmethod
    def from_dict(cls, raw: dict) -> QueueConfig:
        q = cls()
        _assign_from_dict(q, raw)
        q.sanitize()
        return q

    def sanitize(self) -> None:
        _sanitize_fields(self)
        self.queue = self.queue.strip() or type(self)().queue
        self.name = " ".join(self.name.split())[:40]
        self.id = "".join(ch for ch in self.id if ch.isalnum())[:16] or _new_id()

    @property
    def key(self) -> tuple[str, str]:
        return self.region, self.queue

    def label(self) -> str:
        """Display name: the custom name, or "Queue 4.2"."""
        return self.name or tr("queue.label", queue=self.queue)

    def short_label(self) -> str:
        """Compact name for the overlay: the custom name, or "Q 4.2"."""
        return self.name or tr("queue.short", queue=self.queue)

    def reset_overlay_look(self) -> None:
        """Restores every overlay appearance setting (not position/behaviour) to defaults."""
        defaults = type(self)()
        for f in fields(self):
            if f.name.startswith("overlay_") and f.name not in _OVERLAY_BEHAVIOUR:
                setattr(self, f.name, getattr(defaults, f.name))

    def copy_for_new_queue(self, queue: str, region: Optional[str] = None) -> QueueConfig:
        """A new queue with this queue's overlay look and notification settings."""
        return replace(self, id=_new_id(), name="", queue=queue, region=region or self.region)


@dataclass
class AppConfig:
    language: str = "auto"  # "auto" | "uk" | "ru" | "en"
    autostart: bool = False  # start when the user signs in (see autostart.py)
    queues: list[QueueConfig] = field(default_factory=lambda: [QueueConfig()])
    poll_interval_min: int = 5
    treat_possible_as_off: bool = False
    show_outage_windows: bool = True  # template hours with a possible outage, drawn on the timelines

    # Notifications & QOL (shared by all queues)
    quiet_hours_enabled: bool = True
    quiet_start_hour: int = 23
    quiet_end_hour: int = 7
    min_charge_window_min: int = 60  # ALLPOWERS R1500 Lite full charge ~60 min
    notify_method: str = "system"  # "system" | "builtin" | "both"; see NOTIFY_METHODS
    notify_duration_sec: int = 8

    # Tray
    tray_icon_style: str = "bolt_badge"
    tray_queue: str = ""  # id of the queue the tray icon follows; "" = worst status of all queues

    # Schedule window (opened from the tray)
    popup_theme: str = "dark"
    popup_accent_color: str = ""  # "" = colour of current status
    popup_bg_color: str = ""
    popup_text_color: str = ""
    popup_bg_opacity: int = 97
    popup_scale: int = 100
    popup_width: int = 340
    popup_corner_radius: int = 12
    popup_border: bool = True
    popup_font_family: str = ""
    popup_show_status: bool = True
    popup_show_day_bar: bool = True
    popup_show_durations: bool = True
    popup_show_summary: bool = True

    @classmethod
    def load(cls) -> AppConfig:
        if CONFIG_PATH.exists():
            try:
                raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return cls.from_dict(raw)
            except (OSError, ValueError):
                pass
        return cls()

    @classmethod
    def from_dict(cls, raw: dict) -> AppConfig:
        """Builds a config from untrusted JSON: unknown keys are dropped, bad values reset/clamped.

        Files from 1.2 and older have one queue and its overlay at the top level; they become
        the first (and only) tracked queue.
        """
        cfg = cls()
        _assign_from_dict(cfg, raw)
        queues_raw = raw.get("queues")
        if isinstance(queues_raw, list):
            cfg.queues = [QueueConfig.from_dict(q) for q in queues_raw if isinstance(q, dict)]
        else:
            cfg.queues = [QueueConfig.from_dict(raw)]  # old flat format
        cfg.sanitize()
        return cfg

    def sanitize(self) -> None:
        _sanitize_fields(self)
        seen_ids: set[str] = set()
        seen_keys: set[tuple[str, str]] = set()
        queues: list[QueueConfig] = []
        for q in self.queues:
            q.sanitize()
            if q.key in seen_keys:  # the same queue twice would mean two identical overlays
                continue
            while q.id in seen_ids:
                q.id = _new_id()
            seen_ids.add(q.id)
            seen_keys.add(q.key)
            queues.append(q)
        self.queues = queues[:MAX_QUEUES] or [QueueConfig()]
        self.queues[0].sanitize()
        if self.queue_by_id(self.tray_queue) is None:  # removed queue: back to "all queues"
            self.tray_queue = ""

    def queue_by_id(self, queue_id: str) -> Optional[QueueConfig]:
        return next((q for q in self.queues if q.id == queue_id), None)

    @property
    def regions(self) -> list[str]:
        """Regions of the tracked queues, in order, without repeats."""
        return list(dict.fromkeys(q.region for q in self.queues))

    def copy(self) -> AppConfig:
        """Independent copy (queues included), e.g. a draft for the settings dialog."""
        return replace(self, queues=[replace(q) for q in self.queues])

    def reset_popup_look(self) -> None:
        """Restores every schedule window setting to defaults."""
        defaults = type(self)()
        for f in fields(self):
            if f.name.startswith("popup_"):
                setattr(self, f.name, getattr(defaults, f.name))

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
