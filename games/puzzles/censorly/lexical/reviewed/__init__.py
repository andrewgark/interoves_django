"""Our dictionaries: every hand-reviewed table the gameplay matcher reads.

One ``ReviewedTable`` per file under ``lexical/data``. Nothing else in the
matcher opens a data file. Reports, review queues and tool memory that live
next to these files are not listed here and do not affect play.

Still code, not tables (see docs/censorly-matching-refactor-plan.md, Ш9):
proper-name clusters and pair relations in ``lexical/match/proper_names.py``.
"""

from __future__ import annotations

from games.puzzles.censorly.lexical.reviewed.table import (
    AnchorTable,
    ComponentTable,
    CompoundHeadTable,
    GroupTable,
    PairSet,
    ReviewedTable,
    SenseAssignmentTable,
    SenseRootTable,
    SenseRuleTable,
    SpellingSet,
    StructureTable,
)

# ── Question 1: which tokens are open from the start ───────────────────────

# word → never_open | always_open | pronoun_adjective
VISIBILITY = ReviewedTable('visibility.tsv', ('word', 'rule', 'note'))

# ── Question 2: which readings a spelling has ──────────────────────────────

# (surface, lemma, POS) readings that are wrong everywhere.
REJECTED_READINGS = ReviewedTable('rejected_readings.tsv', ('surface', 'lemma', 'pos', 'note'))
# (lemma, POS) → a lemma of its own for a homonym that shares the spelling of
# another part of speech (знать NOUN → знать²). Readings and the tokenizer
# both use it, so senses, roots and the stored lemma keep the two apart.
HOMONYM_LEMMAS = ReviewedTable('homonym_lemmas.tsv', ('lemma', 'pos', 'lemma_as', 'note'))
# (surface, lemma chosen by the tokenizer) → lemmas of that occurrence.
# mode ``filter`` keeps only those of the spelling's readings;
# ``substitute`` reads the occurrence as the lemma itself (есть → быть);
# ``closed`` filters and hides a function-word spelling (в кому).
# ``closed_substitute`` substitutes and hides one (мирным путём → путь).
TARGET_READINGS = ReviewedTable(
    'target_readings.tsv', ('surface', 'article_lemma', 'allowed', 'mode', 'note'),
)
# spelling → the lemma it always reads as (лет → год). A ``capitalized`` row
# applies only to a capitalized spelling, in a guess and in the article (Троя).
FIXED_READINGS = ReviewedTable('fixed_readings.tsv', ('surface', 'lemma', 'capitalized', 'note'))
# label/short spelling → full lemma: stubs (фр), compound halves (юго),
# homographic language labels (кит.).
LABELS = ReviewedTable('labels.tsv', ('label', 'lemma', 'kind', 'note'))
# typed spelling → the only senses it reaches (образом → sense:manner, so
# «образом» does not open «изображение»). Structures without a sense stay.
GUESS_SENSES = ReviewedTable('guess_senses.tsv', ('surface', 'senses', 'note'))

# ── Question 3: which root structures a lemma has ──────────────────────────

# Kuznetsova family → ordered regex rules that split its lemmas into senses
# (first full match wins; ``-`` keeps the lemma on the family). A lemma in
# several ruled families reads every sense they give.
SENSE_RULES = SenseRuleTable('sense_rules.tsv', ('family', 'pattern', 'sense', 'note'))
# lemma → its sense readings; overrides SENSE_RULES (``-``: no sense).
SENSE_ASSIGNMENTS = SenseAssignmentTable('sense_assignments.tsv', ('lemma', 'senses', 'note'))
# lemma → root structures of a sense lemma the dictionaries cannot resolve.
SEMANTIC_ROOTS = StructureTable('semantic_roots.tsv', alternatives=True)
# sense → the root of all its readings, whatever the lemma's own roots
# (families the rootbank splits by spelling: ч, глав/голов).
SENSE_ROOTS = SenseRootTable('sense_roots.tsv', ('sense', 'root', 'note'))
# Tikhonov morph spellings that become their own root (tikh:<morph>).
OPAQUE_ROOTS = SpellingSet('reviewed_opaque_roots.tsv', ('root_spelling', 'note'), 'root_spelling')
# lemma → complete structures written by hand; several rows are alternatives.
DERIVED_ROOTS = StructureTable('reviewed_derived_roots.tsv', alternatives=True)
# lemma → one existing dictionary root the dictionaries failed to authorize.
EXISTING_ROOTS = StructureTable('reviewed_existing_root_assignments.tsv', alternatives=False)
# Tikhonov morph → root id it takes only as a part of a compound (лог → root:logy).
COMPOUND_COMPONENTS = ComponentTable('compound_components.tsv', ('morph', 'root', 'note'))
# (Tikhonov morph, game root) spelling matches that are wrong.
REJECTED_FALLBACK = PairSet('rejected_fallback.tsv', ('morph', 'root', 'reason', 'reviewed_at'))
# digit → cardinal numeral it spells.
DIGIT_CARDINALS = ReviewedTable('digit_cardinals.tsv', ('digit', 'cardinal'))

