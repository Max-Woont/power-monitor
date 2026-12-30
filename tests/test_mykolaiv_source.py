# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Mykolaiv region straight from off.energy.mk.ua (power_monitor/mykolaiv.py).

The fixtures are real snapshots (5 and 18 Dec 2026). Each holds the site's answer under ``raw``
and, next to it, what outages-data made of it: that serves as a reference where it was right.
"""

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from power_monitor import mykolaiv
from power_monitor.models import parse_intervals, parse_windows
from power_monitor.mykolaiv import build_feed, kyiv_offset, kyiv_wall_to_instant, raw_from_cache

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def sure_off():
    return load("mykolaiv_sure_off.json")  # 5 Dec: has SURE_OFF slots


@pytest.fixture
def template():
    return load("mykolaiv_possible_outage.json")  # 18 Dec: has POSSIBLE_OUTAGE template slots


def spans(data, queue):
    return [
        (iv.start.strftime("%H:%M"), iv.end.strftime("%H:%M"), iv.kind) for iv in parse_intervals(data, queue)
    ]


def hhmm(ivs):
    return [(iv.start.strftime("%H:%M"), iv.end.strftime("%H:%M")) for iv in ivs]


# ------------------------------------------------------------------ building the schedule
def test_sure_off_is_an_outage(sure_off):
    feed = build_feed(sure_off["raw"])
    assert spans(feed, "2.1") == [
        ("13:00", "13:30", "possible"),
        ("13:30", "16:00", "off"),
        ("16:00", "16:30", "possible"),
    ]
    assert ("10:30", "12:30", "off") in spans(feed, "5.2")
    assert ("06:30", "09:00", "off") in spans(feed, "6.1"), "SURE_OFF then OFF is one outage"
    assert ("12:00", "12:30", "off") in spans(feed, "1.1")


def test_matches_outages_data_where_it_was_right(sure_off, template):
    """Queues without SURE_OFF (5 Dec) and all queues on 18 Dec match what outages-data published."""
    feed = build_feed(sure_off["raw"])
    for queue in ("1.2", "2.2", "3.2", "4.2", "5.1", "6.2"):
        assert parse_intervals(feed, queue) == parse_intervals(sure_off, queue), queue
    feed = build_feed(template["raw"])
    for queue in template["groups"]:
        assert parse_intervals(feed, queue) == parse_intervals(template, queue), queue


def test_template_hours_become_windows(template):
    feed = build_feed(template["raw"])
    assert hhmm(parse_windows(feed, "4.2")) == [
        ("02:00", "06:00"),
        ("08:00", "12:00"),
        ("14:00", "18:00"),
        ("20:00", "00:00"),
    ]
    assert hhmm(parse_windows(feed, "1.1")) == [
        ("00:00", "04:00"),
        ("06:00", "10:00"),
        ("12:00", "16:00"),
        ("18:00", "22:00"),
    ]
    assert all(
        parse_windows(build_feed(load("mykolaiv_sure_off.json")["raw"]), q) == [] for q in feed["groups"]
    )


def test_every_listed_queue_is_in_the_feed(template):
    raw = copy.deepcopy(template["raw"])
    qid = next(q["id"] for q in raw["preset"]["queues"] if q["name"] == "6.2")
    for day in raw["fact"]["active"]:
        day["series"] = [s for s in day["series"] if s["outage_queue_id"] != qid]
    feed = build_feed(raw)
    assert feed["groups"] == [f"{g}.{s}" for g in range(1, 7) for s in (1, 2)]
    assert feed["schedules"]["6.2"] == {"name": "6.2", "intervals": [], "windows": []}, "listed, no outages"


def test_feed_shape(template):
    feed = build_feed(template["raw"])
    assert feed["source"]["url"] == "https://off.energy.mk.ua/"
    assert feed["notice"] is None
    assert set(feed["schedules"]) == set(feed["groups"])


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
    entry = mykolaiv.schedules_from_raw(raw)["1.1"]
    assert [(i["start"][11:16], i["end"][11:16], i["kind"]) for i in entry["intervals"]] == [
        ("01:00", "02:00", "possible"),
        ("02:00", "03:00", "off"),
    ]
    assert [(i["start"][11:16], i["end"][11:16]) for i in entry["windows"]] == [
        ("01:00", "02:00"),
        ("03:00", "04:00"),
    ]


def test_unknown_types_and_ids_are_ignored(sure_off):
    raw = copy.deepcopy(sure_off["raw"])
    raw["fact"]["active"][0]["series"] += [
        {"time_series_id": 1, "outage_queue_id": 14, "type": "ON"},
        {"time_series_id": 999, "outage_queue_id": 14, "type": "OFF"},
        {"time_series_id": 1, "outage_queue_id": 999, "type": "OFF"},
        {"time_series_id": 1, "outage_queue_id": 14, "type": "SOMETHING_NEW"},
    ]
    assert spans(build_feed(raw), "1.1")[0] == ("11:30", "12:00", "possible")


def test_last_slot_ends_at_midnight(sure_off):
    last = parse_intervals(build_feed(sure_off["raw"]), "5.2")[-1]
    assert (last.start.strftime("%H:%M"), last.end - last.start) == ("23:30", timedelta(minutes=30))
    assert last.end.date() > last.start.date()


def test_updated_at_from_series():
    def item(updated):
        return {"time_series_id": 1, "outage_queue_id": 1, "type": "OFF", "updated_at": updated}

    raw = {
        "preset": {
            "queues": [{"id": 1, "name": "1.1"}],
            "slots": [{"id": 1, "start": "00:00:00", "end": "00:30:00"}],
        },
        "fact": {
            "active": [
                {
                    "from": "2026-12-29T22:00:00.000000Z",
                    "series": [
                        item("2026-12-30T07:10:00.000000Z"),
                        item("2026-12-29T07:10:00.000000Z"),
                        item(None),
                    ],
                }
            ]
        },
    }
    assert build_feed(raw)["updatedAt"] == "2026-12-30T09:10:00+02:00"


@pytest.mark.parametrize(
    "mangle",
    [
        lambda r: r.pop("preset"),
        lambda r: r["fact"]["active"][0].update({"from": "not a date"}),
        lambda r: r["preset"]["slots"][0].update({"start": "??"}),
    ],
)
def test_unexpected_answer_raises(sure_off, mangle):
    raw = copy.deepcopy(sure_off["raw"])
    mangle(raw)
    with pytest.raises((KeyError, TypeError, ValueError)):
        build_feed(raw)


# ------------------------------------------------------------------------- cache formats
def test_raw_from_cache(sure_off):
    assert raw_from_cache(sure_off["raw"]) is sure_off["raw"], "our own format"
    assert raw_from_cache(sure_off) is sure_off["raw"], "an outages-data document from 1.3"
    assert raw_from_cache({"schedules": {}}) is None
    assert raw_from_cache(None) is None and raw_from_cache([1]) is None


# ------------------------------------------------------------------------------ the site
class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def raise_for_status(self):
        if self.status >= 400:
            import requests

            raise requests.HTTPError(f"{self.status} error")

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, raw, status=200):
        self.answers = {
            mykolaiv.QUEUES_PATH: raw["preset"]["queues"],
            mykolaiv.SLOTS_PATH: raw["preset"]["slots"],
            mykolaiv.ACTIVE_PATH: raw["fact"]["active"],
        }
        self.status = status
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers, timeout))
        return FakeResponse(self.answers[url.removeprefix(mykolaiv.BASE_URL)], self.status)


def test_fetch_raw_asks_the_three_endpoints(template):
    session = FakeSession(template["raw"])
    raw = mykolaiv.fetch_raw(session)
    preset, active = template["raw"]["preset"], template["raw"]["fact"]["active"]
    assert raw == {
        "preset": {"queues": preset["queues"], "slots": preset["slots"]},
        "fact": {"active": active},
    }
    urls = [c[0] for c in session.calls]
    assert urls == [
        "https://off.energy.mk.ua/api/outage-queue/by-type/3",
        "https://off.energy.mk.ua/api/schedule/time-series",
        "https://off.energy.mk.ua/api/v2/schedule/active",
    ]
    assert all(c[1]["Accept"] == "application/json" and c[2] for c in session.calls)
    assert "@" not in session.calls[0][1]["User-Agent"], "no personal data in requests"


def test_fetch_raw_rejects_odd_answers(template):
    import requests

    with pytest.raises(requests.HTTPError):
        mykolaiv.fetch_raw(FakeSession(template["raw"], status=503))
    for path, bad in ((mykolaiv.QUEUES_PATH, []), (mykolaiv.SLOTS_PATH, {}), (mykolaiv.ACTIVE_PATH, None)):
        session = FakeSession(template["raw"])
        session.answers[path] = bad
        with pytest.raises(ValueError):
            mykolaiv.fetch_raw(session)


# ------------------------------------------------------------------------------ Kyiv time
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
    series = [{"time_series_id": 5, "outage_queue_id": 1, "type": "SURE_OFF"}]
    raw = {
        "preset": {
            "queues": [{"id": 1, "name": "1.1"}],
            "slots": [{"id": 5, "start": "02:00:00", "end": "02:30:00"}],
        },
        "fact": {"active": [{"from": "2026-06-30T21:00:00.000000Z", "series": series}]},
    }
    (iv,) = mykolaiv.schedules_from_raw(raw)["1.1"]["intervals"]
    assert (iv["start"], iv["end"], iv["kind"]) == (
        "2026-07-01T02:00:00+03:00",
        "2026-07-01T02:30:00+03:00",
        "off",
    )
