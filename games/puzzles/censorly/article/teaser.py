"""Название статьи, каким его видит новый игрок: закрытые слова — блоками.

«████а за █████у, 1941»: открытые с начала слова (служебные, местоимения,
числа) остаются текстом, у закрытых видно серое окончание. Так название
выглядит в посте канала и в карточках архива Цензурок и Бездны.

Карточкам архива целая статья не нужна: одна статья — около 3 МБ JSON, а
месяц архива — 30 статей. Слова названия достаёт из ``tags`` сама база, а
готовую строку кладём в кеш до правки задания (``attempt_revision``) или
смены разбивки (``CENSORLY_SPLITTER_VERSION``).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterable

from django.core.cache import cache
from django.db.models.fields.json import KT

from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION, CENSORLY_TAGS_KEY

logger = logging.getLogger('application')

ARCHIVE_TITLE_CACHE_SECONDS = 30 * 24 * 3600


def masked_title_word(length: int, ending: str = '') -> str:
    """A hidden word as the player sees it: blocks, then its shown ending."""
    ending = ending or ''
    stem = max(1, length) - len(ending) if ending else max(1, length)
    return '█' * max(1, stem) + ending


def teaser_title(title_tokens: Iterable[dict[str, Any]] | None) -> str:
    """The title before any guess, endings shown, from its stored tokens."""
    from games.puzzles.censorly.article.redact import build_public_view

    view = build_public_view({'title_tokens': list(title_tokens or [])}, show_endings=True)
    pieces = []
    for token in view['title_tokens']:
        if token.get('revealed'):
            pieces.append(str(token.get('text') or ''))
            continue
        try:
            length = int(token.get('length') or 0)
        except (TypeError, ValueError):
            length = 0
        pieces.append(masked_title_word(length, str(token.get('ending') or '')))
    return ' '.join(''.join(pieces).split())


def _cache_key(task) -> str:
    return 'censorly:archive-title:v1:{}:{}:{}'.format(
        task.pk, getattr(task, 'attempt_revision', '') or '', CENSORLY_SPLITTER_VERSION,
    )


def _stored_title_tokens(task_ids: list[int]) -> dict[int, Any]:
    """Title tokens straight from ``tags``: the article body stays in the database."""
    from games.models import Task

    rows = (
        Task.objects.filter(pk__in=task_ids)
        .annotate(censorly_title_tokens=KT('tags__{}__title_tokens'.format(CENSORLY_TAGS_KEY)))
        .values_list('pk', 'censorly_title_tokens')
    )
    out = {}
    for pk, raw in rows:
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = None
        if isinstance(raw, list) and raw:
            out[pk] = raw
    return out


def _title_from_full_payload(task_id: int) -> str:
    """Old tasks keep the article in ``checker_data``: read it whole, once."""
    from games.models import Task
    from games.puzzles.censorly.play import puzzle_from_task

    task = Task.objects.filter(pk=task_id).first()
    payload = puzzle_from_task(task, persist=False) if task is not None else None
    return teaser_title((payload or {}).get('title_tokens'))


def archive_titles(tasks: Iterable) -> dict[int, str]:
    """``{task.pk: masked title}`` for archive cards; tasks without one are absent."""
    keys = {task.pk: _cache_key(task) for task in tasks if getattr(task, 'pk', None)}
    if not keys:
        return {}
    cached = cache.get_many(list(keys.values()))
    titles = {pk: cached[key] for pk, key in keys.items() if key in cached}
    missing = [pk for pk in keys if pk not in titles]
    if missing:
        fresh = {}
        tokens_by_task = _stored_title_tokens(missing)
        for pk in missing:
            try:
                if pk in tokens_by_task:
                    fresh[pk] = teaser_title(tokens_by_task[pk])
                else:
                    fresh[pk] = _title_from_full_payload(pk)
            except Exception:
                logger.exception('censorly archive title failed for task %s', pk)
                fresh[pk] = ''
        cache.set_many({keys[pk]: title for pk, title in fresh.items()}, ARCHIVE_TITLE_CACHE_SECONDS)
        titles.update(fresh)
    return {pk: title for pk, title in titles.items() if title}


def archive_title(task) -> str:
    return archive_titles([task]).get(getattr(task, 'pk', None), '') if task is not None else ''
