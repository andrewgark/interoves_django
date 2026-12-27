"""Homonym report for tomorrow's Censorly article, at 22:15 Yerevan.

One Jev call per sentence that contains an ambiguous word. A confident choice
made before 00:00 Moscow of the article's day is applied to the tokens the
game and the later matching audit read. It is not written back into the task.

The confidence cut is temporary until a labeled sheet of 150–200 sentences
picks a real threshold. Glosses live in ``homonym_senses.tsv`` and are not a
reviewed matching table: the matcher still reads senses from
``sense_assignments.tsv``.
"""

from __future__ import annotations

import csv
import hashlib
import html
import logging
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from games.puzzles.censorly.lexical.core import fold

logger = logging.getLogger('application')

REPORT_NAME = 'censorly_homonyms'
EVENING_HOUR_YEREVAN = 22
EVENING_MINUTE_YEREVAN = 15
PROMPT = 'H1'
# Temporary, until the labeled sheet. Below this a choice is reported and not applied.
H1_CONFIDENCE = 0.8
MAX_USD = 1.0
TOKEN_FIXED = 280
TOKEN_PER_WORD = 70
_SUPERSCRIPTS = '²³⁴⁵⁶⁷⁸⁹'
_SENTENCE_END = frozenset('.!?…')
_DATA = Path(__file__).resolve().parents[1] / 'lexical' / 'data' / 'homonym_senses.tsv'
_POS_RU = {
    'NOUN': 'существительное',
    'ADJF': 'прилагательное',
    'ADJS': 'прилагательное',
    'VERB': 'глагол',
    'INFN': 'глагол',
    'PRTF': 'причастие',
    'PRTS': 'причастие',
    'GRND': 'деепричастие',
    'NUMR': 'числительное',
    'ADVB': 'наречие',
    'NPRO': 'местоимение',
    'PREP': 'предлог',
    'CONJ': 'союз',
    'PRCL': 'частица',
}


@dataclass(frozen=True)
class Gloss:
    lemma: str
    option: str
    gloss_ru: str
    example: str
    note: str
    surface: str = ''


@dataclass
class Asked:
    surface: str
    lemma: str
    ordinal: int
    sentence_hash: str
    token_id: int
    options: list[dict]
    choice: str = ''
    confidence: float = 0.0
    status: str = ''
    sentence: str = ''
    in_game: bool = False


def load_gloss_rows() -> tuple[Gloss, ...]:
    if not _DATA.is_file():
        return ()
    rows = []
    with _DATA.open(encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle, delimiter='\t'):
            rows.append(
                Gloss(
                    lemma=fold(row.get('lemma') or ''),
                    option=(row.get('option') or '').strip(),
                    gloss_ru=(row.get('gloss_ru') or '').strip(),
                    example=(row.get('example') or '').strip(),
                    note=(row.get('note') or '').strip(),
                    surface=fold(row.get('surface') or ''),
                )
            )
    return tuple(rows)


@lru_cache(maxsize=1)
def glosses_by_lemma() -> dict[str, tuple[Gloss, ...]]:
    grouped: dict[str, list[Gloss]] = defaultdict(list)
    for row in load_gloss_rows():
        if row.lemma and row.option:
            grouped[row.lemma].append(row)
    return {lemma: tuple(rows) for lemma, rows in grouped.items()}


@lru_cache(maxsize=1)
def glosses_by_surface() -> dict[str, tuple[Gloss, ...]]:
    """Forms whose local rule can miss, so the report asks even after it chose."""
    grouped: dict[str, list[Gloss]] = defaultdict(list)
    for row in load_gloss_rows():
        if row.surface and row.option:
            grouped[row.surface].append(row)
    return {surface: tuple(rows) for surface, rows in grouped.items()}


@lru_cache(maxsize=1)
def gloss_by_option() -> dict[str, str]:
    found = {}
    for row in load_gloss_rows():
        if row.option and row.gloss_ru and row.option not in found:
            found[row.option] = row.gloss_ru
    return found


