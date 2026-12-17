"""Reusable date/month model for archives of scheduled games."""

from __future__ import annotations

import calendar
from datetime import date
from urllib.parse import unquote, urlencode

from django.utils import timezone

from games.site.ui_copy import EN_MONTH_NAMES, ui_lang_for_game

MONTH_NAMES = (
    '', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь',
)
MONTH_NAMES_GENITIVE = (
    '', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
)


def archive_query_string(query_params, *, excluded=('month',)) -> str:
    """Encode request query parameters while omitting archive-owned keys."""
    values = []
    for key in query_params:
        if key in excluded:
            continue
        values.extend((key, value) for value in query_params.getlist(key))
    return urlencode(values)


def build_daily_archive_items(links, *, game_id, publish_at_for_number,
                              href_for_number, timezone_name,
                              number_for_link=None):
    """Build neutral calendar items from game-specific published links."""
    items = []
    for link in links:
        number = number_for_link(link) if number_for_link else link.number
        published_at = publish_at_for_number(number)
        if published_at is None:
            continue
        items.append({
            'date': published_at.astimezone(timezone_name).date(),
            'key': str(number),
            'number': number,
            'anchor': '{}-{}'.format(game_id, number),
            'href': href_for_number(number),
        })
    return items


# A month picked in the archive is remembered for a while in a per-game cookie
# (written by static/js/daily_archive.js), so returning from a puzzle to the
# hub keeps the player in the month they are working through. The cookie
# records the calendar month it was set in: once a new month starts it is
# ignored, so nobody is sent back to last month's archive.
REMEMBERED_MONTH_COOKIE_PREFIX = 'daily_archive_month_'
REMEMBERED_MONTH_MAX_AGE = 6 * 60 * 60


def remembered_month_cookie_name(game_id) -> str:
    return '{}{}'.format(REMEMBERED_MONTH_COOKIE_PREFIX, game_id)


def requested_archive_month(request, game_id, today):
    """Month from ``?month=``, else the one remembered during this calendar month."""
    explicit = request.GET.get('month')
    if explicit:
        return explicit
    # daily_archive.js writes the value with encodeURIComponent ('@' -> '%40');
    # Django hands cookie values over undecoded.
    raw = unquote(request.COOKIES.get(remembered_month_cookie_name(game_id)) or '')
    selected, _sep, saved_in = raw.partition('@')
    if parse_month(selected) and saved_in == month_key(today):
        return selected
    return None


def _with_remembered_month(context, *, requested_month, today, game_id):
    """Tell the page which month to remember: a non-current month chosen by the player."""
    if not context.get('daily_archive'):
        return context
    selected = context['daily_archive_month']
    current = month_key(today)
    remember = (
        selected != current
        and parse_month(requested_month) == context['daily_archive_selected']
    )
    context['daily_archive_remember_cookie'] = remembered_month_cookie_name(game_id)
    context['daily_archive_remember_value'] = '{}@{}'.format(selected, current) if remember else ''
    context['daily_archive_remember_max_age'] = REMEMBERED_MONTH_MAX_AGE
    return context


def prepare_daily_archive(request, links, *, game_id, publish_at_for_number,
                          href_for_number, timezone_name, game_label,
                          number_for_link=None, calendar_id=None):
    """Build the shared archive items and initial month selection for a hub."""
    items = build_daily_archive_items(
        links,
        game_id=game_id,
        publish_at_for_number=publish_at_for_number,
        href_for_number=href_for_number,
        timezone_name=timezone_name,
        number_for_link=number_for_link,
    )
    today = timezone.localdate()
    requested_month = requested_archive_month(request, game_id, today)
    context = build_daily_archive_context(
        items=items,
        requested_month=requested_month,
        today=today,
        archive_url=request.path,
        game_label=game_label,
        archive_query=archive_query_string(request.GET),
        calendar_id=calendar_id or 'daily-archive-{}'.format(game_id),
        lang=ui_lang_for_game(game_id),
    )
    return items, _with_remembered_month(
        context, requested_month=requested_month, today=today, game_id=game_id,
    )


def links_for_archive_month(links, selected, *, publish_at_for_number,
                            number_for_link=None, timezone_name=None):
    """Keep links in the selected archive month, preserving their input order."""
    if not selected:
        return list(links)
    selected_links = []
    for link in links:
        number = number_for_link(link) if number_for_link else link.number
        published_at = publish_at_for_number(number)
        if published_at is None:
            continue
        local_date = published_at.astimezone(timezone_name).date() if timezone_name else published_at.date()
        if (local_date.year, local_date.month) == selected:
            selected_links.append(link)
    return selected_links


def refresh_daily_archive_context(request, *, items, game_label, game_id,
                                  completed_keys=(), status_by_key=None,
                                  locked_keys=(), end_date=None):
    """Rebuild archive state after a hub has computed row completion and locks.

    ``end_date`` is the last day of a game that runs for a fixed period (the
    advent): the calendar marks the days after it as having no puzzle at all.
    """
    today = timezone.localdate()
    requested_month = requested_archive_month(request, game_id, today)
    context = build_daily_archive_context(
        items=items,
        requested_month=requested_month,
        today=today,
        archive_url=request.path,
        game_label=game_label,
        archive_query=archive_query_string(request.GET),
        calendar_id='daily-archive-{}'.format(game_id),
        completed_keys=completed_keys,
        status_by_key=status_by_key,
        locked_keys=locked_keys,
        lang=ui_lang_for_game(game_id),
        end_date=end_date,
    )
    return _with_remembered_month(
        context, requested_month=requested_month, today=today, game_id=game_id,
    )


