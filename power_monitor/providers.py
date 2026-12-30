# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
from __future__ import annotations

import json
import logging
import threading

from PySide6.QtCore import QObject, Signal

from power_monitor import config, mykolaiv
from power_monitor.i18n import tr

log = logging.getLogger(__name__)
_cache_lock = threading.Lock()  # downloads of several regions run in parallel threads

# Where the schedule data comes from (shown in the app with a link).
DATA_SOURCE_URL = mykolaiv.SITE_URL


class RegionUnavailable(RuntimeError):
    """The region has no working data source at the moment."""


def is_available(region: str) -> bool:
    return region in config.AVAILABLE_REGIONS


def data_attribution_html() -> str:
    return tr("data.attribution_html", url=DATA_SOURCE_URL)


def fetch_raw(region: str) -> dict:
    """Downloads a region's source data (what the cache keeps)."""
    if region == "mykolaiv" and is_available(region):
        return mykolaiv.fetch_raw()
    raise RegionUnavailable(region)


def build_feed(region: str, raw: dict) -> dict:
    """The app's schedule document for a region from its source data."""
    if region == "mykolaiv":
        return mykolaiv.build_feed(raw)
    raise RegionUnavailable(region)


class FetchWorker(QObject):
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, region: str) -> None:
        super().__init__()
        self.region = region

    def run(self) -> None:
        try:
            raw = fetch_raw(self.region)
            feed = build_feed(self.region, raw)
        except Exception as exc:  # network, HTTP or format errors: keep working from the cache
            self.failed.emit(str(exc))
            return
        save_cached_data(self.region, raw)  # the cache keeps the source data as downloaded
        self.finished.emit(feed)


def _read_cache() -> dict[str, dict]:
    """``{region: feed}`` from the cache file; also reads the 1.2 format ``{region, data}``."""
    try:
        cached = json.loads(config.STATE_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(cached, dict):
        return {}
    regions = cached.get("regions")
    if isinstance(regions, dict):
        return {k: v for k, v in regions.items() if isinstance(v, dict)}
    if isinstance(cached.get("region"), str) and isinstance(cached.get("data"), dict):
        return {cached["region"]: cached["data"]}
    return {}


def save_cached_data(region: str, data: dict) -> None:
    """Best effort: a read-only or full disk must not turn a successful download into an error.

    One file keeps the last source data of every region, so several tracked regions share it.
    """
    try:
        with _cache_lock:
            regions = _read_cache()
            regions[region] = data
            config.STATE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            config.STATE_CACHE_PATH.write_text(
                json.dumps({"regions": regions}, ensure_ascii=False), encoding="utf-8"
            )
    except OSError as exc:
        log.warning("Could not write cache %s: %s", config.STATE_CACHE_PATH, exc)


def load_cached_data(region: str) -> dict | None:
    """The region's schedule from the last download, or None (also for an unavailable region)."""
    if not is_available(region):
        return None
    raw = mykolaiv.raw_from_cache(_read_cache().get(region)) if region == "mykolaiv" else None
    if raw is None:
        return None
    try:
        return build_feed(region, raw)
    except (KeyError, TypeError, ValueError) as exc:
        log.warning("Ignoring an unreadable cache for %s: %s", region, exc)
        return None
