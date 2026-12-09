"""Find Censorly root clusters whose words Wiktionary does not relate.

A cluster is what one Kuznetsova family opens as one: the family's lemmas
of one ``sense:*``, or the bare lemmas of a family (unsplit, or the
remainder of a split one). Its words should share a modern meaning.

The signal is Wiktionary's «Родственные слова» (``wiktionary_related``):
inside each cluster the lemmas are joined by those links, and a cluster
that falls into several components is suspect. The largest component (by
corpus tokens) is the core; every other component with corpus tokens is a
candidate. On the data before 7ca2d144 this found сомнение in
``sense:opinion`` (#10), осколок in ``sense:stab``, мочка in ``sense:lock``
and врасплох on the bare плох; the sweep after it found попытка / опыт,
голубь / голубой, скромный / кромка and чай / отчаяние.

It complements ``sense_audit``, which reads Tikhonov roots inside senses:
that one cannot see a homonymous root the Kuznetsova family itself lists
(моч³ for мочка), nor a family that was never split.

Each candidate carries hints:

``elsewhere``
    the other senses of the same family its related words land in: the
    component probably belongs there (замыкание in ``wander_myk`` links to
    замкнуть in ``lock``).
``homonyms``
    Wiktionary has several entries with different roots for one of its
    lemmas (конёк, мочка, предание).

A missing link is often just a short «Родственные слова» list (перебой in
``sense:beat``), so the review decides. Reviewed components go to
``lexical/data/sense_coherence_reviewed.tsv`` (``family sense lemmas
verdict note``; ``lemmas`` space-separated, verdict ``keep``). A
component sharing a lemma with a reviewed row of its cluster is skipped;
``--all`` shows it again. A split component leaves the cluster, so it
needs no row. Runtime never reads that file.

Two checks keep families from being skipped (``--checks`` lists what they
find; ``test_censorly_lexical`` requires both lists to be empty):

big unsplit families
    a Kuznetsova family of at least ``BIG_FAMILY_LEMMAS`` lemmas and
    ``BIG_FAMILY_TOKENS`` corpus tokens with no sense on any lemma. Split it,
    or record it as one meaning in ``sense_single_families.tsv``
    (``family note``).
cut readings
    a sense reaches every family of its lemma. When the dictionary files a
    lemma under two families and no other lemma of one of them shares the
    sense, that reading opens none of its relatives (выкупать with
    ``sense:bathe`` lost купить; градина lost град). Give the relatives the
    sense, leave the lemma bare, add a second reading, or record the cut as
    intended in ``sense_cut_readings.tsv`` (``lemma family note``).

Usage::

    ../venv/interoves_django/bin/python -m \\
        games.puzzles.censorly.offline.tools.review.sense_coherence \\
        --count 40 --out /tmp/sense_coherence.tsv
    … sense_coherence --family 'лам|лом'      # one family in full
"""
from __future__ import annotations

import argparse
import csv
import gzip
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import django

DATA = Path(__file__).resolve().parents[3] / 'lexical' / 'data'
REVIEWED = DATA / 'sense_coherence_reviewed.tsv'
REVIEWED_COLUMNS = ('family', 'sense', 'lemmas', 'verdict', 'note')
SINGLE_FAMILIES = DATA / 'sense_single_families.tsv'
SINGLE_FAMILIES_COLUMNS = ('family', 'note')
CUT_READINGS = DATA / 'sense_cut_readings.tsv'
CUT_READINGS_COLUMNS = ('lemma', 'family', 'note')
BIG_FAMILY_LEMMAS = 20
BIG_FAMILY_TOKENS = 1000
BARE = '-'


def _fold(word: str) -> str:
    return word.lower().replace('ё', 'е')


@dataclass
class Candidate:
    family: str
    sense: str
    members: list[str]
    freq: int
    core: list[str]
    elsewhere: list[str] = field(default_factory=list)
    homonyms: list[str] = field(default_factory=list)


