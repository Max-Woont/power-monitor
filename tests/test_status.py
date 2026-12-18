# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Status, countdown and schedule parsing logic (no Qt)."""

from datetime import timedelta

from conftest import make_intervals

from power_monitor.i18n import tr
from power_monitor.models import (
    Interval,
    compute_schedule_hash,
    compute_status,
    current_period,
    find_next_on_window_minutes,
    format_duration,
    merge_adjacent_intervals,
    next_event_text,
    parse_intervals,
    status_label,
)


def at(day, hours):
    return day + timedelta(hours=hours)


def test_status_unknown_without_data(day):
    info = compute_status([], day)
    assert (info.status, info.next_change, info.countdown) == ("unknown", None, None)
    assert next_event_text(info) == tr("overlay.no_queue_data")


def test_status_inside_outage(day, schedule):
    info = compute_status(schedule, at(day, 9))
    assert info.status == "off"
    assert info.next_change == at(day, 10)
    assert info.next_kind == "on"
    assert info.countdown == timedelta(hours=1)
    assert next_event_text(info) == tr("next.on_at", time="10:00")


def test_status_inside_possible_outage(day, schedule):
    info = compute_status(schedule, at(day, 14.5))
    assert info.status == "possible"
    assert info.countdown == timedelta(minutes=30)


def test_status_between_outages(day, schedule):
    info = compute_status(schedule, at(day, 11))
    assert info.status == "on"
    assert info.next_change == at(day, 13)
    assert info.next_kind == "possible"
    assert next_event_text(info) == tr("next.possible_at", time="13:00")


def test_status_boundaries_are_half_open(day, schedule):
    assert compute_status(schedule, at(day, 8)).status == "off"  # start is inside
    assert compute_status(schedule, at(day, 10)).status == "on"  # end is outside


def test_status_after_last_outage(day, schedule):
    info = compute_status(schedule, at(day, 40))
    assert (info.status, info.next_change, info.countdown) == ("on", None, None)
    assert next_event_text(info) == tr("next.none")


def test_status_label_unknown_values():
    assert status_label("off") == tr("status.off")
    assert status_label("weird") == tr("status.unknown")


def test_format_duration():
    assert format_duration(None) == "--:--:--"
    assert format_duration(timedelta(hours=1, minutes=2, seconds=3)) == "01:02:03"
    assert format_duration(timedelta(hours=26)) == "26:00:00"
    assert format_duration(timedelta(seconds=-5)) == "00:00:00"


def test_next_on_window(day, schedule):
    # Inside 08-10 off: the next "on" window is 10:00-13:00.
    assert find_next_on_window_minutes(schedule, at(day, 9)) == 180
    # Power is on at 11:00: the current window lasts until 13:00.
    assert find_next_on_window_minutes(schedule, at(day, 11)) == 120
    # Inside the last outage: nothing after it.
    assert find_next_on_window_minutes(schedule, at(day, 33)) is None
    assert find_next_on_window_minutes([], day) is None


def test_current_period(day, schedule):
    start, end, iv = current_period(schedule, at(day, 9))
    assert (start, end, iv.kind) == (at(day, 8), at(day, 10), "off")
    start, end, iv = current_period(schedule, at(day, 11))
    assert (start, end, iv) == (at(day, 10), at(day, 13), None)
    start, end, iv = current_period(schedule, at(day, 1))
    assert (start, end) == (None, at(day, 8))


def _raw(intervals, queue="4.2"):
    return {"schedules": {queue: {"intervals": intervals}}}


def test_parse_skips_bad_items_and_sorts():
    raw = _raw(
        [
            {"start": "2026-11-24T13:00:00+02:00", "end": "2026-11-24T15:00:00+02:00", "kind": "possible"},
            {"start": "not a date", "end": "2026-11-24T15:00:00+02:00"},
            {"start": "2026-11-24T09:00:00+02:00"},  # no end
            {"start": "2026-11-24T12:00:00+02:00", "end": "2026-11-24T11:00:00+02:00"},  # reversed
            {
                "start": "2026-11-24T08:00:00+02:00",
                "end": "2026-11-24T10:00:00+02:00",
            },  # kind defaults to off
        ]
    )
    ivs = parse_intervals(raw, "4.2")
    assert [(iv.start.hour, iv.end.hour, iv.kind) for iv in ivs] == [(8, 10, "off"), (13, 15, "possible")]


def test_parse_unknown_queue_and_empty_feed():
    assert parse_intervals({}, "4.2") == []
    assert parse_intervals(_raw([]), "1.1") == []


def test_parse_possible_as_off_merges_neighbours():
    raw = _raw(
        [
            {"start": "2026-11-24T08:00:00+02:00", "end": "2026-11-24T10:00:00+02:00", "kind": "off"},
            {"start": "2026-11-24T10:00:00+02:00", "end": "2026-11-24T12:00:00+02:00", "kind": "possible"},
        ]
    )
    assert len(parse_intervals(raw, "4.2")) == 2
    merged = parse_intervals(raw, "4.2", treat_possible_as_off=True)
    assert [(iv.start.hour, iv.end.hour, iv.kind) for iv in merged] == [(8, 12, "off")]


def test_merge_overlapping_same_kind(day):
    ivs = make_intervals(day, [(1, 3, "off"), (2, 5, "off"), (5, 6, "possible")])
    merged = merge_adjacent_intervals(ivs)
    assert [(iv.start.hour, iv.end.hour, iv.kind) for iv in merged] == [(1, 5, "off"), (5, 6, "possible")]
    assert merge_adjacent_intervals([]) == []


def test_duration_minutes(day):
    assert Interval(at(day, 1), at(day, 2.5), "off").duration_minutes == 90


