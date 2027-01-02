"""Likes and dislikes of single salad answers."""

from django.db import transaction
from django.db.models import Count, Max, Q

from games.models import SaladWordLike, Task
from games.puzzles.salad.rules import load_state, normalize_word

EMPTY_REACTION = {'likes': 0, 'dislikes': 0, 'liked': False, 'disliked': False}


def _actor_filter(team=None, user=None, anon_key=None):
    if team is not None:
        return {'team': team, 'user__isnull': True, 'anon_key__isnull': True}
    if user is not None:
        return {'user': user, 'team__isnull': True, 'anon_key__isnull': True}
    return {'anon_key': anon_key, 'team__isnull': True, 'user__isnull': True}


def set_word_reaction(task, word, value, *, team=None, user=None, anon_key=None):
    """Replace the actor's reaction to one answer. ``value`` 0 removes it."""
    if value not in (-1, 0, 1):
        raise ValueError('Reaction value must be -1, 0, or 1')
    if sum(actor is not None for actor in (team, user, anon_key)) != 1:
        raise ValueError('Exactly one reaction actor is required')
    word = normalize_word(word)
    with transaction.atomic():
        # Same lock as task likes: serializes reaction changes for one task.
        Task.objects.select_for_update().only('pk').get(pk=task.pk)
        SaladWordLike.objects.filter(
            task=task, word=word, **_actor_filter(team=team, user=user, anon_key=anon_key),
        ).delete()
        if value:
            SaladWordLike.objects.create(
                task=task, word=word, value=value, team=team, user=user, anon_key=anon_key,
            )


def actor_has_solved_word(task, word_index, n_cells, *, team=None, user=None, anon_key=None):
    """Has the actor found this answer on any board of the task?

    Any game, mode or replay counts: a reaction belongs to the actor, not to one run.
    """
    from games.models import Attempt, ChainTaskState

    actor = _actor_filter(team=team, user=user, anon_key=anon_key)
    states = [
        raw for raw in ChainTaskState.objects.filter(task=task, **actor).values_list('state', flat=True) if raw
    ]
    if not states:
        # An old board without a chain row is drawn from its attempts.
        states = Attempt.manager.filter(task=task, **actor).values_list('state', flat=True)
    return any(raw and word_index in load_state(raw, n_cells)['solved_indices'] for raw in states)


def word_reactions_meta(task, *, team=None, user=None, anon_key=None):
    """``{word: {likes, dislikes, liked, disliked}}`` for answers with any reaction.

    One query: the actor's own vote rides along the totals (an actor has at
    most one row per word).
    """
    annotations = {
        'likes': Count('id', filter=Q(value=1)),
        'dislikes': Count('id', filter=Q(value=-1)),
    }
    if team is not None or user is not None or anon_key:
        annotations['own'] = Max(
            'value', filter=Q(**_actor_filter(team=team, user=user, anon_key=anon_key)),
        )
    rows = SaladWordLike.objects.filter(task=task).values('word').annotate(**annotations)
    return {
        row['word']: {
            'likes': row['likes'],
            'dislikes': row['dislikes'],
            'liked': row.get('own') == 1,
            'disliked': row.get('own') == -1,
        }
        for row in rows
    }


def attach_word_reactions(ui, task, *, team=None, user=None, anon_key=None):
    """Put ``reaction`` on every answer of the board; an unsolved one shows it locked."""
    words = ui.get('words')
    if not words:
        return
    meta = word_reactions_meta(task, team=team, user=user, anon_key=anon_key)
    for word in words:
        word['reaction'] = meta.get(word['normalized'], EMPTY_REACTION)


def word_vote_totals(task, words):
    """Votes for the console: the current answers in order, then removed ones."""
    if task is None:
        return []
    meta = word_reactions_meta(task)
    current = [normalize_word(word) for word in words]
    removed = sorted(set(meta) - set(current))
    return [
        {
            'word': word,
            'likes': meta[word]['likes'],
            'dislikes': meta[word]['dislikes'],
            'removed': word in removed,
        }
        for word in [*current, *removed] if word in meta
    ]


@transaction.atomic
def migrate_anon_word_likes(user, anon_key, *, batch_size=None):
    """Move guest word reactions onto ``user``; a reaction the user already has wins.

    Returns how many guest rows were handled (moved or dropped).
    """
    if not user or not anon_key:
        return 0
    rows = SaladWordLike.objects.select_for_update().filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('id')
    return _move_rows(list(rows[:batch_size] if batch_size else rows), user)


@transaction.atomic
def merge_user_word_likes(target, source):
    """Account merge: move ``source`` word reactions onto ``target`` unless it has its own."""
    return _move_rows(
        list(SaladWordLike.objects.select_for_update().filter(user=source).order_by('id')), target,
    )


def _move_rows(rows, user):
    if not rows:
        return 0
    taken = set(
        SaladWordLike.objects.filter(
            user=user, task_id__in={row.task_id for row in rows},
        ).values_list('task_id', 'word')
    )
    for row in rows:
        if (row.task_id, row.word) in taken:
            row.delete()
            continue
        row.user = user
        row.anon_key = None
        row.save(update_fields=['user', 'anon_key'])
        taken.add((row.task_id, row.word))
    return len(rows)
