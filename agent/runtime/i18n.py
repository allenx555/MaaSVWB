"""Assistant messages and independently selected game resources."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .languages import DEFAULT, game_packs, language_root, system_locale, ui_packs

_packs = ui_packs(language_root())
UI_LOCALES = tuple(sorted(_packs, key=lambda tag: (tag != DEFAULT, tag)))
_games = game_packs(language_root())
GAME_LOCALES = tuple(_games)
_game = DEFAULT
_locale = DEFAULT


def configure(locale: str | None) -> None:
    global _locale
    _locale = locale if locale in UI_LOCALES else DEFAULT


def scheduled_languages(folder: Path) -> tuple[str, str]:
    """The desktop is not running when Task Scheduler invokes the Android runner."""
    try:
        data = json.loads((folder / "languages.json").read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return DEFAULT, DEFAULT
        locale = data.get("UiLocale", DEFAULT)
        games = data.get("GameLocales")
        game = games.get("android", DEFAULT) if isinstance(games, dict) else DEFAULT
        if locale == "system" and sys.platform == "win32":
            import ctypes
            from locale import windows_locale
            language = windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
            locale = system_locale(language.replace("_", "-"), UI_LOCALES)
        return locale if locale in UI_LOCALES else DEFAULT, game
    except (OSError, ValueError):
        return DEFAULT, DEFAULT


def _strings(locale: str) -> dict[str, str]:
    return _packs.get(locale, {})


def select_game(locale: str) -> None:
    global _game
    if locale not in GAME_LOCALES:
        raise ValueError(tr("settings.unsupportedLanguage"))
    _game = locale


def game_folder(root: Path | None = None) -> Path:
    folder = (_games if root is None else game_packs(language_root(root))).get(_game)
    if folder is None:
        raise ValueError(f"Missing or incomplete game language resource: {_game}")
    return folder


class UiText(str):
    """Plain text for old clients, plus optional rendering data for newer ones."""

    key: str
    arguments: tuple[str, ...]


def tr(key: str, *args: object) -> str:
    arguments = tuple(str(arg) for arg in args)
    for locale in (_locale, DEFAULT):
        template = _strings(locale).get(key)
        if not isinstance(template, str) or not template:
            continue
        try:
            text = UiText(template.format(*arguments))
        except (AttributeError, IndexError, KeyError, ValueError):
            continue
        text.key, text.arguments = key, arguments
        return text
    # Keep a missing translation from hiding its diagnostic arguments.
    text = UiText(" ".join((key, *arguments)))
    text.key, text.arguments = key, arguments
    return text


def message_fields(message: str) -> dict[str, Any]:
    if isinstance(message, UiText):
        return {"message_key": message.key, "message_args": message.arguments}
    return {}


def locale_fields() -> dict[str, str]:
    return {"game_locale": _game, "ui_locale": _locale}
