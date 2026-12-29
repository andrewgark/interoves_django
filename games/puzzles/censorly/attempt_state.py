"""What a Цензурка ``Attempt.state`` holds: the move's own step.

The player's live state is ``ChainTaskState``. Until 2026-11 every attempt
also stored a full copy of that state after its move (every guess and opened
lemma so far): ~4 KB per attempt on average, up to 64 KB, ~120 MB for one
popular edition, and growing with every move. An attempt now stores only what
its move changed::

    {"v": 2, "guesses": [{"word", "lemma", "hits"}], "opened": [lemma, ...],
     "hinted": [lemma, ...], "hints": 1, "last_lemma": "...", "won": false,
     "letters": {title token id: opened letters}}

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
    old_letters = before.get('title_letters') or {}
    letters = {
        key: count for key, count in (after.get('title_letters') or {}).items()
        if count != old_letters.get(key)
    }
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
        **({'letters': letters} if letters else {}),
    }, ensure_ascii=False)


def apply_attempt(state: dict[str, Any], raw: str | None) -> dict[str, Any]:
    """The full state after an attempt whose stored state is ``raw``.

    An unreadable or empty value leaves ``state`` as it was; a full snapshot
    (the format before steps) replaces it.
    """
    from games.puzzles.censorly.play import (
        _clean_lemma_list,
        clean_guesses,
        clean_title_letters,
        hint_count,
        load_state,
    )
    from games.puzzles.censorly.text.normalize import normalize_surface

    data = _parsed(raw)
    if data is None:
        return state
    if data.get('v') != STEP_VERSION:
        return load_state(raw)
    # ``state`` is already clean (a loaded state or an earlier fold), so only
    # the step's own values are cleaned. Re-cleaning the whole state after
    # every step made a fold quadratic: after the 2026-11-30 backfill every
    # history is steps, and Цензурка statistics took 9-40 s in the worker.
    added = clean_guesses([
        guess for guess in data.get('guesses') or [] if isinstance(guess, dict)
    ])
    try:
        added_hints = max(0, int(data.get('hints') or 0))
    except (TypeError, ValueError):
        added_hints = 0
    last_lemma = data.get('last_lemma')
    return {
        'guesses': list(state.get('guesses') or []) + added,
        'revealed_lemmas': sorted(
            set(state.get('revealed_lemmas') or []) | set(_clean_lemma_list(data.get('opened')))
        ),
        'last_lemma': normalize_surface(last_lemma) if isinstance(last_lemma, str) else '',
        'hinted_lemmas': sorted(
            set(state.get('hinted_lemmas') or []) | set(_clean_lemma_list(data.get('hinted')))
        ),
        'won': bool(data.get('won')),
        'hints_taken': hint_count(state) + added_hints,
        'title_letters': {
            **(state.get('title_letters') or {}), **clean_title_letters(data.get('letters')),
        },
    }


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
    """Full state after the last of these attempts (in play order).

    The same result as applying ``apply_attempt`` one by one, but the lemma
    sets are kept open across steps and sorted once: statistics fold every
    player's whole history (thousands of players on a popular day).
    """
    from games.puzzles.censorly.play import (
        _clean_lemma_list,
        clean_guesses,
        clean_title_letters,
        default_state,
        hint_count,
        load_state,
    )
    from games.puzzles.censorly.text.normalize import normalize_surface

    state = default_state()
    open_steps = False
    guesses: list[dict[str, Any]] = []
    revealed: set[str] = set()
    hinted: set[str] = set()
    hints = 0
    letters: dict[str, int] = {}
    last_lemma = ''
    won = False
    for raw in raws:
        data = _parsed(raw)
        if data is None:
            continue
        if data.get('v') != STEP_VERSION:
            state = load_state(raw)
            open_steps = False
            continue
        if not open_steps:
            guesses = list(state.get('guesses') or [])
            revealed = set(state.get('revealed_lemmas') or [])
            hinted = set(state.get('hinted_lemmas') or [])
            hints = hint_count(state)
            letters = dict(state.get('title_letters') or {})
            open_steps = True
        guesses.extend(clean_guesses([
            guess for guess in data.get('guesses') or [] if isinstance(guess, dict)
        ]))
        revealed.update(_clean_lemma_list(data.get('opened')))
        hinted.update(_clean_lemma_list(data.get('hinted')))
        try:
            hints += max(0, int(data.get('hints') or 0))
        except (TypeError, ValueError):
            pass
        letters.update(clean_title_letters(data.get('letters')))
        raw_last = data.get('last_lemma')
        last_lemma = normalize_surface(raw_last) if isinstance(raw_last, str) else ''
        won = bool(data.get('won'))
    if open_steps:
        state = {
            'guesses': guesses,
            'revealed_lemmas': sorted(revealed),
            'last_lemma': last_lemma,
            'hinted_lemmas': sorted(hinted),
            'won': won,
            'hints_taken': hints,
            'title_letters': letters,
        }
    return state
