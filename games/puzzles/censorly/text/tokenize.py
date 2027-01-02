"""Tokenize Wikipedia plaintext into censorly tokens."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from itertools import groupby
from typing import Any

from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION
from games.puzzles.censorly.lexical.context import (
    CENTURY_ABBR,
    CITY_ABBR,
    CM_UNIT,
    DR_ANCIENT,
    E_ERA,
    ETA_LETTER,
    GRAM_UNIT,
    LANGUAGE_LABELS,
    LETTER_UNITS,
    LI_NAME,
    MERA_DEGREE,
    N_ERA,
    NEM_GERMAN,
    NEM_NONPRONOUN,
    NEM_PRONOUN,
    OBRAZ_MANNER,
    PAGE_ABBR,
    PO_SOFTWARE,
    SEE_REF,
    STREET_ABBR,
    TELE_PREFIX,
    TIME_UNITS,
    TOM_VOLUME,
    YEAR_ABBR,
    acronym_context,
    cote_divoire_context,
    d_divoire_context,
    initial_context,
)
from games.puzzles.censorly.text.normalize import (
    WORD_CHARS,
    lemma_of,
    normalize_surface,
    split_stem_ending,
    strip_combining_marks,
)
from games.puzzles.censorly.text.stopwords import is_stop_word

# Private-use markers wrap wiki section titles after fetch (see wiki._headings_to_marked).
# Level is carried as "{level}\x1f{name}" so "==" / "===" stay distinct. No separator
# means an older marker: treat it as a section (level 2).
HEADING_START = '\ufdd0'
HEADING_END = '\ufdd1'
HEADING_LEVEL_SEP = '\x1f'
# A display formula: its own line, tokenized like any text, so its letters,
# names (sin, π) and numbers are guessed and its operators stay visible.
FORMULA_START = '\ufdd2'
FORMULA_END = '\ufdd3'
# A block quotation from the article (see wiki._WikiExtractHTMLParser). Its
# tokens carry in_quote; an unclosed quote runs to the end of the text.
QUOTE_START = '\ufdd4'
QUOTE_END = '\ufdd5'
# Article blocks: a table with its caption, rows and cells, a collapsed block
# (its title runs up to DETAILS_SUMMARY_END) and a code listing. Each marker
# becomes a `block` token whose surface is the marker itself, so the text can
# be rebuilt from tokens. A marker may carry attributes up to BLOCK_ATTR_SEP:
# "colspan,rowspan" on a cell, "open" on a block shown expanded.
TABLE_START = '\ufdd6'
TABLE_END = '\ufdd7'
TABLE_CAPTION = '\ufdd8'
TABLE_ROW = '\ufdd9'
TABLE_CELL = '\ufdda'
TABLE_HEADER_CELL = '\ufddb'
DETAILS_START = '\ufddc'
DETAILS_SUMMARY_END = '\ufddd'
DETAILS_END = '\ufdde'
CODE_START = '\ufddf'
CODE_END = '\ufde0'
BLOCK_ATTR_SEP = '\ufde1'
# A formula on a line of its own (a <center>, a «:» line or a paragraph with
# nothing else, or display="block"), drawn centered. It holds the formula
# with its FORMULA markers and the punctuation after it.
DISPLAY_START = '\ufde2'
DISPLAY_END = '\ufde3'
BLOCK_MARKERS = {
    TABLE_START: 'table_start',
    TABLE_END: 'table_end',
    TABLE_CAPTION: 'caption',
    TABLE_ROW: 'row',
    TABLE_CELL: 'cell',
    TABLE_HEADER_CELL: 'header_cell',
    DETAILS_START: 'details_start',
    DETAILS_SUMMARY_END: 'summary_end',
    DETAILS_END: 'details_end',
    CODE_START: 'code_start',
    CODE_END: 'code_end',
    DISPLAY_START: 'display_start',
    DISPLAY_END: 'display_end',
}

_MATH_SERVICE_SYMBOLS = '°∫∬∭∮≤≥≠≈≡∈∉∑∏∂∇×·±∓→←↔⇌⟶⟵⟷⇒⇐⇔⟹⟸⟺↦⟨⟩₍₎∪∩∧∨√∞△⊥∥⊗∼⊆∣∠′˙¨¯ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ'
_MATH_SERVICE_SYMBOL_SET = frozenset(_MATH_SERVICE_SYMBOLS)
_MATH_SERVICE_CLASS = re.escape(_MATH_SERVICE_SYMBOLS)
# Mathematical and currency symbols are structural text, not hidden pictures.
# A few common marks live in Unicode's broad "Other Symbol" category alongside
# emoji and pictograms, so list only the marks that are safe to show.
_OPEN_SYMBOL_CATEGORIES = frozenset({'Sm', 'Sc'})
_OPEN_OTHER_SYMBOLS = frozenset({'^', '№', '©', '®', '℗', '™', '℠'})

# Greek, CJK, Cyrillic and Latin are words. Hyphen, ² and ₂ are not in the span.
_TOKEN_RE = re.compile(
    rf'[{WORD_CHARS}]+⃗|[{_MATH_SERVICE_CLASS}]|(?:(?![{_MATH_SERVICE_CLASS}])[{WORD_CHARS}])+|[^{WORD_CHARS}{_MATH_SERVICE_CLASS}\s]+|\s+',
)

_WORD_CORE_RE = re.compile(
    rf'^[{WORD_CHARS}]+⃗?$',
)

# Case-sensitive spellings that are closed words although their lowercase
# form is a stop word. «ПО» is the software acronym («По» opening a sentence
# stays the preposition). «Ли» is the Korean/Chinese name: the particle «ли»
# is enclitic and never opens a clause, so it is never capitalized.
_CLOSED_STOP_HOMOGRAPHS = {
    'ПО': PO_SOFTWARE,
    'Ли': LI_NAME,
}

_HEADING_SPLIT_RE = re.compile(
    re.escape(HEADING_START) + r'(.*?)' + re.escape(HEADING_END),
    re.DOTALL,
)
_QUOTE_SPLIT_RE = re.compile(
    re.escape(QUOTE_START) + r'(.*?)(?:' + re.escape(QUOTE_END) + r'|$)',
    re.DOTALL,
)
_BLOCK_MARKER_RE = re.compile(
    '([' + ''.join(BLOCK_MARKERS) + '])(?:([0-9a-z,]*)' + BLOCK_ATTR_SEP + ')?',
)
# A formula cut off by trimming runs to the end of its text.
_FORMULA_SPLIT_RE = re.compile(
    re.escape(FORMULA_START) + r'(.*?)(?:' + re.escape(FORMULA_END) + r'|$)',
    re.DOTALL,
)


# Ruwiki tacks this onto Persian and Arabic so the last letter does not
# join the following parenthesis. It is a presentation form, outside the
# word ranges, so the game font would otherwise draw it as punctuation.
_ARABIC_SCRIPT_TAIL = '\ufeeF'


def fold_displayed_compat(text: str) -> str:
    """Drop the alef-maksura tail and unfold other Arabic presentation forms.

    The tail is not a letter of the name. Isolated forms in the alphabet
    article are: NFKC returns the ordinary Arabic letters, which then hide
    like any other word. Markup characters in U+FDD0–U+FDEF are not in range.
    """
    if not text:
        return ''
    out: list[str] = []
    for ch in text:
        if ch == _ARABIC_SCRIPT_TAIL:
            continue
        code = ord(ch)
        if (
            0xFB50 <= code <= 0xFDCF
            or 0xFDF0 <= code <= 0xFDFF
            or 0xFE70 <= code <= 0xFEFE
        ):
            folded = unicodedata.normalize('NFKC', ch)
            if folded:
                out.append(folded)
            continue
        out.append(ch)
    return ''.join(out)


def _strip_invisible(text: str) -> str:
    """Drop format characters that split a word (soft hyphen, ZWSP, BOM).

    A marker left without its pair (a stray end, or a start cut off by
    trimming) is dropped too rather than shown as a glyph. So is the
    Arabic presentation-form tail U+FEEF; other presentation forms are
    unfolded to ordinary letters first.
    """
    return ''.join(
        ch for ch in fold_displayed_compat(text or '')
        if unicodedata.category(ch) != 'Cf' and not '\ufdd0' <= ch <= '\ufdef'
    )


def letter_length(surface: str) -> int:
    """Mask width: word-span characters, without combining marks."""
    n = 0
    for ch in unicodedata.normalize('NFC', surface or ''):
        if unicodedata.category(ch) == 'Mn':
            continue
        if _WORD_CORE_RE.fullmatch(ch):
            n += 1
    return n


def _kind_for_word(surface: str) -> str:
    plain = strip_combining_marks(surface)
    if is_stop_word(plain):
        return 'stop'
    return 'content'


def _split_heading_marker(raw: str) -> tuple[int, str]:
    """Return (level 2–6, title). Missing separator keeps the whole string at level 2."""
    text = strip_combining_marks((raw or '').strip())
    level = 2
    if HEADING_LEVEL_SEP in text:
        level_s, name = text.split(HEADING_LEVEL_SEP, 1)
        if level_s.isdecimal():
            level = int(level_s)
        text = strip_combining_marks(name.strip())
    return min(max(level, 2), 6), text


def _heading_break(tid: int) -> dict[str, Any]:
    return {
        'id': tid,
        'surface': '',
        'kind': 'heading_break',
        'lemma': '',
        'length': 0,
        'in_title': False,
        'in_heading': False,
    }


def _block_token(marker: str, attrs: str, tid: int) -> dict[str, Any]:
    tok: dict[str, Any] = {
        'id': tid,
        'surface': marker + (attrs + BLOCK_ATTR_SEP if attrs else ''),
        'kind': 'block',
        'block': BLOCK_MARKERS[marker],
        'lemma': '',
        'length': 0,
        'in_title': False,
        'in_heading': False,
    }
    if attrs == 'open':
        tok['open'] = True
    elif attrs:
        colspan, _, rowspan = attrs.partition(',')
        for key, value in (('colspan', colspan), ('rowspan', rowspan)):
            if value.isdecimal() and 1 < int(value) <= 100:
                tok[key] = int(value)
    return tok


def _tokenize_chunk(
    text: str,
    *,
    in_title: bool,
    start_id: int,
    in_heading: bool = False,
) -> list[dict[str, Any]]:
    """Words, spaces and punctuation; a formula's own spacing is normalized."""
    tokens: list[dict[str, Any]] = []
    tid = start_id
    pos = 0
    for match in _FORMULA_SPLIT_RE.finditer(text or ''):
        if match.start() > pos:
            chunk = _tokenize_plain(
                text[pos:match.start()],
                in_title=in_title,
                start_id=tid,
                in_heading=in_heading,
            )
            tokens.extend(chunk)
            tid += len(chunk)
        surface = re.sub(r'\s+', ' ', match.group(1) or '').strip()
        if surface:
            chunk = _tokenize_plain(
                surface, in_title=in_title, start_id=tid, in_heading=in_heading,
            )
            tokens.extend(chunk)
            tid += len(chunk)
        pos = match.end()
    if pos < len(text or ''):
        tokens.extend(_tokenize_plain(
            (text or '')[pos:],
            in_title=in_title,
            start_id=tid,
            in_heading=in_heading,
        ))
    elif pos == 0:
        tokens.extend(_tokenize_plain(
            text or '',
            in_title=in_title,
            start_id=tid,
            in_heading=in_heading,
        ))
    return tokens


# A letter written as an index (ₖ, ⁿ, ᵢ) or in a letterlike form (ℙ, ℏ, 𝕒)
# is a word of its own, hidden and guessed by the plain letter it stands for.
# NFKC gives that letter for all of them except ℏ (ħ) and ℘, which has no
# letter form; ℹ is the information sign, not a letter.
_SCRIPT_LETTER_OVERRIDES = {'ℏ': 'h', '℘': 'p'}
_NOT_SCRIPT_LETTERS = frozenset('ℹ')


