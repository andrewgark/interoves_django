"""Theme audit of tomorrow's Word Salad, sent at 22:00 Yerevan.

One walk of the grid collects every word the player can trace. Jev is asked
whether a word fits the theme. Words already placed as an answer, a near-answer
or a rare find are not asked again, except the answers themselves: those are
the control, and an answer Jev rejects is the first thing the report shows.

The confidence cut is temporary. It stays until a bake-off on past salads
(their answers and SaladFindSuggestion labels) picks a real threshold. The
examples in the prompt are not from that set.
"""
from __future__ import annotations

import csv
import html
import logging
from dataclasses import dataclass, field
from pathlib import Path

from games.ops.reports.jev import JEV_MODEL, JEV_USD_PER_INPUT, digest, jev, require_key
from games.puzzles.core.norm_matcher import MORPH_ANALYZER
from games.puzzles.salad.rules import (
    normalize_word,
    parse_task_puzzle,
    theme_from_text,
    trace_words,
    word_trie,
)

logger = logging.getLogger('application')

REPORT_NAME = 'salad_theme'
# 22:00 Yerevan is 21:00 Moscow, three hours before the salad opens.
EVENING_HOUR_YEREVAN = 22
EVENING_MINUTE_YEREVAN = 0
# The client accepts a traced word of 3 letters. The dictionary file starts at 4.
TRACE_MIN_LENGTH = 3
MAX_USD = 1.0
# Temporary, until the bake-off. A «fits» below this is shown as borderline.
FITS_MIN_CONFIDENCE = 0.8
PROMPT = 'S1'
BATCH = 12
# A short state plus one line per word. Used only to stop before the cap.
TOKEN_FIXED = 220
TOKEN_PER_WORD = 50
LEVEL2_REASONS = frozenset({'no_frequency', 'short'})
NAME_TAGS = frozenset({'Name', 'Surn', 'Patr', 'Geox', 'Orgn', 'Trad'})
_TSV = Path(__file__).resolve().parent / 'salad_valid_words.tsv'

# Examples are invented. They must not be taken from past salads or from
# SaladFindSuggestion, because those rows are the bake-off set.
THEME_CRITERIA = {
    'fits': 'Прямо по теме. Для темы «столовые приборы» это вилка.',
    'borderline': 'На грани: можно спорить, по теме это или нет.',
    'not_theme': 'Настоящее слово, но к теме не относится. Для «столовых приборов» это стул.',
    'noise': 'Не слово: обрывок или случайные буквы.',
}
AFFIX_CRITERIA = {
    'fits': 'Устоявшееся слово современного языка. «сверх» + «звук» = сверхзвук.',
    'borderline': 'Сомнительно: редкое, окказиональное или спорное слово.',
    'not_theme': 'Так не говорят: это не слово.',
    'noise': 'Случайные буквы, на слово не похоже.',
}
VERDICT_LABEL = {
    'fits': 'да',
    'borderline': 'на грани',
    'not_theme': 'нет',
    'noise': 'мусор',
    'error': 'ошибка',
}


@dataclass
class ThemeCue:
    """How the theme reads a word the player traces.

    A prefix theme «Анти…» stores the tail on the grid (ГЕН) and means антиген.
    A suffix theme «…ход» stores the head (ЛУНО) and means луноход.
    Anything with a space, including «Поднять ...», is an ordinary theme.
    """

    kind: str
    theme: str
    fragment: str


@dataclass
class Traced:
    word: str
    level: int
    frequency: int | None
    lexical: str
    category: str = ''
    verdict: str = ''
    confidence: float = 0.0
    asked: bool = False


@dataclass
class Audit:
    cue: ThemeCue
    rows: list[Traced] = field(default_factory=list)
    unchecked: int = 0
    jev_calls: int = 0
    jev_usd: float = 0.0
    notes: list[str] = field(default_factory=list)


def theme_cue(theme: str) -> ThemeCue:
    """Classify a theme. One token ending in an ellipsis is a prefix; one starting, a suffix."""
    text = ' '.join((theme_from_text(theme) or theme or '').split())
    if text and ' ' not in text:
        if text.endswith('…') or text.endswith('...'):
            fragment = normalize_word(text[:-1] if text.endswith('…') else text[:-3])
            if fragment:
                return ThemeCue('prefix', text, fragment)
        elif text.startswith('…') or text.startswith('...'):
            fragment = normalize_word(text[1:] if text.startswith('…') else text[3:])
            if fragment:
                return ThemeCue('suffix', text, fragment)
    return ThemeCue('theme', text, '')


