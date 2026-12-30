# ⚡ Power Monitor

**English** | [Українська](README.uk.md) | [Русский](README.ru.md)

[![CI](https://github.com/Max-Woont/power-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/Max-Woont/power-monitor/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![PySide6](https://img.shields.io/badge/GUI-PySide6-41cd52)
[![License: GPL v3](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

A Windows desktop app that tracks the hourly power outage schedules in Ukraine:
a countdown overlay on top of all windows, a schedule window in the tray and reminders before the power goes
off or comes back. The interface is available in **Ukrainian, Russian and English**.

**[⬇ Download the latest release](https://github.com/Max-Woont/power-monitor/releases/latest)**
(`PowerMonitor-windows.zip`, unzip and run `PowerMonitor.exe`, no installation needed).

## Overlay: five modes

![Overlay modes](docs/images/en/overlay-modes.png)

A floating countdown to the next change: how long until the power goes off or comes back. Switch modes in the
settings, from the right-click menu or by **double-clicking** the overlay.

The timeline shows the next hours: green means power, red an outage, yellow a possible outage.
Pale yellow hatching (Mykolaiv region) marks hours when an outage is possible by the supplier's template.

## Themes and colours

![Overlay themes](docs/images/en/overlay-themes.png)

Dark, light, status colour (the background follows the current state) or your own colours. Scale 50-250 %,
window and background opacity, width, corner radius, border, font, and which elements to show.
Every change is previewed live before you press OK.

![Overlay settings](docs/images/en/settings-overlay.png)

Behaviour: always on top, click-through (the mouse passes through), lock position, anchor to a screen corner,
auto-hide while the next outage is far away.

| Mouse | Action |
|---|---|
| Drag | move (snaps to the screen edges) |
| Double-click | next mode |
| Right-click | quick menu: mode, theme, scale, elements |
| Ctrl + wheel | scale ±10 % |

## Several queues

![Overlays of two queues](docs/images/en/queues-overlays.png)

Track up to 6 queues at once, for example home and a relative's place, or 4.1 and 4.2, also in different
regions. Each queue has its own overlay (mode, look, position), its own notifications and reminders, and its
own page in the schedule window. Give a queue a name such as "Home" and it is used everywhere instead of
"Group 4.2". The tray icon shows the worst status of all queues or follows the queue you choose
(Settings → **Tray and notifications**, or the tray menu → **Tray icon**); its tooltip lists every queue.

Settings → **Groups**: add, remove and rename queues, choose region and group, notifications and reminders.
The overlay tabs ask which queue's overlay to edit. A new queue starts with the look of the selected one,
and its overlay is placed under the existing ones.

![Groups settings](docs/images/en/settings-queues.png)

## Schedule window

![Schedule window](docs/images/en/schedule-window.png)

Left-click the tray icon (or tray menu → **Show schedule**): a page per queue, today and tomorrow, a 24 h bar with the current
time, the list of outages with durations and the day's total. It has its own look settings, built the same
way as the overlay's: theme, colours, scale, width, corners, font and elements.

The window also shows the supplier's banner when there is one (e.g. DTEK's "technical works" notice) and
marks days that only have DTEK's weekly template instead of a published schedule.

![Schedule window settings](docs/images/en/settings-schedule-window.png)

## Notifications

![Notifications](docs/images/en/notifications.png)

- N minutes before an outage starts and before the power comes back, and when the schedule changes.
- Mykolaiv region: N minutes before hours when an outage is possible by the template (not sent when the
  schedule already has an outage then).
- Quiet hours.
- System notifications, the app's own pop-ups (they work even when Windows hides notifications) or both.
  Tray menu → **Test notification** checks delivery.

If system notifications do not appear, check Windows Settings → System → Notifications and the
Do Not Disturb / Focus rules, or switch to the built-in pop-ups.

## More

- **Region:** Mykolaiv region (off.energy.mk.ua). The other regions are temporarily unavailable, see
  [Data source](#data-source).
- **Language:** Settings → **General** → Language (system language by default).
- **Autostart:** Settings → **General** → "Start when I sign in to the computer" (off by default;
  per user, no admin rights needed).
- **Power station hint:** a warning when the next window with power is shorter than you need to charge.
- **Works offline:** the last downloaded schedule is cached and the countdown continues without network.
- Settings live in `~/.power_monitor/config.json`, the log in `~/.power_monitor/power_monitor.log`.

## Run from source

Python 3.10+:

```bash
pip install -r requirements.txt
```

```bash
python main.py
```

Build the exe with `pyinstaller --noconfirm PowerMonitor.spec` (result: `dist/PowerMonitor.exe`).
Publishing a release on GitHub (**Releases → Draft a new release**, tag like `v1.2.0`) builds the exe
automatically and attaches the zip.

## Development

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest --cov=power_monitor
```

```bash
ruff check . && ruff format --check .
```

The tests run without a display (`QT_QPA_PLATFORM=offscreen`) and cover the schedule logic, data download
and cache, settings, translations, the overlay, the schedule window, the settings dialog and the app's
reminders. CI runs them on Ubuntu and Windows.

The images in this README are generated by `python scripts/make_screenshots.py` with fixed example data.
Strings for all languages are in `power_monitor/translations/`; a test checks that every language has
the same keys and placeholders.

## Data source

The Mykolaiv region's schedule comes straight from the Mykolaivoblenergo site
([off.energy.mk.ua](https://off.energy.mk.ua/)), its public schedule API, credited in the app as well
([`mykolaiv.py`](power_monitor/mykolaiv.py)). "Sure off" slots count as outages; "outage possible" hours from
the outage templates are drawn as hatching on the timelines (Settings → **General**, can be turned off).

The other regions (Kyiv city, Kyiv, Dnipropetrovsk, Odesa and Zhytomyr) are **temporarily unavailable**:
their schedules came from [outages-data](https://github.com/mrkaktuz/outages-data), which stopped working.
They stay in the region list, greyed out, and a queue kept from an older version shows "Region temporarily
unavailable".

This is not an official product of any power distribution company; always check the original source.

## AI assistance

Parts of this project (code, tests and documentation) were developed with the help of
[Claude Code](https://claude.com/claude-code), an AI coding assistant by Anthropic.
AI-assisted commits are marked with a `Co-Authored-By` trailer in the git history.
The maintainer reviews these changes and is responsible for the project.

## License

[GNU General Public License v3.0 or later](LICENSE), Copyright (C) 2026 Max-Woont.
You may use, study, modify and share the app, including commercially; distributed modified versions must
also be GPL with source code. Third-party libraries and data keep their own licenses, see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
