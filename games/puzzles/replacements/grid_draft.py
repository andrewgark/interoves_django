"""Grid-puzzle drawings kept on the server (``GridPuzzleDraft``).

The board used to live only in the browser's localStorage, which belongs to
one host: a drawing made on interoves.com was missing on ru.interoves.com and
on any other device. The page now gets the stored drawing in the puzzle
config and static/js/grid_puzzle.js saves every change a moment later; undo
history stays in the browser. The last save wins.

A board is ``{"walls": [...], "notes": [...], "shading": ["BWG…", …],
"notes_visible": bool}``: wall and path edges in the checker's edge IDs,
shading as one string per row with W for an empty cell.
"""

from __future__ import annotations

import json

from games.puzzles.replacements.grid_puzzle import (
    MAX_SUBMITTED_WALLS,
    SHADING_VALUES,
    GridPuzzleDataError,
    validate_edge_id,
)

MAX_BOARD_BYTES = 64 * 1024


def _edges(values, rows, cols):
    if not isinstance(values, list) or len(values) > MAX_SUBMITTED_WALLS:
        raise GridPuzzleDataError('edges must be a short JSON array')
    return sorted({validate_edge_id(edge, rows, cols) for edge in values})


def _shading(values, rows, cols):
    if values in (None, []):
        return []
    if not isinstance(values, list) or len(values) != rows:
        raise GridPuzzleDataError('shading must contain one string per row')
    allowed = SHADING_VALUES | {'W'}
    for row in values:
        if not isinstance(row, str) or len(row) != cols or any(value not in allowed for value in row):
            raise GridPuzzleDataError('invalid shading row')
    if all(set(row) == {'W'} for row in values):
        return []
    return list(values)


def clean_board(raw, *, rows, cols, can_set_walls, can_set_path, can_set_shading) -> dict:
    """The board to store, from the posted JSON; raises GridPuzzleDataError."""
    if not isinstance(raw, str) or len(raw) > MAX_BOARD_BYTES:
        raise GridPuzzleDataError('board is missing or too large')
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise GridPuzzleDataError('board must be JSON') from exc
    if not isinstance(data, dict) or not set(data) <= {'walls', 'notes', 'shading', 'notes_visible'}:
        raise GridPuzzleDataError('unexpected board fields')
    return {
        'walls': _edges(data.get('walls') or [], rows, cols) if can_set_walls else [],
        'notes': _edges(data.get('notes') or [], rows, cols) if can_set_path else [],
        'shading': _shading(data.get('shading'), rows, cols) if can_set_shading else [],
        'notes_visible': data.get('notes_visible') is not False,
    }


def is_empty(board) -> bool:
    return not (board.get('walls') or board.get('notes') or board.get('shading'))


def draft_owner(*, request=None, user=None, anon_key=None):
    """(user, anon_key) owning a drawing: the person, never the team.

    In a team game the gameplay actor is the team and ``user`` is None, but
    the request still has the signed-in member.
    """
    request_user = getattr(request, 'user', None)
    if request_user is not None and request_user.is_authenticated:
        return request_user, None
    if user is not None:
        return user, None
    if anon_key:
        return None, anon_key
    return None, None


def draft_lookup(task, *, user=None, anon_key=None, replay_run_id=None) -> dict:
    from games.models import GridPuzzleDraft

    actor_key, namespace_key = GridPuzzleDraft.identity_keys(
        user=user, anon_key=anon_key, replay_run_id=replay_run_id,
    )
    return {
        'user': user,
        'anon_key': anon_key if user is None else None,
        'task': task,
        'replay_run_id': replay_run_id,
        'actor_key': actor_key,
        'namespace_key': namespace_key,
    }


def task_revision(task) -> str:
    return str(getattr(task, 'attempt_revision', '') or '')


def load_draft(task, *, user=None, anon_key=None, replay_run_id=None) -> dict | None:
    """``{'board', 'revision', 'updated_at'}`` for the page, or None."""
    from games.models import GridPuzzleDraft

    if user is None and not anon_key:
        return None
    lookup = draft_lookup(task, user=user, anon_key=anon_key, replay_run_id=replay_run_id)
    row = (
        GridPuzzleDraft.objects
        .filter(actor_key=lookup['actor_key'], task=task, namespace_key=lookup['namespace_key'])
        .only('board', 'task_revision', 'revision', 'updated_at')
        .first()
    )
    # An edited puzzle drops the old drawing: it may not fit any more.
    if row is None or row.task_revision != task_revision(task):
        return None
    return {
        'board': dict(row.board or {}),
        'revision': int(row.revision or 0),
        # Milliseconds, as Date.now(): settles a drawing changed on both sides.
        'updated_at': int(row.updated_at.timestamp() * 1000) if row.updated_at else 0,
    }
