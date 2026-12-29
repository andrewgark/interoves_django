"""Rewrite old Цензурка attempts' full-state snapshots as steps.

Until 2026-11 every attempt stored the player's whole state after its move
(~4 KB on average, ~1.3 GB in all); attempts now store only their move's step
(``censorly.attempt_state``). This rewrites the old snapshots the same way.

Each actor's attempts on a task (play order: ``time``, ``id``) are converted
together, and the history is written only when it folds to exactly the same
state after every attempt as before. Histories that a step cannot express
(a snapshot that drops guesses, as after a reset) keep their snapshots: a
snapshot still replaces the running state when folded.

Dry run by default. ``--apply`` first appends every row it changes to a
gzipped JSON-lines archive (``id``, ``state``), then writes; ``--restore
ARCHIVE`` writes the archived states back.
"""

import gzip
import json
import os
import time
from collections import defaultdict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from games.models import Attempt, Task
from games.puzzles.censorly.attempt_state import dump_step, is_step, states_after
from games.puzzles.censorly.ids import CENSORLY_TASK_TYPE
from games.puzzles.censorly.play import default_state, hint_count, load_state

DEFAULT_ARCHIVE_DIR = 'var/censorly_state_archive'


def _canonical(state):
    """What every reader takes from a folded state (lemma order aside)."""
    return (
        json.dumps(state.get('guesses') or [], ensure_ascii=False, sort_keys=True),
        tuple(sorted(set(state.get('revealed_lemmas') or []))),
        tuple(sorted(set(state.get('hinted_lemmas') or []))),
        hint_count(state),
        tuple(sorted((state.get('title_letters') or {}).items())),
        state.get('last_lemma') or '',
        bool(state.get('won')),
    )


def _is_snapshot(raw):
    if not raw or is_step(raw):
        return False
    try:
        return isinstance(json.loads(raw), dict)
    except (TypeError, ValueError):
        return False


def compact_history(raws):
    """Steps for one actor's history, or None when they would fold differently."""
    if not any(_is_snapshot(raw) for raw in raws):
        return None
    before_states = states_after(raws)
    out = []
    running = None
    for raw, after in zip(raws, before_states):
        if _is_snapshot(raw):
            prev = running if running is not None else default_state()
            out.append(dump_step(prev, load_state(raw)))
        else:
            out.append(raw)
        running = after
    if [_canonical(s) for s in states_after(out)] != [_canonical(s) for s in before_states]:
        return None
    return out


def _actor_key(row):
    """Exact actor shapes only, as the statistics fold groups them."""
    shapes = (row.team_id is not None, row.user_id is not None, row.anon_key is not None)
    if sum(shapes) != 1:
        return None
    return (row.game_id, row.team_id, row.user_id, row.anon_key, row.replay_slot_id)


class Command(BaseCommand):
    help = 'Rewrite old Цензурка attempt snapshots as steps (dry run by default).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--task', type=int, action='append', dest='tasks')
        parser.add_argument('--archive-dir', default=DEFAULT_ARCHIVE_DIR)
        parser.add_argument('--batch', type=int, default=500)
        parser.add_argument('--restore', metavar='ARCHIVE')

    def handle(self, *args, **options):
        if options['restore']:
            return self._restore(Path(options['restore']), options['batch'])
        tasks = Task.objects.filter(task_type=CENSORLY_TASK_TYPE)
        if options['tasks']:
            tasks = tasks.filter(pk__in=options['tasks'])
        task_ids = list(tasks.order_by('pk').values_list('pk', flat=True))
        archive = None
        if options['apply']:
            directory = Path(options['archive_dir'])
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / 'censorly-states-{}.jsonl.gz'.format(time.strftime('%Y%m%d-%H%M%S'))
            archive = path
            self.stdout.write('archive: {}'.format(path))
        totals = defaultdict(int)
        for task_id in task_ids:
            stats = self._task(task_id, archive, options['batch'])
            for key, value in stats.items():
                totals[key] += value
            if stats['rows']:
                self.stdout.write(
                    'task {}: {} row(s), {:.1f} MB -> {:.1f} MB, kept {} history(ies)'.format(
                        task_id, stats['rows'], stats['old_bytes'] / 1e6,
                        stats['new_bytes'] / 1e6, stats['kept'],
                    )
                )
        self.stdout.write(
            '{}: {} row(s) in {} history(ies), {:.1f} MB -> {:.1f} MB; kept {} history(ies), '
            'skipped {} row(s) with mixed actor shape'.format(
                'written' if options['apply'] else 'dry run',
                totals['rows'], totals['histories'], totals['old_bytes'] / 1e6,
                totals['new_bytes'] / 1e6, totals['kept'], totals['odd_actor'],
            )
        )

    def _task(self, task_id, archive, batch):
        stats = defaultdict(int)
        histories = defaultdict(list)
        rows = Attempt.manager.filter(task_id=task_id, skip=False).only(
            'id', 'game_id', 'team_id', 'user_id', 'anon_key', 'replay_slot_id', 'state',
        ).order_by('time', 'id')
        for row in rows.iterator(chunk_size=2000):
            key = _actor_key(row)
            if key is None:
                stats['odd_actor'] += 1
                continue
            histories[key].append(row)
        changed = []
        for history in histories.values():
            raws = [row.state for row in history]
            steps = compact_history(raws)
            if steps is None:
                if any(_is_snapshot(raw) for raw in raws):
                    stats['kept'] += 1
                continue
            touched = False
            for row, new in zip(history, steps):
                if new != row.state and len(new) < len(row.state or ''):
                    changed.append((row, new))
                    touched = True
            stats['histories'] += touched
        for row, new in changed:
            stats['rows'] += 1
            stats['old_bytes'] += len(row.state.encode('utf-8'))
            stats['new_bytes'] += len(new.encode('utf-8'))
        if archive is None or not changed:
            return stats
        # One gzip member per task, on disk before any row changes.
        lines = ''.join(
            json.dumps({'id': row.pk, 'task_id': task_id, 'state': row.state},
                       ensure_ascii=False) + '\n'
            for row, _new in changed
        )
        with open(archive, 'ab') as handle:
            handle.write(gzip.compress(lines.encode('utf-8')))
            handle.flush()
            os.fsync(handle.fileno())
        for start in range(0, len(changed), batch):
            chunk = changed[start:start + batch]
            with transaction.atomic():
                for row, new in chunk:
                    row.state = new
                Attempt.manager.bulk_update([row for row, _ in chunk], ['state'])
        return stats

    def _restore(self, path, batch):
        if not path.exists():
            raise CommandError('no such archive: {}'.format(path))
        restored = 0
        pending = []

        def flush():
            nonlocal restored
            with transaction.atomic():
                for item in pending:
                    restored += Attempt.manager.filter(pk=item['id']).update(state=item['state'])
            pending.clear()

        with gzip.open(path, 'rt', encoding='utf-8') as handle:
            for line in handle:
                pending.append(json.loads(line))
                if len(pending) >= batch:
                    flush()
        if pending:
            flush()
        self.stdout.write('restored {} row(s)'.format(restored))
