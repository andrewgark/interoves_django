"""Салатик: board payload and the fields of one submitted path or hint."""

import json
import time
from decimal import Decimal
from types import SimpleNamespace

from games.daily.page.share import get_daily_share_adapter
from games.daily.page.state import latest_daily_state
from games.puzzles.core.base import Puzzle
from games.puzzles.core.progress import _int_tuple, _text_tuple
from games.puzzles.salad.board import load_salad_board
from games.puzzles.salad.rules import (
    build_ui_context as build_word_salad_ui_context,
    hint_numbers_from_attempts,
    load_state as load_word_salad_state,
    parse_task_data,
    parse_task_payload as parse_word_salad_task_payload,
    parse_task_puzzle as parse_word_salad_task_puzzle,
    result_points_from_attempts,
    validate_task_data,
    words_keep_order,
)
from games.puzzles.salad.submission import (
    SaladMoveRefusal,
    attempt_limit_message,
    blocks_duplicate,
    client_verdict_of,
    include_task_html,
    parse_move,
    write_move_result,
)


def build_word_salad_board_data(
    *,
    game,
    task,
    placement,
    grid,
    words,
    rare_words,
    state,
    attempts,
    user,
    anon_key,
    near_words=(),
):
    """Build Salad's board UI and attach its optional share-card payload."""
    ui = build_word_salad_ui_context(
        grid,
        words,
        state,
        attempts=attempts,
        rare_words=rare_words,
        near_words=near_words,
        points_multiplier=points_multiplier(task),
        keep_order=words_keep_order(task),
    )
    share_adapter = get_daily_share_adapter(game.id)
    if share_adapter is not None:
        share_adapter.attach(
            ui,
            words=words,
            grid=grid,
            state=state,
            game=game,
            task=task,
            placement=placement,
            user=user,
            anon_key=anon_key,
            attempts=attempts,
        )
    return ui


def prepare_word_salad_board_data(
    *,
    game,
    task,
    placement,
    attempts_info,
    team,
    user,
    anon_key,
    mode,
    replay_slot,
    resolve_chain_state,
    **ignored,
):
    """Parse, resolve, and build one Salad board payload."""
    try:
        grid, words, rare_words, near_words = parse_word_salad_task_puzzle(
            task.checker_data,
            task.answer,
        )
    except (TypeError, ValueError):
        return None
    if attempts_info is None:
        preloaded_attempts = None
    else:
        preloaded_attempts = attempts_info.attempts
    board = load_salad_board(
        game=game,
        task=task,
        team=team,
        user=user,
        anon_key=anon_key,
        mode=mode,
        replay_slot=replay_slot,
        attempts=preloaded_attempts,
    )
    state_source = attempts_info if attempts_info is not None else SimpleNamespace(
        attempts=board.attempts,
    )
    state = latest_daily_state(
        task,
        game,
        state_source,
        default_state=load_word_salad_state(None, len(grid)),
        decode_state=lambda raw: load_word_salad_state(raw, len(grid)),
        resolve_chain_state=lambda task, game, **kwargs: board.chain,
        chain_state_kwargs={
            'team': team,
            'user': user,
            'anon_key': anon_key,
            'mode': mode,
            'replay_slot': replay_slot,
        },
    )
    ui = build_word_salad_board_data(
        game=game,
        task=task,
        placement=placement,
        grid=grid,
        words=words,
        rare_words=rare_words,
        near_words=near_words,
        state=state,
        attempts=board.attempts,
        user=user,
        anon_key=anon_key,
    )
    from games.gameplay.client_checks import instant_verdict_allowed
    ui['instant_verdict'] = instant_verdict_allowed(
        task=task, game=game, mode=mode, team=team, user=user, anon_key=anon_key,
    )
    # A page shows its own verdict only while its board is fresh: Safari can
    # reopen a day-old copy from its cache without asking the server.
    ui['rendered_at_ms'] = int(time.time() * 1000)
    # «Предложить как находку»: не автору — он правит свой салатик сам.
    from games.puzzles.salad.find_suggestions import is_author
    ui['find_suggest'] = not is_author(task, user)
    from games.puzzles.salad.word_likes import attach_word_reactions
    attach_word_reactions(ui, task, team=team, user=user, anon_key=anon_key)
    return ui


