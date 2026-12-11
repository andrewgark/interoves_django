"""Matching audit of one Censorly article before players see it.

The support console button and the 22:00 MSK tick (23:00 in Yerevan, two
hours before the next article opens) queue a ``censorly_article_audit`` admin
alert. The integrations worker runs ``offline/tools/review/article_audit``
with the Jev judge and sends the admin the pairs where matching is likely
wrong. Jev answers are stored in ``CensorlyJudgeVerdict``, so a pair is
never asked twice.
"""
from __future__ import annotations

import gc
import html
import logging
import time
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Count

logger = logging.getLogger('application')

ALERT = 'censorly_article_audit'
# 23:00 in Yerevan (UTC+4) is 22:00 in Moscow (UTC+3), two hours before the
# next article opens at Moscow midnight.
AUTO_HOUR_MSK = 22
AUTO_WINDOW_MINUTES = 10
TYPED_CACHE_KEY = 'censorly:audit:typed:v1'
TYPED_CACHE_SECONDS = 6 * 3600
# A second press within this time does not queue a second run.
QUEUED_KEY = 'censorly:audit:queued:{}'
QUEUED_SECONDS = 5 * 60
MAX_USD = 1.0
JEV_WORKERS = 8
# Root groups get buttons; the report numbers them like the buttons.
SHOW_GROUPS = 10
SHOW_LEMMA = 12
SHOW_TITLE = 8
SHOW_READING = 10
SHOW_ROOTLESS = 15
TELEGRAM_LIMIT = 4000


class DbVerdictCache:
    """``article_audit`` verdict cache over ``CensorlyJudgeVerdict``."""

    CHUNK = 500

    def lookup(self, keys: list[str]) -> dict[str, dict]:
        from games.models import CensorlyJudgeVerdict

        found: dict[str, dict] = {}
        unique = list(dict.fromkeys(keys))
        for start in range(0, len(unique), self.CHUNK):
            rows = CensorlyJudgeVerdict.objects.filter(key__in=unique[start:start + self.CHUNK])
            for row in rows.values('key', 'verdict', 'score'):
                found[row['key']] = {'verdict': row['verdict'], 'confidence': row['score']}
        return found

    def add(self, rows: list[dict]) -> None:
        from games.models import CensorlyJudgeVerdict

        CensorlyJudgeVerdict.objects.bulk_create(
            [
                CensorlyJudgeVerdict(
                    key=row['key'], model=row['model'][:32], prompt=row['prompt'][:16],
                    guess=row['guess'][:128], target=row['target'][:128], verdict=row['verdict'][:32],
                    score=float(row['confidence'] or 0), input_tokens=int(row['input_tokens'] or 0),
                )
                for row in rows
            ],
            batch_size=self.CHUNK,
            ignore_conflicts=True,
        )


def typed_guesses() -> dict[str, int]:
    """Every Censorly guess players typed (folded) with its attempt count."""
    cached = cache.get(TYPED_CACHE_KEY)
    if isinstance(cached, dict) and cached:
        return cached
    from games.models import Attempt
    from games.puzzles.censorly.ids import CENSORLY_TASK_TYPE
    from games.puzzles.censorly.lexical.core import fold

    out: dict[str, int] = {}
    rows = (
        Attempt.manager.filter(task__task_type=CENSORLY_TASK_TYPE).exclude(text='')
        .values('text').annotate(n=Count('id'))
    )
    for row in rows.iterator():
        guess = fold((row['text'] or '').strip())
        if guess:
            out[guess] = out.get(guess, 0) + int(row['n'])
    cache.set(TYPED_CACHE_KEY, out, TYPED_CACHE_SECONDS)
    return out


# ── queueing ───────────────────────────────────────────────────────────────


def queue_audit(task, *, reason: str, number: str = '') -> bool:
    """Ask the integrations worker to audit ``task``; False when one was queued moments ago."""
    from games.ops.telegram.bot.alerts import publish_admin_alert

    if not cache.add(QUEUED_KEY.format(task.pk), 1, QUEUED_SECONDS):
        return False
    queued = publish_admin_alert(
        alert=ALERT,
        payload={'task_id': task.pk, 'number': str(number or ''), 'reason': reason},
        dedupe_key='{}:{}:{}'.format(ALERT, task.pk, uuid.uuid4().hex[:8]),
    )
    if not queued:
        cache.delete(QUEUED_KEY.format(task.pk))
    return queued


