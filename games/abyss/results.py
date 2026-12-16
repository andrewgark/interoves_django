"""«Таблица результатов» и «Статистика» задания из Бездны, как у ежедневных.

Адреса — от номера: /abyss/<kind>/b-N/results/ и /abyss/<kind>/b-N/statistics/
(хэш автора в них не нужен). Задание Бездны вне расписания своей игры: номера
выпуска и времени публикации у него нет, поэтому считаются все, кто решил,
кроме автора и скрытых игроков, — как у случайных Алфавиток и Цензурок.
"""

from __future__ import annotations

from types import SimpleNamespace

from django.http import Http404
from django.views.decorators.cache import never_cache

from games.abyss.public import segment, title


def results_url(entry) -> str:
    return '{}results/'.format(entry.path) if entry is not None and entry.path else ''


def statistics_url(entry) -> str:
    return '{}statistics/'.format(entry.path) if entry is not None and entry.path else ''


def results_allowed(request, game) -> bool:
    """Таблицу видят те же, кто видит таблицы ежедневных этой игры."""
    from games.identity import has_profile

    team = request.user.profile.team_on if has_profile(request.user) else None
    return game.has_access('see_results', mode='general', team=team)


def placement(entry):
    """Задание как выпуск для таблицы результатов: номер «b-7» (в столбце «Б-7»), без места в расписании."""
    return SimpleNamespace(
        pk=None,
        number=segment(entry),
        results_label=entry.label,
        name=title(entry),
        task_group=entry.task_group,
        task_group_id=entry.task_group_id,
    )


def _game(abyss_kind):
    from games.models import Game

    game = Game.objects.filter(id=abyss_kind.game_id).first()
    if game is None:
        raise Http404()
    return game


@never_cache
def statistics(request, abyss_kind, entry):
    """Статистика для того, кто решил задание (иначе 403, как у ежедневных)."""
    from games.daily.page.context import has_daily_statistics
    from games.site.pages.play.page import statistics_response

    if not has_daily_statistics(abyss_kind.game_id):
        raise Http404()
    return statistics_response(request, _game(abyss_kind), entry.task_group)


def results_page(request, abyss_kind, entry):
    """Таблица результатов задания: у Лесенки — по словам, у остальных — как у ежедневных."""
    game = _game(abyss_kind)
    if not results_allowed(request, game):
        raise Http404()
    place = placement(entry)
    if abyss_kind.key == 'ladder':
        from games.site.pages.results.pages import (
            _ladder_raddle_task_for_placement,
            render_ladder_word_results,
        )

        task = _ladder_raddle_task_for_placement(place)
        if task is None:
            raise Http404()
        return render_ladder_word_results(
            request, game, place, task, title=place.name, back_url=entry.path, published_at=None,
        )
    from games.site.pages.results.pages import _render_task_group_results_page

    return _render_task_group_results_page(
        request, game, place.number, entry.path, placement=place, detached=True, title=place.name,
    )
