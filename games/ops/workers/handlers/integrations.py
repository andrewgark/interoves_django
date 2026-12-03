"""Private EB Worker endpoint for integration jobs.

Telegram types send for real. ``instagram.token_refresh`` runs the daily
token check for Instagram and Threads. ``social.publish`` publishes the social queue and does not
run inside the announcement tick. ``social.regenerate_image`` re-renders a
social post's Playwright image for the support console (Chromium does not fit
in the web memory cgroup).
"""

import logging
import time
from datetime import timedelta

from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from games.ops.cron.runtime import RUNTIME_ROLE_INTEGRATION, runtime_role
from games.ops.social.instagram.refresh import run_instagram_token_refresh
from games.ops.social.publish import run_social_publish_live
from games.ops.social.threads.refresh import run_threads_token_refresh
from games.ops.telegram.bot.shadow import (
    run_admin_alert_live,
    run_admin_report_live,
    run_announcement_live,
)
from games.ops.workers.http import is_sqsd_delivery, sqsd_message_id
from games.ops.workers.messages import (
    ADMIN_ALERT_STALE_AFTER,
    ADMIN_REPORT_STALE_AFTER,
    ANNOUNCEMENT_STALE_AFTER,
    INSTAGRAM_STALE_AFTER,
    INSTAGRAM_TOKEN_REFRESH,
    RU_PROXY_HEALTH_CHECK,
    RU_PROXY_HEALTH_STALE_AFTER,
    SOCIAL_PUBLISH,
    SOCIAL_REGENERATE_IMAGE,
    SOCIAL_REGENERATE_STALE_AFTER,
    SOCIAL_STALE_AFTER,
    TELEGRAM_ADMIN_ALERT,
    TELEGRAM_ADMIN_REPORT,
    TELEGRAM_ANNOUNCEMENTS,
    TELEGRAM_USER_NOTICE,
    USER_NOTICE_STALE_AFTER,
    InvalidBackgroundMessage,
    parse_background_message,
)

logger = logging.getLogger('application')


