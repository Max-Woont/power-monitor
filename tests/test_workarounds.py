# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Workarounds for outages-data dropping Mykolaiv SURE_OFF and POSSIBLE_OUTAGE slots (workarounds.py)."""

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from power_monitor import providers, workarounds
from power_monitor.models import parse_intervals
from power_monitor.workarounds import fix_mykolaiv_feed, kyiv_offset, kyiv_wall_to_instant

FIXTURE = Path(__file__).parent / "fixtures" / "mykolaiv_sure_off.json"


@pytest.fixture
def feed():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def spans(data, queue):
    return [
        (iv.start.strftime("%H:%M"), iv.end.strftime("%H:%M"), iv.kind) for iv in parse_intervals(data, queue)
    ]


def test_upstream_feed_really_misses_sure_off(feed):
    """The fixture is a real snapshot: queue 2.1 shows only the yellow edges of its outage."""
    assert spans(feed, "2.1") == [("13:00", "13:30", "possible"), ("16:00", "16:30", "possible")]


def test_sure_off_becomes_an_outage(feed):
    fixed = fix_mykolaiv_feed(feed)
    assert spans(fixed, "2.1") == [
        ("13:00", "13:30", "possible"),
        ("13:30", "16:00", "off"),
        ("16:00", "16:30", "possible"),
    ]
    assert ("10:30", "12:30", "off") in spans(fixed, "5.2")
    # SURE_OFF 06:30-08:00 followed by OFF 08:00-09:00 is one outage.
    assert ("06:30", "09:00", "off") in spans(fixed, "6.1")
    assert ("12:00", "12:30", "off") in spans(fixed, "1.1")


def test_queues_without_sure_off_match_upstream(feed):
    fixed = fix_mykolaiv_feed(feed)
    for queue in ("1.2", "2.2", "3.2", "4.2", "5.1", "6.2"):
        assert parse_intervals(fixed, queue) == parse_intervals(feed, queue), queue


def test_input_is_not_modified(feed):
    before = copy.deepcopy(feed)
    fix_mykolaiv_feed(feed)
    assert feed == before


def test_fixed_upstream_feed_is_left_alone(feed):
    """Once outages-data maps SURE_OFF, the raw data has nothing to recover and the feed is used as is."""
    for day in feed["raw"]["fact"]["active"]:
        for item in day["series"]:
            if item["type"] == "SURE_OFF":
                item["type"] = "OFF"
    assert fix_mykolaiv_feed(feed) is feed


@pytest.mark.parametrize(
    "mangle",
    [
        lambda d: d.pop("raw"),
        lambda d: d["raw"].pop("preset"),
        lambda d: d["raw"]["fact"]["active"][0].update({"from": "not a date"}),
        lambda d: d["raw"]["preset"]["slots"][0].update({"start": "??"}),
        lambda d: d.update({"raw": [1, 2, 3]}),
    ],
)
def test_unexpected_raw_keeps_upstream_data(feed, mangle):
    mangle(feed)
    assert fix_mykolaiv_feed(feed) is feed


def test_unknown_types_and_ids_are_ignored(feed):
    feed["raw"]["fact"]["active"][0]["series"] += [
        {"time_series_id": 1, "outage_queue_id": 14, "type": "ON"},
        {"time_series_id": 999, "outage_queue_id": 14, "type": "OFF"},
        {"time_series_id": 1, "outage_queue_id": 999, "type": "OFF"},
    ]
    fixed = fix_mykolaiv_feed(feed)
    assert spans(fixed, "1.1")[0] == ("11:30", "12:00", "possible")


def test_last_slot_ends_at_midnight(feed):
    fixed = fix_mykolaiv_feed(feed)
    last = parse_intervals(fixed, "5.2")[-1]
    assert (last.start.strftime("%H:%M"), last.end - last.start) == ("23:30", timedelta(minutes=30))
    assert last.end.date() > last.start.date()


def test_applied_only_for_mykolaiv(feed):
    assert providers.normalize_feed("mykolaiv", feed) is not feed
    assert providers.normalize_feed("ztoe", feed) is feed


def test_cache_keeps_original_but_app_gets_fixed(feed):
    providers.save_cached_data("mykolaiv", feed)
    raw_cache = json.loads(providers.config.STATE_CACHE_PATH.read_text(encoding="utf-8"))
    assert raw_cache["regions"]["mykolaiv"] == feed, "the cache stores the feed as downloaded"
    assert spans(providers.load_cached_data("mykolaiv"), "2.1")[1] == ("13:30", "16:00", "off")


def test_fetch_worker_emits_fixed_feed(feed, monkeypatch):
    from unittest import mock

    resp = mock.Mock()
    resp.json.return_value = feed
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: resp)
    got = []
    worker = providers.FetchWorker("mykolaiv")
    worker.finished.connect(got.append)
    worker.run()
    assert spans(got[0], "2.1")[1] == ("13:30", "16:00", "off")


# ------------------------------------------------------------------ Kyiv time
def test_kyiv_offset_matches_tz_database():
    zoneinfo = pytest.importorskip("zoneinfo")
    try:
        kyiv = zoneinfo.ZoneInfo("Europe/Kyiv")
    except zoneinfo.ZoneInfoNotFoundError:
        pytest.skip("no tz database on this system")
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    while t.year < 2028:
        assert kyiv_offset(t) == t.astimezone(kyiv).utcoffset(), t
        t += timedelta(hours=1)


