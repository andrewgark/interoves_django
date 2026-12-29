# Парсинг и UI-состояние заданий типа «raddle» (лестница слов с подсказками, как raddle.quest).
#
# checker_data (JSON):
#   {
#     "lengths": [5, 9, 7, "5-9", "5 3", ...],   # int или str ("5", "5-9", "5 3")
#     "hints": ["Житель ____а", "____ без двух первых букв", ...],
#     # Ровно len(lengths)-1 подсказок: hints[i] — переход words[i] → words[i+1].
#     # В тексте: ____ / {prev}/{word}/{from} = предыдущее слово;
#     #           ... / … / {next} = следующее слово.
#     # Если слота для следующего нет — при известном next дописывается « → NEXT».
#     "raddle_assist": { "enabled": true, "fractions": [1, 0.4, 0] }
#     # In-game 💡: Hint.desc = raddle_clue:N / raddle_answer:N (points_penalty=0, баллы через fractions)
#     "mixed_script": true
#     # Разрешены и кириллица, и латиница во всех полях; UK-флаг не показывают
#     # (какие слова на латинице — секрет); сверху — сколько слов на латинице.
#   }
#
# Первое и последнее слово показываются сразу; игрок может сдавать только первое и
# последнее из ещё нерешённых. При верном ответе подсказка между словами уходит в «использованные».

import hashlib
import json
import random
import re

from games.puzzles.core.normalize_ops import RADDLE_WORD, normalize

_LENGTH_PARTS_HYPHEN = re.compile(r'^(\d+)\s*-\s*(\d+)$')
_LENGTH_PARTS_SPACE = re.compile(r'^(\d+)\s+(\d+)$')
_RADDLE_ASSIST_CLUE_DESC = re.compile(r'^raddle_clue:(\d+)$', re.I)
_RADDLE_ASSIST_ANSWER_DESC = re.compile(r'^raddle_answer:(\d+)$', re.I)
_RADDLE_ASSIST_LETTER_DESC = re.compile(r'^raddle_letter:(\d+):(\d+)$', re.I)
_RADDLE_IS_LETTER_RE = re.compile(r'^[0-9a-zа-яё]$', re.I)
_RADDLE_HAS_LATIN_RE = re.compile(r'[a-z]', re.I)
_RADDLE_HAS_CYRILLIC_RE = re.compile(r'[а-яё]', re.I)
_RADDLE_HAS_DIGIT_RE = re.compile(r'[0-9]')
_RADDLE_WORD_CATEGORY_LABELS = {
    'cyrillic': 'слово на кириллице',
    'latin': 'слово на латинице',
    'digits': 'слово только из цифр',
    'cyrillic_digits': 'слово из кириллицы и цифр',
    'latin_digits': 'слово из латиницы и цифр',
    'mixed': 'слово из кириллицы и латиницы',
    'mixed_digits': 'слово из кириллицы, латиницы и цифр',
}
RADDLE_INPUT_FORMAT_SLOT = '#'


def raddle_word_core(word):
    """Буквы и цифры без пробелов, дефисов и прочей пунктуации (для сравнения и длины)."""
    return normalize(str(word or ''), RADDLE_WORD)


def raddle_word_is_latin(word):
    """Ответ на латинице: есть латинские буквы и нет кириллицы (пунктуация/цифры не мешают)."""
    s = str(word or '')
    return bool(_RADDLE_HAS_LATIN_RE.search(s)) and not bool(_RADDLE_HAS_CYRILLIC_RE.search(s))


def raddle_word_class(word):
    """Класс алфавита слова; пунктуация в классификации не участвует."""
    s = str(word or '')
    has_latin = bool(_RADDLE_HAS_LATIN_RE.search(s))
    has_cyrillic = bool(_RADDLE_HAS_CYRILLIC_RE.search(s))
    has_digits = bool(_RADDLE_HAS_DIGIT_RE.search(s))
    return _raddle_word_class_from_flags(has_latin, has_cyrillic, has_digits)


def _raddle_word_class_from_flags(has_latin, has_cyrillic, has_digits):
    if has_latin and has_cyrillic:
        category = 'mixed_digits' if has_digits else 'mixed'
    elif has_latin:
        category = 'latin_digits' if has_digits else 'latin'
    elif has_cyrillic:
        category = 'cyrillic_digits' if has_digits else 'cyrillic'
    elif has_digits:
        category = 'digits'
    else:
        category = 'cyrillic'
    return {
        'category': category,
        'category_label': _RADDLE_WORD_CATEGORY_LABELS[category],
        'has_latin': has_latin,
        'has_cyrillic': has_cyrillic,
        'has_digits': has_digits,
    }


def raddle_word_class_for_options(words):
    """Объединённый класс для всех допустимых вариантов одного ответа."""
    classes = [raddle_word_class(word) for word in (words or [])]
    if not classes:
        return raddle_word_class('')
    return _raddle_word_class_from_flags(
        any(item['has_latin'] for item in classes),
        any(item['has_cyrillic'] for item in classes),
        any(item['has_digits'] for item in classes),
    )


def count_latin_raddle_words(words):
    return sum(1 for w in (words or []) if raddle_word_is_latin(w))


def mixed_script_notice(latin_count):
    """
    Жирное предупреждение для mixed_script:
    «N слово/слова/слов должно/должны быть написано/написаны на латинице…»
    """
    n = int(latin_count or 0)
    if n <= 0:
        return ''
    mod10 = n % 10
    mod100 = n % 100
    if mod10 == 1 and mod100 != 11:
        word_form = 'слово'
        verb = 'должно быть написано'
    elif mod10 in (2, 3, 4) and mod100 not in (12, 13, 14):
        word_form = 'слова'
        verb = 'должны быть написаны'
    else:
        word_form = 'слов'
        verb = 'должны быть написаны'
    return (
        '{} {} {} на латинице, остальное на кириллице'.format(n, word_form, verb)
    )


def raddle_input_format(canonical_word=None, mask=None):
    """
    Шаблон ввода для клиента: # — слот буквы, остальное — литералы (дефис, пробел…).
    Структура ответа без раскрытия букв.
    """
    if canonical_word:
        return ''.join(
            RADDLE_INPUT_FORMAT_SLOT
            if _RADDLE_IS_LETTER_RE.match(ch)
            else ch
            for ch in canonical_word
        )
    if mask and mask.get('type') == 'parts':
        a, b = mask['parts']
        sep = mask.get('sep', '-')
        return (
            (RADDLE_INPUT_FORMAT_SLOT * a) + sep
            + (RADDLE_INPUT_FORMAT_SLOT * b)
        )
    if mask and mask.get('type') == 'fixed':
        return RADDLE_INPUT_FORMAT_SLOT * mask['length']
    return RADDLE_INPUT_FORMAT_SLOT * 5

DEFAULT_RADDLE_ASSIST_FRACTIONS = [1, 0.5, 0]
# One opened letter takes this much off the word, never below zero.
RADDLE_LETTER_PENALTY = '0.2'