def components(lemmas, related) -> list[set[str]]:
    """Connected components of ``lemmas`` under ``related`` links inside the set."""
    left, found = set(lemmas), []
    while left:
        start = left.pop()
        component, stack = {start}, [start]
        while stack:
            for other in related.get(stack.pop(), ()):
                if other in left:
                    left.discard(other)
                    component.add(other)
                    stack.append(other)
        found.append(component)
    return found


def split_cluster(lemmas, related, freq) -> tuple[set[str], list[set[str]]]:
    """(core, candidates): components with Wiktionary data, the core first by tokens."""
    parts = [c for c in components(lemmas, related) if any(related.get(w) for w in c)]
    if len(parts) < 2:
        return set(), []
    parts.sort(key=lambda c: (-sum(freq.get(w, 0) for w in c), min(c)))
    return parts[0], parts[1:]


def _frequencies() -> dict[str, int]:
    with gzip.open(DATA / 'corpus_lemma_freq.tsv.gz', 'rt', encoding='utf-8') as stream:
        next(stream)
        found: dict[str, int] = defaultdict(int)
        for line in stream:
            lemma, tokens, *_rest = line.rstrip('\n').split('\t')
            found[_fold(lemma)] += int(tokens)
        return found


def _related() -> dict[str, set[str]]:
    links: dict[str, set[str]] = defaultdict(set)
    with gzip.open(DATA / 'dictionaries' / 'wiktionary_related.tsv.gz', 'rt', encoding='utf-8') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            a, b = _fold(row['lemma']), _fold(row['related'])
            if a != b:
                links[a].add(b)
                links[b].add(a)
    return links


def _homonym_lemmas() -> set[str]:
    """Lemmas with several Wiktionary entries that disagree on the root."""
    roots: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    with gzip.open(DATA / 'dictionaries' / 'wiktionary_morphs.tsv.gz', 'rt', encoding='utf-8') as stream:
        next(stream)
        for line in stream:
            parts = line.rstrip('\n').split('\t')
            if len(parts) < 4:
                continue
            root = tuple(m.rsplit(':', 1)[0] for m in parts[3].split('/') if m.endswith(':ROOT'))
            if root:
                roots[_fold(parts[0])].add(root)
    return {lemma for lemma, found in roots.items() if len(found) > 1}


def load_reviewed() -> dict[tuple[str, str], set[str]]:
    if not REVIEWED.exists():
        return {}
    with open(REVIEWED, encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream, delimiter='\t')
        if tuple(reader.fieldnames or ()) != REVIEWED_COLUMNS:
            raise RuntimeError(f'{REVIEWED.name}: expected columns {REVIEWED_COLUMNS}')
        found: dict[tuple[str, str], set[str]] = defaultdict(set)
        for row in reader:
            found[(row['family'], row['sense'])].update(row['lemmas'].split())
        return found


def clusters() -> dict[tuple[str, str], set[str]]:
    """(family, sense or BARE) → folded lemmas, as the runtime sense tables see them.

    A lemma without a sense whose root ``reviewed_derived_roots.tsv`` sets
    (позвоночник → tikh:позвоноч) has already left its Kuznetsova family. A
    sense lemma with a ``semantic_roots.tsv`` identity sits in the families
    that identity names (заторжествовать → торг²|торж²), not in the
    dictionary's.
    """
    from games.puzzles.censorly.lexical.reviewed import DERIVED_ROOTS
    from games.puzzles.censorly.lexical.sources import KUZNETSOVA
    from games.puzzles.censorly.lexical.splits import ASSIGNMENTS, SEMANTIC_ROOT_ASSIGNMENTS

    rerooted = {_fold(lemma) for lemma in DERIVED_ROOTS.data}
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for lemma, _root, family in KUZNETSOVA.rows():
        lemma = _fold(lemma)
        if lemma in rerooted and lemma not in ASSIGNMENTS:
            continue
        if lemma in ASSIGNMENTS and lemma in SEMANTIC_ROOT_ASSIGNMENTS:
            continue
        for sense in ASSIGNMENTS.get(lemma) or (BARE,):
            found[(family, sense)].add(lemma)
    for lemma, structures in SEMANTIC_ROOT_ASSIGNMENTS.items():
        if lemma not in ASSIGNMENTS:
            continue
        for structure in structures:
            if len(structure) == 1 and structure[0].startswith('fam:'):
                for sense in ASSIGNMENTS[lemma]:
                    found[(structure[0].removeprefix('fam:'), sense)].add(lemma)
    return found


