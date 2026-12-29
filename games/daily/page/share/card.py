"""Structured payloads for daily-game share cards.

The JavaScript SVG renderer is the production drawing path. This module only
builds locale-aware structured data and never parses emoji share strings.
Ladder and salad cards omit hidden answers. A censorly card shows the title
and opening paragraph the way they look before any guess: open function words,
content words as masks.
"""

from __future__ import annotations

import html
import json
from datetime import date, datetime
from typing import Any, Iterable, Optional

from django.utils.html import strip_tags

from games.results.share import format_elapsed_compact

RENDERER_VERSION = '7'
CARD_WIDTH = 1080
CARD_HEIGHT = 1920

KIND_LADDER = 'ladder'
KIND_SALAD = 'salad'
KIND_ALPHABETTY = 'alphabetty'
KIND_CENSORLY = 'censorly'
KIND_CRYPTIC = 'cryptic'
KIND_ADVENT = 'advent'
KIND_POROSHKI = 'poroshki'

HEADLINE_COMPACT = 'compact'
HEADLINE_SOLVED_IN = 'solved_in'

BRAND_HOST = 'interoves.com'

_MONTHS_RU = (
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
)
_MONTHS_EN = (
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
)

_SOLVED_VERB = {
    KIND_LADDER: {'ru': 'решена за', 'en': 'solved in'},
    KIND_SALAD: {'ru': 'решён за', 'en': 'solved in'},
    KIND_ALPHABETTY: {'ru': 'решена за', 'en': 'solved in'},
    KIND_CENSORLY: {'ru': 'решена за', 'en': 'solved in'},
    KIND_CRYPTIC: {'ru': 'решён за', 'en': 'solved in'},
    KIND_ADVENT: {'ru': 'решено за', 'en': 'solved in'},
    KIND_POROSHKI: {'ru': 'решён за', 'en': 'solved in'},
}


def normalize_locale(locale: str | None) -> str:
    raw = (locale or 'ru').strip().lower().replace('_', '-')
    if raw.startswith('en'):
        return 'en'
    return 'ru'


def dumps_payload(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))


def _share_text(value) -> str:
    """Convert task metadata to safe, compact plain text for the SVG card."""
    return ' '.join(html.unescape(strip_tags(str(value or ''))).split())


def _task_author(task) -> str:
    tags = getattr(task, 'tags', None) or {}
    if not isinstance(tags, dict):
        return ''
    return _share_text(tags.get('author'))


def game_title(kind: str, locale: str) -> str:
    """Русское и английское имя выпуска из реестра ежедневных игр."""
    from games.daily.registry import get_daily_game

    loc = normalize_locale(locale)
    definition = get_daily_game(kind)
    if definition is None:
        return kind
    if loc == 'en' and definition.title_en:
        return definition.title_en
    return definition.title


def format_share_date(value: date | datetime | str | None, locale: str) -> str:
    loc = normalize_locale(locale)
    parsed = _as_date(value)
    if parsed is None:
        return ''
    if loc == 'en':
        return '{} {}, {}'.format(_MONTHS_EN[parsed.month - 1], parsed.day, parsed.year)
    return '{} {} {}'.format(parsed.day, _MONTHS_RU[parsed.month - 1], parsed.year)


def edition_title(kind: str, number: int | str | None, locale: str) -> str:
    title = game_title(kind, locale)
    display = str(number or '').strip()
    if not display:
        return title
    # Задание из Бездны: «Алфавитка №Б-7».
    return '{} {}{}'.format(title, '№' if display.startswith('Б-') else '#', display)


def _as_date(value: date | datetime | str | None) -> date | None:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _letter_count(word: str) -> int:
    return sum(1 for ch in str(word or '') if ch.isalpha())


def _share_grid_letters(grid) -> list[str]:
    if not grid:
        return []
    try:
        from games.puzzles.salad.rules import parse_grid

        return parse_grid(grid)
    except (TypeError, ValueError):
        letters = []
        for cell in grid:
            text = str(cell or '').strip().upper().replace('Ё', 'Е')
            if text:
                letters.append(text[0])
        return letters[:16] if len(letters) >= 16 else []