def _script_letter(char: str) -> tuple[str, str] | None:
    """('sub' | 'sup' | 'letter', plain letter) for such a character."""
    if char in _SCRIPT_LETTER_OVERRIDES:
        return 'letter', _SCRIPT_LETTER_OVERRIDES[char]
    if char in _NOT_SCRIPT_LETTERS:
        return None
    name = unicodedata.name(char, '')
    letterlike = '\u2100' <= char <= '\u214f' or '\U0001d400' <= char <= '\U0001d7ff'
    if not letterlike and not ('SCRIPT' in name or name.startswith('MODIFIER LETTER')):
        return None
    plain = unicodedata.normalize('NFKC', char)
    if plain == char or len(plain) != 1 or not plain.isalpha():
        return None
    if 'SUBSCRIPT' in name:
        return 'sub', plain
    if 'SUPERSCRIPT' in name or name.startswith('MODIFIER LETTER'):
        return 'sup', plain
    return 'letter', plain


def plain_script_letters(text: str) -> str:
    """A typed guess «ℙ» or «xₖ» reads as the letters it stands for: «P», «xk»."""
    return ''.join((_script_letter(char) or ('', char))[1] for char in text or '')


def _split_script_letters(raw: str):
    if not any(_script_letter(char) for char in raw):
        yield raw
        return
    for _key, chars in groupby(raw, key=lambda char: (_script_letter(char) or ('',))[0]):
        yield ''.join(chars)


def _plain_token_surfaces(text: str):
    """Keep punctuation outside masked symbol runs (e.g. «♕),»)."""
    for match in _TOKEN_RE.finditer(text):
        raw = match.group(0)
        if raw.isspace() or _WORD_CORE_RE.fullmatch(raw):
            yield from _split_script_letters(raw)
        else:
            for _is_symbol, chars in groupby(
                raw, key=lambda char: unicodedata.category(char).startswith('S'),
            ):
                yield from _split_script_letters(''.join(chars))


def _is_open_symbol_run(raw: str) -> bool:
    """True for structural symbols that should remain visible in the article."""
    return bool(raw) and all(
        char in _MATH_SERVICE_SYMBOL_SET
        or char in _OPEN_OTHER_SYMBOLS
        or unicodedata.category(char) in _OPEN_SYMBOL_CATEGORIES
        for char in raw
    )


def _tokenize_plain(
    text: str,
    *,
    in_title: bool,
    start_id: int,
    in_heading: bool = False,
) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    tid = start_id
    cleaned = unicodedata.normalize('NFC', _strip_invisible(text))
    for raw in _plain_token_surfaces(cleaned):
        if not raw:
            continue
        scripts = [_script_letter(char) for char in raw]
        if all(scripts):
            plain = ''.join(letter for _kind, letter in scripts)
            tok = {
                'id': tid,
                'surface': plain,
                'display': raw,
                'kind': 'content',
                'lemma': lemma_of(plain),
                'length': len(raw),
                'in_title': bool(in_title),
                'in_heading': bool(in_heading),
            }
            if scripts[0][0] != 'letter':
                tok['script'] = scripts[0][0]
            tokens.append(tok)
            tid += 1
            continue
        # Guessing and matching use the word without combining accents
        # (Ни́гер → Нигер); an open word shows the accent again via display.
        surface = raw if raw.isspace() or raw.endswith('⃗') else strip_combining_marks(raw)
        if not surface and not raw.isspace():
            continue
        if surface.isspace():
            kind = 'space'
            lemma = ''
            length = 0
            ending = ''
            stem_length = 0
        elif _WORD_CORE_RE.fullmatch(raw) or _WORD_CORE_RE.fullmatch(surface):
            homograph_context = _CLOSED_STOP_HOMOGRAPHS.get(surface)
            kind = 'content' if homograph_context else _kind_for_word(surface)
            plain = strip_combining_marks(surface)
            lemma = (
                homograph_context if homograph_context else
                lemma_of(plain) if kind == 'content' else normalize_surface(plain)
            )
            length = letter_length(surface)
            ending = ''
            stem_length = length
            if kind == 'content' and not homograph_context:
                _stem, ending = split_stem_ending(surface)
                stem_length = letter_length(_stem) if ending else length
        elif (
            not _is_open_symbol_run(raw)
            and any(unicodedata.category(char).startswith('S') for char in raw)
        ):
            # Hide pictographic symbols (chess pieces, emoji, etc.), while
            # keeping the explicitly listed math service glyphs visible.
            kind = 'symbol'
            lemma = ''
            length = sum(
                1 for char in raw
                if unicodedata.category(char).startswith('S')
            )
            ending = ''
            stem_length = length
        else:
            kind = 'stop' if is_stop_word(surface) else 'punct'
            lemma = ''
            length = 0
            ending = ''
            stem_length = 0
        tok: dict[str, Any] = {
            'id': tid,
            'surface': surface,
            'kind': kind,
            'lemma': lemma,
            'length': length,
            'in_title': bool(in_title),
            'in_heading': bool(in_heading),
        }
        if kind in ('content', 'stop') and surface != raw:
            tok['display'] = raw
        if kind == 'content' and ending:
            tok['ending'] = ending
            tok['stem_length'] = stem_length
        if kind == 'content' and surface in _CLOSED_STOP_HOMOGRAPHS:
            tok['context_reading'] = _CLOSED_STOP_HOMOGRAPHS[surface]
            tok['initially_open'] = False
        tokens.append(tok)
        tid += 1
    return tokens


def tokenize_text(text: str, *, in_title: bool = False, start_id: int = 0) -> list[dict[str, Any]]:
    """Split plaintext into tokens; wiki headings → word tokens with in_heading."""
    raw = unicodedata.normalize('NFC', text or '')
    tokens: list[dict[str, Any]] = []
    pos = 0
    for match in _QUOTE_SPLIT_RE.finditer(raw):
        tokens.extend(_tokenize_blocks(
            raw[pos:match.start()].replace(QUOTE_END, ''),
            in_title=in_title, start_id=start_id + len(tokens),
        ))
        quoted = _tokenize_blocks(
            match.group(1) or '', in_title=in_title, start_id=start_id + len(tokens),
        )
        for tok in quoted:
            tok['in_quote'] = True
        tokens.extend(quoted)
        pos = match.end()
    tokens.extend(_tokenize_blocks(
        raw[pos:].replace(QUOTE_END, ''), in_title=in_title, start_id=start_id + len(tokens),
    ))
    return _drop_linking_endings(_open_number_suffixes(_open_fixed_abbreviations(_close_acronyms(
        _close_letter_symbols(_close_initials(_mark_cote_divoire(_annotate_contextual_readings(tokens)))),
    ))))


def _tokenize_blocks(raw: str, *, in_title: bool, start_id: int) -> list[dict[str, Any]]:
    """Tokenize text between block markers; each marker is one block token.

    The client draws the blocks and closes any left open by truncation.
    """
    tokens: list[dict[str, Any]] = []
    pos = 0
    for match in _BLOCK_MARKER_RE.finditer(raw):
        tokens.extend(_tokenize_sections(
            raw[pos:match.start()], in_title=in_title, start_id=start_id + len(tokens),
        ))
        tokens.append(_block_token(match.group(1), match.group(2) or '', start_id + len(tokens)))
        pos = match.end()
    tokens.extend(_tokenize_sections(
        raw[pos:], in_title=in_title, start_id=start_id + len(tokens),
    ))
    return tokens


def _tokenize_sections(raw: str, *, in_title: bool, start_id: int) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    tid = start_id
    pos = 0
    for match in _HEADING_SPLIT_RE.finditer(raw):
        if match.start() > pos:
            chunk = _tokenize_chunk(raw[pos:match.start()], in_title=in_title, start_id=tid)
            tokens.extend(chunk)
            tid = tid + len(chunk)
        level, heading = _split_heading_marker(match.group(1) or '')
        if heading:
            tokens.append(_heading_break(tid))
            tid += 1
            chunk = _tokenize_chunk(
                heading, in_title=False, start_id=tid, in_heading=True,
            )
            for tok in chunk:
                tok['heading_level'] = level
            tokens.extend(chunk)
            tid = tid + len(chunk)
            tokens.append(_heading_break(tid))
            tid += 1
        pos = match.end()
    if pos < len(raw):
        tokens.extend(_tokenize_chunk(raw[pos:], in_title=in_title, start_id=tid))
    return tokens


_PREPOSITION_SURFACES = frozenset({
    'без', 'в', 'во', 'вместо', 'вне', 'для', 'до', 'за', 'из', 'изо',
    'из-за', 'из-под', 'к', 'ко', 'кроме', 'между', 'меж', 'на', 'над',
    'надо', 'несмотря', 'о', 'об', 'обо', 'от', 'ото', 'перед', 'передо',
    'по', 'под', 'подо', 'при', 'про', 'ради', 'с', 'со', 'сквозь', 'среди',
    'у',
})
# «нём» is the prepositional form of «он/оно». These are the ordinary
# prepositions that govern it; «от нем» and «к нем» cannot be pronoun phrases.
_NEM_PRONOUN_PREPOSITIONS = frozenset({'в', 'во', 'на', 'о', 'об', 'обо', 'при'})
_PRONOUN_MODIFIERS = frozenset({
    'сам', 'сама', 'само', 'сами', 'самого', 'самой', 'самому', 'самим',
    'самом', 'самих', 'самими', 'один', 'одна', 'одно', 'одни', 'одного',
    'одной', 'одном', 'одному', 'одним', 'одних', 'одними',
})


_AFTER_PERIOD = frozenset(',;:)]»"”.')


def _is_period(surface: str) -> bool:
    """«.» alone or glued with closing punctuation («.,», «.)», «.).»); not «...»."""
    return (
        surface[:1] == '.' and surface[1:2] != '.'
        and all(char in _AFTER_PERIOD for char in surface[1:])
    )


def _next_nonspace(tokens: list[dict[str, Any]], index: int) -> int:
    while index < len(tokens) and tokens[index].get('kind') == 'space':
        index += 1
    return index


def _previous_nonspace(tokens: list[dict[str, Any]], index: int) -> int:
    index -= 1
    while index >= 0 and tokens[index].get('kind') == 'space':
        index -= 1
    return index


_SUMMER_OR_FLIGHT = frozenset({'лету', 'лете'})
_FLOWER_PLURALS = frozenset({'цветов', 'цветам', 'цветами', 'цветах'})
# Past plural of a -йти verb that pymorphy ranks as the imperative of the
# -слать pair («пошли на поляков» → послать). Article prose narrates in the
# past; the imperative «пошли письмо» is the rare reading, and the stored
# lemma decides which other words of the article open together.
_GO_PAST_PLURALS = {
    'пошли': 'пойти',
    'пришли': 'прийти',
    'зашли': 'зайти',
    'перешли': 'перейти',
    'нашли': 'найти',
}
# Words that make an oblique «цветов, цветами…» the flower, not the colour.
# Listed beside it: plant parts and other plants («листьев, цветов и плодов»,
# «из цветов, осоки и древесных ветвей», «венками, полевыми цветами»).
_PLANT_PART_LEMMAS = frozenset({
    'лист', 'плод', 'семя', 'стебель', 'корень', 'бутон', 'лепесток',
    'ягода', 'побег', 'почка', 'шишка', 'ветвь', 'ветка', 'соцветие', 'тычинка', 'пестик',
    'трава', 'осока', 'камыш', 'тростник', 'мох', 'злак', 'растение', 'дерево', 'куст',
    'кустарник', 'фрукт', 'овощ', 'венок', 'букет', 'гирлянда',
})
# A head right before it, possibly through «из/для»: «венков из цветов»,
# «букет цветов», «аромат цветов», «кувшинчики для цветов».
_FLOWER_HEAD_LEMMAS = frozenset({
    'венок', 'букет', 'гирлянда', 'клумба', 'ворох', 'охапка', 'корзина', 'ваза', 'горшок',
    'кувшин', 'кувшинчик', 'аромат', 'запах', 'лепесток', 'нектар', 'пыльца', 'опыление',
    'опылитель', 'срезка', 'магазин', 'продажа', 'торговец', 'приношение',
})
# An adjective right before it: «полевых цветов», «живыми цветами».
_FLOWER_ADJECTIVE_LEMMAS = frozenset({
    'полевой', 'луговой', 'искусственный', 'живой', 'дикий', 'садовый', 'комнатный',
    'срезанный', 'свежий', 'засохший', 'увядший',
})
_FLOWER_HEAD_LINKS = frozenset({'из', 'для'})
_COORDINATORS = frozenset({',', 'и', 'или', 'либо'})


