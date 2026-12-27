# Карточки разделов на главной (Лесенки, замены, стены, палиндромы, десяточки).

from __future__ import annotations

import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone
from django.utils.safestring import mark_safe

from games.daily.catalog.alphabetty import (
    ALPHABETTY_GAME_ID,
    filter_published_alphabetty_links,
)
from games.daily.catalog.ladder import (
    LADDER_GAME_ID,
    filter_published_ladder_links,
)
from games.daily.catalog.week_task import (
    WEEK_TASK_GAME_ID,
    filter_published_week_task_links,
)
from games.daily.catalog.word_salad import (
    filter_published_word_salad_links,
)
from games.daily.page.section import (
    WORD_SALAD_GAME_ID,
    filter_published_links,
    is_scheduled_game,
)
from games.daily.registry import DAILY_GAME_REGISTRY
from games.sections.paths import section_hub_path, section_last_path
from games.site.ui_copy import ui_lang_for_game

_DES_GAME_ID_RE = re.compile(r'^des(\d+)$')

MOSCOW = ZoneInfo('Europe/Moscow')

# Canonical order shared by the hub and the section navbar.  The template
# inserts the separate «Десяточки» item between the two slices below.
SECTION_HUB_ORDER = (WORD_SALAD_GAME_ID, 'alphabetty', 'ladder', 'week_task', 'replacements', 'walls', 'palindromes')

# Карточки ежедневных игр на главной, в две колонки: все игры реестра в его
# порядке. Адвент-календарь и Криптики показываются не всегда
# (``hide_before_start`` / ``visible_from`` в SECTION_HUB_META); при нечётном
# числе карточек последняя на всю ширину.
HUB_DAILY_SECTION_IDS = tuple(definition.game_id for definition in DAILY_GAME_REGISTRY.all())
# «Задание недели» пока оставляем в полном каталоге и support-консоли, но
# скрываем из публичного хаба и верхней навигации. Это позволяет вернуть блок
# без миграций и не затрагивает уже опубликованные задания.
HUB_FROM_DESYATOCHKI_SECTION_IDS = tuple(
    game_id for game_id in SECTION_HUB_ORDER[3:] if game_id != WEEK_TASK_GAME_ID
)
WEEK_TASK_HUB_ID = WEEK_TASK_GAME_ID

# Навигация повторяет порядок карточек на главной (порядок реестра):
# Лесенка, Салатик, Цензурка, Криптик, Алфавитка, Порошки, адвент.
DAILY_NAV_SECTION_IDS = (
    LADDER_GAME_ID, WORD_SALAD_GAME_ID, 'censorly', 'cryptic', ALPHABETTY_GAME_ID, 'poroshki', 'advent',
)

# Порядок и короткие формулировки именно для первого знакомства. Навигация
# сохраняет привычный порядок, а onboarding всегда начинает с Салатика.
ONBOARDING_GAME_IDS = (WORD_SALAD_GAME_ID, 'alphabetty', 'ladder', 'censorly')
ONBOARDING_GAME_META = {
    WORD_SALAD_GAME_ID: {
        'title': 'Салатик',
        'analytics_game': 'salad',
        'badge': 'Рекомендуем начать здесь',
        'description': 'Найдите слова в сетке 4×4. Простые правила, но есть над чем подумать.',
        'duration': '5–10 минут',
        'cta_label': 'Начать Салатик',
        'start_title': 'Начните с Салатика',
        'start_description': 'Найдите слова в сетке 4×4. Правила понятны за минуту.',
        'start_duration': '5–10 минут',
    },
    'alphabetty': {
        'title': 'Алфавитка',
        'analytics_game': 'alphabetty',
        'badge': 'Самая простая',
        'description': 'Угадайте слово, постепенно сужая диапазон по алфавиту.',
        'duration': '',
        'cta_label': 'Начать Алфавитку',
        'start_title': 'Начните с Алфавитки',
        'start_description': 'Угадайте загаданное слово: каждая догадка сужает диапазон по алфавиту.',
        'start_duration': '2–5 минут',
    },
    'ladder': {
        'title': 'Лесенка',
        'analytics_game': 'ladder',
        'badge': 'Посложнее',
        'description': 'Восстановите цепочку связанных слов.',
        'duration': '',
        'cta_label': 'Попробовать Лесенку',
        'start_title': 'Начните с Лесенки',
        'start_description': 'Восстановите цепочку связанных слов по подсказкам. Для первого раза есть обучение на минуту.',
        'start_duration': '5–10 минут',
    },
    'censorly': {
        'title': 'Цензурка',
        'analytics_game': 'censorly',
        'badge': 'Для любителей Википедии',
        'description': 'Угадайте статью Википедии, в которой скрыты все слова: называйте слова — и они проявляются.',
        'duration': '',
        'cta_label': 'Попробовать Цензурку',
        'start_title': 'Начните с Цензурки',
        'start_description': 'Угадайте статью Википедии, в которой скрыты все слова.',
        'start_duration': '',
    },
}

