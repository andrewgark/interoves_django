"""Article context: what the sentence decided about one token.

The tokenizer cannot store a parse tree, so it stores a marker in the token's
``lemma`` (``__censorly_tom_volume__``). Each marker is a ``TokenContext``:
the single description of what that occurrence means to the matcher.

* ``lemmas``: citation lemmas the token reads as («г.» after a year → год).
  A context whose lemma is its own marker («ПО», «Ли») has no expansion: only
  its exact spelling opens it.
* ``readings``: without ``lemmas``, the dictionary readings to keep
  («нем» outside a phrase → нем, немой).
* ``closed``: the token is hidden at the start even if its spelling is a
  function word («Д.» as an initial, «том» as a volume).
* ``exact_opens``: typing the spelling itself opens the token. «в.» (век)
  opens from век, not from the preposition «в».
* ``expands_guess``: in an article that has such a token, a guess spelled
  the same also reads as ``lemmas`` («порт» in an article with «порт.»
  also means португальский). Elsewhere «порт», «кит», «нем» stay ordinary.
* ``settles_guess``: when every token of that spelling is this context, a
  guess spelled the same reads as the context too. Off for a label spelled
  as a frequent word: the guess «пол» stays the floor beside «пол.».
* ``guess_lemmas``: only a guess that reads as one of these lemmas opens
  the token («о нём» opens from он/оно, not from немой). An empty set means
  only the exact spelling opens it (initials: «Д.» opens from «д» alone).
* ``proper_opens``: the reviewed name links still open the token, though
  roots do not (acronym ВОЗ opens from возовский, not from возить).

The tokenizer decides *where* a context applies; this module says *what*
it means. Nothing else in the matcher knows about markers.
"""

from __future__ import annotations

from dataclasses import dataclass

from games.puzzles.censorly.lexical.core import fold

_PREFIX = '__censorly_'
INITIAL_CONTEXT_PREFIX = '__censorly_initial_'
ACRONYM_CONTEXT_PREFIX = '__censorly_acronym_'


@dataclass(frozen=True)
class TokenContext:
    marker: str
    surface: str
    lemmas: tuple[str, ...] = ()
    readings: frozenset[str] | None = None
    closed: bool = True
    exact_opens: bool = True
    expands_guess: bool = False
    settles_guess: bool = True
    guess_lemmas: frozenset[str] | None = None
    # Spellings that open the token even when they are not one of its lemmas
    # («ивуара» opens the «Кот» of «Кот-д'Ивуара»).
    guess_folds: frozenset[str] = frozenset()
    proper_opens: bool = False

    @property
    def exact_only(self) -> bool:
        return self.lemmas == (self.marker,)


def _ctx(name, surface, **kwargs) -> TokenContext:
    marker = f'{_PREFIX}{name}__'
    lemmas = kwargs.pop('lemmas', ())
    if lemmas == 'self':
        lemmas = (marker,)
    return TokenContext(marker, surface, lemmas=lemmas, **kwargs)


NEM_PRONOUN = _ctx(
    'nem_pronoun', 'нем', lemmas=('он', 'оно'), closed=False,
    guess_lemmas=frozenset({'он', 'оно'}),
)
NEM_NONPRONOUN = _ctx('nem_nonpronoun', 'нем', readings=frozenset({'нем', 'немой'}))
NEM_GERMAN = _ctx('nem_german', 'нем', lemmas=('немец',), expands_guess=True)
# «др.-греч.», «др.-рус.»: «древний» in a compound language label. A bare
# «др.» stays «другой» («и др.», «(др. название — …)»).
DR_ANCIENT = _ctx('dr_ancient', 'др', lemmas=('древний',), expands_guess=True)
TOM_VOLUME = _ctx('tom_volume', 'том', readings=frozenset({'том'}))
N_ERA = _ctx('n_era', 'н', lemmas=('наш',))
E_ERA = _ctx('e_era', 'э', lemmas=('эра',))
PO_SOFTWARE = _ctx('po_software', 'по', lemmas='self')
LI_NAME = _ctx('li_name', 'ли', lemmas='self')
YEAR_ABBR = _ctx('year_abbr', 'г', lemmas=('год',))
CITY_ABBR = _ctx('city_abbr', 'г', lemmas=('город',))
# «массой до 150 г.», «0,5 г», «150 г сахара»: grams, not «год» (complaint #571).
GRAM_UNIT = _ctx('gram_unit', 'г', lemmas=('грамм',))
PAGE_ABBR = _ctx('page_abbr', 'стр', lemmas=('страница',))
STREET_ABBR = _ctx('street_abbr', 'ул', lemmas=('улица',))
CENTURY_ABBR = _ctx('century_abbr', 'в', lemmas=('век',), exact_opens=False)
# «5 см» is a unit; «(см. ниже)» is «смотри» and opens only from смотреть,
# not from the сантиметр alias.
CM_UNIT = _ctx('cm_unit', 'см', lemmas=('сантиметр',))
# «36 с», «км/ч», «3 ч 20 мин»: time units after a number or in a unit
# formula. Elsewhere «с» is the preposition, «мин» the plural of «мина».
SECOND_UNIT = _ctx('second_unit', 'с', lemmas=('секунда',))
MINUTE_UNIT = _ctx('minute_unit', 'мин', lemmas=('минута',))
HOUR_UNIT = _ctx('hour_unit', 'ч', lemmas=('час',))
TIME_UNITS = {item.surface: item for item in (SECOND_UNIT, MINUTE_UNIT, HOUR_UNIT)}
# «1 А», «0,6 В», «4 К»: a capital letter after a number is closed as the
# letter (``_close_letter_symbols``); these also open from the unit's name.
AMPERE_UNIT = _ctx('ampere_unit', 'а', lemmas=('ампер',))
VOLT_UNIT = _ctx('volt_unit', 'в', lemmas=('вольт',))
KELVIN_UNIT = _ctx('kelvin_unit', 'к', lemmas=('кельвин',))
LETTER_UNITS = {item.surface: item for item in (AMPERE_UNIT, VOLT_UNIT, KELVIN_UNIT)}
SEE_REF = _ctx('see_ref', 'см', lemmas=('смотреть',), guess_lemmas=frozenset({'смотреть'}))
# «таким образом», «главным образом»: the manner, not the image; only a
# form of образ opens it, so изображение and изображаться do not.
OBRAZ_MANNER = _ctx(
    'obraz_manner', 'образом', lemmas=('образ',), guess_lemmas=frozenset({'образ'}),
)
# «по мере», «по крайней мере», «в какой-то мере»: a degree, not a measure
# you take; only a form of мера opens it, so размер and измерение do not
# (complaint #552, Эльбрус).
MERA_DEGREE = _ctx('mera_degree', 'мере', lemmas=('мера',), guess_lemmas=frozenset({'мера'}))
# «Эта Стрельца (η Sgr)»: the Greek letter, hidden; only «эта» opens it.
ETA_LETTER = _ctx('eta_letter', 'эта', lemmas='self')
# «теле-шоу»: not the noun тело. Visible like any content word.
TELE_PREFIX = _ctx('tele_prefix', 'теле', lemmas='self', closed=False)
# «Кот-д'Ивуар»: the animal «кот» and «далее» must not open the name
# (complaint 264). The marker keeps the fold of the «Ивуар…» token, and
# that spelling opens every piece of the name.
COTE_PREFIX = f'{_PREFIX}cote_'
D_COTE_PREFIX = f'{_PREFIX}d_cote_'