def _is_coordinated_with(tokens: list[dict[str, Any]], index: int, lemmas: frozenset) -> bool:
    """Whether a neighbour joined by a comma or «и/или» has one of ``lemmas``."""
    for step in (_previous_nonspace, lambda ts, i: _next_nonspace(ts, i + 1)):
        position = step(tokens, index)
        joined = False
        while 0 <= position < len(tokens):
            neighbour = tokens[position]
            surface = normalize_surface(neighbour.get('surface') or '')
            if neighbour.get('kind') in {'punct', 'stop'} and surface in _COORDINATORS:
                joined = True
                position = step(tokens, position)
                continue
            if joined and neighbour.get('kind') == 'content':
                if neighbour.get('lemma') in lemmas:
                    return True
                if _is_adjective(neighbour):
                    # «осоки и древесных ветвей»: look past the modifier.
                    position = step(tokens, position)
                    continue
            break
    return False


def _is_adjective(tok: dict[str, Any]) -> bool:
    return any(
        parse.tag.POS in {'ADJF', 'PRTF'} for parse in _dictionary_parses(tok.get('surface') or '')
    )


def _is_flower_plural(tokens: list[dict[str, Any]], index: int) -> bool:
    """Whether an oblique «цветов, цветами…» is the flower (see the lemma sets)."""
    if _is_coordinated_with(tokens, index, _PLANT_PART_LEMMAS):
        return True
    position = _previous_nonspace(tokens, index)
    if position < 0:
        return False
    previous = tokens[position]
    if normalize_surface(previous.get('surface') or '') in _FLOWER_HEAD_LINKS:
        position = _previous_nonspace(tokens, position)
        if position < 0:
            return False
        previous = tokens[position]
    elif previous.get('kind') == 'content' and previous.get('lemma') in _FLOWER_ADJECTIVE_LEMMAS:
        return True
    return previous.get('kind') == 'content' and previous.get('lemma') in _FLOWER_HEAD_LEMMAS


# «суда» is the genitive of суд and the plural of судно. pymorphy ranks the
# court far ahead, but ships take a plural nominative or accusative, which the
# genitive singular never does: after a plural modifier («некоторые суда»,
# «парусные суда»), after «на/в/за» («перегружались на речные суда») and at the
# start of a sentence or list item («Суда оснащались…», «• суда на воздушной
# подушке»), where no head noun stands to take a genitive.
_SHIP_PLURAL_PREPOSITIONS = frozenset({'на', 'в', 'во', 'за'})
# Not a dash: «органа — суда», «собора — суда над Никоном» are the court.
_SENTENCE_BREAKS = frozenset({'.', '!', '?', '…', '•'})


def _is_ship_plural(tokens: list[dict[str, Any]], index: int) -> bool:
    position = _previous_nonspace(tokens, index)
    if position < 0:
        return True
    previous = tokens[position]
    kind = previous.get('kind')
    surface = normalize_surface(previous.get('surface') or '')
    if kind not in {'content', 'stop', 'punct'}:
        return True  # a heading, table cell or other block marker
    if kind == 'punct':
        return surface in _SENTENCE_BREAKS
    if surface in _SHIP_PLURAL_PREPOSITIONS:
        return True
    # Possessives such as «его, их» (Fixd) do not show number. A modifier
    # missing from the dictionary («трубозаглубительные») gets predicted parses.
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    modifier = previous.get('surface') or ''
    return any(
        parse.tag.POS in {'ADJF', 'PRTF'}
        and 'plur' in parse.tag
        and 'Fixd' not in parse.tag
        and ('nomn' in parse.tag or ('accs' in parse.tag and 'inan' in parse.tag))
        for parse in _dictionary_parses(modifier) or MORPH_ANALYZER.parse(normalize_surface(modifier))
    )


# «судов, судам, судами, судах» are plural forms of both суд and судно, so
# number tells nothing, and pymorphy ranks судно first only for «судов». The
# word before decides: «на» («на судах»), a modifier only ships take
# («парусных судах», «воздушных судов») or a shipping head noun («проход
# судов») make the ships; a modifier only courts take («апелляционных
# судов») or a legal head noun («решения судов») make the court. Modifiers
# both take (военные, гражданские, международные) keep pymorphy's choice.
_SHIP_OBLIQUE_FORMS = frozenset({'судов', 'судам', 'судами', 'судах'})
_SHIP_CONTEXT_LEMMAS = frozenset({
    'морской', 'речной', 'океанский', 'океанический', 'воздушный', 'парусный', 'парусно-моторный',
    'моторный', 'гребной', 'весельный', 'паровой', 'винтовой', 'колёсный', 'колесный', 'атомный',
    'торговый', 'грузовой', 'пассажирский', 'транспортный', 'наливной', 'рыболовецкий', 'рыболовный',
    'рыбопромысловый', 'промысловый', 'китобойный', 'каботажный', 'маломерный', 'крупнотоннажный',
    'большегрузный', 'буксирный', 'спасательный', 'ледокольный', 'круизный', 'прогулочный',
    'туристический', 'почтовый', 'десантный', 'надводный', 'плавающий', 'проплывающий',
    'быстроходный', 'мореходный', 'научно-исследовательский', 'исследовательский',
    'водоизмещающий', 'малотоннажный', 'подводный', 'авиационный', 'плавать', 'проплывать',
    'проход', 'проводка', 'движение', 'постройка', 'строительство', 'заход', 'ремонт',
    'столкновение', 'караван', 'флотилия', 'экипаж', 'тоннаж', 'швартовка', 'стоянка', 'конвой',
    'судоходство', 'навигация', 'водоизмещение', 'бункеровка', 'перевозка',
})
_COURT_CONTEXT_LEMMAS = frozenset({
    'апелляционный', 'арбитражный', 'верховный', 'высший', 'нижестоящий', 'вышестоящий',
    'районный', 'областной', 'окружной', 'краевой', 'федеральный', 'мировой', 'третейский',
    'кассационный', 'конституционный', 'ювенальный', 'королевский', 'церковный', 'шариатский',
    'исламский', 'уголовный', 'административный', 'судебный', 'окружный', 'феодальный', 'графский',
    'решение', 'приговор', 'постановление', 'юрисдикция', 'председатель', 'судья', 'компетенция',
    'подсудность', 'инстанция', 'независимость',
})


def _ship_oblique_lemma(tokens: list[dict[str, Any]], index: int) -> str:
    """судно or суд when the word before shows which; '' when it does not."""
    position = _previous_nonspace(tokens, index)
    if position < 0:
        return ''
    previous = tokens[position]
    if previous.get('kind') == 'stop':
        return 'судно' if normalize_surface(previous.get('surface') or '') == 'на' else ''
    if previous.get('kind') != 'content':
        return ''
    lemma = previous.get('lemma')
    if lemma in _SHIP_CONTEXT_LEMMAS:
        return 'судно'
    if lemma in _COURT_CONTEXT_LEMMAS:
        return 'суд'
    return ''


# «путём» is the preposition «by means of» («путём революции») and the
# instrumental of путь. pymorphy ranks the preposition first, so the word
# starts open. An agreeing adjective or pronoun in the instrumental singular
# makes it the noun: «мирным путём», «морским путём», «таким путём», «тем же
# путём», «основным путём передачи». Participles stay out: in «веществом,
# полученным путём синтеза» the participle agrees with «веществом». Possessives
# such as «её, его, их» (Fixd) are the object in «передающие её путём …».
_PATH_MODIFIER_LINKS = frozenset({'же', 'самым'})


def _is_path_noun(tokens: list[dict[str, Any]], index: int) -> bool:
    position = _previous_nonspace(tokens, index)
    while position >= 0 and normalize_surface(tokens[position].get('surface') or '') in _PATH_MODIFIER_LINKS:
        position = _previous_nonspace(tokens, position)
    if position < 0 or tokens[position].get('kind') != 'content':
        return False
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    modifier = tokens[position].get('surface') or ''
    return any(
        parse.tag.POS == 'ADJF'
        and 'ablt' in parse.tag
        and 'sing' in parse.tag
        and ('masc' in parse.tag or 'neut' in parse.tag)
        and 'Fixd' not in parse.tag
        for parse in _dictionary_parses(modifier) or MORPH_ANALYZER.parse(normalize_surface(modifier))
    )


# «берегу» is the dative or locative of берег and the first person of беречь.
# pymorphy always ranks the shore first, so «я берегу силы» was берег, and
# беречь, оберег opened every «берег» of an article through the stored lemma.
# The noun needs a governing preposition («на берегу», «к берегу», «по
# берегу») or an agreeing modifier («Коромандельском берегу»); possessives
# («на его берегу») are stepped over.
_SHORE_PREPOSITIONS = frozenset({'на', 'в', 'во', 'по', 'к', 'ко', 'у', 'о', 'об', 'при'})
_SHORE_POSSESSIVES = frozenset({'его', 'её', 'ее', 'их'})


def _is_shore_noun(tokens: list[dict[str, Any]], index: int) -> bool:
    position = _previous_nonspace(tokens, index)
    if position >= 0 and normalize_surface(tokens[position].get('surface') or '') in _SHORE_POSSESSIVES:
        position = _previous_nonspace(tokens, position)
    if position < 0:
        return False
    previous = tokens[position]
    surface = normalize_surface(previous.get('surface') or '')
    if surface in _SHORE_PREPOSITIONS:
        return True
    if previous.get('kind') != 'content':
        return False
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    modifier = previous.get('surface') or ''
    return any(
        parse.tag.POS in {'ADJF', 'PRTF'}
        and 'sing' in parse.tag
        and ('datv' in parse.tag or 'loct' in parse.tag)
        and 'masc' in parse.tag
        and 'NPRO' not in parse.tag
        for parse in _dictionary_parses(modifier) or MORPH_ANALYZER.parse(normalize_surface(modifier))
    )


# «в одном и том же», «при всём том»: words that may stand between a
# preposition and the demonstrative «том».
_DEMONSTRATIVE_MODIFIERS = _PRONOUN_MODIFIERS | {'и', 'всем'}


def _is_preposition_governing_pronoun(
    tokens: list[dict[str, Any]], index: int,
    modifiers: frozenset[str] = _PRONOUN_MODIFIERS,
    prepositions: frozenset[str] = _PREPOSITION_SURFACES,
) -> bool:
    """Recognize a preposition before «нем» with optional «сам»/«один» forms."""
    cursor = _previous_nonspace(tokens, index)
    while cursor >= 0:
        token = tokens[cursor]
        if token.get('kind') not in {'content', 'stop'}:
            return False
        surface = normalize_surface(token.get('surface') or '')
        if surface in prepositions:
            return True
        if surface not in modifiers:
            return False
        cursor = _previous_nonspace(tokens, cursor)
    return False


