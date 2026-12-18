# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from power_monitor.i18n import tr

STATUS_COLORS = {
    "on": "#22c55e",
    "off": "#ef4444",
    "possible": "#f59e0b",
    "unknown": "#6b7280",
}

STATUSES = ("on", "off", "possible", "unknown")


def status_label(status: str) -> str:
    return tr(f"status.{status if status in STATUSES else 'unknown'}")


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime
    kind: str  # "off" | "possible"
    # Where the feed took it from: "fact" (the published schedule), "preset" (DTEK's weekly
    # template, used for days without a published schedule) or "" when unknown. Not compared.
    origin: str = field(default="", compare=False)

    @property
    def duration_minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def parse_intervals(raw_data: dict, queue: str, treat_possible_as_off: bool = False) -> list[Interval]:
    sched = raw_data.get("schedules", {}).get(queue, {})
    parsed: list[Interval] = []
    for item in sched.get("intervals", []):
        try:
            start = datetime.fromisoformat(item["start"])
            end = datetime.fromisoformat(item["end"])
            kind = item.get("kind", "off")
            if treat_possible_as_off and kind == "possible":
                kind = "off"
            if end > start:
                parsed.append(Interval(start=start, end=end, kind=kind, origin=str(item.get("origin") or "")))
        except Exception:
            continue
    parsed.sort(key=lambda x: x.start)
    return merge_adjacent_intervals(parsed)


def parse_windows(raw_data: dict, queue: str) -> list[Interval]:
    """Hours when an outage is possible by the supplier's template (kind ``"window"``).

    Only the Mykolaiv feed has them (added in ``workarounds``). They are a background for the
    schedule: power is on there unless an outage interval says otherwise.
    """
    sched = raw_data.get("schedules", {}).get(queue, {})
    parsed: list[Interval] = []
    for item in sched.get("windows", []) if isinstance(sched, dict) else []:
        try:
            start = datetime.fromisoformat(item["start"])
            end = datetime.fromisoformat(item["end"])
            if end > start:
                parsed.append(Interval(start=start, end=end, kind="window"))
        except Exception:
            continue
    parsed.sort(key=lambda x: x.start)
    return merge_adjacent_intervals(parsed)


def merge_adjacent_intervals(intervals: list[Interval]) -> list[Interval]:
    if not intervals:
        return []
    merged: list[Interval] = [intervals[0]]
    for iv in intervals[1:]:
        prev = merged[-1]
        if prev.kind == iv.kind and prev.end >= iv.start:
            origin = prev.origin if prev.origin == iv.origin else "mixed"
            merged[-1] = Interval(start=prev.start, end=max(prev.end, iv.end), kind=prev.kind, origin=origin)
        else:
            merged.append(iv)
    return merged


def day_from_template(intervals: list[Interval], day_start: datetime) -> bool:
    """True when the day's schedule comes only from DTEK's weekly template (no published schedule).

    A day without intervals is not marked: it may simply have no outages.
    """
    day_end = day_start + timedelta(days=1)
    day = [iv for iv in intervals if iv.end > day_start and iv.start < day_end]
    return bool(day) and all(iv.origin == "preset" for iv in day)


def notice_text(raw_data: dict) -> str:
    """The supplier's banner (e.g. DTEK "technical works") the feed carries, or ""."""
    notice = raw_data.get("notice")
    text = notice.get("text") if isinstance(notice, dict) else notice
    return " ".join(str(text).split()) if isinstance(text, str) else ""


def compute_schedule_hash(raw_data: dict, queue: str) -> str:
    """Fingerprint of a queue's outages, to notice schedule changes.

    Template windows are left out: a template change alone is not "the schedule was updated".
    """
    sched = raw_data.get("schedules", {}).get(queue, {})
    if isinstance(sched, dict):
        sched = {k: v for k, v in sched.items() if k != "windows"}
    return hashlib.sha256(json.dumps(sched, sort_keys=True).encode("utf-8")).hexdigest()