def queue_tomorrow_audit(now) -> bool:
    """From the minute tick: at 22:00 MSK queue tomorrow's article once."""
    from games.daily.catalog.censorly import censorly_number_for_date
    from games.daily.page.section import MOSCOW
    from games.models import Game
    from games.puzzles.censorly.ids import CENSORLY_GAME_ID
    from games.puzzles.censorly.play import get_task_for_number

    msk = now.astimezone(MOSCOW)
    if msk.hour != AUTO_HOUR_MSK or msk.minute >= AUTO_WINDOW_MINUTES:
        return False
    tomorrow = msk.date() + timedelta(days=1)
    game = Game.objects.filter(pk=CENSORLY_GAME_ID).first()
    number = censorly_number_for_date(game, tomorrow) if game else None
    if not number:
        return False
    if not cache.add('censorly:audit:auto:{}'.format(tomorrow.isoformat()), 1, 2 * 24 * 3600):
        return False
    try:
        _link, task = get_task_for_number(game, number)
    except LookupError:
        logger.warning('event=censorly_audit_no_task number=%s', number)
        return False
    return queue_audit(task, reason='scheduled', number=str(number))


# ── the run ────────────────────────────────────────────────────────────────


def run_audit(payload: dict) -> bool:
    """Worker side: audit the article and send the report. False when the report was not delivered."""
    from games.models import Task
    from games.ops.telegram.bot.notify import send_admin_message
    from games.puzzles.censorly.ids import CENSORLY_TAGS_KEY
    from games.puzzles.censorly.lexical.match import rootbank
    from games.puzzles.censorly.offline.tools.review import article_audit
    from games.puzzles.censorly.text.tokenize import resolve_puzzle_payload

    task = Task.objects.filter(pk=int(payload.get('task_id') or 0)).first()
    puzzle = (task.tags or {}).get(CENSORLY_TAGS_KEY) if task else None
    if not isinstance(puzzle, dict):
        logger.warning('event=censorly_audit_no_payload task_id=%s', payload.get('task_id'))
        return True
    started = time.monotonic()
    try:
        typed = typed_guesses()
        options = dict(typed=typed, max_usd=MAX_USD, workers=JEV_WORKERS)
        try:
            audit = article_audit.audit_article(
                resolve_puzzle_payload(puzzle), jev_root=True, jev_rootless=True, jev_lemma=True,
                root_cache=DbVerdictCache(), rootless_cache=DbVerdictCache(), lemma_cache=DbVerdictCache(),
                **options,
            )
            judged = True
        except article_audit.JevUnavailable:
            audit = article_audit.audit_article(resolve_puzzle_payload(puzzle), **options)
            judged = False
        groups, decided = open_groups(audit) if judged else ([], 0)
        stored = store_groups(task, audit.title, groups[:SHOW_GROUPS])
        text = report_text(
            audit, number=str(payload.get('number') or ''), reason=str(payload.get('reason') or ''),
            judged=judged, seconds=time.monotonic() - started, groups=groups, decided=decided,
        )
    finally:
        # The worker has 1 GiB and also renders images with Chromium: a run
        # adds about 450 MB of word caches that the next job does not need.
        rootbank.reset_cache()
        free_word_caches()
    logger.info(
        'event=censorly_audit_done task_id=%s root=%s groups=%s lemma=%s reading=%s rootless=%s '
        'jev_calls=%s jev_usd=%.4f',
        task.pk, len(audit.root), len(groups), len(audit.lemma), len(audit.reading), len(audit.rootless),
        audit.jev_calls, audit.jev_usd,
    )
    return send_admin_message(text, reply_markup=groups_keyboard(stored), force=True)


def decided_pairs() -> set[tuple[str, str]]:
    """(guess, target lemma) pairs the admin already settled with a button."""
    from games.models import CensorlyAuditGroup

    out: set[tuple[str, str]] = set()
    for pairs in CensorlyAuditGroup.objects.exclude(decision='').values_list('pairs', flat=True):
        for pair in pairs or ():
            if len(pair) >= 2:
                out.add((pair[0], pair[1]))
    return out


def open_groups(audit) -> tuple[list[dict], int]:
    """Flagged root pairs not yet decided, by cause; and how many were decided before."""
    from games.puzzles.censorly.offline.tools.review import article_audit

    settled = decided_pairs()
    flagged = article_audit.root_flagged(audit)
    fresh = [row for row in flagged if (row['guess'], row['target']) not in settled]
    return article_audit.root_groups(fresh), len(flagged) - len(fresh)