def option_kind(option: str) -> str:
    """A ``sense:`` / ``fam:`` / ``root:`` option filters roots.

    ``open:`` keeps the token visible from the start (the particle «ль»).
    ``closed:`` hides it until a guess (the name particle in «Абу-ль-Фатх»).
    Anything else replaces the stored lemma.
    """
    if (option or '').startswith(('sense:', 'fam:', 'root:')):
        return 'sense'
    if (option or '').startswith('open:'):
        return 'open'
    if (option or '').startswith('closed:'):
        return 'closed'
    return 'lemma'


def russian_label(surface: str, option: str) -> str:
    """Russian text for the prompt. English sense slugs are never sent."""
    gloss = gloss_by_option().get(option)
    if gloss:
        return gloss
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    pos = ''
    for parse in MORPH_ANALYZER.parse(surface or option):
        if fold(parse.normal_form) == fold(option):
            pos = _POS_RU.get(parse.tag.POS or '', '')
            break
    if pos:
        return '«{}», {}'.format(option, pos)
    return '«{}»'.format(option)


def iter_sentences(tokens) -> list[list[dict]]:
    """Split on sentence punctuation and headings. Title and body are separate lists."""
    sentences: list[list[dict]] = []
    buf: list[dict] = []

    def flush():
        if any(tok.get('kind') == 'content' for tok in buf):
            sentences.append(list(buf))
        buf.clear()

    for tok in tokens or ():
        if tok.get('kind') == 'heading_break':
            flush()
            continue
        buf.append(tok)
        surface = tok.get('surface') or ''
        if tok.get('kind') == 'punct' and surface[:1] in _SENTENCE_END:
            flush()
    flush()
    return sentences


def sentence_hash(tokens) -> str:
    words = [
        fold(tok.get('surface') or '')
        for tok in tokens
        if tok.get('kind') in ('content', 'stop') and fold(tok.get('surface') or '')
    ]
    return hashlib.sha1(' '.join(words).encode('utf-8')).hexdigest()


def sentence_text(tokens, marked=()) -> str:
    marked_ids = {id(tok) for tok in marked}
    parts = []
    for tok in tokens:
        if tok.get('kind') not in ('content', 'stop', 'punct'):
            continue
        text = tok.get('display') or tok.get('surface') or ''
        if not text:
            continue
        parts.append('«{}»'.format(text) if id(tok) in marked_ids else text)
    return ' '.join(parts)


def _ordinals(sentence) -> list[tuple[dict, str, int]]:
    seen: dict[str, int] = {}
    found = []
    for tok in sentence:
        if tok.get('kind') != 'content':
            continue
        surface = fold(tok.get('surface') or '')
        if not surface:
            continue
        ordinal = seen.get(surface, 0)
        seen[surface] = ordinal + 1
        found.append((tok, surface, ordinal))
    return found


def _option_rows(rows) -> list[dict]:
    return [{'id': row.option, 'kind': option_kind(row.option), 'label': row.gloss_ru} for row in rows]


def _table_options(surface: str, lemma: str) -> list[dict]:
    # A surface row is asked whatever lemma the local rule stored. «серы» is
    # sulphur or grey; «цветов» is colour or a flower; «судов» is a court or
    # a ship. The citation form («сера», «цвет», «суд») has no such row.
    specific = glosses_by_surface().get(fold(surface)) or ()
    if len(specific) >= 2:
        return _option_rows(specific)
    rows = tuple(row for row in (glosses_by_lemma().get(fold(lemma)) or ()) if not row.surface)
    if len(rows) < 2:
        return []
    return _option_rows(rows)


def _level1_options(surface: str, lemma: str) -> list[dict]:
    """A spelling pymorphy reads as two lemmas, when the roots actually differ."""
    from games.puzzles.censorly.lexical.deciders.analyzer import ANALYZER
    from games.puzzles.censorly.offline.tools.review.article_audit import lemma_harm

    word = ANALYZER.target(surface, article_lemma=lemma)
    readings = sorted({fold(item) for _para, item in word.lexemes if item})
    stored = fold(lemma)
    others = [item for item in readings if item != stored and lemma_harm({'lemma': stored, 'choice': item})]
    if not others:
        return []
    return [{'id': item, 'kind': 'lemma', 'label': russian_label(surface, item)} for item in [stored, *others]]