def _language_labels() -> dict[str, TokenContext]:
    from games.puzzles.censorly.lexical.reviewed import LABELS

    return {
        row['label']: _ctx(
            f'{row["label"]}_language', row['label'], lemmas=(row['lemma'],),
            expands_guess=row['kind'] == 'language_label',
            settles_guess=row['kind'] == 'language_label',
        )
        for row in LABELS.data
        if row['kind'] in ('language_label', 'common_word_label')
    }


# Homographic language labels before a gloss: «(кит. 北京)», «от лат. felis».
# A ``common_word_label`` is a label whose spelling is a frequent word
# («пол.» for польский): in label position it still opens from польша, but
# the guess «пол» stays the floor and does not expand to польский.
LANGUAGE_LABELS = _language_labels()

_REGISTRY: dict[str, TokenContext] = {
    item.marker: item
    for item in (
        NEM_PRONOUN, NEM_NONPRONOUN, NEM_GERMAN, DR_ANCIENT, TOM_VOLUME, N_ERA, E_ERA,
        PO_SOFTWARE, LI_NAME, YEAR_ABBR, CITY_ABBR, GRAM_UNIT, PAGE_ABBR, STREET_ABBR,
        CENTURY_ABBR, TELE_PREFIX, CM_UNIT, SEE_REF, ETA_LETTER, OBRAZ_MANNER, MERA_DEGREE,
        *TIME_UNITS.values(), *LETTER_UNITS.values(),
        *LANGUAGE_LABELS.values(),
    )
}


def _name_piece(prefix: str, surface: str, name: str) -> TokenContext:
    folded = fold(name)
    return TokenContext(
        f'{prefix}{folded}__', surface, exact_opens=False,
        guess_lemmas=frozenset(), guess_folds=frozenset({folded}),
    )


def cote_divoire_context(name: str) -> TokenContext:
    """«Кот» in «Кот-д'Ивуар»: closed, opened by the «Ивуар…» spelling."""
    return _name_piece(COTE_PREFIX, 'кот', name)


def d_divoire_context(name: str) -> TokenContext:
    """«д» in «Кот-д'Ивуар»: not «далее», opened by the «Ивуар…» spelling."""
    return _name_piece(D_COTE_PREFIX, 'д', name)


def initial_context(letter: str) -> str:
    """Marker of an initial («Д. В. Григорович»): closed, opened by its letter."""
    return f'{INITIAL_CONTEXT_PREFIX}{letter}__'


def acronym_context(word: str) -> str:
    """Marker of an all-capital acronym spelled like a word («ЛОВ», «ОТО», «ОПЕК»).

    Closed, and opened only by its own spelling: «улов» must not open ЛОВ
    (летучие органические вещества), nor «опека» ОПЕК.
    """
    return f'{ACRONYM_CONTEXT_PREFIX}{word}__'


def context_of(lemma: str) -> TokenContext | None:
    """The context a token lemma names, or ``None`` for an ordinary lemma."""
    if not lemma or not lemma.startswith(_PREFIX):
        return None
    found = _REGISTRY.get(lemma)
    if found is not None:
        return found
    if lemma.startswith(INITIAL_CONTEXT_PREFIX):
        letter = lemma[len(INITIAL_CONTEXT_PREFIX):-2]
        return TokenContext(lemma, fold(letter), guess_lemmas=frozenset())
    if lemma.startswith(ACRONYM_CONTEXT_PREFIX):
        word = lemma[len(ACRONYM_CONTEXT_PREFIX):-2]
        return TokenContext(lemma, fold(word), guess_lemmas=frozenset(), proper_opens=True)
    if lemma.startswith(COTE_PREFIX) and lemma.endswith('__'):
        return _name_piece(COTE_PREFIX, 'кот', lemma[len(COTE_PREFIX):-2])
    if lemma.startswith(D_COTE_PREFIX) and lemma.endswith('__'):
        return _name_piece(D_COTE_PREFIX, 'д', lemma[len(D_COTE_PREFIX):-2])
    return None
