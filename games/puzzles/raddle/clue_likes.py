"""Likes and dislikes of single ladder clues."""

from django.db import transaction
from django.db.models import Count, Max, Q

from games.models import RaddleClueLike, Task


def _actor_filter(team=None, user=None, anon_key=None):
    if team is not None:
        return {'team': team, 'user__isnull': True, 'anon_key__isnull': True}
    if user is not None:
        return {'user': user, 'team__isnull': True, 'anon_key__isnull': True}
    return {'anon_key': anon_key, 'team__isnull': True, 'user__isnull': True}


def set_clue_reaction(task, hint_index, value, clue_text='', *, team=None, user=None, anon_key=None):
    """Replace the actor's reaction to one clue. ``value`` 0 removes it."""
    if value not in (-1, 0, 1):
        raise ValueError('Reaction value must be -1, 0, or 1')
    if sum(actor is not None for actor in (team, user, anon_key)) != 1:
        raise ValueError('Exactly one reaction actor is required')
    actor_filter = _actor_filter(team=team, user=user, anon_key=anon_key)
    with transaction.atomic():
        # Same lock as task likes: serializes reaction changes for one task.
        Task.objects.select_for_update().only('pk').get(pk=task.pk)
        RaddleClueLike.objects.filter(task=task, hint_index=hint_index, **actor_filter).delete()
        if value:
            RaddleClueLike.objects.create(
                task=task,
                hint_index=hint_index,
                clue_text=clue_text,
                team=team,
                user=user,
                anon_key=anon_key,
                value=value,
            )


def actor_has_used_clue(task, hint_index, n_words, *, team=None, user=None, anon_key=None):
    """Has the actor solved the transition of this clue on any board of the task?

    Any game, mode or replay counts: a reaction belongs to the actor, not to one run.
    """
    from games.models import ChainTaskState
    from games.puzzles.raddle.engine import load_raddle_state

    states = ChainTaskState.objects.filter(
        task=task, **_actor_filter(team=team, user=user, anon_key=anon_key),
    ).values_list('state', flat=True)
    return any(
        hint_index in load_raddle_state(raw, n_words)['used_hints']
        for raw in states
    )


def clue_reactions_meta(task, *, team=None, user=None, anon_key=None):
    """``{hint_index: {likes, dislikes, liked, disliked}}`` for clues with any reaction.

    One query: the actor's own vote rides along the totals (an actor has at
    most one row per clue).
    """
    annotations = {
        'likes': Count('id', filter=Q(value=1)),
        'dislikes': Count('id', filter=Q(value=-1)),
    }
    if team is not None or user is not None or anon_key:
        annotations['own'] = Max(
            'value', filter=Q(**_actor_filter(team=team, user=user, anon_key=anon_key)),
        )
    rows = RaddleClueLike.objects.filter(task=task).values('hint_index').annotate(**annotations)
    return {
        row['hint_index']: {
            'likes': row['likes'],
            'dislikes': row['dislikes'],
            'liked': row.get('own') == 1,
            'disliked': row.get('own') == -1,
        }
        for row in rows
    }


def clue_vote_totals(task, hints):
    """Per clue of ``hints`` (by index): likes and dislikes, and how many of them
    were given to an earlier text of the clue."""
    out = [{'likes': 0, 'dislikes': 0, 'old_likes': 0, 'old_dislikes': 0} for _ in hints]
    if task is None or not hints:
        return out
    rows = (
        RaddleClueLike.objects.filter(task=task, hint_index__lt=len(hints))
        .values('hint_index', 'clue_text', 'value')
        .annotate(n=Count('id'))
    )
    for row in rows:
        totals = out[row['hint_index']]
        key = 'likes' if row['value'] == 1 else 'dislikes'
        totals[key] += row['n']
        if row['clue_text'] != str(hints[row['hint_index']]):
            totals['old_' + key] += row['n']
    return out


_EMPTY_META = {'likes': 0, 'dislikes': 0, 'liked': False, 'disliked': False}


def _board_hints(ui):
    yield from ui.get('used_hints') or []
    yield from ui.get('unused_hints') or []
    for option in ui.get('last_word_clue_options') or []:
        yield from option.get('hints') or []


def attach_clue_reactions(ui, task, *, team=None, user=None, anon_key=None, meta=None):
    """Put ``reaction`` on every clue of the board.

    Only a used clue (its transition solved) can be voted on; an unused one
    shows the counts locked.
    ``meta`` is ``clue_reactions_meta`` already loaded for this actor, for a
    caller that draws several boards of one ladder.
    """
    hints = list(_board_hints(ui))
    if not hints:
        return
    if meta is None:
        meta = clue_reactions_meta(task, team=team, user=user, anon_key=anon_key)
    for hint in hints:
        hint['reaction'] = meta.get(hint['index'], _EMPTY_META)


@transaction.atomic
def migrate_anon_clue_likes(user, anon_key, *, batch_size=None):
    """Move guest clue reactions onto ``user``; a reaction the user already has wins.

    Returns how many guest rows were handled (moved or dropped).
    """
    if not user or not anon_key:
        return 0
    qs = RaddleClueLike.objects.select_for_update().filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('id')
    anon_rows = list(qs[:batch_size] if batch_size else qs)
    if not anon_rows:
        return 0
    taken = set(
        RaddleClueLike.objects.filter(
            user=user, task_id__in={row.task_id for row in anon_rows},
        ).values_list('task_id', 'hint_index')
    )
    for row in anon_rows:
        if (row.task_id, row.hint_index) in taken:
            row.delete()
            continue
        row.user = user
        row.anon_key = None
        row.save(update_fields=['user', 'anon_key'])
        taken.add((row.task_id, row.hint_index))
    return len(anon_rows)


@transaction.atomic
def merge_user_clue_likes(target, source):
    """Account merge: move ``source`` clue reactions onto ``target`` unless it has its own."""
    rows = list(RaddleClueLike.objects.select_for_update().filter(user=source).order_by('id'))
    taken = set(
        RaddleClueLike.objects.filter(user=target).values_list('task_id', 'hint_index')
    )
    for row in rows:
        if (row.task_id, row.hint_index) in taken:
            row.delete()
            continue
        row.user = target
        row.save(update_fields=['user'])
        taken.add((row.task_id, row.hint_index))
    return len(rows)
