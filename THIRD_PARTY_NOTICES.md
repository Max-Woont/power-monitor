# Third-party notices

Power Monitor is licensed under the GNU General Public License v3.0 or later (see [LICENSE](LICENSE)).
It uses the third-party components and data listed below. Their licenses apply to those components only.
Copies of the license texts that are not linked to an upstream page are in the [`licenses/`](licenses) folder.

## Data

### Mykolaivoblenergo schedules

- Source: the public schedule API of the Mykolaivoblenergo site, https://off.energy.mk.ua/
- Used: the app downloads the published outage schedule at runtime, caches it locally and displays it.
  It counts the site's `SURE_OFF` slots as outages and shows its `POSSIBLE_OUTAGE` (outage template) slots
  as hours when an outage is possible (`power_monitor/mykolaiv.py`). The data is not modified at the source.
- Power Monitor is not affiliated with Mykolaivoblenergo.

### outages-data (test data only)

- Versions up to 1.3.3 downloaded schedules from outages-data, https://github.com/mrkaktuz/outages-data,
  licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The app no longer uses it.
- Two trimmed snapshots of its Mykolaiv document (5 and 18 Dec 2026) remain as test data in
  `tests/fixtures/mykolaiv_sure_off.json` and `tests/fixtures/mykolaiv_possible_outage.json`, with this
  attribution in their `_note` field. The outages-data collector code is not used or copied.

## Libraries bundled into `PowerMonitor.exe`

| Component | License | Source |
|---|---|---|
| PySide6, Shiboken6 (Qt for Python) | LGPL-3.0 ([text](licenses/LGPL-3.0.txt), which builds on GPL-3.0 in [LICENSE](LICENSE)) | https://code.qt.io/cgit/pyside/pyside-setup.git |
| Qt 6 libraries | LGPL-3.0 | https://download.qt.io/official_releases/qt/ |
| requests | Apache-2.0 ([text](licenses/Apache-2.0.txt)) | https://github.com/psf/requests |
| urllib3 | MIT | https://github.com/urllib3/urllib3 |
| idna | BSD-3-Clause | https://github.com/kjd/idna |
| charset-normalizer | MIT | https://github.com/jawah/charset_normalizer |
| certifi | MPL-2.0 | https://github.com/certifi/python-certifi |
| Python runtime | PSF-2.0 | https://www.python.org/ |

### Replacing the Qt / PySide6 libraries (LGPL-3.0)

The complete source code of Power Monitor is available in this repository. To use a modified or different
version of PySide6/Qt, install it in a Python environment and run the app from source (`python main.py`),
or rebuild the executable with `pyinstaller --noconfirm PowerMonitor.spec`.
