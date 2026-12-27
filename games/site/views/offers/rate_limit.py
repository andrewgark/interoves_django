"""Лимиты запросов на страницах предложений: счётчик на игрока в окне времени."""

from __future__ import annotations

import time

from django.core.cache import caches
from django.http import JsonResponse

rate_cache = caches['censorly_api']


def rate_limit_response(prefix, user_id, action, *, limit, window_seconds, message):
    """Ответ 429, если лимит исчерпан; иначе None."""
    now = int(time.time())
    bucket = now // window_seconds
    cache_key = f'{prefix}_rate_v1:{action}:{user_id}:{bucket}'
    if rate_cache.add(cache_key, 1, timeout=window_seconds):
        return None
    try:
        count = rate_cache.incr(cache_key)
    except ValueError:
        rate_cache.add(cache_key, 1, timeout=window_seconds)
        count = 1
    if count <= limit:
        return None
    return JsonResponse(
        {'ok': False, 'error': message},
        status=429,
        headers={'Retry-After': str(window_seconds - now % window_seconds)},
    )