def progress_signature(state):
    """Solved words, rare words, and extras. Hints are not part of the signature."""
    return (
        'salad',
        _int_tuple(state.get('solved_indices')),
        _int_tuple(state.get('found_rare')),
        _text_tuple(state.get('found_extra')),
    )


def clean_checker_data(task):
    """Reject a salad payload that is not a playable grid."""
    validate_task_data(task.checker_data, '')


def is_complete(task, state_raw):
    """True when every salad word is solved."""
    if not state_raw:
        return False
    try:
        from games.puzzles.salad.rules import load_state
        _grid, words = parse_task_data(task.checker_data, task.answer)
        solved = set(load_state(state_raw).get('solved_indices') or [])
        return bool(words) and set(range(len(words))).issubset(solved)
    except Exception:
        return False


def points_multiplier(task):
    """Task points multiply the salad score (1 per word, minus hint penalties).

    Daily salads are created with points=1, so their score is unchanged.
    """
    from decimal import Decimal
    try:
        points = task.get_points() if task is not None else None
    except Exception:
        points = None
    return Decimal(str(points)) if points else Decimal('1')


def scale_points(task, raw_points):
    """Salad score times the task points."""
    from decimal import Decimal
    return Decimal(str(raw_points or 0)) * points_multiplier(task)


def pretty_text(attempt):
    """List label for a salad path or hint."""
    try:
        payload = json.loads(attempt.text)
        action = (payload.get('action') or 'solve').strip().lower()
        if action == 'hint':
            idx = int(payload.get('word_index', -1))
            if idx >= 0:
                return 'Подсказка слова {}'.format(idx + 1)
            return 'Подсказка'
        path = payload.get('path') or []
        if not isinstance(path, list):
            return attempt.text
        try:
            path = [int(value) for value in path]
        except (TypeError, ValueError):
            return attempt.text
        letters = ''
        try:
            grid, _words = parse_task_data(attempt.task.checker_data, attempt.task.answer or '')
            letters = ''.join(grid[i] for i in path if 0 <= i < len(grid))
        except Exception:
            letters = ''
        if letters:
            return letters
        if path:
            return 'Путь: {}'.format('-'.join(str(i) for i in path))
        return attempt.text
    except (ValueError, TypeError, AttributeError):
        return attempt.text


def capture_before_save(task):
    """The payload from before this save: a new grid, or answers that moved."""
    return type(task).objects.filter(pk=task.pk).values_list(
        'checker_data', 'task_type', 'answer',
    ).first()


def _grid_changed(task, previous):
    """Return whether this save changes the Word Salad 4x4 grid."""
    if previous is None or previous[1] != 'word_salad':
        return True
    try:
        old_grid, _old_words, _old_rare = parse_word_salad_task_payload(previous[0], '')
        new_grid, _new_words, _new_rare = parse_word_salad_task_payload(task.checker_data, '')
    except (TypeError, ValueError, json.JSONDecodeError):
        # A malformed/legacy payload is unsafe to treat as the same grid.
        return True
    return old_grid != new_grid


def _reindex_moved_answers(task, previous):
    """Answers removed or reordered: boards and hints follow the words."""
    if previous is None or (previous[0], previous[2]) == (task.checker_data, task.answer):
        return
    from games.puzzles.salad.reindex import answer_index_map, reindex_answers
    try:
        _old_grid, old_words, _old_rare, _old_near = parse_word_salad_task_puzzle(previous[0], previous[2])
        grid, words, rare_words, near_words = parse_word_salad_task_puzzle(task.checker_data, task.answer)
    except (TypeError, ValueError, IndexError):
        return
    mapping = answer_index_map(old_words, words)
    if mapping is not None:
        reindex_answers(
            task, old_words, mapping, cells=len(grid), rare_words=rare_words, near_words=near_words,
        )


