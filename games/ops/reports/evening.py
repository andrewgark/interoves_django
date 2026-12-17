"""One minute-tick entry for the evening admin reports.

Each report says when it runs in Yerevan, how to find tomorrow's task (games
open at 00:00 Moscow), and how to build the messages. The background worker
only calls ``queue_due_evening_reports``. The integrations worker has one
alert, ``evening_report``, and reads the report name from the payload.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from django.core.cache import cache

logger = logging.getLogger('application')

YEREVAN = ZoneInfo('Asia/Yerevan')
ALERT = 'evening_report'
TELEGRAM_LIMIT = 4000
WINDOW_MINUTES = 10
# A second press of a console button does not queue a second run.
PRESS_SECONDS = 5 * 60
DEDUPE_SECONDS = 2 * 24 * 3600
# Matching starts 15 minutes after the homonym report. Wait, then go anyway.
DEPENDENCY_WAIT = timedelta(minutes=20)
DONE_SECONDS = 36 * 3600
PENDING_SECONDS = 3 * 3600

# Filled by ``reports()``. Heartbeat reads the long names without listing them.
_reports: list[EveningReport] = []
_loaded = False


@dataclass
class Target:
    task: object
    number: str
    title: str = ''


@dataclass
class ReportMessage:
    text: str
    reply_markup: dict | None = None


@dataclass
class RunOutcome:
    """What one report run produced. ``already_sent`` means the run delivered itself."""

    messages: list[ReportMessage] = field(default_factory=list)
    jev_calls: int = 0
    jev_usd: float = 0.0
    already_sent: bool = False
    ok: bool = True


@dataclass
class EveningReport:
    name: str
    hour: int
    minute: int
    resolve_target: Callable
    run: Callable
    window_minutes: int = WINDOW_MINUTES
    long: bool = True
    depends_on: tuple[str, ...] = ()
    release: Callable | None = None
    missing_text: Callable | None = None


def register(report: EveningReport) -> EveningReport:
    if any(item.name == report.name for item in _reports):
        return report
    _reports.append(report)
    return report


def reports() -> list[EveningReport]:
    """The production registry. Imports stay inside so polling can load this module lightly."""
    global _loaded
    if not _loaded:
        _loaded = True
        from games.puzzles.censorly.article.audit import matching_report
        from games.puzzles.censorly.article.homonyms import homonym_report
        from games.puzzles.salad.theme_audit import salad_report

        register(homonym_report())
        register(matching_report())
        register(salad_report())
    return list(_reports)


def long_report_names() -> tuple[str, ...]:
    return tuple(report.name for report in reports() if report.long)


def is_due(now: datetime, hour: int, minute: int, window_minutes: int = WINDOW_MINUTES) -> bool:
    """True when Yerevan local time is inside ``[hour:minute, +window)``.

    The window may cross midnight: a 23:55 start with 10 minutes is still due
    at 00:02.
    """
    local = now.astimezone(YEREVAN)
    start = hour * 60 + minute
    current = local.hour * 60 + local.minute
    end = start + window_minutes
    if end <= 24 * 60:
        return start <= current < end
    return current >= start or current < (end - 24 * 60)


def task_date(now: datetime):
    """The calendar day the report is about: tomorrow in Moscow, where the day opens."""
    from games.daily.page.section import MOSCOW

    return now.astimezone(MOSCOW).date() + timedelta(days=1)


def _dedupe_key(name: str, day) -> str:
    return 'evening:queued:{}:{}'.format(name, day.isoformat())


def _pending_key(name: str, day) -> str:
    return 'evening:pending:{}:{}'.format(name, day.isoformat())


def _done_key(name: str, task_id) -> str:
    return 'evening:done:{}:{}'.format(name, task_id)


def _press_key(name: str, task_id) -> str:
    return 'evening:press:{}:{}'.format(name, task_id)


def mark_done(name: str, task_id) -> None:
    if task_id:
        cache.set(_done_key(name, task_id), 1, DONE_SECONDS)


def dependency_ready(report: EveningReport, task_id, known: set[str]) -> bool:
    """A dependency that is not in this registry does not hold the report back."""
    for name in report.depends_on:
        if name not in known:
            continue
        if not cache.get(_done_key(name, task_id)):
            return False
    return True


def pack_messages(sections: list[ReportMessage], limit: int = TELEGRAM_LIMIT) -> list[ReportMessage]:
    """Split on line boundaries. A section's buttons stay on its last chunk."""
    messages: list[ReportMessage] = []
    buf: list[str] = []

    def length(lines: list[str]) -> int:
        if not lines:
            return 0
        return sum(len(line) for line in lines) + len(lines) - 1

    def flush(markup):
        nonlocal buf
        if not buf:
            return
        messages.append(ReportMessage('\n'.join(buf), markup))
        buf = []

    for section in sections:
        lines = (section.text or '').split('\n') or ['']
        for line in lines:
            if buf and length(buf) + 1 + len(line) > limit:
                flush(None)
            if not buf and len(line) > limit:
                # A single line longer than a message is cut; the last piece
                # stays in the buffer so this section's buttons stay with it.
                for start in range(0, len(line), limit):
                    piece = line[start:start + limit]
                    if start + limit < len(line):
                        messages.append(ReportMessage(piece, None))
                    else:
                        buf.append(piece)
                continue
            buf.append(line)
        flush(section.reply_markup)
    return messages


def _publish(report: EveningReport, payload: dict) -> bool:
    from games.ops.telegram.bot.alerts import publish_admin_alert

    payload = dict(payload)
    payload['report'] = report.name
    payload['long'] = bool(report.long)
    return publish_admin_alert(
        alert=ALERT,
        payload=payload,
        dedupe_key='{}:{}:{}'.format(ALERT, report.name, uuid.uuid4().hex[:8]),
    )