# ph_icon — имя Phosphor без префикса (класс: `ph ph-{name}`); emoji icon — legacy/share.
# description — подпись карточки на главной и текст превью ссылки в мессенджерах
# (одна и та же строка); без «каждый день»: превью показывают и у ссылки на
# конкретный выпуск. У адвента описание на английском, как и его задания.
SECTION_HUB_META = {
    'ladder': {
        'icon': '🪜',
        'ph_icon': 'ladder',
        'title': 'Лесенки',
        'description': 'Восстановите цепочку слов: подсказки перемешаны, каждая связывает два соседних слова.',
        'cta_today': 'Сегодняшняя Лесенка',
        'cta_latest': 'Последняя Лесенка',
        'all_link_label': 'Все Лесенки →',
        'soon_text': 'Новая Лесенка — каждый день.',
        'wide': False,
        'format_credit_url': 'https://raddle.quest',
        'format_credit_name': 'raddle.quest',
        'format_credit_text': 'лесенок',
        'create_url_name': 'new_create_ladder',
        'create_label': 'Создать свою Лесенку',
    },
    WORD_SALAD_GAME_ID: {
        'icon': '🥗',
        'ph_icon': 'bowl-food',
        'title': 'Салатики',
        'pager_label': 'Салатик',
        'description': 'Найдите в сетке 4×4 все слова на одну тему, проводя дорожки по соседним буквам.',
        'cta_today': 'Сегодняшний Салатик',
        'cta_latest': 'Последний Салатик',
        'all_link_label': 'Все Салатики →',
        'soon_text': 'Новый Салатик — каждый день.',
        'format_credit_url': 'https://wordsalad.online',
        'format_credit_name': 'wordsalad.online',
        'format_credit_text': 'Салатиков',
        'create_url_name': 'new_create_salad',
        'create_label': 'Создать свой Салатик',
    },
    'alphabetty': {
        'icon': '🔤',
        'ph_icon': 'text-aa',
        'title': 'Алфавитки',
        'description': 'Угадайте существительное: после каждой догадки видно, раньше оно по алфавиту или позже.',
        'cta_today': 'Сегодняшняя Алфавитка',
        'cta_latest': 'Последняя Алфавитка',
        'all_link_label': 'Все Алфавитки →',
        'soon_text': 'Новая Алфавитка — каждый день.',
        'format_credit_url': 'https://alphaguess.com',
        'format_credit_name': 'alphaguess.com',
        'format_credit_text': 'алфавиток',
        'create_url_name': 'new_create_alphabetty',
        'create_label': 'Создать свою Алфавитку',
    },
    'censorly': {
        'icon': '📰',
        'ph_icon': 'newspaper',
        'title': 'Цензурки',
        'description': 'Угадайте статью русской Википедии, в которой скрыты все слова: называйте слова, и они проявляются.',
        'cta_today': 'Сегодняшняя Цензурка',
        'cta_latest': 'Последняя Цензурка',
        'all_link_label': 'Все Цензурки →',
        'soon_text': 'Новая Цензурка — каждый день.',
        'format_credit_url': 'https://redactle.net',
        'format_credit_name': 'redactle.net',
        'format_credit_text': 'цензурок',
        'create_url_name': 'new_create_censorly',
        'create_label': 'Создать свою Цензурку',
    },
    'replacements': {
        'icon': '🔄',
        'ph_icon': 'swap',
        'title': 'Замены',
        'description': 'В тексте некоторые слова заменены другими. Восстановите исходные.',
        'cta_latest': 'Последние замены',
        'all_link_label': 'Все замены →',
        'wide': True,
    },
    'walls': {
        'icon': '🧱',
        'ph_icon': 'wall',
        'title': 'Стены',
        'description': 'Разделите 16 объектов на 4 категории по 4 объекта.',
        'cta_latest': 'Последняя стена',
        'all_link_label': 'Все стены →',
    },
    'palindromes': {
        'icon': '🪞',
        'ph_icon': 'arrows-in-line-horizontal',
        'title': 'Палиндромы',
        'description': 'Восстановите фразу, которая одинаково читается слева направо и справа налево.',
        'cta_latest': 'Последний палиндром',
        'all_link_label': 'Все палиндромы →',
    },
    'week_task': {
        'icon': '⭐',
        'ph_icon': 'star',
        'title': 'Задание недели',
        'description': 'Избранное сложное задание из одной из прошлых Десяточек.',
        'cta_today': 'Задание этой недели',
        'cta_latest': 'Последнее задание недели',
        'all_link_label': 'Все задания недели →',
        'soon_text': 'Новое задание — по понедельникам.',
        'soon_emphasis': True,
    },
    # Название и описание задаются в support-консоли и хранятся на игре
    # (Game.name, Game.tags['section_description']); здесь только запасные.
    'advent': {
        'icon': '🎄',
        'ph_icon': 'tree-evergreen',
        'title': 'New Year Hunt',
        # Подпись под иконкой в шапке: полное название не влезает.
        'nav_caption': 'Hunt',
        'description': 'A New Year puzzle hunt: hard puzzles where you may use the internet.',
        'cta_today': 'Задание дня',
        'cta_latest': 'Последнее задание',
        'all_link_label': 'Все задания →',
        'soon_text': 'Новое задание каждый день.',
        'soon_emphasis': True,
        'hide_before_start': True,
        'title_from_game': True,
    },
    'cryptic': {
        'icon': '🔑',
        'ph_icon': 'key',
        'title': 'Криптики',
        'description': 'Хитрая словесная загадка: в подсказке обычно спрятаны и определение слова, и способ его собрать.',
        'cta_today': 'Сегодняшний Криптик',
        'cta_latest': 'Последний Криптик',
        'all_link_label': 'Все Криптики →',
        'soon_text': 'Скоро!',
        'soon_emphasis': True,
        'archive_empty_text': 'Скоро!',
        # Карточка «Скоро!» появляется с этой даты (МСК), запуск — по расписанию.
        'visible_from': '2026-12-01',
        'title_from_game': True,
        # Своя подпись вместо «Автор формата — …»: у криптиков автор — не сайт.
        'format_credit_html': (
            'Криптики были придуманы 100 лет назад '
            '<a href="https://en.wikipedia.org/wiki/Edward_Powys_Mathers" '
            'target="_blank" rel="noopener noreferrer">Эдвардом Поуисом Мазерсом</a>, '
            'а похожий ежедневный формат на английском '
            'вы можете найти на <a href="https://minutecryptic.com" '
            'target="_blank" rel="noopener noreferrer">minutecryptic.com</a>'
        ),
        'create_url_name': 'ui_create_cryptic',
        'create_label': 'Создать свой Криптик',
        # Ссылку «Создать» показываем только после выхода первого криптика.
        'create_after_start': True,
        # Карточка «Скоро!» на главной — с visible_from, а в меню — с выхода №1.
        'nav_after_start': True,
    },
    'poroshki': {
        'icon': '🍚',
        'ph_icon': 'feather',
        'title': 'Порошки',
        'description': 'Закончите стишок-порошок: последняя строка из двух слогов рифмуется со второй.',
        'cta_today': 'Сегодняшний порошок',
        'cta_latest': 'Последний порошок',
        'all_link_label': 'Все порошки →',
        'soon_text': 'Скоро!',
        'soon_emphasis': True,
        'archive_empty_text': 'Скоро!',
        'visible_from': '2026-12-28',
        'title_from_game': True,
        'new_label': 'NEW',
        # Порошки чаще чужие: автор подписан у каждого, здесь — где их искать.
        'format_credit_html': (
            'Порошки — сетевой стихотворный жанр: четыре строки по 9, 8, 9 и 2 слога. '
            'Ещё больше порошков на <a href="https://poetory.ru" target="_blank" '
            'rel="noopener noreferrer">poetory.ru</a> и в телеграм-канале '
            '<a href="https://t.me/igraporoshki" target="_blank" rel="noopener noreferrer">igraporoshki</a>'
        ),
        'nav_after_start': True,
    },
}


