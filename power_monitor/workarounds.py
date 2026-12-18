# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Temporary fixes for problems in the upstream data feed (outages-data).

Mykolaiv: off.energy.mk.ua uses more outage types than the outages-data converter knows
(``src/sources/mykolaiv/parse.js``, ``typeToInterval`` maps only ``OFF`` and ``PROBABLY_OFF``):

- ``SURE_OFF`` ("item-sure-off"): a definite outage. Upstream drops it, so those hours look like
  power is on.
- ``POSSIBLE_OUTAGE`` ("outage possible", from the outage templates): the hours when an outage may
  happen at all, about 4 of every 6 hours. It is a background for the real schedule, not an
  outage; upstream drops it too.

One slot can carry several types (a template slot that also has an outage). The feed carries the
site's own answer in ``raw``, so here the Mykolaiv schedules are rebuilt from it: per slot the
strongest type wins (OFF/SURE_OFF, then PROBABLY_OFF), and template hours become ``windows``.

Remove this module (and its call in ``providers.normalize_feed``) once upstream handles these
types. Until then it is harmless for a fixed feed: rebuilding from ``raw`` gives the same intervals.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

# off.energy.mk.ua outage types -> interval kind, strongest first. Anything else (e.g. ON) = power.
MYKOLAIV_KINDS = {"OFF": "off", "SURE_OFF": "off", "PROBABLY_OFF": "possible"}
_KIND_ORDER = ("off", "possible")
TEMPLATE_TYPE = "POSSIBLE_OUTAGE"  # outage possible by the template: drawn as a background window
DROPPED_UPSTREAM = {"SURE_OFF", TEMPLATE_TYPE}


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


def mykolaiv_schedules_from_raw(raw: dict) -> dict[str, dict[str, list[dict]]]:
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


def fix_mykolaiv_feed(data: dict) -> dict:
    """Returns the feed with Mykolaiv schedules rebuilt from ``raw`` when upstream dropped slots.

    The input is never modified. Any unexpected shape leaves the feed as it is.
    """
    try:
        raw = data.get("raw")
        series = [item for day in raw["fact"]["active"] for item in day["series"]]
        if not any(str(item.get("type")) in DROPPED_UPSTREAM for item in series):
            return data  # nothing that upstream loses
        rebuilt = mykolaiv_schedules_from_raw(raw)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        log.warning("Mykolaiv SURE_OFF workaround skipped, unexpected raw data: %s", exc)
        return data

    schedules = dict(data.get("schedules") or {})
    for label, rebuilt_entry in rebuilt.items():
        entry = dict(schedules.get(label) or {"name": label})
        entry.update(rebuilt_entry)
        schedules[label] = entry
    for label in schedules.keys() - rebuilt.keys():  # queues with no outages at all
        schedules[label] = {**schedules[label], "intervals": [], "windows": []}
    groups = sorted(set(data.get("groups") or []) | set(rebuilt), key=_group_key)
    log.info("Mykolaiv workaround (SURE_OFF, outage windows) applied to %d queues", len(rebuilt))
    return {**data, "schedules": schedules, "groups": groups}


def _group_key(label: str) -> tuple:
    parts = []
    for p in str(label).split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return tuple(parts)


fix_mykolaiv_sure_off = fix_mykolaiv_feed  # name used by 1.2.2