def options_for(surface: str, lemma: str) -> list[dict]:
    table = _table_options(surface, lemma)
    if table:
        return table
    return _level1_options(surface, lemma)


def _marked(lemma: str, index: int) -> str:
    """``коса`` stays, the next applied sense of the same article becomes ``коса²``."""
    if index <= 0:
        return lemma
    if index <= len(_SUPERSCRIPTS):
        return lemma + _SUPERSCRIPTS[index - 1]
    return '{}{}'.format(lemma, index + 1)


_NAME_HYPHENS = frozenset({'-', '‐', '‑', '–'})


def _clone(payload: dict) -> dict:
    fresh = dict(payload)
    for key in ('title_tokens', 'body_tokens'):
        fresh[key] = [dict(tok) for tok in payload.get(key) or ()]
    return fresh


def _between_hyphens(tokens, index: int) -> bool:
    """«Абу-ль-Фатх»: the word sits between hyphens, with a word on each side."""
    if index < 2 or index + 2 >= len(tokens):
        return False
    left, right = tokens[index - 1], tokens[index + 1]
    if left.get('kind') != 'punct' or (left.get('surface') or '') not in _NAME_HYPHENS:
        return False
    if right.get('kind') != 'punct' or (right.get('surface') or '') not in _NAME_HYPHENS:
        return False

    def word(tok) -> bool:
        return tok.get('kind') in ('content', 'stop') and (tok.get('surface') or '')[:1].isalnum()

    return word(tokens[index - 2]) and word(tokens[index + 2])


def _mark_name_li(payload: dict) -> None:
    """«ль» inside a hyphenated name stays closed. The particle «ль» stays open."""
    for key in ('title_tokens', 'body_tokens'):
        tokens = payload.get(key) or []
        for index, tok in enumerate(tokens):
            if tok.get('kind') != 'content' or fold(tok.get('surface') or '') != 'ль':
                continue
            if _between_hyphens(tokens, index):
                tok['initially_open'] = False


def _mark_star_eta(payload: dict) -> set[int]:
    """«Эта Стрельца» with no η nearby: hidden as the star's Greek letter.

    The tokenizer takes «эта» for the letter only beside η. A capital «Эта»
    before a capitalized word (a constellation in the genitive) is hidden here,
    and the evening report asks Jev whether it is the pronoun after all
    (``open:эта``, complaint #533). Returns the ids of the tokens it hid.
    """
    from games.puzzles.censorly.lexical.context import ETA_LETTER
    from games.puzzles.censorly.text.tokenize import letter_length

    marked = set()
    for key in ('title_tokens', 'body_tokens'):
        tokens = payload.get(key) or []
        for index, tok in enumerate(tokens):
            surface = tok.get('surface') or ''
            if tok.get('kind') != 'stop' or surface[:1] != 'Э' or fold(surface) != 'эта':
                continue
            after = index + 1
            while after < len(tokens) and tokens[after].get('kind') == 'space':
                after += 1
            if after >= len(tokens) or tokens[after].get('kind') not in ('content', 'stop'):
                continue
            if not (tokens[after].get('surface') or '')[:1].isupper():
                continue
            tok['kind'] = 'content'
            tok['lemma'] = tok['context_reading'] = ETA_LETTER.marker
            tok['initially_open'] = False
            tok['length'] = tok['stem_length'] = letter_length(surface)
            tok.pop('ending', None)
            marked.add(int(tok.get('id') or 0))
    return marked


def _opens_at(task):
    from games.daily.catalog.censorly import censorly_publish_at
    from games.models import GameTaskGroup
    from games.puzzles.censorly.ids import CENSORLY_GAME_ID

    link = (
        GameTaskGroup.objects.filter(task_group_id=task.task_group_id, game_id=CENSORLY_GAME_ID)
        .select_related('game')
        .first()
    )
    if link is None or not str(link.number or '').isdigit():
        return None
    return censorly_publish_at(link.game, int(link.number))