def create_game_link_context(game_id, game=None, now=None):
    """Return the shared create-link data for games that accept submissions.

    A section with ``create_after_start`` shows the link only once its first
    edition is out; without ``game`` such a link stays hidden.
    """
    meta = SECTION_HUB_META.get(game_id) or {}
    route_name = meta.get('create_url_name')
    label = meta.get('create_label')
    if not route_name or not label:
        return {'create_url': None, 'create_label': ''}
    if meta.get('create_after_start') and not _section_started(game_id, game, now):
        return {'create_url': None, 'create_label': ''}
    return {'create_url': reverse(route_name), 'create_label': label}

def _section_started(game_id, game, now=None):
    from games.daily.page.section import schedule_for

    sched = schedule_for(game_id)
    if game is None or sched is None:
        return False
    first = sched.publish_at(game, 1)
    return first is not None and (now or timezone.now()) >= first


DESYATOCHKI_HUB_META = {
    'icon': '🔟',
    'ph_icon': 'puzzle-piece',
    'title': 'Десяточки',
    'description': 'Командные сложные игры, в которых можно пользоваться интернетом',
    'cta_today': 'Сегодняшняя Десяточка',
    'cta_latest': 'Последняя Десяточка',
    'all_link_label': 'Все десяточки →',
}


def section_icon(section_id):
    """Emoji of a hub section (Telegram messages, share lines), or empty string."""
    return (SECTION_HUB_META.get(section_id) or {}).get('icon') or ''


