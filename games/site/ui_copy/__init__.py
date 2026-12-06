"""English copy of the interface for the sections that have an English version.

The site is Russian, for everyone, unless the visitor chose English: the
RU/EN switch, or a link with ``?lang=en`` (UiLanguageMiddleware keeps the
choice in a cookie). Neither the browser's language nor the section picks
English by itself.

The choice applies only where the whole interface is translated: the New
Year Hunt, whose puzzles are in English. Every other page stays Russian
even for a visitor who chose English, so no page mixes the two languages,
and only the hunt's pages show the switch. Those pages show the same
templates with the Russian strings swapped for the English ones in
``en.EN`` (and ``static/js/ui_lang.js`` for scripts).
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

# Games whose pages (section, day, results, statistics) have an English version.
ENGLISH_GAME_IDS = frozenset({'advent'})


# The visitor's own choice (``?lang=`` or the cookie), set for the length of a
# request by UiLanguageMiddleware.
UI_LANG_PARAM = 'lang'
UI_LANG_COOKIE = 'interoves_lang'
UI_LANGUAGES = (LANG_RU, LANG_EN)
_preference: ContextVar[str | None] = ContextVar('ui_language_preference', default=None)
# The language of the page being built, once the URL names its game (UiLanguageMiddleware.process_view).
_page_lang: ContextVar[str] = ContextVar('ui_page_lang', default=LANG_RU)


def set_ui_language_preference(value):
    """Set the visitor's choice for this request; returns a token for ``reset``."""
    return _preference.set(value if value in UI_LANGUAGES else None)


def reset_ui_language_preference(token) -> None:
    _preference.reset(token)


def ui_language_preference() -> str | None:
    return _preference.get()


def set_ui_page_lang(value):
    return _page_lang.set(value if value in UI_LANGUAGES else LANG_RU)


def reset_ui_page_lang(token) -> None:
    _page_lang.reset(token)


def ui_page_lang() -> str:
    """Language of the page this request renders, for code that does not know its game (a form)."""
    return _page_lang.get()


def game_has_english(game_id) -> bool:
    return getattr(game_id, 'id', game_id) in ENGLISH_GAME_IDS


def ui_lang_for_game(game_id) -> str:
    """Interface language of a page: English only where the visitor chose it and it exists."""
    if _preference.get() == LANG_EN and game_has_english(game_id):
        return LANG_EN
    return LANG_RU


def ui(text: str, lang: str | None = None) -> str:
    """``text`` in the interface language; Russian when there is no translation."""
    if lang == LANG_EN:
        return EN.get(text, text)
    return text


def ui_ru_or_en(lang: str | None, ru: str, en: str) -> str:
    """A string built in code that has two forms rather than a Russian key."""
    return en if lang == LANG_EN else ru