def summarize_diff(old_intervals: list[Interval], new_intervals: list[Interval]) -> str:
    old_set = {(iv.start.strftime("%d.%m %H:%M"), iv.end.strftime("%H:%M"), iv.kind) for iv in old_intervals}
    new_set = {(iv.start.strftime("%d.%m %H:%M"), iv.end.strftime("%H:%M"), iv.kind) for iv in new_intervals}
    added = sorted(new_set - old_set)
    removed = sorted(old_set - new_set)
    parts: list[str] = []
    if added:
        parts.append(tr("diff.added", items=", ".join(f"{s}–{e}" for s, e, _ in added[:3])))
    if removed:
        parts.append(tr("diff.removed", items=", ".join(f"{s}–{e}" for s, e, _ in removed[:3])))
    return "; ".join(parts) if parts else tr("diff.details")


def format_duration(delta: Optional[timedelta]) -> str:
    if delta is None:
        return "--:--:--"
    total_sec = max(0, int(delta.total_seconds()))
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def find_next_on_window_minutes(intervals: list[Interval], now: datetime) -> Optional[int]:
    """Returns duration in minutes of the next 'on' window (or current 'on' window remaining)."""
    future_offs = [iv for iv in intervals if iv.end > now]
    if not future_offs:
        return None
    current_off = next((iv for iv in future_offs if iv.start <= now < iv.end), None)
    if current_off:
        next_start = current_off.end
        after = [iv for iv in future_offs if iv.start > next_start]
        if not after:
            return None
        return int((after[0].start - next_start).total_seconds() // 60)
    return int((future_offs[0].start - now).total_seconds() // 60)


def current_period(
    intervals: list[Interval], now: datetime
) -> tuple[Optional[datetime], Optional[datetime], Optional[Interval]]:
    """Bounds of the period ``now`` falls into.

    Returns ``(start, end, interval)``: inside an outage interval it is that interval;
    otherwise it is the "power on" gap between the previous interval's end and the next
    one's start (either bound may be None when there is no such interval).
    """
    for iv in intervals:
        if iv.start <= now < iv.end:
            return iv.start, iv.end, iv
    prev_end = max((iv.end for iv in intervals if iv.end <= now), default=None)
    next_start = min((iv.start for iv in intervals if iv.start > now), default=None)
    return prev_end, next_start, None


@dataclass(frozen=True)
class StatusInfo:
    """What is happening now and what happens next, for a list of outage intervals."""

    status: str  # "on" | "off" | "possible" | "unknown"
    next_change: Optional[datetime]  # when the status changes next (None if nothing is scheduled)
    next_kind: str  # status after the change: "on" | "off" | "possible" | ""
    countdown: Optional[timedelta]


def compute_status(intervals: list[Interval], now: datetime) -> StatusInfo:
    if not intervals:
        return StatusInfo("unknown", None, "", None)
    current = next((iv for iv in intervals if iv.start <= now < iv.end), None)
    if current is not None:
        # The next status is whatever starts right where this interval ends: a possible outage
        # can run straight into a definite one (and vice versa) without power in between.
        following = next(
            (iv for iv in intervals if iv.start == current.end and iv.kind != current.kind), None
        )
        next_kind = following.kind if following is not None else "on"
        return StatusInfo(current.kind, current.end, next_kind, current.end - now)
    future = [iv for iv in intervals if iv.start > now]
    if future:
        return StatusInfo("on", future[0].start, future[0].kind, future[0].start - now)
    return StatusInfo("on", None, "", None)


def status_short_label(status: str) -> str:
    """Compact status name for the overlay and the schedule window header."""
    return tr(f"status_short.{status if status in STATUSES else 'unknown'}")


def next_event_text(info: StatusInfo) -> str:
    if info.next_change is None:
        return tr("next.none") if info.status != "unknown" else tr("overlay.no_queue_data")
    time = info.next_change.strftime("%H:%M")
    if info.next_kind == "on":
        return tr("next.on_at", time=time)
    if info.next_kind == "possible":
        # Definite outage turning into a possible one: power may come back here.
        key = "next.maybe_on_at" if info.status == "off" else "next.possible_at"
        return tr(key, time=time)
    return tr("next.off_at", time=time)
