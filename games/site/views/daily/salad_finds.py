"""Предложения находок в салатиках: игрок предлагает, автор решает на сайте.

Игрок шлёт слово (дорожку на сетке или плашку находки) и категорию.
Страница салатика выдаёт подписанный ``gameplay_context`` на задание:
без него предложение не принимается, иначе по номеру задания можно было бы
выспрашивать категории слов в ещё не вышедших салатиках.
"""

from __future__ import annotations

import json
from urllib.parse import urlparse

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from games.models import Task
from games.puzzles.salad.find_suggestions import (
    FindSuggestionError,
    decide,
    decision_text,
    propose,
)
from games.site.session.gameplay_context import (
    GAMEPLAY_CONTEXT_FIELD,
    GAMEPLAY_CONTEXT_MAX_AGE,
    GAMEPLAY_CONTEXT_SALT,
    GAMEPLAY_CONTEXT_VERSION,
)
from games.site.views.daily.common import resolve_actor


def _body(request) -> dict:
    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _page_rendered_task(token: str, task: Task) -> bool:
    """The page that sends this was rendered for this task (any actor: teams included)."""
    try:
        payload = signing.loads(token or '', salt=GAMEPLAY_CONTEXT_SALT, max_age=GAMEPLAY_CONTEXT_MAX_AGE)
    except (signing.BadSignature, TypeError, ValueError):
        return False
    return (
        isinstance(payload, dict)
        and payload.get('v') == GAMEPLAY_CONTEXT_VERSION
        and str(payload.get('task_id')) == str(task.pk)
    )


def _referer_path(request) -> str:
    referer = request.headers.get('Referer') or ''
    parsed = urlparse(referer)
    if parsed.netloc and parsed.netloc != request.get_host():
        return ''
    return parsed.path or ''


@require_POST
def salad_find_suggest(request, task_id: int):
    task = Task.objects.filter(pk=task_id, task_type='word_salad').first()
    if task is None:
        return JsonResponse({'ok': False, 'error': 'Задание не найдено'}, status=404)
    body = _body(request)
    if not _page_rendered_task(str(body.get(GAMEPLAY_CONTEXT_FIELD) or ''), task):
        return JsonResponse({'ok': False, 'error': 'Обновите страницу'}, status=409)
    user, anon_key = resolve_actor(request)
    path = body.get('path')
    try:
        result = propose(
            task,
            category=str(body.get('category') or ''),
            path=path if isinstance(path, list) else None,
            word=str(body.get('word') or ''),
            user=user,
            anon_key=anon_key,
            page_path=_referer_path(request),
            comment=str(body.get('comment') or ''),
        )
    except FindSuggestionError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse(result)


@login_required
@require_POST
def salad_find_decide(request, suggestion_id: int):
    """Автор решает на странице «Мои Салатики»."""
    body = _body(request)
    try:
        suggestion = decide(suggestion_id, str(body.get('decision') or ''), by_user=request.user)
    except FindSuggestionError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'id': suggestion.pk,
        'status': suggestion.status,
        'message': decision_text(suggestion),
    })
