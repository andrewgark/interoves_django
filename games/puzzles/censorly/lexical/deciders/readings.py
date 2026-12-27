"""``ReadingSelector``: which dictionary readings the game believes.

Morphology lists every parse of a spelling. A guess has no sentence, so the
selector prefers the reading whose citation form *is* the spelling; an
article token may additionally carry the lemma its sentence chose. Every
reading correction we maintain (``rejected_readings.tsv``,
``homonym_lemmas.tsv``, ``target_readings.tsv``, ``fixed_readings.tsv``,
``labels.tsv``) is applied here and nowhere else; the tokenizer asks
``homonym_lemma`` for the stored lemma.
"""

from __future__ import annotations

from dataclasses import replace
from functools import cached_property, lru_cache

from games.puzzles.censorly.lexical import reviewed
from games.puzzles.censorly.lexical.context import context_of
from games.puzzles.censorly.lexical.core import WORD_CACHE_SIZE, fold
from games.puzzles.censorly.lexical.sources import MORPHOLOGY, Reading

# A lone «е»/«ш» in article text is the letter, never a form of быть or a verb.
_LETTER_NAMES = frozenset({'е', 'ш'})
# Regular first halves of hyphenated compounds: русско-, политико-, немецко-.
# target_readings modes: ``substitute`` and ``closed_substitute`` read the
# occurrence as the listed lemma; ``closed`` and ``closed_substitute`` hide a
# function-word spelling. ``closed_substitute`` serves a spelling whose own
# citation form is the function word, so filtering its readings would drop the
# chosen noun («мирным путём»: the preposition путём hides путь).
_SUBSTITUTE_MODES = ('substitute', 'closed_substitute')
# pymorphy score under which a competing reading of an article word is noise.
UNLIKELY_READING = 0.1
_ADVERBIAL_POS = frozenset({'ADVB', 'PRED', 'COMP', 'PRCL', 'CONJ', 'INTJ'})
_CLOSED_MODES = ('closed', 'closed_substitute')
_COMBINING_SUFFIXES = (('ико', 'ический'), ('ско', 'ский'), ('цко', 'цкий'))
# Any other first half in «-о»: the base it was cut from, in this order.
_LINKING_O_BASES = (('ADJF', ('ый', 'ий', 'ой')), ('NOUN', ('а', 'я')), ('NOUN', ('',)))


# A surname's or town's common homograph counts from this analyzer score:
# атлас (0.5) in атласов, сокол (0.22) in соколов, not бел (0.11) in белов.
_COMMON_UNDER_NAME_SCORE = 0.15
# Endings of a noun that is an adjective's substantivized form (венгерское).
_SUBSTANTIVIZED_ENDINGS = frozenset({'ое', 'ее', 'ая', 'яя', 'ые', 'ие', 'ой', 'ий', 'ый'})
_PLACE_ADJECTIVE_ENDINGS = ('ский', 'цкий')