def section_ph_icon(section_id):
    """Phosphor icon name for a hub/nav section id, or empty string."""
    meta = SECTION_HUB_META.get(section_id) or (
        DESYATOCHKI_HUB_META if section_id == 'desyatochki' else None
    )
    if not meta:
        return ''
    return meta.get('ph_icon') or ''


def hidden_before_first_day(game, *, now=None) -> bool:
    """Раздел ещё не показывают на главной и в навигации.

    ``hide_before_start``: до выхода №1. ``visible_from``: до этой даты (МСК).
    """
    meta = SECTION_HUB_META.get(getattr(game, 'id', None)) or {}
    now = now or timezone.now()
    visible_from = meta.get('visible_from')
    if visible_from:
        from datetime import date

        from games.daily.page.section import moscow_midnight
        if now < moscow_midnight(date.fromisoformat(visible_from)):
            return True
    if not meta.get('hide_before_start'):
        return False
    from games.daily.page.section import publish_at_for

    first = publish_at_for(game, 1)
    return first is None or now < first


def section_tagline(game):
    """Подпись раздела: описание из настроек игры, иначе из SECTION_HUB_META.

    Одна строка и для карточки на главной, и для превью ссылки в мессенджерах.
    """
    return _tagline(getattr(game, 'id', None), getattr(game, 'tags', None))


