"""Audit one Censorly article before players see it.

Of complaints #340-#452, these classes can be found from the article alone,
before publication:

* ``root``: a word opens an article word through a shared historical root
  while the modern meanings differ (мнение → сомнение, взрыв → обрыв).
  Every guess (what players typed, or frequent corpus lemmas) is tried
  against the article's own index, the way gameplay does. ``--jev-root``
  asks Jev whether each pair is one modern meaning; the prompt is not yet
  chosen, so this list is advisory.
* ``reading``: an article form has a second dictionary reading, so a guess
  for that reading opens every token of the stored lemma (берегу is also
  беречь, so оберег opened all of берег; дев is also деть). Exact, no Jev.
* ``rootless``: hidden words that have no root, so only their own lexeme
  opens them (Проппа, Волго-, физикохимик, Microsoft). For each, words
  that look like it are proposed: same word with another ending, a part of
  a compound, a transliteration, a Wiktionary relative. ``--jev-rootless``
  asks Jev, in one call per word, which of them should open it.

Jev answers are cached in ``var/censorly_audit`` and never asked twice.
Read-only. Examples::

    python -m games.puzzles.censorly.offline.tools.review.article_audit --article-title "Русалка"
    python -m ...article_audit --task-number 70 --jev-rootless --out /tmp/audit
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import os
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'interoves_django.settings')
import django
from django.apps import apps

if not apps.ready:
    django.setup()

from games.ops.reports.jev import (  # noqa: E402
    JEV_MODEL,
    JEV_USD_PER_INPUT,
    JevUnavailable,
    digest as _digest,
    jev as _jev,
    jev_key as _jev_key,
)
from games.puzzles.censorly.lexical.core import fold  # noqa: E402
from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER, ArticleIndex  # noqa: E402
from games.puzzles.censorly.offline.corpus import load_corpus  # noqa: E402
from games.puzzles.censorly.text.flags import open_pronouns_enabled  # noqa: E402
from games.puzzles.censorly.text.normalize import lemma_of  # noqa: E402
from games.puzzles.censorly.text.tokenize import (  # noqa: E402
    all_tokens,
    build_puzzle_payload,
    content_token_open_at_start,
)

ROOT = Path(__file__).resolve().parents[6]
VAR = ROOT / 'var' / 'censorly_audit'
ROOT_CACHE = VAR / 'jev_root.tsv'
ROOTLESS_CACHE = VAR / 'jev_rootless.tsv'
LEMMA_CACHE = VAR / 'jev_lemma.tsv'
# Exported from production attempts; not committed (players' own words).
PLAYER_GUESSES = VAR / 'player_guesses.tsv'
WIKTIONARY = ROOT / 'games/puzzles/censorly/lexical/data/dictionaries/wiktionary_related.tsv.gz'

# Root pairs are asked without context, so one answer serves every article.
# Prompt C2bx, chosen 2026-12-11 on 888 good and 188 bad root-opened pairs
# (correctness_*.tsv and fixed complaints): AUC 0.89; at 2% false alarms it
# catches a third of the bad pairs, at 10% two thirds. The S1 question with
# the article fragment scored AUC 0.78 on the same set. The examples are not
# in that set.
ROOT_PROMPT = 'C2bx'
ROOT_INSTRUCTIONS = 'Как связаны эти два слова для обычного современного носителя языка?'
ROOT_CRITERIA = {
    'same': 'То же слово: другая форма, часть речи или вид глагола того же значения.',
    'derived': 'Прямое производное с тем же значением (сварка → сварщик, бой → боевой, вред → вредить).',
    'related': 'Родственное слово, близость значений узнаётся без словаря (дать → подарок, нести → ноша, жечь → ожог).',
    'shifted': (
        'Общий корень есть, но значение ушло, связь видна только историку '
        '(зарядить → снаряд, звать → призвание, ключ → заключение).'
    ),
    'unrelated': 'Не связаны, только похожие буквы.',
}
ROOT_CLOSE = ('shifted', 'unrelated')
# p(shifted) + p(unrelated) at which 2% of the good pairs are flagged.
ROOT_FLAG = 0.58
ROOTLESS_PROMPT = 'L1'
ROOTLESS_CRITERIA = {
    'open': (
        'Да: то же слово (другая форма, написание, транслитерация) или та же часть '
        'составного слова в том же значении.'
    ),
    'close': 'Нет: просто похожие буквы или другое значение.',
}
# Jev's confidence is |p(open) - p(close)|: below this an «open» is a coin toss.
OPEN_CONFIDENCE = 0.5
WINDOW = 12
CANDIDATES_PER_WORD = 12
# Sources of a rootless word's candidates, most telling first.
SOURCES = ('wiktionary', 'base', 'translit', 'part', 'ending')
# Case endings cut off an unknown name to guess its base form (Проппа → Пропп).
CASE_ENDINGS = ('ами', 'ями', 'ов', 'ев', 'ом', 'ем', 'ой', 'ей', 'ах', 'ях', 'ам', 'ям',
                'а', 'я', 'у', 'ю', 'е', 'и', 'ы', 'о')
BASE_ENDINGS = ('', 'а', 'я', 'о', 'ь', 'ий', 'ый', 'ой')


@dataclass
class Entry:
    surface: str
    lemma: str
    count: int = 0
    in_title: bool = False
    first_id: int = 0
    # Written lowercase somewhere in the article: not a name.
    lowercase: bool = False
    # Applied meaning, when every token of this entry agrees. Empty keeps all senses.
    sense: str = ''
    base: str = ''


@dataclass
class Audit:
    title: str
    tokens: int = 0
    guesses: int = 0
    root: list[dict] = field(default_factory=list)
    reading: list[dict] = field(default_factory=list)
    rootless: list[dict] = field(default_factory=list)
    lemma: list[dict] = field(default_factory=list)
    jev_calls: int = 0
    jev_usd: float = 0.0
    seconds: float = 0.0
    # What the run left undone (a Jev budget cap, failed calls).
    notes: list[str] = field(default_factory=list)


def load_payload(*, article_title: str = '', task_number: str = '', text_file: str = '') -> dict:
    if task_number:
        from games.models import Game
        from games.puzzles.censorly.ids import CENSORLY_GAME_ID, CENSORLY_TAGS_KEY
        from games.puzzles.censorly.play import get_task_for_number
        from games.puzzles.censorly.text.tokenize import resolve_puzzle_payload

        _link, task = get_task_for_number(Game.objects.get(pk=CENSORLY_GAME_ID), task_number)
        payload = (task.tags or {}).get(CENSORLY_TAGS_KEY)
        if not isinstance(payload, dict):
            raise SystemExit(f'Censorly task {task_number} has no saved puzzle payload')
        return resolve_puzzle_payload(payload)
    if text_file:
        path = Path(text_file)
        return build_puzzle_payload(wiki_title=path.stem, body_text=path.read_text(encoding='utf-8'))
    from games.puzzles.censorly.article.wiki import fetch_article

    article = fetch_article(article_title)
    return build_puzzle_payload(
        wiki_title=article.title, body_text=article.extract,
        wiki_pageid=article.pageid, wiki_revid=article.revid,
    )


def _entries(payload: dict) -> tuple[dict[tuple[str, str], Entry], list[dict]]:
    tokens = all_tokens(payload)
    title_ids = {int(tok['id']) for tok in payload.get('title_tokens') or ()}
    entries: dict[tuple[str, str], Entry] = {}
    for tok in tokens:
        if tok.get('kind') != 'content' or content_token_open_at_start(tok):
            continue
        surface, lemma = fold(tok.get('surface') or ''), fold(tok.get('lemma') or '')
        if not surface or not lemma:
            continue
        sense = tok.get('sense') or ''
        base = tok.get('base_lemma') or ''
        entry = entries.setdefault((surface, lemma), Entry(surface, lemma, first_id=int(tok['id'])))
        if entry.count == 0:
            entry.sense, entry.base = sense, base
        elif entry.sense != sense or entry.base != base:
            entry.sense, entry.base = '', ''
        entry.count += 1
        entry.in_title = entry.in_title or int(tok['id']) in title_ids
        raw = tok.get('display') or tok.get('surface') or ''
        entry.lowercase = entry.lowercase or raw[:1].islower()
    return entries, tokens


def context(tokens: list[dict], token_id: int) -> str:
    """The sentence piece around a token, the token underlined for the judge."""
    at = next((i for i, tok in enumerate(tokens) if int(tok.get('id', -1)) == token_id), None)
    if at is None:
        return ''
    words, i, out = 0, at, []
    while i > 0 and words < WINDOW:
        i -= 1
        if tokens[i].get('kind') in ('content', 'stop'):
            words += 1
    start = i
    words, j = 0, at
    while j < len(tokens) - 1 and words < WINDOW:
        j += 1
        if tokens[j].get('kind') in ('content', 'stop'):
            words += 1
    for k in range(start, j + 1):
        text = tokens[k].get('display') or tokens[k].get('surface') or tokens[k].get('text') or ''
        out.append(f'__{text}__' if k == at else text)
    return ''.join(out).strip()


# ── guesses and the vocabulary ─────────────────────────────────────────────


def corpus_guesses(top: int) -> dict[str, int]:
    """The most frequent corpus lemmas, weighted by their corpus tokens."""
    return dict(load_corpus().tokens.most_common(top))


def player_guesses(path: Path, *, min_attempts: int) -> dict[str, int]:
    """What players typed (``guess<TAB>attempts``): forms and rare words too."""
    out: dict[str, int] = {}
    with path.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            guess, attempts = fold(row['guess'].strip()), int(row['attempts'] or 0)
            if guess and attempts >= min_attempts:
                out[guess] = out.get(guess, 0) + attempts
    return out


_LATIN_TO_CYRILLIC = (
    ('shch', 'щ'), ('sch', 'щ'), ('sh', 'ш'), ('ch', 'ч'), ('zh', 'ж'), ('kh', 'х'), ('ts', 'ц'),
    ('yu', 'ю'), ('ya', 'я'), ('yo', 'ё'), ('ye', 'е'), ('ck', 'к'), ('ph', 'ф'), ('th', 'т'),
    ('oo', 'у'), ('ee', 'и'), ('w', 'в'), ('x', 'кс'), ('q', 'к'),
    ('a', 'а'), ('b', 'б'), ('c', 'к'), ('d', 'д'), ('e', 'е'), ('f', 'ф'), ('g', 'г'), ('h', 'х'),
    ('i', 'и'), ('j', 'дж'), ('k', 'к'), ('l', 'л'), ('m', 'м'), ('n', 'н'), ('o', 'о'), ('p', 'п'),
    ('r', 'р'), ('s', 'с'), ('t', 'т'), ('u', 'у'), ('v', 'в'), ('y', 'й'), ('z', 'з'),
)
_CYRILLIC_TO_LATIN = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e', 'ж': 'zh', 'з': 'z',
    'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r',
    'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh',
    'щ': 'shch', 'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
}


def transliterate(word: str) -> str:
    """Latin to Cyrillic or Cyrillic to Latin, roughly as a player would spell it."""
    if any('a' <= ch <= 'z' for ch in word):
        out, i = [], 0
        while i < len(word):
            for latin, cyrillic in _LATIN_TO_CYRILLIC:
                if word.startswith(latin, i):
                    out.append(cyrillic)
                    i += len(latin)
                    break
            else:
                out.append(word[i])
                i += 1
        return ''.join(out)
    return ''.join(_CYRILLIC_TO_LATIN.get(ch, ch) for ch in word)


def edit_distance(left: str, right: str, cap: int = 3) -> int:
    """Levenshtein distance, giving up past ``cap``."""
    if abs(len(left) - len(right)) > cap:
        return cap + 1
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        if min(current) > cap:
            return cap + 1
        previous = current
    return previous[-1]


def common_prefix(left: str, right: str) -> int:
    n = 0
    while n < min(len(left), len(right)) and left[n] == right[n]:
        n += 1
    return n


def stem(word: str) -> str:
    """The word without a short ending, for finding it inside a compound."""
    if len(word) > 6:
        return word[:-2]
    if len(word) > 5:
        return word[:-1]
    return word


def differs_in_ending(left: str, right: str) -> bool:
    """Пропп/Проппа, Волга/Волго, Шань/Шане: the same word, another ending."""
    return (
        left != right and min(len(left), len(right)) >= 4
        and common_prefix(left, right) >= max(len(left), len(right)) - 2
    )


class Vocabulary:
    """Words a player might type, indexed for spelling neighbours."""

    def __init__(self, weights: dict[str, int]):
        self.weights = weights
        self.by_prefix: dict[str, list[str]] = defaultdict(list)
        # By first letter, for transliterations, whose middle drifts (microsoft, майкрософт).
        self.by_initial: dict[str, list[str]] = defaultdict(list)
        self.by_stem: dict[str, set[str]] = defaultdict(set)
        for word in weights:
            if len(word) >= 3:
                self.by_prefix[word[:3]].append(word)
            if len(word) >= 4:
                self.by_initial[word[0]].append(word)
            part = stem(word)
            if len(part) >= 5:
                self.by_stem[part].add(word)

    def ending_neighbours(self, form: str) -> set[str]:
        return {word for word in self.by_prefix.get(form[:3], ()) if differs_in_ending(word, form)}

    def parts(self, form: str) -> set[str]:
        """Shorter words whose stem is inside ``form`` (физик, химик in физикохимик)."""
        out: set[str] = set()
        for i in range(len(form)):
            for j in range(i + 5, len(form) + 1):
                out |= {word for word in self.by_stem.get(form[i:j], ()) if len(word) < len(form)}
        return out

    def base_forms(self, form: str) -> set[str]:
        """The form with its case ending cut off: always the bare stem, other endings if known."""
        out: set[str] = set()
        for ending in CASE_ENDINGS:
            if form.endswith(ending) and len(form) - len(ending) >= 4:
                bare = form[: -len(ending)]
                out.add(bare)
                out |= {bare + other for other in BASE_ENDINGS[1:] if bare + other in self.weights}
        return out - {form}

    def transliterations(self, form: str) -> set[str]:
        other = transliterate(form)
        if len(other) < 4 or other == form:
            return set()
        # The rough spelling is seldom exact: microsoft → микрософт, not майкрософт.
        cap = max(1, len(other) // 4)
        return {
            word for word in self.by_initial.get(other[0], ())
            if abs(len(word) - len(other)) <= cap and edit_distance(word, other, cap) <= cap
        }


@lru_cache(maxsize=1)
def _wiktionary() -> dict[str, frozenset[str]]:
    related: dict[str, set[str]] = defaultdict(set)
    if WIKTIONARY.is_file():
        with gzip.open(WIKTIONARY, 'rt', encoding='utf-8') as stream:
            for row in csv.DictReader(stream, delimiter='\t'):
                a, b = fold(row['lemma']), fold(row['related'])
                if a != b:
                    related[a].add(b)
                    related[b].add(a)
    return {key: frozenset(value) for key, value in related.items()}


def _known(word: str) -> bool:
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    return MORPH_ANALYZER.word_is_known(word)


def vocabulary(typed: dict[str, int] | None = None) -> Vocabulary:
    """Corpus lemmas plus what players typed (folded guess → attempts), without one-off typos."""
    weights: dict[str, int] = {}
    for lemma, tokens in load_corpus().tokens.items():
        word = fold(lemma)
        if word.isalpha():
            weights[word] = weights.get(word, 0) + tokens
    for word, attempts in (typed or {}).items():
        if not word.isalpha():
            continue
        if word in weights or attempts >= 3 or _known(word):
            weights[word] = weights.get(word, 0) + attempts
    return Vocabulary(weights)


# ── the sweep ──────────────────────────────────────────────────────────────


def sweep(payload: dict, *, guesses: dict[str, int], vocab: Vocabulary | None = None) -> Audit:
    """Try every guess against the article index, as gameplay does."""
    started = time.monotonic()
    entries, tokens = _entries(payload)
    keys = tuple(sorted(entries))
    include_pronouns = open_pronouns_enabled()
    index = ArticleIndex(
        tuple((*key, entries[key].sense, entries[key].base) for key in keys),
        include_pronouns=include_pronouns,
    )
    audit = Audit(title=payload.get('wiki_title') or '', tokens=sum(e.count for e in entries.values()))
    lemma_count: Counter = Counter()
    lemma_title: set[str] = set()
    first_entry: dict[str, Entry] = {}
    for entry in entries.values():
        lemma_count[entry.lemma] += entry.count
        if entry.in_title:
            lemma_title.add(entry.lemma)
        first_entry.setdefault(entry.lemma, entry)

    weight = guesses
    audit.guesses = len(guesses)
    root_pairs: dict[tuple[str, str], set[str]] = defaultdict(set)
    shared_by_pair: dict[tuple[str, str], str] = {}
    # A form with a second reading opens every token of its stored lemma:
    # «берегу» is also беречь, so оберег opened all of берег. Such a guess
    # opens the form but not the stored lemma read on its own.
    plain: dict[str, object] = {}
    plain_readings: dict[str, object] = {}
    reading_by_pair: dict[tuple[str, str], str] = {}
    leaks: dict[tuple[str, str], set[str]] = defaultdict(set)
    surfaces_of: dict[str, set[str]] = defaultdict(set)
    for surface, lemma in keys:
        surfaces_of[lemma].add(surface)
    for guess in guesses:
        word = ANALYZER.guess(guess, include_pronouns=include_pronouns)
        opened_surfaces: dict[str, set[str]] = defaultdict(set)
        candidates = []
        for target_id in index.candidate_ids(word):
            surface, lemma = keys[target_id]
            reason = MATCHER.relation(word, index.words[target_id])
            if reason:
                opened_surfaces[lemma].add(surface)
                candidates.append((target_id, surface, lemma, reason))
        for target_id, surface, lemma, reason in candidates:
            if lemma == fold(guess) or lemma.startswith('__'):
                continue
            # Harmless when the guess opens every form of the lemma anyway.
            hidden_rest = surfaces_of[lemma] - opened_surfaces[lemma]
            if surface != lemma and hidden_rest:
                if lemma not in plain:
                    plain[lemma] = ANALYZER.target(
                        lemma, article_lemma=lemma, include_pronouns=include_pronouns,
                    )
                if not MATCHER.relation(word, plain[lemma]):
                    leaks[(surface, lemma)].add(fold(guess))
                    continue
            if reason == 'root':
                root_pairs[(fold(guess), lemma)].add(surface)
                if (fold(guess), lemma) not in shared_by_pair:
                    shared_by_pair[(fold(guess), lemma)] = ' '.join(sorted(
                        '+'.join(item) for item in word.roots & index.words[target_id].roots
                    ))
                    reading_by_pair[(fold(guess), lemma)] = matched_reading(
                        word, index.words[target_id], lemma, plain_readings, include_pronouns,
                    )

    # One row per lemma pair: «берегу», «берега» as guesses ask one question.
    grouped: dict[tuple[str, str], dict] = {}
    for (guess, lemma), surfaces in root_pairs.items():
        guess_lemma = fold(lemma_of(guess)) or guess
        row = grouped.get((guess_lemma, lemma))
        if row is None:
            row = grouped[(guess_lemma, lemma)] = {
                'guess': guess_lemma,
                'forms': set(),
                'target': lemma,
                # What Jev is asked about: the stored lemma, or the meaning the
                # lemma check reads in the sentence (``apply_meanings``).
                'reading': lemma,
                # The reading the guess opened by: часто opens «чащу» (чаща) as
                # частить. Shown, but not asked about: the sentence means чаща.
                'via': reading_by_pair.get((guess, lemma), lemma),
                'shared': shared_by_pair.get((guess, lemma), ''),
                'cause': root_cause(shared_by_pair.get((guess, lemma), '')),
                'surfaces': set(),
                'guess_weight': 0,
                'target_count': lemma_count[lemma],
                'title': int(lemma in lemma_title),
                'context': context(tokens, first_entry[lemma].first_id),
                'verdict': '',
                'p_close': '',
            }
        row['forms'].add(guess)
        row['surfaces'] |= surfaces
        row['guess_weight'] += weight.get(guess, 0)
    for row in grouped.values():
        row['forms'] = ' '.join(sorted(row['forms'], key=lambda g: -weight.get(g, 0)))
        row['surfaces'] = ' '.join(sorted(row['surfaces']))
        audit.root.append(row)
    audit.root.sort(key=lambda row: (-row['title'], -row['guess_weight'], row['guess'], row['target']))

    for (surface, lemma), opened in leaks.items():
        entry = entries[(surface, lemma)]
        ranked = sorted(opened, key=lambda g: -weight.get(g, 0))
        audit.reading.append({
            'surface': surface,
            'lemma': lemma,
            'guesses': ' '.join(ranked[:8]),
            'guess_count': len(ranked),
            'top_guess_weight': weight.get(ranked[0], 0),
            'lemma_count': lemma_count[lemma],
            # The whole lemma opens: a title lemma opens the title even from the body.
            'title': int(lemma in lemma_title),
            'context': context(tokens, entry.first_id),
        })
    audit.reading.sort(key=lambda row: (-row['title'], -row['top_guess_weight']))

    audit.lemma = ambiguous_lemmas(
        keys=keys, index=index, entries=entries, tokens=tokens, lemma_count=lemma_count,
    )
    if vocab is not None:
        audit.rootless = rootless_words(
            keys=keys, index=index, entries=entries, tokens=tokens, vocab=vocab,
            lemma_count=lemma_count, lemma_title=lemma_title, include_pronouns=include_pronouns,
        )
    audit.seconds = time.monotonic() - started
    return audit


def matched_reading(word, target, stored: str, plain: dict, include_pronouns: bool) -> str:
    """The target reading that ``word`` opens: the stored lemma when it does."""
    lemmas = sorted({fold(lemma) for _para, lemma in target.lexemes})
    if len(lemmas) < 2 or stored not in lemmas:
        return stored
    hits = []
    for lemma in lemmas:
        if lemma not in plain:
            plain[lemma] = ANALYZER.target(lemma, article_lemma=lemma, include_pronouns=include_pronouns)
        if MATCHER.relation(word, plain[lemma]):
            if lemma == stored:
                return stored
            hits.append(lemma)
    return hits[0] if hits else stored


def root_cause(shared: str) -> str:
    """The dictionary entry a root pair goes through: its sense, else its family."""
    items = shared.split()
    if not items:
        return ''
    senses = sorted({part for item in items for part in item.split('+') if part.startswith('sense:')})
    if senses:
        return senses[0]
    return items[0].split('+')[0]


def ambiguous_lemmas(*, keys, index, entries, tokens, lemma_count) -> list[dict]:
    """Hidden forms the dictionary reads several ways: is the stored lemma the one the sentence means?"""
    rows = []
    for target_id, (surface, lemma) in enumerate(keys):
        if lemma.startswith('__') or not any('а' <= ch <= 'я' or ch == 'ё' for ch in surface):
            continue
        readings = sorted({fold(item) for _para, item in index.words[target_id].lexemes})
        if len(readings) < 2:
            continue
        entry = entries[(surface, lemma)]
        rows.append({
            'surface': surface,
            'lemma': lemma,
            'readings': ' '.join(readings),
            'count': entry.count,
            'lemma_count': lemma_count[lemma],
            'title': int(entry.in_title),
            'context': context(tokens, entry.first_id),
            'choice': '',
            'confidence': '',
        })
    rows.sort(key=lambda row: (-row['title'], -row['lemma_count'], row['surface']))
    return rows


def rootless_words(
    *, keys, index, entries, tokens, vocab: Vocabulary, lemma_count, lemma_title, include_pronouns,
) -> list[dict]:
    """Hidden lemmas without a root, each with the words that look like it."""
    forms: dict[str, set[str]] = defaultdict(set)
    rooted: set[str] = set()
    target_of: dict[str, object] = {}
    for target_id, (surface, lemma) in enumerate(keys):
        if lemma.startswith('__'):
            continue
        forms[lemma].add(surface)
        target_of.setdefault(lemma, index.words[target_id])
        if index.words[target_id].roots:
            rooted.add(lemma)
    related = _wiktionary()
    rows = []
    for lemma, own in forms.items():
        if lemma in rooted or not any(ch.isalpha() for ch in lemma) or set(lemma) <= set('ivxlcdm'):
            continue
        spellings = own | {lemma}
        name = not any(entries[(surface, lemma)].lowercase for surface in own)
        found: dict[str, set[str]] = defaultdict(set)
        for word in related.get(lemma, ()):
            found[word].add('wiktionary')
        for form in spellings:
            cyrillic = any('а' <= ch <= 'я' or ch == 'ё' for ch in form)
            # The base form of a name no dictionary knows: Проппа → Пропп.
            if cyrillic and name and not _known(form):
                for word in vocab.base_forms(form):
                    found[word].add('base')
            # Players type Cyrillic: Microsoft → майкрософт, not болгария → bulgaria.
            if not cyrillic:
                for word in vocab.transliterations(form):
                    if any('а' <= ch <= 'я' for ch in word):
                        found[word].add('translit')
            for word in vocab.parts(form):
                found[word].add('part')
            for word in vocab.ending_neighbours(form):
                found[word].add('ending')
        target = target_of[lemma]
        best: dict[str, tuple[str, set[str]]] = {}
        for word, sources in found.items():
            if word in spellings:
                continue
            if MATCHER.relation(ANALYZER.guess(word, include_pronouns=include_pronouns), target):
                continue
            # One candidate per lexeme: русалка, русалки, русалок ask one question.
            key = fold(lemma_of(word)) or word
            held = best.get(key)
            if held is None or vocab.weights.get(word, 0) > vocab.weights.get(held[0], 0):
                best[key] = (word, sources | (held[1] if held else set()))
        ranked = sorted(
            best.values(),
            key=lambda item: (
                min(SOURCES.index(source) for source in item[1]),
                -vocab.weights.get(item[0], 0),
            ),
        )[:CANDIDATES_PER_WORD]
        entry = entries[(sorted(own)[0], lemma)]
        rows.append({
            'lemma': lemma,
            'surfaces': ' '.join(sorted(own)),
            'count': lemma_count[lemma],
            'title': int(lemma in lemma_title),
            'context': context(tokens, entry.first_id),
            'candidates': [
                {'word': word, 'sources': '+'.join(s for s in SOURCES if s in sources),
                 'verdict': '', 'confidence': ''}
                for word, sources in ranked
            ],
        })
    rows.sort(key=lambda row: (-row['title'], -row['count'], row['lemma']))
    return rows


# ── Jev ────────────────────────────────────────────────────────────────────
# The client lives in games.ops.reports.jev. This file keeps the offline TSV cache.


class VerdictCache:
    """Jev answers by key, kept across runs; append-only TSV.

    The worker passes a database-backed cache with the same two methods.
    """

    FIELDS = ('key', 'model', 'prompt', 'guess', 'target', 'verdict', 'confidence', 'input_tokens')

    def __init__(self, path: Path):
        self.path = path
        self.rows: dict[str, dict] = {}
        if path.is_file():
            with path.open(encoding='utf-8', newline='') as stream:
                self.rows = {row['key']: row for row in csv.DictReader(stream, delimiter='\t')}

    def lookup(self, keys: list[str]) -> dict[str, dict]:
        return {key: self.rows[key] for key in keys if key in self.rows}

    def add(self, rows: list[dict]) -> None:
        if not rows:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not self.path.is_file()
        with self.path.open('a', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=self.FIELDS, delimiter='\t', lineterminator='\n')
            if new_file:
                writer.writeheader()
            for row in rows:
                writer.writerow({name: row.get(name, '') for name in self.FIELDS})
                self.rows[row['key']] = row


def _root_key(guess: str, target: str) -> str:
    # Context-free: the same lemma pair in another article reuses the answer.
    return _digest(JEV_MODEL, ROOT_PROMPT, guess, target)


def root_risk(row: dict) -> float:
    """How likely players are to hit a bad opening: the judge, then how often the guess is typed."""
    if row.get('verdict') not in ROOT_CRITERIA:
        return 0.0
    return round(float(row['p_close']) * math.log10(10 + int(row['guess_weight'])), 3)


def _require_key() -> str:
    key = _jev_key()
    if not key:
        raise JevUnavailable('Jev key is missing: TYPESAFE_API_KEY or secrets/typesafe_api_key.txt')
    return key


def judge_root(audit: Audit, *, max_usd: float, workers: int, limit: int = 0, cache=None) -> None:
    """Ask Jev about every root pair (one call each); cached answers are reused."""
    key = _require_key()
    cache = cache if cache is not None else VerdictCache(ROOT_CACHE)
    rows = audit.root[:limit] if limit else audit.root
    known = cache.lookup([_root_key(row['guess'], row['reading']) for row in rows])
    todo = []
    for row in rows:
        hit = known.get(_root_key(row['guess'], row['reading']))
        if hit:
            row['verdict'], row['p_close'] = hit['verdict'], float(hit['confidence'] or 0)
        else:
            todo.append(row)
    # About 680 input tokens a pair: stop before the cap, never after it.
    budget = max(0, int(max_usd / (700 * JEV_USD_PER_INPUT)))
    if len(todo) > budget:
        audit.notes.append(f'через корень: бюджет ${max_usd:.2f}, не проверено {len(todo) - budget} пар')
        todo = todo[:budget]

    def ask(row):
        state = f"Игрок ввёл слово «{row['guess']}». В статье спрятано слово «{row['reading']}»."
        question = {'type': 'choice', 'instructions': ROOT_INSTRUCTIONS, 'criteria': ROOT_CRITERIA}
        return _jev(key, state, {'kind': question})

    fresh, failed = [], 0
    with ThreadPoolExecutor(workers) as pool:
        for row, future in [(row, pool.submit(ask, row)) for row in todo]:
            try:
                answers, used = future.result()
            except Exception as error:  # noqa: BLE001 - one failed pair must not lose the rest
                row['verdict'] = f'error: {type(error).__name__}'
                failed += 1
                continue
            answer = answers.get('kind') or {}
            probabilities = answer.get('probabilities') or {}
            row['verdict'] = answer.get('choice', '')
            row['p_close'] = round(sum(float(probabilities.get(name, 0)) for name in ROOT_CLOSE), 3)
            audit.jev_calls += 1
            audit.jev_usd += used * JEV_USD_PER_INPUT
            # The cache's confidence column holds p(close) for root pairs.
            fresh.append({
                'key': _root_key(row['guess'], row['reading']), 'model': JEV_MODEL, 'prompt': ROOT_PROMPT,
                'guess': row['guess'], 'target': row['reading'], 'verdict': row['verdict'],
                'confidence': row['p_close'], 'input_tokens': used,
            })
    cache.add(fresh)
    if failed:
        audit.notes.append(f'через корень: Jev не ответил на {failed} пар')
    for row in audit.root:
        row['risk'] = root_risk(row)
    audit.root.sort(key=lambda row: (-row['risk'], -row['guess_weight']))


def root_flagged(audit: Audit) -> list[dict]:
    return [row for row in audit.root if row.get('verdict') in ROOT_CRITERIA and float(row['p_close']) >= ROOT_FLAG]


def root_groups(rows: list[dict]) -> list[dict]:
    """Flagged pairs by the dictionary entry they go through: one fix closes the whole group."""
    groups: dict[str, dict] = {}
    for row in rows:
        cause = row.get('cause') or row['shared'] or row['target']
        group = groups.setdefault(cause, {'cause': cause, 'rows': [], 'risk': 0.0})
        group['rows'].append(row)
        group['risk'] += float(row.get('risk') or 0)
    for group in groups.values():
        group['rows'].sort(key=lambda row: -float(row.get('risk') or 0))
    return sorted(groups.values(), key=lambda group: -group['risk'])


# Which reading a sentence means. Asked once per ambiguous form; the stored
# lemma is wrong when Jev picks another one confidently.
LEMMA_PROMPT = 'M2'
LEMMA_FLAG = 0.5
_POS_RU = {
    'NOUN': 'существительное', 'ADJF': 'прилагательное', 'ADJS': 'прилагательное', 'COMP': 'сравнительная степень',
    'VERB': 'глагол', 'INFN': 'глагол', 'PRTF': 'причастие', 'PRTS': 'причастие', 'GRND': 'деепричастие',
    'NUMR': 'числительное', 'ADVB': 'наречие', 'NPRO': 'местоимение', 'PREP': 'предлог', 'CONJ': 'союз',
    'PRCL': 'частица', 'INTJ': 'междометие', 'PRED': 'предикатив',
}


def _lemma_label(surface: str, lemma: str) -> str:
    """«мель» (существительное), from the parse of ``surface`` that leads to ``lemma``."""
    from games.puzzles.censorly.lexical.match.rootbank import ROOT_BANK
    from games.puzzles.core.norm_matcher import MORPH_ANALYZER

    pos = ''
    for parse in MORPH_ANALYZER.parse(surface):
        if fold(parse.normal_form) == lemma:
            pos = _POS_RU.get(parse.tag.POS or '', '')
            break
    # The dictionary's sense names tell homographs apart: духи (spirit) is not духи (perfume).
    senses = sorted({
        part.removeprefix('sense:').removeprefix('review_').replace('_', ' ')
        for item in ROOT_BANK.structures_of(lemma) for part in item if part.startswith('sense:')
    })
    notes = ', '.join(([pos] if pos else []) + [f'смысл: {sense}' for sense in senses[:2]])
    return f'«{lemma}»' + (f' ({notes})' if notes else '')


def _lemma_key(row: dict) -> str:
    return _digest(JEV_MODEL, LEMMA_PROMPT, row['surface'], row['readings'], row['context'])


def judge_lemma(audit: Audit, *, max_usd: float, workers: int, cache=None) -> None:
    """Ask Jev which reading each ambiguous hidden form has in its sentence."""
    key = _require_key()
    cache = cache if cache is not None else VerdictCache(LEMMA_CACHE)
    known = cache.lookup([_lemma_key(row) for row in audit.lemma])
    todo = []
    for row in audit.lemma:
        hit = known.get(_lemma_key(row))
        if hit:
            row['choice'], row['confidence'] = hit['verdict'], float(hit['confidence'] or 0)
        else:
            todo.append(row)
    budget = max(0, int(max_usd / (500 * JEV_USD_PER_INPUT)))
    if len(todo) > budget:
        audit.notes.append(f'леммы: бюджет ${max_usd:.2f}, не проверено {len(todo) - budget} слов')
        todo = todo[:budget]

    def ask(row):
        readings = row['readings'].split()
        marked = row['context'] or f"__{row['surface']}__"
        state = f'Фрагмент статьи: «{marked}».'
        question = {
            'type': 'choice',
            'instructions': 'Какое слово подчёркнуто? Выбери его словарную форму по смыслу фрагмента.',
            'criteria': {f'l{i}': _lemma_label(row['surface'], lemma) for i, lemma in enumerate(readings)},
        }
        return _jev(key, state, {'lemma': question})

    fresh, failed = [], 0
    with ThreadPoolExecutor(workers) as pool:
        for row, future in [(row, pool.submit(ask, row)) for row in todo]:
            try:
                answers, used = future.result()
            except Exception as error:  # noqa: BLE001 - one failed form must not lose the rest
                row['choice'] = f'error: {type(error).__name__}'
                failed += 1
                continue
            answer = answers.get('lemma') or {}
            readings = row['readings'].split()
            picked = str(answer.get('choice') or '')
            index = int(picked[1:]) if picked[1:].isdigit() else -1
            row['choice'] = readings[index] if 0 <= index < len(readings) else ''
            row['confidence'] = float(answer.get('confidence') or 0)
            audit.jev_calls += 1
            audit.jev_usd += used * JEV_USD_PER_INPUT
            fresh.append({
                'key': _lemma_key(row), 'model': JEV_MODEL, 'prompt': LEMMA_PROMPT,
                'guess': row['surface'], 'target': row['lemma'], 'verdict': row['choice'],
                'confidence': row['confidence'], 'input_tokens': used,
            })
    cache.add(fresh)
    if failed:
        audit.notes.append(f'леммы: Jev не ответил на {failed} слов')


# A wrong lemma whose reading has no root entry on one side is often only a
# grammar variant (поле/поля, больше/большой): ask for more certainty there.
LEMMA_FLAG_ROOTLESS = 0.9


def lemma_harm(row: dict) -> str:
    """Why a wrong stored lemma matters: '' when both readings match the same way.

    ``roots``: the two readings are different dictionary meanings (мель is
    not мелить), so guesses for the wrong one open the word. ``rootless``:
    one of them has no root entry (осадки, бор).
    """
    from games.puzzles.censorly.lexical.match.rootbank import ROOT_BANK

    stored = set(ROOT_BANK.structures_of(row['lemma']))
    chosen = set(ROOT_BANK.structures_of(row['choice']))
    if stored == chosen:
        return ''
    return 'roots' if stored and chosen else 'rootless'


def apply_meanings(audit: Audit) -> None:
    """Ask root questions about the meaning in the sentence: «сёл» stored as сесть is село."""
    meaning = {
        (row['surface'], row['lemma']): row['choice'] for row in audit.lemma
        if row['choice'] and not row['choice'].startswith('error') and row['choice'] != row['lemma']
        and float(row['confidence'] or 0) >= LEMMA_FLAG
    }
    for row in audit.root:
        for surface in row['surfaces'].split():
            if (surface, row['target']) in meaning:
                row['reading'] = meaning[(surface, row['target'])]
                break


def lemma_flagged(audit: Audit) -> list[dict]:
    """Forms whose stored lemma is not the reading the sentence means, where it changes matching."""
    out = []
    for row in audit.lemma:
        if not row['choice'] or row['choice'].startswith('error') or row['choice'] == row['lemma']:
            continue
        harm = lemma_harm(row)
        need = LEMMA_FLAG if harm == 'roots' else LEMMA_FLAG_ROOTLESS
        if harm and float(row['confidence'] or 0) >= need:
            out.append(row)
    return out


def _rootless_key(lemma: str, word: str) -> str:
    # Context-free: the same rootless word in another article reuses the answer.
    return _digest(JEV_MODEL, ROOTLESS_PROMPT, lemma, word)


def judge_rootless(audit: Audit, *, max_usd: float, workers: int, cache=None) -> None:
    """One Jev call per rootless word, with a question for each uncached candidate."""
    key = _require_key()
    cache = cache if cache is not None else VerdictCache(ROOTLESS_CACHE)
    known = cache.lookup([
        _rootless_key(row['lemma'], candidate['word'])
        for row in audit.rootless for candidate in row['candidates']
    ])
    todo = []
    for row in audit.rootless:
        missing = []
        for candidate in row['candidates']:
            hit = known.get(_rootless_key(row['lemma'], candidate['word']))
            if hit:
                candidate['verdict'], candidate['confidence'] = hit['verdict'], hit['confidence']
            else:
                missing.append(candidate)
        if missing:
            todo.append((row, missing))
    # About 250 + 60 a candidate input tokens a call.
    spent_estimate = 0.0
    capped = []
    for row, missing in todo:
        spent_estimate += (250 + 60 * len(missing)) * JEV_USD_PER_INPUT
        if spent_estimate > max_usd:
            audit.notes.append(f'без корня: бюджет ${max_usd:.2f}, не проверено {len(todo) - len(capped)} слов')
            break
        capped.append((row, missing))

    def ask(row, missing):
        marked = row['context'] or f"__{row['surfaces'].split()[0]}__"
        state = f'Скрытое слово подчёркнуто во фрагменте статьи: «{marked}».'
        questions = {
            f'c{i}': {
                'type': 'choice',
                'instructions': f"Игрок ввёл «{candidate['word']}». Должно ли это открыть подчёркнутое слово?",
                'criteria': ROOTLESS_CRITERIA,
            }
            for i, candidate in enumerate(missing)
        }
        return _jev(key, state, questions)

    fresh, failed = [], 0
    with ThreadPoolExecutor(workers) as pool:
        for (row, missing), future in [((r, m), pool.submit(ask, r, m)) for r, m in capped]:
            try:
                answers, used = future.result()
            except Exception as error:  # noqa: BLE001 - one failed word must not lose the rest
                for candidate in missing:
                    candidate['verdict'] = f'error: {type(error).__name__}'
                failed += 1
                continue
            audit.jev_calls += 1
            audit.jev_usd += used * JEV_USD_PER_INPUT
            for i, candidate in enumerate(missing):
                answer = answers.get(f'c{i}') or {}
                candidate['verdict'] = answer.get('choice', '')
                candidate['confidence'] = answer.get('confidence', '')
                fresh.append({
                    'key': _rootless_key(row['lemma'], candidate['word']), 'model': JEV_MODEL,
                    'prompt': ROOTLESS_PROMPT, 'guess': candidate['word'], 'target': row['lemma'],
                    'verdict': candidate['verdict'], 'confidence': candidate['confidence'],
                    'input_tokens': used // max(1, len(missing)),
                })
    cache.add(fresh)
    if failed:
        audit.notes.append(f'без корня: Jev не ответил на {failed} слов')


# ── output ─────────────────────────────────────────────────────────────────


def _should_open(row: dict) -> list[dict]:
    return [
        c for c in row['candidates']
        if c['verdict'] == 'open' and float(c['confidence'] or 0) >= OPEN_CONFIDENCE
    ]


def write(audit: Audit, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rootless = [
        {key: value for key, value in row.items() if key != 'candidates'} | candidate
        for row in audit.rootless for candidate in (row['candidates'] or [{}])
    ]
    for name, rows in (
        ('root', audit.root), ('reading', audit.reading), ('rootless', rootless), ('lemma', audit.lemma),
    ):
        with (out / f'{name}.tsv').open('w', encoding='utf-8', newline='') as stream:
            if not rows:
                continue
            fields = list(dict.fromkeys(name for row in rows for name in row))
            writer = csv.DictWriter(stream, fieldnames=fields, delimiter='\t', lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)


def summary(audit: Audit, *, show: int = 15) -> str:
    lines = [
        f'«{audit.title}»: {audit.tokens} скрытых слов, {audit.guesses} догадок, {audit.seconds:.0f} с',
    ]
    judged = [row for row in audit.root if row.get('verdict') in ROOT_CRITERIA]
    if judged:
        flagged = root_flagged(audit)
        groups = root_groups(flagged)
        lines.append(
            f'Через корень: {len(audit.root)} пар, Jev проверил {len(judged)}, '
            f'считает разными {len(flagged)} в {len(groups)} группах'
        )
        for group in groups[:show]:
            pairs = ', '.join(
                f"{row['guess']} → {row['surfaces'].split()[0]}"
                + (f" (как {row['via']})" if row.get('via', row['reading']) != row['reading'] else '')
                for row in group['rows'][:4]
            )
            more = f" и ещё {len(group['rows']) - 4}" if len(group['rows']) > 4 else ''
            lines.append(f"  {group['cause']}: {pairs}{more}")
    else:
        lines.append(f'Через корень: {len(audit.root)} пар (без Jev, по весу догадки)')
        for row in audit.root[:show]:
            lines.append(f"  {row['guess']} → {row['surfaces']}")
    if any(row['choice'] for row in audit.lemma):
        wrong = lemma_flagged(audit)
        lines.append(f'Неверная лемма в статье: {len(wrong)} из {len(audit.lemma)} неоднозначных форм')
        for row in wrong[:show]:
            lines.append(
                f"  {row['surface']}: в статье {row['lemma']}, по смыслу {row['choice']} {row['confidence']:.2f}"
            )
    else:
        lines.append(f'Неоднозначных форм: {len(audit.lemma)} (без Jev)')
    lines.append(f'Второе чтение открывает всю лемму: {len(audit.reading)}')
    for row in audit.reading[:show]:
        lines.append(
            f"  {row['surface']} (вся лемма {row['lemma']} ×{row['lemma_count']}) открывают: {row['guesses']}"
        )
    candidates = sum(len(row['candidates']) for row in audit.rootless)
    asked = [row for row in audit.rootless if any(c['verdict'] for c in row['candidates'])]
    missed = [row for row in audit.rootless if _should_open(row)]
    lines.append(
        f'Без корня: {len(audit.rootless)} слов, {candidates} кандидатов'
        + (f'; Jev: должно открывать у {len(missed)} слов' if asked else '')
    )
    rows = missed if asked else audit.rootless
    for row in rows[:show]:
        mark = ' [название]' if row['title'] else ''
        words = _should_open(row) if asked else row['candidates'][:6]
        listed = ', '.join(
            f"{c['word']} ({c['sources']}{' ' + str(c['confidence']) if c['confidence'] else ''})" for c in words
        )
        lines.append(f"  {row['surfaces']} ×{row['count']}{mark}: {listed or '—'}")
    if audit.jev_calls:
        lines.append(f'Jev: {audit.jev_calls} новых вызовов, ${audit.jev_usd:.3f}')
    return '\n'.join(lines)


def audit_article(
    payload: dict, *, typed: dict[str, int], min_attempts: int = 2, top: int = 20000,
    jev_root: bool = False, jev_rootless: bool = False, jev_lemma: bool = False, root_limit: int = 0,
    max_usd: float = 0.5, workers: int = 8, root_cache=None, rootless_cache=None, lemma_cache=None,
) -> Audit:
    """The whole audit: guesses from ``typed`` (or the corpus when empty), then the judges."""
    if typed:
        guesses = {guess: attempts for guess, attempts in typed.items() if attempts >= min_attempts}
    else:
        guesses = corpus_guesses(top)
    audit = sweep(payload, guesses=guesses, vocab=vocabulary(typed))
    started = time.monotonic()
    if jev_lemma:
        judge_lemma(audit, max_usd=max_usd, workers=workers, cache=lemma_cache)
        apply_meanings(audit)
    if jev_rootless:
        judge_rootless(audit, max_usd=max_usd, workers=workers, cache=rootless_cache)
    if jev_root:
        judge_root(audit, max_usd=max_usd, workers=workers, limit=root_limit, cache=root_cache)
    audit.seconds += time.monotonic() - started
    return audit


def print_decisions(decision: str) -> None:
    """Groups marked «чинить» are the work queue: each needs a dictionary fix."""
    from games.models import CensorlyAuditGroup

    for group in CensorlyAuditGroup.objects.filter(decision=decision).order_by('decided_at'):
        pairs = ', '.join(f'{pair[0]} → {pair[3] if len(pair) > 3 else pair[1]}' for pair in group.pairs or ())
        print(f'#{group.pk} {group.decided_at:%Y-%m-%d} «{group.title}» {group.cause}: {pairs}')


def print_stored(days: int) -> None:
    """Everything the evening reports of the last ``days`` days stored, article by article."""
    from datetime import timedelta

    from django.utils import timezone

    from games.models import CensorlyAuditGroup

    since = timezone.now() - timedelta(days=days)
    title = None
    for group in CensorlyAuditGroup.objects.filter(created_at__gte=since).order_by('created_at', 'pk'):
        if group.title != title:
            title = group.title
            print(f'== «{title}» {group.created_at:%Y-%m-%d}')
        pairs = ', '.join(f'{pair[0]} → {pair[3] if len(pair) > 3 else pair[1]}' for pair in group.pairs or ())
        print(f'#{group.pk} [{group.decision or "-"}] {group.cause}: {pairs}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--article-title')
    source.add_argument('--task-number')
    source.add_argument('--text-file')
    parser.add_argument(
        '--guesses', type=Path, default=PLAYER_GUESSES,
        help='guess<TAB>attempts of what players typed; missing file: frequent corpus lemmas',
    )
    parser.add_argument('--min-attempts', type=int, default=2)
    parser.add_argument('--top', type=int, default=20000, help='corpus lemmas tried without a guess file')
    parser.add_argument('--jev-root', action='store_true', help='ask Jev about every root pair')
    parser.add_argument('--jev-root-limit', type=int, default=0, help='judge only the first N root pairs')
    parser.add_argument('--jev-rootless', action='store_true', help='ask Jev about rootless words')
    parser.add_argument('--jev-lemma', action='store_true', help='ask Jev which reading ambiguous forms have')
    parser.add_argument('--max-usd', type=float, default=0.5, help='cap for each Jev pass')
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--out', type=Path, help='directory for root.tsv, reading.tsv, rootless.tsv, lemma.tsv')
    parser.add_argument(
        '--decisions', choices=('fix', 'keep'),
        help='list audit groups the admin marked in Telegram (production: through scripts/with_rds.sh)',
    )
    parser.add_argument(
        '--stored', type=int, metavar='DAYS',
        help='list what the evening reports stored in the last DAYS days: root groups, '
             'rootless words (cause rootless) and second readings (cause reading:LEMMA)',
    )
    args = parser.parse_args()
    if args.stored:
        print_stored(args.stored)
        return
    if args.decisions:
        print_decisions(args.decisions)
        return
    if not (args.article_title or args.task_number or args.text_file):
        parser.error('one of --article-title, --task-number, --text-file is required')
    payload = load_payload(
        article_title=args.article_title or '', task_number=args.task_number or '',
        text_file=args.text_file or '',
    )
    typed = player_guesses(args.guesses, min_attempts=1) if args.guesses and args.guesses.is_file() else {}
    audit = audit_article(
        payload, typed=typed, min_attempts=args.min_attempts, top=args.top,
        jev_root=args.jev_root, jev_rootless=args.jev_rootless, jev_lemma=args.jev_lemma,
        root_limit=args.jev_root_limit,
        max_usd=args.max_usd, workers=args.workers,
    )
    for note in audit.notes:
        print('jev:', note)
    if args.out:
        write(audit, args.out)
    print(summary(audit))


if __name__ == '__main__':
    main()
