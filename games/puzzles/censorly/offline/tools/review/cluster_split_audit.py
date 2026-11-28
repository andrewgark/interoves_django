"""Words a proper-name cluster would cut off from their root family.

A cluster in ``lexical/match/proper_names.py`` replaces the root of every
member with the cluster root (``root:proper_*``). A word that shared the
member's old root but is not in the cluster then stops matching it: when
тибетский joined Тибет, тибетка stayed on tikh:тибет and no longer opened
тибетский.

This tool builds the root bank with the clusters switched off, takes each
member's own single-root structure and lists the other words that have
exactly that structure and sit in no cluster. Pull them into the cluster, or
record a deliberate split in ``data/proper_cluster_splits.tsv`` (``root``,
``lemma``, ``note``; lemma ``*`` accepts the whole root family, as толстый
stays apart from Толстой). Compounds (южнокорейский: юг + корей) are not listed:
they open only with their full structure anyway. Members already carrying a
sense (ганский is a sense of fam:ган|гн|гон) are skipped: the sense split is
reviewed elsewhere.

    ../venv/interoves_django/bin/python -m \\
        games.puzzles.censorly.offline.tools.review.cluster_split_audit [--all]

Exit status is 1 when an unreviewed split remains; ``--all`` also prints the
reviewed ones. Takes about 15 s (one bank build).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parents[3] / 'lexical' / 'data'
REVIEWED = DATA / 'proper_cluster_splits.tsv'
# splits.py keeps these clusters on their dictionary family root.
_KEEP_ROOT = {'sense:russian', 'sense:german'}


def reviewed_splits() -> set[tuple[str, str]]:
    with REVIEWED.open(encoding='utf-8', newline='') as stream:
        return {
            (row['root'], row['lemma'])
            for row in csv.DictReader(stream, delimiter='\t')
        }


def find_splits() -> list[tuple[str, str, str, str]]:
    """``(cluster, member, root, cut_off_lemma)`` rows, sorted."""
    from games.puzzles.censorly.lexical.match import proper_names

    clusters = proper_names.CLUSTERS
    # Switch the clusters off before the sense tables and the bank import
    # them; the bank then shows each member's own dictionary root.
    proper_names.CLUSTERS = ()
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'interoves_django.settings')
    import django

    django.setup()
    from games.puzzles.censorly.lexical.deciders.rootbank import RootBank

    structures = RootBank().build(record=False).structures
    clustered = {lemma for _name, lemmas in clusters for lemma in lemmas}
    paired = {lemma for pair in proper_names.PAIR_RELATIONS for lemma in pair}

    by_root = defaultdict(set)
    for lemma, options in structures.items():
        for structure in options:
            if len(structure) == 1 and not structure[0].startswith('sense:'):
                by_root[structure[0]].add(lemma)

    rows = set()
    for name, lemmas in clusters:
        if name in _KEEP_ROOT:
            continue
        for member in lemmas:
            for structure in structures.get(member, ()):
                if len(structure) != 1 or structure[0].startswith('sense:'):
                    continue
                root = structure[0]
                for other in by_root[root] - clustered - paired:
                    rows.add((name, member, root, other))
    return sorted(_still_split(rows))


_LIVE_STRUCTURES = """
import json, os, sys
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'interoves_django.settings')
import django
django.setup()
from games.puzzles.censorly.lexical.match.rootbank import structures_of
print(json.dumps({w: structures_of(w) for w in json.load(sys.stdin)}))
"""


def _still_split(rows):
    """Keep the rows whose two words share no root in the live bank.

    Anchored words (тибетски, неякутский) follow their base there, so the
    cluster takes them along.
    """
    words = sorted({word for row in rows for word in (row[1], row[3])})
    if not words:
        return rows
    done = subprocess.run(
        [sys.executable, '-c', _LIVE_STRUCTURES],
        input=json.dumps(words), capture_output=True, text=True, check=True,
        cwd=Path(__file__).resolve().parents[6],
    )
    live = json.loads(done.stdout.strip().splitlines()[-1])

    def roots(word):
        return {
            part for structure in live.get(word, ())
            for part in structure if not part.startswith('sense:')
        }

    return [row for row in rows if not roots(row[1]) & roots(row[3])]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--all', action='store_true', help='also print reviewed splits')
    args = parser.parse_args()
    accepted = reviewed_splits()
    open_count = 0
    seen = set()
    for name, member, root, other in find_splits():
        if (root, other) in seen:
            continue
        seen.add((root, other))
        known = (root, other) in accepted or (root, '*') in accepted
        open_count += not known
        if args.all or not known:
            mark = 'reviewed' if known else 'SPLIT'
            print(f'{mark}\t{name}\t{member}\t{root}\t{other}')
    print(f'SUMMARY unreviewed={open_count}', file=sys.stderr)
    return 1 if open_count else 0


if __name__ == '__main__':
    sys.exit(main())