def _choice_kind(row, option: str) -> str:
    for item in row.options or ():
        if isinstance(item, dict) and item.get('id') == option and item.get('kind'):
            return item['kind']
    return option_kind(option)


def apply_stored_senses(task, payload: dict) -> dict:
    """Copy ``payload`` and set ``sense`` / the reveal lemma from choices made before open.

    An admin row applies even after open. A missing publish date applies nothing.
    """
    from games.models import CensorlySenseChoice

    if not isinstance(payload, dict):
        return payload
    fresh = _clone(payload)
    _mark_name_li(fresh)
    _mark_star_eta(fresh)
    if not getattr(task, 'pk', None):
        return fresh
    opens = _opens_at(task)
    rows = CensorlySenseChoice.objects.filter(
        task_id=task.pk,
        status__in=(CensorlySenseChoice.STATUS_APPLIED, CensorlySenseChoice.STATUS_ADMIN),
    )
    usable = {}
    for row in rows:
        if row.status != CensorlySenseChoice.STATUS_ADMIN:
            if opens is None or row.created_at >= opens:
                continue
        key = (row.sentence_hash, row.surface, row.ordinal)
        prev = usable.get(key)
        if prev is None or row.created_at >= prev.created_at:
            usable[key] = row
    if not usable:
        return fresh
    sensed = []
    for key in ('title_tokens', 'body_tokens'):
        for sentence in iter_sentences(fresh.get(key) or ()):
            digest = sentence_hash(sentence)
            for tok, surface, ordinal in _ordinals(sentence):
                row = usable.get((digest, surface, ordinal))
                if row is None or not row.choice:
                    continue
                kind = _choice_kind(row, row.choice)
                if kind == 'open':
                    tok['initially_open'] = True
                    tok.pop('sense', None)
                    continue
                if kind == 'closed':
                    tok['initially_open'] = False
                    tok.pop('sense', None)
                    continue
                if kind == 'lemma' and fold(row.choice) != fold(tok.get('lemma') or ''):
                    tok['lemma'] = row.choice
                    tok.pop('sense', None)
                    tok.pop('base_lemma', None)
                    continue
                if kind == 'sense':
                    tok['sense'] = row.choice
                    sensed.append(tok)
    by_lemma: dict[str, set[str]] = defaultdict(set)
    for tok in sensed:
        by_lemma[fold(tok.get('lemma') or '')].add(tok.get('sense') or '')
    for tok in sensed:
        lemma = fold(tok.get('base_lemma') or tok.get('lemma') or '')
        options = sorted(item for item in by_lemma.get(lemma, ()) if item)
        if len(options) < 2:
            continue
        index = options.index(tok.get('sense') or '')
        if index <= 0:
            continue
        tok['base_lemma'] = lemma
        tok['lemma'] = _marked(lemma, index)
    return fresh


def _collect(payload, *, ask_ids=frozenset()) -> list[tuple[list[dict], list[Asked]]]:
    """Sentences with ambiguous words. ``ask_ids``: context tokens asked anyway (``_mark_star_eta``)."""
    from games.puzzles.censorly.text.tokenize import content_token_open_at_start

    found = []
    cached: dict[tuple[str, str], list[dict]] = {}
    for key in ('title_tokens', 'body_tokens'):
        for sentence in iter_sentences(payload.get(key) or ()):
            asked = []
            marked_tokens = []
            for tok, surface, ordinal in _ordinals(sentence):
                if content_token_open_at_start(tok):
                    continue
                lemma = fold(tok.get('lemma') or '')
                if not lemma:
                    continue
                if lemma.startswith('__') and int(tok.get('id') or 0) not in ask_ids:
                    continue
                cache_key = (surface, lemma)
                options = cached.get(cache_key)
                if options is None:
                    options = options_for(surface, lemma)
                    cached[cache_key] = options
                if len(options) < 2:
                    continue
                marked_tokens.append(tok)
                asked.append(
                    Asked(
                        surface=surface,
                        lemma=lemma,
                        ordinal=ordinal,
                        sentence_hash=sentence_hash(sentence),
                        token_id=int(tok.get('id') or 0),
                        options=options,
                    )
                )
            if asked:
                text = sentence_text(sentence, marked_tokens)
                for item in asked:
                    item.sentence = text
                found.append((sentence, asked))
    return found