def full_form(cue: ThemeCue, word: str) -> str:
    """The word the report and Jev talk about. Lower case, Ё kept as Е."""
    traced = normalize_word(word)
    if cue.kind == 'prefix':
        return (cue.fragment + traced).lower()
    if cue.kind == 'suffix':
        return (traced + cue.fragment).lower()
    return traced.lower()


def _dictionary_parse(parse) -> bool:
    """A real dictionary hit. A suffix guess is not a lemma."""
    return not any(type(step[0]).__name__ == 'FakeDictionary' for step in parse.methods_stack)


def lexical_kind(word: str, frequency: int | None = None) -> str:
    """``lemma``, ``name`` or ``noise``.

    Frequency does not decide the theme. It only rescues a word the
    lemmatizer does not know, so a corpus word is not thrown out as noise.
    """
    known = []
    for parse in MORPH_ANALYZER.parse(normalize_word(word).lower()):
        if not _dictionary_parse(parse):
            continue
        known.append(parse)
    if not known:
        return 'lemma' if frequency else 'noise'
    names = [parse for parse in known if any(tag in parse.tag for tag in NAME_TAGS)]
    if names and len(names) == len(known):
        return 'name'
    return 'lemma'


def load_level_table() -> tuple[set[str], dict[str, int]]:
    """Level-2 words (the game rejects them) and the frequency rank of every TSV row."""
    level2: set[str] = set()
    frequency: dict[str, int] = {}
    if not _TSV.is_file():
        return level2, frequency
    with _TSV.open(encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle, delimiter='\t'):
            word = normalize_word(row.get('word') or '')
            if not word:
                continue
            if (row.get('reject_reason') or '') in LEVEL2_REASONS:
                level2.add(word)
            try:
                frequency[word] = int(row.get('frequency') or 0)
            except (TypeError, ValueError):
                frequency[word] = 0
    return level2, frequency


def game_dictionary() -> set[str]:
    """Words the game itself counts: the noun file plus decisions added on top."""
    from games.puzzles.salad.models import SaladDictWord
    from games.puzzles.salad.rules import load_extra_noun_set

    words = {normalize_word(word) for word in load_extra_noun_set()}
    words.update(normalize_word(word) for word in SaladDictWord.objects.values_list('word', flat=True))
    words.discard('')
    return words


def collect_traced(grid, answers, rare_words, near_words) -> list[Traced]:
    """Every traceable word from the game dictionary and from level 2."""
    game_words = game_dictionary()
    level2, frequency = load_level_table()
    trie = word_trie(game_words | level2)
    found = trace_words(grid, trie, min_length=TRACE_MIN_LENGTH)
    answer_set = {normalize_word(word) for word in answers}
    rare_set = {normalize_word(word) for word in rare_words}
    near_set = {normalize_word(word) for word in near_words}
    rows = []
    for word in sorted(found):
        if word in answer_set:
            category = 'answer'
        elif word in near_set:
            category = 'near'
        elif word in rare_set:
            category = 'rare'
        else:
            category = ''
        rows.append(Traced(
            word=word,
            level=1 if word in game_words else 2,
            frequency=frequency.get(word),
            lexical=lexical_kind(word, frequency.get(word)),
            category=category,
        ))
    return rows


def _cache_key(cue: ThemeCue, word: str) -> str:
    return digest(JEV_MODEL, PROMPT, cue.theme, full_form(cue, word))


def _should_ask(row: Traced) -> bool:
    if row.category == 'answer':
        return True
    if row.category in ('near', 'rare'):
        return False
    return row.lexical == 'lemma'


def shown_verdict(row: Traced) -> str:
    """Apply the temporary confidence cut. The raw Jev choice stays on the row."""
    if row.verdict == 'fits' and row.confidence < FITS_MIN_CONFIDENCE:
        return 'borderline'
    return row.verdict


