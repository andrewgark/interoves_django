"""Разделы консоли для простых ежедневных игр: адвент-календарь и криптики."""

from __future__ import annotations

import re

from django.utils.html import escape

from games.console.games.simple_daily import (
    AUTHOR_FIELD,
    DayField,
    SimpleDailyConsole,
    SimpleDailyError,
    SimpleDailySection,
    TaskContent,
)
from games.console.http.constants import ADVENT_CONSOLE_GROUP, CRYPTIC_CONSOLE_GROUP, POROSHKI_CONSOLE_GROUP
from games.daily.catalog.cryptic import (
    PREVIEW_FIELDS,
    answer_error,
    cryptic_editor_preview,
    enumeration_for,
    task_enumeration,
)
from games.daily.page.section import ADVENT_SCHEDULE, CRYPTIC_SCHEDULE, POROSHKI_SCHEDULE
from games.puzzles.cryptic.explain import TAG_ABOUT, ExplainError, tags_for, validate as validate_explanation
from games.puzzles.cryptic.hints import CRYPTIC_POINTS, sync_cryptic_hints

# Authors recorded on every new day: advent tasks are Ира Броварь's (prod
# user 16), cryptics are the site author's (Андрей Гаркавый, user 1).
IRA_BROVAR_USER_ID = 16
DAILY_DEFAULT_AUTHOR_USER_ID = 1
# Задание адвента стоит 10 баллов: подсказкам есть из чего снимать.
ADVENT_POINTS = 10

# --- Адвент-календарь: HTML-условие, ответы и промежуточные ответы -------------


def _lines(raw) -> list[str]:
    return [line.strip() for line in str(raw or '').replace('\r', '').split('\n') if line.strip()]


def _advent_to_task(fields: dict[str, str]) -> TaskContent:
    answers = _lines(fields.get('answers'))
    if not answers:
        raise SimpleDailyError('Нужен хотя бы один принимаемый ответ')
    keep_going = [line.lstrip('?').strip() for line in _lines(fields.get('keep_going'))]
    checker_data = '\n'.join(answers + ['? ' + line for line in keep_going if line])
    return TaskContent(
        text=str(fields.get('text') or ''),
        checker_data=checker_data,
        answer=str(fields.get('answer') or '').strip() or answers[0],
        answer_comment=str(fields.get('answer_comment') or '').strip(),
    )


def _advent_from_task(task) -> dict[str, str]:
    answers, keep_going = [], []
    for line in _lines(task.checker_data):
        if line.startswith('?'):
            keep_going.append(line[1:].strip())
        else:
            answers.append(line)
    shown = (task.answer or '').strip()
    return {
        'text': task.text or '',
        'answers': '\n'.join(answers),
        'keep_going': '\n'.join(keep_going),
        'answer': '' if answers and shown == answers[0] else shown,
        'answer_comment': task.answer_comment or '',
    }


def _advent_summary(task) -> str:
    answers = [line for line in _lines(task.checker_data) if not line.startswith('?')]
    line = 'Ответ: {}'.format(answers[0]) if answers else ''
    usage = _solver_usage(task)
    return '{}. {}'.format(line, usage) if line and usage else line or usage


