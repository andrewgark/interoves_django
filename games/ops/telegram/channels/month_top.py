"""Monthly «best players» channel post.

On the 1st of each month the channel gets an album: one card per daily game
with the top of last month's results table, and a caption naming the
leaders. The admin hears about it the evening before, with a preview built
from the data so far and a button to skip the post.

Timeline (Moscow time):
- last day of the month, NOTICE_HOUR: preview to the admin chat;
- the 1st, SCHEDULE_HOUR: final cards go to the channel's «Отложенные»
  for PUBLISH_HOUR, and the admin gets the final version.

Rows come from the same saved monthly tables the site shows at
``/<game>/results/?month=YYYY-MM``, so the numbers match the site.
"""

from __future__ import annotations

import html
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.utils import timezone

from games.daily.page.section import MOSCOW
from games.ops.telegram.images.month_top import GameCard, TopList, TopRow, render_cards_png

logger = logging.getLogger('application')

NOTICE_HOUR = 18
SCHEDULE_HOUR = 12
PUBLISH_HOUR = 16
TOP_SIZE = 15
# The schedule tick retries every minute until this minute of SCHEDULE_HOUR,
# then tells the admin the tables were not ready.
SCHEDULE_GIVE_UP_MINUTE = 55

# The evening notice is retried too; from this minute a failure is reported.
NOTICE_ALERT_MINUTE = 5

# Claims in TelegramGameAnnouncement (on the ladder game), one per month.
KIND_NOTICE = 'month_top_notice:{}'
KIND_NOTICE_FAILED = 'month_top_notice_failed:{}'
KIND_POSTED = 'month_top_posted:{}'
KIND_CANCELLED = 'month_top_cancel:{}'
KIND_SKIP_REPORTED = 'month_top_skip:{}'
KIND_LATE_REPORTED = 'month_top_late:{}'

CALLBACK_DOMAIN = 'monthtop'

MONTHS_NOMINATIVE = (
    'январь', 'февраль', 'март', 'апрель', 'май', 'июнь',
    'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь',
)
MONTHS_GENITIVE = (
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
)


@dataclass(frozen=True)
class GameStyle:
    emoji: str
    accent: str
    # Accusative after «решили все N»: лесенку / лесенки / лесенок.
    release_forms: tuple[str, str, str]


# Card order follows the registry; a daily game with a results table but no
# style here is left out of the post.
GAME_STYLES = {
    'ladder': GameStyle('🪜', '#2f5a88', ('лесенку', 'лесенки', 'лесенок')),
    'salad': GameStyle('🥗', '#3d7f4a', ('салатик', 'салатика', 'салатиков')),
    'censorly': GameStyle('📰', '#8c2f2f', ('цензурку', 'цензурки', 'цензурок')),
    'alphabetty': GameStyle('🔤', '#6b4fa0', ('алфавитку', 'алфавитки', 'алфавиток')),
    'cryptic': GameStyle('🔑', '#9a6b1f', ('криптик', 'криптика', 'криптиков')),
    'poroshki': GameStyle('🪶', '#8a4f7d', ('порошок', 'порошка', 'порошков')),
    # Runs only in December; a month without its releases gets no card.
    'advent': GameStyle('🎄', '#1f6f78', ('задание', 'задания', 'заданий')),
}


# Left out of the «Во все N списков» line: a once-a-year hunt few people finish
# would otherwise leave nobody to cheer.
CHEER_EXCLUDED = frozenset({'advent'})


@dataclass(frozen=True)
class RankedRow:
    name: str
    is_anon: bool
    time_display: str
    attempts_display: str


@dataclass(frozen=True)
class GameBoard:
    game_id: str
    title: str
    perfect_count: int
    release_count: int
    player_count: int
    # (sort, rows): ('attempts', …) first for attempt-ranked games, then ('time', …).
    rankings: tuple[tuple[str, tuple[RankedRow, ...]], ...]
    ready: bool


@dataclass(frozen=True)
class MonthTop:
    month: date
    boards: tuple[GameBoard, ...]

    @property
    def ready(self) -> bool:
        return bool(self.boards) and all(board.ready for board in self.boards)


def month_key(month: date) -> str:
    return '{:04d}-{:02d}'.format(month.year, month.month)


def month_callback_id(month: date) -> int:
    return month.year * 100 + month.month