def _ru_plural_word(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and n100 not in (12, 13, 14):
        return few
    return many


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    return '{} {}'.format(abs(int(n)), _ru_plural_word(n, one, few, many))


def _hints_label(count: int, locale: str) -> str:
    loc = normalize_locale(locale)
    n = max(0, int(count))
    if n <= 0:
        return 'без подсказок' if loc == 'ru' else 'no hints'
    if loc == 'en':
        return '1 hint' if n == 1 else '{} hints'.format(n)
    return _ru_plural(n, 'подсказка', 'подсказки', 'подсказок')


def _attempts_word(count: int, locale: str) -> str:
    loc = normalize_locale(locale)
    n = max(0, int(count))
    if loc == 'en':
        return 'try' if n == 1 else 'tries'
    return _ru_plural_word(n, 'попытка', 'попытки', 'попыток')


def _attempts_label(count: int, locale: str) -> str:
    n = max(0, int(count))
    return '{} {}'.format(n, _attempts_word(n, locale))


def build_headline(
    *,
    kind: str,
    locale: str,
    elapsed_seconds: int | None,
    number: int | str | None = None,
    style: str = HEADLINE_SOLVED_IN,
) -> str:
    loc = normalize_locale(locale)
    title = edition_title(kind, number, loc)
    if elapsed_seconds is None:
        return title
    clock = format_elapsed_compact(elapsed_seconds)
    if style == HEADLINE_COMPACT:
        return '{}, {}'.format(title, clock)
    verb = _SOLVED_VERB[kind][loc]
    return '{} {} {}'.format(title, verb, clock)


def _mark_gave_up(payload: dict[str, Any], locale: str) -> None:
    """«Сдаться» (games.gameplay.give_up): без «решён за», серая плашка, серые клетки."""
    loc = normalize_locale(locale)
    payload['headline'] = payload['title']
    payload['notice'] = '🏳️ Пришлось сдаться' if loc == 'ru' else '🏳️ Gave up'
    payload['elapsed_seconds'] = None
    payload['elapsed_compact'] = ''
    payload['gave_up'] = True


def build_stats_line(parts: Iterable[str | None]) -> str:
    return ', '.join(part for part in parts if part)


def ladder_result_path(game, number, task=None) -> str:
    """Public path matching the raddle «Ваш результат» link."""
    display = str(number or '').strip()
    game_id = str(getattr(game, 'id', '') or '')
    if not game_id or game_id == 'ladder':
        return 'ladder/{}'.format(display) if display else 'ladder'
    parts = ['games', game_id]
    if display:
        parts.append(display)
    task_number = str(getattr(task, 'number', '') or '').strip()
    if task_number:
        parts.append(task_number)
    return '/'.join(parts)


def card_brand(
    kind: str,
    number: str,
    *,
    host: str | None,
    play_path: str | None = None,
) -> str:
    """Host + task path, same link as the result block without the pin emoji."""
    from games.results.share import share_host_from_value, share_path

    host_text = share_host_from_value(host or BRAND_HOST)
    if play_path:
        path = share_path(play_path)
    else:
        slug = kind
        path = '{}/{}'.format(slug, number) if number else slug
    if not path:
        return host_text
    return '{}/{}'.format(host_text, path)


def _base_payload(
    *,
    kind: str,
    number: int | str | None,
    locale: str,
    date_value: date | datetime | str | None,
    elapsed_seconds: int | None,
    headline_style: str,
    brand_host: str,
    extra_stats: Iterable[str | None],
    seed: int | None = None,
    title_override: str | None = None,
    play_path: str | None = None,
) -> dict[str, Any]:
    loc = normalize_locale(locale)
    display_number = str(number or '').strip()
    try:
        seed_value = int(seed if seed is not None else display_number or 0)
    except (TypeError, ValueError):
        seed_value = 0
    if title_override:
        title = title_override
        if elapsed_seconds is not None:
            clock = format_elapsed_compact(elapsed_seconds)
            if headline_style == HEADLINE_COMPACT:
                headline = '{}, {}'.format(title, clock)
            else:
                headline = '{} {} {}'.format(title, _SOLVED_VERB[kind][loc], clock)
        else:
            headline = title
    else:
        title = edition_title(kind, display_number, loc)
        headline = build_headline(
            kind=kind,
            locale=loc,
            elapsed_seconds=elapsed_seconds,
            number=display_number,
            style=headline_style,
        )
    clock = format_elapsed_compact(elapsed_seconds) if elapsed_seconds is not None else ''
    return {
        'kind': kind,
        'game_kind': kind,
        'renderer_version': RENDERER_VERSION,
        'width': CARD_WIDTH,
        'height': CARD_HEIGHT,
        'locale': loc,
        'number': display_number,
        'seed': seed_value,
        'title': title,
        'date_label': format_share_date(date_value, loc),
        'headline': headline,
        'headline_style': headline_style,
        'elapsed_seconds': None if elapsed_seconds is None else max(0, int(elapsed_seconds)),
        'elapsed_compact': clock,
        'stats_line': build_stats_line(extra_stats),
        'brand': card_brand(kind, display_number, host=brand_host, play_path=play_path),
        'filename': _filename(kind, display_number, loc),
    }


def _filename(kind: str, number: str, locale: str) -> str:
    parts = ['interoves', kind]
    if number:
        # «Б-7» из Бездны: имя файла латиницей.
        parts.append(str(number).replace('Б-', 'b-'))
    if locale and locale != 'ru':
        parts.append(locale)
    return '{}'.format('-'.join(parts)) + '.png'


def _middle_state(tier: int, solved: bool) -> str:
    if not solved:
        return 'empty'
    if tier >= 2:
        return 'red'
    if tier == 1:
        return 'yellow'
    return 'green'


def build_ladder_share_payload(
    *,
    parsed: dict[str, Any],
    state: dict[str, Any] | None = None,
    hint_attempts=None,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    share_title: str | None = None,
    author: str | None = None,
    intro: str | None = None,
    play_path: str | None = None,
) -> dict[str, Any]:
    from games.puzzles.raddle.engine import (
        assist_level,
        resolve_assist_letters,
        resolve_assist_tiers,
    )

    words = list(parsed.get('words') or [])
    n = int(parsed.get('n_words') or len(words) or 0)
    solved = set()
    for raw in (state or {}).get('solved_indices') or []:
        try:
            solved.add(int(raw))
        except (TypeError, ValueError):
            continue
    tiers = resolve_assist_tiers(state or {}, hint_attempts)
    letters = resolve_assist_letters(state or {}, hint_attempts)
    steps = []
    hint_count = 0
    for index in range(n):
        word = words[index] if index < len(words) else ''
        length = max(1, _letter_count(word))
        if index == 0:
            role, status = 'start', 'given'
        elif index == n - 1:
            role, status = 'end', 'given'
        else:
            role = 'middle'
            level = assist_level(tiers.get(index, 0), letters.get(index, 0), parsed.get('assist'))
            status = _middle_state(level, index in solved)
            if status in ('yellow', 'red'):
                hint_count += 1
        step = {'role': role, 'length': length, 'state': status}
        if role in ('start', 'end'):
            label = str(word or '').strip()
            if label:
                step['label'] = label
        steps.append(step)
    payload = _base_payload(
        kind=KIND_LADDER,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=(_hints_label(hint_count, locale),),
        seed=number,
        title_override=share_title,
        play_path=play_path,
    )
    payload['steps'] = steps
    payload['hint_count'] = hint_count
    author_text = _share_text(author)
    intro_text = _share_text(intro)
    if author_text:
        payload['author'] = author_text
    if intro_text:
        payload['intro'] = intro_text
    return payload


def build_salad_share_payload(
    *,
    words: list,
    state: dict[str, Any] | None = None,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    theme: str | None = None,
    word_count: int | None = None,
    grid=None,
    author: str | None = None,
    play_path: str | None = None,
    keep_order: bool = False,
) -> dict[str, Any]:
    from games.puzzles.salad.rules import load_state, words_in_display_order

    loaded = load_state(state)
    hint_counts = loaded.get('hint_counts') or {}
    ordered = list(words_in_display_order(words, keep_order=keep_order)) if words else []
    word_results = []
    hint_total = 0
    for index, _word in ordered:
        raw = hint_counts.get(index, hint_counts.get(str(index), 0))
        try:
            count = max(0, int(raw or 0))
        except (TypeError, ValueError):
            count = 0
        word_results.append({'hint_count': count})
        hint_total += count
    count = word_count if word_count is not None else len(word_results)
    payload = _base_payload(
        kind=KIND_SALAD,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=(_hints_label(hint_total, locale),),
        seed=number,
        play_path=play_path,
    )
    payload['word_results'] = word_results
    payload['word_count'] = count
    payload['hint_total'] = hint_total
    letters = _share_grid_letters(grid)
    if letters:
        payload['grid'] = letters
    theme_text = (theme or '').strip()
    if theme_text:
        theme_text = _share_text(theme_text)
        if theme_text.lower().startswith('тема:'):
            theme_text = theme_text[5:].strip()
        if theme_text:
            payload['theme'] = theme_text
    author_text = _share_text(author)
    if author_text:
        payload['author'] = author_text
    return payload


def build_alphabetty_share_payload(
    *,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    attempts: int = 0,
    hints: int = 0,
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    variant: int | None = None,
    play_path: str | None = None,
) -> dict[str, Any]:
    loc = normalize_locale(locale)
    extra = [_hints_label(hints, loc)]
    payload = _base_payload(
        kind=KIND_ALPHABETTY,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=extra,
        seed=number,
        play_path=play_path,
    )
    payload['attempts'] = max(0, int(attempts or 0))
    payload['attempts_word'] = _attempts_word(payload['attempts'], loc)
    payload['hint_count'] = max(0, int(hints or 0))
    if variant is None:
        try:
            variant = int(payload['seed']) % 3
        except (TypeError, ValueError):
            variant = 0
    payload['variant'] = int(variant) % 3
    return payload


def _clean_mask_runs(runs) -> list[dict[str, Any]]:
    """Keep only the unsolved view. Drop anything that could be a hidden word."""
    cleaned = []
    for raw in runs or []:
        if not isinstance(raw, dict):
            continue
        kind = raw.get('kind')
        if kind == 'mask':
            try:
                length = int(raw.get('length') or 0)
            except (TypeError, ValueError):
                length = 0
            if length <= 0:
                continue
            run: dict[str, Any] = {'kind': 'mask', 'length': length}
            ending = _share_text(raw.get('ending'))
            if ending:
                run['ending'] = ending
            if raw.get('title'):
                run['title'] = True
            cleaned.append(run)
        elif kind == 'text':
            text = str(raw.get('text') or '')
            if text:
                cleaned.append({'kind': 'text', 'text': text})
        elif kind == 'break':
            if cleaned and cleaned[-1].get('kind') != 'break':
                cleaned.append({'kind': 'break'})
    return cleaned


def build_censorly_share_payload(
    *,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    attempts: int = 0,
    hints: int = 0,
    article_title_runs=None,
    article_lead_runs=None,
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    play_path: str | None = None,
) -> dict[str, Any]:
    """Story card: unsolved title and as much of the first paragraph as fits."""
    loc = normalize_locale(locale)
    attempt_count = max(0, int(attempts or 0))
    hint_count = max(0, int(hints or 0))
    payload = _base_payload(
        kind=KIND_CENSORLY,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=(
            _attempts_label(attempt_count, loc),
            _hints_label(hint_count, loc),
        ),
        seed=number,
        play_path=play_path,
    )
    payload['attempts'] = attempt_count
    payload['attempts_word'] = _attempts_word(attempt_count, loc)
    payload['hint_count'] = hint_count
    title_runs = _clean_mask_runs(article_title_runs)
    lead_runs = _clean_mask_runs(article_lead_runs)
    if title_runs:
        payload['article_title_runs'] = title_runs
    if lead_runs:
        payload['article_lead_runs'] = lead_runs
    return payload


def _answer_groups(enumeration) -> list[list]:
    """«2-3» → [[2, '-'], [3, '']]: cell counts and what stands after each word."""
    import re

    groups = []
    for length, sep in re.findall(r'(\d+)\s*([-,]?)\s*', str(enumeration or '')):
        n = int(length)
        if 0 < n <= 30:
            groups.append([n, '-' if sep == '-' else ('' if not sep else ' ')])
    if groups:
        groups[-1][1] = ''
    return groups


def build_cryptic_share_payload(
    *,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    attempts: int = 0,
    hints: int = 0,
    hint_total: int = 0,
    gave_up: bool = False,
    clue: str = '',
    enumeration: str = '',
    author: str = '',
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    play_path: str | None = None,
) -> dict[str, Any]:
    """Story card: the clue and empty answer cells. The answer stays hidden.

    The cells are coloured like a ladder word: green without hints, yellow
    with one, red with the full breakdown.
    """
    loc = normalize_locale(locale)
    attempt_count = max(0, int(attempts or 0))
    hint_count = max(0, int(hints or 0))
    stats = [_attempts_label(attempt_count, loc)]
    # Like the text result: hints only when taken, no «без подсказок».
    if hint_total and hint_count:
        stats.append(_hints_label(hint_count, loc))
    display_number = str(number or '').strip()
    title = 'Криптик' if loc == 'ru' else 'Cryptic'
    payload = _base_payload(
        kind=KIND_CRYPTIC,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=stats,
        seed=number,
        title_override='{} №{}'.format(title, display_number) if display_number else title,
        play_path=play_path,
    )
    payload['attempts'] = attempt_count
    payload['hint_count'] = hint_count
    payload['hint_total'] = max(0, int(hint_total or 0))
    if gave_up:
        _mark_gave_up(payload, loc)
    clue_text = _share_text(clue)
    if clue_text:
        payload['clue'] = clue_text
    groups = _answer_groups(enumeration)
    if groups:
        payload['enumeration'] = _share_text(enumeration)
        payload['answer_groups'] = groups
    author_text = _share_text(author)
    if author_text:
        payload['author'] = author_text
    return payload


def build_poroshki_share_payload(
    *,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    attempts: int = 0,
    hints: int = 0,
    hint_total: int = 0,
    gave_up: bool = False,
    lines: list[str] | tuple[str, ...] = (),
    author: str = '',
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    play_path: str | None = None,
) -> dict[str, Any]:
    """Story card: three lines of the poroshok and two pills for the hidden fourth.

    The pills are coloured like cryptic cells: green without hints, yellow
    with one, red with both, grey after «Сдаться». The answer stays hidden.
    """
    loc = normalize_locale(locale)
    attempt_count = max(0, int(attempts or 0))
    hint_count = max(0, int(hints or 0))
    stats = [_attempts_label(attempt_count, loc)]
    if hint_total and hint_count:
        stats.append(_hints_label(hint_count, loc))
    display_number = str(number or '').strip()
    payload = _base_payload(
        kind=KIND_POROSHKI,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=stats,
        seed=number,
        title_override='Порошок №{}'.format(display_number) if display_number else 'Порошок',
        play_path=play_path,
    )
    payload['attempts'] = attempt_count
    payload['hint_count'] = hint_count
    payload['hint_total'] = max(0, int(hint_total or 0))
    if gave_up:
        _mark_gave_up(payload, loc)
    poem = [text for text in (_share_text(line) for line in lines) if text]
    if poem:
        payload['lines'] = poem
    author_text = _share_text(author)
    if author_text:
        payload['author'] = author_text
    return payload


def build_advent_share_payload(
    *,
    title: str,
    number: int | str | None = None,
    date_value: date | datetime | str | None = None,
    elapsed_seconds: int | None = None,
    attempts: int = 0,
    hints: int = 0,
    gave_up: bool = False,
    author: str = '',
    locale: str = 'ru',
    headline_style: str = HEADLINE_SOLVED_IN,
    brand_host: str = BRAND_HOST,
    play_path: str | None = None,
) -> dict[str, Any]:
    """Story card of an advent day: the attempts in a ring, as on an alphabetty card.

    The task text is a whole puzzle, often with pictures, so it stays off the card.
    Taken hints go to the stats line, like the text result (none: no line).
    """
    loc = normalize_locale(locale)
    attempt_count = max(0, int(attempts or 0))
    hint_count = max(0, int(hints or 0))
    display_number = str(number or '').strip()
    payload = _base_payload(
        kind=KIND_ADVENT,
        number=number,
        locale=locale,
        date_value=date_value,
        elapsed_seconds=elapsed_seconds,
        headline_style=headline_style,
        brand_host=brand_host,
        extra_stats=(_hints_label(hint_count, loc),) if hint_count else (),
        seed=number,
        title_override=(
            '{} {}{}'.format(title, '#' if loc == 'en' else '№', display_number)
            if display_number else title
        ),
        play_path=play_path,
    )
    payload['attempts'] = attempt_count
    payload['attempts_word'] = _attempts_word(attempt_count, loc)
    payload['hint_count'] = hint_count
    if gave_up:
        _mark_gave_up(payload, loc)
    author_text = _share_text(author)
    if author_text:
        payload['author'] = author_text
    return payload


# Start/end are public given words. Middle placeholders make a renderer leak obvious.
_SYNTHETIC_LADDER = {
    'lengths': [5, 9, 7, 4, 6, 14, 9, 9, 7, 3, 6, 4, 5],
    'hints': ['hint'] * 12,
    'words': [
        'ПАРИЖ', 'XXXXXXXXX', 'XXXXXXX', 'XXXX', 'XXXXXX', 'XXXXXXXXXXXXXX',
        'XXXXXXXXX', 'XXXXXXXXX', 'XXXXXXX', 'XXX', 'XXXXXX', 'XXXX', 'ДАКАР',
    ],
}
_SYNTHETIC_SALAD_GRID = list('АБВГДЕЖЗИЙКЛМНОП')


def _synthetic_mask(length: int, ending: str = '', title: bool = False) -> dict[str, Any]:
    run: dict[str, Any] = {'kind': 'mask', 'length': length}
    if ending:
        run['ending'] = ending
    if title:
        run['title'] = True
    return run


_SYNTHETIC_CENSORLY_TITLE = [_synthetic_mask(5, title=True)]
_SYNTHETIC_CENSORLY_LEAD = [
    _synthetic_mask(7, 'ица', title=True),
    {'kind': 'text', 'text': ' и '},
    _synthetic_mask(10, 'ий'),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(5),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(7, 'ии'),
    {'kind': 'text', 'text': '. '},
    _synthetic_mask(9, 'тся'),
    {'kind': 'text', 'text': ' на '},
    _synthetic_mask(6, 'ере'),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(11, 'тва'),
    {'kind': 'text', 'text': ', в '},
    _synthetic_mask(11, 'ой'),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(5, 'ти'),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(10, 'ого'),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(8, 'на'),
    {'kind': 'text', 'text': '.'},
]
_SYNTHETIC_CENSORLY_LONG_TITLE = [
    _synthetic_mask(16, 'ое', title=True),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(9, 'ние', title=True),
    {'kind': 'text', 'text': ' в '},
    _synthetic_mask(7, 'ых', title=True),
    {'kind': 'text', 'text': ' '},
    _synthetic_mask(11, 'ых', title=True),
]
_SYNTHETIC_CENSORLY_LONG_LEAD = (
    [
        _synthetic_mask(9, 'ая'),
        {'kind': 'text', 'text': ' '},
        _synthetic_mask(8, 'ка'),
        {'kind': 'text', 'text': ' '},
        _synthetic_mask(9, 'ет'),
        {'kind': 'text', 'text': ' '},
        _synthetic_mask(8, 'ние'),
        {'kind': 'text', 'text': ' '},
        _synthetic_mask(6, 'ии'),
        {'kind': 'text', 'text': ' и '},
        _synthetic_mask(5, 'та'),
        {'kind': 'text', 'text': '. '},
    ]
    * 8
)


def synthetic_preview_payloads() -> list[dict[str, Any]]:
    """Marked synthetic results for visual QA. No production user data."""
    from games.puzzles.raddle.engine import default_raddle_state, parse_raddle_data
    from games.puzzles.salad.rules import default_state as salad_default_state

    parsed = parse_raddle_data(_FakeTask(_SYNTHETIC_LADDER))
    n = parsed['n_words']
    perfect_state = default_raddle_state(n)
    perfect_state['solved_indices'] = list(range(n))
    messy_state = dict(perfect_state)
    messy_state['assist_tier'] = {'2': 1, '4': 2, '7': 1, '10': 2}

    salad_words = ['МОСКВА', 'ПАРИЖ', 'РИМ', 'ОСЛО', 'КИЕВ', 'МИНСК']
    salad_perfect = salad_default_state()
    salad_perfect['solved_indices'] = list(range(len(salad_words)))
    salad_messy = dict(salad_perfect)
    salad_messy['hint_counts'] = {1: 1, 3: 2, 5: 1}

    date_value = date(2026, 9, 3)
    items = [
        build_ladder_share_payload(
            parsed=parsed,
            state=perfect_state,
            number=46,
            date_value=date_value,
            elapsed_seconds=272,
            locale='ru',
        ),
        build_ladder_share_payload(
            parsed=parsed,
            state=messy_state,
            number=46,
            date_value=date_value,
            elapsed_seconds=512,
            locale='ru',
        ),
        build_salad_share_payload(
            words=salad_words,
            state=salad_perfect,
            number=23,
            date_value=date_value,
            elapsed_seconds=377,
            locale='ru',
            theme='Столицы',
            grid=_SYNTHETIC_SALAD_GRID,
        ),
        build_salad_share_payload(
            words=salad_words,
            state=salad_messy,
            number=23,
            date_value=date_value,
            elapsed_seconds=541,
            locale='ru',
            theme='Столицы',
            grid=_SYNTHETIC_SALAD_GRID,
        ),
        build_alphabetty_share_payload(
            number=31,
            date_value=date_value,
            elapsed_seconds=128,
            attempts=6,
            hints=0,
            locale='ru',
            variant=0,
        ),
        build_alphabetty_share_payload(
            number=31,
            date_value=date_value,
            elapsed_seconds=248,
            attempts=1,
            hints=2,
            locale='ru',
            variant=1,
        ),
        build_alphabetty_share_payload(
            number=32,
            date_value=date_value,
            elapsed_seconds=188,
            attempts=3,
            hints=1,
            locale='ru',
            variant=2,
        ),
        build_ladder_share_payload(
            parsed=parsed,
            state=perfect_state,
            number=46,
            date_value=date_value,
            elapsed_seconds=272,
            locale='en',
        ),
        build_salad_share_payload(
            words=salad_words,
            state=salad_perfect,
            number=23,
            date_value=date_value,
            elapsed_seconds=377,
            locale='en',
            grid=_SYNTHETIC_SALAD_GRID,
        ),
        build_alphabetty_share_payload(
            number=31,
            date_value=date_value,
            elapsed_seconds=128,
            attempts=6,
            hints=0,
            locale='en',
            variant=0,
        ),
        build_censorly_share_payload(
            number=12,
            date_value=date_value,
            elapsed_seconds=214,
            attempts=8,
            hints=1,
            article_title_runs=_SYNTHETIC_CENSORLY_TITLE,
            article_lead_runs=_SYNTHETIC_CENSORLY_LEAD,
            locale='ru',
        ),
        build_censorly_share_payload(
            number=13,
            date_value=date_value,
            elapsed_seconds=640,
            attempts=15,
            hints=0,
            article_title_runs=_SYNTHETIC_CENSORLY_LONG_TITLE,
            article_lead_runs=_SYNTHETIC_CENSORLY_LONG_LEAD,
            locale='ru',
        ),
        build_censorly_share_payload(
            number=12,
            date_value=date_value,
            elapsed_seconds=214,
            attempts=8,
            hints=0,
            article_title_runs=_SYNTHETIC_CENSORLY_TITLE,
            article_lead_runs=_SYNTHETIC_CENSORLY_LEAD,
            locale='en',
        ),
        build_cryptic_share_payload(
            number=14,
            date_value=date_value,
            elapsed_seconds=95,
            attempts=1,
            hints=0,
            hint_total=2,
            clue='Пьяный мужчина же сокровище',
            enumeration='9',
            author='Синтетический автор',
            locale='ru',
        ),
        build_cryptic_share_payload(
            number=15,
            date_value=date_value,
            elapsed_seconds=431,
            attempts=4,
            hints=1,
            hint_total=2,
            clue='Спор внутри центра Сколково',
            enumeration='2-3',
            locale='ru',
        ),
        build_cryptic_share_payload(
            number=16,
            date_value=date_value,
            elapsed_seconds=1260,
            attempts=12,
            hints=2,
            hint_total=2,
            clue='Длинная подсказка, чтобы проверить перенос строк: старый моряк, '
                 'потерявший голову, возвращается к началу пути без компаса',
            enumeration='5, 4-6',
            locale='ru',
        ),
        build_poroshki_share_payload(
            number=4,
            date_value=date_value,
            elapsed_seconds=48,
            attempts=1,
            hint_total=2,
            lines=('я в детстве так любил варенье', 'что прятали его в подвал', 'но я нашёл его и часто'),
            author='Синтетический автор',
            locale='ru',
        ),
        build_poroshki_share_payload(
            number=5,
            date_value=date_value,
            elapsed_seconds=380,
            attempts=6,
            hints=2,
            hint_total=2,
            gave_up=True,
            lines=(
                'длинная строка чтобы проверить перенос на узкой карточке',
                'вторая строка', 'и третья строка порошка',
            ),
            locale='ru',
        ),
        build_advent_share_payload(
            title='New Year Hunt',
            number=3,
            date_value=date_value,
            elapsed_seconds=1840,
            attempts=5,
            author='Синтетический автор',
            locale='ru',
        ),
    ]
    for payload in items:
        payload['synthetic'] = True
    return items


class _FakeTask:
    """Minimal task-shaped object for parse_raddle_data in synthetic fixtures."""

    task_type = 'raddle'

    def __init__(self, data: dict):
        self.checker_data = json.dumps(data, ensure_ascii=False)
        self.answer = ''


def publish_date_for(game, number) -> Optional[date]:
    if game is None or number is None:
        return None
    try:
        from games.daily.page.section import publish_at_for
        pub_at = publish_at_for(game, number)
    except Exception:
        return None
    if pub_at is None:
        return None
    return pub_at.date()


def elapsed_seconds_for(*, game, task, user=None, anon_key=None, attempts=None) -> int | None:
    from games.daily.timing import canonical_elapsed_seconds
    from games.results.share import elapsed_seconds_from_attempts

    seconds = canonical_elapsed_seconds(
        game=game,
        task_group=getattr(task, 'task_group', None),
        user=user,
        anon_key=anon_key,
        attempts=attempts or [],
    )
    if seconds is None:
        estimated = elapsed_seconds_from_attempts(attempts or [])
        return estimated if estimated > 0 else None
    return seconds


def attach_ladder_share_card(
    ui: dict[str, Any],
    *,
    parsed: dict[str, Any],
    state: dict[str, Any] | None,
    hint_attempts=None,
    game=None,
    task=None,
    placement=None,
    user=None,
    anon_key=None,
    attempts=None,
    locale: str = 'ru',
    share_title: str | None = None,
) -> dict[str, Any]:
    if ui and share_title:
        ui['share_title'] = share_title
    if not ui or not ui.get('is_complete'):
        return ui
    number = getattr(placement, 'number', None)
    elapsed = elapsed_seconds_for(
        game=game, task=task, user=user, anon_key=anon_key, attempts=attempts,
    ) if ui.get('elapsed_label') else None
    payload = build_ladder_share_payload(
        parsed=parsed,
        state=state,
        hint_attempts=hint_attempts,
        number=number,
        date_value=publish_date_for(game, number),
        elapsed_seconds=elapsed,
        locale=locale,
        share_title=share_title,
        author=_task_author(task),
        intro=getattr(task, 'text', None),
        play_path=ladder_result_path(game, number, task),
    )
    ui['share_card'] = payload
    ui['share_card_json'] = dumps_payload(payload)
    return ui


def attach_salad_share_card(
    ui: dict[str, Any],
    *,
    words: list,
    state: dict[str, Any] | None,
    game=None,
    task=None,
    placement=None,
    user=None,
    anon_key=None,
    attempts=None,
    locale: str = 'ru',
    grid=None,
) -> dict[str, Any]:
    if not ui or not ui.get('is_complete'):
        return ui
    from games.puzzles.salad.rules import theme_from_text, words_keep_order

    number = getattr(placement, 'number', None)
    elapsed = elapsed_seconds_for(
        game=game, task=task, user=user, anon_key=anon_key, attempts=attempts,
    ) if ui.get('elapsed_label') else None
    payload = build_salad_share_payload(
        words=words,
        state=state,
        number=number,
        date_value=publish_date_for(game, number),
        elapsed_seconds=elapsed,
        locale=locale,
        theme=theme_from_text(getattr(task, 'theme', None)),
        author=_task_author(task),
        grid=grid,
        keep_order=words_keep_order(task),
    )
    ui['share_card'] = payload
    ui['share_card_json'] = dumps_payload(payload)
    return ui