def _read_table(path: Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    with open(path, encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream, delimiter='\t')
        if tuple(reader.fieldnames or ()) != columns:
            raise RuntimeError(f'{path.name}: expected columns {columns}')
        return list(reader)


def load_single_families() -> dict[str, str]:
    """family → note from ``sense_single_families.tsv``."""
    return {row['family']: row['note'] for row in _read_table(SINGLE_FAMILIES, SINGLE_FAMILIES_COLUMNS)}


def load_cut_readings() -> dict[tuple[str, str], str]:
    """(lemma, family) → note from ``sense_cut_readings.tsv``."""
    return {
        (row['lemma'], row['family']): row['note']
        for row in _read_table(CUT_READINGS, CUT_READINGS_COLUMNS)
    }


def sensed_families() -> set[str]:
    return {family for family, sense in clusters() if sense != BARE}


def big_unsplit_families(freq=None) -> dict[str, tuple[int, int]]:
    """family → (lemmas, corpus tokens) for big families with no sense at all."""
    freq = _frequencies() if freq is None else freq
    members: dict[str, set[str]] = defaultdict(set)
    for (family, _sense), lemmas in clusters().items():
        members[family] |= lemmas
    sensed = sensed_families()
    found = {}
    for family, lemmas in members.items():
        tokens = sum(freq.get(w, 0) for w in lemmas)
        if family not in sensed and len(lemmas) >= BIG_FAMILY_LEMMAS and tokens >= BIG_FAMILY_TOKENS:
            found[family] = (len(lemmas), tokens)
    return found


def cut_readings() -> dict[tuple[str, str], str]:
    """(lemma, family) → the lemma's senses, for readings no family relative shares.

    Only senses that take the dictionary family as their root count: a
    ``sense_roots.tsv`` sense and a lemma with an explicit
    ``semantic_roots.tsv`` identity do not reach the families.
    """
    from games.puzzles.censorly.lexical.reviewed import SENSE_ROOTS
    from games.puzzles.censorly.lexical.splits import ASSIGNMENTS, SEMANTIC_ROOT_ASSIGNMENTS

    found = clusters()
    families: dict[str, set[str]] = defaultdict(set)
    members: dict[str, set[str]] = defaultdict(set)
    for (family, _sense), lemmas in found.items():
        members[family] |= lemmas
        for lemma in lemmas:
            families[lemma].add(family)
    rooted = SENSE_ROOTS.data
    cut = {}
    for lemma, senses in ASSIGNMENTS.items():
        if len(families.get(lemma, ())) < 2 or lemma in SEMANTIC_ROOT_ASSIGNMENTS:
            continue
        own = [s for s in senses if s.startswith('sense:') and s not in rooted]
        if not own:
            continue
        for family in families[lemma]:
            if members[family] - {lemma} and all(found[(family, s)] == {lemma} for s in own):
                cut[(lemma, family)] = '|'.join(own)
    return cut


def audit(*, min_freq: int, show_all: bool, families=(), senses=()) -> list[Candidate]:
    freq, related, homonyms = _frequencies(), _related(), _homonym_lemmas()
    reviewed = {} if show_all else load_reviewed()
    found = clusters()
    sense_of: dict[tuple[str, str], set[str]] = defaultdict(set)
    for (family, sense), lemmas in found.items():
        for lemma in lemmas:
            sense_of[(family, lemma)].add(sense)

    def rank(words):
        return sorted(words, key=lambda w: (-freq.get(w, 0), w))

    out = []
    for (family, sense), lemmas in found.items():
        if families and family not in families or senses and sense not in senses:
            continue
        core, parts = split_cluster(lemmas, related, freq)
        for part in parts:
            tokens = sum(freq.get(w, 0) for w in part)
            if tokens < min_freq or part & reviewed.get((family, sense), set()):
                continue
            elsewhere = sorted({
                other for w in part for r in related.get(w, ())
                for other in sense_of.get((family, r), ()) if other != sense
            })
            out.append(Candidate(
                family, sense, rank(part), tokens, rank(core)[:8], elsewhere,
                rank(part & homonyms),
            ))
    out.sort(key=lambda c: (-c.freq, c.family, c.sense, c.members))
    return out


def print_candidate(rank: int, c: Candidate, *, limit: int, stream=sys.stdout) -> None:
    members = ' '.join(c.members[:limit]) + (f' …+{len(c.members) - limit}' if len(c.members) > limit else '')
    hints = []
    if c.elsewhere:
        hints.append('elsewhere=' + ','.join(c.elsewhere))
    if c.homonyms:
        hints.append('homonyms=' + ','.join(c.homonyms))
    print(f'{rank:4d} {c.freq:6d}  {c.family}  {c.sense}', file=stream)
    print(f'        split? {members}', file=stream)
    print(f'        core:  {" ".join(c.core)}' + (f'   [{"; ".join(hints)}]' if hints else ''), file=stream)


def write_tsv(found: list[Candidate], path: Path) -> None:
    with open(path, 'w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow((
            'rank', 'corpus_tokens', 'family', 'sense', 'members', 'core_sample', 'elsewhere', 'homonyms',
        ))
        for rank, c in enumerate(found, 1):
            writer.writerow((
                rank, c.freq, c.family, c.sense, ' '.join(c.members), ' '.join(c.core),
                ','.join(c.elsewhere), ' '.join(c.homonyms),
            ))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--count', type=int, default=30, help='candidates to print (default 30)')
    parser.add_argument('--min-freq', type=int, default=1, help='smallest corpus tokens of a candidate (default 1)')
    parser.add_argument('--limit', type=int, default=10, help='members shown per candidate')
    parser.add_argument('--family', action='append', default=[], help='only these Kuznetsova families')
    parser.add_argument('--sense', action='append', default=[], help=f'only these senses ({BARE} for bare lemmas)')
    parser.add_argument('--all', action='store_true', help='include reviewed components')
    parser.add_argument('--out', type=Path, help='TSV with one row per candidate')
    parser.add_argument('--checks', action='store_true', help='list unreviewed big unsplit families and cut readings')
    args = parser.parse_args(argv)

    if args.checks:
        single = load_single_families()
        for family, (lemmas, tokens) in sorted(big_unsplit_families().items(), key=lambda kv: -kv[1][1]):
            if family not in single:
                print(f'big unsplit\t{family}\t{lemmas} lemmas\t{tokens} tokens')
        reviewed_cuts = load_cut_readings()
        for (lemma, family), senses in sorted(cut_readings().items()):
            if (lemma, family) not in reviewed_cuts:
                print(f'cut reading\t{lemma}\t{family}\t{senses}')
        return

    senses = {s if s == BARE or s.startswith('sense:') else f'sense:{s}' for s in args.sense}
    found = audit(min_freq=args.min_freq, show_all=args.all, families=set(args.family), senses=senses)
    for rank, candidate in enumerate(found[:args.count], 1):
        print_candidate(rank, candidate, limit=args.limit)
    if args.out:
        write_tsv(found, args.out)
    print(
        f'SUMMARY candidates={len(found)} with_elsewhere={sum(1 for c in found if c.elsewhere)} '
        f'with_homonyms={sum(1 for c in found if c.homonyms)} '
        f'clusters={len({(c.family, c.sense) for c in found})}'
    )


if __name__ == '__main__':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'interoves_django.settings')
    django.setup()
    main()
