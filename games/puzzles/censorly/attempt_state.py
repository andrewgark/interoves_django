"""What a Цензурка ``Attempt.state`` holds: the move's own step.

The player's live state is ``ChainTaskState``. Until 2026-11 every attempt
also stored a full copy of that state after its move (every guess and opened
lemma so far): ~4 KB per attempt on average, up to 64 KB, ~120 MB for one
popular edition, and growing with every move. An attempt now stores only what
its move changed::

    {"v": 2, "guesses": [{"word", "lemma", "hits"}], "opened": [lemma, ...],
     "hinted": [lemma, ...], "hints": 1, "last_lemma": "...", "won": false}

The state after any attempt is the fold of the actor's attempts in play order
(``time``, ``id``). Older attempts keep the full format: a full snapshot
replaces the running state, so histories that mix both formats fold too.
``won`` stays in every step, so completion checks read a step like a state.
"""

from __future__ import annotations

import json
from typing import Any, Iterable

STEP_VERSION = 2


def _parsed(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_step(raw: str | None) -> bool:
    data = _parsed(raw)
    return data is not None and data.get('v') == STEP_VERSION


def dump_step(before: dict[str, Any], after: dict[str, Any]) -> str:
    """The step that turns the full state ``before`` into ``after``.

    Moves only add: guesses are appended, opened and hinted lemmas only grow
    and the hint count only rises, so the step is the difference.
    """
    from games.puzzles.censorly.play import hint_count

    before_guesses = list(before.get('guesses') or [])
    after_guesses = list(after.get('guesses') or [])
    return json.dumps({
        'v': STEP_VERSION,
        'guesses': after_guesses[len(before_guesses):],
        'opened': sorted(
            set(after.get('revealed_lemmas') or []) - set(before.get('revealed_lemmas') or [])
        ),
        'hinted': sorted(
            set(after.get('hinted_lemmas') or []) - set(before.get('hinted_lemmas') or [])
        ),
        'hints': max(0, hint_count(after) - hint_count(before)),
        'last_lemma': after.get('last_lemma') or '',
        'won': bool(after.get('won')),
    }, ensure_ascii=False)


def apply_attempt(state: dict[str, Any], raw: str | None) -> dict[str, Any]:
    """The full state after an attempt whose stored state is ``raw``.

    An unreadable or empty value leaves ``state`` as it was; a full snapshot
    (the format before steps) replaces it.
    """
    from games.puzzles.censorly.play import dump_state, hint_count, load_state

    data = _parsed(raw)
    if data is None:
        return state
    if data.get('v') != STEP_VERSION:
        return load_state(raw)
    out = dict(state)
    out['guesses'] = list(state.get('guesses') or []) + [
        guess for guess in data.get('guesses') or [] if isinstance(guess, dict)
    ]
    out['revealed_lemmas'] = sorted(
        set(state.get('revealed_lemmas') or []) | set(data.get('opened') or [])
    )
    out['hinted_lemmas'] = sorted(
        set(state.get('hinted_lemmas') or []) | set(data.get('hinted') or [])
    )
    try:
        added_hints = max(0, int(data.get('hints') or 0))
    except (TypeError, ValueError):
        added_hints = 0
    out['hints_taken'] = hint_count(state) + added_hints
    out['last_lemma'] = data.get('last_lemma') or ''
    out['won'] = bool(data.get('won'))
    # Same cleaning as a stored full state (normalized words and lemmas).
    return load_state(dump_state(out))


def states_after(raws: Iterable[str | None]) -> list[dict[str, Any]]:
    """Full state after each attempt, for attempts in play order."""
    from games.puzzles.censorly.play import default_state

    state = default_state()
    out = []
    for raw in raws:
        state = apply_attempt(state, raw)
        out.append(state)
    return out


def fold_states(raws: Iterable[str | None]) -> dict[str, Any]:
    """Full state after the last of these attempts (in play order)."""
    from games.puzzles.censorly.play import default_state

    state = default_state()
    for raw in raws:
        state = apply_attempt(state, raw)
    return state