def store_groups(task, title: str, groups: list[dict]) -> list[tuple[int, int]]:
    """Save the groups that get buttons: [(number in the message, group id)]."""
    from games.models import CensorlyAuditGroup

    stored = []
    for number, group in enumerate(groups, 1):
        row = CensorlyAuditGroup.objects.create(
            task=task, title=title[:255], cause=group['cause'][:255],
            pairs=[
                [row['guess'], row['target'], row['reading'], row['surfaces'].split()[0]]
                for row in group['rows']
            ],
        )
        stored.append((number, row.pk))
    return stored


def groups_keyboard(stored: list[tuple[int, int]]) -> dict | None:
    if not stored:
        return None
    return {'inline_keyboard': [
        [
            {'text': '{} ✅ норм'.format(number), 'callback_data': 'czaudit:keep:{}'.format(group_id)},
            {'text': '{} 🔧 чинить'.format(number), 'callback_data': 'czaudit:fix:{}'.format(group_id)},
        ]
        for number, group_id in stored
    ]}


def handle_group_callback(action: str, group_id: int, callback_id, chat_id, message_id, markup) -> None:
    """A button under the report: remember the decision and mark that row of buttons."""
    from django.utils import timezone

    from games.models import CensorlyAuditGroup
    from games.ops.telegram.transport.api import answer_callback_query, edit_message_reply_markup

    if action == 'done':
        answer_callback_query(callback_id, 'Уже отмечено')
        return
    if action not in (CensorlyAuditGroup.DECISION_KEEP, CensorlyAuditGroup.DECISION_FIX):
        answer_callback_query(callback_id, 'Неизвестное действие')
        return
    group = CensorlyAuditGroup.objects.filter(pk=group_id).first()
    if group is None:
        answer_callback_query(callback_id, 'Группа не найдена', show_alert=True)
        return
    group.decision = action
    group.decided_at = timezone.now()
    group.save(update_fields=['decision', 'decided_at'])
    label = '✅ норм' if action == CensorlyAuditGroup.DECISION_KEEP else '🔧 в работе'
    answer_callback_query(callback_id, '{}: {} пар'.format(label, len(group.pairs or [])))
    rows = []
    for row in (markup or {}).get('inline_keyboard') or []:
        mine = any(str(button.get('callback_data', '')).endswith(':{}'.format(group_id)) for button in row)
        if mine:
            number = str(row[0].get('text', '')).split(' ')[0]
            rows.append([{'text': '{} {}'.format(number, label), 'callback_data': 'czaudit:done:{}'.format(group_id)}])
        else:
            rows.append(row)
    if chat_id and message_id and rows:
        edit_message_reply_markup(chat_id, message_id, reply_markup={'inline_keyboard': rows})


def free_word_caches() -> None:
    """Clear every ``lru_cache`` of the Censorly code (word readings, roots, the corpus)."""
    import functools

    for item in gc.get_objects():
        if isinstance(item, functools._lru_cache_wrapper) and (
            getattr(item, '__module__', '') or ''
        ).startswith(('games.puzzles.censorly.', 'games.puzzles.core.')):
            item.cache_clear()
    gc.collect()


