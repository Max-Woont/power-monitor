# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Start at sign-in: the command line, sync logic and both system backends (with fakes)."""

import sys
import types

import pytest

from power_monitor import autostart


def test_sync_adds_updates_and_removes(fake_autostart):
    assert autostart.is_supported()
    assert not autostart.is_enabled()
    assert autostart.sync(True)
    assert fake_autostart.command == autostart.launch_command()
    assert autostart.is_enabled()

    fake_autostart.command = '"C:\\old place\\PowerMonitor.exe"'  # the exe was moved
    assert autostart.sync(True)
    assert fake_autostart.command == autostart.launch_command()

    assert autostart.sync(False)
    assert fake_autostart.command is None
    assert autostart.sync(False), "removing twice is fine"


def test_sync_reports_failure(fake_autostart):
    fake_autostart.fail = True
    assert autostart.sync(True) is False


def test_unsupported_platform(monkeypatch):
    monkeypatch.setattr(autostart, "_platform", lambda: "")
    assert not autostart.is_supported()
    assert autostart.registered_command() is None
    assert autostart.sync(False) is True
    assert autostart.sync(True) is False


@pytest.mark.parametrize(("platform", "name"), [("win32", "windows"), ("linux", "linux"), ("darwin", "")])
def test_platform_detection(monkeypatch, platform, name):
    monkeypatch.undo()  # drop the conftest fake for this check
    monkeypatch.setattr(sys, "platform", platform)
    assert autostart._platform() == name


def test_launch_command_for_exe(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\Power Monitor\PowerMonitor.exe")
    assert autostart.launch_command() == r'"C:\Apps\Power Monitor\PowerMonitor.exe"'


def test_launch_command_from_source(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    cmd = autostart.launch_command()
    assert cmd.startswith('"') and cmd.endswith(f'"{autostart.MAIN_SCRIPT}"')
    assert autostart.MAIN_SCRIPT.name == "main.py" and autostart.MAIN_SCRIPT.exists()


def test_launch_command_prefers_pythonw_on_windows(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "frozen", raising=False)
    (tmp_path / "python.exe").write_text("")
    (tmp_path / "pythonw.exe").write_text("")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(autostart, "_platform", lambda: "windows")
    assert autostart.launch_command().startswith(f'"{tmp_path / "pythonw.exe"}"')


def test_linux_desktop_file(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert autostart._linux_read() is None
    autostart._linux_write('"/usr/bin/python3" "/opt/pm/main.py"')
    path = tmp_path / "autostart" / "power-monitor.desktop"
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in text and "Type=Application" in text
    assert autostart._linux_read() == '"/usr/bin/python3" "/opt/pm/main.py"'
    autostart._linux_delete()
    autostart._linux_delete()
    assert not path.exists()


class FakeWinreg(types.ModuleType):
    """Just enough of winreg for the Run key."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        super().__init__("winreg")
        self.values = {}
        self.key_exists = False

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def OpenKey(self, root, path, reserved=0, access=0):  # noqa: N802
        assert (root, path) == ("HKCU", autostart.RUN_KEY)
        if not self.key_exists:
            raise FileNotFoundError(path)
        return self._Key()

    def CreateKey(self, root, path):  # noqa: N802
        assert (root, path) == ("HKCU", autostart.RUN_KEY)
        self.key_exists = True
        return self._Key()

    def QueryValueEx(self, key, name):  # noqa: N802
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):  # noqa: N802
        self.values[name] = value

    def DeleteValue(self, key, name):  # noqa: N802
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def test_windows_registry(monkeypatch):
    reg = FakeWinreg()
    monkeypatch.setitem(sys.modules, "winreg", reg)
    assert autostart._win_read() is None  # no Run key yet
    autostart._win_write('"C:\\PowerMonitor.exe"')
    assert reg.values == {"PowerMonitor": '"C:\\PowerMonitor.exe"'}
    assert autostart._win_read() == '"C:\\PowerMonitor.exe"'
    autostart._win_delete()
    autostart._win_delete()
    assert reg.values == {}
    assert autostart._win_read() is None