def _existing(task) -> dict[tuple, object]:
    from games.models import CensorlySenseChoice

    found = {}
    rows = CensorlySenseChoice.objects.filter(task_id=task.pk).order_by('created_at')
    for row in rows:
        found[(row.sentence_hash, row.surface, row.ordinal)] = row
    return found


def judge_homonyms(task, payload, *, max_usd: float = MAX_USD, cache=None) -> tuple[list[Asked], dict]:
    """Ask the undecided sentences. Returns the rows to show and jev stats."""
    from games.models import CensorlySenseChoice
    from games.ops.reports.jev import (
        JEV_MODEL,
        JEV_USD_PER_INPUT,
        DbVerdictCache,
        JevUnavailable,
        digest,
        jev,
        require_key,
    )
    from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION

    cache = cache if cache is not None else DbVerdictCache()
    payload = _clone(payload)
    _mark_name_li(payload)
    star_eta = _mark_star_eta(payload)
    opens = _opens_at(task)
    from django.utils import timezone

    in_game = bool(opens and timezone.now() < opens)
    previous = _existing(task)
    pending = []
    shown: list[Asked] = []
    for _sentence, asked in _collect(payload, ask_ids=star_eta):
        for item in asked:
            item.in_game = in_game
            row = previous.get((item.sentence_hash, item.surface, item.ordinal))
            if row is not None and row.status != CensorlySenseChoice.STATUS_ERROR:
                item.choice = row.choice
                item.confidence = float(row.confidence or 0)
                item.status = row.status
                item.in_game = item.in_game and row.status in (
                    CensorlySenseChoice.STATUS_APPLIED,
                    CensorlySenseChoice.STATUS_ADMIN,
                )
                shown.append(item)
                continue
            pending.append(item)
    stats = {'jev_calls': 0, 'jev_usd': 0.0, 'unchecked': 0}
    if not pending:
        return shown, stats
    # One call covers every undecided word of one sentence.
    groups: list[list[Asked]] = []
    for item in pending:
        if groups and groups[-1][0].sentence_hash == item.sentence_hash:
            groups[-1].append(item)
        else:
            groups.append([item])
    key = ''
    spent = 0.0
    fresh_cache = []
    to_save = []
    for group in groups:
        estimate = (TOKEN_FIXED + TOKEN_PER_WORD * sum(len(item.options) for item in group)) * JEV_USD_PER_INPUT
        if spent + estimate > max_usd:
            stats['unchecked'] += len(group)
            for item in group:
                item.status = 'unchecked'
                shown.append(item)
            continue
        uncached = []
        cache_keys = {}
        for item in group:
            cache_key = digest(
                JEV_MODEL,
                PROMPT,
                item.sentence_hash,
                item.surface,
                str(item.ordinal),
                ' '.join(opt['id'] for opt in item.options),
            )
            cache_keys[id(item)] = cache_key
            hit = cache.lookup([cache_key]).get(cache_key)
            if hit and hit.get('guess'):
                item.choice = str(hit.get('guess') or '')
                item.confidence = float(hit.get('confidence') or 0)
            else:
                uncached.append(item)
        if uncached:
            if not key:
                key = require_key()
            state = 'Предложение: {}'.format(group[0].sentence)
            questions = {
                'm{}'.format(i): {
                    'type': 'choice',
                    'instructions': 'Какое значение у слова «{}»?'.format(item.surface),
                    'criteria': {'o{}'.format(n): opt['label'] for n, opt in enumerate(item.options)},
                }
                for i, item in enumerate(uncached)
            }
            try:
                answers, tokens = jev(key, state, questions)
            except JevUnavailable:
                raise
            except Exception as error:  # noqa: BLE001 - one sentence must not drop the rest
                logger.warning('event=censorly_homonym_jev_failed error=%s', type(error).__name__)
                for item in uncached:
                    item.status = CensorlySenseChoice.STATUS_ERROR
                    shown.append(item)
                    to_save.append(item)
            cost = tokens * JEV_USD_PER_INPUT
            spent += cost
            stats['jev_calls'] += 1
            stats['jev_usd'] += cost
            for i, item in enumerate(uncached):
                answer = (answers or {}).get('m{}'.format(i)) or {}
                picked = str(answer.get('choice') or '')
                index = int(picked[1:]) if picked.startswith('o') and picked[1:].isdigit() else -1
                item.choice = item.options[index]['id'] if 0 <= index < len(item.options) else ''
                try:
                    item.confidence = float(answer.get('confidence') or 0)
                except (TypeError, ValueError):
                    item.confidence = 0.0
                fresh_cache.append(
                    {
                        'key': cache_keys[id(item)],
                        'model': JEV_MODEL,
                        'prompt': PROMPT,
                        'guess': item.choice,
                        'target': item.lemma,
                        'verdict': 'picked',
                        'confidence': item.confidence,
                        'input_tokens': tokens,
                    }
                )
        for item in group:
            if item.status == CensorlySenseChoice.STATUS_ERROR:
                continue
            if not item.choice:
                item.status = CensorlySenseChoice.STATUS_OTHER
            elif item.confidence < H1_CONFIDENCE:
                item.status = CensorlySenseChoice.STATUS_LOW
            else:
                item.status = CensorlySenseChoice.STATUS_APPLIED
            shown.append(item)
            to_save.append(item)
    if fresh_cache:
        cache.add(fresh_cache)
    if to_save:
        CensorlySenseChoice.objects.bulk_create(
            [
                CensorlySenseChoice(
                    task_id=task.pk,
                    splitter_version=CENSORLY_SPLITTER_VERSION,
                    sentence_hash=item.sentence_hash,
                    token_id=item.token_id,
                    surface=item.surface[:128],
                    stored_lemma=item.lemma[:128],
                    ordinal=item.ordinal,
                    options=item.options,
                    choice=item.choice[:128],
                    confidence=item.confidence,
                    prompt=PROMPT,
                    status=item.status
                    if item.status in dict(CensorlySenseChoice.STATUS_CHOICES)
                    else CensorlySenseChoice.STATUS_OTHER,
                )
                for item in to_save
            ]
        )
    if stats['unchecked']:
        stats['note'] = 'не проверено {}'.format(stats['unchecked'])
    return shown, stats


