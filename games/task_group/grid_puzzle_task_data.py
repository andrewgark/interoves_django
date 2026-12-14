"""Grid-puzzle template payloads keyed by task id (task-group UI)."""

from games.puzzles.replacements.grid_draft import draft_owner, load_draft
from games.puzzles.replacements.grid_puzzle import GridPuzzleDataError, public_grid_puzzle_context

DRAFT_URL = '/send_grid_puzzle_draft/{}/'


def grid_puzzle_data_by_task_id(
    tasks, attempts_info_by_task_id, *, request=None, user=None, anon_key=None, replay_slot=None,
) -> dict:
    """Build ``{task_id: public_grid_puzzle_context(...)}`` for grid-puzzle tasks.

    An unsolved puzzle also carries the player's saved drawing (``draft``)
    and where to save it (``draft_url``).
    """
    out = {}
    owner_user, owner_anon = draft_owner(request=request, user=user, anon_key=anon_key)
    replay_run_id = replay_slot.run_id if replay_slot is not None else None
    for t in tasks:
        if t.task_type != 'grid-puzzle':
            continue
        ai = attempts_info_by_task_id.get(t.id)
        solved = bool(ai and ai.is_solved())
        try:
            data = public_grid_puzzle_context(
                t, reveal_solution=solved, readonly=solved,
            )
        except GridPuzzleDataError:
            continue
        if not solved:
            data['draft_url'] = DRAFT_URL.format(t.pk)
            data['draft'] = load_draft(
                t, user=owner_user, anon_key=owner_anon, replay_run_id=replay_run_id,
            )
        out[t.id] = data
    return out
