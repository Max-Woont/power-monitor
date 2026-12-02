# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Feed download and the local cache, with the network mocked out."""

import json
from unittest import mock

import pytest
import requests

from power_monitor import config, providers
from power_monitor.providers import FetchWorker, load_cached_data, save_cached_data

FEED = {"schedules": {"4.2": {"intervals": []}}, "groups": ["4.1", "4.2"]}


def run_worker(region="mykolaiv"):
    worker = FetchWorker(region)
    results = {"finished": [], "failed": []}
    worker.finished.connect(results["finished"].append)
    worker.failed.connect(results["failed"].append)
    worker.run()  # synchronous: no thread needed for the test
    return results


def response(payload=None, status=200, bad_json=False):
    resp = mock.Mock()
    resp.raise_for_status.side_effect = None if status < 400 else requests.HTTPError(f"{status} error")
    resp.json.side_effect = ValueError("bad json") if bad_json else None
    resp.json.return_value = payload
    return resp


@pytest.fixture
def get():
    with mock.patch.object(providers.requests, "get") as m:
        yield m


def test_success_emits_and_caches(get):
    get.return_value = response(FEED)
    results = run_worker("ztoe")
    assert results == {"finished": [FEED], "failed": []}
    assert get.call_args.args[0] == providers.FEED_URL_TEMPLATE.format(region="ztoe")
    assert load_cached_data("ztoe") == FEED


@pytest.mark.parametrize(
    "resp_or_exc",
    [
        requests.ConnectionError("offline"),
        response(status=503),
        response(bad_json=True),
        response(["not", "a", "dict"]),
    ],
)
def test_errors_emit_failed_and_keep_cache(get, resp_or_exc):
    save_cached_data("mykolaiv", FEED)
    if isinstance(resp_or_exc, Exception):
        get.side_effect = resp_or_exc
    else:
        get.return_value = resp_or_exc
    results = run_worker()
    assert results["finished"] == []
    assert len(results["failed"]) == 1 and results["failed"][0]
    assert load_cached_data("mykolaiv") == FEED


def test_cache_write_failure_is_not_a_fetch_error(get, caplog):
    get.return_value = response(FEED)
    with mock.patch.object(type(config.STATE_CACHE_PATH), "write_text", side_effect=OSError("disk full")):
        results = run_worker()
    assert results == {"finished": [FEED], "failed": []}
    assert "disk full" in caplog.text


def test_cache_is_per_region():
    save_cached_data("mykolaiv", FEED)
    assert load_cached_data("mykolaiv") == FEED
    assert load_cached_data("ztoe") is None


def test_cache_missing_or_corrupt():
    assert load_cached_data("mykolaiv") is None
    config.STATE_CACHE_PATH.write_text("{ not json", encoding="utf-8")
    assert load_cached_data("mykolaiv") is None
    config.STATE_CACHE_PATH.write_text(json.dumps({"region": "mykolaiv", "data": [1]}), encoding="utf-8")
    assert load_cached_data("mykolaiv") is None


def test_attribution_mentions_source_and_license():
    html = providers.data_attribution_html()
    assert providers.DATA_SOURCE_URL in html
    assert "CC BY 4.0" in html