def _choice_label(item: Asked) -> str:
    for opt in item.options:
        if opt['id'] == item.choice:
            return opt['label']
    return item.choice or '—'


def _clip_sentence(sentence: str, limit: int = 100) -> str:
    """Keep the marked word and a little context, not the whole sentence."""
    text = ' '.join((sentence or '').split())
    if len(text) <= limit:
        return text
    mark = text.find('«')
    if mark < 0:
        return text[: limit - 1] + '…'
    start = max(0, mark - 35)
    end = min(len(text), start + limit)
    clipped = text[start:end].strip()
    if start:
        clipped = '…' + clipped
    if end < len(text):
        clipped += '…'
    return clipped


def _groups(items: list[Asked]) -> list[list[Asked]]:
    groups: list[list[Asked]] = []
    for item in items:
        if groups and groups[-1][0].sentence_hash == item.sentence_hash:
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups


def _decision_lines(items: list[Asked], *, with_sentence: bool) -> list[str]:
    lines = []
    for group in _groups(items):
        for item in group:
            line = '{} → {}'.format(html.escape(item.surface), html.escape(_choice_label(item)))
            if item.confidence and item.status != 'applied':
                line += ' · {:.2f}'.format(item.confidence)
            lines.append(line)
        if with_sentence and group[0].sentence:
            lines.append(html.escape(_clip_sentence(group[0].sentence)))
    return lines