@csrf_exempt
@require_POST
def integrations_worker(request):
    if runtime_role() != RUNTIME_ROLE_INTEGRATION:
        return HttpResponse('integration worker is disabled for this runtime role', status=503)
    if not is_sqsd_delivery(request, role=RUNTIME_ROLE_INTEGRATION):
        return HttpResponse('invalid worker signature', status=403)
    try:
        message = parse_background_message(request.body)
    except InvalidBackgroundMessage:
        return JsonResponse({'error': 'invalid payload'}, status=400)
    if message['type'] not in (
        TELEGRAM_ANNOUNCEMENTS,
        TELEGRAM_ADMIN_REPORT,
        TELEGRAM_ADMIN_ALERT,
        TELEGRAM_USER_NOTICE,
        INSTAGRAM_TOKEN_REFRESH,
        SOCIAL_PUBLISH,
        SOCIAL_REGENERATE_IMAGE,
        RU_PROXY_HEALTH_CHECK,
    ):
        return JsonResponse({'error': 'unsupported type'}, status=400)

    message_id = sqsd_message_id(request)
    now = timezone.now()
    if _is_stale(message, now=now):
        logger.info(
            'integration worker skipped_stale type=%s run_id=%s scheduled_for=%s message_id=%s',
            message['type'], message['run_id'], message['scheduled_for'].isoformat(), message_id,
        )
        return JsonResponse({'status': 'skipped_stale'}, status=200)

    started = time.perf_counter()
    try:
        if message['type'] == TELEGRAM_ANNOUNCEMENTS:
            result = run_announcement_live(now=message['scheduled_for'])
        elif message['type'] == TELEGRAM_ADMIN_REPORT:
            result = run_admin_report_live(now=message['scheduled_for'])
        elif message['type'] == TELEGRAM_ADMIN_ALERT:
            payload = message['payload']
            result = run_admin_alert_live(
                alert=str(payload.get('alert') or ''),
                payload=payload,
                dedupe_key=message['dedupe_key'],
            )
            if result is False:
                logger.error(
                    'integration worker admin alert delivery failed '
                    'alert=%s run_id=%s message_id=%s',
                    payload.get('alert'), message['run_id'], message_id,
                )
                return JsonResponse({'status': 'failed'}, status=500)
        elif message['type'] == TELEGRAM_USER_NOTICE:
            from games.ops.telegram.bot.user_notices import run_user_notice_live

            # Undeliverable notices (blocked bot, stale request) are acked, not
            # retried: a retry would only repeat the same answer.
            result = run_user_notice_live(payload=message['payload'])
        elif message['type'] == INSTAGRAM_TOKEN_REFRESH:
            worker = 'integration:{}'.format(message_id or 'unknown')
            # Threads rides the same daily schedule; its failure must not
            # make SQS redeliver an Instagram refresh that already succeeded.
            threads_result = _run_threads_refresh(worker=worker)
            result = run_instagram_token_refresh(worker=worker)
            if isinstance(result, dict):
                result = {**result, 'threads': threads_result}
        elif message['type'] == RU_PROXY_HEALTH_CHECK:
            from games.ops.health.ru_proxy import run_ru_proxy_health_check

            result = run_ru_proxy_health_check(now=message['scheduled_for'])
        elif message['type'] == SOCIAL_REGENERATE_IMAGE:
            from games.console.feed.social import run_regenerate_image_job

            result = run_regenerate_image_job(payload=message['payload'])
        else:
            result = run_social_publish_live(now=message['scheduled_for'])
        if result is None:
            logger.info(
                'integration worker skipped_locked type=%s run_id=%s scheduled_for=%s message_id=%s',
                message['type'], message['run_id'], message['scheduled_for'].isoformat(), message_id,
            )
            return JsonResponse({'status': 'skipped_locked'}, status=200)
        outcome = 'ok'
    except Exception:
        logger.exception(
            'integration worker failed type=%s run_id=%s scheduled_for=%s message_id=%s',
            message['type'], message['run_id'], message['scheduled_for'].isoformat(), message_id,
        )
        return JsonResponse({'status': 'failed'}, status=500)

    logger.info(
        'integration worker %s type=%s run_id=%s scheduled_for=%s message_id=%s duration_ms=%.1f',
        outcome, message['type'], message['run_id'], message['scheduled_for'].isoformat(), message_id,
        (time.perf_counter() - started) * 1000,
    )
    return JsonResponse({'status': outcome, 'result': _jsonable(result)}, status=200)


def _run_threads_refresh(*, worker):
    try:
        result = run_threads_token_refresh(worker=worker)
    except Exception:
        logger.exception('integration worker threads token refresh failed')
        return {'action': 'failed'}
    if result is None:
        return {'action': 'skipped_locked'}
    return result


def _is_stale(message, *, now):
    age = now - message['scheduled_for']
    if message['type'] == TELEGRAM_ADMIN_REPORT:
        return age > ADMIN_REPORT_STALE_AFTER
    if message['type'] == TELEGRAM_ADMIN_ALERT:
        return age > ADMIN_ALERT_STALE_AFTER
    if message['type'] == TELEGRAM_ANNOUNCEMENTS:
        return age > ANNOUNCEMENT_STALE_AFTER
    if message['type'] == TELEGRAM_USER_NOTICE:
        return age > USER_NOTICE_STALE_AFTER
    if message['type'] == INSTAGRAM_TOKEN_REFRESH:
        return age > INSTAGRAM_STALE_AFTER
    if message['type'] == SOCIAL_PUBLISH:
        return age > SOCIAL_STALE_AFTER
    if message['type'] == SOCIAL_REGENERATE_IMAGE:
        return age > SOCIAL_REGENERATE_STALE_AFTER
    if message['type'] == RU_PROXY_HEALTH_CHECK:
        return age > RU_PROXY_HEALTH_STALE_AFTER
    return age > timedelta(minutes=2)


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
