# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Mykolaiv region: the schedule straight from the Mykolaivoblenergo site (off.energy.mk.ua).

The site has a public JSON API; three endpoints are joined:

- ``/api/outage-queue/by-type/3``: the sub-queues, ``[{id, name: "1.1" ... "6.2"}]``;
- ``/api/schedule/time-series``: the 48 half-hour slots, ``[{id, start: "HH:MM:SS", end}]``
  (the last ``end`` is "00:00:00", meaning 24:00);
- ``/api/v2/schedule/active``: one entry per published day, ``[{from, to, series: [{time_series_id,
  outage_queue_id, type}]}]``, where ``from`` is the UTC instant of 00:00 Kyiv time of that day.

Slot types: ``OFF`` and ``SURE_OFF`` are outages, ``PROBABLY_OFF`` a possible outage (yellow),
``POSSIBLE_OUTAGE`` the hours when an outage may happen by the outage templates (about 4 of every
6 hours; drawn as a background, not an outage). One slot can carry several types: the strongest
wins (OFF/SURE_OFF, then PROBABLY_OFF).

The result has the same shape the app reads everywhere: ``{"groups", "schedules": {"1.1":
{"name", "intervals", "windows"}}, ...}``. The cache keeps the site's answer (``raw``); a cache
from 1.3 (an outages-data document, which embeds the same answer under ``raw``) is read as well.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://off.energy.mk.ua"
SITE_URL = f"{BASE_URL}/"
QUEUES_PATH = "/api/outage-queue/by-type/3"
SLOTS_PATH = "/api/schedule/time-series"
ACTIVE_PATH = "/api/v2/schedule/active"
REQUEST_TIMEOUT_S = 20
HEADERS = {"Accept": "application/json", "User-Agent": "PowerMonitor (desktop app)"}

# off.energy.mk.ua outage types -> interval kind, strongest first. Anything else (e.g. ON) = power.
MYKOLAIV_KINDS = {"OFF": "off", "SURE_OFF": "off", "PROBABLY_OFF": "possible"}
_KIND_ORDER = ("off", "possible")
TEMPLATE_TYPE = "POSSIBLE_OUTAGE"  # outage possible by the template: drawn as a background window


# ---------------------------------------------------------------- Kyiv time
def _last_sunday(year: int, month: int) -> datetime:
    """00:00 UTC of the last Sunday of the month."""
    first_next = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    last = first_next - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - 6) % 7)


def kyiv_offset(instant: datetime) -> timedelta:
    """UTC offset of Europe/Kyiv at an instant: +2, or +3 under the EU summer time rule.

    Summer time runs from 01:00 UTC on the last Sunday of March to 01:00 UTC on the last Sunday
    of October. Computed by hand because ``zoneinfo`` needs the extra ``tzdata`` package on
    Windows.
    """
    utc = instant.astimezone(timezone.utc)
    start = _last_sunday(utc.year, 3) + timedelta(hours=1)
    end = _last_sunday(utc.year, 10) + timedelta(hours=1)
    return timedelta(hours=3 if start <= utc < end else 2)


def kyiv_wall_to_instant(day: datetime, minutes: int) -> datetime:
    """``minutes`` after midnight on the Kyiv calendar day ``day`` (naive date), as an aware time."""
    wall = datetime(day.year, day.month, day.day) + timedelta(minutes=minutes)
    guess = (wall - timedelta(hours=2)).replace(tzinfo=timezone.utc)  # winter offset first
    offset = kyiv_offset(guess)
    offset = kyiv_offset((wall - offset).replace(tzinfo=timezone.utc))
    return (wall - offset).replace(tzinfo=timezone.utc).astimezone(timezone(offset))


# ----------------------------------------------------------------- Mykolaiv
def _minutes(value: str, is_end: bool) -> int:
    hours, mins = str(value).strip().split(":")[:2]
    total = int(hours) * 60 + int(mins)
    return 24 * 60 if is_end and total == 0 else total  # a last slot ending "00:00" means 24:00


def _merge(spans: list[tuple[datetime, datetime, str]]) -> list[list]:
    merged: list[list] = []
    for start, end, kind in sorted(spans):
        if merged and merged[-1][2] == kind and merged[-1][1] >= start:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end, kind])
    return merged


