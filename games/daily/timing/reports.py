"""Client reports about a daily solve timer that could not run.

The browser reports when its timer failed to start (after its retry budget),
when the server accepted a start that did not leave the clock running, or
when a visible page still had no running clock after a while. Each report is
logged as a structured event, and a throttled Telegram alert tells the admins
so they can look into the cause.
"""

from __future__ import annotations

import html
import json
import logging
import time

from django.core.cache import cache

from games.ops.analytics.identity import gameplay_anon_key
from games.site.http.auth_observability import log_auth_event, normalized_user_agent

logger = logging.getLogger('games.daily_timing')

CLIENT_REPORT_ACTION = 'client_report'
CLIENT_REPORT_REASONS = {
    'start_failed': 'Таймер не запустился после всех попыток',
    'start_not_running': 'Сервер принял старт, но таймер не идёт',
    'never_started': 'Видимая страница без идущего таймера',
    'stopped_while_active': 'Таймер остановился, а игрок продолжает решать',
    'return_not_signalled': 'Страница снова видна, но браузер не прислал visibilitychange',
}
# Only these diagnostics are kept; anything else from the client is dropped.
DETAIL_KEYS = (
    'online', 'visibility', 'status', 'authoritative', 'start_attempts',
    'start_failed', 'delivery_failed', 'awaiting_server', 'resume_required',
    'manually_paused', 'idle_paused', 'queue_length', 'queue_stalled',
    'last_action', 'last_status', 'last_error', 'last_network',
    'last_error_name', 'last_failure_age_s', 'start_failures',
    'failed_start_rounds', 'stopped_for_s', 'session_id', 'capability',
    'page_age_s', 'response_status', 'hidden_via', 'hidden_age_s',
    'visible_via', 'visible_age_s', 'frozen_age_s', 'request_timeout_s',
    'last_ok_age_s', 'site_ok_age_s', 'boot_stage', 'built_at_server_ms',
)
DETAIL_VALUE_MAX = 120
PER_ACTOR_WINDOW_S = 6 * 60 * 60
GLOBAL_ALERTS_PER_HOUR = 30
# No answer from the server for this long while the last send failed on the
# network: the player's connection was down (iOS Brave, 2026-11-21: nothing
# reached the proxy for 3.5 min, then the IP changed). Logged, not alerted.
# When the client also probed the rest of the site (site_ok_age_s), that has
# to have been silent too: otherwise only the timer endpoint was failing.
NETWORK_OUTAGE_MIN_S = 90
# A report that reached us this long after the browser built it (dated on our
# clock, built_at_server_ms) was held back by the player's link. iOS Safari,
# 2026-12-14 (/ladder/160/): every request was held for minutes, a probe got
# through in a short flush in between, and the report itself arrived 88 s
# late together with thirty other requests, all answered at once.
REPORT_HELD_MIN_S = 30


def sanitize_details(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    details = {}
    for key in DETAIL_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)):
            details[key] = value
        else:
            details[key] = str(value)[:DETAIL_VALUE_MAX]
    return details


def _silent_for_outage(age) -> bool:
    return (
        isinstance(age, (int, float))
        and not isinstance(age, bool)
        and age >= NETWORK_OUTAGE_MIN_S
    )


def report_held_s(details: dict, now_ms: int | None = None):
    built_at = details.get('built_at_server_ms')
    if not isinstance(built_at, (int, float)) or isinstance(built_at, bool) or built_at <= 0:
        return None
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return max(0, round((now_ms - built_at) / 1000))


def is_network_outage(details: dict) -> bool:
    if details.get('last_network') is not True:
        return False
    held_s = details.get('held_s')
    if isinstance(held_s, (int, float)) and not isinstance(held_s, bool) and held_s >= REPORT_HELD_MIN_S:
        return True
    if not _silent_for_outage(details.get('last_ok_age_s')):
        return False
    site_age = details.get('site_ok_age_s')
    return site_age is None or _silent_for_outage(site_age)


def _actor_label(request) -> tuple[str, str]:
    """Return (throttle key, HTML label for the admin chat) for the reporting player."""
    from games.ops.telegram.bot.people import anon_html, user_html

    user = getattr(request, 'user', None)
    if user is not None and getattr(user, 'is_authenticated', False):
        return 'user:{}'.format(user.pk), user_html(user)
    anon_key = str(gameplay_anon_key(request) or '')
    if anon_key:
        return 'anon:{}'.format(anon_key[:64]), anon_html(anon_key)
    return 'unknown', 'неизвестный игрок'


def _alert_allowed(actor_key: str, path: str, reason: str) -> bool:
    """One alert per player, page and reason per window; a global hourly cap."""
    try:
        if not cache.add(
            'daily_timer_report:{}:{}:{}'.format(actor_key, path, reason),
            1,
            timeout=PER_ACTOR_WINDOW_S,
        ):
            return False
        global_key = 'daily_timer_report:global'
        cache.add(global_key, 0, timeout=60 * 60)
        return int(cache.incr(global_key)) <= GLOBAL_ALERTS_PER_HOUR
    except Exception:
        logger.exception('event=daily_timer_report_throttle_failed')
        return False


def _alert_text(*, reason, actor_label, path, details, user_agent) -> str:
    browser = '{} {} · {}'.format(
        user_agent.get('browser_family') or '?',
        user_agent.get('browser_major') or '',
        user_agent.get('os_family') or '?',
    )
    return '\n'.join([
        '⏱ <b>Таймер решения не идёт</b>',
        '',
        'Причина: {}'.format(html.escape(CLIENT_REPORT_REASONS[reason])),
        'Игрок: {}'.format(actor_label),
        'Страница: <code>{}</code>'.format(html.escape(path)),
        'Браузер: {}'.format(html.escape(browser)),
        'Диагностика: <code>{}</code>'.format(html.escape(
            json.dumps(details, ensure_ascii=False, sort_keys=True)[:1500]
        )),
    ])


def handle_client_report(request, payload: dict) -> tuple[bool, str]:
    """Log and alert one client report. Returns (accepted, error code)."""
    reason = payload.get('reason')
    if reason not in CLIENT_REPORT_REASONS:
        return False, 'bad_reason'
    details = sanitize_details(payload.get('details'))
    held_s = report_held_s(details)
    details.pop('built_at_server_ms', None)
    if held_s is not None:
        details['held_s'] = held_s
    path = (getattr(request, 'path', '') or '')[:200]
    actor_key, actor_label = _actor_label(request)
    network_outage = is_network_outage(details)
    log_auth_event(
        'daily_timer_client_report',
        request,
        reason=reason,
        actor=actor_key,
        network_outage=network_outage,
        details=details,
    )
    if not network_outage and _alert_allowed(actor_key, path, reason):
        try:
            from games.ops.telegram.bot.alerts import publish_admin_alert

            publish_admin_alert(
                alert='daily_timer_client_report',
                dedupe_key='telegram.admin_alert:daily_timer_client_report:{}:{}:{}'.format(
                    actor_key, path, reason,
                ),
                payload={'text': _alert_text(
                    reason=reason,
                    actor_label=actor_label,
                    path=path,
                    details=details,
                    user_agent=normalized_user_agent(request.META.get('HTTP_USER_AGENT')),
                )},
            )
        except Exception:
            logger.exception('event=daily_timer_report_alert_failed reason=%s', reason)
    return True, ''