def test_schedule_hash_only_depends_on_the_queue():
    a = _raw([{"start": "x", "end": "y"}])
    b = {**a, "updated": "something else", "schedules": {**a["schedules"], "1.1": {"intervals": []}}}
    assert compute_schedule_hash(a, "4.2") == compute_schedule_hash(b, "4.2")
    assert compute_schedule_hash(a, "4.2") != compute_schedule_hash(_raw([]), "4.2")


def test_possible_running_into_outage(day):
    """Yellow zone 12-14 straight into red 14-16: next comes the outage, not power."""
    ivs = make_intervals(day, [(12, 14, "possible"), (14, 16, "off")])
    info = compute_status(ivs, at(day, 13))
    assert (info.status, info.next_kind, info.next_change) == ("possible", "off", at(day, 14))
    assert next_event_text(info) == tr("next.off_at", time="14:00")
    info = compute_status(ivs, at(day, 15))
    assert (info.status, info.next_kind, info.next_change) == ("off", "on", at(day, 16))
    assert next_event_text(info) == tr("next.on_at", time="16:00")


def test_outage_running_into_possible(day):
    ivs = make_intervals(day, [(8, 10, "off"), (10, 12, "possible")])
    info = compute_status(ivs, at(day, 9))
    assert (info.next_kind, info.next_change) == ("possible", at(day, 10))
    assert next_event_text(info) == tr("next.maybe_on_at", time="10:00")
    info = compute_status(ivs, at(day, 11))
    assert next_event_text(info) == tr("next.on_at", time="12:00")


def test_gap_after_possible_means_power(day):
    ivs = make_intervals(day, [(12, 14, "possible"), (15, 16, "off")])
    info = compute_status(ivs, at(day, 13))
    assert (info.next_kind, info.next_change) == ("on", at(day, 14))


def test_short_status_labels_fit_the_overlay():
    from power_monitor.i18n import CATALOGS, set_language
    from power_monitor.models import STATUSES, status_short_label

    for lang in CATALOGS:
        set_language(lang)
        for status in STATUSES:
            assert len(status_short_label(status)) <= 12, (lang, status)


def test_parse_windows(day):
    from power_monitor.models import parse_windows

    raw = {
        "schedules": {
            "4.2": {
                "intervals": [],
                "windows": [
                    {
                        "start": "2026-11-24T06:00:00+02:00",
                        "end": "2026-11-24T08:00:00+02:00",
                        "kind": "window",
                    },
                    {
                        "start": "2026-11-24T08:00:00+02:00",
                        "end": "2026-11-24T10:00:00+02:00",
                        "kind": "window",
                    },
                    {"start": "broken", "end": "2026-11-24T10:00:00+02:00"},
                ],
            }
        }
    }
    (iv,) = parse_windows(raw, "4.2")
    assert (iv.start.hour, iv.end.hour, iv.kind) == (6, 10, "window")
    assert parse_windows(raw, "1.1") == [] and parse_windows({}, "4.2") == []
    assert parse_intervals(raw, "4.2") == [], "windows are not outages"


def test_schedule_hash_ignores_template_windows():
    base = {"schedules": {"4.2": {"intervals": [{"start": "a", "end": "b"}], "windows": []}}}
    other = {"schedules": {"4.2": {"intervals": [{"start": "a", "end": "b"}], "windows": [{"start": "x"}]}}}
    assert compute_schedule_hash(base, "4.2") == compute_schedule_hash(other, "4.2")


# ------------------------------------------------------------ origin and notice
def _feed_with_origins(origins):
    """Outages 01-02, 05-06, ... with the given origins (one per interval)."""
    items = []
    for i, origin in enumerate(origins):
        start = 1 + 4 * i
        items.append(
            {
                "start": f"2026-11-24T{start:02d}:00:00+02:00",
                "end": f"2026-11-24T{start + 1:02d}:00:00+02:00",
                "kind": "possible",
                "origin": origin,
            }
        )
    return {"schedules": {"4.2": {"intervals": items}}}


def test_origin_is_read_but_not_compared():
    ivs = parse_intervals(_feed_with_origins(["preset", "fact"]), "4.2")
    assert [iv.origin for iv in ivs] == ["preset", "fact"]
    plain = parse_intervals(_feed_with_origins(["", ""]), "4.2")
    assert ivs == plain, "the origin does not change what an interval is"


def test_merging_keeps_or_mixes_origin(day):
    a = Interval(day, day + timedelta(hours=1), "off", "preset")
    b = Interval(day + timedelta(hours=1), day + timedelta(hours=2), "off", "preset")
    c = Interval(day + timedelta(hours=2), day + timedelta(hours=3), "off", "fact")
    assert merge_adjacent_intervals([a, b])[0].origin == "preset"
    assert merge_adjacent_intervals([a, b, c])[0].origin == "mixed"


def test_day_from_template(day):
    from power_monitor.models import day_from_template

    preset = parse_intervals(_feed_with_origins(["preset", "preset"]), "4.2")
    mixed = parse_intervals(_feed_with_origins(["preset", "fact"]), "4.2")
    assert day_from_template(preset, day) is True
    assert day_from_template(mixed, day) is False
    assert day_from_template([], day) is False, "no outages is not the same as no schedule"
    assert day_from_template(preset, day + timedelta(days=1)) is False


def test_notice_text():
    from power_monitor.models import notice_text

    assert notice_text({"notice": {"text": "  Технічні\n роботи  ", "fetchedAt": "x"}}) == "Технічні роботи"
    assert notice_text({"notice": "Plain text"}) == "Plain text"
    assert notice_text({"notice": None}) == notice_text({}) == notice_text({"notice": {"text": 5}}) == ""