def render_report(
    rows: list[Asked],
    *,
    number: str,
    reason: str,
    seconds: float,
    jev_calls: int,
    jev_usd: float,
    note: str = '',
    title: str = '',
) -> str:
    from games.ops.reports.evening import header_line

    lines = header_line(
        game='Цензурка, омонимы',
        number=number,
        title=title,
        reason=reason,
        seconds=seconds,
        jev_calls=jev_calls,
        jev_usd=jev_usd,
    )
    decided = ('applied', 'admin')
    applied = [item for item in rows if item.status in decided and item.in_game]
    late = [item for item in rows if item.status in decided and not item.in_game]
    low = [item for item in rows if item.status == 'low_confidence']
    other = [item for item in rows if item.status in ('other', 'error', 'unchecked')]
    counts = [
        (len(applied), 'в игру'),
        (len(late), 'после открытия'),
        (len(low), 'неуверенно'),
        (len(other), 'не разобрано'),
    ]
    summary = ' · '.join('{} {}'.format(count, label) for count, label in counts if count)
    summary = summary or 'омонимов нет'
    summary += ' · порог {:.2f}, временный'.format(H1_CONFIDENCE)
    lines.append(summary)
    if note:
        lines.append(html.escape(note))

    def section(title_text, items, *, with_sentence):
        if not items:
            return
        lines.append('')
        lines.append('<b>{}</b>'.format(html.escape(title_text)))
        lines.extend(_decision_lines(items, with_sentence=with_sentence))

    section('В игру', applied, with_sentence=False)
    section('После открытия', late, with_sentence=True)
    section('Неуверенно', low, with_sentence=True)
    section('Не разобрано', other, with_sentence=True)
    return '\n'.join(lines).strip()


def queue_homonym_audit(task, *, reason: str = 'console', number: str = '') -> bool:
    from games.ops.reports.evening import queue_report

    return queue_report(REPORT_NAME, task, reason=reason, number=number)


def homonym_report():
    from games.ops.reports.evening import EveningReport
    from games.puzzles.censorly.article.audit import resolve_tomorrow

    return EveningReport(
        name=REPORT_NAME,
        hour=EVENING_HOUR_YEREVAN,
        minute=EVENING_MINUTE_YEREVAN,
        resolve_target=resolve_tomorrow,
        run=run_homonyms,
        long=True,
        missing_text=lambda day: 'Цензурка на {}: задания нет.'.format(day.strftime('%d.%m.%Y')),
    )


def run_homonyms(payload: dict):
    import time

    from games.models import Task
    from games.ops.reports.evening import ReportMessage, RunOutcome

    started = time.monotonic()
    number = str(payload.get('number') or '')
    task = Task.objects.filter(pk=int(payload.get('task_id') or 0)).first()
    if task is None:
        text = 'Цензурка №{}: задание не найдено.'.format(number) if number else 'Цензурка: задание не найдено.'
        return RunOutcome(messages=[ReportMessage(text)])
    from games.puzzles.censorly.ids import CENSORLY_TAGS_KEY
    from games.puzzles.censorly.text.tokenize import resolve_puzzle_payload

    stored = (task.tags or {}).get(CENSORLY_TAGS_KEY)
    source = resolve_puzzle_payload(stored) if isinstance(stored, dict) else None
    if not isinstance(source, dict):
        text = 'Цензурка №{}: статья не разбирается.'.format(number) if number else 'Цензурка: статья не разбирается.'
        return RunOutcome(messages=[ReportMessage(text)])
    rows, stats = judge_homonyms(task, source)
    if not rows and not stats.get('unchecked'):
        text = 'Цензурка №{}: омонимов нет.'.format(number) if number else 'Цензурка: омонимов нет.'
        return RunOutcome(messages=[ReportMessage(text)])
    text = render_report(
        rows,
        number=number,
        title=str(source.get('wiki_title') or ''),
        reason=str(payload.get('reason') or ''),
        seconds=time.monotonic() - started,
        jev_calls=stats['jev_calls'],
        jev_usd=stats['jev_usd'],
        note=stats.get('note') or '',
    )
    return RunOutcome(
        messages=[ReportMessage(text)],
        jev_calls=stats['jev_calls'],
        jev_usd=stats['jev_usd'],
    )
