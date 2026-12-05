# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Temporary fixes for problems in the upstream data feed (outages-data).

Mykolaiv: off.energy.mk.ua marks some outages as ``SURE_OFF`` ("item-sure-off" on the site),
but the outages-data converter only knows ``OFF`` and ``PROBABLY_OFF`` and drops everything
else (``src/sources/mykolaiv/parse.js``, ``typeToInterval``). Those hours then look like power
is on. The feed also carries the site's own answer in ``raw``, so here the Mykolaiv schedules
are rebuilt from it with ``SURE_OFF`` counted as an outage.

Remove this module (and its call in ``providers.normalize_feed``) once upstream maps
``SURE_OFF``. Until then it is harmless for a fixed feed: rebuilding from ``raw`` gives the
same intervals.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

# off.energy.mk.ua outage types -> interval kind. Anything else (e.g. ON) means power.
MYKOLAIV_KINDS = {"OFF": "off", "SURE_OFF": "off", "PROBABLY_OFF": "possible"}
DROPPED_UPSTREAM = {"SURE_OFF"}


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


def mykolaiv_schedules_from_raw(raw: dict) -> dict[str, list[dict]]:
    """``{"1.1": [{"start", "end", "kind"}, ...]}`` built from the site's own data in ``raw``."""
    preset = raw["preset"]
    queues = {q["id"]: q["name"] for q in preset["queues"]}
    slots = {s["id"]: (_minutes(s["start"], False), _minutes(s["end"], True)) for s in preset["slots"]}

    spans: dict[str, list[tuple[datetime, datetime, str]]] = {}
    for day_schedule in raw["fact"]["active"]:
        midnight_utc = datetime.fromisoformat(day_schedule["from"].replace("Z", "+00:00"))
        local = (midnight_utc + kyiv_offset(midnight_utc)).replace(tzinfo=None)
        day = local + timedelta(hours=12)  # "from" is 00:00 Kyiv; tolerate it being a bit off
        day = day.replace(hour=0, minute=0, second=0, microsecond=0)
        for item in day_schedule["series"]:
            kind = MYKOLAIV_KINDS.get(str(item.get("type")))
            label = queues.get(item.get("outage_queue_id"))
            slot = slots.get(item.get("time_series_id"))
            if kind is None or label is None or slot is None or slot[1] <= slot[0]:
                continue
            start = kyiv_wall_to_instant(day, slot[0])
            end = kyiv_wall_to_instant(day, slot[1])
            spans.setdefault(label, []).append((start, end, kind))

    result: dict[str, list[dict]] = {}
    for label, items in spans.items():
        merged: list[list] = []
        for start, end, kind in sorted(items):
            if merged and merged[-1][2] == kind and merged[-1][1] >= start:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end, kind])
        result[label] = [
            {"start": s.isoformat(), "end": e.isoformat(), "kind": k, "origin": "power-monitor-fix"}
            for s, e, k in merged
        ]
    return result


def fix_mykolaiv_sure_off(data: dict) -> dict:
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
    for label, intervals in rebuilt.items():
        entry = dict(schedules.get(label) or {"name": label})
        entry["intervals"] = intervals
        schedules[label] = entry
    for label in schedules.keys() - rebuilt.keys():  # queues with no outages at all
        schedules[label] = {**schedules[label], "intervals": []}
    groups = sorted(set(data.get("groups") or []) | set(rebuilt), key=_group_key)
    log.info("Mykolaiv SURE_OFF workaround applied to %d queues", len(rebuilt))
    return {**data, "schedules": schedules, "groups": groups}


def _group_key(label: str) -> tuple:
    parts = []
    for p in str(label).split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return tuple(parts)
