"""Общее расписание ежедневных / еженедельных разделов.

Лесенка, алфавитка, салатик и задание недели отличаются тегом старта, шагом
дней и парой UX-флагов. Календарь, эмбарго и CTA на главной — одни.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

WORD_SALAD_GAME_ID = 'salad'

MOSCOW = ZoneInfo('Europe/Moscow')


def count_label(n: int, game_id: str) -> str:
    """Бейдж на карточке раздела: «120 штук», «1 штука», «22 штуки»."""
    from games.site.pages.shared import _ru_plural_form_int
    from games.site.ui_copy import ui_lang_for_game, ui_ru_or_en

    ru_word = _ru_plural_form_int(n, 'штука', 'штуки', 'штук')
    en_word = 'puzzle' if n == 1 else 'puzzles'
    return f'{n} {ui_ru_or_en(ui_lang_for_game(game_id), ru_word, en_word)}'


def moscow_midnight(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=MOSCOW)


def parse_publish_start(raw) -> datetime | None:
    if not raw:
        return None
    if isinstance(raw, datetime):
        dt = raw
    else:
        s = str(raw).strip()
        if not s:
            return None
        if 'T' not in s and len(s) == 10:
            s = s + 'T00:00:00+03:00'
        try:
            dt = datetime.fromisoformat(s)
        except (TypeError, ValueError):
            return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, MOSCOW)
    try:
        return dt.astimezone(MOSCOW)
    except (OverflowError, ValueError):
        return None


@dataclass(frozen=True)
class DailySchedule:
    game_id: str
    publish_start_tag: str
    step_days: int = 1
    open_without_start: bool = False
    empty_hub_status: str = 'coming_soon'
    coming_soon_before_first: bool = False
    today_label_when: str = 'has_number'
    cta_today: str = ''
    cta_latest: str = ''
    daily_play_layout: bool = True

    def publish_start(self, game) -> datetime | None:
        tags = getattr(game, 'tags', None) or {}
        return parse_publish_start(tags.get(self.publish_start_tag))

    def number_for_date(self, game, d: date) -> int | None:
        start = self.publish_start(game)
        if start is None:
            return None
        days = (d - start.date()).days
        if days < 0:
            return None
        return days // self.step_days + 1

    def current_number(self, game, now: datetime | None = None) -> int | None:
        now = now or timezone.now()
        return self.number_for_date(game, now.astimezone(MOSCOW).date())

    def publish_at(self, game, number: int | str) -> datetime | None:
        start = self.publish_start(game)
        if start is None:
            return None
        try:
            n = int(number)
        except (TypeError, ValueError):
            return None
        if n < 1 or n > 100_000:
            return None
        try:
            return moscow_midnight(start.date()) + timedelta(days=self.step_days * (n - 1))
        except OverflowError:
            return None

    def is_published(self, game, number: int | str, now: datetime | None = None) -> bool:
        now = now or timezone.now()
        try:
            number = int(number)
        except (TypeError, ValueError):
            return False
        if number < 1 or number > 100_000:
            return False
        pub = self.publish_at(game, number)
        if pub is None:
            return self.open_without_start
        return now >= pub

    def filter_published(self, links, game, now: datetime | None = None):
        now = now or timezone.now()
        if hasattr(links, 'filter'):
            links = links.filter(is_deferred=False)
            published_pks = [
                link.pk for link in links
                if self.is_published(game, link.number, now)
            ]
            if not published_pks:
                return links.none()
            return links.filter(pk__in=published_pks)
        return [
            link for link in links
            if not getattr(link, 'is_deferred', False)
            and self.is_published(game, link.number, now)
        ]

    def visible_links(self, links, game, *, reverse=False, now: datetime | None = None):
        published = self.filter_published(links, game, now)
        from games.models import GameTaskGroup
        if hasattr(published, 'filter'):
            return GameTaskGroup.order_queryset_by_number(published, reverse=reverse)
        return GameTaskGroup.sorted_links(published, reverse=reverse)

    def hub_context(self, game, *, published_numbers: set[str] | None = None, now=None):
        now = now or timezone.now()
        today_num = self.current_number(game, now)
        start = self.publish_start(game)

        cta_number = None
        is_today = False
        cta_label = ''
        status = self.empty_hub_status

        if today_num is not None and published_numbers and str(today_num) in published_numbers:
            cta_number = str(today_num)
            is_today = True
            cta_label = self.cta_today
            status = 'today'
        elif published_numbers:
            published_ints = sorted(int(n) for n in published_numbers if str(n).isdigit())
            visible = [n for n in published_ints if self.is_published(game, n, now)]
            if visible:
                latest = visible[-1]
                cta_number = str(latest)
                if today_num is not None and latest == today_num:
                    is_today = True
                    cta_label = self.cta_today
                    status = 'today'
                else:
                    cta_label = self.cta_latest
                    status = 'latest'
        elif self.coming_soon_before_first:
            first = self.publish_at(game, 1)
            if start is None or (first is not None and now < first):
                status = 'coming_soon'

        from games.sections.paths import section_hub_path, section_last_path
        play_url = section_last_path(self.game_id) if cta_number else None
        section_url = section_hub_path(self.game_id)

        today_label = None
        if today_num is not None:
            if self.today_label_when != 'today_only' or is_today:
                today_label = count_label(today_num, self.game_id)

        prefix = self.game_id
        return {
            f'{prefix}_game': game,
            f'{prefix}_cta_number': cta_number,
            f'{prefix}_cta_label': cta_label,
            f'{prefix}_is_today': is_today,
            f'{prefix}_play_url': play_url,
            f'{prefix}_section_url': section_url,
            f'{prefix}_status': status,
            f'{prefix}_today_label': today_label,
            f'{prefix}_publish_start': start,
        }


LADDER_SCHEDULE = DailySchedule(
    game_id='ladder',
    publish_start_tag='ladder_publish_start',
    open_without_start=True,
    cta_today='Сегодняшняя лесенка',
    cta_latest='Последняя лесенка',
)

ALPHABETTY_SCHEDULE = DailySchedule(
    game_id='alphabetty',
    publish_start_tag='alphabetty_publish_start',
    cta_today='Сегодняшняя алфавитка',
    cta_latest='Последняя алфавитка',
    daily_play_layout=False,
)

CENSORLY_SCHEDULE = DailySchedule(
    game_id='censorly',
    publish_start_tag='censorly_publish_start',
    cta_today='Сегодняшняя цензурка',
    cta_latest='Последняя цензурка',
    daily_play_layout=False,
)

WORD_SALAD_SCHEDULE = DailySchedule(
    game_id=WORD_SALAD_GAME_ID,
    publish_start_tag='word_salad_publish_start',
    cta_today='Сегодняшний салатик',
    cta_latest='Последний салатик',
)

WEEK_TASK_SCHEDULE = DailySchedule(
    game_id='week_task',
    publish_start_tag='week_task_publish_start',
    step_days=7,
    empty_hub_status='empty',
    coming_soon_before_first=True,
    today_label_when='today_only',
    cta_today='Задание этой недели',
    cta_latest='Последнее задание недели',
)

@dataclass(frozen=True)
class BoundedDailySchedule(DailySchedule):
    """Ежедневное расписание с необязательным последним днём.

    Последний день лежит в ``Game.tags[end_date_tag]`` (YYYY-MM-DD, МСК).
    Выпуски с датой позже него не публикуются.
    """

    end_date_tag: str = ''

    def end_date(self, game) -> date | None:
        raw = str(((getattr(game, 'tags', None) or {}).get(self.end_date_tag) or '')).strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None

    def is_published(self, game, number: int | str, now: datetime | None = None) -> bool:
        if not super().is_published(game, number, now):
            return False
        end = self.end_date(game)
        if end is None:
            return True
        pub = self.publish_at(game, number)
        return pub is None or pub.astimezone(MOSCOW).date() <= end


ADVENT_SCHEDULE = BoundedDailySchedule(
    game_id='advent',
    publish_start_tag='advent_publish_start',
    end_date_tag='advent_end_date',
    empty_hub_status='empty',
    coming_soon_before_first=True,
    today_label_when='today_only',
    cta_today='Задание дня',
    cta_latest='Последнее задание',
)

CRYPTIC_SCHEDULE = BoundedDailySchedule(
    game_id='cryptic',
    publish_start_tag='cryptic_publish_start',
    end_date_tag='cryptic_end_date',
    empty_hub_status='empty',
    coming_soon_before_first=True,
    today_label_when='today_only',
    cta_today='Сегодняшний криптик',
    cta_latest='Последний криптик',
)

POROSHKI_SCHEDULE = BoundedDailySchedule(
    game_id='poroshki',
    publish_start_tag='poroshki_publish_start',
    end_date_tag='poroshki_end_date',
    empty_hub_status='empty',
    coming_soon_before_first=True,
    today_label_when='today_only',
    cta_today='Сегодняшний порошок',
    cta_latest='Последний порошок',
)

SCHEDULES: dict[str, DailySchedule] = {
    LADDER_SCHEDULE.game_id: LADDER_SCHEDULE,
    ALPHABETTY_SCHEDULE.game_id: ALPHABETTY_SCHEDULE,
    CENSORLY_SCHEDULE.game_id: CENSORLY_SCHEDULE,
    WORD_SALAD_SCHEDULE.game_id: WORD_SALAD_SCHEDULE,
    WEEK_TASK_SCHEDULE.game_id: WEEK_TASK_SCHEDULE,
    ADVENT_SCHEDULE.game_id: ADVENT_SCHEDULE,
    CRYPTIC_SCHEDULE.game_id: CRYPTIC_SCHEDULE,
    POROSHKI_SCHEDULE.game_id: POROSHKI_SCHEDULE,
}


def schedule_for(game_id) -> DailySchedule | None:
    if not game_id:
        return None
    return SCHEDULES.get(str(game_id))


def is_scheduled_game(game_id) -> bool:
    return schedule_for(game_id) is not None


def uses_daily_play_layout(game_id) -> bool:
    sched = schedule_for(game_id)
    return bool(sched and sched.daily_play_layout)


DAILY_TIMING_GAME_IDS = frozenset(SCHEDULES) | frozenset({
    'replacements',
    'walls',
    'palindromes',
})

DAILY_TEAM_TIMING_GAME_IDS = DAILY_TIMING_GAME_IDS - {
    ALPHABETTY_SCHEDULE.game_id,
    CENSORLY_SCHEDULE.game_id,
}


def is_daily_timing_game(game_id) -> bool:
    """Public section games whose solve duration uses active solving time.

    User-created offers and ordinary Desyatochka games remain outside this scope.
    """
    return str(game_id or '') in DAILY_TIMING_GAME_IDS


def is_daily_team_timing_game(game_id) -> bool:
    """Whether the current section play UI actually records Team gameplay."""
    return str(game_id or '') in DAILY_TEAM_TIMING_GAME_IDS


def scheduled_number_is_public(game, number, now: datetime | None = None) -> bool:
    """True, если номер уже вышел (или у игры нет расписания)."""
    sched = schedule_for(getattr(game, 'id', None))
    if sched is None:
        return True
    return sched.is_published(game, number, now)


def publish_at_for(game, number):
    sched = schedule_for(getattr(game, 'id', None))
    if sched is None:
        return None
    return sched.publish_at(game, number)


def current_number_for(game, now: datetime | None = None) -> int | None:
    sched = schedule_for(getattr(game, 'id', None))
    if sched is None:
        return None
    return sched.current_number(game, now)


def filter_published_links(links, game, now: datetime | None = None):
    sched = schedule_for(getattr(game, 'id', None))
    if sched is None:
        return links
    return sched.filter_published(links, game, now)


def visible_links(links, game, *, reverse=False, now: datetime | None = None):
    sched = schedule_for(getattr(game, 'id', None))
    if sched is None:
        from games.models import GameTaskGroup
        if hasattr(links, 'filter'):
            return GameTaskGroup.order_queryset_by_number(links, reverse=reverse)
        return GameTaskGroup.sorted_links(links, reverse=reverse)
    return sched.visible_links(links, game, reverse=reverse, now=now)
