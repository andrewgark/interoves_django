"""Rules, validation, and shared state helpers for Word Salad."""

import gzip
import hashlib
import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from games.daily.page.section import WORD_SALAD_GAME_ID  # noqa: F401  (re-exported)
from games.puzzles.salad.alphabet import known_letter_counts

_EXTRA_NOUNS_PATH = Path(__file__).resolve().parent / 'salad_valid_words.txt.gz'
_LEGACY_EXTRA_NOUNS_PATH = Path(__file__).resolve().parent / 'word_salad_nouns.txt'

# Russian, Latin and Armenian letters, and digits. «և» is one Armenian letter
# with no single-character capital, so it stays lowercase (see upper_letters).
ARMENIAN_EV = '\u0587'
WORD_RE = re.compile(r"[А-ЯЁA-Z0-9\u0531-\u0556\u0587]", re.IGNORECASE)
_TITLE_RE = re.compile(r'^(?:Словесный\s+)?Салат(?:ик)?\s*#\s*\d+$', re.IGNORECASE)
WORD_POINTS = Decimal('1')
HINT_PENALTY = Decimal('0.5')
EXTRA_MIN_LENGTH = 4
LONGEST_MISSING_CANDIDATES_LIMIT = 20
EXTRA_NOT_FOUND_COMMENT = 'Слово не найдено'
EXTRA_FOUND_COMMENT = 'Находка не по теме'
# Попытки хранят этот текст в ``comment``; старые попытки — прежний.
RARE_FOUND_COMMENT = 'Находка вне зачёта'
LEGACY_RARE_FOUND_COMMENT = 'Редкая находка'
NEAR_FOUND_COMMENT = 'Почти ответ'
# Что значит каждая категория: тултипы на доске и гайд в правилах.
KNOWN_LETTER_TOOLTIP = 'Известно из алфавитного порядка'
ANSWER_TOOLTIP = (
    'Ответ: слово по теме, загаданное автором. '
    'Каждый ответ даёт балл, салатик решён, когда найдены все ответы.'
)
RARE_FOUND_TOOLTIP = (
    'Находка вне зачёта: слово по теме, но слишком редкое или спорное, '
    'чтобы требовать его у всех. Для решения не нужно и баллов не даёт.'
)
NEAR_FOUND_TOOLTIP = (
    'Почти ответ: другая форма слова-ответа (число, падеж, уменьшительная форма). '
    'Ответом загадана другая форма, а эта баллов не даёт.'
)
EXTRA_FOUND_TOOLTIP = (
    'Находка не по теме: настоящее слово из словаря, но к теме не относится. '
    'Баллов не даёт.'
)
# Configured side words: found and stored the same way, shown in two bands.
SIDE_FOUND_COMMENTS = (RARE_FOUND_COMMENT, LEGACY_RARE_FOUND_COMMENT, NEAR_FOUND_COMMENT)
_FOUND_RARE_INDEX_LIMIT = 64
_FOUND_EXTRA_LIMIT = 64
NO_HINT_SQUARE = '🟩'
OVERFLOW_HINT_SQUARE = '*️⃣'
_HINT_KEYCAPS = ('1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟')
# A grid is 4×4 (daily salads) or 5×5.
GRID_SIDES = (4, 5)
MAX_GRID_CELLS = max(GRID_SIDES) ** 2
DEFAULT_GRID_CELLS = GRID_SIDES[0] ** 2


def upper_letters(value):
    """Upper-case text, keeping «և» one letter: str.upper() splits it into «ԵՒ»."""
    return ''.join(ch if ch == ARMENIAN_EV else ch.upper() for ch in str(value or ''))


def grid_side(grid):
    """Side of a parsed grid: 5 for 25 cells, else 4."""
    return 5 if len(grid or ()) == 25 else 4


def normalize_word(value):
    """Keep only letters and digits and normalize Ё → Е for comparisons."""
    return ''.join(WORD_RE.findall(upper_letters(value))).replace('Ё', 'Е')


def parse_grid(value):
    if isinstance(value, (list, tuple)):
        cells = []
        for raw_cell in value:
            letters = WORD_RE.findall(upper_letters(raw_cell))
            if len(letters) != 1:
                raise ValueError('Каждая клетка сетки должна содержать ровно одну букву или цифру.')
            cells.append(letters[0])
    else:
        cells = WORD_RE.findall(upper_letters(value))
    if len(cells) not in tuple(side * side for side in GRID_SIDES):
        raise ValueError('Сетка должна содержать ровно 16 букв (4×4) или 25 букв (5×5).')
    return [upper_letters(c).replace('Ё', 'Е') for c in cells]