def schedules_from_raw(raw: dict) -> dict[str, dict[str, list[dict]]]:
    """``{"1.1": {"intervals": [...], "windows": [...]}}`` built from the site's own data in ``raw``.

    Each item is ``{"start", "end", "kind"}``; windows have kind ``"window"``.
    """
    preset = raw["preset"]
    queues = {q["id"]: q["name"] for q in preset["queues"]}
    slots = {s["id"]: (_minutes(s["start"], False), _minutes(s["end"], True)) for s in preset["slots"]}

    # (label, slot start) -> types of that slot; a slot can have a template and an outage at once.
    types: dict[tuple[str, datetime], set[str]] = {}
    ends: dict[tuple[str, datetime], datetime] = {}
    for day_schedule in raw["fact"]["active"]:
        midnight_utc = datetime.fromisoformat(day_schedule["from"].replace("Z", "+00:00"))
        local = (midnight_utc + kyiv_offset(midnight_utc)).replace(tzinfo=None)
        day = local + timedelta(hours=12)  # "from" is 00:00 Kyiv; tolerate it being a bit off
        day = day.replace(hour=0, minute=0, second=0, microsecond=0)
        for item in day_schedule["series"]:
            label = queues.get(item.get("outage_queue_id"))
            slot = slots.get(item.get("time_series_id"))
            if label is None or slot is None or slot[1] <= slot[0]:
                continue
            key = (label, kyiv_wall_to_instant(day, slot[0]))
            types.setdefault(key, set()).add(str(item.get("type")))
            ends[key] = kyiv_wall_to_instant(day, slot[1])

    spans: dict[str, list[tuple[datetime, datetime, str]]] = {}
    windows: dict[str, list[tuple[datetime, datetime, str]]] = {}
    for (label, start), slot_types in types.items():
        kinds = {MYKOLAIV_KINDS[t] for t in slot_types if t in MYKOLAIV_KINDS}
        kind = next((k for k in _KIND_ORDER if k in kinds), None)
        if kind is not None:
            spans.setdefault(label, []).append((start, ends[(label, start)], kind))
        if TEMPLATE_TYPE in slot_types:
            windows.setdefault(label, []).append((start, ends[(label, start)], "window"))

    def as_items(items):
        return [
            {"start": s.isoformat(), "end": e.isoformat(), "kind": k, "origin": "power-monitor-fix"}
            for s, e, k in _merge(items)
        ]

    labels = set(spans) | set(windows)
    return {
        label: {"intervals": as_items(spans.get(label, [])), "windows": as_items(windows.get(label, []))}
        for label in labels
    }


# ------------------------------------------------------------------ the site
def _get_json(path: str, session) -> object:
    resp = session.get(BASE_URL + path, headers=HEADERS, timeout=REQUEST_TIMEOUT_S)
    resp.raise_for_status()
    return resp.json()


def fetch_raw(session=None) -> dict:
    """Downloads the site's answer as ``{"preset": {"queues", "slots"}, "fact": {"active"}}``.

    Raises on network/HTTP errors and on an answer that is not what the site normally sends.
    """
    session = session or requests
    queues = _get_json(QUEUES_PATH, session)
    slots = _get_json(SLOTS_PATH, session)
    active = _get_json(ACTIVE_PATH, session)
    if not isinstance(queues, list) or not queues:
        raise ValueError("Mykolaiv API returned no queues")
    if not isinstance(slots, list) or not slots:
        raise ValueError("Mykolaiv API returned no time slots")
    if not isinstance(active, list):
        raise ValueError("Mykolaiv API returned no active schedule")
    return {"preset": {"queues": queues, "slots": slots}, "fact": {"active": active}}


def raw_from_cache(data: dict) -> Optional[dict]:
    """The site's answer from a cache entry: our own format, or an outages-data document (1.3)."""
    if not isinstance(data, dict):
        return None
    for candidate in (data, data.get("raw")):
        if isinstance(candidate, dict) and isinstance(candidate.get("preset"), dict):
            if isinstance(candidate.get("fact"), dict):
                return candidate
    return None


def _updated_at(active: list) -> str:
    """Latest ``updated_at`` of the published series as an ISO time in Kyiv, or ""."""
    latest = None
    for day in active:
        for item in day.get("series", []) if isinstance(day, dict) else []:
            try:
                t = datetime.fromisoformat(str(item.get("updated_at")).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                continue
            if t.tzinfo is not None and (latest is None or t > latest):
                latest = t
    return latest.astimezone(timezone(kyiv_offset(latest))).isoformat() if latest else ""


def build_feed(raw: dict) -> dict:
    """The app's schedule document for the Mykolaiv region, built from the site's answer.

    Every queue the site lists is in it, also one without outages (that one has power).
    Raises ``ValueError`` (or ``KeyError``/``TypeError``) on an answer of an unexpected shape.
    """
    schedules = schedules_from_raw(raw)
    labels = {str(q["name"]) for q in raw["preset"]["queues"] if q.get("name")}
    groups = sorted(labels | set(schedules), key=_group_key)
    return {
        "source": {"id": "mykolaiv", "name": "Mykolaivoblenergo", "url": SITE_URL},
        "updatedAt": _updated_at(raw["fact"]["active"]),
        "notice": None,
        "groups": groups,
        "schedules": {
            label: {"name": label, **schedules.get(label, {"intervals": [], "windows": []})}
            for label in groups
        },
    }


def _group_key(label: str) -> tuple:
    parts = []
    for p in str(label).split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return tuple(parts)
