"""Свой вариант ответа к заданию с одним ответом: игрок предлагает после решения.

Как у находок Салатика, нужна подпись страницы (``gameplay_context``) на это
задание: иначе по номеру задания можно было бы проверять варианты к ещё не
вышедшим дням.
"""

from __future__ import annotations

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from games.gameplay.answer_suggestions import AnswerSuggestionError, propose
from games.models import Task
from games.site.session.gameplay_context import GAMEPLAY_CONTEXT_FIELD
from games.site.views.daily.common import resolve_actor
from games.site.views.daily.salad_finds import _body, _page_rendered_task, _referer_path


@require_POST
def answer_suggest(request, task_id: int):
    task = Task.objects.filter(pk=task_id, is_removed=False).first()
    if task is None:
        return JsonResponse({'ok': False, 'error': 'Задание не найдено'}, status=404)
    body = _body(request)
    if not _page_rendered_task(str(body.get(GAMEPLAY_CONTEXT_FIELD) or ''), task):
        return JsonResponse({'ok': False, 'error': 'Обновите страницу'}, status=409)
    user, anon_key = resolve_actor(request)
    try:
        _suggestion, created = propose(
            task,
            text=str(body.get('text') or ''),
            comment=str(body.get('comment') or ''),
            user=user,
            anon_key=anon_key,
            page_path=_referer_path(request),
        )
    except AnswerSuggestionError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'message': 'Спасибо! Посмотрим и решим.' if created else 'Спасибо! Этот вариант уже предлагали, ваш голос учтён.',
    })
