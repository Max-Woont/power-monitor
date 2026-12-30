# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Downloads and the local cache, with the network mocked out."""

import json
import threading
from pathlib import Path
from unittest import mock

import pytest
import requests

from power_monitor import config, mykolaiv, providers
from power_monitor.models import parse_intervals
from power_monitor.providers import FetchWorker, is_available, load_cached_data, save_cached_data

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "mykolaiv_sure_off.json").read_text("utf-8"))
RAW = FIXTURE["raw"]


def run_worker(region="mykolaiv"):
    worker = FetchWorker(region)
    results = {"finished": [], "failed": []}
    worker.finished.connect(results["finished"].append)
    worker.failed.connect(results["failed"].append)
    worker.run()  # synchronous: no thread needed for the test
    return results


@pytest.fixture
def site():
    """off.energy.mk.ua answering with the 5 Dec snapshot."""
    with mock.patch.object(mykolaiv, "fetch_raw", return_value=RAW) as m:
        yield m


def test_only_mykolaiv_is_available():
    assert config.AVAILABLE_REGIONS == ("mykolaiv",)
    assert is_available("mykolaiv")
    for region in ("dtek-kem", "dtek-krem", "dtek-dnem", "dtek-oem", "ztoe"):
        assert not is_available(region), region


def test_success_emits_schedule_and_caches_source_data(site):
    results = run_worker()
    assert results["failed"] == []
    (feed,) = results["finished"]
    assert feed == mykolaiv.build_feed(RAW)
    cached = json.loads(config.STATE_CACHE_PATH.read_text(encoding="utf-8"))
    assert cached["regions"]["mykolaiv"] == RAW, "the cache keeps what the site sent"
    assert load_cached_data("mykolaiv") == feed


@pytest.mark.parametrize(
    "error",
    [requests.ConnectionError("offline"), requests.HTTPError("503"), ValueError("no queues")],
)
def test_errors_emit_failed_and_keep_cache(error):
    save_cached_data("mykolaiv", RAW)
    with mock.patch.object(mykolaiv, "fetch_raw", side_effect=error):
        results = run_worker()
    assert results["finished"] == []
    assert len(results["failed"]) == 1 and results["failed"][0]
    assert load_cached_data("mykolaiv") == mykolaiv.build_feed(RAW)


def test_unreadable_answer_is_a_failure(site):
    site.return_value = {
        "preset": {"queues": [], "slots": []},
        "fact": {"active": [{"from": "nope", "series": []}]},
    }
    results = run_worker()
    assert results["finished"] == [] and results["failed"]


@pytest.mark.parametrize("region", ["dtek-kem", "ztoe"])
def test_unavailable_region_is_not_downloaded(region):
    with (
        mock.patch.object(providers.mykolaiv, "fetch_raw") as fetch,
        mock.patch.object(requests, "get") as get,
    ):
        results = run_worker(region)
    assert results["finished"] == [] and results["failed"] == [region]
    fetch.assert_not_called()
    get.assert_not_called()


def test_cache_write_failure_is_not_a_fetch_error(site, caplog):
    with mock.patch.object(type(config.STATE_CACHE_PATH), "write_text", side_effect=OSError("disk full")):
        results = run_worker()
    assert results["failed"] == [] and len(results["finished"]) == 1
    assert "disk full" in caplog.text


def test_reads_a_1_3_cache_of_outages_data():
    """After the update the last outages-data document still shows a schedule until the first download."""
    config.STATE_CACHE_PATH.write_text(json.dumps({"regions": {"mykolaiv": FIXTURE}}), encoding="utf-8")
    feed = load_cached_data("mykolaiv")
    assert ("13:30", "16:00", "off") in [
        (iv.start.strftime("%H:%M"), iv.end.strftime("%H:%M"), iv.kind) for iv in parse_intervals(feed, "2.1")
    ], "rebuilt from the site's answer inside the old document, SURE_OFF included"


def test_reads_the_1_2_cache_format():
    config.STATE_CACHE_PATH.write_text(json.dumps({"region": "mykolaiv", "data": FIXTURE}), encoding="utf-8")
    assert load_cached_data("mykolaiv") == mykolaiv.build_feed(RAW)


def test_cache_of_unavailable_regions_is_ignored():
    save_cached_data("ztoe", {"schedules": {"1.1": {"intervals": []}}})
    assert load_cached_data("ztoe") is None


def test_cache_missing_or_corrupt():
    assert load_cached_data("mykolaiv") is None
    config.STATE_CACHE_PATH.write_text("{ not json", encoding="utf-8")
    assert load_cached_data("mykolaiv") is None
    config.STATE_CACHE_PATH.write_text(json.dumps({"regions": {"mykolaiv": [1]}}), encoding="utf-8")
    assert load_cached_data("mykolaiv") is None
    broken = {
        "preset": {"queues": [], "slots": [{"id": 1, "start": "??", "end": "x"}]},
        "fact": {"active": [{"from": "x"}]},
    }
    config.STATE_CACHE_PATH.write_text(json.dumps({"regions": {"mykolaiv": broken}}), encoding="utf-8")
    assert load_cached_data("mykolaiv") is None


def test_cache_keeps_every_region():
    save_cached_data("mykolaiv", RAW)
    save_cached_data("other", {"x": 1})
    save_cached_data("mykolaiv", RAW)  # updating one keeps the other
    cached = json.loads(config.STATE_CACHE_PATH.read_text(encoding="utf-8"))["regions"]
    assert set(cached) == {"mykolaiv", "other"}


def test_parallel_cache_writes_keep_all_regions():
    regions = [f"r{i}" for i in range(8)]
    threads = [threading.Thread(target=save_cached_data, args=(r, {"r": r})) for r in regions]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    cached = json.loads(config.STATE_CACHE_PATH.read_text(encoding="utf-8"))["regions"]
    assert all(cached[r] == {"r": r} for r in regions)


def test_attribution_names_the_site():
    html = providers.data_attribution_html()
    assert "https://off.energy.mk.ua/" in html
    assert "outages-data" not in html