def month_key(value: date) -> str:
    return value.strftime('%Y-%m')


def parse_month(value) -> tuple[int, int] | None:
    try:
        year, month = (int(part) for part in str(value).split('-', 1))
        if 1 <= month <= 12 and 1 <= year <= 9999:
            return year, month
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def build_daily_archive_context(*, items, requested_month=None, today=None,
                                archive_url='', game_label='Задание',
                                completed_keys=(), archive_query='',
                                status_by_key=None, locked_keys=(),
                                subscription_url='/subscription/',
                                calendar_id='daily-archive', lang=None,
                                end_date=None):
    """Build calendar/navigation context from neutral dated archive items."""
    today = today or date.today()
    english = lang == 'en'
    month_names = EN_MONTH_NAMES if english else MONTH_NAMES
    completed_keys = {str(key) for key in completed_keys}
    status_by_key = {str(key): value for key, value in (status_by_key or {}).items()}
    locked_keys = {str(key) for key in locked_keys}
    items = [item for item in items if isinstance(item.get('date'), date)]
    items_by_date = {item['date']: item for item in items}
    months = sorted({(item['date'].year, item['date'].month) for item in items})
    if not months:
        return {'daily_archive': False}

    requested = parse_month(requested_month)
    selected = requested if requested in months else (
        (today.year, today.month) if (today.year, today.month) in months else months[-1]
    )
    year, month = selected
    month_date = date(year, month, 1)

    def url_for(month_value):
        suffix = '&{}'.format(archive_query) if archive_query else ''
        return '{}?month={}{}'.format(archive_url, month_key(month_value), suffix)

    month_index = months.index(selected)
    previous = date(*months[month_index - 1], 1) if month_index else None
    following = date(*months[month_index + 1], 1) if month_index + 1 < len(months) else None

    def month_label(month_value):
        return '{} {}'.format(month_names[month_value.month], month_value.year)

    weeks = []
    for week in calendar.Calendar(firstweekday=0).monthdatescalendar(year, month):
        cells = []
        for day in week:
            item = items_by_date.get(day)
            available = item is not None and day.month == month
            completed = available and str(item.get('key')) in completed_keys
            archive_status = status_by_key.get(str(item.get('key'))) if available else None
            if completed:
                archive_status = 'solved'
            if english:
                label = '{} {}, {}, {}'.format(month_names[day.month], day.day, day.year, game_label)
            else:
                label = '{} {} {}, {}'.format(day.day, MONTH_NAMES[day.month].lower(), day.year, game_label)
            if item and item.get('number'):
                label += ' #{}'.format(item['number']) if english else ' №{}'.format(item['number'])
            after_end = (
                not available and end_date is not None
                and day > end_date and day.month == month
            )
            if completed:
                label += ', completed' if english else ', выполнено'
            elif available:
                label += ', not completed' if english else ', не выполнено'
            elif after_end:
                label += ', no puzzles after the last day' if english else ', после последнего дня заданий нет'
            else:
                label += ', no puzzle' if english else ', задания нет'
            cells.append({
                'date': day,
                'number': day.day,
                'is_current_month': day.month == month,
                'is_available': available,
                'is_completed': completed,
                'is_locked': available and str(item.get('key')) in locked_keys,
                'archive_status': archive_status,
                'is_today': day == today,
                'is_after_end': after_end,
                # A locked edition opens its own page: the edition behind the
                # Club paywall (games.club.access.archive), not /subscription/.
                'href': item.get('href') if available else '',
                'anchor': item.get('anchor') if available else '',
                'aria_label': label,
            })
        weeks.append(cells)

    return {
        'daily_archive': True,
        'daily_archive_month': month_key(month_date),
        'daily_archive_month_label': '{} {}'.format(month_names[month], year),
        'daily_archive_archive_label': (
            '{} {}'.format(EN_MONTH_NAMES[month], year) if english
            else '{} {}'.format(MONTH_NAMES_GENITIVE[month], year)
        ),
        'daily_archive_months': [
            {'key': '{}-{:02d}'.format(y, m), 'label': '{} {}'.format(month_names[m], y),
             'href': url_for(date(y, m, 1)), 'is_selected': (y, m) == selected}
            for y, m in months
        ],
        'daily_archive_previous': {
            'label': 'Previous month' if english else 'Предыдущий месяц', 'month_label': month_label(previous),
            'href': url_for(previous)
        } if previous else None,
        'daily_archive_next': {
            'label': 'Next month' if english else 'Следующий месяц', 'month_label': month_label(following),
            'href': url_for(following)
        } if following else None,
        'daily_archive_weeks': weeks,
        'daily_archive_after_end_hint': (
            (
                'No puzzles after {} {}'.format(EN_MONTH_NAMES[end_date.month], end_date.day) if english
                else 'После {} {} заданий нет'.format(end_date.day, MONTH_NAMES_GENITIVE[end_date.month])
            ) if end_date is not None else ''
        ),
        'daily_archive_url': archive_url,
        'daily_archive_calendar_id': calendar_id,
        'daily_archive_items': [item for item in items if item['date'].year == year and item['date'].month == month],
        'daily_archive_selected': selected,
    }