def section_tagline_for(game_id):
    """section_tagline по id раздела: для превью ссылки, где игры под рукой нет."""
    from games.models import Game

    tags = Game.objects.filter(id=game_id).values_list('tags', flat=True).first()
    return _tagline(game_id, tags)


def _tagline(game_id, tags):
    custom = str((tags or {}).get('section_description') or '').strip()
    if custom:
        return custom
    return (SECTION_HUB_META.get(game_id) or {}).get('description') or ''


def section_nav_title(section_id):
    """Единственное число для навигации. У ежедневной игры его даёт реестр."""
    from games.daily.registry import get_daily_game

    definition = get_daily_game(section_id)
    if definition is not None and definition.short_title:
        return definition.short_title
    meta = SECTION_HUB_META.get(section_id) or {}
    return meta.get('nav_title') or meta.get('pager_label') or meta.get('title') or ''


def section_all_label(section_id):
    """«Все Лесенки» — подпись ссылки на хаб раздела, без стрелки."""
    meta = SECTION_HUB_META.get(section_id) or {}
    return (meta.get('all_link_label') or '').rstrip('→ ').strip()


def section_format_credit_context(section_id):
    """Подпись «автор формата» для футера ежедневной игры."""
    meta = SECTION_HUB_META.get(section_id) or {}
    url = meta.get('format_credit_url') or ''
    return {
        'daily_format_credit_url': url,
        'daily_format_credit_name': meta.get('format_credit_name') or '',
        'daily_format_credit_text': meta.get('format_credit_text') or '',
        'daily_format_credit_html': mark_safe(meta.get('format_credit_html') or ''),
    }


def _nav_waits_for_first(game) -> bool:
    """``nav_after_start``: раздел в меню только с выхода №1."""
    if not (SECTION_HUB_META.get(game.id) or {}).get('nav_after_start'):
        return False
    from games.daily.page.section import publish_at_for

    first = publish_at_for(game, 1)
    return first is None or timezone.now() < first


def daily_nav_items():
    """Ежедневные разделы в главной навигации в порядке главной страницы."""
    from games.models import Game
    from games.site.pages.hub import link_cache

    gated_ids = [
        sid for sid in DAILY_NAV_SECTION_IDS
        if (SECTION_HUB_META.get(sid) or {}).get('hide_before_start')
        or (SECTION_HUB_META.get(sid) or {}).get('visible_from')
        or (SECTION_HUB_META.get(sid) or {}).get('nav_after_start')
    ]
    gated_games = link_cache.cached(
        ('daily_nav_gated_games',),
        lambda: {game.id: game for game in Game.objects.filter(id__in=gated_ids)},
    ) if gated_ids else {}
    items = []
    for sid in DAILY_NAV_SECTION_IDS:
        if sid in gated_ids:
            game = gated_games.get(sid)
            if game is None or hidden_before_first_day(game) or _nav_waits_for_first(game):
                continue
        meta = SECTION_HUB_META.get(sid) or {}
        items.append({
            'id': sid,
            'url': section_hub_path(sid),
            'ph_icon': meta.get('ph_icon') or '',
            'title': section_nav_title(sid) or sid,
            'caption': meta.get('nav_caption') or section_nav_title(sid) or sid,
        })
    return items


