"""Порошки: стишок из четырёх строк, последнюю (два слога) угадывает игрок.

Порошок — четыре строки по 9, 8, 9 и 2 слога, без заглавных букв и знаков
препинания; вторая и четвёртая рифмуются. Игрок видит три строки и пишет
четвёртую. Проверка — чекер ``puzzlehunt``: ответ задания, другие правильные
ответы и «почти»-ответы с «Продолжайте!».

Порошки часто чужие, поэтому у каждого дня есть автор: свой (автор раздела
по умолчанию, отметка «Мой порошок») или внешний — имя и ссылка на
источник. Ссылку игрок видит только после решения: на странице источника
порошок целиком, с ответом.

Данные дня лежат в ``Task.tags``: строки (``LINES_TAG``), ссылка на источник
(``SOURCE_TAG``), проверка двух слогов (``SYLLABLE_CHECK_TAG``); автор — в
общем ``tags['author']`` консоли простых игр.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from django.utils.html import escape

from games.daily.page.section import POROSHKI_SCHEDULE

POROSHKI_GAME_ID = POROSHKI_SCHEDULE.game_id
POROSHKI_PUBLISH_START_TAG = POROSHKI_SCHEDULE.publish_start_tag

LINES_TAG = 'poroshok_lines'
SOURCE_TAG = 'source_url'
SYLLABLE_CHECK_TAG = 'poroshok_syllable_check'
AUTHOR_TAG = 'author'
# Порошок предложил сам игрок: автор подписан, источник не нужен.
PLAYER_TAG = 'poroshok_player'

POEM_LINES = 3
SYLLABLES = 2
VOWELS = 'аеёиоуыэюя'
# Размер порошка: слоги в каждой из четырёх строк.
LINE_SYLLABLES = (9, 8, 9, SYLLABLES)

# Порошок стоит 4 балла, как криптик; подсказки по −1: две обычные, затем буквы со второй
# (games.gameplay.letter_hints), даже когда баллов уже не осталось. «Сдаться» снимает всё.
POROSHKI_POINTS = 4
HINT_PENALTY = 1
# desc — ключ строки Hint (games.daily.bulb_hints).
HINT_DESCS = ('сколько букв', 'первая буква')
HINT_BUTTONS = ('Сколько букв в последней строке', 'Первая буква')
HINT_TITLES = ('Подсказка', 'Подсказки')

# Последняя строка бывает и латиницей («ok», «my love»): буквы обоих алфавитов.
_LETTER_RE = re.compile(r'[a-zа-яё]', re.I)
_WORD_RE = re.compile(r'[a-zа-яё]+', re.I)
_LATIN_RE = re.compile(r'[a-z]', re.I)
_CYRILLIC_RE = re.compile(r'[а-яё]', re.I)


class PoroshokError(Exception):
    """Порошок нельзя сохранить: текст показывается редактору."""


# --- текст -------------------------------------------------------------------

def clean_line(text) -> str:
    return ' '.join(str(text or '').split())


def split_lines(raw) -> list[str]:
    """Непустые строки поля «Первые три строки»."""
    return [clean_line(line) for line in str(raw or '').replace('\r', '').split('\n') if clean_line(line)]


def syllable_count(text) -> int:
    """Слоги по гласным, как их считает и страница перед отправкой."""
    return sum(1 for ch in str(text or '').lower() if ch in VOWELS)


def has_latin(text) -> bool:
    return bool(_LATIN_RE.search(str(text or '')))


def syllable_rule_applies(answer) -> bool:
    """Два слога считаем по русским гласным; концовку с латиницей не проверяем.

    По гласным английские слоги не сосчитать («love» — один слог, две гласные).
    """
    return not has_latin(answer)


def answer_script(answer) -> str:
    """Алфавит клеток ответа (answer_mask.js): cyrillic, latin или mixed."""
    text = str(answer or '')
    latin, cyrillic = has_latin(text), bool(_CYRILLIC_RE.search(text))
    if latin and cyrillic:
        return 'mixed'
    return 'latin' if latin else 'cyrillic'


def letter_groups(answer) -> list[int]:
    """«я из» → [1, 2], «врачи» → [5]."""
    return [len(word) for word in _WORD_RE.findall(str(answer or ''))]


def mask_format(answer) -> str:
    """«я из» → «# ##», «кое-как» → «###-###»: клетки в поле ответа после первой подсказки.

    Между словами пробел, внутри слова дефис: как маска Криптика.
    """
    text = str(answer or '')
    out, end = '', 0
    for match in _WORD_RE.finditer(text):
        if out:
            out += '-' if '-' in text[end:match.start()] else ' '
        out += '#' * len(match.group(0))
        end = match.end()
    return out


def mask_cells(answer) -> str:
    """«кое-как» → «◼◼◼-◼◼◼»: форма последней строки в тексте подсказки."""
    return mask_format(answer).replace('#', '◼')


def _fits_mask(answer, mask_answer) -> bool:
    """Можно ли набрать ``answer`` в клетках для ``mask_answer``."""
    groups, cells = letter_groups(answer), letter_groups(mask_answer)
    if not groups or len(groups) > len(cells):
        return False
    last = len(groups) - 1
    return groups[:last] == cells[:last] and groups[last] <= cells[last]


def source_label(url) -> str:
    """«https://www.poetory.ru/123» → «poetory.ru», «https://t.me/igraporoshki/9» → «t.me/igraporoshki»."""
    parsed = urlparse(str(url or '').strip())
    host = (parsed.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    if host == 't.me':
        channel = [part for part in parsed.path.split('/') if part][:1]
        return '/'.join([host, *channel])
    return host


def source_url_error(url) -> str | None:
    parsed = urlparse(str(url or '').strip())
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or '.' not in parsed.hostname:
        return 'Ссылка на источник — адрес страницы, начиная с https://'
    return None


def poem_html(lines) -> str:
    """Три строки дня в ``Task.text``: их же видят пост в канале, архив и /support."""
    return '<div class="poroshok-poem">{}</div>'.format(''.join(
        '<p class="poroshok-poem__line">{}</p>'.format(escape(line)) for line in lines
    ))


def solved_poem_html(lines, answer) -> str:
    """Стих с последней строкой, как после решения: предпросмотр автору и редактору."""
    return '<div class="poroshok">{}{}</div>'.format(
        ''.join('<p class="poroshok__line">{}</p>'.format(escape(line)) for line in lines),
        '<p class="poroshok__line poroshok__line--answer">{}</p>'.format(escape(answer)) if answer else '',
    )


def form_notes(lines, answer) -> list[str]:
    """Чем стих отличается от порошка: размер, заглавные, знаки. Советы, а не запреты."""
    notes = []
    for number, (line, wanted) in enumerate(zip(lines, LINE_SYLLABLES[:POEM_LINES]), start=1):
        count = syllable_count(line)
        if count != wanted:
            notes.append('Гласных в строке {}: {}, а в порошке обычно {}'.format(number, count, wanted))
    text = ' '.join([*lines, answer])
    if text != text.lower():
        notes.append('В порошках обычно нет заглавных букв')
    if re.search(r'[.,!?;:…«»"()]|(?:^|\s)[—–-](?:\s|$)', text):
        notes.append('В порошках обычно нет знаков препинания')
    return notes


def task_lines(task) -> list[str]:
    return split_lines((getattr(task, 'tags', None) or {}).get(LINES_TAG))


def syllable_check_on(task) -> bool:
    return (getattr(task, 'tags', None) or {}).get(SYLLABLE_CHECK_TAG) is not False


# --- автор -------------------------------------------------------------------

def attribution_error(*, own: bool, author: str, source_url: str, player: bool = False) -> str | None:
    """Свой порошок — без чужого автора; чужой — с автором и ссылкой на источник.

    ``player`` — автор сам предложил порошок на сайте: ссылка не обязательна.
    """
    author = clean_line(author)
    source_url = str(source_url or '').strip()
    if own:
        if author:
            return 'Отмечено «Мой порошок», а в поле «Автор» стоит {}: оставьте что-то одно'.format(author)
        return source_url_error(source_url) if source_url else None
    if not author:
        return 'Укажите автора порошка или отметьте «Мой порошок»'
    if not source_url:
        if player:
            return None
        return 'У чужого порошка нужна ссылка на источник'
    return source_url_error(source_url)


# --- подсказки ---------------------------------------------------------------

def _letters_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return 'буква'
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return 'буквы'
    return 'букв'


def _words_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return 'слово'
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return 'слова'
    return 'слов'


def letters_hint_text(answer) -> str:
    """«5 букв», «2 слова, 1 и 2 буквы», «3 слова, 3, 1 и 3 буквы».

    Слова — через пробел: «кое-как» одно слово из 6 букв, дефис видно в маске.
    """
    words = [sum(map(len, _WORD_RE.findall(word))) for word in str(answer or '').split()]
    words = [n for n in words if n]
    if not words:
        return ''
    if len(words) == 1:
        return '{} {}'.format(words[0], _letters_word(words[0]))
    counts = [str(n) for n in words]
    return '{} {}, {} и {} {}'.format(
        len(words), _words_word(len(words)), ', '.join(counts[:-1]), counts[-1], _letters_word(words[-1]),
    )


def first_letter(answer) -> str:
    match = _LETTER_RE.search(str(answer or ''))
    return match.group(0).upper() if match else ''


def hint_htmls(task) -> list[str] | None:
    """Тексты 💡 и 💡💡: сколько букв и где пробелы и дефисы (и клетки в поле), затем первая буква."""
    answer = getattr(task, 'answer', '') or ''
    letters = letters_hint_text(answer)
    first = first_letter(answer)
    if not letters or not first:
        return None
    script = {'latin': ', латиницей', 'mixed': ', латиницей и кириллицей'}.get(answer_script(answer), '')
    return [
        '<p class="poroshok-hint">В последней строке {}{}: <span class="poroshok-hint__mask">{}</span></p>'.format(
            escape(letters), script, escape(mask_cells(answer)),
        ),
        '<p class="poroshok-hint">Первая буква — <b>{}</b>.</p>'.format(escape(first)),
    ]


def letters_html(task, taken) -> str:
    """Буквы после первой, открытые подсказками: «2-я буква — С.»"""
    from games.gameplay.letter_hints import answer_letters, letter_hints, letter_position

    letters = answer_letters(getattr(task, 'answer', ''))
    positions = [letter_position(hint) for hint in letter_hints(task) if hint.number in taken]
    return ''.join(
        '<p class="poroshok-hint">{}-я буква — <b>{}</b>.</p>'.format(position, escape(letters[position - 1]))
        for position in positions if position <= len(letters)
    )


def sync_poroshok_hints(task) -> None:
    """Строки ``Hint`` по −1: сколько букв, первая буква, затем вторая и дальше.

    Каждая открывается после предыдущей; последнюю букву не продаём, «Сдаться» не трогаем.
    """
    from games.gameplay.give_up import GIVE_UP_DESC
    from games.gameplay.letter_hints import is_letter_hint, sync_letter_hints
    from games.models import Hint

    rows = list(Hint.objects.filter(task=task).exclude(desc=GIVE_UP_DESC).order_by('pk'))
    htmls = hint_htmls(task)
    if htmls is None:
        for hint in rows:
            hint.delete()
        return
    # Буквы со второй ведёт sync_letter_hints.
    rows = [hint for hint in rows if not is_letter_hint(hint)]
    by_desc = {}
    for hint in rows:
        by_desc.setdefault(hint.desc, hint)
    saved = []
    for index, (desc, html) in enumerate(zip(HINT_DESCS, htmls), start=1):
        number = str(index)
        hint = by_desc.pop(desc, None) or Hint(task=task)
        if (hint.pk is None or hint.number != number or hint.text != html
                or hint.points_penalty != HINT_PENALTY):
            hint.desc, hint.number, hint.text, hint.points_penalty = desc, number, html, HINT_PENALTY
            hint.save()
        saved.append(hint)
    kept = {hint.pk for hint in saved}
    for hint in rows:
        if hint.pk not in kept:
            hint.delete()
    for previous, hint in zip(saved, saved[1:]):
        if set(hint.required_hints.values_list('pk', flat=True)) != {previous.pk}:
            hint.required_hints.set([previous])
    sync_letter_hints(task, penalty=HINT_PENALTY, first=2, after=saved[-1])


def _taken_descs(task, info) -> set[str]:
    from games.gameplay.give_up import taken_hint_numbers

    taken = set(taken_hint_numbers(info))
    return {hint.desc for hint in task.get_hints() if hint.number in taken}


def answer_mask(task, info=None) -> dict | None:
    """Клетки букв в поле ответа — после первой подсказки (``collect_answer_masks``).

    Открытые буквы, первая тоже, стоят на своих местах.
    """
    taken = _taken_descs(task, info) if info is not None else set()
    if HINT_DESCS[0] not in taken:
        return None
    from games.gameplay.answer_suggestions import other_accepted_answers

    answer = getattr(task, 'answer', '') or ''
    # Another accepted ending does not fit the cells: keep the plain field.
    if not all(_fits_mask(other, answer) for other in other_accepted_answers(task)):
        return None
    fmt = mask_format(answer)
    if not fmt:
        return None
    from games.gameplay.letter_hints import opened_letters

    letters = opened_letters(task, info) or (first_letter(answer) if HINT_DESCS[1] in taken else '')
    return {'format': fmt, 'script': answer_script(answer), 'letters': letters}


# --- страница дня ------------------------------------------------------------

def author_byline(task, *, viewer=None) -> dict:
    """``{'name', 'url'}``: внешний автор из тега, иначе авторы дня с сайта.

    Игрок, предложивший порошок, подписан тегом, а ссылка ведёт на его страницу.
    """
    tags = getattr(task, 'tags', None) or {}
    name = clean_line(tags.get(AUTHOR_TAG))
    if name and not tags.get(PLAYER_TAG):
        return {'name': name, 'url': ''}
    from games.club.offers.profiles import profile_display_name
    from games.community.visibility import player_urls_for_users

    group = getattr(task, 'task_group', None)
    profiles = list(group.authors.select_related('user')) if group is not None else []
    if not profiles:
        return {'name': name, 'url': ''}
    urls = player_urls_for_users([profile.user_id for profile in profiles], viewer=viewer)
    first = profiles[0]
    return {
        'name': name or ', '.join(filter(None, (profile_display_name(p) for p in profiles))),
        'url': urls.get(first.user_id, '') if len(profiles) == 1 else '',
    }


def prepare_board(*, task, attempts_info=None, user=None, **_kwargs) -> dict:
    """Стих для страницы дня (``task-default.html``); ответ и источник — после решения."""
    from games.gameplay.answer_suggestions import other_accepted_answers

    tags = getattr(task, 'tags', None) or {}
    solved = attempts_info is not None and attempts_info.is_solved()
    source_url = str(tags.get(SOURCE_TAG) or '').strip()
    return {
        'poem': True,
        'lines': task_lines(task),
        'syllable_check': syllable_check_on(task),
        'solved': solved,
        'answer': (getattr(task, 'answer', '') or '') if solved else '',
        # Other endings accepted later, players' ones too: shown once solved.
        'also_accepted': other_accepted_answers(task) if solved else [],
        'source_url': source_url if solved else '',
        'source_label': source_label(source_url) if solved and source_url else '',
        'author': author_byline(task, viewer=user),
    }