class ReadingSelector:
    # ── tables ─────────────────────────────────────────────────────────────

    @cached_property
    def _rejected(self) -> frozenset[tuple[str, str, str]]:
        return frozenset(
            (fold(row['surface']), fold(row['lemma']), row['pos'])
            for row in reviewed.REJECTED_READINGS.data
        )

    @cached_property
    def _homonyms(self) -> dict[tuple[str, str], str]:
        found = {}
        for row in reviewed.HOMONYM_LEMMAS.data:
            key = (fold(row['lemma']), row['pos'])
            lemma_as = fold(row['lemma_as'])
            if not lemma_as or lemma_as == key[0] or key in found:
                reviewed.HOMONYM_LEMMAS.fail(f'invalid row: {row}')
            found[key] = lemma_as
        return found

    @cached_property
    def _spellings(self) -> dict[str, str]:
        return {lemma_as: lemma for (lemma, _pos), lemma_as in self._homonyms.items()}

    def homonym_lemma(self, lemma: str, pos: str) -> str:
        """The lemma of its own a (lemma, POS) reading takes (знать NOUN → знать²)."""
        folded = fold(lemma)
        return self._homonyms.get((folded, pos), folded)

    def has_homonym(self, lemma: str) -> bool:
        """Whether some part of speech of this lemma reads as a lemma of its own."""
        return fold(lemma) in self._homonym_spellings

    @cached_property
    def _homonym_spellings(self) -> frozenset[str]:
        return frozenset(lemma for lemma, _pos in self._homonyms)

    def spelling(self, lemma: str) -> str:
        """The citation spelling of a lemma: знать² is written знать."""
        folded = fold(lemma)
        return self._spellings.get(folded, folded)

    @cached_property
    def _target(self) -> dict[tuple[str, str], tuple[tuple[str, ...], str]]:
        found = {}
        for row in reviewed.TARGET_READINGS.data:
            if row['mode'] not in ('filter', *_SUBSTITUTE_MODES, *_CLOSED_MODES):
                reviewed.TARGET_READINGS.fail(f'unknown mode {row["mode"]!r}')
            found[(fold(row['surface']), fold(row['article_lemma']))] = (
                tuple(fold(item) for item in row['allowed'].split()), row['mode'],
            )
        return found

    @cached_property
    def _fixed(self) -> dict[str, tuple[str, bool]]:
        return {
            fold(row['surface']): (fold(row['lemma']), row['capitalized'] == 'yes')
            for row in reviewed.FIXED_READINGS.data
        }

    @cached_property
    def _labels(self) -> dict[str, str]:
        return {
            fold(row['label']): fold(row['lemma'])
            for row in reviewed.LABELS.data
            if row['kind'] in ('stub', 'combining')
        }

    def is_rejected(self, surface: str, lemma: str, pos: str) -> bool:
        """Whether ``rejected_readings.tsv`` rules this reading out."""
        return (fold(surface), fold(lemma), pos) in self._rejected

    # ── context-free readings ──────────────────────────────────────────────

    @lru_cache(maxsize=WORD_CACHE_SIZE)
    def all(self, surface: str) -> tuple[Reading, ...]:
        """Every dictionary reading except reviewed impossible ones.

        A homonym listed in ``homonym_lemmas.tsv`` reads as its own lemma.
        """
        folded = fold(surface)
        found = []
        for item in MORPHOLOGY.readings(surface):
            if (folded, item.lemma, item.pos) in self._rejected:
                continue
            lemma_as = self._homonyms.get((item.lemma, item.pos))
            found.append(replace(item, lemma=lemma_as) if lemma_as else item)
        return tuple(found)

    def _letters(self, surface: str) -> tuple[Reading, ...]:
        found = self.all(surface)
        folded = fold(surface)
        if folded in _LETTER_NAMES:
            return tuple(item for item in found if self.spelling(item.lemma) == folded)
        return found

    @lru_cache(maxsize=WORD_CACHE_SIZE)
    def for_guess(self, surface: str) -> tuple[Reading, ...]:
        """Readings of a typed word, and the readings used for root matching.

        When the spelling is the citation form of some reading, keep only
        those (an «-о» adverb also keeps its short adjective, so близко
        reaches близкий). An adverb or particle that is also a comparative
        keeps the comparative (больше reaches большой, лучше reaches хороший).
        A spelling whose only citation reading is a parenthetical word is a
        frozen form of its source, so it keeps every reading (может reaches
        мочь, словом reaches слово); право, also a noun, does not reach правый.
        A spelling that is the citation form only of a surname or a place
        also keeps its common readings: атласов is the surname Атласов and
        the plural of атлас, ковров the town Ковров and the plural of ковер.
        So does another case of a name of the same kind (Роберта, the name
        Роберта and the genitive of Роберт). A name of another kind stays
        out (the surname Иванов does not reach Иван), and so does a rare
        reading (белов as the plural of the unit бел).
        A substantivized place adjective keeps its adjective: венгерское
        (wine) reaches венгерский. Other substantivized nouns keep their own
        meaning (производная is not производный).
        Otherwise keep every reading (прибыли).
        """
        found = self._letters(surface)
        folded = fold(surface)
        if not folded:
            return found
        citation = tuple(item for item in found if self.spelling(item.lemma) == folded)
        if citation and all(item.parenthetical for item in citation):
            return found
        if citation and all(item.person_name or item.place_name for item in citation):
            kinds = {item.name_kind for item in citation if item.name_kind}
            common = [
                item for item in found
                if item not in citation
                and (not (item.person_name or item.place_name) or item.name_kind in kinds)
            ]
            weight: dict[str, float] = {}
            for item in common:
                weight[item.lemma] = weight.get(item.lemma, 0.0) + item.score
            citation += tuple(
                item for item in common if weight[item.lemma] >= _COMMON_UNDER_NAME_SCORE
            )
        citation += self._substantivized_adjectives(citation, found)
        if any(item.pos in ('ADVB', 'PRCL') for item in citation):
            kept = ('ADJS', 'COMP') if any(item.pos == 'ADVB' for item in citation) else ('COMP',)
            citation += tuple(
                item for item in found
                if item.pos in kept and item not in citation
            )
        return citation or found

    @staticmethod
    def _substantivized_adjectives(citation, found) -> tuple[Reading, ...]:
        """The place adjective of a noun citation form that is its substantivized form.

        «венгерское» (Hungarian wine), «шампанское»: the noun is the
        adjective's own ending, so the guess also reads as the adjective.
        """
        nouns = {item.lemma for item in citation if item.pos == 'NOUN'}
        return tuple(
            item for item in found
            if item.pos == 'ADJF' and item not in citation
            and item.lemma.endswith(_PLACE_ADJECTIVE_ENDINGS)
            and any(
                noun[:-2] == item.lemma[:-2] and noun[-2:] in _SUBSTANTIVIZED_ENDINGS
                for noun in nouns
            )
        )

    @lru_cache(maxsize=WORD_CACHE_SIZE)
    def for_target(self, surface: str) -> tuple[Reading, ...]:
        """Readings of an isolated article token, used for same-lexeme matching.

        A noun citation form beats a homographic participle or short
        adjective, but other noun readings stay (улья: rare noun and genitive
        of улей). A non-noun citation form only drops a competing noun.
        """
        found = self._letters(surface)
        folded = fold(surface)
        if not folded:
            return found
        citation = tuple(item for item in found if self.spelling(item.lemma) == folded)
        if not citation:
            return found
        if any(item.pos == 'NOUN' for item in citation):
            return tuple(
                item for item in found
                if self.spelling(item.lemma) == folded or item.pos == 'NOUN'
            )
        if any(item.pos == 'NOUN' for item in found if self.spelling(item.lemma) != folded):
            return citation
        return found

    # ── what the article or a fixed spelling decides ───────────────────────

    def article_lemmas(self, surface: str, article_lemma: str) -> tuple[str, ...]:
        """Citation lemmas an article context substitutes for the token."""
        context = context_of(article_lemma)
        if context is None:
            found = self._target.get((fold(surface), fold(article_lemma)))
            return found[0] if found and found[1] in _SUBSTITUTE_MODES else ()
        if fold(surface) != context.surface:
            return ()
        return context.lemmas

    def article_filter(
        self, surface: str, article_lemma: str, attested: frozenset[str] = frozenset(),
    ) -> frozenset[str] | None:
        """Lemmas an article occurrence keeps, or ``None`` when unrestricted."""
        context = context_of(article_lemma)
        if context is not None:
            return context.readings if fold(surface) == context.surface else None
        found = self._target.get((fold(surface), fold(article_lemma)))
        if found:
            return frozenset(found[0]) if found[1] not in _SUBSTITUTE_MODES else None
        # The tokenizer already told the homonyms apart: «хотел знать» is
        # the verb and does not take the nobility sense of знать². Only the
        # homonym is dropped; other readings compete as usual («стали» in an
        # article on steel, «статей» as статья next to the noun стать²).
        spelling = self.spelling(article_lemma)
        if self.has_homonym(spelling):
            chosen = fold(article_lemma)
            lemmas = {fold(item.lemma) for item in self.all(surface)}
            if chosen not in lemmas:
                return frozenset({chosen})
            likely = self.likely_lemmas(surface, article_lemma, attested)
            if likely is not None:
                lemmas &= likely
            return frozenset(
                lemma for lemma in lemmas if lemma == chosen or self.spelling(lemma) != spelling
            )
        return None

    def likely_lemmas(
        self, surface: str, article_lemma: str, attested: frozenset[str] = frozenset(),
    ) -> frozenset[str] | None:
        """The tokenizer's lemma and the readings likely enough to compete.

        A reading pymorphy scores below ``UNLIKELY_READING`` does not open an
        article word read otherwise: «ушей» is not ушить, «века» not веко,
        «нашей» not нашить. It stays when the article spells that lemma
        unambiguously elsewhere (``attested``): in an article on steel the
        title «Сталь» keeps сталь for «стали», which the tokenizer reads as
        стать. ``None`` when nothing is dropped.
        """
        chosen = fold(article_lemma)
        best: dict[str, float] = {}
        chosen_pos = set()
        for item in self.all(surface):
            lemma = fold(item.lemma)
            # A short adjective is a predicate the context-blind tokenizer
            # misses («он прав» is not право): it always stays.
            score = 1.0 if item.pos == 'ADJS' else item.score
            best[lemma] = max(best.get(lemma, 0.0), score)
            if lemma == chosen:
                chosen_pos.add(item.pos)
        if chosen not in best:
            return None
        # An adverb or predicative keeps its adjective (примерно → примерный):
        # the adverb rule and the comparatives depend on it.
        if chosen_pos & _ADVERBIAL_POS:
            return None
        kept = frozenset(
            lemma for lemma, score in best.items()
            if lemma == chosen or score >= UNLIKELY_READING or lemma in attested
        )
        return kept if len(kept) < len(best) else None

    def unambiguous_lemma(self, surface: str) -> str:
        """The one lemma every reading of ``surface`` shares, else ''."""
        lemmas = {fold(item.lemma) for item in self.all(surface)}
        return next(iter(lemmas)) if len(lemmas) == 1 else ''

    def closed_in_article(self, surface: str, article_lemma: str) -> bool:
        """Whether the sentence hides a token whose spelling is a function word."""
        context = context_of(article_lemma)
        if context is not None:
            return context.closed
        found = self._target.get((fold(surface), fold(article_lemma)))
        return bool(found and found[1] in _CLOSED_MODES)

    def fixed_lemma(self, surface: str, *, in_article: bool = False) -> str:
        """The lemma a spelling always reads as (лет → год, Трои → троя).

        In the article only capitalized rows apply: the tokenizer already
        chose the lemma of an ordinary word.
        """
        found = self._fixed.get(fold(surface))
        if not found:
            return ''
        lemma, capitalized = found
        if capitalized and not (surface and surface[0].isupper()):
            return ''
        if in_article and not capitalized:
            return ''
        return lemma

    @lru_cache(maxsize=WORD_CACHE_SIZE)
    def label_lemmas(self, surface: str) -> tuple[str, ...]:
        """Full lemma of a label spelling: фр → французский, юго → юг, русско → русский."""
        from games.puzzles.censorly.lexical.deciders.rootbank import ROOT_BANK

        # Labels are written with е; «нём» is the pronoun, not «нем.».
        if 'ё' in (surface or '').lower():
            return ()
        word = fold(surface)
        lemma = self._labels.get(word)
        if lemma:
            return (lemma,)
        for half, full in _COMBINING_SUFFIXES:
            if len(word) > len(half) + 2 and word.endswith(half):
                lemma = word[:-len(half)] + full
                if ROOT_BANK.structures_of(lemma):
                    return (lemma,)
        return self._linking_o_lemmas(word)

    def _linking_o_lemmas(self, word: str) -> tuple[str, ...]:
        """First half of a compound joined by «о»: торгово → торговый, Волго → Волга.

        Only a spelling with no dictionary reading of its own, whose stem
        keeps four letters (сино-, мото- stay unresolved). An adjective wins
        over a noun in -а/-я, which wins over the bare stem (Киево → Киев).
        """
        from games.puzzles.censorly.lexical.deciders.rootbank import ROOT_BANK

        stem = word[:-1]
        if not word.endswith('о') or len(stem) < 4 or self.all(word):
            return ()
        for pos, endings in _LINKING_O_BASES:
            found = tuple(
                lemma for lemma in (stem + ending for ending in endings)
                if ROOT_BANK.structures_of(lemma)
                and any(item.lemma == lemma and item.pos == pos for item in self.all(lemma))
            )
            if found:
                return found
        return ()

    def predicted_lemma_in(self, surface: str, lemmas) -> str:
        """First analyzer lemma, predicted parses included, that is in ``lemmas``."""
        for lemma in MORPHOLOGY.all_lemmas(surface):
            if lemma in lemmas:
                return lemma
        return ''


READINGS = ReadingSelector()