def after_save(task, *, is_existing, previous):
    """A changed grid starts a new chain. Answer-only edits keep the old chain."""
    if not is_existing:
        return
    if not _grid_changed(task, previous):
        _reindex_moved_answers(task, previous)
        return
    from games.models import ChainTaskState
    from games.puzzles.salad.rules import default_state, dump_state
    try:
        cells = len(parse_word_salad_task_payload(task.checker_data, '')[0])
    except (TypeError, ValueError):
        cells = 16
    ChainTaskState.objects.filter(task=task).update(
        # A non-null empty state is intentional: check_attempt falls
        # back to historical Attempt.state only when the projection is
        # null (used for legacy anon-key migrations).
        state=dump_state(default_state(cells)),
        last_attempt=None,
    )


def results_max_points(task, m):
    """Green-cell maximum: the word count times the task points."""
    del m
    try:
        _, words = parse_task_data(task.checker_data, '')
        if words:
            total = len(words) * points_multiplier(task)
            return int(total) if total == int(total) else float(total)
    except Exception:
        pass
    return 0


def attempt_advanced(attempt, last_state):
    """True when this answer added a solved word. Bad JSON does not count."""
    try:
        before = json.loads(last_state or '{}')
        after = json.loads(getattr(attempt, 'state', None) or '{}')
    except (TypeError, ValueError):
        return False
    return bool(
        set(after.get('solved_indices') or [])
        - set(before.get('solved_indices') or [])
    )


def settled_time(task, last_state, attempts):
    """When this salad was already solved: the time a later find is stored with.

    Finds do not stop at the last answer, but the result time (and the place on
    equal points) is the last attempt's, so a later find must not move it.
    """
    if not attempts or not is_complete(task, last_state):
        return None
    return attempts[-1].time


def read_post(post, task):
    """Read a salad POST. Sync of side finds is still answered by the view.

    A hint names its answer by number and by ``word_key``: when the answers
    were edited since the page was drawn, the number may name another word,
    and the page has to be reloaded (``stale_board``). A form without the key
    (a page from before it) is taken as it is.
    """
    move = parse_move(post)
    word_key = post.get('word_key')
    if not word_key or getattr(move, 'action', None) != 'hint':
        return move
    from games.puzzles.salad.rules import hint_word_key
    try:
        index = json.loads(move.text)['word_index']
        words = parse_word_salad_task_puzzle(task.checker_data, task.answer)[1]
        current = words[index] if 0 <= index < len(words) else None
    except (TypeError, ValueError, KeyError):
        return move
    if current is None or hint_word_key(current) != word_key:
        return SaladMoveRefusal('stale_board')
    return move


def persist_wrong(post, action):
    """A correct-only solve probe is dropped when the path is wrong."""
    return not (action == 'solve' and post.get('correct_only') == '1')


def result_points(info):
    """Salad score is the last attempt's state, not the best attempt.

    Letter hints are already in that state; task hints (as in Десяточка) are
    HintAttempt rows and are subtracted here.
    """
    attempts = info.attempts
    task = getattr(attempts[-1], 'task', None) if attempts else None
    points = result_points_from_attempts(attempts) * points_multiplier(task)
    return max(Decimal('0'), points - Decimal(str(info.get_sum_hint_penalty() or 0)))


def result_attempt(info):
    """The salad row shows the latest attempt, even when an earlier one scored more."""
    return info.last_attempt


def hint_numbers(info):
    """Task hint numbers, then letter-hint labels from the latest salad state."""
    task_hints = [
        ha.hint.number
        for ha in sorted(
            [ha for ha in (info.hint_attempts or []) if ha.is_real_request and ha.hint is not None],
            key=lambda ha: ha.hint.key_sort(),
        )
    ]
    return task_hints + hint_numbers_from_attempts(info.attempts)


