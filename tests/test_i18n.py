# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Catalog consistency and the tr() runtime."""

import re
import string
from pathlib import Path

import pytest

from power_monitor import config, i18n
from power_monitor.i18n import CATALOGS, labels, language_label, resolve_language, tr

PACKAGE = Path(__file__).resolve().parents[1] / "power_monitor"
LANGS = sorted(CATALOGS)
EM_DASH = chr(0x2014)


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_supported_languages():
    assert set(CATALOGS) == {"en", "uk", "ru"}
    assert i18n.LANGUAGE_CHOICES[0] == "auto"
    assert set(i18n.LANGUAGE_CHOICES[1:]) == set(CATALOGS)


@pytest.mark.parametrize("lang", LANGS)
def test_same_keys_as_english(lang):
    en = set(CATALOGS["en"])
    other = set(CATALOGS[lang])
    assert en - other == set(), f"{lang} is missing keys"
    assert other - en == set(), f"{lang} has extra keys"


@pytest.mark.parametrize("lang", LANGS)
def test_same_placeholders_as_english(lang):
    for key, text in CATALOGS["en"].items():
        assert placeholders(CATALOGS[lang][key]) == placeholders(text), key


@pytest.mark.parametrize("lang", LANGS)
def test_strings_are_clean(lang):
    for key, text in CATALOGS[lang].items():
        assert text.strip(), f"{lang}:{key} is empty"
        assert EM_DASH not in text, f"{lang}:{key} contains an em dash"
        if not key.endswith("_html"):
            # A single "&" turns into a keyboard mnemonic in Qt tab/menu/button labels.
            assert "&" not in text, f"{lang}:{key} contains '&'"


@pytest.mark.parametrize("lang", LANGS)
def test_every_option_has_a_label(lang):
    i18n.set_language(lang)
    groups = {
        "region": config.REGIONS,
        "overlay_mode": config.OVERLAY_MODES,
        "theme": config.THEMES,
        "anchor": config.OVERLAY_ANCHORS,
        "notify_method": config.NOTIFY_METHODS,
        "tray_style": config.TRAY_ICON_STYLES,
        "status": ("on", "off", "possible", "unknown"),
    }
    for prefix, keys in groups.items():
        for key in keys:
            assert f"{prefix}.{key}" in CATALOGS[lang], f"{lang}: {prefix}.{key}"


def test_every_used_key_exists():
    """Literal tr("...") keys in the code must be in the English catalog."""
    used = set()
    for path in PACKAGE.glob("*.py"):
        if path.name == "i18n.py":  # its docstring shows tr("key", ...)
            continue
        used |= set(re.findall(r"""\btr\(\s*["']([a-z0-9_.]+)["']""", path.read_text(encoding="utf-8")))
    assert used, "no tr() calls found"
    missing = sorted(k for k in used if k not in CATALOGS["en"])
    assert missing == []


def test_no_hardcoded_cyrillic_outside_catalogs():
    allowed = {"i18n.py"}  # language names are shown in their own language
    for path in PACKAGE.glob("*.py"):
        if path.name in allowed:
            continue
        hits = re.findall(r"[Ѐ-ӿ]+", path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name}: {hits[:5]}"


@pytest.mark.parametrize(
    ("locale", "expected"),
    [("uk_UA", "uk"), ("ru-RU", "ru"), ("en_US", "en"), ("de_DE", "en"), ("", "en"), ("UK", "uk")],
)
def test_detect_language(locale, expected):
    assert i18n.detect_language(locale) == expected


def test_resolve_language():
    assert resolve_language("auto", "ru_RU") == "ru"
    assert resolve_language("uk", "ru_RU") == "uk"
    assert resolve_language("xx", "ru_RU") == "en"


def test_tr_switches_language_and_formats():
    i18n.set_language("uk")
    assert i18n.current_language() == "uk"
    assert tr("queue.label", queue="4.2") == CATALOGS["uk"]["queue.label"].format(queue="4.2")
    i18n.set_language("bogus")
    assert i18n.current_language() == "en"


def test_tr_falls_back_to_english_then_key(monkeypatch):
    monkeypatch.setitem(CATALOGS, "uk", {})
    i18n.set_language("uk")
    assert tr("menu.quit") == CATALOGS["en"]["menu.quit"]
    assert tr("no.such.key") == "no.such.key"


def test_labels_and_language_label():
    assert list(labels("theme", config.THEMES)) == list(config.THEMES)
    assert language_label("uk") == "Українська"
    assert language_label("auto") == tr("language.auto")