def judge(audit: Audit, *, max_usd: float = MAX_USD, cache=None) -> None:
    """Ask Jev in batches. Answers go first, so the control survives a tight budget."""
    from games.ops.reports.jev import DbVerdictCache

    cache = cache if cache is not None else DbVerdictCache()
    pending = [row for row in audit.rows if _should_ask(row)]
    pending.sort(key=lambda row: (row.category != 'answer', row.word))
    known = cache.lookup([_cache_key(audit.cue, row.word) for row in pending])
    fresh_rows = []
    for row in pending:
        hit = known.get(_cache_key(audit.cue, row.word))
        if not hit:
            fresh_rows.append(row)
            continue
        row.verdict = str(hit.get('verdict') or '')
        row.confidence = float(hit.get('confidence') or 0)
        row.asked = True
    key = ''
    spent = 0.0
    for start in range(0, len(fresh_rows), BATCH):
        batch = fresh_rows[start:start + BATCH]
        estimate = (TOKEN_FIXED + TOKEN_PER_WORD * len(batch)) * JEV_USD_PER_INPUT
        if spent + estimate > max_usd:
            audit.unchecked += len(fresh_rows) - start
            audit.notes.append('не проверено {}'.format(audit.unchecked))
            break
        if not key:
            key = require_key()
        try:
            answers, tokens = jev(key, _state(audit.cue), _questions(audit.cue, batch))
        except Exception as error:  # noqa: BLE001 - one failed batch must not drop the rest
            logger.warning('event=salad_theme_jev_failed error=%s', type(error).__name__)
            for row in batch:
                row.verdict = 'error'
                row.asked = True
            audit.notes.append('Jev не ответил на {} слов'.format(len(batch)))
            continue
        cost = tokens * JEV_USD_PER_INPUT
        spent += cost
        audit.jev_calls += 1
        audit.jev_usd += cost
        fresh = []
        for index, row in enumerate(batch):
            answer = answers.get('w{}'.format(index)) or {}
            row.verdict = str(answer.get('choice') or '')
            try:
                row.confidence = float(answer.get('confidence') or 0)
            except (TypeError, ValueError):
                row.confidence = 0.0
            row.asked = True
            fresh.append({
                'key': _cache_key(audit.cue, row.word),
                'model': JEV_MODEL,
                'prompt': PROMPT,
                'guess': row.word,
                'target': audit.cue.theme,
                'verdict': row.verdict,
                'confidence': row.confidence,
                'input_tokens': tokens // max(1, len(batch)),
            })
        cache.add(fresh)


def _state(cue: ThemeCue) -> str:
    if cue.kind == 'prefix':
        return 'В салатике игрок дописывает приставку «{}». На сетке только хвост.'.format(cue.fragment.lower())
    if cue.kind == 'suffix':
        return 'В салатике игрок дописывает суффикс «{}». На сетке только начало.'.format(cue.fragment.lower())
    return 'Тема салатика: «{}». Игрок составляет слова по соседним клеткам.'.format(cue.theme)


def _questions(cue: ThemeCue, batch: list[Traced]) -> dict:
    criteria = AFFIX_CRITERIA if cue.kind in ('prefix', 'suffix') else THEME_CRITERIA
    questions = {}
    for index, row in enumerate(batch):
        form = full_form(cue, row.word)
        if cue.kind == 'prefix':
            instructions = 'Хвост «{}», целиком «{}». Это устоявшееся слово?'.format(row.word.lower(), form)
        elif cue.kind == 'suffix':
            instructions = 'Начало «{}», целиком «{}». Это устоявшееся слово?'.format(row.word.lower(), form)
        else:
            instructions = 'Слово «{}». Относится ли оно к теме?'.format(form)
        questions['w{}'.format(index)] = {
            'type': 'choice',
            'instructions': instructions,
            'criteria': criteria,
        }
    return questions


def _word_line(cue: ThemeCue, row: Traced) -> str:
    form = full_form(cue, row.word)
    if cue.kind in ('prefix', 'suffix'):
        head = '{} → {}'.format(row.word, form)
    else:
        head = form
    shown = shown_verdict(row)
    label = VERDICT_LABEL.get(shown, shown or '—')
    if shown != row.verdict and row.verdict:
        label = '{} (Jev: {})'.format(label, VERDICT_LABEL.get(row.verdict, row.verdict))
    freq = 'част. {}'.format(row.frequency) if row.frequency else 'част. нет'
    mark = {'answer': 'ответ', 'near': 'почти', 'rare': 'вне зачёта'}.get(row.category, '')
    bits = [html.escape(head), 'ур. {}'.format(row.level), html.escape(label)]
    if row.asked and row.verdict not in ('', 'error'):
        bits.append('{:.2f}'.format(row.confidence))
    bits.append(freq)
    if mark:
        bits.append(mark)
    return ' · '.join(bits)


def _section(title: str, rows: list[str]) -> list[str]:
    body = rows or ['нет']
    return ['<b>{}</b>'.format(html.escape(title)), *body, '']