ADVENT_SECTION = SimpleDailySection(
    game_id=ADVENT_SCHEDULE.game_id,
    schedule=ADVENT_SCHEDULE,
    console_group=ADVENT_CONSOLE_GROUP,
    title='New Year Hunt',
    default_author_user_id=IRA_BROVAR_USER_ID,
    placeholder={'text': '<p>Заглушка: замените текст дня.</p>', 'answers': 'ЗАГЛУШКА'},
    default_author_label='Ира Броварь',
    checker_id='puzzlehunt',
    day_name='День {n}',
    lead=(
        'Одно задание в день. День №N выходит в полночь по Москве: первый день + (N−1) дней. '
        'Вышедшие дни зафиксированы: их нельзя переставлять или удалять, но текст и ответы '
        'можно поправить.'
    ),
    fields=(
        DayField('text', 'Условие (HTML)', kind='html', rows=10, media=True),
        DayField(
            'answers', 'Принимаемые ответы, каждый с новой строки', kind='textarea',
            required=True, hint='Регистр, пробелы и знаки препинания при проверке не важны.',
        ),
        DayField(
            'keep_going', 'Промежуточные ответы, каждый с новой строки', kind='textarea',
            hint=(
                'На них игрок увидит «Продолжайте!». Свой текст можно написать после «=>»: '
                'полпути => Вы на верном пути, осталось одно слово'
            ),
        ),
        DayField(
            'answer', 'Ответ, который покажем после решения', placeholder='Первый из принимаемых, если пусто',
        ),
        DayField('answer_comment', 'Комментарий к ответу (HTML)', kind='textarea', media=True),
    ),
    to_task=_advent_to_task,
    from_task=_advent_from_task,
    summary=_advent_summary,
    day_points=ADVENT_POINTS,
    manual_hints=True,
    hint_default_penalty='2',
)

# --- Криптики: подсказка, ответ и маска ответа -------------------------------


def _cryptic_to_task(fields: dict[str, str]) -> TaskContent:
    clue = str(fields.get('clue') or '').strip()
    answer = str(fields.get('answer') or '').strip()
    if not clue:
        raise SimpleDailyError('Нужна подсказка')
    if not answer:
        raise SimpleDailyError('Нужен ответ')
    error = answer_error(answer, fields.get('enumeration'))
    if error:
        raise SimpleDailyError(error)
    enumeration = str(fields.get('enumeration') or '').strip() or enumeration_for(answer)
    markup = str(fields.get('markup') or '').strip()
    formula = str(fields.get('formula') or '').strip()
    try:
        validate_explanation(clue=clue, answer=answer, markup=markup, formula=formula)
    except ExplainError as exc:
        raise SimpleDailyError(str(exc)) from exc
    text = (
        '<p class="cryptic-clue">{clue} '
        '<span class="cryptic-clue__len" data-cryptic-enum="{enum}">({enum})</span></p>'
    ).format(clue=escape(clue), enum=escape(enumeration))
    return TaskContent(
        text=text,
        checker_data=answer,
        answer=answer,
        answer_comment=str(fields.get('explanation') or '').strip(),
        tags={
            'cryptic_clue': clue,
            'cryptic_enumeration': enumeration,
            'cryptic_markup': markup,
            'cryptic_formula': formula,
        },
    )


def _cryptic_from_task(task) -> dict[str, str]:
    tags = task.tags or {}
    answer = (task.answer or task.checker_data or '').strip()
    enumeration = str(tags.get('cryptic_enumeration') or '')
    return {
        'clue': str(tags.get('cryptic_clue') or ''),
        'answer': answer,
        'enumeration': '' if enumeration == enumeration_for(answer) else enumeration,
        'markup': str(tags.get('cryptic_markup') or ''),
        'formula': str(tags.get('cryptic_formula') or ''),
        'explanation': task.answer_comment or '',
    }


def _cryptic_preview(fields: dict[str, str]) -> dict:
    return cryptic_editor_preview(**{key: fields.get(key) for key in PREVIEW_FIELDS})


def _cryptic_summary(task) -> str:
    answer = (task.answer or '').strip()
    if not answer:
        return ''
    line = 'Ответ: {} ({})'.format(answer, task_enumeration(task))
    hints = _cryptic_hint_usage(task)
    return '{}. {}'.format(line, hints) if hints else line


def _cryptic_tags(task) -> list[dict[str, str]]:
    tags = task.tags or {}
    names = tags_for(
        clue=str(tags.get('cryptic_clue') or ''), answer=task.answer or '',
        markup=str(tags.get('cryptic_markup') or ''), formula=str(tags.get('cryptic_formula') or ''),
    )
    return [{'name': name, 'about': TAG_ABOUT.get(name, '')} for name in names]


