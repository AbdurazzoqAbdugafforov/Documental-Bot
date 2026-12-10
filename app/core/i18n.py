"""Internationalization (i18n) helper supporting Uzbek, English, and Russian."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

SUPPORTED_LANGUAGES = ("en", "uz", "ru")
DEFAULT_LANGUAGE = "en"
LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"

LANGUAGE_LABELS = {
    "uz": "🇺🇿 O'zbekcha",
    "en": "🇬🇧 English",
    "ru": "🇷🇺 Русский",
}


@lru_cache(maxsize=8)
def _load_locale(lang: str) -> dict[str, Any]:
    lang = lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
    path = LOCALES_DIR / f"{lang}.json"
    if not path.exists():
        path = LOCALES_DIR / f"{DEFAULT_LANGUAGE}.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def t(key: str, lang: str = DEFAULT_LANGUAGE, **kwargs: Any) -> str:
    """
    Translate a dotted key (e.g. 'menu.ai_pdf') for the given language.
    Falls back to English, then to the key itself.
    """
    data = _load_locale(lang)
    value = _lookup(data, key)
    if value is None and lang != DEFAULT_LANGUAGE:
        value = _lookup(_load_locale(DEFAULT_LANGUAGE), key)
    if value is None:
        return key
    if kwargs:
        try:
            return str(value).format(**kwargs)
        except Exception:
            return str(value)
    return str(value)


def _lookup(data: dict[str, Any], key: str) -> Any:
    current: Any = data
    for part in key.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current