def merge_state(task, source_json, target_json):
    """Union two salad chains. dump_state stays the writer."""
    try:
        source = json.loads(source_json or '{}')
        target = json.loads(target_json or '{}')
    except (TypeError, ValueError):
        return None
    if not isinstance(source, dict) or not isinstance(target, dict):
        return None
    from games.puzzles.salad.rules import (
        dump_state,
        found_side_names,
        load_state,
        normalize_word,
        parse_task_puzzle,
        removable_cells,
        side_words_of,
    )
    try:
        grid, words, rare_words, near_words = parse_task_puzzle(task.checker_data, task.answer)
    except (TypeError, ValueError):
        return None
    source_state = load_state(source, len(grid))
    target_state = load_state(target, len(grid))
    solved = set(source_state.get('solved_indices') or []) | set(target_state.get('solved_indices') or [])
    hint_counts = dict(source_state.get('hint_counts') or {})
    for index, count in (target_state.get('hint_counts') or {}).items():
        hint_counts[index] = max(int(hint_counts.get(index, 0) or 0), int(count or 0))
    hint_reveals = dict(source_state['hint_reveals'])
    for index, count in target_state['hint_reveals'].items():
        hint_reveals[index] = max(hint_reveals.get(index, 0), count)
    # found_rare indexes rares and near-answers together, in this order.
    rare_words = side_words_of(rare_words, near_words)
    active = set(range(len(grid)))
    while True:
        removable = removable_cells(grid, words, active, solved)
        if not removable:
            break
        active.discard(removable[0])
    found_extra = []
    found_rare_words = []
    for state in (source_state, target_state):
        for word in state.get('found_extra') or []:
            word = normalize_word(word)
            if word and word not in found_extra:
                found_extra.append(word)
        for word in found_side_names(state, rare_words):
            if word not in found_rare_words:
                found_rare_words.append(word)
    rare_index = {normalize_word(word): index for index, word in enumerate(rare_words)}
    found_rare = sorted({
        rare_index[word] for word in found_rare_words if word in rare_index
    })
    found_extra = [word for word in found_extra if word not in rare_index]
    return dump_state({
        'solved_indices': sorted(solved),
        'hints': sorted(hint_counts),
        'hint_counts': hint_counts,
        'hint_reveals': hint_reveals,
        'active': sorted(active),
        'found_rare': found_rare,
        'found_rare_words': found_rare_words,
        'found_extra': found_extra,
    })


def write_response(response):
    """Copy the salad verdict onto the JSON body. The view still owns HTML."""
    return write_move_result(
        response.result,
        response.attempt.task,
        response.attempt,
        attempt_persisted=response.attempt_persisted,
        user=response.user,
        anon_key=response.anon_key,
    )


class WordSaladPuzzle(Puzzle):
    """Board, response contract, and text duplicates that name the previous attempt."""

    task_type = 'word_salad'
    checker_id = None

    build_board = staticmethod(build_word_salad_board_data)
    prepare_board = staticmethod(prepare_word_salad_board_data)
    load_board = staticmethod(load_salad_board)
    parse_move = staticmethod(parse_move)
    read_post = staticmethod(read_post)
    persist_wrong = staticmethod(persist_wrong)
    attempt_limit_message = staticmethod(attempt_limit_message)
    blocks_duplicate = staticmethod(blocks_duplicate)
    write_move_result = staticmethod(write_move_result)
    write_response = staticmethod(write_response)
    result_points = staticmethod(result_points)
    result_attempt = staticmethod(result_attempt)
    hint_numbers = staticmethod(hint_numbers)
    merge_state = staticmethod(merge_state)
    include_task_html = staticmethod(include_task_html)
    client_verdict_of = staticmethod(client_verdict_of)
    progress_signature = staticmethod(progress_signature)
    clean_checker_data = staticmethod(clean_checker_data)
    scale_points = staticmethod(scale_points)
    is_complete = staticmethod(is_complete)
    pretty_text = staticmethod(pretty_text)
    capture_before_save = staticmethod(capture_before_save)
    after_save = staticmethod(after_save)
    attempt_advanced = staticmethod(attempt_advanced)
    settled_time = staticmethod(settled_time)
    results_max_points = staticmethod(results_max_points)
