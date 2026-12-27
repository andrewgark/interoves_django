"""pymorphy3 / OpenCorpora: the readings a spelling can have.

This is the only place in the matcher that calls the morphological
analyzer. It returns dictionary readings as they are; which of them the
game believes is decided by ``deciders.readings``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from games.puzzles.censorly.lexical.core import WORD_CACHE_SIZE, fold
from games.puzzles.censorly.lexical.sources.base import ExternalDictionary

_POS_ORDER = (
    'PREP', 'CONJ', 'PRCL', 'INTJ', 'NPRO', 'PRED', 'NUMR',
    'ADVB', 'COMP', 'GRND', 'PRTF', 'PRTS', 'INFN', 'VERB',
    'ADJF', 'ADJS', 'NOUN',
)
_PERSON_NAME = frozenset({'Name', 'Surn', 'Patr'})
_NAME_KINDS = ('Name', 'Surn', 'Patr')


@dataclass(frozen=True, slots=True)
class Reading:
    """One dictionary parse: lemma, paradigm, coarse part of speech, score.

    ``person_name`` marks a given name, surname or patronymic reading
    (OpenCorpora Name/Surn/Patr), ``name_kind`` which of the three;
    ``place_name`` a toponym (Geox: Ковров).
    ``parenthetical`` marks a parenthetical word (OpenCorpora Prnt: может,
    кажется, скажем).
    """

    lemma: str
    para_id: int
    pos: str
    score: float
    person_name: bool = False
    parenthetical: bool = False
    place_name: bool = False
    name_kind: str = ''


class Morphology(ExternalDictionary):
    name = 'pymorphy'

    def _load(self):
        from games.puzzles.core.norm_matcher import MORPH_ANALYZER

        return MORPH_ANALYZER

    def readings(self, surface: str) -> tuple[Reading, ...]:
        """Dictionary readings in analyzer order, one per (paradigm, lemma, POS).

        Predicted (out-of-dictionary) parses are not readings, except the
        short form of a dictionary adjective whose paradigm lists none:
        «трехдольна» reads as трехдольный when the word has no other reading.
        """
        return _readings(fold(surface))

    def all_lemmas(self, surface: str) -> tuple[str, ...]:
        """Lemmas of every parse, predicted ones included, in analyzer order."""
        return _all_lemmas(fold(surface)) if surface else ()


@lru_cache(maxsize=WORD_CACHE_SIZE)
def _readings(folded: str) -> tuple[Reading, ...]:
    if not folded:
        return ()
    parsed = []
    seen = set()
    for parse in MORPHOLOGY.data.parse(folded):
        if not parse.methods_stack:
            continue
        if type(parse.methods_stack[0][0]).__name__ != 'DictionaryAnalyzer':
            continue
        _word, para_id, _idx = parse.methods_stack[0][1:]
        grams = parse.tag.grammemes
        pos = pos_of(grams)
        lemma = fold(parse.normal_form)
        key = (int(para_id), lemma, pos)
        if key in seen:
            continue
        seen.add(key)
        parsed.append(Reading(
            lemma, int(para_id), pos, float(parse.score),
            person_name=bool(grams & _PERSON_NAME),
            parenthetical='Prnt' in grams,
            place_name='Geox' in grams,
            name_kind=next((kind for kind in _NAME_KINDS if kind in grams), ''),
        ))
    if not parsed:
        parsed.extend(_short_adjective_readings(folded))
    return tuple(parsed)


# A prefixed adjective counts when its dictionary part is this long: трех +
# дольный, not a typo cut into a guessed prefix and алый, ячий, манный.
_MIN_PREFIXED_ADJECTIVE_BASE = 7


def _short_adjective_readings(folded: str) -> list[Reading]:
    """A predicted short adjective (трехдольна) of an adjective the dictionary has."""
    found = []
    for parse in MORPHOLOGY.data.parse(folded):
        if 'ADJS' not in parse.tag.grammemes:
            continue
        lemma = fold(parse.normal_form)
        if lemma == folded or not _dictionary_adjective(lemma):
            continue
        for item in _readings(lemma):
            if item.pos == 'ADJF' and item.lemma == lemma:
                reading = Reading(lemma, item.para_id, 'ADJS', float(parse.score))
                if reading not in found:
                    found.append(reading)
    return found


def _dictionary_adjective(lemma: str) -> bool:
    """A full adjective in the dictionary, or a long dictionary one under a prefix."""
    for parse in MORPHOLOGY.data.parse(lemma):
        if 'ADJF' not in parse.tag.grammemes or fold(parse.normal_form) != lemma:
            continue
        stack = parse.methods_stack
        if not stack or type(stack[0][0]).__name__ != 'DictionaryAnalyzer':
            continue
        if len(stack) == 1 or len(fold(stack[0][1])) >= _MIN_PREFIXED_ADJECTIVE_BASE:
            return True
    return False


@lru_cache(maxsize=WORD_CACHE_SIZE)
def _all_lemmas(folded: str) -> tuple[str, ...]:
    return tuple(fold(parse.normal_form) for parse in MORPHOLOGY.data.parse(folded))


def pos_of(grams) -> str:
    for name in _POS_ORDER:
        if name in grams:
            return name
    return ''


MORPHOLOGY = Morphology()
