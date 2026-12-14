"""Grid-puzzle drawings: POST /send_grid_puzzle_draft/<task_id>/.

The body is the puzzle's own answer form (game, gameplay context, guest key)
plus ``board``; see games/puzzles/replacements/grid_draft.py.
"""

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from games.gameplay.moves import MoveContext
from games.models import GridPuzzleDraft
from games.puzzles.replacements.grid_draft import (
    clean_board,
    draft_lookup,
    draft_owner,
    is_empty,
    task_revision,
)
from games.puzzles.replacements.grid_puzzle import (
    GridPuzzleDataError,
    parse_grid_puzzle_data,
)
from games.realtime.db import lock_or_create_state_row, run_atomic_with_lock_retry
from games.site.http.exceptions import NoGameAccessException
from games.site.http.request_util import get_public_task_or_404
from games.site.session.gameplay_context import context_error_response
from games.site.views.game.context import resolve_move_context


def process_send_grid_puzzle_draft(request, task_id):
    task = get_public_task_or_404(task_id)
    if task.task_type != 'grid-puzzle':
        return {'status': 'invalid'}
    ctx = resolve_move_context(request, task)
    if not isinstance(ctx, MoveContext):
        return ctx
    user, anon_key = draft_owner(request=request, user=ctx.user, anon_key=ctx.anon_key)
    if user is None and not anon_key:
        return {'status': 'no_actor'}
    try:
        puzzle = parse_grid_puzzle_data(task.checker_data)
        board = clean_board(
            request.POST.get('board'),
            rows=puzzle['rows'], cols=puzzle['cols'],
            can_set_walls=puzzle['can_set_walls'],
            can_set_path=puzzle['can_set_path'],
            can_set_shading=puzzle['can_set_shading'],
        )
    except GridPuzzleDataError:
        return {'status': 'invalid_form'}

    replay_run_id = ctx.replay_slot.run_id if ctx.replay_slot is not None else None
    lookup = draft_lookup(task, user=user, anon_key=anon_key, replay_run_id=replay_run_id)
    queryset = GridPuzzleDraft.objects.filter(
        actor_key=lookup['actor_key'], task=task, namespace_key=lookup['namespace_key'],
    )
    if is_empty(board) and not queryset.exists():
        return {'status': 'ok', 'task_id': task.id, 'revision': 0}
    saved = {}

    def _save():
        row = lock_or_create_state_row(queryset=queryset, task=task, lookup=lookup, defaults={})
        row.board = board
        row.task_revision = task_revision(task)
        row.revision = int(row.revision or 0) + 1
        row.save(update_fields=['board', 'task_revision', 'revision', 'updated_at'])
        saved['revision'] = row.revision

    run_atomic_with_lock_retry(_save, label='grid_puzzle_draft')
    return {'status': 'ok', 'task_id': task.id, 'revision': saved['revision']}


@require_POST
def send_grid_puzzle_draft(request, task_id):
    try:
        response = process_send_grid_puzzle_draft(request, task_id)
    except NoGameAccessException:
        response = {'status': 'no_access'}
    context_response = context_error_response(response)
    if context_response is not None:
        return context_response
    return JsonResponse(response)
