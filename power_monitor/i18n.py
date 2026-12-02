# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Minimal runtime localization: ``tr("key", name=value)``.

Strings live in ``power_monitor/translations/<code>.py`` as plain dicts, so they need no build
step and are bundled by PyInstaller like any other module. English is the fallback for
missing keys.
"""

from __future__ import annotations

from power_monitor.translations import en, ru, uk

CATALOGS: dict[str, dict[str, str]] = {"en": en.STRINGS, "uk": uk.STRINGS, "ru": ru.STRINGS}

# Language names are shown in their own language, so they are not translated.
LANGUAGE_NAMES = {"uk": "Українська", "ru": "Русский", "en": "English"}
LANGUAGE_CHOICES = ("auto", *LANGUAGE_NAMES)
FALLBACK = "en"

_current = FALLBACK


def detect_language(locale_name: str) -> str:
    """Maps a system locale such as ``uk_UA`` or ``ru-RU`` to a supported language code."""
    code = (locale_name or "").replace("-", "_").split("_")[0].lower()
    return code if code in CATALOGS else FALLBACK


def resolve_language(setting: str, system_locale: str) -> str:
    return (
        detect_language(system_locale)
        if setting == "auto"
        else (setting if setting in CATALOGS else FALLBACK)
    )


def set_language(code: str) -> None:
    global _current
    _current = code if code in CATALOGS else FALLBACK


def current_language() -> str:
    return _current


def tr(key: str, **kwargs) -> str:
    text = CATALOGS[_current].get(key)
    if text is None:
        text = CATALOGS[FALLBACK].get(key, key)
    return text.format(**kwargs) if kwargs else text


def labels(prefix: str, keys) -> dict:
    """``{key: tr(prefix + "." + key)}`` in the given order, for combo boxes and menus."""
    return {k: tr(f"{prefix}.{k}") for k in keys}


def language_label(code: str) -> str:
    return tr("language.auto") if code == "auto" else LANGUAGE_NAMES[code]