def parse_length_mask(value):
    """Разбор маски длины: число, «a-b» (дефис) или «a b» (пробел)."""
    if isinstance(value, bool):
        return {'type': 'unknown', 'label': str(value)}
    if isinstance(value, int):
        return {'type': 'fixed', 'length': value, 'label': str(value)}
    s = str(value).strip()
    if re.match(r'^\d+$', s):
        n = int(s)
        return {'type': 'fixed', 'length': n, 'label': s}
    m = _LENGTH_PARTS_HYPHEN.match(s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return {'type': 'parts', 'parts': (a, b), 'sep': '-', 'label': '{}-{}'.format(a, b)}
    m = _LENGTH_PARTS_SPACE.match(s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return {'type': 'parts', 'parts': (a, b), 'sep': ' ', 'label': '{} {}'.format(a, b)}
    return {'type': 'unknown', 'label': s}


def length_label_from_word(word):
    """Подпись длины по структуре слова: «РОБИН ГУД» → «5 3», «САНКТ-ПЕТЕРБУРГ» → «5-9»."""
    out = []
    n = 0
    for ch in str(word or ''):
        if _RADDLE_IS_LETTER_RE.match(ch):
            n += 1
        else:
            if n:
                out.append(str(n))
                n = 0
            out.append(ch)
    if n:
        out.append(str(n))
    return ''.join(out) if out else '0'


def split_word_alternatives(raw):
    parts = [p.strip() for p in str(raw or '').split('|')]
    parts = [p for p in parts if p]
    if not parts:
        return '', ['']
    return parts[0], parts


def word_length_matches(word, mask):
    core = raddle_word_core(word)
    if mask['type'] == 'fixed':
        return len(core) == mask['length']
    if mask['type'] == 'parts':
        a, b = mask['parts']
        return len(core) == a + b
    return True


# Avoid the emoji variation selector: its glyph width differs by platform.
_MASK_SQUARE = '◼'


def length_mask_display(mask, canonical_word=None):
    if canonical_word:
        return raddle_input_format(canonical_word).replace(
            RADDLE_INPUT_FORMAT_SLOT, _MASK_SQUARE
        )
    if mask['type'] == 'parts':
        a, b = mask['parts']
        sep = mask.get('sep', '-')
        return (_MASK_SQUARE * a) + sep + (_MASK_SQUARE * b)
    if mask['type'] == 'fixed':
        return _MASK_SQUARE * mask['length']
    return _MASK_SQUARE * 5


def ladder_title(task) -> str:
    """Название, как в шапке Лесенки: своё (``tags.title``) или «От ПЕРВОЕ до ПОСЛЕДНЕЕ»."""
    tags = task.tags if isinstance(getattr(task, 'tags', None), dict) else {}
    custom = str(tags.get('title') or '').strip()
    if custom:
        return custom
    words = (parse_raddle_data(task) or {}).get('words') or []
    if words and words[0] and words[-1]:
        return 'От {} до {}'.format(words[0], words[-1])
    return ''


def parse_raddle_data(task):
    """
    Возвращает dict с keys: lengths, hints, words, word_accept, masks, n_words
    или None при ошибке разбора.
    """
    if getattr(task, 'task_type', None) != 'raddle':
        return None
    raw = (getattr(task, 'checker_data', None) or '').strip()
    data = {}
    if raw:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None
    lengths_raw = data.get('lengths')
    hints = data.get('hints')
    words_raw = data.get('words')
    if lengths_raw is None or hints is None:
        return None
    if not isinstance(lengths_raw, list) or not isinstance(hints, list):
        return None
    if words_raw is None:
        answer = (getattr(task, 'answer', None) or '').strip()
        if not answer:
            return None
        words_raw = [ln.strip() for ln in answer.splitlines() if ln.strip()]
    if not isinstance(words_raw, list) or not words_raw:
        return None
    n = len(words_raw)
    if len(lengths_raw) != n:
        return None
    if len(hints) != max(0, n - 1):
        return None
    words = []
    word_accept = []
    for w in words_raw:
        canon, opts = split_word_alternatives(w)
        words.append(canon)
        word_accept.append(opts)
    masks = [parse_length_mask(x) for x in lengths_raw]
    assist = _parse_raddle_assist_block(data.get('raddle_assist'))
    mixed_script = bool(data.get('mixed_script'))
    emojis_raw = data.get('emojis')
    emojis = list(emojis_raw) if isinstance(emojis_raw, list) else []
    emojis = (emojis + [''] * n)[:n]
    return {
        'lengths': lengths_raw,
        'hints': list(hints),
        'words': words,
        'word_accept': word_accept,
        'masks': masks,
        'n_words': n,
        'assist': assist,
        'mixed_script': mixed_script,
        'emojis': emojis,
    }


def _parse_raddle_assist_block(raw):
    if not isinstance(raw, dict):
        return {'enabled': True, 'fractions': list(DEFAULT_RADDLE_ASSIST_FRACTIONS)}
    fractions = raw.get('fractions', DEFAULT_RADDLE_ASSIST_FRACTIONS)
    if not isinstance(fractions, list) or len(fractions) < 3:
        fractions = list(DEFAULT_RADDLE_ASSIST_FRACTIONS)
    try:
        fractions = [float(x) for x in fractions[:3]]
    except (TypeError, ValueError):
        fractions = list(DEFAULT_RADDLE_ASSIST_FRACTIONS)
    enabled = raw.get('enabled', True)
    return {'enabled': bool(enabled), 'fractions': fractions}


def is_raddle_in_game_assist_hint(hint):
    desc = (getattr(hint, 'desc', None) or '').strip()
    return bool(
        _RADDLE_ASSIST_CLUE_DESC.match(desc)
        or _RADDLE_ASSIST_ANSWER_DESC.match(desc)
        or _RADDLE_ASSIST_LETTER_DESC.match(desc)
    )


def parse_raddle_assist_desc(desc):
    """(word_index, tier) где tier: 1=clue, 2=answer; или None."""
    desc = (desc or '').strip()
    m = _RADDLE_ASSIST_CLUE_DESC.match(desc)
    if m:
        return int(m.group(1)), 1
    m = _RADDLE_ASSIST_ANSWER_DESC.match(desc)
    if m:
        return int(m.group(1)), 2
    return None


def find_raddle_assist_hint(task, word_index, tier):
    """Hint с desc raddle_clue:N / raddle_answer:N, если автор завёл в админке."""
    want = 'raddle_clue:{}'.format(word_index) if tier == 1 else 'raddle_answer:{}'.format(word_index)
    for hint in task.get_hints():
        if (hint.desc or '').strip().lower() == want.lower():
            return hint
    return None


def ensure_raddle_assist_hints(task):
    """
    Создаёт Hint для in-game 💡 / 💡💡 (desc=raddle_clue:N / raddle_answer:N).
    Нужны для HintAttempt и штрафов; в панели игрока не показываются (get_player_hints).
    """
    from games.models import Hint

    if getattr(task, 'task_type', None) != 'raddle':
        return 0
    parsed = parse_raddle_data(task)
    if not parsed:
        return 0
    n = parsed['n_words']
    if n < 3:
        return 0
    existing = {
        (h.desc or '').strip().lower(): h
        for h in Hint.objects.filter(task=task)
        if (h.desc or '').strip()
    }
    created = 0
    for wi in range(1, n - 1):
        for tier, prefix in (
            (1, 'raddle_clue'),
            (2, 'raddle_answer'),
        ):
            desc = '{}:{}'.format(prefix, wi)
            key = desc.lower()
            if key in existing:
                continue
            Hint.objects.create(
                task=task,
                number='{}.{}'.format(tier, wi),
                desc=desc,
                text='',
                points_penalty=0,
            )
            created += 1
    return created


def word_solve_credit(tier, assist_config):
    from decimal import Decimal
    fractions = (assist_config or {}).get('fractions', DEFAULT_RADDLE_ASSIST_FRACTIONS)
    idx = max(0, min(int(tier or 0), len(fractions) - 1))
    try:
        return Decimal(str(fractions[idx]))
    except (TypeError, ValueError, ArithmeticError):
        return Decimal(str(DEFAULT_RADDLE_ASSIST_FRACTIONS[idx]))


def assist_penalty_for_tier(tier, assist_config):
    """Сколько баллов снимает переход на указанный тир подсказки."""
    try:
        tier = int(tier)
    except (TypeError, ValueError):
        tier = 0
    if tier <= 0:
        from decimal import Decimal
        return Decimal('0')
    before = word_solve_credit(tier - 1, assist_config)
    after = word_solve_credit(tier, assist_config)
    return max(before - after, before * 0)


def word_letters(word):
    """Letters and digits of a ladder word: what the input cells hold."""
    return ''.join(ch for ch in str(word or '') if _RADDLE_IS_LETTER_RE.match(ch))


def normalize_raddle_letters(raw, n_words):
    """word_index → how many first letters are opened, for middle words."""
    out = {}
    for key, value in (raw.items() if isinstance(raw, dict) else ()):
        try:
            index, count = int(key), int(value)
        except (TypeError, ValueError):
            continue
        if 0 < index < n_words - 1 and count > 0:
            out[str(index)] = count
    return out


def resolve_assist_letters(state, hint_attempts=None):
    """word_index → opened letters, from the chain state and HintAttempt rows."""
    letters = {}
    for key, value in ((state or {}).get('letters') or {}).items():
        letters[int(key)] = int(value)
    for attempt in hint_attempts or []:
        if not getattr(attempt, 'is_real_request', True):
            continue
        match = _RADDLE_ASSIST_LETTER_DESC.match(
            (getattr(getattr(attempt, 'hint', None), 'desc', None) or '').strip()
        )
        if match:
            index, position = int(match.group(1)), int(match.group(2))
            letters[index] = max(letters.get(index, 0), position)
    return letters


def sellable_letters(word):
    """The last hidden letter is not sold: it would solve the word by itself."""
    return max(0, len(word_letters(word)) - 1)


def raddle_letter_hint(task, word_index, position):
    """The Hint row of one letter, created on first use.

    Without signals: the row costs nothing by itself, so a new one must not
    make the release rebuild its results.
    """
    from games.models import Hint

    desc = 'raddle_letter:{}:{}'.format(word_index, position)
    hint = Hint.objects.filter(task=task, desc=desc).order_by('pk').first()
    if hint is None:
        Hint.objects.bulk_create([Hint(
            task=task, number='3.{}.{}'.format(word_index, position),
            desc=desc, text='', points_penalty=0,
        )])
        hint = Hint.objects.filter(task=task, desc=desc).order_by('pk').first()
    return hint


def word_credit(tier, letters, assist_config):
    """Points left for a word after its clue or answer and its opened letters."""
    from decimal import Decimal

    credit = word_solve_credit(tier, assist_config)
    return max(credit - Decimal(RADDLE_LETTER_PENALTY) * int(letters or 0), credit * 0)


def assist_level(tier, letters, assist_config):
    """How a solved word is coloured: 0 no help, 1 with help, 2 nothing left."""
    if tier >= 2 or (letters and word_credit(tier, letters, assist_config) <= 0):
        return 2
    return 1 if tier or letters else 0


def resolve_assist_tiers(state, hint_attempts=None):
    """word_index → tier (0..2) из chain state и HintAttempt."""
    tiers = {}
    raw = state.get('assist_tier') or {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                tiers[int(k)] = max(0, min(2, int(v)))
            except (TypeError, ValueError):
                pass
    for ha in hint_attempts or []:
        if not getattr(ha, 'is_real_request', True):
            continue
        hint = getattr(ha, 'hint', None)
        if hint is None:
            continue
        parsed = parse_raddle_assist_desc(hint.desc)
        if parsed is None:
            continue
        wi, tier = parsed
        tiers[wi] = max(tiers.get(wi, 0), tier)
    return tiers


def apply_assist_tier(state, word_index, tier):
    state = dict(state)
    assist = dict(state.get('assist_tier') or {})
    key = str(int(word_index))
    assist[key] = max(int(assist.get(key, 0)), int(tier))
    state['assist_tier'] = assist
    return state


def apply_letter(state, word_index):
    """State with one more opened letter of the word."""
    letters = dict((state or {}).get('letters') or {})
    key = str(int(word_index))
    letters[key] = int(letters.get(key, 0)) + 1
    return {**state, 'letters': letters}


def validate_raddle_checker_data(raw_text, answer_text=None):
    """Список строк-ошибок для админки (пустой = ок)."""
    errors = []
    if not (raw_text or '').strip():
        errors.append('checker_data пустой')
        return errors
    try:
        data = json.loads(raw_text)
    except (ValueError, TypeError) as e:
        errors.append('checker_data не JSON: {}'.format(e))
        return errors
    if not isinstance(data, dict):
        errors.append('checker_data должен быть JSON-объектом')
        return errors
    lengths = data.get('lengths')
    hints = data.get('hints')
    words = data.get('words')
    n_words = None
    if isinstance(words, list) and words:
        n_words = len(words)
    elif isinstance(lengths, list) and lengths:
        n_words = len(lengths)
    elif (answer_text or '').strip():
        n_words = len([ln for ln in answer_text.splitlines() if ln.strip()])

    if not isinstance(lengths, list) or not lengths:
        errors.append('нет lengths (непустой список)')
    if not isinstance(hints, list):
        errors.append(
            'нет hints (список): подсказок должно быть на 1 меньше, чем слов '
            '(каждая — переход от слова к следующему)'
        )
    elif n_words is not None and len(hints) != max(0, n_words - 1):
        errors.append(
            'число подсказок (hints) должно быть на 1 меньше числа слов '
            '(сейчас подсказок {}, слов {}; каждая подсказка — переход '
            'от слова к следующему)'.format(len(hints), n_words)
        )
    if isinstance(hints, list):
        for i, h in enumerate(hints):
            if not str(h or '').strip():
                errors.append(
                    'подсказка #{} пустая (hints[{}] — переход '
                    'words[{}] → words[{}])'.format(i + 1, i, i, i + 1)
                )
    if isinstance(lengths, list) and isinstance(words, list) and words and len(lengths) != len(words):
        errors.append('lengths и words разной длины ({} и {})'.format(len(lengths), len(words)))
    if words is None and not (answer_text or '').strip():
        errors.append('нет words в JSON и пустой answer')
    assist = data.get('raddle_assist')
    if assist is not None and not isinstance(assist, dict):
        errors.append('raddle_assist должен быть объектом')
    elif isinstance(assist, dict) and 'fractions' in assist:
        fr = assist.get('fractions')
        if not isinstance(fr, list) or len(fr) < 3:
            errors.append('raddle_assist.fractions — список из 3 чисел')
    return errors


_RADDLE_DRAFT_MAX_LETTERS = 64


def default_raddle_state(n_words):
    if n_words < 2:
        solved = list(range(n_words))
    else:
        solved = [0, n_words - 1]
    return {
        'solved_indices': sorted(solved),
        'used_hints': [],
        'assist_tier': {},
        'letters': {},
        'total': 0.0,
        'drafts': {},
        'clue_marks': {},
    }


def normalize_raddle_drafts(raw, n_words, solved=None):
    """word_index → typed letters for unsaved middle/playable rows."""
    if not isinstance(raw, dict) or n_words <= 0:
        return {}
    solved = set(int(i) for i in (solved or []))
    out = {}
    for key, val in raw.items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= n_words or idx in solved:
            continue
        letters = ''.join(ch for ch in str(val or '') if ch.isalpha() or ch in '0123456789')
        letters = letters[:_RADDLE_DRAFT_MAX_LETTERS]
        if letters:
            out[str(idx)] = letters
    return out


def normalize_raddle_clue_marks(raw):
    """hint_index → True for unused-clue strikethrough marks."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, val in raw.items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        if idx < 0:
            continue
        if val:
            out[str(idx)] = True
    return out


def dump_raddle_state(state, n_words):
    """Persist checker + collaborative UI keys. Empty UI maps are omitted."""
    state = state or {}
    solved = sorted(set(int(i) for i in (state.get('solved_indices') or [])))
    used = sorted(set(int(i) for i in (state.get('used_hints') or [])))
    try:
        total = float(state.get('total', 0) or 0)
    except (TypeError, ValueError):
        total = 0.0
    assist_tier = state.get('assist_tier') or {}
    if not isinstance(assist_tier, dict):
        assist_tier = {}
    out = {
        'solved_indices': solved,
        'used_hints': used,
        'assist_tier': assist_tier,
        'total': total,
    }
    letters = normalize_raddle_letters(state.get('letters'), n_words)
    if letters:
        out['letters'] = letters
    drafts = normalize_raddle_drafts(state.get('drafts'), n_words, solved)
    marks = normalize_raddle_clue_marks(state.get('clue_marks'))
    if drafts:
        out['drafts'] = drafts
    if marks:
        out['clue_marks'] = marks
    return out


def raddle_ui_payload(state, task_id, revision=0):
    state = state or {}
    return {
        str(task_id): {
            'drafts': dict(state.get('drafts') or {}),
            'clue_marks': dict(state.get('clue_marks') or {}),
            'revision': int(revision or 0),
        }
    }


def merge_raddle_ui_payload(state, n_words, drafts_patch=None, clue_marks_patch=None):
    """Merge only presentation state, without carrying checker keys."""
    state = state or {}
    drafts = dict(normalize_raddle_drafts(state.get('drafts'), n_words))
    if isinstance(drafts_patch, dict):
        for key, val in drafts_patch.items():
            try:
                idx = str(int(key))
            except (TypeError, ValueError):
                continue
            if val is None or val == '':
                drafts.pop(idx, None)
            else:
                drafts[idx] = val

    marks = dict(normalize_raddle_clue_marks(state.get('clue_marks')))
    if isinstance(clue_marks_patch, dict):
        for key, val in clue_marks_patch.items():
            try:
                idx = str(int(key))
            except (TypeError, ValueError):
                continue
            if val:
                marks[idx] = True
            else:
                marks.pop(idx, None)
    return {
        'drafts': drafts,
        'clue_marks': marks,
    }


def merge_raddle_ui_state(state, n_words, drafts_patch=None, clue_marks_patch=None):
    """Last-write-wins per key. Empty draft / false mark deletes that key."""
    merged = dict(state or {})
    drafts = dict(merged.get('drafts') or {})
    if isinstance(drafts_patch, dict):
        for key, val in drafts_patch.items():
            try:
                idx = str(int(key))
            except (TypeError, ValueError):
                continue
            if val is None or val == '':
                drafts.pop(idx, None)
            else:
                drafts[idx] = val
    marks = dict(merged.get('clue_marks') or {})
    if isinstance(clue_marks_patch, dict):
        for key, val in clue_marks_patch.items():
            try:
                idx = str(int(key))
            except (TypeError, ValueError):
                continue
            if val:
                marks[idx] = True
            else:
                marks.pop(idx, None)
    merged['drafts'] = drafts
    merged['clue_marks'] = marks
    return dump_raddle_state(merged, n_words)


def load_raddle_state(raw_state, n_words):
    if not raw_state:
        return default_raddle_state(n_words)
    try:
        st = json.loads(raw_state)
    except (ValueError, TypeError):
        return default_raddle_state(n_words)
    solved = sorted(set(int(i) for i in (st.get('solved_indices') or [])))
    if n_words >= 2:
        base = {0, n_words - 1}
        solved = sorted(set(solved) | base)
    used = sorted(set(int(i) for i in (st.get('used_hints') or [])))
    try:
        total = float(st.get('total', 0) or 0)
    except (TypeError, ValueError):
        total = 0.0
    assist_tier = st.get('assist_tier') or {}
    if not isinstance(assist_tier, dict):
        assist_tier = {}
    return {
        'solved_indices': solved,
        'used_hints': used,
        'assist_tier': assist_tier,
        'letters': normalize_raddle_letters(st.get('letters'), n_words),
        'total': total,
        'drafts': normalize_raddle_drafts(st.get('drafts'), n_words, solved),
        'clue_marks': normalize_raddle_clue_marks(st.get('clue_marks')),
    }


def unsolved_indices(state, n_words):
    solved = set(state.get('solved_indices') or [])
    return [i for i in range(n_words) if i not in solved]


def playable_word_indices(state, n_words):
    open_idx = unsolved_indices(state, n_words)
    if not open_idx:
        return set()
    return {open_idx[0], open_idx[-1]}


def hint_index_for_word(word_index):
    """Подсказка между word_index-1 и word_index (переход сверху вниз)."""
    if word_index <= 0:
        return None
    return word_index - 1


def clue_index_for_playable_word(word_index, solved, n_words):
    """
    Подсказка, открывающая playable-слово:
      верхний край (известно предыдущее) → hints[word_index - 1] (prev → слово);
      нижний край (известно следующее) → hints[word_index] (слово → next).
    """
    if word_index is None or word_index <= 0 or word_index >= n_words - 1:
        return None
    solved = set(solved or [])
    if (word_index - 1) in solved:
        return word_index - 1
    if (word_index + 1) in solved:
        return word_index
    return None


def word_matches(user_word, accept_list):
    u = raddle_word_core(user_word)
    return any(raddle_word_core(opt) == u for opt in accept_list)


def serialize_raddle_attempt_text(word_index, word):
    """Канонический JSON посылки raddle (кириллица без \\uXXXX)."""
    return json.dumps(
        {'word_index': int(word_index), 'word': str(word or '')},
        ensure_ascii=False,
    )


def parse_raddle_attempt_payload(text):
    """(word_index, word) или None, если текст не JSON-посылка raddle."""
    try:
        payload = json.loads(text)
        return int(payload.get('word_index', -1)), str(payload.get('word', '') or '').strip()
    except (ValueError, TypeError, AttributeError):
        return None


def raddle_attempt_payloads_match(text_a, text_b):
    """Одинаковые word_index + нормализованное слово (игнор ensure_ascii / регистра ядра)."""
    a = parse_raddle_attempt_payload(text_a)
    b = parse_raddle_attempt_payload(text_b)
    if a is None or b is None:
        return text_a == text_b
    wi_a, w_a = a
    wi_b, w_b = b
    return wi_a == wi_b and raddle_word_core(w_a) == raddle_word_core(w_b)


def raddle_blocks_as_duplicate(attempt_text, other_text, *, task, state_raw, other_attempt=None):
    """
    Блокировать ли повтор как duplicate.

    Верный ответ, отправленный раньше времени (не playable → Wrong), не должен
    вечно блокировать ту же посылку, когда слово уже можно сдать.
    Старые Wrong «только крайние» / «уже решено» тоже не блокируют.
    Обычный повтор неверного слова — по-прежнему duplicate.
    """
    if not raddle_attempt_payloads_match(attempt_text, other_text):
        return False
    if other_attempt is not None:
        comment = (getattr(other_attempt, 'comment', None) or '').lower()
        if 'крайние' in comment or 'уже решено' in comment:
            return False
    parsed_payload = parse_raddle_attempt_payload(attempt_text)
    if parsed_payload is None:
        return attempt_text == other_text
    word_index, word = parsed_payload
    parsed = parse_raddle_data(task)
    if not parsed:
        return True
    if not (0 <= word_index < parsed['n_words']):
        return True
    state = load_raddle_state(state_raw, parsed['n_words'])
    if word_index in set(state.get('solved_indices') or []):
        return True
    if word_matches(word, parsed['word_accept'][word_index]):
        return False
    return True


def mask_slot_count(mask, canonical_word=None):
    """Сколько букв нужно ввести (для ширины инпута / maxlength)."""
    if canonical_word:
        return len(raddle_word_core(canonical_word))
    if mask['type'] == 'fixed':
        return mask['length']
    if mask['type'] == 'parts':
        a, b = mask['parts']
        return a + b
    return 12


def input_size_for_mask(mask, canonical_word=None):
    """Атрибут size для поля ввода (как у replacements_lines)."""
    length = mask_slot_count(mask, canonical_word)
    # size считают в «средних» буквах; плейсхолдер ◼️ шире, поэтому чуть с запасом
    if length <= 4:
        return max(4, length * 2)
    if length <= 8:
        return max(8, length * 2)
    if length <= 12:
        return max(12, length * 2)
    return max(16, length * 2)


def raddle_word_solved_list(parsed, attempts=None):
    """Какие слова лестницы считаются решёнными (по chain state из попыток)."""
    n = parsed['n_words']
    state = load_raddle_state(None, n)
    for a in reversed(attempts or []):
        raw = getattr(a, 'state', None)
        if raw:
            state = load_raddle_state(raw, n)
            break
    solved = set(state.get('solved_indices') or [])
    return [i in solved for i in range(n)]


_CLUE_PREV_PLACEHOLDER_RE = re.compile(r'\{(prev|word|from)\}', re.IGNORECASE)
_CLUE_NEXT_PLACEHOLDER_RE = re.compile(r'\{next\}', re.IGNORECASE)
_CLUE_BLANK_RE = re.compile(r'_{1,}')
_CLUE_BLANK_TOKEN = '____'
_CLUE_SLOT_RE = re.compile(r'_{4}')
_CLUE_NEXT_TOKEN = '...'
_CLUE_ELLIPSIS_RE = re.compile(r'\.{3}|…')


def clue_has_next_slot(hint_text):
    """
    Есть ли слот следующего слова (... / … / {next}).
    Любое вхождение «...» считается слотом (подставляем следующее слово во все).
    """
    text = str(hint_text or '')
    if _CLUE_NEXT_PLACEHOLDER_RE.search(text):
        return True
    return bool(_CLUE_ELLIPSIS_RE.search(text))


def clue_blank_template(hint_text):
    """
    Нормализует плейсхолдеры:
      {prev}/{word}/{from} → один слот;
      1–7 подчёркиваний → один слот, затем каждые 4 подчёркивания добавляют слот
      {next} → ...
    """
    text = str(hint_text or '')
    text = _CLUE_PREV_PLACEHOLDER_RE.sub(_CLUE_BLANK_TOKEN, text)
    text = _CLUE_NEXT_PLACEHOLDER_RE.sub(_CLUE_NEXT_TOKEN, text)
    def _repeat_blank(match):
        count = len(match.group(0))
        # 1–7 underscores are one slot; from 8 onwards each next block of
        # four underscores adds one more slot (8–11 = 2, 12–15 = 3, ...).
        slots = 1 if count <= 7 else 1 + (count - 8) // 4 + 1
        return _CLUE_BLANK_TOKEN * slots

    text = _CLUE_BLANK_RE.sub(_repeat_blank, text)
    return text


_CLUE_KIND_CLASS = {
    'ref': 'new-raddle-clue-ref',
    'next': 'new-raddle-clue-next',
    'before': 'new-raddle-clue-before',
    'focus': 'new-raddle-clue-focus',
    'after': 'new-raddle-clue-after',
}


def _clue_ref_html(word, *, kind='ref'):
    """
    kind=ref — жёлтый; kind=next — зелёный (legacy / used).
    Финал лесенки: before=жёлтый (А), focus=зелёный (Б), after=синий (В).
    """
    from django.utils.html import escape
    cls = _CLUE_KIND_CLASS.get(kind, 'new-raddle-clue-ref')
    return '<strong class="{}">{}</strong>'.format(cls, escape(word))


def _render_transition_clue_html(
    template, *, prev_replacement='', next_replacement='',
):
    """Render clue text and keep each inserted word with its attached affixes."""
    from django.utils.html import escape

    rendered = []
    for part in re.split(r'(\s+)', template):
        escaped_part = str(escape(part))
        has_replacement = False
        if prev_replacement and _CLUE_SLOT_RE.search(part):
            escaped_part = _CLUE_SLOT_RE.sub(prev_replacement, escaped_part)
            has_replacement = True
        if next_replacement and _CLUE_ELLIPSIS_RE.search(part):
            escaped_part = _CLUE_ELLIPSIS_RE.sub(next_replacement, escaped_part)
            has_replacement = True
        if has_replacement:
            escaped_part = (
                '<span class="new-raddle-clue__nowrap">{}</span>'.format(
                    escaped_part,
                )
            )
        rendered.append(escaped_part)
    return ''.join(rendered)


def render_transition_clue(
    hint_text,
    prev_word='',
    next_word='',
    *,
    prev_known=False,
    next_known=False,
    html=False,
    next_as_solved=False,
    prev_kind='ref',
    next_kind=None,
    highlight_prev_placeholder=False,
    highlight_next_placeholder=False,
    placeholder_kind=None,
    next_placeholder_arrow=False,
):
    """
    Подсказка перехода prev → next.
    ____ = предыдущее; ... / … / {next} = следующее.
    Если слота следующего нет, а next известен — дописываем « → NEXT».
    next_as_solved: подсветить следующее слово зелёным (для блока «Использованные»).
    """
    from django.utils.safestring import mark_safe

    template = clue_blank_template(hint_text)
    has_next_slot = clue_has_next_slot(hint_text)

    if html:
        prev_replacement = ''
        next_replacement = ''
        if prev_known and prev_word:
            pk = prev_kind if prev_kind != 'ref' else 'ref'
            prev_replacement = _clue_ref_html(prev_word, kind=pk)
        elif highlight_prev_placeholder:
            prev_replacement = _clue_ref_html(
                _CLUE_BLANK_TOKEN, kind=placeholder_kind or 'ref',
            )
        if next_known and next_word:
            if next_kind is None:
                next_kind = 'next' if next_as_solved else 'ref'
            if has_next_slot:
                next_replacement = _clue_ref_html(next_word, kind=next_kind)
            else:
                template = template.rstrip()
                if template.endswith('.'):
                    template = template[:-1].rstrip()
        elif highlight_next_placeholder and has_next_slot:
            next_replacement = _clue_ref_html(
                _CLUE_NEXT_TOKEN, kind=placeholder_kind or 'next',
            )
        # Слота следующего нет: показываем его пустым после «→», как известное.
        arrow_placeholder = (
            next_placeholder_arrow and highlight_next_placeholder
            and not has_next_slot and not (next_known and next_word)
        )
        if arrow_placeholder:
            template = template.rstrip()
            if template.endswith('.'):
                template = template[:-1].rstrip()
        out = _render_transition_clue_html(
            template,
            prev_replacement=prev_replacement,
            next_replacement=next_replacement,
        )
        if next_known and next_word and not has_next_slot:
            out = '{} → {}'.format(
                out, _clue_ref_html(next_word, kind=next_kind),
            )
        elif arrow_placeholder:
            out = '{} → {}'.format(
                out,
                _clue_ref_html(_CLUE_NEXT_TOKEN, kind=placeholder_kind or 'next'),
            )
        return mark_safe(out)

    out = template

    if prev_known and prev_word:
        repl = str(prev_word)
        out = _CLUE_SLOT_RE.sub(repl, out)

    if next_known and next_word:
        repl = str(next_word)
        if has_next_slot:
            out = _CLUE_ELLIPSIS_RE.sub(repl, out)
        else:
            out = out.rstrip()
            if out.endswith('.'):
                out = out[:-1].rstrip()
            out = '{} → {}'.format(out, next_word)

    return out


def substitute_clue_word(hint_text, word, *, html=False):
    """Обратная совместимость: подставляет word только в ____ (prev)."""
    return render_transition_clue(
        hint_text, prev_word=word or '', prev_known=bool(word), html=html,
    )


def render_raddle_clue(hint_text, prev_word, prev_solved=True):
    """Подстановка предыдущего слова в ____ / {prev}."""
    return render_transition_clue(
        hint_text,
        prev_word=prev_word or '',
        prev_known=bool(prev_solved and prev_word),
    )


def clue_display_for_hint(
    hint_text, hint_index, words, solved, *, focus_ref_word=None, focus_ref_role=None,
    html=False,
):
    """
    Неиспользованная подсказка: не подставляем реально отгаданные слова перехода
    (это спойлер). При фокусе на playable подставляем известного соседа во все подсказки:
      role=prev → в ____ (жёлтый);
      role=next → в ... / «→» (зелёный).
    """
    if focus_ref_word and focus_ref_role == 'next':
        return render_transition_clue(
            hint_text,
            next_word=focus_ref_word,
            next_known=True,
            html=html,
            next_as_solved=True,
            highlight_prev_placeholder=html,
        )
    if focus_ref_word:
        return render_transition_clue(
            hint_text,
            prev_word=focus_ref_word,
            prev_known=True,
            html=html,
            highlight_next_placeholder=html,
        )
    return render_transition_clue(hint_text, html=html)


def used_clue_display(hint_text, hint_index, words, *, html=False):
    """
    Использованная подсказка: оба слова известны.
    Слово после «→» (и в слоте следующего) — зелёным.
    """
    if hint_index < 0 or hint_index + 1 >= len(words):
        return render_transition_clue(hint_text, html=html)
    return render_transition_clue(
        hint_text,
        prev_word=words[hint_index],
        next_word=words[hint_index + 1],
        prev_known=True,
        next_known=True,
        html=html,
        next_as_solved=True,
    )



def reference_word_for_playable(word_index, solved, n_words):
    """Соседнее уже решённое слово для playable index. Возвращает index или None."""
    if word_index > 0 and (word_index - 1) in solved:
        return word_index - 1
    if word_index + 1 < n_words and (word_index + 1) in solved:
        return word_index + 1
    return None


def reference_role_for_playable(word_index, solved, n_words):
    """
    Роль известного соседа в паре перехода к playable-слову:
      'prev' — сосед сверху (переход prev → слово);
      'next' — сосед снизу (переход слово → next).
    """
    if word_index > 0 and (word_index - 1) in solved:
        return 'prev'
    if word_index + 1 < n_words and (word_index + 1) in solved:
        return 'next'
    return None


def both_neighbors_solved(word_index, solved, n_words):
    """У playable-слова известны и верхний, и нижний сосед (осталось одно слово)."""
    if word_index is None or word_index <= 0 or word_index >= n_words - 1:
        return False
    solved = set(solved or [])
    return (word_index - 1) in solved and (word_index + 1) in solved


def last_word_role_for_index(word_index, focus_index, *, dual_clues):
    """
    Роль строки в финале (А — жёлтый, Б — зелёный, В — синий).
    """
    if not dual_clues or focus_index is None:
        return ''
    if word_index == focus_index - 1:
        return 'before'
    if word_index == focus_index:
        return 'focus'
    if word_index == focus_index + 1:
        return 'after'
    return ''


def render_last_word_transition_clue(
    hint_text, before_word, after_word, *, pair,
):
    """
    Подсказка финала: подставляем только известные А и В; Б не показываем.
    pair='ab' → А (жёлтый) в ____, пустой слот Б подсвечен зелёным
               (нет слота «...» — дописываем зелёное «→ ...»);
    pair='bc' → пустой слот Б подсвечен зелёным, В (синий) в ... / «→».
    """
    if pair == 'ab':
        return render_transition_clue(
            hint_text,
            prev_word=before_word,
            prev_known=True,
            html=True,
            prev_kind='before',
            highlight_next_placeholder=True,
            placeholder_kind='focus',
            next_placeholder_arrow=True,
        )
    return render_transition_clue(
        hint_text,
        next_word=after_word,
        next_known=True,
        html=True,
        next_kind='after',
        highlight_prev_placeholder=True,
        placeholder_kind='focus',
    )


def last_word_clue_options_seed(parsed, focus_index):
    """Стабильный seed порядка вариантов из контента лесенки (не от task_id)."""
    words = parsed.get('words') or []
    hints = parsed.get('hints') or []
    material = '\0'.join(
        [str(focus_index)]
        + [str(w) for w in words]
        + [str(h) for h in hints]
    )
    return int(hashlib.md5(material.encode('utf-8')).hexdigest()[:8], 16)


def build_last_word_clue_options(
    parsed, focus_index, *, revealed_clue_indices, clue_marks=None,
):
    """
    Два варианта расстановки двух оставшихся подсказок.

    Оба варианта показывают одни и те же тексты подсказок в одном порядке,
    но с разной привязкой переходов (иначе получается одно и то же содержимое):

      - ab-bc (верный): подсказка А→Б как ab, подсказка Б→В как bc
      - bc-ab: та же первая подсказка как bc, вторая как ab

    Порядок блоков перемешивается детерминированно от контента задания,
    чтобы верный не был всегда первым.
    """
    words = parsed['words']
    hints = parsed['hints']
    before_word = words[focus_index - 1]
    after_word = words[focus_index + 1]
    hint_ab_idx = focus_index - 1
    hint_bc_idx = focus_index
    hint_ab = hints[hint_ab_idx]
    hint_bc = hints[hint_bc_idx]

    marks = normalize_raddle_clue_marks(clue_marks)

    def _item(hint_index, hint_text, pair, *, is_correct_option):
        # Revealed-класс только у верного блока: иначе одно и то же
        # предложение подсвечивается в обоих вариантах.
        return {
            'index': hint_index,
            'text': hint_text,
            'pair': pair,
            'is_revealed': (
                is_correct_option and hint_index in revealed_clue_indices
            ),
            'is_struck': str(hint_index) in marks,
            'display_html': render_last_word_transition_clue(
                hint_text, before_word, after_word, pair=pair,
            ),
        }

    options = [
        {
            'id': 'ab-bc',
            'is_correct': True,
            'hints': [
                _item(hint_ab_idx, hint_ab, 'ab', is_correct_option=True),
                _item(hint_bc_idx, hint_bc, 'bc', is_correct_option=True),
            ],
        },
        {
            'id': 'bc-ab',
            'is_correct': False,
            'hints': [
                _item(hint_ab_idx, hint_ab, 'bc', is_correct_option=False),
                _item(hint_bc_idx, hint_bc, 'ab', is_correct_option=False),
            ],
        },
    ]
    rng = random.Random(last_word_clue_options_seed(parsed, focus_index))
    rng.shuffle(options)
    return options


def raddle_result_squares(parsed, state, *, hint_attempts=None, allow_partial=False):
    """
    Wordle-style строка: по квадрату на среднее слово.
    без подсказок → 🟩, с подсказкой → 🟨, 0 баллов → 🟥; неотгаданные при allow_partial → ⬜.
    Без allow_partial возвращает строку только для полностью решённой лесенки.
    """
    n = parsed['n_words']
    middle_total = max(0, n - 2)
    if middle_total == 0:
        return ''
    solved = set(state.get('solved_indices') or [])
    middle_solved = any(i in solved for i in range(1, n - 1))
    if len(solved) < n:
        if not allow_partial or not middle_solved:
            return ''
    assist_tiers = resolve_assist_tiers(state, hint_attempts)
    letters = resolve_assist_letters(state, hint_attempts)
    squares = []
    for i in range(1, n - 1):
        if i not in solved:
            squares.append('⬜')
            continue
        level = assist_level(assist_tiers.get(i, 0), letters.get(i, 0), parsed.get('assist'))
        squares.append('🟩🟨🟥'[level])
    return ''.join(squares)


def _elapsed_label_for_ui(attempts):
    from games.daily.timing import elapsed_label_for_complete_attempts
    from games.results.share import share_elapsed_label
    return share_elapsed_label(elapsed_label_for_complete_attempts(attempts))


def raddle_hub_result_for_actor(
    task,
    *,
    team=None,
    user=None,
    anon_key=None,
    mode='general',
    game=None,
    include_other_games=False,
    allow_partial=False,
    attempts_info=None,
    timing_row=...,
):
    """Квадраты и время для списка лесенок. Время — только когда лесенка собрана целиком."""
    from games.models import Attempt

    parsed = parse_raddle_data(task)
    if not parsed:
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
    if not allow_partial and not ai.is_solved():
        return '', None
    if not ai.attempts:
        return '', None
    state = load_raddle_state(None, parsed['n_words'])
    for a in reversed(ai.attempts):
        if a.state:
            state = load_raddle_state(a.state, parsed['n_words'])
            break
    squares = raddle_result_squares(
        parsed, state, hint_attempts=ai.hint_attempts, allow_partial=allow_partial,
    )
    if not squares:
        return '', None
    elapsed = None
    if '⬜' not in squares:
        from games.daily.timing import elapsed_label_for_complete_attempts
        elapsed = elapsed_label_for_complete_attempts(
            ai.attempts,
            game=game,
            task=task,
            user=user,
            anon_key=anon_key,
            **({} if timing_row is ... else {'timing_row': timing_row}),
        )
    return squares, elapsed


def raddle_result_squares_for_actor(
    task,
    *,
    team=None,
    user=None,
    anon_key=None,
    mode='general',
    game=None,
    include_other_games=False,
    allow_partial=False,
):
    """Строка квадратов для raddle-задания текущего актора (полное или частичное)."""
    squares, _elapsed = raddle_hub_result_for_actor(
        task,
        team=team,
        user=user,
        anon_key=anon_key,
        mode=mode,
        game=game,
        include_other_games=include_other_games,
        allow_partial=allow_partial,
    )
    return squares


def build_raddle_ui_context(parsed, state, attempts=None, max_attempts=None, mode=None, hint_attempts=None):
    """Контекст для шаблона: строки лестницы, подсказки, попытки по словам."""
    n = parsed['n_words']
    assist_cfg = parsed.get('assist') or _parse_raddle_assist_block(None)
    assist_enabled = assist_cfg.get('enabled', True)
    mixed_script = bool(parsed.get('mixed_script'))
    latin_word_count = count_latin_raddle_words(parsed.get('words') or [])
    mixed_script_notice_text = (
        mixed_script_notice(latin_word_count) if mixed_script else ''
    )
    solved = set(state.get('solved_indices') or [])
    drafts = normalize_raddle_drafts(state.get('drafts'), n, solved)
    clue_marks = normalize_raddle_clue_marks(state.get('clue_marks'))
    playable = playable_word_indices(state, n)
    used_hints = set(state.get('used_hints') or [])
    assist_tiers = resolve_assist_tiers(state, hint_attempts)
    assist_letters = resolve_assist_letters(state, hint_attempts)
    revealed_clue_indices = set()
    for wi, tier in assist_tiers.items():
        if tier >= 1:
            hi = clue_index_for_playable_word(wi, solved, n)
            if hi is not None:
                revealed_clue_indices.add(hi)
    tournament = mode == 'tournament'
    word_attempts = [0] * n
    for a in attempts or []:
        try:
            p = json.loads(a.text)
            idx = int(p.get('word_index', -1))
            if 0 <= idx < n:
                word_attempts[idx] += 1
        except (ValueError, TypeError):
            pass

    playable_sorted = sorted(i for i in range(n) if (i in playable) and (i not in solved))
    # В турнире лимит попыток относится к каждому открытому слову отдельно.
    # Для верхней панели карточки отдаём счётчики двух текущих краёв лестницы,
    # чтобы общий AttemptsInfo не выглядел как общий лимит на всю лесенку.
    top_attempts = word_attempts[playable_sorted[0]] if playable_sorted else 0
    bottom_attempts = word_attempts[playable_sorted[-1]] if playable_sorted else 0
    # По умолчанию фокус на верхнем playable (как на raddle.quest).
    default_focus = playable_sorted[0] if playable_sorted else None
    default_ref_idx = (
        reference_word_for_playable(default_focus, solved, n)
        if default_focus is not None else None
    )
    default_ref_word = (
        parsed['words'][default_ref_idx]
        if default_ref_idx is not None else ''
    )
    default_ref_role = (
        reference_role_for_playable(default_focus, solved, n)
        if default_focus is not None else None
    )
    # Одно оставшееся слово: оба соседа известны → каждую unused-подсказку
    # показываем в вариантах «до» (prev) и «после» (next).
    last_word_dual_clues = (
        default_focus is not None
        and len(playable_sorted) == 1
        and both_neighbors_solved(default_focus, solved, n)
    )

    rows = []
    for i in range(n):
        mask = parsed['masks'][i]
        is_solved = i in solved
        is_open = (not is_solved) and (i in playable)
        attempts_exhausted = (
            tournament
            and max_attempts is not None
            and word_attempts[i] >= max_attempts
        )
        is_playable = is_open and not attempts_exhausted
        # Средние (некрайние) нерешённые: можно печатать черновик, но не сдавать.
        is_draftable = (not is_solved) and (i not in playable)
        tier = assist_tiers.get(i, 0)
        letters_open = assist_letters.get(i, 0)
        clue_hi = (
            clue_index_for_playable_word(i, solved, n) if is_playable else None
        )
        canon = parsed['words'][i]
        emoji = str(parsed.get('emojis', [''] * n)[i] or '').strip()
        # Подпись и квадраты — по структуре ответа (пробел ≠ дефис), не по строке lengths.
        mask_html = length_mask_display(mask, canon).strip()
        mask_tokens = list(mask_html)
        length_label = length_label_from_word(canon) if canon else mask['label']
        word_options = parsed.get('word_accept', [])[i] if parsed.get('word_accept') else [canon]
        word_class = raddle_word_class_for_options(word_options)
        is_latin = word_class['has_latin'] and not word_class['has_cyrillic']
        show_latin_flag = word_class['has_latin'] and not mixed_script
        # В mixed_script все поля принимают оба алфавита; иначе — по языку ответа.
        if mixed_script:
            input_script = 'mixed_digits' if word_class['has_digits'] else 'mixed'
        else:
            input_script = word_class['category']
        ref_idx = reference_word_for_playable(i, solved, n) if is_playable else None
        ref_role = reference_role_for_playable(i, solved, n) if is_playable else None
        dual_neighbors = is_playable and both_neighbors_solved(i, solved, n)
        last_word_role = last_word_role_for_index(
            i, default_focus, dual_clues=last_word_dual_clues,
        )
        # Цвета пары: prev=жёлтый, next=зелёный (обычный режим)
        focus_pair_role = None
        ref_pair_role = None
        if not last_word_role:
            if is_playable and ref_role == 'prev':
                focus_pair_role = 'next'  # вводим следующее
                ref_pair_role = 'prev'
            elif is_playable and ref_role == 'next':
                focus_pair_role = 'prev'  # вводим предыдущее
                ref_pair_role = 'next'
        inp_fmt = raddle_input_format(canon, mask)
        rows.append({
            'index': i,
            'word': canon if is_solved else '',
            'mask_html': mask_html,
            'mask_tokens': mask_tokens,
            'mask_placeholder': mask_html,
            'length_label': length_label,
            'emoji': emoji,
            'is_latin': is_latin,
            'show_latin_flag': show_latin_flag,
            'word_category': word_class['category'],
            'word_category_label': word_class['category_label'],
            'has_digits': word_class['has_digits'],
            'show_cyrillic_flag': (
                word_class['has_cyrillic']
                and (word_class['has_digits'] or word_class['has_latin'])
                and not mixed_script
            ),
            'show_digits_flag': word_class['has_digits'],
            'input_script': input_script,
            'mask_slots': mask_slot_count(mask, canon),
            'max_length': mask_slot_count(mask, canon),
            'input_format': inp_fmt,
            'input_format_len': len(inp_fmt),
            'input_size': input_size_for_mask(mask, canon),
            'is_solved': is_solved,
            'is_playable': is_playable,
            'is_draftable': is_draftable,
            'attempts_exhausted': is_open and attempts_exhausted,
            'is_given': i == 0 or i == n - 1,
            'compact_hidden': False,
            'is_default_focus': default_focus is not None and i == default_focus,
            'is_default_ref': default_ref_idx is not None and i == default_ref_idx,
            'ref_word_index': ref_idx,
            'ref_word': parsed['words'][ref_idx] if ref_idx is not None else '',
            'ref_role': ref_role,
            'focus_pair_role': focus_pair_role,
            'ref_pair_role': ref_pair_role,
            'dual_neighbors': dual_neighbors,
            'last_word_role': last_word_role,
            'prev_neighbor_word': (
                parsed['words'][i - 1] if dual_neighbors else ''
            ),
            'next_neighbor_word': (
                parsed['words'][i + 1] if dual_neighbors else ''
            ),
            'draft_letters': '' if is_solved else (drafts.get(str(i), '')),
            'attempts': word_attempts[i],
            'assist_tier': tier,
            'assist_level': assist_level(tier, letters_open, assist_cfg),
            'assist_credit': word_credit(tier, letters_open, assist_cfg),
            'assist_next_penalty': (
                word_credit(tier, letters_open, assist_cfg)
                - word_credit(tier + 1, letters_open, assist_cfg)
            ),
            'opened_letters': '' if is_solved else word_letters(canon)[:letters_open],
            'can_letter_assist': (
                assist_enabled and is_playable and letters_open < sellable_letters(canon)
            ),
            'next_letter': letters_open + 1,
            'letter_next_penalty': (
                word_credit(tier, letters_open, assist_cfg)
                - word_credit(tier, letters_open + 1, assist_cfg)
            ),
            'revealed_answer': canon if tier >= 2 and not is_solved else '',
            'clue_hint_index': clue_hi,
            # 💡 всегда видна на playable: первый раз берёт подсказку, далее только подсвечивает
            'show_clue_btn': assist_enabled and is_playable and clue_hi is not None,
            'can_clue_assist': (
                assist_enabled and is_playable and tier < 1 and clue_hi is not None
            ),
            'clue_already_taken': assist_enabled and is_playable and tier >= 1,
            'can_answer_assist': assist_enabled and is_playable and tier == 1,
        })

    unused = []
    used = []
    last_word_clue_options = []
    for hi, hint in enumerate(parsed['hints']):
        blank_tpl = clue_blank_template(hint)
        prev_w = parsed['words'][hi] if hi < n else ''
        next_w = parsed['words'][hi + 1] if hi + 1 < n else ''
        base = {
            'index': hi,
            'text': hint,
            'blank_template': blank_tpl,
            'prev_word': prev_w,
            'next_word': next_w,
            'prev_solved': hi in solved,
            'next_solved': (hi + 1) in solved,
            'has_next_slot': clue_has_next_slot(hint),
            'is_revealed': hi in revealed_clue_indices,
            'is_struck': str(hi) in clue_marks,
            'clue_variant': '',
        }
        if hi in used_hints:
            item = {
                **base,
                'display': used_clue_display(hint, hi, parsed['words']),
                'display_html': used_clue_display(
                    hint, hi, parsed['words'], html=True,
                ),
            }
            used.append(item)
        elif not last_word_dual_clues:
            item = {
                **base,
                'display': clue_display_for_hint(
                    hint, hi, parsed['words'], solved,
                    focus_ref_word=default_ref_word or None,
                    focus_ref_role=default_ref_role,
                ),
                'display_html': clue_display_for_hint(
                    hint, hi, parsed['words'], solved,
                    focus_ref_word=default_ref_word or None,
                    focus_ref_role=default_ref_role,
                    html=True,
                ),
            }
            unused.append(item)
    if last_word_dual_clues:
        last_word_clue_options = build_last_word_clue_options(
            parsed, default_focus, revealed_clue_indices=revealed_clue_indices,
            clue_marks=clue_marks,
        )
    else:
        # Порядок должен зависеть от авторского текста подсказки, а не от
        # уже подставленных в него слов. Иначе «____ ...» после подстановки
        # может уехать в середину списка вслед за первой буквой ответа.
        unused.sort(key=lambda x: x['text'].lower())

    middle_total = max(0, n - 2)
    is_complete = middle_total == 0 or len(solved) >= n
    result_squares = raddle_result_squares(parsed, state, hint_attempts=hint_attempts) if is_complete else ''
    return {
        'rows': rows,
        'unused_hints': unused,
        'used_hints': used,
        'title_from': parsed['words'][0] if n else '',
        'title_to': parsed['words'][-1] if n else '',
        'n_words': n,
        'middle_total': middle_total,
        'solved_count': len(solved),
        'collapsed_solved_count': 0,
        'default_focus_index': default_focus,
        'default_ref_index': default_ref_idx,
        'default_ref_word': default_ref_word,
        'default_ref_role': default_ref_role,
        'last_word_dual_clues': last_word_dual_clues,
        'last_word_clue_options': last_word_clue_options,
        'is_complete': is_complete,
        'result_squares': result_squares,
        'elapsed_label': (
            _elapsed_label_for_ui(attempts) if is_complete else ''
        ),
        'assist_enabled': assist_enabled,
        'assist_fractions': assist_cfg.get('fractions', DEFAULT_RADDLE_ASSIST_FRACTIONS),
        'is_tournament': tournament,
        'mixed_script': mixed_script,
        'latin_word_count': latin_word_count,
        'mixed_script_notice': mixed_script_notice_text,
        'top_attempts': top_attempts,
        'bottom_attempts': bottom_attempts,
    }