def _missing_payload(report: EveningReport, day) -> dict:
    if report.missing_text:
        text = report.missing_text(day)
    else:
        text = 'На {} задания для отчёта {} нет.'.format(day.isoformat(), report.name)
    return {'reason': 'scheduled', 'missing': text, 'task_id': '', 'number': ''}


def _consider(report: EveningReport, now: datetime, known: set[str]) -> bool:
    """Queue one report when it is due, or when its dependency wait has ended."""
    day = task_date(now)
    due = is_due(now, report.hour, report.minute, report.window_minutes)
    pending_key = _pending_key(report.name, day)
    pending = cache.get(pending_key)
    if not due and not pending:
        return False
    dedupe = _dedupe_key(report.name, day)
    if cache.get(dedupe):
        return False
    try:
        target = report.resolve_target(day)
    except Exception:
        logger.exception('event=evening_report_resolve_failed name=%s', report.name)
        return False
    if target is None:
        if not cache.add(dedupe, 1, DEDUPE_SECONDS):
            return False
        if not _publish(report, _missing_payload(report, day)):
            cache.delete(dedupe)
            return False
        cache.delete(pending_key)
        return True
    unmet = ()
    if not dependency_ready(report, target.task.pk, known):
        if pending is None:
            deadline = (now + DEPENDENCY_WAIT).isoformat()
            cache.add(pending_key, deadline, PENDING_SECONDS)
            pending = cache.get(pending_key) or deadline
        deadline = datetime.fromisoformat(pending)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=now.tzinfo)
        if now < deadline:
            return False
        unmet = report.depends_on
    if not cache.add(dedupe, 1, DEDUPE_SECONDS):
        return False
    payload = {
        'task_id': target.task.pk,
        'number': str(target.number or ''),
        'reason': 'scheduled',
    }
    if unmet:
        payload['unmet'] = list(unmet)
    if not _publish(report, payload):
        cache.delete(dedupe)
        return False
    cache.delete(pending_key)
    return True


def queue_due_evening_reports(now: datetime, *, registry: list[EveningReport] | None = None) -> list[str]:
    """Queue every report that should run at ``now``. One failure does not stop the others."""
    registry = list(registry if registry is not None else reports())
    known = {report.name for report in registry}
    queued = []
    for report in registry:
        try:
            if _consider(report, now, known):
                queued.append(report.name)
        except Exception:
            logger.exception('event=evening_report_queue_failed name=%s', report.name)
    return queued


def queue_report(name: str, task, *, reason: str = 'console', number: str = '') -> bool:
    """Console button. A second press within five minutes does not queue again."""
    report = next((item for item in reports() if item.name == name), None)
    if report is None:
        raise KeyError(name)
    if not cache.add(_press_key(name, task.pk), 1, PRESS_SECONDS):
        return False
    queued = _publish(report, {
        'task_id': task.pk,
        'number': str(number or ''),
        'reason': reason,
    })
    if not queued:
        cache.delete(_press_key(name, task.pk))
    return queued


def run_evening_report(payload: dict) -> bool:
    """Integrations worker: build the report and send it. Re-raises after logging."""
    name = str(payload.get('report') or '')
    report = next((item for item in reports() if item.name == name), None)
    if report is None:
        raise KeyError('unknown evening report: {}'.format(name))
    started = time.perf_counter()
    status = 'ok'
    jev_calls = 0
    jev_usd = 0.0
    completed = False
    try:
        if payload.get('missing'):
            from games.ops.telegram.bot.notify import send_admin_message

            status = 'missing'
            completed = True
            return send_admin_message(str(payload.get('missing') or ''), force=True)
        outcome = report.run(payload)
        if isinstance(outcome, list):
            outcome = RunOutcome(messages=outcome)
        elif not isinstance(outcome, RunOutcome):
            outcome = RunOutcome(already_sent=True, ok=bool(outcome))
        jev_calls = outcome.jev_calls
        jev_usd = outcome.jev_usd
        completed = True
        if outcome.already_sent:
            if not outcome.ok:
                status = 'undelivered'
                completed = False
            return outcome.ok
        delivered = True
        from games.ops.telegram.bot.notify import send_admin_message

        for message in pack_messages(outcome.messages):
            delivered = send_admin_message(
                message.text, reply_markup=message.reply_markup, force=True,
            ) and delivered
        if not delivered:
            status = 'undelivered'
        return delivered
    except Exception:
        status = 'error'
        logger.exception('event=evening_report name=%s task_id=%s status=error', name, payload.get('task_id'))
        raise
    finally:
        if report.release:
            try:
                report.release()
            except Exception:
                logger.exception('event=evening_report_release_failed name=%s', name)
        if completed and not payload.get('missing'):
            mark_done(name, payload.get('task_id'))
        logger.info(
            'event=evening_report name=%s task_id=%s status=%s jev_calls=%s jev_usd=%.4f duration_ms=%.0f',
            name, payload.get('task_id'), status, jev_calls, jev_usd, (time.perf_counter() - started) * 1000,
        )


def header_line(*, game: str, number: str, title: str, reason: str, seconds: float,
                jev_calls: int = 0, jev_usd: float = 0.0) -> list[str]:
    """The shared first lines of an evening report."""
    import html

    when = {'scheduled': 'по расписанию', 'console': 'из консоли'}.get(reason, reason or 'проверка')
    head = '{} №{} «{}»'.format(game, number, title) if number else '{} «{}»'.format(game, title)
    lines = [
        '<b>{}</b>'.format(html.escape(head)),
        '{}, {:.0f} с.'.format(when, seconds),
    ]
    if jev_calls:
        lines.append('Jev: {} новых вызовов, ${:.3f}'.format(jev_calls, jev_usd))
    return lines
