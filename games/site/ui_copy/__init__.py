"""English copy of the interface for the sections that run in English.

The site is Russian. A section that is played in English (the New Year Hunt)
shows the same templates with the Russian strings swapped for the English ones
in ``en.EN``. A string without an entry stays Russian, so a shared template
never breaks another section.
"""

from __future__ import annotations

from contextvars import ContextVar

from games.site.ui_copy.en import EN

LANG_RU = 'ru'
LANG_EN = 'en'

EN_MONTH_NAMES = (
    '', 'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
)

# Games whose pages (section, day, results) are shown in English.
ENGLISH_GAME_IDS = frozenset({'advent'})


# The visitor's own choice (``?lang=`` or the cookie), set for the length of a
# request by UiLanguageMiddleware. It wins over a game's default language.
UI_LANG_PARAM = 'lang'
UI_LANG_COOKIE = 'interoves_lang'
UI_LANGUAGES = (LANG_RU, LANG_EN)
_preference: ContextVar[str | None] = ContextVar('ui_language_preference', default=None)


def set_ui_language_preference(value):
    """Set the visitor's choice for this request; returns a token for ``reset``."""
    return _preference.set(value if value in UI_LANGUAGES else None)


def reset_ui_language_preference(token) -> None:
    _preference.reset(token)


def ui_language_preference() -> str | None:
    return _preference.get()


def ui_lang_for_game(game_id) -> str:
    """Interface language of a game's pages: the visitor's choice, else the game's own."""
    chosen = _preference.get()
    if chosen:
        return chosen
    game_id = getattr(game_id, 'id', game_id)
    return LANG_EN if game_id in ENGLISH_GAME_IDS else LANG_RU


def ui(text: str, lang: str | None = None) -> str:
    """``text`` in the interface language; Russian when there is no translation."""
    if lang == LANG_EN:
        return EN.get(text, text)
    return text


def ui_ru_or_en(lang: str | None, ru: str, en: str) -> str:
    """A string built in code that has two forms rather than a Russian key."""
    return en if lang == LANG_EN else ru
