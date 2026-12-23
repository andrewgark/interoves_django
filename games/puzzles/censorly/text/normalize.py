"""Normalize and lemmatize Russian words for Цензурки."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from games.puzzles.core.norm_matcher import get_norm_form

_WORD_RE = re.compile(r'[A-Za-zА-Яа-яЁё0-9]+', re.UNICODE)
_CYRILLIC_WORD_RE = re.compile(r'^[а-я]+$', re.UNICODE)

# Product filter for a tail that grammatical_split already judged inflectional.
_ENDING_RE = re.compile(r'^[a-zа-я]+$', re.UNICODE)


def strip_combining_marks(text: str) -> str:
    """Drop Mn marks (e.g. combining acute) after NFC."""
    return ''.join(
        ch for ch in unicodedata.normalize('NFC', text or '')
        if unicodedata.category(ch) != 'Mn'
    )


def normalize_surface(text: str) -> str:
    """Lowercase, ё→е, strip accents, today's spelling of pre-reform letters (святославъ)."""
    from games.puzzles.censorly.lexical.core import modern_spelling

    s = strip_combining_marks(text or '').strip().lower().replace('ё', 'е').replace('Ё', 'е')
    return modern_spelling(s)


_NAME_GRAMMEMES = frozenset({'Surn', 'Name', 'Patr'})


def _rejected(normalized: str, parse) -> bool:
    """Whether ``rejected_readings.tsv`` rules this parse out (род as родиться)."""
    from games.puzzles.censorly.lexical.deciders.readings import READINGS
    from games.puzzles.censorly.lexical.sources.morphology import pos_of

    return READINGS.is_rejected(normalized, parse.normal_form, pos_of(parse.tag.grammemes))


@lru_cache(maxsize=65536)
def _unrejected_lemma(normalized: str) -> str:
    """The first believable lemma when pymorphy ranks an impossible reading first.

    ``rejected_readings.tsv`` lists readings that never occur (род as a form
    of родиться, нашли as the imperative of наслать, данные as a participle
    of дать). The stored article lemma decides which tokens open together,
    so it must not be one of them. Empty when the first parse stands or no
    other dictionary parse is left; person names are not a fallback.
    """
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    parses = MORPH_ANALYZER.parse(normalized)
    if not parses or not _rejected(normalized, parses[0]):
        return ''
    for parse in parses[1:]:
        if (
            parse.methods_stack
            and type(parse.methods_stack[0][0]).__name__ == 'DictionaryAnalyzer'
            and not parse.tag.grammemes & _NAME_GRAMMEMES
            and not _rejected(normalized, parse)
        ):
            return normalize_surface(parse.normal_form)
    return ''


def lemma_of(word: str) -> str:
    """Lemma via pymorphy3; empty string if input empty.

    A homonym listed in ``homonym_lemmas.tsv`` is stored as its own lemma
    when the parse that gave the lemma has that part of speech (знати →
    знать², знаю → знать).
    """
    lemma = _pymorphy_lemma(word)
    return _homonym_lemma(normalize_surface(word), lemma) if lemma else lemma


def _homonym_lemma(normalized: str, lemma: str) -> str:
    from games.puzzles.censorly.lexical.deciders.readings import READINGS
    from games.puzzles.censorly.lexical.sources.morphology import pos_of
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    if not READINGS.has_homonym(lemma):
        return lemma
    for parse in MORPH_ANALYZER.parse(normalized):
        if normalize_surface(parse.normal_form) == lemma and not _rejected(normalized, parse):
            return READINGS.homonym_lemma(lemma, pos_of(parse.tag.grammemes))
    return lemma