def _cryptic_hint_usage(task) -> str:
    """«Решили 40, с 💡 12, с 💡💡 5, с 💡💡💡 2, сдались 3»: сколько решивших брали подсказки до решения."""
    return _solver_usage(task, hint_levels=('1', '2', '3'))


def _solver_usage(task, hint_levels=()) -> str:
    """«Решили N[, с 💡 …], сдались M»; сдавшиеся (games.gameplay.give_up) среди решивших."""
    from games.gameplay.give_up import GIVE_UP_HINT_NUMBER
    from games.gameplay.letter_hints import is_letter_number
    from games.models import Attempt, HintAttempt

    actor = ('team_id', 'user_id', 'anon_key')
    solvers = set(
        Attempt.manager.filter(task=task, status='Ok', skip=False, replay_slot__isnull=True)
        .values_list(*actor).distinct()
    )
    if not solvers:
        return ''
    taken: dict[str, set] = {}
    for *key, number in (
        HintAttempt.objects.filter(hint__task=task, is_real_request=True, replay_slot__isnull=True)
        .values_list(*actor, 'hint__number').distinct()
    ):
        if tuple(key) in solvers:
            taken.setdefault(number, set()).add(tuple(key))
    parts = ['Решили {}'.format(len(solvers))]
    for level, number in enumerate(hint_levels, start=1):
        parts.append('с {} {}'.format('💡' * level, len(taken.get(number, ()))))
    letters = set().union(*(keys for number, keys in taken.items() if is_letter_number(number)))
    if letters:
        parts.append('с буквами {}'.format(len(letters)))
    parts.append('сдались {}'.format(len(taken.get(GIVE_UP_HINT_NUMBER, ()))))
    return ', '.join(parts)


CRYPTIC_SECTION = SimpleDailySection(
    game_id=CRYPTIC_SCHEDULE.game_id,
    schedule=CRYPTIC_SCHEDULE,
    console_group=CRYPTIC_CONSOLE_GROUP,
    title='Криптики',
    default_author_user_id=DAILY_DEFAULT_AUTHOR_USER_ID,
    default_author_label='Андрей Гаркавый',
    placeholder={'clue': 'Заглушка: замените подсказку', 'answer': 'ЗАГЛУШКА'},
    checker_id='equals_with_possible_spaces',
    day_name='Криптик {n}',
    lead=(
        'Один криптик в день. Криптик №N выходит в полночь по Москве: первый день + (N−1) дней. '
        'Пока первый день не задан, раздел на сайте показывает «Скоро!». '
        'Вышедшие криптики нельзя переставлять или удалять, но править можно.'
    ),
    fields=(
        DayField(
            'clue', 'Подсказка', kind='textarea', rows=3, required=True,
            hint='Маску ответа в скобках допишем сами.',
        ),
        DayField(
            'answer', 'Ответ', required=True,
            hint='Регистр, пробелы и знаки препинания при проверке не важны.',
        ),
        DayField(
            'enumeration', 'Маска ответа', placeholder='Посчитаем по ответу, если пусто',
            hint='Например 6, 3-4 или 5, 4.',
        ),
        DayField(
            'markup', 'Разбор: разметка', kind='textarea', rows=2, mono=True,
            placeholder='*Пьяный* (мужчина же) | {сокровище}',
        ),
        DayField(
            'formula', 'Разбор: формула', mono=True, placeholder='анаг[Пьяный](МУЖЧИНА ЖЕ)',
            hint=(
                'Разбор и теги покажем после решения, а до решения — три подсказки по −1 баллу из {}: '
                'теги, черта с определением, затем вся разметка. Пустой разбор можно (тогда без подсказок), '
                'заполненный должен сходиться.'
            ).format(CRYPTIC_POINTS),
        ),
        DayField('explanation', 'Комментарий под разбором (HTML)', kind='textarea'),
    ),
    to_task=_cryptic_to_task,
    from_task=_cryptic_from_task,
    summary=_cryptic_summary,
    preview=_cryptic_preview,
    preview_title='Так увидят разбор',
    help_template='site/_cryptic_explain_help.html',
    help_label='Как записывать разбор',
    offers_module='games.club.offers.cryptic',
    offers_noun='криптик',
    day_points=CRYPTIC_POINTS,
    after_save=sync_cryptic_hints,
    row_tags=_cryptic_tags,
)