def report_text(
    audit, *, number: str, reason: str, judged: bool, seconds: float,
    groups: list[dict] | None = None, decided: int = 0,
) -> str:
    """The admin message: the likeliest problems of each kind, within Telegram's limit.

    The first ``SHOW_GROUPS`` root groups are numbered like their buttons and
    always fit; the other lists shrink first.
    """
    from games.puzzles.censorly.offline.tools.review import article_audit

    esc = html.escape
    groups = groups or []
    head = 'Цензурка №{} «{}»'.format(esc(number), esc(audit.title)) if number else '«{}»'.format(esc(audit.title))
    when = {'scheduled': 'завтрашняя статья, проверка по расписанию', 'console': 'проверка из консоли'}
    lines = [
        '🔍 <b>{}</b>: аудит матчинга'.format(head),
        '{}. {} скрытых слов, {} догадок, {:.0f} с'.format(
            when.get(reason, 'проверка').capitalize(), audit.tokens, audit.guesses, seconds,
        ),
    ]
    if audit.jev_calls:
        lines.append('Jev: {} новых вызовов, ${:.3f}'.format(audit.jev_calls, audit.jev_usd))
    if not judged:
        lines.append('⚠️ Ключ Jev не настроен (TYPESAFE_API_KEY): пары не проверены.')

    # What opens the title is worst: the puzzle is solved by a wrong meaning.
    title = []
    for row in audit.reading:
        if row.get('title'):
            title.append('{} → {} (вся лемма «{}»)'.format(
                esc(', '.join(row['guesses'].split()[:3])), esc(row['surface']), esc(row['lemma']),
            ))
    if judged:
        for row in article_audit.root_flagged(audit):
            if row.get('title'):
                title.append('{} → {}'.format(esc(row['guess']), esc(row['surfaces'].split()[0])))
        for row in article_audit.lemma_flagged(audit):
            if row.get('title'):
                title.append('{}: в статье «{}», по смыслу «{}»'.format(
                    esc(row['surface']), esc(row['lemma']), esc(row['choice']),
                ))
    if title:
        lines += ['', '⚠️ <b>Открывают заголовок</b> ({}):'.format(len(title))] + title[:SHOW_TITLE]

    root: list[str] = []
    if judged:
        pairs = sum(len(group['rows']) for group in groups)
        root = ['', '<b>Открывается через корень, а значения разные</b>: {} пар в {} группах{}'.format(
            pairs, len(groups), ' (ещё {} решено раньше)'.format(decided) if decided else '',
        )]
        for number_, group in enumerate(groups[:SHOW_GROUPS], 1):
            shown = ', '.join(
                '{} → {}{}'.format(
                    esc(row['guess']), esc(row['surfaces'].split()[0]),
                    ' (как «{}»)'.format(esc(row['via'])) if row.get('via', row['reading']) != row['reading'] else '',
                )
                for row in group['rows'][:4]
            )
            more = ' и ещё {}'.format(len(group['rows']) - 4) if len(group['rows']) > 4 else ''
            root.append('{}. <code>{}</code>: {}{}'.format(number_, esc(group['cause']), shown, more))
        if len(groups) > SHOW_GROUPS:
            root.append('… и ещё {} групп'.format(len(groups) - SHOW_GROUPS))
    sections = []

    wrong = article_audit.lemma_flagged(audit) if judged else []
    lemma = ['', '<b>Неверная лемма в статье</b> ({}):'.format(len(wrong))] if judged else []
    lemma += [
        '{}: в статье «{}», по смыслу «{}»'.format(esc(row['surface']), esc(row['lemma']), esc(row['choice']))
        for row in wrong
    ]
    sections.append((lemma, SHOW_LEMMA, 2 if judged else 0))

    reading = ['', '<b>Второе чтение открывает всю лемму</b> ({}):'.format(len(audit.reading))]
    reading += [
        '{} → {} (вся лемма «{}» ×{})'.format(
            esc(', '.join(row['guesses'].split()[:3])), esc(row['surface']), esc(row['lemma']), row['lemma_count'],
        )
        for row in audit.reading
    ]
    sections.append((reading, SHOW_READING, 2))

    missed = [row for row in audit.rootless if article_audit._should_open(row)]
    rootless = ['', '<b>Не открывается, а должно</b> ({} из {} слов без корня):'.format(
        len(missed), len(audit.rootless),
    )] if judged else []
    rootless += [
        '{} ← {}'.format(
            esc(row['surfaces'].split()[0]),
            esc(', '.join(c['word'] for c in article_audit._should_open(row)[:3])),
        )
        for row in missed
    ]
    sections.append((rootless, SHOW_ROOTLESS, 2 if judged else 0))

    notes = ['', 'Не сделано: ' + esc('; '.join(audit.notes))] if audit.notes else []
    limits = [show for _, show, _ in sections]
    while True:
        body = lines + root
        for (section, _, header), limit in zip(sections, limits):
            if not section:
                continue
            items = section[header:]
            body += section[:header] + items[:limit]
            if len(items) > limit:
                body.append('… и ещё {}'.format(len(items) - limit))
        body += notes
        text = '\n'.join(body)
        if len(text) <= TELEGRAM_LIMIT or not any(limits):
            return text[:TELEGRAM_LIMIT]
        widest = max(range(len(limits)), key=lambda i: limits[i])
        limits[widest] -= 1
