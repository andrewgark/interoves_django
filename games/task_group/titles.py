"""Canonical user-facing titles for task groups and individual tasks."""

import html
import re

from django.utils.html import strip_tags

from games.daily.registry import daily_game_ids, get_daily_game

# Every daily game and the weekly task are titled «Лесенка №12».
NUMBERED_EDITION_GAME_IDS = daily_game_ids() | frozenset({'week_task'})


def _plain_text(value) -> str:
    text = html.unescape(strip_tags(str(value or '')))
    return ' '.join(text.split())


def raddle_share_title(game, task_group_number, task_number) -> str:
    project_id = str(getattr(game, 'id', '') or getattr(game, 'pk', '') or '')
    group_number = str(task_group_number or '').strip()
    task_number = str(task_number or '').strip()
    match = re.match(r'^des(\d+)$', project_id, re.IGNORECASE)
    if match:
        return 'Лесенка {}.{}.{}'.format(match.group(1), group_number, task_number)
    return 'Лесенка {}.{}'.format(group_number, task_number)


def edition_game_title(game) -> str:
    """Name of one numbered edition of the game, before its «№N».

    A section named in the plural titles one edition in the singular
    (``DailyGameDefinition.edition_title``): «Криптик №14» in «Криптики».
    """
    definition = get_daily_game(str(game.pk))
    if definition is not None and definition.edition_title:
        return definition.edition_title
    return game.outside_name or game.name or str(game.pk)


def task_group_page_title(game, placement) -> str:
    game_title = edition_game_title(game)
    if str(game.pk) in NUMBERED_EDITION_GAME_IDS:
        return '{} №{}'.format(game_title, placement.number)
    return '{}: {}'.format(game_title, placement.name)


def daily_edition_title(game, placement, play_number) -> str:
    """Title of one daily play page: the numbered edition, or a random/share-link play."""
    if placement is not None:
        return task_group_page_title(game, placement)
    return '{} #{}'.format(edition_game_title(game), play_number)


def task_display_name(game, task, *, placement=None) -> str:
    if placement is None and getattr(task, 'task_group_id', None):
        from games.models import GameTaskGroup
        placement = GameTaskGroup.objects.filter(
            game_id=game.pk, task_group_id=task.task_group_id,
        ).only('number', 'name').first()
    task_number = getattr(task, 'number', None) or getattr(task, 'pk', '')
    if placement is None:
        return '#{}'.format(task_number)
    if str(game.pk) in NUMBERED_EDITION_GAME_IDS:
        return _plain_text(task_group_page_title(game, placement))
    group_name = _plain_text(placement.name)
    group_label = '{}.'.format(placement.number)
    if group_name:
        group_label += ' {}'.format(group_name)
    return '{} ({})'.format(group_label, task_number)