# --- Порошки: три строки, ответ, автор и источник ------------------------------

POROSHOK_OWN_TAG = 'poroshok_own'
# Не в форме: стоит у порошков игроков (games.club.offers.poroshki) и переживает правку дня.
POROSHOK_PLAYER_FIELD = 'player'
_BULK_NUMBER_RE = re.compile(r'^(\d+)\t(.*)$')
_URL_RE = re.compile(r'^https?://\S+$', re.I)


def _flag(fields, key) -> bool:
    return str(fields.get(key) or '').strip() in ('1', 'true', 'on')


def _poroshok_to_task(fields: dict[str, str]) -> TaskContent:
    from games.daily.catalog import poroshki as P

    lines = P.split_lines(fields.get('lines'))
    if len(lines) != P.POEM_LINES:
        raise SimpleDailyError('Нужно ровно три строки, а их {}'.format(len(lines)))
    answer = P.clean_line(fields.get('answer'))
    if not answer:
        raise SimpleDailyError('Нужна последняя строка')
    syllable_check = _flag(fields, 'syllable_check')
    split = P.answer_parts(answer).split
    error = P.split_answer_error(answer, syllable_check=syllable_check)
    if error:
        raise SimpleDailyError(error)
    if not split and syllable_check and P.syllable_rule_applies(answer) and P.syllable_count(answer) != P.SYLLABLES:
        raise SimpleDailyError(
            'В «{}» гласных {}, а не две: поправьте ответ или выключите проверку двух слогов'.format(
                answer, P.syllable_count(answer),
            )
        )
    own = _flag(fields, 'own')
    source_url = str(fields.get('source_url') or '').strip()
    player = _flag(fields, POROSHOK_PLAYER_FIELD) and not own
    error = P.attribution_error(
        own=own, author=fields.get(AUTHOR_FIELD) or '', source_url=source_url, player=player,
    )
    if error:
        raise SimpleDailyError(error)
    alternates = [P.clean_line(line) for line in _lines(fields.get('answers'))]
    keep_going = [line.lstrip('?').strip() for line in _lines(fields.get('keep_going'))]
    checker_data = '\n'.join([answer, *[a for a in alternates if a], *['? ' + k for k in keep_going if k]])
    return TaskContent(
        text=P.poem_html(lines, answer),
        checker_data=checker_data,
        answer=answer,
        answer_comment=str(fields.get('answer_comment') or '').strip(),
        tags={
            P.LINES_TAG: '\n'.join(lines),
            P.SOURCE_TAG: source_url,
            P.SYLLABLE_CHECK_TAG: syllable_check,
            POROSHOK_OWN_TAG: own,
            P.PLAYER_TAG: player,
        },
    )


def _poroshok_from_task(task) -> dict[str, str]:
    from games.daily.catalog import poroshki as P

    tags = task.tags or {}
    answer = (task.answer or '').strip()
    answers, keep_going = [], []
    for line in _lines(task.checker_data):
        if line.startswith('?'):
            keep_going.append(line[1:].strip())
        elif line != answer:
            answers.append(line)
    return {
        'lines': '\n'.join(P.task_lines(task)),
        'answer': answer,
        'answers': '\n'.join(answers),
        'keep_going': '\n'.join(keep_going),
        'syllable_check': '1' if P.syllable_check_on(task) else '',
        'own': '1' if tags.get(POROSHOK_OWN_TAG) else '',
        POROSHOK_PLAYER_FIELD: '1' if tags.get(P.PLAYER_TAG) else '',
        'source_url': str(tags.get(P.SOURCE_TAG) or ''),
        'answer_comment': task.answer_comment or '',
    }