def _is_language_label_position(
    tokens: list[dict[str, Any]], previous: int, next_word: int,
) -> bool:
    """Recognize «(кит. …», «; лат. …», «от лат. …», «др.-греч.» or a non-Cyrillic gloss."""
    if previous >= 0:
        token = tokens[previous]
        surface = token.get('surface') or ''
        if token.get('kind') == 'punct' and surface.endswith(('(', ',', ';')):
            return True
        # «др.-греч.», «др.-рус.»: the second half of a compound label.
        if token.get('kind') == 'punct' and surface.endswith('-'):
            before = _previous_nonspace(tokens, previous)
            if surface == '-' and before >= 0 and tokens[before].get('surface') == '.':
                before = _previous_nonspace(tokens, before)
            if before >= 0 and tokens[before].get('lemma') == DR_ANCIENT.marker:
                return True
        if normalize_surface(surface) in {'от', 'из'}:
            return True
    if next_word < len(tokens):
        following = tokens[next_word].get('surface') or ''
        # «2-й пол. XVI в.»: a Roman numeral is a century, not a gloss.
        if _ROMAN_NUMERAL_RE.fullmatch(following):
            return False
        first = following[:1]
        return first.isalpha() and not ('а' <= first.lower() <= 'я' or first.lower() == 'ё')
    return False


_POSSESSOR_PRONOUNS = frozenset({
    'меня', 'тебя', 'него', 'нее', 'неё', 'нас', 'вас', 'них', 'себя', 'кого', 'каждого', 'всех',
})


_EATING_GOVERNORS = frozenset({'должен', 'должна', 'должно', 'должны', 'готов', 'готова', 'готовы', 'рад', 'рады'})


def _est_parses(token: dict[str, Any]) -> tuple:
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    surface = normalize_surface(token.get('surface') or '')
    return tuple(
        parse for parse in MORPH_ANALYZER.parse(surface)
        if parse.methods_stack
        and type(parse.methods_stack[0][0]).__name__ == 'DictionaryAnalyzer'
    )


def _eats_est(tokens: list[dict[str, Any]], index: int) -> bool:
    """Whether «есть» is the verb of eating; without a sign it is «быть».

    Encyclopedic text says «есть» mostly for “there is” («В Киото есть много
    университетов», «во фрагментах 7 и 15 есть обрывок»). Eating shows as an
    object that is only accusative («есть морковку») or a governor on the
    left («можно есть», «стали есть», «не хотят есть», «должен есть»).
    """
    nominal = {'NOUN', 'NPRO', 'ADJF', 'PRTF'}

    def only_accusative(token):
        cases = [p for p in _est_parses(token) if p.tag.POS in nominal]
        return bool(cases) and any('accs' in p.tag.grammemes for p in cases) and not any(
            'nomn' in p.tag.grammemes for p in cases
        )

    following = _next_nonspace(tokens, index + 1)
    if following < len(tokens) and tokens[following].get('kind') == 'content':
        right = tokens[following]
        # «есть морковку»; «я есть хочу».
        if only_accusative(right) or any(
            p.tag.POS in {'INFN', 'VERB', 'PRED'} for p in _est_parses(right)
        ):
            return True
    previous = _previous_nonspace(tokens, index)
    if previous >= 0 and normalize_surface(tokens[previous].get('surface') or '') == 'не':
        previous = _previous_nonspace(tokens, previous)
    if previous >= 0 and tokens[previous].get('kind') not in ('content', 'stop', 'punct'):
        return False
    left = tokens[previous] if previous >= 0 else {'kind': 'punct', 'surface': '.'}
    if left.get('kind') == 'punct':
        # «Есть мухоморы опасно»: the infinitive is the subject of a neuter
        # short adjective later in the clause.
        if left.get('surface') not in {'.', '!', '?', '…', ':', ';'}:
            return False
        cursor = index
        for _ in range(4):
            cursor = _next_nonspace(tokens, cursor + 1)
            if cursor >= len(tokens) or tokens[cursor].get('kind') == 'punct':
                return False
            if any(
                p.tag.POS == 'ADJS' and 'neut' in p.tag.grammemes
                for p in _est_parses(tokens[cursor])
            ):
                return True
        return False
    if normalize_surface(left.get('surface') or '') in _EATING_GOVERNORS:
        return True
    # «Кашу есть ложкой»: an object before the verb.
    return only_accusative(left) or any(
        p.tag.POS in {'INFN', 'VERB', 'PRED'} for p in _est_parses(left)
    )


def _is_existential_est(tokens: list[dict[str, Any]], index: int) -> bool:
    """Select «быть» for copular/existential «есть», not the verb «есть» food."""
    previous = _previous_nonspace(tokens, index)
    following = _next_nonspace(tokens, index + 1)
    if following >= len(tokens):
        return False
    right = tokens[following]

    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    def parses(token):
        surface = normalize_surface(token.get('surface') or '')
        return tuple(
            parse for parse in MORPH_ANALYZER.parse(surface)
            if parse.methods_stack
            and type(parse.methods_stack[0][0]).__name__ == 'DictionaryAnalyzer'
        )

    nominal_pos = {'NOUN', 'NPRO', 'ADJF', 'ADJS', 'PRTF', 'PRTS'}

    # A clause-initial «Есть сведения, что…», «Есть данные о…»: the noun closes
    # the clause or takes «что»/«о». «Есть мухоморы опасно» keeps eating.
    clause_start = previous < 0 or (
        tokens[previous].get('kind') == 'punct'
        and tokens[previous].get('surface') in {'.', '!', '?', '…', ':', ';'}
    )
    if clause_start and right.get('kind') == 'content' and any(
        parse.tag.POS == 'NOUN' and 'nomn' in parse.tag.grammemes
        for parse in parses(right)
    ):
        after = _next_nonspace(tokens, following + 1)
        if after >= len(tokens):
            return True
        closer = tokens[after]
        if closer.get('kind') == 'punct' or normalize_surface(
            closer.get('surface') or ''
        ) in {'что', 'о', 'об', 'обо'}:
            return True

    # Possession: «у меня есть дитя», «Дитя у меня есть родное» (Сапфо).
    if previous >= 0 and normalize_surface(tokens[previous].get('surface') or '') in _POSSESSOR_PRONOUNS:
        before = _previous_nonspace(tokens, previous)
        if before >= 0 and normalize_surface(tokens[before].get('surface') or '') == 'у':
            return True

    # A nominative predicate after «есть» is the clearest signal («есть
    # вратарь»). Ignore forms that can also be accusative unless the left side
    # supports a copula; «пора есть суп» has a predicate «пора» and an object.
    if right.get('kind') == 'content':
        right_parses = parses(right)
        right_nominative = any(
            parse.tag.POS in nominal_pos and 'nomn' in parse.tag.grammemes
            for parse in right_parses
        )
        right_accusative = any(
            parse.tag.POS in nominal_pos and 'accs' in parse.tag.grammemes
            for parse in right_parses
        )
        if right_nominative and not right_accusative:
            return True
        if right_nominative and previous >= 0 and tokens[previous].get('kind') == 'content':
            left_parses = parses(tokens[previous])
            if any(parse.tag.POS == 'PRED' for parse in left_parses):
                return False
            if any(
                parse.tag.POS in {'NOUN', 'NPRO'}
                and 'nomn' in parse.tag.grammemes
                for parse in left_parses
            ):
                return True

        # Let an unambiguous nominative head resolve a preceding adjective:
        # «есть хороший вратарь».
        if any(parse.tag.POS in {'ADJF', 'ADJS', 'PRTF', 'PRTS'} for parse in right_parses):
            cursor = following
            for _ in range(4):
                cursor = _next_nonspace(tokens, cursor + 1)
                if cursor >= len(tokens) or tokens[cursor].get('kind') != 'content':
                    break
                head_parses = parses(tokens[cursor])
                if any(
                    parse.tag.POS in {'NOUN', 'NPRO'}
                    and 'nomn' in parse.tag.grammemes
                    and 'accs' not in parse.tag.grammemes
                    for parse in head_parses
                ):
                    return True
                if not any(
                    parse.tag.POS in {'ADJF', 'ADJS', 'PRTF', 'PRTS'}
                    for parse in head_parses
                ):
                    break

    # «везде, где он есть, …»: a personal pronoun subject right before and
    # the clause ends after. The infinitive of eating takes no subject of its
    # own («я есть хочу» goes on, so it keeps eating).
    if right.get('kind') == 'punct' and previous >= 0 and tokens[previous].get('kind') == 'content' and any(
        parse.tag.POS == 'NPRO' and 'nomn' in parse.tag.grammemes and 'accs' not in parse.tag.grammemes
        for parse in parses(tokens[previous])
    ):
        return True

    # An oblique phrase can follow existential «есть» («еда есть на столе»),
    # but only after a nominative subject and a locative preposition.
    if right.get('kind') != 'stop' or normalize_surface(
        right.get('surface') or ''
    ) not in {'в', 'во', 'на', 'над', 'под', 'за', 'перед', 'при', 'у', 'около'}:
        return False

    cursor = previous
    while cursor >= 0:
        token = tokens[cursor]
        if token.get('kind') == 'punct' and token.get('surface') == ',':
            cursor = _previous_nonspace(tokens, cursor)
            continue
        if token.get('kind') == 'stop' and normalize_surface(
            token.get('surface') or ''
        ) in {'и', 'а', 'но'}:
            cursor = _previous_nonspace(tokens, cursor)
            continue
        break
    if cursor < 0 or tokens[cursor].get('kind') != 'content':
        return False
    left_parses = parses(tokens[cursor])
    return any(
        parse.tag.POS in {'NOUN', 'NPRO'}
        and 'nomn' in parse.tag.grammemes
        and 'accs' not in parse.tag.grammemes
        for parse in left_parses
    )


_PREPOSITIONAL_GOVERNORS = frozenset({'в', 'во', 'на', 'о', 'об', 'обо', 'при'})
# Between the preposition and «другом»: «каком-то», «том или», «и».
_PREPOSITIONAL_LINKS = frozenset({'-', ',', 'то', 'либо', 'нибудь', 'и', 'или'})


def _dictionary_parses(surface: str):
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    return tuple(
        parse for parse in MORPH_ANALYZER.parse(normalize_surface(surface))
        if parse.methods_stack
        and type(parse.methods_stack[0][0]).__name__ == 'DictionaryAnalyzer'
    )


def _is_prepositional_drugoi(tokens: list[dict[str, Any]], index: int) -> bool:
    """Whether «другом» is governed by a prepositional-case preposition.

    Walks left over agreeing modifiers («в каком-то другом», «на совсем
    другом», «в том или другом»), then accepts a following masculine or
    neuter noun or adjective that is only prepositional («в Москве и другом
    городе»). «был другом юности» stays друг: «юности» is feminine.
    """
    cursor = _previous_nonspace(tokens, index)
    for _ in range(6):
        if cursor < 0:
            break
        token = tokens[cursor]
        surface = normalize_surface(token.get('surface') or '')
        if surface in _PREPOSITIONAL_GOVERNORS:
            return True
        if surface not in _PREPOSITIONAL_LINKS and not (
            token.get('kind') == 'content' and any(
                parse.tag.POS == 'ADVB' or (
                    parse.tag.POS in {'ADJF', 'PRTF', 'NUMR', 'NPRO'}
                    and 'loct' in parse.tag.grammemes
                )
                for parse in _dictionary_parses(surface)
            )
        ):
            break
        cursor = _previous_nonspace(tokens, cursor)

    previous = _previous_nonspace(tokens, index)
    if previous >= 0 and normalize_surface(tokens[previous].get('surface') or '') in {'с', 'со'}:
        return False
    following = _next_nonspace(tokens, index + 1)
    if following >= len(tokens) or tokens[following].get('kind') != 'content':
        return False
    parses = _dictionary_parses(tokens[following].get('surface') or '')
    return any(
        parse.tag.POS in {'NOUN', 'ADJF'}
        and 'loct' in parse.tag.grammemes
        and 'sing' in parse.tag.grammemes
        and parse.tag.gender in {'masc', 'neut'}
        for parse in parses
    ) and not any('ablt' in parse.tag.grammemes for parse in parses)