def month_from_callback_id(value: int) -> date:
    return date(value // 100, value % 100, 1)


def previous_month(day: date) -> date:
    return (day.replace(day=1) - timedelta(days=1)).replace(day=1)


def month_label(month: date) -> str:
    return '{} {}'.format(MONTHS_NOMINATIVE[month.month - 1], month.year)


def results_url(game_id: str, month: date) -> str:
    return 'interoves.com/{}/results/?month={}'.format(game_id, month_key(month))


def _attempts_display(value) -> str:
    return str(value).replace('.', ',')


def _is_perfect(row: dict, maximum) -> bool:
    try:
        return abs(float(row['score']) - float(maximum)) < 1e-6
    except (TypeError, ValueError):
        return False


def _read_board(game, definition, month: date) -> GameBoard:
    """Read the saved monthly table the way the results page does."""
    from django.contrib.auth.models import AnonymousUser
    from django.test import RequestFactory

    from games.results.standings.aggregate_leaderboard import build_aggregate_page

    factory = RequestFactory()
    sorts = ('attempts', 'time') if definition.leaderboard_metric == 'attempts' else ('time',)
    rankings = []
    perfect_count = release_count = player_count = 0
    ready = True
    for sort in sorts:
        perfect = []
        page = 1
        while True:
            request = factory.get('/', {'month': month_key(month), 'sort': sort, 'page': page})
            request.user = AnonymousUser()
            context = build_aggregate_page(request, game)
            if context.get('aggregate_month') != month:
                # No release of this game was published in that month.
                return GameBoard(definition.game_id, definition.title, 0, 0, 0, (), False)
            if context.get('aggregate_snapshot_preparing') or context.get('aggregate_snapshot_missing'):
                ready = False
            maximum = context['aggregate_window_max']
            release_count = len(context['aggregate_columns'])
            player_count = context['aggregate_page'].paginator.count
            rows = context['aggregate_rows']
            perfect.extend(row for row in rows if _is_perfect(row, maximum))
            if (not rows or not _is_perfect(rows[-1], maximum)
                    or not context['aggregate_page'].has_next()):
                break
            page += 1
        perfect_count = len(perfect)
        rankings.append((sort, tuple(
            RankedRow(
                name=row['actor_label'],
                is_anon=row['actor_kind'] == 'anon',
                time_display=row['time_display'] or '',
                attempts_display=_attempts_display(row['attempts']),
            )
            for row in perfect
        )))
    return GameBoard(
        game_id=definition.game_id,
        title=definition.title,
        perfect_count=perfect_count,
        release_count=release_count,
        player_count=player_count,
        rankings=tuple(rankings),
        ready=ready and release_count > 0,
    )


def build_month_top(month: date) -> MonthTop:
    from games.daily.registry import DAILY_GAME_REGISTRY
    from games.models import Game

    boards = []
    for definition in DAILY_GAME_REGISTRY.all():
        # Not ``capabilities.aggregate_results``: the hunt has a monthly table on
        # the site but stays out of the profile months that flag controls.
        if definition.game_id not in GAME_STYLES:
            continue
        game = Game.objects.filter(pk=definition.game_id).first()
        if game is None:
            continue
        board = _read_board(game, definition, month)
        if board.release_count:
            boards.append(board)
    return MonthTop(month=month, boards=tuple(boards))


def _value_key(sort: str, row: RankedRow) -> str:
    return row.attempts_display if sort == 'attempts' else row.time_display


def ranked_top(sort: str, rows: tuple[RankedRow, ...], size: int = TOP_SIZE) -> tuple[TopRow, ...]:
    """The first ``size`` rows; rows showing the same figure share a place.

    The site orders by exact values, so two players shown with «1:18» can sit
    on different rows; a card that numbers them 1 and 2 looks wrong.
    """
    out = []
    previous = None
    rank = 0
    for index, row in enumerate(rows[:size], start=1):
        key = _value_key(sort, row)
        if key != previous:
            rank = index
            previous = key
        out.append(TopRow(
            name=row.name,
            is_anon=row.is_anon,
            time_display=row.time_display,
            attempts_display=row.attempts_display,
            rank=rank,
        ))
    return tuple(out)


_LIST_HEADINGS = {'attempts': 'Меньше всего попыток', 'time': 'Быстрее всех'}


def build_cards(top: MonthTop) -> list[GameCard]:
    cards = []
    for board in top.boards:
        style = GAME_STYLES[board.game_id]
        lists = tuple(
            TopList(_LIST_HEADINGS[sort], ranked_top(sort, rows), sort)
            for sort, rows in board.rankings if rows
        )
        if not lists:
            continue
        cards.append(GameCard(
            game_title=board.title,
            month_label=month_label(top.month),
            accent=style.accent,
            perfect_count=board.perfect_count,
            release_count=board.release_count,
            release_forms=style.release_forms,
            player_count=board.player_count,
            lists=lists,
            footer_url=results_url(board.game_id, top.month),
        ))
    return cards


def _join_names(names: list[str], limit: int = 4) -> str:
    names = [html.escape(name) for name in names]
    if len(names) > limit:
        rest = len(names) - (limit - 1)
        names = names[:limit - 1] + ['ещё {} {}'.format(
            rest, _ru_plural(rest, 'игрок', 'игрока', 'игроков'))]
    if len(names) == 1:
        return names[0]
    return '{} и {}'.format(', '.join(names[:-1]), names[-1])


def _leaders(sort: str, rows: tuple[RankedRow, ...]) -> tuple[list[str], str]:
    best = _value_key(sort, rows[0])
    return [row.name for row in rows if _value_key(sort, row) == best], best


def build_caption(top: MonthTop) -> str:
    """HTML caption; stays under Telegram's 1024-character album caption limit."""
    lines = ['🏆 <b>Лучшие игроки {} {}</b>'.format(
        MONTHS_GENITIVE[top.month.month - 1], top.month.year,
    ), '']
    for board in top.boards:
        ranked = {sort: rows for sort, rows in board.rankings if rows}
        if not ranked:
            continue
        style = GAME_STYLES[board.game_id]
        parts = []
        if 'attempts' in ranked:
            names, value = _leaders('attempts', ranked['attempts'])
            parts.append('меньше всех попыток {} ({})'.format(_join_names(names), value))
        if 'time' in ranked:
            names, value = _leaders('time', ranked['time'])
            parts.append('быстрее всех {} ({})'.format(_join_names(names), value))
        lines.append('{} {}: {}'.format(style.emoji, html.escape(board.title), ', '.join(parts)))

    # Players named on every card's every list (anonymous rows have no name to cheer).
    list_count = 0
    seen = Counter()
    excluded = []
    for board in top.boards:
        if board.game_id in CHEER_EXCLUDED:
            if any(rows for _, rows in board.rankings):
                excluded.append(html.escape(_title_in_sentence(board.title)))
            continue
        for sort, rows in board.rankings:
            if not rows:
                continue
            list_count += 1
            for row in rows[:TOP_SIZE]:
                if not row.is_anon:
                    seen[row.name] += 1
    everywhere = [name for name, count in seen.items() if count == list_count]
    cheer = []
    if list_count > 1 and everywhere:
        # One name gets wording without a gender or a plural verb.
        phrase = (
            'Во все {} {}{} попали {}. Вы кошмар какие крутые 🔥' if len(everywhere) > 1
            else 'Во всех {} {}{} есть {}. Кошмар как круто 🔥'
        )
        forms = ('список', 'списка', 'списков') if len(everywhere) > 1 else ('списке', 'списках', 'списках')
        cheer = ['', phrase.format(
            list_count, _ru_plural(list_count, *forms),
            ' (не считая {})'.format(', '.join(excluded)) if excluded else '',
            _join_names(everywhere),
        )]
    footer = [
        '',
        'В списках только те, кто решил все задачи месяца; время и попытки '
        'считаем в среднем на одну задачу.',
        '',
        'Полные таблицы: ' + ', '.join(
            '<a href="https://{}">{}</a>'.format(
                results_url(board.game_id, top.month), html.escape(_title_in_sentence(board.title)),
            )
            for board in top.boards
        ),
    ]
    # Long names can push the album caption past Telegram's limit; the
    # cheer line is the first thing to go.
    for parts in (lines + cheer + footer, lines + footer):
        caption = '\n'.join(parts)
        if _visible_length(caption) <= CAPTION_LIMIT:
            return caption
    while len(lines) > 1 and _visible_length('\n'.join(lines)) > CAPTION_LIMIT:
        lines.pop()
    return '\n'.join(lines)


CAPTION_LIMIT = 1024


def _title_in_sentence(title: str) -> str:
    """«Лесенка» -> «лесенка»; an English name keeps its capitals."""
    return title if title.isascii() else title.lower()


def _visible_length(caption: str) -> int:
    """Length Telegram counts: text after HTML parsing, not the markup."""
    import re

    return len(html.unescape(re.sub(r'<[^>]+>', '', caption)))


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many


def render_month_top(top: MonthTop) -> tuple[list[bytes], str]:
    return render_cards_png(build_cards(top)), build_caption(top)


# --- Delivery --------------------------------------------------------------

def _claim_game():
    from games.models import Game

    return Game.objects.filter(pk='ladder').first()


def _has_mark(kind: str) -> bool:
    from games.ops.telegram.models import TelegramGameAnnouncement

    return TelegramGameAnnouncement.objects.filter(game_id='ladder', kind=kind).exists()


def _try_mark(kind: str) -> bool:
    from django.db import transaction

    from games.ops.telegram.models import TelegramGameAnnouncement

    game = _claim_game()
    if game is None:
        return False
    with transaction.atomic():
        _, created = TelegramGameAnnouncement.objects.get_or_create(game=game, kind=kind)
    return created


def _unmark(kind: str) -> None:
    from games.ops.telegram.models import TelegramGameAnnouncement

    TelegramGameAnnouncement.objects.filter(game_id='ladder', kind=kind).delete()


def is_cancelled(month: date) -> bool:
    return _has_mark(KIND_CANCELLED.format(month_key(month)))


def set_cancelled(month: date, cancelled: bool) -> None:
    kind = KIND_CANCELLED.format(month_key(month))
    if cancelled:
        _try_mark(kind)
    else:
        _unmark(kind)


def cancel_keyboard(month: date, cancelled: bool) -> dict:
    month_id = month_callback_id(month)
    if cancelled:
        button = {'text': '↩️ Всё-таки опубликовать', 'callback_data': '{}:resume:{}'.format(
            CALLBACK_DOMAIN, month_id)}
    else:
        button = {'text': '🚫 Не публиковать', 'callback_data': '{}:cancel:{}'.format(
            CALLBACK_DOMAIN, month_id)}
    return {'inline_keyboard': [[button]]}


def publish_at(month: date) -> datetime:
    """When the post about ``month`` goes out: the 1st of the next month."""
    following = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    return datetime(following.year, following.month, 1, PUBLISH_HOUR, tzinfo=MOSCOW)


def _when_label(moment: datetime) -> str:
    return '{} {} в {:02d}:{:02d}'.format(
        moment.day, MONTHS_GENITIVE[moment.month - 1], moment.hour, moment.minute,
    )


def _send_admin_album(pngs: list[bytes], caption: str) -> bool:
    from games.ops.telegram.transport.api import send_media_group
    from games.ops.telegram.transport.config import admin_chat_id

    if len(pngs) == 1:
        from games.ops.telegram.transport.api import send_photo

        return send_photo(admin_chat_id(), pngs[0], caption=caption) is not None
    return send_media_group(admin_chat_id(), pngs, caption=caption) is not None


def send_admin_preview(month: date, *, notice: bool = False, top: MonthTop | None = None) -> tuple[bool, str]:
    """Render the post about ``month`` and send it to the admin chat only."""
    from games.ops.telegram.bot.notify import send_admin_message
    from games.ops.telegram.transport.config import telegram_admin_configured

    if not telegram_admin_configured():
        return False, 'TELEGRAM_ADMIN_CHAT_ID / bot token not configured'
    top = top or build_month_top(month)
    if not top.boards:
        return False, 'Нет данных за {}'.format(month_key(month))
    pngs, caption = render_month_top(top)
    if not _send_admin_album(pngs, caption):
        return False, 'Не удалось отправить превью'
    if notice:
        text = (
            '🗓 Завтра, {when}, в канал уйдёт пост с лучшими игроками {month}. '
            'Выше превью по данным на сейчас: последние задачи месяца ещё решают, '
            'итоговые цифры посчитаю завтра в {schedule:02d}:00 и поставлю пост в отложенные.'
        ).format(
            when=_when_label(publish_at(month)),
            month=MONTHS_GENITIVE[month.month - 1],
            schedule=SCHEDULE_HOUR,
        )
        if not send_admin_message(text, reply_markup=cancel_keyboard(month, is_cancelled(month)), force=True):
            return False, 'Превью ушло, а сообщение с кнопкой нет'
    return True, 'ok'


def schedule_month_top(month: date, *, schedule_at: datetime | None = None,
                       top: MonthTop | None = None) -> dict:
    """Put the final album into the channel's «Отложенные» and show it to the admin."""
    from django.conf import settings

    from games.ops.telegram.bot.notify import send_admin_message
    from games.ops.telegram.transport.mtproto import schedule_channel_album_sync

    top = top or build_month_top(month)
    pngs, caption = render_month_top(top)
    schedule_at = schedule_at or publish_at(month)
    # A manual run counts too, so the cron on the 1st does not post it again.
    _try_mark(KIND_POSTED.format(month_key(month)))
    result = schedule_channel_album_sync(
        chat=settings.TELEGRAM_CHANNEL_CHAT_ID,
        photos=pngs,
        caption=caption,
        schedule_at=schedule_at,
    )
    _send_admin_album(pngs, caption)
    send_admin_message(
        '✅ Пост с лучшими игроками {} стоит в отложенных канала на {}. '
        'Если что-то не так, удалите его там.'.format(
            MONTHS_GENITIVE[month.month - 1], _when_label(schedule_at.astimezone(MOSCOW)),
        ),
        force=True,
    )
    return result


def process_month_top_tick(now: datetime | None = None) -> dict[str, int]:
    """Minute cron: the evening notice and the 1st-of-month scheduling."""
    from games.ops.telegram.bot.notify import send_admin_message
    from games.ops.telegram.channels.daily_post import channel_ready

    stats = {'notice': 0, 'scheduled': 0}
    msk = (now or timezone.now()).astimezone(MOSCOW)
    today = msk.date()

    if (today + timedelta(days=1)).day == 1 and msk.hour == NOTICE_HOUR:
        month = today.replace(day=1)
        kind = KIND_NOTICE.format(month_key(month))
        if _try_mark(kind):
            try:
                ok, message = send_admin_preview(month, notice=True)
            except Exception as exc:
                logger.exception('Month top notice failed for %s', month_key(month))
                ok, message = False, str(exc)
            if ok:
                stats['notice'] = 1
            else:
                logger.warning('Month top notice for %s not sent: %s', month_key(month), message)
                _unmark(kind)
                # Retried every minute, so a passing failure stays quiet; one that
                # lasts would otherwise surface only when the post itself fails.
                if (msk.minute >= NOTICE_ALERT_MINUTE
                        and _try_mark(KIND_NOTICE_FAILED.format(month_key(month)))):
                    send_admin_message(
                        '❌ Превью поста с лучшими игроками {} не отправляется: {}. '
                        'Завтра в {:02d}:00 пост может не собраться по той же причине.'.format(
                            MONTHS_GENITIVE[month.month - 1],
                            html.escape(str(message)[:300]), SCHEDULE_HOUR),
                        force=True,
                    )

    if today.day == 1 and msk.hour == SCHEDULE_HOUR:
        month = previous_month(today)
        key = month_key(month)
        if _has_mark(KIND_POSTED.format(key)):
            return stats
        if is_cancelled(month):
            if _try_mark(KIND_SKIP_REPORTED.format(key)):
                send_admin_message(
                    '🚫 Пост с лучшими игроками {} пропускаю, как вы просили.'.format(
                        MONTHS_GENITIVE[month.month - 1]),
                    force=True,
                )
            return stats
        if not channel_ready():
            return stats
        top = build_month_top(month)
        if not top.ready:
            if msk.minute >= SCHEDULE_GIVE_UP_MINUTE and _try_mark(KIND_LATE_REPORTED.format(key)):
                send_admin_message(
                    '⚠️ Месячные таблицы за {} ещё не собраны, пост с лучшими игроками '
                    'не поставлен. Когда будут готовы: '
                    '<code>manage.py telegram_month_top_post schedule --month {}</code>'.format(
                        key, key),
                    force=True,
                )
            return stats
        if not _try_mark(KIND_POSTED.format(key)):
            return stats
        try:
            schedule_month_top(month, top=top)
            stats['scheduled'] = 1
        except Exception as exc:
            # Keep the claim: a retry every minute could stack duplicate albums
            # in «Отложенные» if Telegram took the post but the reply was lost.
            logger.exception('Month top post failed for %s', key)
            send_admin_message(
                '❌ Не получилось поставить пост с лучшими игроками {}: {}. '
                'Проверьте «Отложенные» канала, потом: '
                '<code>manage.py telegram_month_top_post schedule --month {}</code>'.format(
                    MONTHS_GENITIVE[month.month - 1], html.escape(str(exc)[:300]), key),
                force=True,
            )
    return stats


def handle_month_top_callback(action: str, month_id: int, callback_id, chat_id, message_id) -> None:
    from games.ops.telegram.transport.api import answer_callback_query, edit_message_reply_markup

    try:
        month = month_from_callback_id(month_id)
    except ValueError:
        answer_callback_query(callback_id, 'Неверный месяц')
        return
    if action not in ('cancel', 'resume'):
        answer_callback_query(callback_id, 'Неизвестное действие')
        return
    if _has_mark(KIND_POSTED.format(month_key(month))):
        answer_callback_query(
            callback_id, 'Пост уже в отложенных канала, удалите его там', show_alert=True,
        )
        return
    cancelled = action == 'cancel'
    set_cancelled(month, cancelled)
    edit_message_reply_markup(chat_id, message_id, cancel_keyboard(month, cancelled))
    answer_callback_query(callback_id, 'Не опубликую' if cancelled else 'Опубликую по расписанию')