def parse_word_list(value, *, allow_empty=False, duplicate_error='Загаданные слова не должны повторяться.'):
    if isinstance(value, (list, tuple)):
        words = [str(w).strip() for w in value if str(w).strip()]
    else:
        words = [line.strip() for line in (value or '').splitlines() if line.strip()]
    if not words:
        if allow_empty:
            return []
        raise ValueError('Добавьте хотя бы одно слово.')
    normalized = [normalize_word(word) for word in words]
    if any(not word for word in normalized):
        raise ValueError('Каждая строка слов должна содержать буквы или цифры.')
    if len(set(normalized)) != len(normalized):
        raise ValueError(duplicate_error)
    return words


def parse_words(value):
    return parse_word_list(value)


def parse_rare_words(value):
    return parse_word_list(
        value,
        allow_empty=True,
        duplicate_error='Находки вне зачёта не должны повторяться.',
    )


def parse_near_words(value):
    return parse_word_list(
        value,
        allow_empty=True,
        duplicate_error='Слова «Почти ответ» не должны повторяться.',
    )


def default_state(cells=DEFAULT_GRID_CELLS):
    """Fresh state; ``cells`` is the grid's cell count (16 or 25)."""
    return {
        'solved_indices': [],
        'hints': [],
        'hint_counts': {},
        # First letters open after the last paid hint. A hint skips letters known
        # from the alphabet, so this can be more than the number of hints.
        'hint_reveals': {},
        'active': list(range(cells)),
        'found_rare': [],
        'found_rare_words': [],
        'found_extra': [],
    }


def _normalized_index_list(values, *, limit=None):
    result = []
    for value in values or []:
        try:
            index = int(value)
        except (TypeError, ValueError):
            continue
        if index >= 0 and (limit is None or index < limit):
            result.append(index)
    return sorted(set(result))


def _normalized_counts(raw):
    """``{index: count}`` with integer keys and positive counts."""
    result = {}
    if not isinstance(raw, dict):
        return result
    for raw_index, raw_count in raw.items():
        try:
            index = int(raw_index)
            count = int(raw_count)
        except (TypeError, ValueError):
            continue
        if index >= 0 and count > 0:
            result[index] = count
    return result


def _normalized_word_list(values, *, limit):
    result = []
    seen = set()
    for value in values or []:
        word = normalize_word(value)
        if not word or word in seen:
            continue
        seen.add(word)
        result.append(word)
        if len(result) >= limit:
            break
    return result


def append_unique_word(words, value, *, limit=_FOUND_EXTRA_LIMIT):
    """Append a normalized word to a discovery-order list; return the word or ''."""
    word = normalize_word(value)
    if not word or word in {normalize_word(item) for item in (words or [])}:
        return ''
    if len(words or []) >= limit:
        return word
    words.append(word)
    return word


def load_state(raw, cells=DEFAULT_GRID_CELLS):
    """Normalized state. ``cells`` fills ``active`` only when the state has none."""
    state = default_state(cells)
    if not raw:
        return state
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return state
    if not isinstance(data, dict):
        return state
    state['solved_indices'] = _normalized_index_list(data.get('solved_indices') or data.get('solved'))
    hint_counts = _normalized_counts(data.get('hint_counts'))
    for index in _normalized_index_list(data.get('hints')):
        hint_counts[index] = max(1, hint_counts.get(index, 0))
    state['hint_counts'] = hint_counts
    state['hints'] = sorted(hint_counts)
    # A state from before hint_reveals opened exactly one letter per hint.
    reveals = _normalized_counts(data.get('hint_reveals'))
    state['hint_reveals'] = {
        index: max(count, reveals.get(index, 0)) for index, count in hint_counts.items()
    }
    active_raw = data.get('active')
    if active_raw is None:
        state['active'] = list(range(cells))
    else:
        state['active'] = _normalized_index_list(active_raw, limit=MAX_GRID_CELLS)
    state['found_rare'] = _normalized_index_list(
        data.get('found_rare'),
        limit=_FOUND_RARE_INDEX_LIMIT,
    )
    state['found_rare_words'] = _normalized_word_list(
        data.get('found_rare_words'),
        limit=_FOUND_EXTRA_LIMIT,
    )
    state['found_extra'] = _normalized_word_list(
        data.get('found_extra'),
        limit=_FOUND_EXTRA_LIMIT,
    )
    return state