def _is_coma_context(tokens: list[dict[str, Any]], index: int) -> bool:
    """Distinguish accusative «кому» from dative «кому» = «кто».

    «В кому», including agreeing modifiers («в глубокую кому»), selects the noun.
    A dative preposition («к кому», «по кому») does not resolve the homograph.
    """
    following = _next_nonspace(tokens, index + 1)
    if following < len(tokens) and normalize_surface(
        tokens[following].get('surface') or ''
    ) in {'-', '‐', '‑', 'угодно'}:
        # «В знакомую кому-то / кому угодно историю»: a dative complement.
        return False

    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    cursor = index
    while cursor > 0:
        previous = _previous_nonspace(tokens, cursor)
        if previous < 0 or tokens[previous].get('kind') not in {'content', 'stop'}:
            return False
        # Do not connect words from different paragraphs or list items.
        if any(
            any(char in token.get('surface', '') for char in '\n\r\u2028\u2029')
            for token in tokens[previous + 1:cursor]
        ):
            return False
        surface = normalize_surface(tokens[previous].get('surface') or '')
        if surface in {'в', 'во'}:
            return True
        if not any(
            parse.tag.POS in {'ADJF', 'PRTF'}
            and {'femn', 'sing', 'accs'} <= parse.tag.grammemes
            for parse in MORPH_ANALYZER.parse(surface)
        ):
            return False
        cursor = previous
    return False


_ROMAN_NUMERAL_RE = re.compile(r'^[IVXLC]+$')


def _is_century_number(tok: dict[str, Any]) -> bool:
    surface = tok.get('surface') or ''
    return surface.isdigit() or bool(_ROMAN_NUMERAL_RE.fullmatch(surface))


# Signs between units in «км/ч», «Кл × В × с», «Н·м».
_UNIT_OPERATORS = frozenset({'/', '×', '·', '⋅', '∙'})


# масса, массой, вес, весом, весит, весила; not весна or весьма.
_WEIGHT_WORD = re.compile(r'(?:масс[аеуы]?|массой|вес(?:а|е|у|ом)?|вес(?:ит|ят|ил|ила|ило|или|ить|ящ\w*)|грамм\w*)')


def _is_gram_position(tokens: list[dict[str, Any]], previous: int, has_period: bool) -> bool:
    """«г» after a number that weighs something, not the year abbreviation.

    A decimal number («0,5 г») or a weight word a few words before the number
    in the same sentence («массой до 140-150 г.», «весит 20 г») means grams.
    Without a period any number but a plausible year does. «1968 г.» and
    «в 988 г.» stay the year.
    """
    if previous < 0:
        return False
    number = tokens[previous].get('surface') or ''
    if not number[-1:].isdigit():
        return False
    if not number[-1:].isdecimal():
        # «10²⁶ г»: an exponent is never a year, and int() rejects «²⁶»
        # although isdigit() accepts it.
        return True
    cursor = _previous_nonspace(tokens, previous)
    if has_period and number.isdecimal() and 1000 <= int(number) <= 2100:
        return False
    if cursor >= 0 and normalize_surface(tokens[cursor].get('surface') or '') == 'в':
        return False
    if cursor >= 0 and (tokens[cursor].get('surface') or '') in {',', '.'}:
        before = _previous_nonspace(tokens, cursor)
        if before >= 0 and (tokens[before].get('surface') or '')[-1:].isdigit():
            return True
    words = 0
    while cursor >= 0 and words < 6:
        tok = tokens[cursor]
        if tok.get('kind') == 'block' or (
            tok.get('kind') == 'punct' and (tok.get('surface') or '')[:1] in '.!?;'
        ):
            break
        if tok.get('kind') in {'content', 'stop'}:
            words += 1
            if _WEIGHT_WORD.fullmatch(normalize_surface(tok.get('surface') or '')):
                return True
        cursor = _previous_nonspace(tokens, cursor)
    if has_period:
        return False
    return not (number.isdecimal() and 100 <= int(number) <= 2100)


def _is_unit_position(tokens: list[dict[str, Any]], previous: int, following: int) -> bool:
    """After a unit operator, or after a number with no word after it."""
    if previous < 0:
        return False
    before = tokens[previous].get('surface') or ''
    if before in _UNIT_OPERATORS:
        return True
    if not before[-1:].isdigit():
        return False
    if following >= len(tokens):
        return True
    after = tokens[following]
    after_surface = after.get('surface') or ''
    # «3 ч 20 мин», «34 мин и 13 с»: a number or «и» may follow; another
    # word («5 мин были…») may not.
    return (
        after.get('kind') in {'punct', 'block'} or after_surface[:1].isdigit()
        or after_surface in _UNIT_OPERATORS or after_surface == 'и'
    )


def _governs_infinitive(token: dict[str, Any]) -> bool:
    """A verb or a predicative word that takes an infinitive: решил, мог, нужно, пора."""
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    if token.get('kind') not in ('content', 'stop'):
        return False
    surface = normalize_surface(token.get('surface') or '')
    return any(
        parse.tag.POS in ('VERB', 'INFN', 'PRED')
        for parse in MORPH_ANALYZER.parse(surface)
        if parse.score >= 0.1
    )


# Tokens on each side of «Эта» searched for the letter η.
_GREEK_ETA_WINDOW = 6


def _near_greek_eta(tokens: list[dict[str, Any]], index: int) -> bool:
    """Whether the Greek letter η stands within a few tokens of ``index``."""
    start = max(0, index - _GREEK_ETA_WINDOW)
    return any(
        'η' in (tok.get('surface') or '').lower()
        for tok in tokens[start:index + _GREEK_ETA_WINDOW + 1]
    )


def _set_context(tok: dict[str, Any], context) -> None:
    """Mark one occurrence with an article context (see ``lexical.context``)."""
    tok['lemma'] = context.marker
    tok['context_reading'] = context.marker
    if context.closed:
        tok['initially_open'] = False