@pytest.mark.parametrize(
    ("day", "minutes", "iso"),
    [
        ((2026, 12, 5), 13 * 60 + 30, "2026-12-05T13:30:00+02:00"),
        ((2026, 7, 1), 0, "2026-07-01T00:00:00+03:00"),
        ((2026, 7, 1), 24 * 60, "2026-07-02T00:00:00+03:00"),
        ((2026, 3, 29), 2 * 60, "2026-03-29T02:00:00+02:00"),  # summer time starts at 03:00 local
        ((2026, 3, 29), 5 * 60, "2026-03-29T05:00:00+03:00"),
        ((2026, 10, 25), 5 * 60, "2026-10-25T05:00:00+02:00"),  # back to winter time at 04:00 local
    ],
)
def test_kyiv_wall_clock(day, minutes, iso):
    assert kyiv_wall_to_instant(datetime(*day), minutes).isoformat() == iso


def test_summer_day_from_raw():
    raw = {
        "preset": {
            "queues": [{"id": 1, "name": "1.1"}],
            "slots": [{"id": 5, "start": "02:00:00", "end": "02:30:00"}],
        },
        "fact": {"active": [{"from": "2026-06-30T21:00:00.000000Z", "series": [
            {"time_series_id": 5, "outage_queue_id": 1, "type": "SURE_OFF"}]}]},
    }  # fmt: skip
    (iv,) = workarounds.mykolaiv_schedules_from_raw(raw)["1.1"]["intervals"]
    assert (iv["start"], iv["end"], iv["kind"]) == (
        "2026-07-01T02:00:00+03:00",
        "2026-07-01T02:30:00+03:00",
        "off",
    )


# ------------------------------------------------- POSSIBLE_OUTAGE: outage template windows
TEMPLATE = Path(__file__).parent / "fixtures" / "mykolaiv_possible_outage.json"


@pytest.fixture
def template_feed():
    return json.loads(TEMPLATE.read_text(encoding="utf-8"))


def hhmm(ivs):
    return [(iv.start.strftime("%H:%M"), iv.end.strftime("%H:%M")) for iv in ivs]


def test_template_hours_become_windows(template_feed):
    from power_monitor.models import parse_windows

    assert parse_windows(template_feed, "4.2") == [], "upstream drops them"
    fixed = fix_mykolaiv_feed(template_feed)
    assert hhmm(parse_windows(fixed, "4.2")) == [
        ("02:00", "06:00"),
        ("08:00", "12:00"),
        ("14:00", "18:00"),
        ("20:00", "00:00"),
    ]
    assert hhmm(parse_windows(fixed, "1.1")) == [
        ("00:00", "04:00"),
        ("06:00", "10:00"),
        ("12:00", "16:00"),
        ("18:00", "22:00"),
    ]
    assert all(iv.kind == "window" for iv in parse_windows(fixed, "1.1"))


def test_template_does_not_turn_into_outages(template_feed):
    """A slot with both the template and an outage stays an outage; template-only slots stay power."""
    fixed = fix_mykolaiv_feed(template_feed)
    for queue in template_feed["groups"]:
        assert parse_intervals(fixed, queue) == parse_intervals(template_feed, queue), queue


def test_strongest_type_wins_per_slot():
    raw = {
        "preset": {
            "queues": [{"id": 1, "name": "1.1"}],
            "slots": [{"id": i, "start": f"{i:02d}:00:00", "end": f"{i + 1:02d}:00:00"} for i in range(1, 5)],
        },
        "fact": {"active": [{"from": "2026-12-17T22:00:00.000000Z", "series": [
            {"time_series_id": 1, "outage_queue_id": 1, "type": "POSSIBLE_OUTAGE"},
            {"time_series_id": 1, "outage_queue_id": 1, "type": "PROBABLY_OFF"},
            {"time_series_id": 2, "outage_queue_id": 1, "type": "PROBABLY_OFF"},
            {"time_series_id": 2, "outage_queue_id": 1, "type": "SURE_OFF"},
            {"time_series_id": 3, "outage_queue_id": 1, "type": "POSSIBLE_OUTAGE"},
            {"time_series_id": 4, "outage_queue_id": 1, "type": "ON"},
        ]}]},
    }  # fmt: skip
    entry = workarounds.mykolaiv_schedules_from_raw(raw)["1.1"]
    assert [(i["start"][11:16], i["end"][11:16], i["kind"]) for i in entry["intervals"]] == [
        ("01:00", "02:00", "possible"),
        ("02:00", "03:00", "off"),
    ]
    assert [(i["start"][11:16], i["end"][11:16]) for i in entry["windows"]] == [
        ("01:00", "02:00"),
        ("03:00", "04:00"),
    ]


def test_windows_appear_only_with_the_template(feed):
    from power_monitor.models import parse_windows

    fixed = fix_mykolaiv_feed(feed)  # 5 Dec: SURE_OFF but no template yet
    assert all(parse_windows(fixed, q) == [] for q in feed["groups"])


def test_old_name_still_works(feed):
    assert workarounds.fix_mykolaiv_sure_off is fix_mykolaiv_feed