def render_report(audit: Audit, *, number: str, reason: str, seconds: float) -> str:
    from games.ops.reports.evening import header_line

    lines = header_line(
        game='Салатик', number=number, title=audit.cue.theme, reason=reason, seconds=seconds,
        jev_calls=audit.jev_calls, jev_usd=audit.jev_usd,
    )
    lines.append('Порог {:.2f} временный, до проверки на прошлых салатиках.'.format(FITS_MIN_CONFIDENCE))
    if audit.cue.kind == 'prefix':
        lines.append('Приставка «{}»: на сетке хвост, в отчёте целое слово.'.format(audit.cue.fragment.lower()))
    elif audit.cue.kind == 'suffix':
        lines.append('Суффикс «{}»: на сетке начало, в отчёте целое слово.'.format(audit.cue.fragment.lower()))
    for note in audit.notes:
        lines.append(html.escape(note))
    lines.append('')
    fits_game = [
        _word_line(audit.cue, row) for row in audit.rows
        if shown_verdict(row) == 'fits' and row.level == 1 and row.category not in ('answer', 'near', 'rare')
    ]
    fits_level2 = [
        _word_line(audit.cue, row) for row in audit.rows
        if shown_verdict(row) == 'fits' and row.level == 2 and row.category not in ('answer', 'near', 'rare')
    ]
    borderline = [
        _word_line(audit.cue, row) for row in audit.rows
        if shown_verdict(row) == 'borderline'
    ]
    rejected_answers = [
        _word_line(audit.cue, row) for row in audit.rows
        if row.category == 'answer' and shown_verdict(row) == 'not_theme'
    ]
    lines.extend(_section('По теме, словарь игры', fits_game))
    lines.extend(_section('По теме, игра такого слова не знает', fits_level2))
    lines.extend(_section('На грани', borderline))
    lines.extend(_section('Ответы, которые не признаны', rejected_answers))
    names = sum(1 for row in audit.rows if row.lexical == 'name' and not row.category)
    noise = sum(1 for row in audit.rows if row.lexical == 'noise' and not row.category)
    placed = sum(1 for row in audit.rows if row.category)
    lines.extend(_section('Сводка', [
        'на сетке {}, из них в задании {}'.format(len(audit.rows), placed),
        'имена {}, мусор {}, не проверено {}'.format(names, noise, audit.unchecked),
    ]))
    return '\n'.join(lines).strip()


def audit_task(task, *, max_usd: float = MAX_USD, cache=None) -> Audit:
    grid, answers, rare_words, near_words = parse_task_puzzle(task.checker_data, task.answer)
    cue = theme_cue(getattr(task, 'theme', '') or '')
    audit = Audit(cue=cue, rows=collect_traced(grid, answers, rare_words, near_words))
    if cue.theme:
        judge(audit, max_usd=max_usd, cache=cache)
    else:
        audit.notes.append('тема пустая, Jev не спрашивали')
    return audit


def queue_theme_audit(task, *, reason: str = 'console', number: str = '') -> bool:
    """Console entry. The button itself is the next stage."""
    from games.ops.reports.evening import queue_report

    return queue_report(REPORT_NAME, task, reason=reason, number=number)


def resolve_tomorrow(on_date):
    from games.daily.catalog.word_salad import word_salad_number_for_date
    from games.daily.page.section import WORD_SALAD_GAME_ID
    from games.models import Game
    from games.ops.reports.evening import Target
    from games.ops.telegram.channels.salad import load_word_salad

    game = Game.objects.filter(pk=WORD_SALAD_GAME_ID).first()
    number = word_salad_number_for_date(game, on_date) if game else None
    if not number:
        return None
    loaded = load_word_salad(int(number))
    if loaded is None:
        logger.warning('event=salad_theme_no_task number=%s', number)
        return None
    _game, _link, task = loaded
    return Target(task=task, number=str(number), title=theme_from_text(getattr(task, 'theme', '') or ''))


def salad_report():
    from games.ops.reports.evening import EveningReport

    return EveningReport(
        name=REPORT_NAME,
        hour=EVENING_HOUR_YEREVAN,
        minute=EVENING_MINUTE_YEREVAN,
        resolve_target=resolve_tomorrow,
        run=run_salad,
        long=True,
        missing_text=lambda day: 'Салатик на {}: задания нет.'.format(day.strftime('%d.%m.%Y')),
    )


def run_salad(payload: dict):
    import time

    from games.models import Task
    from games.ops.reports.evening import ReportMessage, RunOutcome
    from games.puzzles.salad.rules import InvalidSaladTask

    started = time.monotonic()
    task = Task.objects.filter(pk=int(payload.get('task_id') or 0)).first()
    number = str(payload.get('number') or '')
    if task is None:
        text = 'Салатик №{}: задание не найдено.'.format(number) if number else 'Салатик: задание не найдено.'
        return RunOutcome(messages=[ReportMessage(text)])
    try:
        audit = audit_task(task)
    except InvalidSaladTask:
        text = 'Салатик №{}: сетка не разбирается.'.format(number) if number else 'Салатик: сетка не разбирается.'
        return RunOutcome(messages=[ReportMessage(text)])
    text = render_report(
        audit, number=number, reason=str(payload.get('reason') or ''),
        seconds=time.monotonic() - started,
    )
    return RunOutcome(messages=[ReportMessage(text)], jev_calls=audit.jev_calls, jev_usd=audit.jev_usd)