def onboarding_followup_context(game_id):
    """Small next-step menu for a completed first daily onboarding game."""
    if game_id not in ONBOARDING_GAME_IDS:
        return {}
    if game_id == WORD_SALAD_GAME_ID:
        primary = {
            'game': 'alphabetty',
            'label': 'Ещё одна ежедневная игра',
            'title': 'Алфавитка',
            'description': 'Угадайте слово, сужая диапазон по алфавиту.',
            'url': section_last_path(ALPHABETTY_GAME_ID),
        }
        alternatives = [{
            'game': 'ladder',
            'title': 'Лесенка — если хочется сложнее',
            'url': section_last_path(LADDER_GAME_ID),
        }]
    elif game_id == ALPHABETTY_GAME_ID:
        primary = {
            'game': 'salad',
            'label': 'Ещё одна ежедневная игра',
            'title': 'Салатик',
            'description': 'Найдите слова в сетке 4×4.',
            'url': section_last_path(WORD_SALAD_GAME_ID),
        }
        alternatives = [{
            'game': 'ladder',
            'title': 'Лесенка — если хочется сложнее',
            'url': section_last_path(LADDER_GAME_ID),
        }]
    elif game_id == 'censorly':
        primary = {
            'game': 'ladder',
            'label': 'Ещё одна ежедневная игра',
            'title': 'Лесенка',
            'description': 'Восстановите цепочку связанных слов.',
            'url': section_last_path(LADDER_GAME_ID),
        }
        alternatives = [{
            'game': 'salad',
            'title': 'Салатик — найдите слова в сетке 4×4',
            'url': section_last_path(WORD_SALAD_GAME_ID),
        }]
    else:
        primary = {
            'game': 'salad',
            'label': 'Ещё одна ежедневная игра',
            'title': 'Салатик',
            'description': 'Найдите слова в сетке 4×4.',
            'url': section_last_path(WORD_SALAD_GAME_ID),
        }
        alternatives = [{
            'game': 'alphabetty',
            'title': 'Алфавитка — если хочется проще',
            'url': section_last_path(ALPHABETTY_GAME_ID),
        }]
    return {
        'onboarding_game': (
            'alphabetty' if game_id == ALPHABETTY_GAME_ID else game_id
        ),
        'onboarding_followup_primary': primary,
        'onboarding_followup_alternatives': alternatives,
        'onboarding_salad_archive_url': section_hub_path(WORD_SALAD_GAME_ID),
    }


def _newest_task_group_links(game):
    """Опубликованные круги раздела, новые сверху."""
    from games.models import GameTaskGroup

    qs = (
        GameTaskGroup.objects.filter(game=game)
        .select_related('task_group')
    )
    if game.id == LADDER_GAME_ID:
        qs = filter_published_ladder_links(qs, game)
    elif game.id == ALPHABETTY_GAME_ID:
        qs = filter_published_alphabetty_links(qs, game)
    elif game.id == WEEK_TASK_GAME_ID:
        qs = filter_published_week_task_links(qs, game)
    elif game.id == WORD_SALAD_GAME_ID:
        qs = filter_published_word_salad_links(qs, game)
    elif is_scheduled_game(game.id):
        qs = filter_published_links(qs, game)
    return GameTaskGroup.order_queryset_by_number(qs, reverse=True)


def get_training_section_hub_context(game):
    """Контекст карточки раздела (замены, стены, палиндромы)."""
    meta = SECTION_HUB_META[game.id]
    links = list(_newest_task_group_links(game))
    cta_number = links[0].number if links else None
    play_url = section_last_path(game.id) if cta_number else None
    return {
        'id': game.id,
        'icon': meta['icon'],
        'ph_icon': meta.get('ph_icon', ''),
        'title': meta['title'],
        'description': meta['description'],
        'cta_label': meta['cta_latest'] if cta_number else '',
        'cta_number': cta_number,
        'is_today': False,
        'play_url': play_url,
        'section_url': section_hub_path(game.id),
        'all_link_label': meta['all_link_label'],
        'status': 'latest' if cta_number else 'empty',
        'wide': bool(meta.get('wide')),
        'game': game,
    }