def dump_state(state):
    state = load_state(state)
    return json.dumps(state, ensure_ascii=False)


def score_for_state(raw_state):
    """Net Word Salad score: one point per word, half a point per letter hint."""
    state = load_state(raw_state)
    solved = len(state.get('solved_indices') or [])
    hints = sum(int(count or 0) for count in (state.get('hint_counts') or {}).values())
    return max(Decimal('0'), WORD_POINTS * solved - HINT_PENALTY * hints)


def result_square_for_hint_count(count):
    """🟩 if the word was solved without hints; otherwise a keycap for the hint count."""
    try:
        n = int(count or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return NO_HINT_SQUARE
    if n > 10:
        return OVERFLOW_HINT_SQUARE
    return _HINT_KEYCAPS[n - 1]


# Task tag: show the answers in their stored order instead of alphabetically.
WORDS_UNORDERED_TAG = 'words_unordered'


def words_keep_order(task):
    """True when the task lists its answers as stored, not alphabetically."""
    tags = getattr(task, 'tags', None)
    return isinstance(tags, dict) and bool(tags.get(WORDS_UNORDERED_TAG))


def apply_words_unordered_tag(task, value):
    """Set or clear the «Слова не по алфавиту» tag; the caller saves ``tags``."""
    tags = dict(task.tags or {}) if isinstance(task.tags, dict) else {}
    if value:
        tags[WORDS_UNORDERED_TAG] = True
    else:
        tags.pop(WORDS_UNORDERED_TAG, None)
    task.tags = tags


def words_in_display_order(words, *, keep_order=False):
    if keep_order:
        return list(enumerate(words))
    return sorted(enumerate(words), key=lambda item: (normalize_word(item[1]), item[0]))


def known_letters(words, state, *, keep_order=False):
    """``{answer index: first letters the player knows}``.

    Letters opened by hints, plus the letters the alphabetical list gives away.
    A list in the author's own order gives nothing away.
    """
    state = load_state(state)
    solved = set(state['solved_indices'])
    ordered = [
        (index, normalize_word(word))
        for index, word in words_in_display_order(words, keep_order=keep_order)
    ]
    counts = [
        len(word) if index in solved else min(len(word), state['hint_reveals'].get(index, 0))
        for index, word in ordered
    ]
    if not keep_order:
        counts = known_letter_counts([word for _index, word in ordered], counts)
    return {index: count for (index, _word), count in zip(ordered, counts)}


def result_squares_for_state(words, state, *, keep_order=False):
    """Share squares in answer-list order; empty until the salad is complete."""
    if not words:
        return ''
    state = load_state(state)
    solved = set(state.get('solved_indices') or [])
    if len(solved) < len(words):
        return ''
    hint_counts = state.get('hint_counts') or {}
    return ''.join(
        result_square_for_hint_count(hint_counts.get(index, 0))
        for index, _word in words_in_display_order(words, keep_order=keep_order)
    )


def _elapsed_label_for_ui(attempts):
    from games.daily.timing import elapsed_label_for_complete_attempts
    from games.results.share import share_elapsed_label
    return share_elapsed_label(elapsed_label_for_complete_attempts(attempts))


def salad_hub_result_for_actor(
    task,
    *,
    team=None,
    user=None,
    anon_key=None,
    mode='general',
    game=None,
    include_other_games=False,
    attempts_info=None,
    timing_row=...,
):
    """Квадраты и время для списка салатиков. Пусто, пока салатик не собран целиком."""
    from games.models import Attempt

    try:
        _grid, words = parse_task_data(getattr(task, 'checker_data', None), getattr(task, 'answer', None) or '')
    except (TypeError, ValueError):
        return '', None
    game_arg = None if include_other_games else game
    ai = attempts_info
    if ai is None:
        ai = Attempt.manager.get_attempts_info(
            team=team,
            task=task,
            mode=mode,
            user=user,
            anon_key=anon_key,
            game=game_arg,
        )
    if not ai.attempts:
        return '', None
    state = default_state()
    for attempt in reversed(ai.attempts):
        if attempt.state:
            state = load_state(attempt.state)
            break
    squares = result_squares_for_state(words, state, keep_order=words_keep_order(task))
    if not squares:
        return '', None
    from games.daily.timing import elapsed_label_for_complete_attempts
    return squares, elapsed_label_for_complete_attempts(
        ai.attempts,
        game=game,
        task=task,
        user=user,
        anon_key=anon_key,
        **({} if timing_row is ... else {'timing_row': timing_row}),
    )


def result_points_from_attempts(attempts):
    if not attempts:
        return Decimal('0')
    return score_for_state(getattr(attempts[-1], 'state', None))


def hint_numbers_from_attempts(attempts):
    """Return result-table labels in the same order as the answer list."""
    if not attempts:
        return []
    latest = attempts[-1]
    task = getattr(latest, 'task', None)
    if task is None:
        return []
    try:
        _, words = parse_task_data(task.checker_data, '')
    except (AttributeError, ValueError):
        return []
    display_numbers = {
        original_index: display_index
        for display_index, (original_index, _word) in enumerate(
            words_in_display_order(words, keep_order=words_keep_order(task)),
            start=1,
        )
    }
    hint_counts = load_state(getattr(latest, 'state', None)).get('hint_counts') or {}
    labels = []
    for original_index, count in hint_counts.items():
        display_number = display_numbers.get(int(original_index))
        if display_number is None:
            continue
        labels.extend('{}.{}'.format(display_number, hint_number) for hint_number in range(1, int(count) + 1))
    return labels


def neighbours(index, side=4):
    row, col = divmod(index, side)
    for other in range(side * side):
        other_row, other_col = divmod(other, side)
        if other != index and max(abs(row - other_row), abs(col - other_col)) <= 1:
            yield other


def find_paths(grid, word, active=None, limit=1):
    """Return up to ``limit`` no-reuse Boggle paths for a normalized word."""
    target = normalize_word(word)
    side = grid_side(grid)
    active = set(range(len(grid))) if active is None else set(active)
    result = []

    def visit(index, position, used, path):
        if len(result) >= limit:
            return
        if grid[index] != target[position]:
            return
        used = used | {index}
        path = path + [index]
        if position == len(target) - 1:
            result.append(path)
            return
        for nxt in neighbours(index, side):
            if nxt in active and nxt not in used:
                visit(nxt, position + 1, used, path)

    if not target:
        return result
    for index in sorted(active):
        visit(index, 0, set(), [])
        if len(result) >= limit:
            break
    return result


def word_trie(words):
    """Letter trie. A finished word is stored under ``None``."""
    trie = {}
    for word in words:
        normalized = normalize_word(word)
        if not normalized:
            continue
        node = trie
        for letter in normalized:
            node = node.setdefault(letter, {})
        node[None] = normalized
    return trie


@lru_cache(maxsize=1)
def _extra_word_trie():
    return word_trie(load_extra_noun_set())


def trace_words(grid, trie, *, min_length=1, excluded=()):
    """Words from ``trie`` a player can trace: 8 neighbours, no cell reused.

    ``min_length`` is the traced form. The game dictionary walk keeps every
    stored word; the theme audit asks for 3, which is what the client accepts.
    """
    grid = tuple(grid)
    side = grid_side(grid)
    blocked = frozenset(excluded)
    found = set()

    def visit(index, node, used):
        next_node = node.get(grid[index])
        if next_node is None:
            return
        word = next_node.get(None)
        if word is not None and len(word) >= min_length and word not in blocked:
            found.add(word)
        used = used | {index}
        for other in neighbours(index, side):
            if other not in used:
                visit(other, next_node, used)

    for index in range(len(grid)):
        visit(index, trie, set())
    return found


@lru_cache(maxsize=256)
def longest_dictionary_words(grid, excluded=(), limit=LONGEST_MISSING_CANDIDATES_LIMIT):
    """Return the longest dictionary words that can be traced in a salad grid."""
    found = trace_words(tuple(grid), _extra_word_trie(), excluded=excluded)
    return tuple(sorted(found, key=lambda word: (-len(word), word))[:limit])


def all_words_solvable(grid, words, active):
    return all(find_paths(grid, word, active=active, limit=1) for word in words)


def validate_puzzle(grid_value, words_value, rare_words_value=None, near_words_value=None):
    grid = parse_grid(grid_value)
    words = parse_words(words_value)
    rare_words = parse_rare_words(rare_words_value)
    near_words = parse_near_words(near_words_value)
    cells = range(len(grid))
    if not all_words_solvable(grid, words, cells):
        raise ValueError('Для каждого слова должна существовать хотя бы одна дорожка.')
    for cell in cells:
        active = set(cells) - {cell}
        if all_words_solvable(grid, words, active):
            raise ValueError('Букву в клетке {} можно убрать уже в начальной сетке.'.format(cell + 1))
    answer_set = {normalize_word(word) for word in words}
    rare_set = {normalize_word(word) for word in rare_words}
    overlap = sorted(answer_set & rare_set)
    if overlap:
        raise ValueError(
            'Находка вне зачёта не должна совпадать с ответом: {}.'.format(', '.join(overlap))
        )
    if rare_words and not all_words_solvable(grid, rare_words, cells):
        raise ValueError('Каждую находку вне зачёта должно быть можно собрать на сетке.')
    near_set = {normalize_word(word) for word in near_words}
    overlap = sorted(answer_set & near_set)
    if overlap:
        raise ValueError(
            'Слово «Почти ответ» не должно совпадать с обязательным ответом: {}.'.format(', '.join(overlap))
        )
    overlap = sorted(rare_set & near_set)
    if overlap:
        raise ValueError(
            'Слово не может быть одновременно находкой вне зачёта и «Почти ответом»: {}.'.format(', '.join(overlap))
        )
    if near_words and not all_words_solvable(grid, near_words, cells):
        raise ValueError('Для каждого слова «Почти ответ» должна существовать хотя бы одна дорожка.')
    return grid, words


def removable_cells(grid, words, active, excluded_words=()):
    excluded = set(excluded_words)
    remaining = [word for i, word in enumerate(words) if i not in excluded]
    removable = []
    for cell in sorted(active):
        candidate = set(active) - {cell}
        if all_words_solvable(grid, remaining, candidate):
            removable.append(cell)
    return removable


def mask_for_word(word, reveal_count=0, reveal_first=False):
    normalized = normalize_word(word)
    letters = iter(normalized)
    if reveal_first:
        reveal_count = max(1, reveal_count)
    reveal_count = max(0, int(reveal_count or 0))
    letter_index = 0
    result = []
    for ch in upper_letters(word):
        if WORD_RE.match(ch):
            letter = next(letters)
            if letter_index < reveal_count:
                result.append(letter)
            else:
                result.append('⬜')
            letter_index += 1
        else:
            result.append(ch)
    return ''.join(result)


def mask_cells(mask, *, paid, opened):
    """Mask characters for the board: ``{char, is_known}``.

    ``is_known`` marks the letters the alphabet gave for free: all after the
    last paid one (``opened`` letters in), and the ones the hints skipped.
    """
    cells = []
    position = 0
    for char in mask:
        is_letter = char == '⬜' or bool(WORD_RE.match(char))
        is_free = position < opened - paid or position >= opened
        cells.append({'char': char, 'is_known': is_letter and char != '⬜' and is_free})
        position += is_letter
    return cells


def length_label(word):
    """Letter counts in parentheses, with hyphens between parts: (5), (3-5)."""
    parts = []
    for part in re.split(r'[-–—−]', word or ''):
        count = len(normalize_word(part))
        if count:
            parts.append(str(count))
    if not parts:
        return ''
    return '({})'.format('-'.join(parts))


def ru_count_label(n, one, few, many):
    """Russian plural: 1 слово, 2 слова, 5 слов."""
    n = int(n)
    absn = abs(n)
    if absn % 10 == 1 and absn % 100 != 11:
        form = one
    elif absn % 10 in (2, 3, 4) and absn % 100 not in (12, 13, 14):
        form = few
    else:
        form = many
    return '{} {}'.format(n, form)


@lru_cache(maxsize=1)
def load_extra_noun_set():
    """Generated noun lemmas, with the legacy RNC list retained as a base."""
    path = _EXTRA_NOUNS_PATH if _EXTRA_NOUNS_PATH.is_file() else _LEGACY_EXTRA_NOUNS_PATH
    if not path.is_file():
        return frozenset()
    words = set()
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt', encoding='utf-8') as handle:
        for line in handle:
            raw = line.strip()
            if not raw or raw.startswith('#'):
                continue
            word = normalize_word(raw)
            # The generated file already preserves the old RNC words, including
            # short ones.  Keep this loader permissive for that trusted base.
            if word in load_legacy_extra_noun_set() or len(word) >= EXTRA_MIN_LENGTH:
                words.add(word)
    return frozenset(words)


@lru_cache(maxsize=1)
def load_legacy_extra_noun_set():
    if not _LEGACY_EXTRA_NOUNS_PATH.is_file():
        return frozenset()
    return frozenset(
        normalize_word(line.strip())
        for line in _LEGACY_EXTRA_NOUNS_PATH.read_text(encoding='utf-8').splitlines()
        if line.strip() and not line.lstrip().startswith('#')
    )


def extra_found_word(written, puzzle_words, *, rare_words=(), user=None, anon_key=None):
    """Return a noun from the salad extras dict that is not a puzzle answer, else ''."""
    word = normalize_word(written)
    blocked = {normalize_word(item) for item in (puzzle_words or [])}
    blocked.update(normalize_word(item) for item in (rare_words or []))
    if word in blocked:
        return ''
    if in_extra_dictionary(word):
        return word
    return ''


def added_dictionary_word(word):
    """True when the word was added to the salad dictionary by a decision (SaladDictWord)."""
    if not word:
        return False
    from games.puzzles.salad.models import SaladDictWord

    return SaladDictWord.objects.filter(word=word).exists()


def in_extra_dictionary(word):
    """An off-theme noun: the dictionary file, then the words added on top of it."""
    word = normalize_word(word)
    return bool(word) and (word in load_extra_noun_set() or added_dictionary_word(word))


def extra_found_word_from_attempt(task, attempt, *, user=None, anon_key=None):
    """Dictionary extra for a rejected salad path, else ''."""
    comment = getattr(attempt, 'comment', None) or ''
    if comment not in (EXTRA_NOT_FOUND_COMMENT, EXTRA_FOUND_COMMENT):
        return ''
    written, words, rare_words = path_word_from_attempt(task, attempt)
    if not written:
        return ''
    return extra_found_word(written, words, rare_words=rare_words, user=user, anon_key=anon_key)


def path_word_from_attempt(task, attempt):
    """Return (written, required_words, side_words) for a salad path attempt.

    Side words are the configured rare words and near-answers together.
    """
    try:
        payload = json.loads(attempt.text or '')
        path = [int(index) for index in (payload.get('path') or [])]
        grid, words, rare_words, near_words = parse_task_puzzle(getattr(task, 'checker_data', None), '')
        written = ''.join(grid[index] for index in path)
    except (TypeError, ValueError, IndexError, KeyError, json.JSONDecodeError):
        return '', [], []
    return written, words, rare_words + near_words


def theme_from_text(value):
    """Theme value for display: drop title leftovers and a leading «Тема:»."""
    theme = (value or '').strip()
    if not theme or _TITLE_RE.match(theme):
        return ''
    theme = ' '.join(theme.split())
    if theme.lower().startswith('тема:'):
        theme = theme[5:].strip()
    return theme


def archive_card_parts(task):
    """Theme and word count for the public salad list: («Города России», «6 слов»)."""
    try:
        _, words = parse_task_data(getattr(task, 'checker_data', None), '')
        n_words = len(words)
    except Exception:
        n_words = 0
    theme = theme_from_text(getattr(task, 'theme', None))
    words_label = ru_count_label(n_words, 'слово', 'слова', 'слов') if n_words else ''
    return theme, words_label


class InvalidSaladTask(ValueError):
    """Stored task data does not parse; retrying the same revision cannot help."""


def parse_task_puzzle(checker_data, answer):
    """Return (grid, words, rare_words, near_words) from stored task data."""
    try:
        data = json.loads(checker_data or '{}')
    except (TypeError, ValueError):
        raise InvalidSaladTask('checker_data должен быть JSON с полями grid и words.')
    if not isinstance(data, dict):
        raise InvalidSaladTask('checker_data должен быть JSON-объектом с полями grid и words.')
    try:
        grid = parse_grid(data.get('grid'))
        words_raw = data.get('words') if data.get('words') is not None else answer
        words = parse_words(words_raw)
        rare_words = parse_rare_words(data.get('rare_words'))
        near_words = parse_near_words(data.get('near_words'))
    except InvalidSaladTask:
        raise
    except ValueError as exc:
        raise InvalidSaladTask(str(exc)) from exc
    return grid, words, rare_words, near_words


def parse_task_payload(checker_data, answer):
    """Return (grid, words, rare_words); near-answers come from parse_task_puzzle."""
    grid, words, rare_words, _near_words = parse_task_puzzle(checker_data, answer)
    return grid, words, rare_words


def side_words_of(rare_words, near_words):
    """Configured side words in stored-index order: rare words, then near-answers."""
    return list(rare_words or []) + list(near_words or [])


def parse_task_data(checker_data, answer):
    grid, words, _rare_words = parse_task_payload(checker_data, answer)
    return grid, words


def validate_task_data(checker_data, answer):
    grid, words, rare_words, near_words = parse_task_puzzle(checker_data, answer)
    return validate_puzzle(grid, words, rare_words, near_words)


def format_grid_text(grid):
    grid = parse_grid(grid)
    side = grid_side(grid)
    return '\n'.join(' '.join(grid[row * side:(row + 1) * side]) for row in range(side))


def format_words_text(words):
    if not words:
        return ''
    return '\n'.join(parse_word_list(words, allow_empty=True))


def serialize_task_data(grid_value, words_value, rare_words_value=None, near_words_value=None):
    grid = parse_grid(grid_value)
    words = parse_words(words_value)
    rare_words = parse_rare_words(rare_words_value)
    near_words = parse_near_words(near_words_value)
    payload = {'grid': grid, 'words': words}
    if rare_words:
        payload['rare_words'] = rare_words
    if near_words:
        payload['near_words'] = near_words
    return json.dumps(payload, ensure_ascii=False)


def task_data_signature(checker_data, answer=''):
    """Return puzzle semantics without derived metadata fields."""
    try:
        grid, words, rare_words, near_words = parse_task_puzzle(checker_data, answer)
    except (TypeError, ValueError, json.JSONDecodeError):
        return (checker_data or '',)
    return (
        tuple(grid),
        tuple(normalize_word(word) for word in words),
        tuple(normalize_word(word) for word in rare_words),
        tuple(normalize_word(word) for word in near_words),
    )


def add_longest_missing_words(checker_data):
    """Add the saved dictionary snapshot to an already validated puzzle."""
    data = json.loads(checker_data or '{}')
    grid, words, rare_words, near_words = parse_task_puzzle(checker_data, '')
    data['longest_missing_words'] = list(longest_dictionary_words(
        tuple(grid),
        tuple(normalize_word(word) for word in words + rare_words + near_words),
        limit=LONGEST_MISSING_CANDIDATES_LIMIT,
    ))
    return json.dumps(data, ensure_ascii=False)


def found_side_names(state, side_words=None):
    """Side words a player found, by name.

    ``found_rare_words`` is the record. ``found_rare`` indexes the side list
    (rares, then near-answers) as it was at the find, so any edit of either
    list shifts it onto other words; it is read only for a state from before
    names were kept.
    """
    state = load_state(state)
    names = list(state.get('found_rare_words') or [])
    if names:
        return names
    found_rare = set(state.get('found_rare') or [])
    for index, word in enumerate(side_words or []):
        name = normalize_word(word)
        if index in found_rare and name and name not in names:
            names.append(name)
    return names


def side_finds_from_state(state, rare_words=None):
    """Return (extra_words, side_words_found) from chain state.

    ``rare_words`` is the side list: rares, then near-answers.
    """
    state = load_state(state)
    return list(state.get('found_extra') or []), found_side_names(state, rare_words)


def classify_side_finds(state, words, rare_words=None, near_words=None):
    """Split stored finds into rare, near-answer and extra pills for the current lists."""
    extra, rare_names = side_finds_from_state(state, side_words_of(rare_words, near_words))
    answer_set = {normalize_word(item) for item in (words or [])}
    rare_set = {normalize_word(item) for item in side_words_of(rare_words, near_words)}
    found = []
    seen = set()
    for word in extra + rare_names:
        if not word or word in seen:
            continue
        seen.add(word)
        found.append(word)

    def found_pills(configured):
        pills = []
        for index, word in words_in_display_order(configured or []):
            normalized = normalize_word(word)
            if normalized not in seen or normalized in answer_set:
                continue
            pills.append({
                'index': index,
                'original': word,
                'normalized': normalized,
            })
        return pills

    extra_ui = [word for word in found if word not in rare_set and word not in answer_set]
    return found_pills(rare_words), found_pills(near_words), extra_ui


def hint_word_key(word):
    """A key of an answer for its hint form: a page from before an edit of the
    answers asks for a hint by a number that now names another word.

    Keyed with the site secret: the key itself does not spell the word.
    """
    from django.utils.crypto import salted_hmac

    return salted_hmac('interoves.salad.hint-word', normalize_word(word)).hexdigest()[:16]


def board_key(grid):
    """A short key that changes only with the letters on the board.

    The page keeps its own finds and the board's rotation under this key. A
    Task save rotates attempt_revision even when only the rare words change,
    and keying on that dropped the player's board state on every edit.
    """
    return hashlib.sha1(''.join(grid or ()).encode('utf-8')).hexdigest()[:12]


def build_ui_context(
    grid, words, state=None, attempts=None, rare_words=None, near_words=None, points_multiplier=1,
    keep_order=False,
):
    """Board UI. ``points_multiplier`` (task points) scales the previewed word and hint points.

    ``keep_order`` lists the answers as stored instead of alphabetically.
    """
    state = load_state(state, len(grid))
    side = grid_side(grid)
    solved = set(state.get('solved_indices') or [])
    hint_counts = state.get('hint_counts') or {}
    active = set(state.get('active', []))
    rare_words = list(rare_words or [])
    near_words = list(near_words or [])
    rare_ui, near_ui, extra_ui = classify_side_finds(state, words, rare_words, near_words)
    grid_rows = []
    for row_index in range(side):
        row = []
        for col_index in range(side):
            index = row_index * side + col_index
            letter = grid[index]
            row.append({
                'index': index,
                'letter': letter,
                'is_active': index in active,
            })
        grid_rows.append(row)

    known = known_letters(words, state, keep_order=keep_order)
    words_ui = []
    for index, word in words_in_display_order(words, keep_order=keep_order):
        normalized = normalize_word(word)
        hint_count = min(len(normalized), int(hint_counts.get(index, 0) or 0))
        opened = min(len(normalized), state['hint_reveals'].get(index, 0))
        mask = word if index in solved else mask_for_word(word, reveal_count=known[index])
        words_ui.append({
            'index': index,
            'original': word,
            'normalized': normalized,
            'mask_html': mask,
            'mask_chars': list(mask),
            'mask_cells': mask_cells(mask, paid=hint_count, opened=opened),
            'length': len(normalized),
            'length_label': length_label(word),
            'is_solved': index in solved,
            'is_hinted': hint_count > 0,
            'hint_count': hint_count,
            'hint_reveal': opened,
            'next_hint_number': hint_count + 1,
            'next_hint_letter': known[index] + 1,
            'can_hint': index not in solved and known[index] < len(normalized),
            'hint_key': hint_word_key(normalized),
        })

    return {
        'grid_rows': grid_rows,
        'grid_side': side,
        'board_key': board_key(grid),
        'words': words_ui,
        'words_keep_order': bool(keep_order),
        'rare_words': rare_ui,
        'near_words': near_ui,
        'extra_words': extra_ui,
        # Every configured side word: the page finds rares and near-answers alike.
        'rare_normalized': [normalize_word(word) for word in rare_words + near_words],
        'near_normalized': [normalize_word(word) for word in near_words],
        'rare_tooltip': RARE_FOUND_TOOLTIP,
        'near_tooltip': NEAR_FOUND_TOOLTIP,
        'extra_tooltip': EXTRA_FOUND_TOOLTIP,
        'answer_tooltip': ANSWER_TOOLTIP,
        'known_letter_tooltip': KNOWN_LETTER_TOOLTIP,
        'word_points': WORD_POINTS * Decimal(str(points_multiplier)),
        'hint_penalty': HINT_PENALTY * Decimal(str(points_multiplier)),
        'solved_indices': sorted(solved),
        'hints': sorted(index for index, count in hint_counts.items() if count > 0),
        'hint_counts': hint_counts,
        'active': sorted(active),
        'has_spent_cells': len(active) < len(grid),
        'is_complete': len(solved) == len(words),
        'words_total': len(words),
        'result_squares': result_squares_for_state(words, state, keep_order=keep_order),
        'elapsed_label': (
            _elapsed_label_for_ui(attempts) if len(solved) == len(words) else ''
        ),
    }
