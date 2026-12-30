# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Shared fixtures: an off-screen QApplication and a throw-away config directory per test."""

import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from power_monitor import autostart, i18n, mykolaiv  # noqa: E402
from power_monitor import config as config_module  # noqa: E402
from power_monitor.models import Interval  # noqa: E402

TZ = timezone(timedelta(hours=2))


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Never touch the real ~/.power_monitor; always start in English."""
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config_module, "STATE_CACHE_PATH", tmp_path / "state.json")
    i18n.set_language("en")
    yield tmp_path
    i18n.set_language("en")


class MemoryAutostart:
    """Stands in for the registry / ~/.config/autostart so tests never change the real system."""

    def __init__(self):
        self.command = None
        self.fail = False

    def read(self):
        return self.command

    def write(self, command):
        if self.fail:
            raise PermissionError("denied")
        self.command = command

    def delete(self):
        if self.fail:
            raise PermissionError("denied")
        self.command = None


@pytest.fixture(autouse=True)
def fake_autostart(monkeypatch):
    store = MemoryAutostart()
    backend = (store.read, store.write, store.delete)
    monkeypatch.setattr(autostart, "_BACKENDS", {"windows": backend, "linux": backend, "test": backend})
    monkeypatch.setattr(autostart, "_platform", lambda: "test")
    return store


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests never reach off.energy.mk.ua; a test that needs answers passes its own session."""

    class Offline:
        def get(self, *_args, **_kwargs):
            raise ConnectionError("network is disabled in tests")

    monkeypatch.setattr(mykolaiv, "requests", Offline())


@pytest.fixture(scope="session")
def qapp():
    qtwidgets = pytest.importorskip("PySide6.QtWidgets")
    app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
    yield app


@pytest.fixture
def day():
    """Midnight of a fixed day in UTC+2."""
    return datetime(2026, 11, 24, tzinfo=TZ)


def make_intervals(day, spans):
    """``[(start_h, end_h, kind), ...]`` in hours from ``day`` to Interval objects."""
    return [Interval(day + timedelta(hours=a), day + timedelta(hours=b), kind) for a, b, kind in spans]


@pytest.fixture
def schedule(day):
    return make_intervals(day, [(8, 10, "off"), (13, 15, "possible"), (18, 20.5, "off"), (32, 35, "off")])
