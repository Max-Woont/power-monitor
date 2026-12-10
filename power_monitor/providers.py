# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
from __future__ import annotations

import json
import logging
import threading

import requests
from PySide6.QtCore import QObject, Signal

from power_monitor import config, workarounds
from power_monitor.i18n import tr

log = logging.getLogger(__name__)
_cache_lock = threading.Lock()  # downloads of several regions run in parallel threads

FEED_URL_TEMPLATE = "https://raw.githubusercontent.com/mrkaktuz/outages-data/data/{region}.json"

# The feed is licensed CC BY 4.0 and must be credited in this exact form (see THIRD_PARTY_NOTICES.md).
DATA_SOURCE_URL = "https://github.com/mrkaktuz/outages-data"


def normalize_feed(region: str, data: dict) -> dict:
    """Applies temporary fixes for known upstream feed problems (see workarounds.py)."""
    if region == "mykolaiv":
        return workarounds.fix_mykolaiv_sure_off(data)
    return data


def data_attribution_html() -> str:
    return tr("data.attribution_html", url=DATA_SOURCE_URL)


class FetchWorker(QObject):
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, region: str) -> None:
        super().__init__()
        self.region = region

    def run(self) -> None:
        url = FEED_URL_TEMPLATE.format(region=self.region)
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("unexpected feed format")
        except Exception as exc:  # network, HTTP or JSON errors: keep working from the cache
            self.failed.emit(str(exc))
            return
        save_cached_data(self.region, data)  # the cache keeps the feed exactly as downloaded
        self.finished.emit(normalize_feed(self.region, data))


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

    One file keeps the last feed of every region, so several tracked regions share it.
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
    data = _read_cache().get(region)
    return normalize_feed(region, data) if data is not None else None