def get_source_desyatka_context(task_group, *, team=None):
    """
    Исходная Десяточка для круга раздела (Замены / Стены / Палиндромы).

    Круги хаба делят TaskGroup с игрой desN — по этой связи и находим источник.
    Возвращает dict с url / label / answers_url или None.
    """
    from games.models import Attempt, GameTaskGroup
    from games.ops.telegram.links import game_answers_url, game_play_path

    if task_group is None:
        return None
    tg_id = getattr(task_group, 'pk', None) or getattr(task_group, 'id', None)
    if not tg_id:
        return None

    candidates = (
        GameTaskGroup.objects
        .filter(task_group_id=tg_id, game__id__startswith='des')
        .select_related('game')
        .order_by('game__id')
    )
    link = None
    number = None
    for cand in candidates:
        m = _DES_GAME_ID_RE.match(str(cand.game_id))
        if m:
            link = cand
            number = m.group(1)
            break
    if link is None or link.game is None:
        return None

    game = link.game
    label = 'Десяточки {}'.format(number) if number else (
        (game.outside_name or game.name or game.id or '').strip() or str(game.id)
    )
    answers_url = ''
    raw_answers = game_answers_url(game) or ''
    if raw_answers and game.has_access(
        'see_answer',
        team=team,
        attempt=Attempt(time=timezone.now()),
    ):
        answers_url = raw_answers

    return {
        'game': game,
        'number': number,
        'label': label,
        'url': game_play_path(game),
        'answers_url': answers_url,
    }


def get_scheduled_section_hub_card(game, *, published_numbers, now=None):
    """Карточка ежедневного/еженедельного раздела на главной."""
    from games.daily.page.section import schedule_for

    game_id = game.id
    meta = SECTION_HUB_META[game_id]
    sched = schedule_for(game_id)
    published_numbers = set(published_numbers)
    ctx = sched.hub_context(game, published_numbers=published_numbers, now=now)
    prefix = game_id
    is_today = ctx.get(f'{prefix}_is_today', False)
    cta_number = ctx.get(f'{prefix}_cta_number')
    if is_today:
        cta_label = meta.get('cta_today') or ''
    elif cta_number:
        cta_label = meta.get('cta_latest') or ''
    else:
        cta_label = ctx.get(f'{prefix}_cta_label') or ''
    return {
        'id': game_id,
        'icon': meta['icon'],
        'ph_icon': meta.get('ph_icon', ''),
        'title': (
            (game.outside_name or game.name or meta['title'])
            if meta.get('title_from_game') else meta['title']
        ),
        'description': section_tagline(game),
        'cta_label': cta_label,
        'cta_number': cta_number,
        'is_today': is_today,
        'play_url': ctx.get(f'{prefix}_play_url'),
        'section_url': ctx.get(f'{prefix}_section_url'),
        'all_link_label': meta['all_link_label'],
        **create_game_link_context(game_id, game, now),
        'ui_lang': ui_lang_for_game(game_id),
        'status': ctx.get(f'{prefix}_status', 'empty'),
        'today_label': ctx.get(f'{prefix}_today_label'),
        'soon_text': meta.get('soon_text', ''),
        'soon_emphasis': bool(meta.get('soon_emphasis')),
        'wide': bool(meta.get('wide')),
        'game': game,
        'archive_count': len(published_numbers),
        # Internal view helper data. Templates do not render the numbers, but
        # /start/ uses them to validate an optional configured starter Salad.
        'published_numbers': published_numbers,
    }


def get_week_task_section_hub_card(game, *, published_numbers, now=None):
    """Карточка «Задание недели» на главной."""
    return get_scheduled_section_hub_card(
        game, published_numbers=published_numbers, now=now,
    )


def get_week_task_hub_card():
    """Совместимость: заглушка, если игры ещё нет."""
    meta = SECTION_HUB_META[WEEK_TASK_HUB_ID]
    return {
        'id': WEEK_TASK_HUB_ID,
        'icon': meta['icon'],
        'ph_icon': meta.get('ph_icon', ''),
        'title': meta['title'],
        'description': meta['description'],
        'cta_label': '',
        'cta_number': None,
        'is_today': False,
        'play_url': None,
        'section_url': section_hub_path(WEEK_TASK_HUB_ID),
        'all_link_label': '',
        'status': 'coming_soon',
        'soon_text': meta.get('soon_text', ''),
        'soon_emphasis': bool(meta.get('soon_emphasis')),
        'game': None,
    }