def _annotate_contextual_readings(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach high-confidence, occurrence-specific readings before matching."""
    for index, tok in enumerate(tokens):
        surface = tok.get('surface') or ''
        if tok.get('kind') != 'content' and not (
            tok.get('kind') == 'stop' and normalize_surface(surface) in {'в', 'с', 'эта'}
        ):
            continue
        word = normalize_surface(surface)
        previous = _previous_nonspace(tokens, index)
        after_word = _next_nonspace(tokens, index + 1)
        # A period glues with the punctuation after it into one token: «н. э.,»,
        # «XX в.)». Such a period still ends an abbreviation, but the clause
        # ends with it, so rules that read the next word see none.
        period = (
            tokens[after_word].get('surface') or ''
            if after_word < len(tokens) and tokens[after_word].get('kind') == 'punct' else ''
        )
        has_period = _is_period(period)
        after_period = (
            _next_nonspace(tokens, after_word + 1) if period == '.' else len(tokens)
        )

        # «то есть» is the conjunction "that is": open like «т. е.», not the
        # verb быть that «бывает» would open (complaint 387, Сметана).
        if word == 'есть' and previous >= 0 and normalize_surface(tokens[previous].get('surface') or '') == 'то':
            _make_function_word(tok)
            continue

        if word == 'есть' and (_is_existential_est(tokens, index) or not _eats_est(tokens, index)):
            tok['lemma'] = 'быть'
            tok['context_reading'] = 'verb:быть'
            tok['initially_open'] = False
            continue

        # «в.» after a number («XIX в.», «5 в.») is the abbreviation for «век».
        # Promote the preposition token to a closed content token so it can
        # match «век» through its reviewed contextual expansion.
        if word == 'в' and has_period and previous >= 0 and _is_century_number(tokens[previous]):
            tok['kind'] = 'content'
            _set_context(tok, CENTURY_ABBR)
            tok['length'] = 1
            tok['stem_length'] = 1
            continue

        # «массой до 150 г.», «0,5 г», «150 г сахара»: grams; «1968 г.» stays the year.
        if word == 'г' and surface == 'г' and _is_gram_position(tokens, previous, has_period):
            _set_context(tok, GRAM_UNIT)
            continue

        unit = TIME_UNITS.get(word)
        if unit and surface == surface.lower() and _is_unit_position(tokens, previous, after_word):
            tok['kind'] = 'content'
            _set_context(tok, unit)
            tok['length'] = tok['stem_length'] = letter_length(surface)
            tok.pop('ending', None)
            continue
        # «Эта Стрельца (η Sgr)», «η (Эта) Киля»: the star's Greek letter,
        # not the pronoun, when the letter η stands next to it.
        if word == 'эта' and _near_greek_eta(tokens, index):
            tok['kind'] = 'content'
            _set_context(tok, ETA_LETTER)
            tok['length'] = tok['stem_length'] = letter_length(surface)
            tok.pop('ending', None)
            continue
        if tok.get('kind') == 'stop':
            continue

        # The instrumental «образом» is the manner («таким образом», «главным
        # образом»); образ also means an image, which изображение opens.
        if word == 'образом':
            _set_context(tok, OBRAZ_MANNER)
            continue
        # «мере» is the degree («по мере», «по крайней мере», «в полной мере»).
        if word == 'мере':
            _set_context(tok, MERA_DEGREE)
            continue

        if word == 'кому' and _is_coma_context(tokens, index):
            tok['lemma'] = 'кома'
            tok['context_reading'] = 'noun:кома'
            tok['initially_open'] = False
            continue

        # «лету, лете» spell both лето and лёт. Only «на лету» is the flight;
        # «к лету 2012 года», «подобная лету» are the summer, and the flight
        # reading would let «летать» open them.
        if word in _SUMMER_OR_FLIGHT and surface == surface.lower():
            flight = previous >= 0 and normalize_surface(tokens[previous].get('surface') or '') == 'на'
            tok['lemma'] = 'лет' if flight else 'лето'
            tok['context_reading'] = 'noun:' + tok['lemma']
            tok['initially_open'] = False
            continue

        # «повести» is the infinitive in «решил повести отряд», «нужно повести»;
        # elsewhere it is the noun повесть («три повести», «Повести Белкина»).
        if word == 'повести':
            verb = surface == surface.lower() and previous >= 0 and _governs_infinitive(tokens[previous])
            tok['lemma'] = 'повести' if verb else 'повесть'
            tok['context_reading'] = ('verb:' if verb else 'noun:') + tok['lemma']
            continue

        # In «вода стекла с крыши» the word is the past-tense verb «стечь»;
        # a noun phrase such as «осколки стекла с рисунком» must stay «стекло».
        # Keep this deliberately narrow until we have syntactic case analysis.
        if word == 'стекла' and previous >= 0:
            previous_token = tokens[previous]
            following = tokens[after_word] if after_word < len(tokens) else {}
            following_surface = normalize_surface(following.get('surface') or '')
            if (
                previous_token.get('lemma') == 'вода'
                and following_surface in {'с', 'со', 'из', 'изо', 'в', 'во', 'вниз'}
            ):
                tok['lemma'] = 'стечь'
                tok['context_reading'] = 'verb:стечь'
                tok['initially_open'] = False
                continue

        # Oblique plural «цветов, цветам…» is a 50/50 tie of цвет (colour) and
        # цветок (flower). Listed beside plant parts («без листьев, цветов и
        # плодов») it is the flower; otherwise a flower guess would open every
        # «цвета» of the article through the stored lemma.
        go_lemma = _GO_PAST_PLURALS.get(word)
        if go_lemma:
            tok['lemma'] = go_lemma
            tok['context_reading'] = 'verb:' + go_lemma
            tok['initially_open'] = False
            continue

        # «другом» is the instrumental of друг and the prepositional of другой.
        # The prepositional case needs a governing preposition, and друг has
        # «друге» there, so «в (совсем) другом месте» is другой; «с другом»,
        # «был его другом» stay друг.
        if word == 'другом':
            tok['lemma'] = 'другой' if _is_prepositional_drugoi(tokens, index) else 'друг'
            tok['context_reading'] = (
                'adj:другой' if tok['lemma'] == 'другой' else 'noun:друг'
            )
            continue

        if word == 'суда' and _is_ship_plural(tokens, index):
            tok['lemma'] = 'судно'
            tok['context_reading'] = 'noun:судно'
            tok['initially_open'] = False
            continue

        if word in _SHIP_OBLIQUE_FORMS:
            lemma = _ship_oblique_lemma(tokens, index)
            if lemma:
                tok['lemma'] = lemma
                tok['context_reading'] = 'noun:' + lemma
                tok['initially_open'] = False
                continue

        if word == 'берегу' and surface == surface.lower():
            shore = _is_shore_noun(tokens, index)
            tok['lemma'] = 'берег' if shore else 'беречь'
            tok['context_reading'] = 'noun:берег' if shore else 'verb:беречь'
            continue

        if word == 'путем' and _is_path_noun(tokens, index):
            tok['lemma'] = 'путь'
            tok['context_reading'] = 'noun:путь'
            tok['initially_open'] = False
            continue

        if word in _FLOWER_PLURALS and _is_flower_plural(tokens, index):
            tok['lemma'] = 'цветок'
            tok['context_reading'] = 'noun:цветок'
            tok['initially_open'] = False
            continue

        # «нем.» is the abbreviation for German only without ё and outside a
        # prepositional phrase. A preceding preposition wins over the period.
        if word == 'нем':
            if 'ё' in surface.lower():
                _set_context(tok, NEM_PRONOUN)
            elif (
                has_period
                and _is_language_label_position(tokens, previous, after_period)
            ):
                # «от нем. Koralle» is a source-language label. The generic
                # preposition check would otherwise mistake «от» for a
                # pronoun governor and read «нем» as «нём».
                _set_context(tok, NEM_GERMAN)
            elif _is_preposition_governing_pronoun(
                tokens, index, prepositions=_NEM_PRONOUN_PREPOSITIONS,
            ):
                _set_context(tok, NEM_PRONOUN)
            elif has_period:
                _set_context(tok, NEM_GERMAN)
            else:
                _set_context(tok, NEM_NONPRONOUN)
            continue

        # «др.-греч.»: the period and hyphen glue into one «.-» token. Only
        # this compound label reads «древний»; «(др. название)» is «другой».
        if word == 'др' and after_word < len(tokens):
            glue = tokens[after_word]
            glued = glue.get('kind') == 'punct' and (glue.get('surface') or '').startswith('.-')
            if not glued and has_period and after_period < len(tokens):
                hyphen = tokens[after_period]
                glued = hyphen.get('kind') == 'punct' and (hyphen.get('surface') or '').startswith('-')
            if glued:
                _set_context(tok, DR_ANCIENT)
                continue

        # «том» is the prepositional «тот» only after a preposition
        # («в том числе», «о том, что»). Elsewhere — «первый том», «Том 2»,
        # «том вышел» — it is the noun and must stay closed.
        if word == 'том' and not _is_preposition_governing_pronoun(
            tokens, index, _DEMONSTRATIVE_MODIFIERS,
        ):
            _set_context(tok, TOM_VOLUME)
            continue

        # «кит.», «тур.», «лат.» are language labels only before a gloss;
        # «синий кит.» at the end of a sentence stays the animal.
        label_context = LANGUAGE_LABELS.get(word)
        if (
            label_context and has_period
            and _is_language_label_position(tokens, previous, after_period)
        ):
            _set_context(tok, label_context)
            continue

        # «5 см» is centimetres; «см.» elsewhere is «смотри».
        if word == 'см':
            if previous >= 0 and (tokens[previous].get('surface') or '').isdigit():
                _set_context(tok, CM_UNIT)
                continue
            if has_period:
                _set_context(tok, SEE_REF)
                continue

        # «теле-шоу» splits into «теле» and «шоу»; «в теле» stays «тело».
        if (
            word == 'теле'
            and index + 1 < len(tokens)
            and tokens[index + 1].get('kind') == 'punct'
            and tokens[index + 1].get('surface') == '-'
        ):
            _set_context(tok, TELE_PREFIX)
            continue

        # Case-sensitive: sentence-initial «По» remains the preposition.
        if surface in _CLOSED_STOP_HOMOGRAPHS:
            _set_context(tok, _CLOSED_STOP_HOMOGRAPHS[surface])
            continue

        # «н. э.» has an established contextual reading (“нашей эры”):
        # «н.» opens from наш, «э.» from эра.
        if word == 'н' and has_period and after_period < len(tokens):
            e_index = _next_nonspace(tokens, after_period)
            if (
                e_index < len(tokens)
                and tokens[e_index].get('kind') == 'content'
                and normalize_surface(tokens[e_index].get('surface') or '') == 'э'
            ):
                e_dot = _next_nonspace(tokens, e_index + 1)
                if (
                    e_dot < len(tokens)
                    and tokens[e_dot].get('kind') == 'punct'
                    and _is_period(tokens[e_dot].get('surface') or '')
                ):
                    _set_context(tok, N_ERA)
                    _set_context(tokens[e_index], E_ERA)
                    continue

        if not has_period:
            continue
        next_word_index = after_period
        next_surface = (
            tokens[next_word_index].get('surface') or ''
            if next_word_index < len(tokens) else ''
        )
        if word == 'г' and previous >= 0 and (tokens[previous].get('surface') or '').isdigit():
            _set_context(tok, YEAR_ABBR)
        elif word == 'г' and next_surface[:1].isupper():
            _set_context(tok, CITY_ABBR)
        elif word == 'стр' and next_surface.isdigit():
            _set_context(tok, PAGE_ABBR)
        elif word == 'ул' and next_surface[:1].isupper():
            _set_context(tok, STREET_ABBR)
    return tokens


def _initial_dot(tokens: list[dict[str, Any]], index: int) -> int:
    """Index of the period after a capital single letter at ``index``, else -1."""
    tok = tokens[index]
    surface = tok.get('surface') or ''
    if (
        tok.get('kind') not in {'content', 'stop'} or tok.get('script')
        or len(surface) != 1 or not surface.isalpha() or not surface.isupper()
    ):
        return -1
    dot = _next_nonspace(tokens, index + 1)
    # «Ж.-Б. Био»: the period and hyphen glue into one «.-» token.
    if dot < len(tokens) and tokens[dot].get('kind') == 'punct' and tokens[dot].get('surface') in {'.', '.-'}:
        return dot
    return -1


def _is_name_word(tok: dict[str, Any]) -> bool:
    surface = tok.get('surface') or ''
    return (
        tok.get('kind') == 'content' and len(surface) > 1
        and surface[:1].isupper() and surface[1:2].islower()
    )


def _close_initials(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close «Д. В. Григорович» initials and read each as its bare letter.

    A capital letter with a period is an initial when another initial or a
    capitalized word follows. Without this «А.» shows open as the
    conjunction, «Д.» opens from «далее» and «В.» from «век». Only the
    letter itself opens the initial.
    """
    index = 0
    while index < len(tokens):
        chain: list[int] = []
        position = index
        while position < len(tokens):
            dot = _initial_dot(tokens, position)
            if dot < 0:
                break
            chain.append(position)
            position = _next_nonspace(tokens, dot + 1)
        if chain and len(chain) == 1 and _is_regnal_numeral(tokens, chain[0]):
            chain = []
        if chain and (
            len(chain) > 1
            or (position < len(tokens) and _is_name_word(tokens[position]))
            or _before_name_particle(tokens, position)
            or _after_surname(tokens, chain[0])
        ):
            for at in chain:
                _close_as_letter(tokens[at])
        index = max(position, index + 1) if chain else index + 1
    return tokens


def _is_regnal_numeral(tokens: list[dict[str, Any]], index: int) -> bool:
    """«Карлу I. Брокгауз…»: a Roman numeral after a name, not an initial."""
    previous = _previous_nonspace(tokens, index)
    return (
        (tokens[index].get('surface') or '') in {'I', 'V', 'X'}
        and previous >= 0 and _is_name_word(tokens[previous])
    )


# «А. фон Шамиссо», «Л. ван Бетховен».
_NAME_PARTICLES = frozenset({
    'фон', 'ван', 'дер', 'де', 'ди', 'дю', 'да', 'ла', 'ле', 'дель', 'ибн', 'бен', 'аль', 'эль',
})


def _before_name_particle(tokens: list[dict[str, Any]], index: int) -> bool:
    if index >= len(tokens) or (tokens[index].get('surface') or '') not in _NAME_PARTICLES:
        return False
    following = _next_nonspace(tokens, index + 1)
    return following < len(tokens) and _is_name_word(tokens[following])


def _after_surname(tokens: list[dict[str, Any]], index: int) -> bool:
    """«Поппэ А. Как была…»: an initial after a surname on the same line.

    Only for a letter that would show open as a function word: «Петра I.» is
    a numeral and «Ефрона Т. XIII» a volume.
    """
    previous = _previous_nonspace(tokens, index)
    return (
        normalize_surface(tokens[index].get('surface') or '') in _OPEN_LETTERS
        and previous >= 0 and _is_name_word(tokens[previous])
        and not _gap_has_newline(tokens, previous, index)
    )


def _close_as_letter(tok: dict[str, Any]) -> None:
    """Read a one-letter token as the letter itself: closed, opened by it alone."""
    tok.pop('ending', None)
    tok['kind'] = 'content'
    tok['lemma'] = initial_context(normalize_surface(tok.get('surface') or ''))
    tok['context_reading'] = tok['lemma']
    tok['initially_open'] = False
    tok['length'] = 1
    tok['stem_length'] = 1
    tok['initial'] = True


# One-letter words open at the start: conjunctions, prepositions and the
# particle «б» (бы). The same letter can name something: «А-76», «План Б»,
# «ВКП(б)», «°С», «1 А», «О’Нил», «литера «И»».
_OPEN_LETTERS = frozenset('абвжикосу')
_HYPHENS = frozenset({'-', '‐', '‑', '–'})
_LETTER_JOINERS = ('/', '’', "'", '·', '⋅')
_OPEN_QUOTES = ('«', '„', '"', '“')
_CLOSE_QUOTES = ('»', '“', '"', '”')
_CELL_BLOCKS = frozenset({'cell', 'header_cell', 'row', 'table_end', 'caption'})
_FORMULA_OPERATORS = frozenset({'×', '=', '⋅', '∙', '±'})


def _surface(tokens: list[dict[str, Any]], index: int) -> str:
    return (tokens[index].get('surface') or '') if 0 <= index < len(tokens) else ''


def _is_word_at(tokens: list[dict[str, Any]], index: int) -> bool:
    return (
        0 <= index < len(tokens)
        and tokens[index].get('kind') in {'content', 'stop'}
        and _surface(tokens, index)[:1].isalnum()
    )


def _gap_has_newline(tokens: list[dict[str, Any]], start: int, end: int) -> bool:
    return any(
        char in (tok.get('surface') or '') for tok in tokens[start + 1:end]
        for char in '\n\r\u2028\u2029'
    )


def _is_letter_symbol(tokens: list[dict[str, Any]], index: int) -> bool:
    """Whether an open one-letter word stands for the letter, not the function word."""
    surface = _surface(tokens, index)
    letter = normalize_surface(surface)
    upper = surface.isupper()
    left, right = _surface(tokens, index - 1), _surface(tokens, index + 1)

    if letter == 'б' and upper:
        # The particle «б» never opens a clause: «План Б», «Б-70».
        return True
    # «рефлексии-в-себе», «Руис-и-Пикассо»: a function word inside a compound.
    if (
        not upper and left in _HYPHENS and right in _HYPHENS
        and _is_word_at(tokens, index - 2) and _is_word_at(tokens, index + 2)
    ):
        return False
    # «А-76», «К-19», «О-ацетил», «С-образный»; not «в-третьих» or «А-а-а».
    if right in _HYPHENS and _is_word_at(tokens, index + 2):
        after = normalize_surface(_surface(tokens, index + 2))
        if not (after.endswith(('ых', 'их')) or after[:1] == letter):
            return True
    # «дом 221-б»; «12-и лет» is a numeral ending.
    if left in _HYPHENS and letter in 'абв' and _surface(tokens, index - 2).isdigit():
        return True
    # «ВКП(б)», «(версия О)», list items «а)», «б)».
    if right.startswith(')'):
        return True
    # «ж/д», «А/с», «А·м²», «О’Нил», «д’О»; «и/или» stays a conjunction and
    # «Instagram’а» keeps its case ending.
    for joined, other in ((right, index + 2), (left, index - 2)):
        if joined not in _LETTER_JOINERS:
            continue
        if joined in {'’', "'"} and other < index and not upper:
            continue
        if joined == '/' and 0 <= other < len(tokens) and tokens[other].get('kind') == 'stop':
            continue
        return True
    # «°С».
    if left.endswith('°'):
        return True
    previous = _previous_nonspace(tokens, index)
    following = _next_nonspace(tokens, index + 1)
    # A factor in a formula of units: «1 Кл × В × с».
    if _surface(tokens, previous) in _FORMULA_OPERATORS or _surface(tokens, following) in _FORMULA_OPERATORS:
        return True
    # «литера «И»».
    if left.endswith(_OPEN_QUOTES) and right.startswith(_CLOSE_QUOTES):
        return True
    # A letter alone in a table cell.
    if (
        previous >= 0 and tokens[previous].get('block') in {'cell', 'header_cell'}
        and (following >= len(tokens) or tokens[following].get('block') in _CELL_BLOCKS)
    ):
        return True
    if not upper:
        return False
    # A legend item that opens a line: «• В — варикапы», «А — западные арабские».
    if _surface(tokens, following) in {'—', '–'} and (
        previous < 0 or _gap_has_newline(tokens, previous, index)
        or _surface(tokens, previous) == '•' or tokens[previous].get('kind') == 'block'
    ):
        return True
    if previous < 0 or _gap_has_newline(tokens, previous, index):
        return False
    before = _surface(tokens, previous)
    after = _surface(tokens, following)
    # A preposition before a name or a number governs it, even where the
    # article lost a period: «года В 1937 году», «на север, В Китае».
    preposition = letter in 'вксуо'
    if preposition and _is_word_at(tokens, following) and not after[:1].islower():
        return False
    # A unit after a number: «1 А», «4 К», «0,6 В для диода».
    if before[-1:].isdigit() and tokens[previous].get('kind') == 'content':
        return True
    # A capital mid-sentence: «алоин В», «А любит Б, Б не любит А», «витамины
    # А (каротин), С (…)». Verse lines start on a new line, and a quote or
    # bracket may open a title.
    if preposition and _is_word_at(tokens, following):
        return False
    if (_is_word_at(tokens, previous) and before[:1].islower()) or before.endswith(','):
        return True
    # After a capitalized word only before punctuation: «План А,», «Кольцо В —»;
    # «Пу И отрёкся» may start a sentence.
    return _is_word_at(tokens, previous) and not _is_word_at(tokens, following)


def _close_letter_symbols(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close one-letter function words that stand for the letter itself."""
    for index, tok in enumerate(tokens):
        surface = tok.get('surface') or ''
        if (
            len(surface) != 1 or tok.get('initial') or tok.get('script')
            or normalize_surface(surface) not in _OPEN_LETTERS
            or tok.get('kind') not in {'stop', 'content'}
            or tok.get('initially_open') is False
            or (tok.get('kind') == 'content' and tok.get('context_reading'))
        ):
            continue
        if _is_letter_symbol(tokens, index):
            _close_as_letter(tok)
            unit = LETTER_UNITS.get(normalize_surface(surface))
            previous = _previous_nonspace(tokens, index)
            if unit and surface.isupper() and previous >= 0 and (
                (tokens[previous].get('surface') or '')[-1:].isdigit()
                or tokens[previous].get('surface') in _UNIT_OPERATORS
            ):
                # Still opened by the letter; the unit's name opens it too.
                _set_context(tok, unit)
    return tokens


_ACRONYM_RE = re.compile(r'^[А-ЯЁ]{2,}$')
# Readings that are themselves names or abbreviations, not a common word.
_NOT_COMMON_GRAMMEMES = frozenset({'Abbr', 'Name', 'Surn', 'Patr', 'Geox', 'Orgn', 'Trad', 'Init'})


@lru_cache(maxsize=8192)
def _caps_readings(word: str) -> tuple[bool, bool]:
    """(has a common-word reading, has an abbreviation reading) in the dictionary."""
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    common = abbr = False
    for parse in MORPH_ANALYZER.parse(word):
        if not parse.is_known:
            continue
        grammemes = parse.tag.grammemes
        if 'Abbr' in grammemes:
            abbr = True
        if not grammemes & _NOT_COMMON_GRAMMEMES:
            common = True
    return common, abbr


@lru_cache(maxsize=1)
def _acronym_exempt() -> frozenset[str]:
    """Short forms with their own matching (ГБ → гигабайт, ЕС → Евросоюз)."""
    from games.puzzles.censorly.lexical.reviewed import ALIASES, LABELS

    return frozenset(
        fold_word
        for row in ALIASES.data for fold_word in row['short'].split()
    ) | frozenset(row['label'] for row in LABELS.data)


def _is_caps_word(tok: dict[str, Any]) -> bool:
    return tok.get('kind') in {'content', 'stop'} and bool(_ACRONYM_RE.match(tok.get('surface') or ''))


def _in_caps_phrase(tokens: list[dict[str, Any]], index: int) -> bool:
    """Whether the word is part of a run of capitals written as words.

    «ПИТЬЕВАЯ ВОДА» on a sign, a title in capitals: at least two words of the
    run (this one included) read as common words and not as abbreviations.
    «ИКИ АН СССР» and «ВОЗ и ООН» are acronyms side by side.
    """
    def counts(tok: dict[str, Any]) -> bool:
        word = normalize_surface(tok.get('surface') or '')
        common, abbr = _caps_readings(word)
        return common and not abbr and len(word) >= 3

    words = int(counts(tokens[index]))
    for step in (-1, 1):
        cursor = index + step
        while 0 <= cursor < len(tokens):
            tok = tokens[cursor]
            kind = tok.get('kind')
            surface = tok.get('surface') or ''
            if kind == 'space' and not any(char in surface for char in '\n\r\u2028\u2029'):
                cursor += step
                continue
            if kind == 'punct' and surface in {',', '-', '—', '–', ':', '!', '?'}:
                cursor += step
                continue
            if not _is_caps_word(tok):
                break
            if counts(tok):
                words += 1
                if words >= 2:
                    return True
            cursor += step
    return False


def _close_acronyms(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close short all-capital acronyms that the dictionary reads as common words.

    «летучие органические вещества (ЛОВ)» is not «лов», «в рамках ОТО» is
    not the preposition «ото», «член ОПЕК» is not «опека». Such a token opens
    only from its own spelling. Acronyms the dictionary knows only as
    abbreviations (СССР, США) keep their reading and its links; aliases (ГБ,
    ЕС) keep theirs.
    """
    for index, tok in enumerate(tokens):
        if (
            not _is_caps_word(tok) or tok.get('context_reading') or tok.get('initial')
            or tok.get('script') or tok.get('in_title') or tok.get('in_heading')
        ):
            continue
        word = normalize_surface(tok['surface'])
        if set(word) <= {'х'} or word in _acronym_exempt():
            continue
        common, abbr = _caps_readings(word)
        if not (common or tok.get('kind') == 'stop'):
            continue
        # A longer common word in capitals is emphasis or a label («НАШЕЙ»,
        # «ВНЕШНИЙ», партия «РОДИНА») unless the dictionary also knows it as an
        # abbreviation.
        if len(word) >= 5 and not abbr:
            continue
        if _in_caps_phrase(tokens, index):
            continue
        tok.pop('ending', None)
        tok['kind'] = 'content'
        tok['lemma'] = acronym_context(word)
        tok['context_reading'] = tok['lemma']
        tok['initially_open'] = False
        tok['length'] = letter_length(tok['surface'])
        tok['stem_length'] = tok['length']
    return tokens


# Fixed abbreviations shown open like function words. Each pattern lists the
# words that must precede it, then the abbreviated words, each followed by a
# period. A lowercase-only word keeps initials («Т. Е. Лоуренс», «Т. Н.
# Иванова») closed; the required lead word keeps a lone «т.» or «пр.»
# (проспект) closed outside the phrase.
_FIXED_ABBREVIATIONS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (('и',), ('т', 'д')),
    (('и',), ('т', 'п')),
    ((), ('т', 'е')),
    ((), ('т', 'к')),
    ((), ('т', 'н')),
    (('в',), ('т', 'ч')),
    (('и',), ('мн', 'др')),
    (('и',), ('мн', 'пр')),
    (('и',), ('др',)),
    (('и',), ('пр',)),
)


def _is_word_token(tok: dict[str, Any], word: str, *, lowercase: bool) -> bool:
    if tok.get('kind') not in {'content', 'stop'} or tok.get('script'):
        return False
    surface = tok.get('surface') or ''
    if lowercase and surface != surface.lower():
        return False
    return normalize_surface(surface) == word


def _match_fixed_abbreviation(
    tokens: list[dict[str, Any]], index: int, lead: tuple[str, ...], words: tuple[str, ...],
) -> list[int]:
    """Indexes of the abbreviated words when the phrase starts at ``index``."""
    position = index
    for word in reversed(lead):
        position = _previous_nonspace(tokens, position)
        if position < 0 or not _is_word_token(tokens[position], word, lowercase=False):
            return []
    matched: list[int] = []
    position = index
    for offset, word in enumerate(words):
        if position >= len(tokens) or not _is_word_token(
            tokens[position], word, lowercase=offset > 0,
        ):
            return []
        dot = _next_nonspace(tokens, position + 1)
        if dot >= len(tokens) or tokens[dot].get('kind') != 'punct' or tokens[dot].get('surface') != '.':
            return []
        matched.append(position)
        position = _next_nonspace(tokens, dot + 1)
    # «др.-греч.» is a language label, not «и другие».
    if dot + 1 < len(tokens) and (tokens[dot + 1].get('surface') or '').startswith(('-', '‑', '–')):
        return []
    return matched


# After a hyphen these make a pronoun or adverb, and the word before keeps
# its real ending: кого-либо, какого-нибудь, всё-таки.
_HYPHEN_PARTICLES = frozenset({'то', 'либо', 'нибудь', 'таки', 'ка', 'де', 'с'})
# A dash joins a range (в Москве–Петербурге), where the ending is real.
_COMPOUND_HYPHENS = frozenset({'-', '‐', '‑'})
_APOSTROPHES = frozenset({"'", '’', 'ʼ', 'ʻ', '`'})


def _mark_cote_divoire(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """«Кот-д'Ивуар» is the country. «кот» and «далее» must not open it (complaint 264)."""
    for index, tok in enumerate(tokens):
        if tok.get('kind') != 'content' or normalize_surface(tok.get('surface') or '') != 'кот':
            continue
        hyphen = _next_nonspace(tokens, index + 1)
        dee = _next_nonspace(tokens, hyphen + 1) if hyphen < len(tokens) else len(tokens)
        apostrophe = _next_nonspace(tokens, dee + 1) if dee < len(tokens) else len(tokens)
        name = _next_nonspace(tokens, apostrophe + 1) if apostrophe < len(tokens) else len(tokens)
        if name >= len(tokens):
            continue
        if tokens[hyphen].get('kind') != 'punct' or (tokens[hyphen].get('surface') or '') not in _COMPOUND_HYPHENS:
            continue
        if tokens[dee].get('kind') != 'content' or normalize_surface(tokens[dee].get('surface') or '') != 'д':
            continue
        if (tokens[apostrophe].get('surface') or '') not in _APOSTROPHES:
            continue
        country = tokens[name].get('surface') or ''
        if not normalize_surface(country).startswith('ивуар'):
            continue
        _set_context(tok, cote_divoire_context(country))
        _set_context(tokens[dee], d_divoire_context(country))
    return tokens


def _drop_linking_endings(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """«о»/«е» of a compound's first half is a linking vowel, not an ending.

    Англо-саксонский, сине-зелёный, Монте-Карло: the word, a hyphen and
    another word with no space between them.
    """
    for index in range(len(tokens) - 2):
        tok = tokens[index]
        if tok.get('kind') != 'content' or tok.get('ending') not in ('о', 'е'):
            continue
        hyphen, after = tokens[index + 1], tokens[index + 2]
        if hyphen.get('kind') != 'punct' or hyphen.get('surface') not in _COMPOUND_HYPHENS:
            continue
        if not _is_word_at(tokens, index + 2):
            continue
        if normalize_surface(after.get('surface') or '') in _HYPHEN_PARTICLES:
            continue
        tok.pop('ending', None)
        tok['stem_length'] = tok.get('length') or letter_length(tok.get('surface') or '')
    return tokens


def _make_function_word(tok: dict[str, Any]) -> None:
    """Turn a token into an open function word that no guess has to find."""
    for key in ('ending', 'stem_length', 'context_reading', 'initially_open'):
        tok.pop(key, None)
    tok['kind'] = 'stop'
    tok['lemma'] = normalize_surface(tok.get('surface') or '')


def _open_fixed_abbreviations(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Open «и т. д.», «т. е.», «и др.» as function words."""
    for index in range(len(tokens)):
        for lead, words in _FIXED_ABBREVIATIONS:
            matched = _match_fixed_abbreviation(tokens, index, lead, words)
            if not matched:
                continue
            for position in matched:
                _make_function_word(tokens[position])
            break
    return tokens


# The case ending written after a number: «9-е место», «XX-го века», «1990-х»,
# «2-му». It belongs to the number and shows like any other ending; as a word
# of its own «е» read as есть and «го», «х», «му» were hidden words to guess
# (complaint 469, Microsoft).
_NUMBER_SUFFIXES = frozenset({
    'й', 'я', 'е', 'ю', 'х', 'м', 'го', 'му', 'ми', 'ой', 'ое', 'ые', 'ая', 'ую',
    'ый', 'ий', 'ей', 'ом', 'ых', 'их', 'ым', 'им', 'ого', 'его', 'ому', 'ему',
    'ыми', 'ими',
})
_NUMBER_HYPHENS = frozenset({'-', '‑'})
_NUMBER_RE = re.compile(r'^(?:\d+|[IVXLCDM]+)$')


def _open_number_suffixes(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for index in range(2, len(tokens)):
        tok = tokens[index]
        if tok.get('kind') not in {'content', 'stop'}:
            continue
        if normalize_surface(tok.get('surface') or '') not in _NUMBER_SUFFIXES:
            continue
        hyphen, number = tokens[index - 1], tokens[index - 2]
        if (
            hyphen.get('kind') == 'punct' and hyphen.get('surface') in _NUMBER_HYPHENS
            and _NUMBER_RE.match(number.get('surface') or '')
        ):
            _make_function_word(tok)
    return tokens


def build_puzzle_payload(
    *,
    wiki_title: str,
    body_text: str,
    wiki_pageid: int | None = None,
    wiki_revid: int | None = None,
    fetched_at: str | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    """Snapshot the cleaned article and derive tokens with the current splitter.

    ``body_text`` is the source of truth. Tokens are a cache stamped with
    ``splitter_version`` and are rebuilt when that version changes.
    """
    title_tokens = tokenize_text(wiki_title, in_title=True, start_id=0)
    body_tokens = tokenize_text(body_text, in_title=False, start_id=len(title_tokens))
    return {
        'wiki_title': wiki_title,
        'wiki_pageid': wiki_pageid,
        'wiki_revid': wiki_revid,
        'fetched_at': fetched_at,
        'body_text': body_text,
        'title_tokens': title_tokens,
        'body_tokens': body_tokens,
        'truncated': bool(truncated),
        'splitter_version': CENSORLY_SPLITTER_VERSION,
    }


def all_tokens(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return list(payload.get('title_tokens') or []) + list(payload.get('body_tokens') or [])


def content_token_open_at_start(tok: dict[str, Any]) -> bool:
    """Whether a content token is rendered open before any guess."""
    if tok.get('initially_open') is not None:
        return bool(tok.get('initially_open'))
    from games.puzzles.censorly.lexical.semantics import initially_open
    from games.puzzles.censorly.text.flags import open_pronouns_enabled
    return initially_open(str(tok.get('surface') or ''), include_pronouns=open_pronouns_enabled())


def title_content_lemmas(payload: dict[str, Any]) -> set[str]:
    """Hidden title lemmas: opening all of them solves the puzzle.

    Title words that are open from the start (pronouns, numerals) can never be
    guessed, so they neither block the win nor protect related words.
    """
    out: set[str] = set()
    for tok in payload.get('title_tokens') or []:
        if (
            tok.get('kind') == 'content' and tok.get('lemma')
            and not content_token_open_at_start(tok)
        ):
            out.add(tok['lemma'])
    return out


def ordered_title_lemmas(payload: dict[str, Any]) -> list[str]:
    seen: list[str] = []
    for tok in payload.get('title_tokens') or []:
        if tok.get('kind') != 'content':
            continue
        lemma = tok.get('lemma') or ''
        if lemma and lemma not in seen:
            seen.append(lemma)
    return seen


def _strip_token_surface(tok: dict[str, Any]) -> dict[str, Any]:
    surface = tok.get('surface') or ''
    out = tok
    if surface and not surface.isspace():
        plain = strip_combining_marks(surface)
        if plain != surface:
            out = dict(tok)
            out['surface'] = plain
    # Drop noisy endings stored before the allowlist filter.
    ending = (out.get('ending') or '').strip()
    if ending:
        from games.puzzles.censorly.text.normalize import is_hintable_ending
        stem = ''
        try:
            stem_len = int(out.get('stem_length') or 0)
        except (TypeError, ValueError):
            stem_len = 0
        if stem_len > 0:
            stem = 'x' * stem_len
        if not is_hintable_ending(ending, stem=stem):
            if out is tok:
                out = dict(tok)
            out.pop('ending', None)
            out.pop('stem_length', None)
    return out


def _expand_legacy_heading(tok: dict[str, Any], start_id: int) -> list[dict[str, Any]]:
    """Turn one kind=heading blob into break + maskable heading words + break."""
    surface = strip_combining_marks((tok.get('surface') or '').strip())
    if not surface:
        return []
    out: list[dict[str, Any]] = [_heading_break(start_id)]
    tid = start_id + 1
    chunk = _tokenize_chunk(surface, in_title=False, start_id=tid, in_heading=True)
    for tok in chunk:
        tok['heading_level'] = 2
    out.extend(chunk)
    tid = tid + len(chunk)
    out.append(_heading_break(tid))
    return out


def upgrade_puzzle_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize stored puzzles: strip accents, expand legacy heading blobs.

    Ids are reassigned sequentially so expand stays consistent. Callers must not
    persist player state keyed only by old heading token ids (hints on headings
    were never allowed for title lemmas; body heading hints are rare).
    """
    if not isinstance(payload, dict):
        return payload
    changed = False
    new_title: list[dict[str, Any]] = []
    new_body: list[dict[str, Any]] = []
    for key, dest in (('title_tokens', new_title), ('body_tokens', new_body)):
        for tok in payload.get(key) or []:
            if not isinstance(tok, dict):
                continue
            if tok.get('kind') == 'heading':
                dest.extend(_expand_legacy_heading(tok, start_id=0))
                changed = True
                continue
            stripped = _strip_token_surface(tok)
            if stripped is not tok:
                changed = True
            if 'in_heading' not in stripped and stripped.get('kind') != 'heading_break':
                stripped = dict(stripped)
                stripped['in_heading'] = False
            dest.append(stripped)
    if not changed and all(
        'in_heading' in t or t.get('kind') == 'heading_break'
        for t in (payload.get('title_tokens') or []) + (payload.get('body_tokens') or [])
        if isinstance(t, dict)
    ):
        return payload
    # Reassign ids so expand stays unique and sequential.
    tid = 0
    for tok in new_title + new_body:
        tok['id'] = tid
        tid += 1
    out = dict(payload)
    out['title_tokens'] = new_title
    out['body_tokens'] = new_body
    return out


def _join_surfaces(tokens: list[dict[str, Any]]) -> str:
    return ''.join((tok.get('surface') or '') for tok in tokens)


def reconstruct_body_text(tokens: list[dict[str, Any]]) -> str:
    """Rebuild cleaned article text from stored tokens.

    Heading breaks and in_quote runs become the same markers ``tokenize_text``
    reads. Used when an older puzzle saved tokens and not ``body_text``.
    """
    parts: list[str] = []
    index = 0
    total = len(tokens)
    in_quote = False
    while index < total:
        tok = tokens[index]
        if bool(tok.get('in_quote')) != in_quote:
            in_quote = not in_quote
            parts.append(QUOTE_START if in_quote else QUOTE_END)
        if tok.get('kind') == 'heading_break':
            index += 1
            chunk: list[dict[str, Any]] = []
            level = 2
            while index < total and tokens[index].get('kind') != 'heading_break':
                chunk.append(tokens[index])
                try:
                    found = int(tokens[index].get('heading_level') or 0)
                except (TypeError, ValueError):
                    found = 0
                if 2 <= found <= 6:
                    level = found
                index += 1
            name = _join_surfaces(chunk).strip()
            if name:
                parts.append(
                    f'{HEADING_START}{level}{HEADING_LEVEL_SEP}{name}{HEADING_END}'
                )
            if index < total and tokens[index].get('kind') == 'heading_break':
                index += 1
            continue
        parts.append(tok.get('display') or tok.get('surface') or '')
        index += 1
    if in_quote:
        parts.append(QUOTE_END)
    return ''.join(parts)


def _copy_snapshot_extras(source: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    alias = (source.get('source_pool_title') or '').strip()
    if alias:
        fresh['source_pool_title'] = alias
    return fresh


def resolve_puzzle_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return tokens for the current splitter without refetching Wikipedia.

    The cleaned title and body stay as stored. A missing body is rebuilt from
    the saved tokens. A matching ``splitter_version`` keeps the token cache.
    """
    if not isinstance(payload, dict):
        return payload
    if payload.get('title_tokens') is None and not isinstance(payload.get('body_text'), str):
        return payload
    version_ok = payload.get('splitter_version') == CENSORLY_SPLITTER_VERSION
    has_text = isinstance(payload.get('body_text'), str)
    if version_ok and has_text and payload.get('title_tokens') is not None:
        return upgrade_puzzle_payload(payload)
    if has_text:
        title = payload.get('wiki_title') or ''
        body = payload.get('body_text') or ''
        if not version_ok:
            # Older stored extracts may contain raw == heading == text because
            # whitespace cleanup joined the following paragraph to the heading.
            from games.puzzles.censorly.article.wiki import _headings_to_marked

            body = _headings_to_marked(body)
        source = payload
    else:
        source = upgrade_puzzle_payload(payload)
        title = (source.get('wiki_title') or '').strip()
        if not title:
            title = _join_surfaces(source.get('title_tokens') or []).strip()
        body = reconstruct_body_text(source.get('body_tokens') or [])
    fresh = build_puzzle_payload(
        wiki_title=title,
        body_text=body,
        wiki_pageid=source.get('wiki_pageid'),
        wiki_revid=source.get('wiki_revid'),
        fetched_at=source.get('fetched_at'),
        truncated=bool(source.get('truncated')),
    )
    return _copy_snapshot_extras(source, fresh)