def _poroshok_summary(task) -> str:
    answer = (task.answer or '').strip()
    if not answer:
        return ''
    parts = ['Ответ: {}'.format(answer)]
    usage = _solver_usage(task, hint_levels=('1', '2'))
    return '. '.join(parts + ([usage] if usage else []))


def _poroshok_tags(task) -> list[dict[str, str]]:
    from games.daily.catalog import poroshki as P

    if P.syllable_check_on(task):
        return []
    return [{'name': 'без проверки слогов', 'about': 'Страница не проверяет, что в ответе два слога'}]


def _poroshok_preview(fields: dict[str, str]) -> dict:
    """Стих, как его увидит игрок, и что мешает сохранить день."""
    from games.daily.catalog import poroshki as P

    lines = P.split_lines(fields.get('lines'))
    answer = P.clean_line(fields.get('answer'))
    html = P.solved_poem_html(lines, answer)
    try:
        _poroshok_to_task(fields)
        problems = []
    except SimpleDailyError as exc:
        problems = [str(exc)]
    return {'html': html, 'problems': problems}


def parse_poroshki_bulk(text: str) -> list[dict[str, str]]:
    """Порошки из таблицы: на каждый 4 строки, «© автор» и ссылка на источник.

    Строки, скопированные из таблицы с номером в первом столбце («1⇥я думал…»),
    собираются по номеру; без номеров порошки разделяет пустая строка.
    """
    blocks: list[list[str]] = []
    current_number = None
    for raw in str(text or '').replace('\r', '').split('\n'):
        line = raw.strip()
        match = _BULK_NUMBER_RE.match(raw.strip('\n'))
        if match:
            number, line = match.group(1), match.group(2).strip()
            if number != current_number:
                blocks.append([])
                current_number = number
            if line:
                blocks[-1].append(line)
            continue
        if not line:
            current_number = None
            if blocks and blocks[-1]:
                blocks.append([])
            continue
        if not blocks:
            blocks.append([])
        blocks[-1].append(line)
    days = []
    for index, block in enumerate([b for b in blocks if b], start=1):
        poem = [line for line in block if not line.startswith('©') and not _URL_RE.match(line)]
        authors = [line.lstrip('©').strip() for line in block if line.startswith('©')]
        urls = [line for line in block if _URL_RE.match(line)]
        if len(poem) != 4:
            raise SimpleDailyError('Блок {} («{}»): нужно 4 строки стиха, а их {}'.format(
                index, (poem or block)[0], len(poem),
            ))
        if len(authors) != 1 or len(urls) != 1:
            raise SimpleDailyError('Блок {} («{}»): нужна одна строка «© автор» и одна ссылка'.format(
                index, poem[0],
            ))
        days.append({
            'lines': '\n'.join(poem[:3]),
            'answer': poem[3],
            AUTHOR_FIELD: authors[0],
            'source_url': urls[0],
            'syllable_check': '1',
            'own': '',
        })
    return days


def _sync_poroshok_hints(task) -> None:
    from games.daily.catalog.poroshki import sync_poroshok_hints

    sync_poroshok_hints(task)


def _poroshki_points() -> int:
    from games.daily.catalog.poroshki import POROSHKI_POINTS

    return POROSHKI_POINTS


