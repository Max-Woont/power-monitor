# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Start the app when the user signs in.

Windows: a value in ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`` (per user, no admin
rights). Linux: an XDG ``~/.config/autostart/power-monitor.desktop`` file. Other systems are not
supported. The setting in ``config.json`` is what the user wants; :func:`sync` makes the system
match it, and also repairs the entry when the exe was moved.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

APP_NAME = "PowerMonitor"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DESKTOP_FILE = "power-monitor.desktop"
MAIN_SCRIPT = Path(__file__).resolve().parents[1] / "main.py"


def _platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return ""


def is_supported() -> bool:
    return _platform() != ""


def launch_command() -> str:
    """The command line that starts this copy of the app: the exe, or Python with main.py."""
    if getattr(sys, "frozen", False):  # PyInstaller build
        return f'"{sys.executable}"'
    python = Path(sys.executable)
    if _platform() == "windows":
        windowless = python.with_name("pythonw.exe")  # no console window at sign-in
        if windowless.exists():
            python = windowless
    return f'"{python}" "{MAIN_SCRIPT}"'


# ------------------------------------------------------------------ Windows
def _win_read() -> Optional[str]:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return str(value)
    except FileNotFoundError:
        return None


def _win_write(command: str) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)


def _win_delete() -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, APP_NAME)
    except FileNotFoundError:
        pass


# -------------------------------------------------------------------- Linux
def desktop_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / DESKTOP_FILE


def _linux_read() -> Optional[str]:
    path = desktop_path()
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("Exec="):
            return line[len("Exec=") :]
    return None


def _linux_write(command: str) -> None:
    path = desktop_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Power Monitor\n"
        f"Exec={command}\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )


def _linux_delete() -> None:
    desktop_path().unlink(missing_ok=True)


_BACKENDS = {
    "windows": (_win_read, _win_write, _win_delete),
    "linux": (_linux_read, _linux_write, _linux_delete),
}


# ---------------------------------------------------------------------- API
def registered_command() -> Optional[str]:
    """The command currently registered for sign-in, or None."""
    if not is_supported():
        return None
    return _BACKENDS[_platform()][0]()


def is_enabled() -> bool:
    return registered_command() is not None


def sync(enabled: bool) -> bool:
    """Adds, updates or removes the sign-in entry. Returns False if the system refused."""
    if not is_supported():
        return not enabled
    read, write, delete = _BACKENDS[_platform()]
    try:
        current = read()
        if enabled and current != launch_command():
            write(launch_command())
            log.info("Autostart enabled: %s", launch_command())
        elif not enabled and current is not None:
            delete()
            log.info("Autostart disabled")
        return True
    except OSError as exc:
        log.warning("Could not change autostart: %s", exc)
        return False
