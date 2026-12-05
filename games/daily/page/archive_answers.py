"""Answers on a daily month list: pills under the title of a solved day.

Only days the viewer has solved get one, so the list never spoils an open
day. Which games show them is ``DailyGameDefinition.archive_shows_answers``.
"""

from __future__ import annotations


def shows_archive_answers(game_id) -> bool:
    from games.daily.registry import get_daily_game

    definition = get_daily_game(game_id)
    return definition is not None and definition.archive_shows_answers


def archive_answer_text(task) -> str:
    """First non-empty line of ``Task.answer`` (Alphabetty reads it the same way)."""
    for line in str(getattr(task, 'answer', '') or '').splitlines():
        line = line.strip()
        if line:
            return line
    return ''


def solved_answers_by_task_group(solved_task_ids) -> dict[int, list[str]]:
    """task_group_id → answers of its solved tasks, in task order."""
    from games.models import Task

    if not solved_task_ids:
        return {}
    answers: dict[int, list[str]] = {}
    tasks = (
        Task.objects.filter(id__in=list(solved_task_ids))
        .only('id', 'task_group_id', 'answer')
        .order_by('task_group_id', 'id')
    )
    for task in tasks:
        text = archive_answer_text(task)
        if text:
            answers.setdefault(task.task_group_id, []).append(text)
    return answers