POROSHKI_SECTION = SimpleDailySection(
    game_id=POROSHKI_SCHEDULE.game_id,
    schedule=POROSHKI_SCHEDULE,
    console_group=POROSHKI_CONSOLE_GROUP,
    title='Порошки',
    default_author_user_id=DAILY_DEFAULT_AUTHOR_USER_ID,
    default_author_label='Андрей Гаркавый',
    placeholder={
        'lines': 'заглушка\nзаглушка\nзаглушка', 'answer': 'ЗАГЛУШКА', 'own': '1', 'syllable_check': '',
    },
    checker_id='puzzlehunt',
    day_name='Порошок {n}',
    lead=(
        'Один порошок в день. Порошок №N выходит в полночь по Москве: первый день + (N−1) дней, '
        'пост в канале — в 13:30 по Еревану. У каждого дня есть автор: свой («Мой порошок») '
        'или чужой — имя и ссылка на источник; ссылку игрок увидит только после решения. '
        'Вышедшие порошки нельзя переставлять или удалять, но править можно.'
    ),
    fields=(
        DayField('lines', 'Первые три строки', kind='textarea', rows=3, required=True,
                 hint='Как в оригинале: без заглавных букв и знаков препинания.'),
        DayField('answer', 'Последняя строка (ответ)', required=True,
                 hint=(
                     'Регистр, пробелы, знаки и ё/е при проверке не важны. Если ответ начинается в третьей строке, '
                     'оставьте в ней только видимую часть, а здесь напишите обе части через косую черту: '
                     '«орфоэ / пия», с середины слова — «-фоэ / пия».'
                 )),
        DayField('answers', 'Другие правильные ответы, каждый с новой строки', kind='textarea', rows=2),
        DayField(
            'keep_going', 'Почти-ответы, каждый с новой строки', kind='textarea', rows=2,
            hint=(
                'Попытка не засчитается, игрок увидит «Продолжайте!» или свой текст после «=>»: '
                'спортзале => Почти, только в другом падеже'
            ),
        ),
        DayField(
            'syllable_check', 'Проверять, что в ответе два слога', kind='checkbox',
            hint=(
                'Страница считает гласные до отправки и не тратит попытку на ответ не из двух слогов. '
                'Выключите, если в записи ответа гласных не столько, сколько слогов.'
            ),
        ),
        DayField('own', 'Мой порошок (автор — Андрей Гаркавый)', kind='checkbox'),
        # The shared author field, placed next to the source (SimpleDailyConsole.day_fields).
        DayField(
            AUTHOR_FIELD, 'Автор, если порошок не ваш', placeholder='H_N muzz Бартос',
            hint='Как подписан в источнике. Покажем «© автор» под порошком.',
        ),
        DayField(
            'source_url', 'Ссылка на источник', placeholder='https://poetory.ru/…',
            hint='Обязательна у чужого порошка. Игрок увидит её после решения.',
        ),
        DayField('answer_comment', 'Комментарий после решения (HTML)', kind='textarea', rows=2),
    ),
    to_task=_poroshok_to_task,
    from_task=_poroshok_from_task,
    summary=_poroshok_summary,
    preview=_poroshok_preview,
    preview_title='Так увидят порошок после решения',
    day_points=_poroshki_points(),
    after_save=_sync_poroshok_hints,
    row_tags=_poroshok_tags,
    offers_module='games.club.offers.poroshki',
    offers_noun='порошок',
    parse_bulk=parse_poroshki_bulk,
    bulk_help=(
        'Скопируйте строки из таблицы: номер в первом столбце, затем четыре строки порошка, '
        '«© автор» и ссылка. Без номеров порошки разделяйте пустой строкой. '
        'Дни встанут в конец расписания.'
    ),
)

SECTIONS: dict[str, SimpleDailySection] = {
    ADVENT_SECTION.game_id: ADVENT_SECTION,
    CRYPTIC_SECTION.game_id: CRYPTIC_SECTION,
    POROSHKI_SECTION.game_id: POROSHKI_SECTION,
}


def console_for(game_id: str) -> SimpleDailyConsole:
    return SimpleDailyConsole(SECTIONS[game_id])
