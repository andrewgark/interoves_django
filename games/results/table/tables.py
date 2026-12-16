"""Shared data loading for results tables."""

from django.db.models import Prefetch, Q

from games.daily.page.section import is_scheduled_game, visible_links
from games.daily.registry import daily_game_has_heavy_payload
from games.models import GameTaskGroup, Task


class ResultsTaskGroupHeader:
    """``number`` keys the task lists; ``label`` is what a column header shows."""

    __slots__ = ('number', 'name', '_n_tasks', 'label')

    def __init__(self, number, name, n_tasks, label=None):
        self.number = number
        self.name = name
        self._n_tasks = n_tasks
        self.label = label or number

    def get_n_tasks_for_results(self):
        return self._n_tasks


def _results_task_queryset(game):
    task_queryset = Task.objects.visible().filter(~Q(task_type='text_with_forms'))
    if daily_game_has_heavy_payload(game.id):
        # Censorly stores its full article and puzzle payload in Task.tags.
        # Results only need the compact scoring fields, so avoid transferring
        # and decoding that large JSON blob on every cold results request.
        task_queryset = task_queryset.defer('tags')
    return task_queryset


def load_results_placements_and_tasks(game, task_group_number=None, placement=None):
    """Placements, their tasks and table headers of a results table.

    ``placement`` is a task outside the game's schedule (an Abyss puzzle):
    any object with ``number``, ``name`` and ``task_group`` (and optionally
    ``results_label`` for its column header). The table is then that task
    group alone.
    """
    if placement is not None:
        tasks = sorted(
            _results_task_queryset(game).filter(task_group_id=placement.task_group.pk),
            key=lambda task: task.key_sort(),
        )
        return _results_tables([placement], {placement.number: tasks})
    links_query = game.task_group_links.select_related('task_group')
    if task_group_number is not None:
        # Scope the relation before prefetching. Filtering placements below is
        # too late: for daily games it would load every release's tasks and
        # their potentially large payloads to render one release's results.
        links_query = links_query.filter(number=str(task_group_number))
    links = list(links_query.prefetch_related(
        Prefetch(
            'task_group__tasks',
            queryset=_results_task_queryset(game),
            to_attr='result_tasks',
        )
    ))
    if is_scheduled_game(game.id):
        # A scoped result page may target a permanent random-game hash. Such
        # a placement is intentionally outside the numeric daily schedule.
        from games.sections.placement_share import is_share_hash_segment

        random_placements = []
        if task_group_number is not None and is_share_hash_segment(str(task_group_number)):
            random_pks = GameTaskGroup.random_game_link_pks(links)
            random_placements = [
                placement for placement in links
                if placement.pk in random_pks
                and str(placement.number) == str(task_group_number)
            ]
        if random_placements:
            placements = random_placements
        else:
            placements = visible_links(links, game, reverse=False)
    else:
        placements = sorted(links, key=lambda placement: placement.key_sort())
    if task_group_number is not None:
        placements = [
            placement for placement in placements
            if str(placement.number) == str(task_group_number)
        ]
    task_group_to_tasks = {}
    for placement in placements:
        task_group_to_tasks[placement.number] = sorted(
            getattr(placement.task_group, 'result_tasks', []) or [],
            key=lambda task: task.key_sort(),
        )
    return _results_tables(placements, task_group_to_tasks)


def _results_tables(placements, task_group_to_tasks):
    tasks_flat = [
        task for placement in placements
        for task in task_group_to_tasks[placement.number]
    ]
    task_ids = [task.id for task in tasks_flat]
    task_group_headers = [
        ResultsTaskGroupHeader(
            placement.number,
            placement.name,
            len(task_group_to_tasks[placement.number]),
            label=getattr(placement, 'results_label', None),
        )
        for placement in placements
    ]
    return placements, task_group_to_tasks, tasks_flat, task_ids, task_group_headers


def results_table_headers_context(game, task_group_number=None):
    _placements, task_group_to_tasks, _tasks_flat, _task_ids, headers = (
        load_results_placements_and_tasks(game, task_group_number=task_group_number)
    )
    return {'task_groups': headers, 'task_group_to_tasks': task_group_to_tasks}
