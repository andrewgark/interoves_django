"""22:00 MSK admin review of the next day's recurring editions."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from django.db import IntegrityError
from django.utils import timezone

from games.daily.page.section import MOSCOW
from games.daily.registry import DAILY_GAME_REGISTRY
from games.models import Game, GameTaskGroup
from games.ops.telegram.bot.notify import send_admin_message
from games.ops.telegram.channels.puzzle_text import (
    GAME_LINES,
    PUZZLE_LINES,
    author_html,
    escape,
    first_task,
    single_answer_lines,
)
from games.ops.telegram.links import support_url
from games.ops.telegram.models import TelegramDailyReview

REVIEW_HOUR = 22
MONTHS_RU = (
    '', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
)
WEEKDAYS_RU = (
    'понедельник', 'вторник', 'среда', 'четверг',
    'пятница', 'суббота', 'воскресенье',
)

def _icon(definition) -> str:
    from games.sections.hub import section_icon

    return section_icon(definition.game_id)


def _label(definition) -> str:
    return '{} {}'.format(_icon(definition), definition.title).strip()


def _date_label(target_date: date) -> str:
    return '{}, {} {} {}'.format(
        WEEKDAYS_RU[target_date.weekday()],
        target_date.day,
        MONTHS_RU[target_date.month],
        target_date.year,
    )


def _runs_on(schedule, game, target_date: date) -> bool:
    """False outside a seasonal section's days (advent, Криптики).

    A seasonal section without a first day is between seasons; an everyday
    game without one is misconfigured and gets a warning instead.
    """
    end_date = getattr(schedule, 'end_date', None)
    start = schedule.publish_start(game)
    if start is None:
        return end_date is None
    if target_date < start.astimezone(MOSCOW).date():
        return False
    end = end_date(game) if end_date else None
    return end is None or target_date <= end


def _resolve_edition(schedule, target_date: date):
    game = Game.objects.filter(pk=schedule.game_id).first()
    if game is None:
        return None, None, None, 'игра не найдена'
    number = schedule.number_for_date(game, target_date)
    if number is None:
        return game, None, None, 'не настроена дата начала публикаций'
    link = (
        GameTaskGroup.objects
        .filter(game=game, number=str(number))
        .select_related('task_group')
        .first()
    )
    if link is None:
        return game, number, None, 'нет выпуска №{}'.format(number)
    return game, number, link, ''


def edition_section(definition, number: int, link: GameTaskGroup) -> tuple[list[str], bool]:
    """One edition: title, author, the puzzle with spoilers, a link to its /support page."""
    header = '{} <b>{} №{}</b>'.format(_icon(definition), escape(definition.title), number)
    task = first_task(link.task_group_id, definition.task_type or '')
    if task is None:
        return [header, '⚠️ Нет задания в выпуске.'], False
    lines_for = GAME_LINES.get(definition.game_id) or PUZZLE_LINES.get(definition.task_type, single_answer_lines)
    body, ready = lines_for(task)
    lines = [
        header,
        'Автор: {}'.format(author_html(task_group_id=link.task_group_id, link_id=link.pk, task=task)),
        *body,
        '',
        '<a href="{}">Открыть в /support</a>'.format(escape(support_url(definition.support_url_path))),
    ]
    return lines, ready


def _running(target_date: date):
    """Registry games with an edition due on ``target_date``, in registry order."""
    games = {game.pk: game for game in Game.objects.filter(pk__in=[d.game_id for d in DAILY_GAME_REGISTRY.all()])}
    return [
        definition for definition in DAILY_GAME_REGISTRY.all()
        if definition.game_id in games and _runs_on(definition.schedule, games[definition.game_id], target_date)
    ]


def _editions_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return 'выпуск'
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return 'выпуска'
    return 'выпусков'


def build_daily_review(target_date: date) -> tuple[str, dict]:
    """Return an HTML review and editor keyboard for one Moscow calendar date."""
    sections: list[list[str]] = []
    ready_count = 0
    definitions = _running(target_date)

    for definition in definitions:
        _game, number, link, error = _resolve_edition(definition.schedule, target_date)
        if error:
            sections.append([
                '{} <b>{}</b>'.format(_icon(definition), escape(definition.title)),
                '⚠️ {}'.format(escape(error)),
            ])
            continue
        lines, ready = edition_section(definition, number, link)
        sections.append(lines)
        ready_count += int(ready)

    lines = [
        '🗓 <b>Задания на завтра</b>',
        escape(_date_label(target_date)),
        '',
        'Публикация в 00:00 МСК. Ответы скрыты — нажмите, чтобы раскрыть.',
    ]
    for section in sections:
        lines.extend(['', '──────────', ''])
        lines.extend(section)
    lines.extend(['', '──────────', ''])
    if ready_count == len(definitions):
        lines.append('✅ Все {} {} на месте.'.format(len(definitions), _editions_word(len(definitions))))
    else:
        lines.append('⚠️ Готово выпусков: {} из {}. Проверьте предупреждения выше.'.format(
            ready_count, len(definitions),
        ))

    buttons = [
        {'text': _label(definition), 'url': support_url(definition.support_url_path)}
        for definition in definitions
    ]
    keyboard = {'inline_keyboard': [buttons[i:i + 3] for i in range(0, len(buttons), 3)]}
    return '\n'.join(lines), keyboard


def _in_review_window(msk_now: datetime) -> bool:
    # Cron runs every minute, but can be delayed by deploys or instance load.
    # Keep retrying through the rest of the Moscow day so a missed first few
    # ticks do not lose this date's review.
    return msk_now.hour >= REVIEW_HOUR


def process_daily_review_tick(now: datetime | None = None) -> dict[str, int]:
    """Send tomorrow's review once from 22:00 until midnight MSK."""
    now = now or timezone.now()
    msk_now = now.astimezone(MOSCOW)
    stats = {'sent': 0, 'skipped': 1}
    if not _in_review_window(msk_now):
        return stats

    target_date = msk_now.date() + timedelta(days=1)
    try:
        marker, created = TelegramDailyReview.objects.get_or_create(review_date=target_date)
    except IntegrityError:
        return stats
    if not created:
        return stats

    try:
        text, keyboard = build_daily_review(target_date)
        if send_admin_message(text, reply_markup=keyboard):
            stats['sent'] = 1
            stats['skipped'] = 0
            return stats
    except Exception:
        # The outer scheduler logs the traceback. Removing the claim lets the next
        # minute (or another EB host) retry safely.
        marker.delete()
        raise

    marker.delete()
    return stats