# Lemmas that copy the structures of another lemma, in application order.
NEGATIONS = AnchorTable(
    'negation_pairs.tsv', ('negated', 'base'),
    source='NEGATION_OF_BASE', replace='bare_subset',
    check=lambda lemma, base: '' if lemma == 'не' + base else f'not a не- pair: {lemma} / {base}',
)
NEST_ANCHORS = AnchorTable(
    'reviewed_nest_anchors.tsv', ('lemma', 'anchor', 'nest', 'note'),
    source='REVIEWED_NEST_ANCHOR', replace='rootless',
)
ADVERB_BASES = AnchorTable(
    'adverb_bases.tsv', ('adverb', 'adjective', 'evidence'),
    source='ADVERB_OF_ADJECTIVE', replace='rootless',
)
HALF_COMPOUNDS = AnchorTable(
    'half_compounds.tsv', ('compound', 'base'),
    source='HALF_COMPOUND', replace='always', allow_empty_anchor=True,
    check=lambda lemma, _base: '' if 'пол' in lemma else f'not a пол- compound: {lemma}',
)

# ── Question 4: which pairs are linked directly ────────────────────────────

# full form → its abbreviations (кг, км). Abbreviations are matched by
# spelling, the full form by lemma. Labels that are ordinary words (кит,
# тур, порт) are not aliases: they read as a language only in label
# position (``labels.tsv``, kind language_label).
ALIASES = ReviewedTable('aliases.tsv', ('full', 'short', 'note'))
# open function word spellings → content lemmas of its root that it opens
# (перед → передний). One way: the content word does not open the function
# word, which stays open from the start.
SERVICE_LINKS = ReviewedTable('service_links.tsv', ('word', 'lemmas', 'note'))
# compound → its meaningful part. A guess that opens the part by root opens
# the article compound (сериал → телесериал, год → ежегодный); never back.
COMPOUND_HEADS = CompoundHeadTable('compound_heads.tsv', ('compound', 'head', 'note'))
# Suppletive and ordinal groups (два/второй, хороший/лучше).
GRAMMAR_GROUPS = GroupTable('grammar_groups.tsv', ('words', 'note'), 'words')

__all__ = [
    'ADVERB_BASES',
    'ALIASES',
    'COMPOUND_COMPONENTS',
    'COMPOUND_HEADS',
    'DERIVED_ROOTS',
    'DIGIT_CARDINALS',
    'EXISTING_ROOTS',
    'FIXED_READINGS',
    'GRAMMAR_GROUPS',
    'GUESS_SENSES',
    'HALF_COMPOUNDS',
    'LABELS',
    'NEGATIONS',
    'NEST_ANCHORS',
    'OPAQUE_ROOTS',
    'REJECTED_FALLBACK',
    'REJECTED_READINGS',
    'SERVICE_LINKS',
    'SEMANTIC_ROOTS',
    'SENSE_ASSIGNMENTS',
    'SENSE_ROOTS',
    'SENSE_RULES',
    'TARGET_READINGS',
    'VISIBILITY',
    'AnchorTable',
    'ReviewedTable',
]