def _pymorphy_lemma(word: str) -> str:
    n = normalize_surface(word)
    if not n:
        return ''
    try:
        folded = _unrejected_lemma(n) or normalize_surface(get_norm_form(n))
        # A word written in lowercase is not a name: «толстой коркой» is
        # толстый, «черновыми» is черновой, whatever pymorphy ranks first.
        plain = strip_combining_marks(word or '').strip()
        if plain and plain == plain.lower() and 'ё' not in plain:
            from games.puzzles.core.norm_matcher import MORPH_ANALYZER

            parses = MORPH_ANALYZER.parse(n)
            if parses and parses[0].tag.grammemes & _NAME_GRAMMEMES:
                common = next((
                    parse for parse in parses
                    if not parse.tag.grammemes & _NAME_GRAMMEMES
                    and parse.methods_stack
                    and type(parse.methods_stack[0][0]).__name__ == 'DictionaryAnalyzer'
                    and not _rejected(n, parse)
                ), None)
                if common is not None:
                    return normalize_surface(common.normal_form)
        # A written ё rules out a lemma the folded spelling picked: «чёрт» is
        # not the genitive plural of черта, «озёр» is not озеры. When the ё
        # spelling can still be that lemma (неё → она), the choice stands.
        lowered = strip_combining_marks(word or '').strip().lower()
        if 'ё' in lowered:
            from games.puzzles.core.norm_matcher import MORPH_ANALYZER

            known = [
                parse for parse in MORPH_ANALYZER.parse(lowered)
                if parse.methods_stack and type(parse.methods_stack[0][0]).__name__ == 'DictionaryAnalyzer'
            ]
            if known and folded not in {normalize_surface(parse.normal_form) for parse in known}:
                return normalize_surface(known[0].normal_form)
        return folded
    except Exception:
        return n


def is_hintable_ending(ending: str, *, stem: str = '') -> bool:
    """True if a grammatical tail is short enough to show inside the mask."""
    e = normalize_surface(ending)
    if not e or len(e) > 8 or not _ENDING_RE.fullmatch(e):
        return False
    if stem:
        s = normalize_surface(stem)
        # Two letters must stay under the bar. The tail may be as long as
        # the stem (нового, является) or longer (кажется).
        if len(s) < 2:
            return False
    return True


def split_stem_ending(surface: str) -> tuple[str, str]:
    """Split a word into (stem, grammatical ending).

    The ending is the inflectional tail from ``grammatical_split``, plus a
    reflexive postfix when the form has one. A zero ending and any tail the
    hint filter rejects come back as ``(normalized_word, '')``.
    """
    from games.puzzles.censorly.text.endings import grammatical_split

    plain = normalize_surface(surface)
    if not plain or '-' in plain or any(ch.isdigit() for ch in plain):
        return plain, ''
    if not _CYRILLIC_WORD_RE.fullmatch(plain):
        return plain, ''
    try:
        stem, ending = grammatical_split(plain)
    except Exception:
        return plain, ''
    if not ending or not is_hintable_ending(ending, stem=stem):
        return plain, ''
    return stem, ending


# CJK compatibility ideographs sit above U+D7FF, so a bare range leaves
# them as punctuation. U+FA11 (﨑) does not decompose: the Miyazaki article
# contrasts it with 崎, and both must stay hidden letters.
_CJK_COMPAT_CHARS = '\uF900-\uFAFF'


# Keep the established Redactle ranges, and include letter characters from
# supplementary Unicode planes (historic and less common scripts).
def _supplementary_letter_ranges() -> str:
    ranges: list[tuple[int, int]] = []
    start = previous = None
    # Letters exist only in planes 1-3 (planes 4-13 are unassigned, 14 holds
    # format/variation marks, 15-16 private use). Scanning all 1.1M code points
    # cost ~1 s of CPU in every fresh web process.
    for codepoint in range(0x10000, 0x40000):
        if unicodedata.category(chr(codepoint)).startswith('L'):
            if start is None:
                start = codepoint
            previous = codepoint
        elif start is not None:
            ranges.append((start, previous))
            start = previous = None
    if start is not None:
        ranges.append((start, previous))
    return ''.join(
        f'\\U{first:08X}' if first == last
        else f'\\U{first:08X}-\\U{last:08X}'
        for first, last in ranges
    )


WORD_CHARS = (
    'A-Za-z0-9_\u00BF-\u1FFF\u2C00-\uD7FF' + _CJK_COMPAT_CHARS + _supplementary_letter_ranges()
)
_WORD_RE = re.compile(f'^[{WORD_CHARS}]+$')


def is_guessable_word(word: str) -> bool:
    """One token in the redactle unicode span. Hyphen and ²/₂ stay outside."""
    n = normalize_surface(word)
    if not n:
        return False
    return bool(_WORD_RE.fullmatch(n))


# Back-compat alias used by older call sites / tests.
def is_cyrillic_word(word: str) -> bool:
    return is_guessable_word(word)