def get_ladder_section_hub_card(game, *, published_numbers, now=None):
    """Карточка Лесенки на главной из get_ladder_hub_context."""
    return get_scheduled_section_hub_card(
        game, published_numbers=published_numbers, now=now,
    )


def get_word_salad_section_hub_card(game, *, published_numbers, now=None):
    """Карточка Салатика на главной."""
    return get_scheduled_section_hub_card(
        game, published_numbers=published_numbers, now=now,
    )


def get_alphabetty_section_hub_card(game, *, published_numbers, now=None):
    """Карточка Алфавитки на главной."""
    return get_scheduled_section_hub_card(
        game, published_numbers=published_numbers, now=now,
    )


def _first_announced_desyatochka(games, *, now=None):
    """Ближайшая анонсированная десяточка для карточки на главной.

    Порядок выбора (как у публичного /des в Telegram):
    1) ближайшая будущая (ещё не стартовала);
    2) иначе идущая прямо сейчас;
    3) иначе закончившаяся менее суток назад;
    4) иначе None.
    """
    now = now or timezone.now()
    if not games:
        return None

    upcoming = [g for g in games if now < g.start_time]
    if upcoming:
        return min(upcoming, key=lambda g: (g.start_time, g.id))

    live = [g for g in games if g.start_time <= now <= g.end_time]
    if live:
        return max(live, key=lambda g: (g.start_time, g.id))

    day = timedelta(days=1)
    recent = [
        g for g in games
        if now > g.end_time and (now - g.end_time) < day
    ]
    if recent:
        return max(recent, key=lambda g: (g.end_time, g.id))

    return None


def _latest_started_desyatochka(games, *, now=None):
    """Самая новая игра, которая уже началась (доступна по прямому URL)."""
    now = now or timezone.now()
    for game in games:
        if now >= game.start_time:
            return game
    return None


def get_desyatochki_hub_context(games, *, now=None, base=''):
    """Карточка десяточек: последняя/сегодняшняя доступная игра по start_time.

    ``base`` — префикс проекта (например ``/glowbyte``); пустой для главной.
    """
    meta = DESYATOCHKI_HUB_META
    now = now or timezone.now()
    games_url = (base + '/games/') if base else '/games/'
    if not games:
        return {
            'icon': meta['icon'],
            'ph_icon': meta.get('ph_icon', ''),
            'title': meta['title'],
            'description': meta['description'],
            'cta_label': '',
            'is_today': False,
            'play_url': None,
            'section_url': games_url,
            'all_link_label': meta['all_link_label'],
            'status': 'empty',
            'announced_game': None,
            'announced_games': [],
        }

    announced_game = _first_announced_desyatochka(games, now=now)
    latest = _latest_started_desyatochka(games, now=now)
    if not latest:
        return {
            'icon': meta['icon'],
            'ph_icon': meta.get('ph_icon', ''),
            'title': meta['title'],
            'description': meta['description'],
            'cta_label': '',
            'is_today': False,
            'play_url': None,
            'section_url': games_url,
            'all_link_label': meta['all_link_label'],
            'status': 'empty',
            'announced_game': announced_game,
            'announced_games': [announced_game] if announced_game else [],
        }

    today_msk = now.astimezone(MOSCOW).date()
    start_msk = latest.start_time.astimezone(MOSCOW).date()
    is_today = start_msk == today_msk
    cta_label = meta['cta_today'] if is_today else meta['cta_latest']
    return {
        'icon': meta['icon'],
        'ph_icon': meta.get('ph_icon', ''),
        'title': meta['title'],
        'description': meta['description'],
        'cta_label': cta_label,
        'is_today': is_today,
        'play_url': f'{games_url}{latest.id}/',
        'section_url': games_url,
        'all_link_label': meta['all_link_label'],
        'status': 'today' if is_today else 'latest',
        'game': latest,
        'announced_game': announced_game,
        'announced_games': [announced_game] if announced_game else [],
    }
