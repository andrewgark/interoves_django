"""Phase 2 shadow: decide what Telegram would send, without calling the API.

The live cron remains the sender until cutover.  Shadow must not take
``telegram_game_announcements`` or ``telegram_admin_report`` locks and must
not insert announcement or report rows.
"""

import logging
from contextlib import contextmanager
from contextvars import ContextVar

from django.utils import timezone

_shadow: ContextVar[bool] = ContextVar('telegram_shadow', default=False)
logger = logging.getLogger('application')


def telegram_shadow_active() -> bool:
    return _shadow.get()


@contextmanager
def telegram_shadow():
    token = _shadow.set(True)
    try:
        yield
    finally:
        _shadow.reset(token)


def run_admin_report_live(*, now):
    """Send the admin report for ``now`` (the schedule time, not the worker clock).

    Returns None when the cron lock is already held.
    """
    from games.ops.cron.lock import distributed_cron_lock
    from games.ops.telegram.bot.reports import process_admin_report_tick

    with distributed_cron_lock('telegram_admin_report', ttl_seconds=180) as acquired:
        if not acquired:
            return None
        return process_admin_report_tick(now=now)


def run_admin_alert_live(*, alert: str, payload: dict, dedupe_key: str = ''):
    """Send one already-validated alert from the integrations worker."""
    if alert == 'word_salad_submission':
        from games.ops.telegram.bot.notify import notify_admin_word_salad_submission_error

        return notify_admin_word_salad_submission_error(
            game_id=str(payload.get('game_id') or 'salad'),
            incident_id=str(payload.get('incident_id') or ''),
            deduplicate=True,
        )
    if alert == 'site_error':
        from games.ops.telegram.bot.notify import notify_admin_alert_message

        return notify_admin_alert_message(str(payload.get('text') or ''), dedupe_key=dedupe_key)
    if alert == 'club_subscription_attempt_failed':
        from games.ops.telegram.bot.notify import notify_admin_alert_message

        return notify_admin_alert_message(str(payload.get('text') or ''), dedupe_key=dedupe_key)
    if alert in (
        'club_renewal_failed', 'club_subscription_state', 'zero_duration_completion',
        'censorly_wikipedia_failure', 'daily_timer_client_report', 'merge_job_failed',
        'offline_play', 'task_data_invalid', 'subscription_gift',
    ):
        from games.ops.telegram.bot.notify import notify_admin_alert_message

        return notify_admin_alert_message(str(payload.get('text') or ''), dedupe_key=dedupe_key)
    if alert == 'censorly_word_report':
        from games.puzzles.censorly.article.reports import complete_report

        return complete_report(int(payload['report_id']))
    if alert == 'evening_report':
        from games.ops.reports.evening import run_evening_report

        return run_evening_report(payload)
    if alert == 'censorly_article_audit':
        # A message queued before this worker learned the shared alert name.
        from games.puzzles.censorly.article.audit import run_audit

        return run_audit(payload)
    text = str(payload.get('text') or '')
    if text:
        # The web can ship a new text alert before this worker learns its name.
        # Deliver it instead of retrying a message that would only reach the DLQ.
        from games.ops.telegram.bot.notify import notify_admin_alert_message

        logger.warning('admin alert delivered as plain text: unknown alert=%s', alert)
        return notify_admin_alert_message(text, dedupe_key=dedupe_key)
    raise ValueError('unsupported admin alert: {}'.format(alert))


def run_announcement_live(*, now):
    """Send announcements. Returns None when the cron lock is already held."""
    from games.ops.cron.telegram import telegram_cron_lock
    from games.ops.telegram.channels.scheduling import process_game_announcements

    with telegram_cron_lock() as acquired:
        if not acquired:
            return None
        stats = process_game_announcements(now=now)
        stats['notifications'] = _sweep_notifications()
        return stats


def _sweep_notifications():
    """Personal notifications and daily reminders due now; a failure must not fail the tick."""
    from games.notifications import daily, game_events, telegram

    stats = {}
    # Game events are urgent: their Telegram copies are queued right away.
    for name, sweep in (('games', game_events.sweep), ('inbox', telegram.sweep), ('daily', daily.sweep)):
        try:
            # The real clock, not the schedule time: these are sent now.
            stats[name] = sweep(now=timezone.now())
        except Exception:
            logger.exception('event=notification_sweep_tick_failed sweep=%s', name)
            stats[name] = {'error': 1}
    return stats


def run_announcement_shadow(*, now):
    from games.ops.telegram.channels.scheduling import process_game_announcements

    with telegram_shadow():
        return process_game_announcements(now=now)


def run_admin_report_shadow(*, now):
    """Use ``now`` as the schedule time, not the worker clock."""
    from games.ops.telegram.bot.notify import telegram_admin_configured
    from games.ops.telegram.bot.reports import report_periods, scheduled_report_kinds
    from games.ops.telegram.models import TelegramAdminReport

    scheduled = timezone.localtime(now)
    if scheduled.hour != 0 or not (25 <= scheduled.minute <= 29):
        return {'would_send': 0, 'skipped': 1, 'reason': 'outside_window'}
    if not telegram_admin_configured():
        return {'would_send': 0, 'skipped': 1, 'reason': 'not_configured'}
    would_send = 0
    for kind in scheduled_report_kinds(scheduled):
        kind, (start, end), _comparisons = report_periods(scheduled, kind)
        if TelegramAdminReport.objects.filter(
            report_type=kind, period_start=start, period_end=end,
        ).exists():
            continue
        logger.info(
            'telegram shadow would send admin report type=%s period_start=%s',
            kind, start.isoformat(),
        )
        would_send += 1
    if not would_send:
        return {'would_send': 0, 'skipped': 1, 'reason': 'already_sent'}
    return {'would_send': would_send, 'skipped': 0, 'reason': 'would_send'}
