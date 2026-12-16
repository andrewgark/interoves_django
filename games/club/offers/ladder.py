"""Предложения лесенок от пользователей (offer → accept в расписание)."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Optional

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from games.club.offers.profiles import (
    normalize_telegram_handle,
    profile_display_name,
    profile_ready_for_offers,
)
from games.console.games.ladder import (
    AUTHOR_TAG,
    TITLE_TAG,
    LadderSupportError,
    _normalize_intro,
    _parse_task_payload,
    attach_existing_task_group,
    build_checker_payload,
    get_ladder_game,
    list_ladder_rows,
    validate_ladder_content,
    withdraw_ladder_for_revision,
)
from games.daily.catalog.ladder import LADDER_GAME_ID, ladder_publish_at
from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    HintAttempt,
    LadderOffer,
    RaddleUiState,
    Task,
    TaskGroup,
)
from games.notifications.catalog import notifies_author
from games.puzzles.raddle.engine import ensure_raddle_assist_hints, parse_raddle_data

# Зарезервированные сегменты /ladder/<seg>/ — не генерировать как share_hash.
_RESERVED_LADDER_SEGMENTS = frozenset({
    'today', 'last', 'progress', 'results', 'teaser', 'o', 'share', 'offer',
})
_SHARE_HASH_RE = re.compile(r'^[a-f0-9]{16,32}$')


class LadderOfferError(Exception):
    """Ошибка операции с предложением лесенки."""


def _new_share_hash() -> str:
    from games.sections.placement_share import allocate_share_hash

    try:
        return allocate_share_hash()
    except RuntimeError as exc:
        raise LadderOfferError('Не удалось сгенерировать share_hash') from exc


def is_share_hash_segment(segment: str) -> bool:
    seg = (segment or '').strip().lower()
    if not seg or seg in _RESERVED_LADDER_SEGMENTS:
        return False
    return bool(_SHARE_HASH_RE.match(seg))


def get_offer_by_share_hash(share_hash: str) -> Optional[LadderOffer]:
    seg = (share_hash or '').strip().lower()
    if not is_share_hash_segment(seg):
        return None
    return (
        LadderOffer.objects.select_related('task_group', 'user', 'accepted_link')
        .filter(share_hash=seg)
        .first()
    )


def _task_for_offer(offer: LadderOffer) -> Optional[Task]:
    tg = offer.task_group
    # Prefetch cache (list_user_offers / list_sent_offers).
    cache = getattr(tg, '_prefetched_objects_cache', None) or {}
    if 'tasks' in cache:
        for t in tg.tasks.all():
            if str(t.number) == '1':
                return t
        return None
    return Task.objects.filter(task_group_id=offer.task_group_id, number='1').first()


def offer_title(offer: LadderOffer) -> str:
    """Название, как в шапке лесенки: своё (tags.title) или «От ПЕРВОЕ до ПОСЛЕДНЕЕ»."""
    task = _task_for_offer(offer) if offer.task_group_id else None
    if task is None:
        return ''
    custom = str((task.tags or {}).get(TITLE_TAG) or '').strip()
    if custom:
        return custom
    words = (parse_raddle_data(task) or {}).get('words') or []
    return 'От {} до {}'.format(words[0], words[-1]) if words else ''


def _offers_queryset_base():
    from django.db.models import Prefetch
    return LadderOffer.objects.select_related(
        'task_group', 'accepted_link', 'user', 'user__profile',
    ).prefetch_related(
        Prefetch('task_group__tasks', queryset=Task.objects.filter(number='1')),
    )


def _apply_content_to_task(
    task: Task,
    *,
    words: list[str],
    hints: list[str],
    emojis: list[str] | None,
    intro: str,
    author: str,
    mixed_script: bool,
    title: str | None = None,
) -> None:
    errors = validate_ladder_content(words, hints, emojis=emojis, mixed_script=mixed_script)
    if errors:
        raise LadderOfferError('; '.join(errors))
    payload = build_checker_payload(words, hints, emojis=emojis, mixed_script=mixed_script)
    checker = CheckerType.objects.get(id='raddle')
    tags = dict(task.tags or {})
    if author.strip():
        tags[AUTHOR_TAG] = author.strip()
    else:
        tags.pop(AUTHOR_TAG, None)
    # None — поле не прислали (старая вкладка): название не трогаем.
    if title is not None:
        if title.strip():
            tags[TITLE_TAG] = title.strip()
        else:
            tags.pop(TITLE_TAG, None)
    fields = {
        'task_type': 'raddle',
        'checker_id': checker.pk,
        'checker_data': json.dumps(payload, ensure_ascii=False),
        'answer': '\n'.join(payload['words']),
        'text': _normalize_intro(intro),
        'tags': tags,
        'points': 1,
        'max_attempts': None,
        'is_removed': False,
    }
    changed = [name for name, value in fields.items() if getattr(task, name) != value]
    for name in changed:
        setattr(task, name, fields[name])
    # Every save rotates attempt_revision, which keys players' offline packs and
    # fences a running recheck: «Сохранить» without changes must not touch the task.
    if changed or task.pk is None:
        task.save()
    ensure_raddle_assist_hints(task)


@dataclass
class OfferRow:
    id: int
    status: str
    status_label: str
    share_hash: str
    play_url: str
    results_url: str
    author: str
    title: str
    intro: str
    comment: str
    admin_note: str
    mixed_script: bool
    word_count: int
    words_preview: str
    words: list[str]
    hints: list[str]
    emojis: list[str]
    created_at: Optional[str]
    updated_at: Optional[str]
    sent_at: Optional[str]
    accepted_at: Optional[str]
    production_number: Optional[int]
    production_publish_date: Optional[str]
    can_edit: bool
    user_id: int
    user_name: str
    telegram_handle: str
    task_id: Optional[int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def serialize_offer(offer: LadderOffer) -> OfferRow:
    task = _task_for_offer(offer)
    payload = _parse_task_payload(task)
    prod_number = None
    prod_date = None
    if offer.accepted_link_id:
        try:
            prod_number = int(offer.accepted_link.number)
        except (TypeError, ValueError, AttributeError):
            prod_number = None
        if prod_number:
            pub = ladder_publish_at(get_ladder_game(), prod_number)
            prod_date = pub.date().isoformat() if pub else None
    profile = getattr(offer.user, 'profile', None)
    tg = normalize_telegram_handle(getattr(profile, 'telegram_handle', '') or '')
    user_name = profile_display_name(profile) if profile else offer.user.username

    def _iso(dt):
        return dt.isoformat() if dt else None

    return OfferRow(
        id=offer.pk,
        status=offer.status,
        status_label=offer.status_label,
        share_hash=offer.share_hash,
        play_url=offer.play_url(),
        results_url=offer.results_url(),
        author=payload.get('author') or offer.author or '',
        title=payload.get('title') or '',
        intro=payload.get('intro') if payload.get('intro') is not None else (offer.intro or ''),
        comment=offer.comment or '',
        admin_note=offer.admin_note or '',
        mixed_script=bool(payload.get('mixed_script') or offer.mixed_script),
        word_count=int(payload.get('word_count') or 0),
        words_preview=payload.get('words_preview') or '',
        words=list(payload.get('words') or []),
        hints=list(payload.get('hints') or []),
        emojis=list(payload.get('emojis') or []),
        created_at=_iso(offer.created_at),
        updated_at=_iso(offer.updated_at),
        sent_at=_iso(offer.sent_at),
        accepted_at=_iso(offer.accepted_at),
        production_number=prod_number,
        production_publish_date=prod_date,
        can_edit=offer.can_author_edit(),
        user_id=offer.user_id,
        user_name=user_name,
        telegram_handle=tg,
        task_id=task.pk if task else None,
    )


@transaction.atomic
def create_offer(user: User, *, author: str = '') -> LadderOffer:
    if not hasattr(user, 'profile'):
        raise LadderOfferError('Нужен профиль')
    ready, missing = profile_ready_for_offers(user.profile)
    if not ready:
        raise LadderOfferError('Профиль не заполнен: {}'.format(', '.join(missing)))
    checker = CheckerType.objects.get(id='raddle')
    display = author.strip() or profile_display_name(user.profile)
    task_group = TaskGroup.objects.create(
        label='ladder_offer:pending',
        checker=checker,
        points=1,
        max_attempts=3,
    )
    payload = build_checker_payload(
        ['ОДИН', 'ДВА'],
        ['Заглушечная подсказка, включающая первое слово ____ и загадывающая второе слово ...'],
        mixed_script=False,
    )
    tags = {AUTHOR_TAG: display} if display else {}
    task = Task.objects.create(
        task_group=task_group,
        number='1',
        task_type='raddle',
        checker=checker,
        checker_data=json.dumps(payload, ensure_ascii=False),
        answer='\n'.join(payload['words']),
        text='',
        tags=tags,
        points=1,
        max_attempts=None,
        is_removed=False,
    )
    ensure_raddle_assist_hints(task)
    offer = LadderOffer.objects.create(
        user=user,
        status=LadderOffer.STATUS_DRAFT,
        share_hash=_new_share_hash(),
        author=display,
        intro='',
        comment='',
        mixed_script=False,
        task_group=task_group,
    )
    return offer


@transaction.atomic
def update_offer_content(
    offer: LadderOffer,
    *,
    words: list[str],
    hints: list[str],
    emojis: list[str] | None = None,
    intro: str = '',
    author: str = '',
    comment: str = '',
    mixed_script: bool = False,
    title: str | None = None,
    allow_non_draft: bool = False,
    reset_actor_user: Optional[User] = None,
    played: bool = False,
) -> LadderOffer:
    """``allow_non_draft`` — правка админом в консоли или автором в Бездне.

    У задания, которое уже решают игроки (вышло в ежедневных, лежит в Бездне или
    выходило там и снято — ``played``), прогресс не стирается: если поменялись
    слова, посылки всех перепроверяются в фоне, а сохраняется только готовая
    лесенка. Остальным (черновик, превью у редакторов) любая правка сбрасывает
    прогресс: он хранит номера разгаданных слов.
    """
    if not allow_non_draft and not offer.can_author_edit():
        raise LadderOfferError('После отправки редактировать нельзя')
    task = _task_for_offer(offer)
    if task is None:
        raise LadderOfferError('Задание лесенки не найдено')
    old_checker_data = task.checker_data or ''
    # What a player's word is checked against: the words and whether mixed scripts count.
    old_check = (task.answer or '', bool(offer.mixed_script))
    _apply_content_to_task(
        task,
        words=words,
        hints=hints,
        emojis=emojis,
        intro=intro,
        author=author,
        mixed_script=mixed_script,
        title=title,
    )
    has_players = (
        played or offer.status == LadderOffer.STATUS_ABYSS or offer_is_production_published(offer)
    )
    if has_players or offer.status != LadderOffer.STATUS_DRAFT:
        # Unlike an autosaved draft, a puzzle players see must stay complete.
        _check_ready(task)
    offer.intro = _normalize_intro(intro)
    offer.author = (author or '').strip()
    offer.comment = (comment or '').strip()
    offer.mixed_script = bool(mixed_script)
    offer.save(update_fields=['intro', 'author', 'comment', 'mixed_script', 'updated_at'])
    puzzle_changed = old_checker_data != (task.checker_data or '')
    if has_players:
        from games.ops.workers.jobs.salad import enqueue_recheck_after_edit

        # Attempts store (word index, word): replaying them against the new words is exact.
        enqueue_recheck_after_edit(
            task=task, game=get_ladder_game(),
            answers_changed=old_check != (task.answer or '', bool(offer.mixed_script)),
        )
    elif puzzle_changed:
        # Raddle progress stores solved word indices and UI drafts for the current
        # puzzle. Any content edit, including one with the same word count, makes
        # those values stale for every preview actor.
        reset_all_raddle_progress(task=task, game_id=LADDER_GAME_ID)
    elif reset_actor_user is not None:
        reset_raddle_progress(
            task=task,
            game_id=LADDER_GAME_ID,
            user=reset_actor_user,
        )
    return offer


def prepare_for_publication(offer: LadderOffer) -> None:
    """Проверить черновик перед публикацией: в ежедневные или в Бездну."""
    if offer.status != LadderOffer.STATUS_DRAFT:
        raise LadderOfferError('Отправить можно только черновик')
    _check_ready(_task_for_offer(offer))


def _check_ready(task: Optional[Task]) -> None:
    """Лесенка готова для игроков: не меньше двух настоящих слов, без ошибок."""
    payload = _parse_task_payload(task)
    if (payload.get('word_count') or 0) < 2:
        raise LadderOfferError('Добавьте слова лесенки')
    errors = validate_ladder_content(
        payload.get('words') or [],
        payload.get('hints') or [],
        mixed_script=bool(payload.get('mixed_script')),
    )
    if errors:
        raise LadderOfferError('; '.join(errors))
    # Не отправлять заглушку.
    words = [w.upper() for w in (payload.get('words') or [])]
    if words == ['ОДИН', 'ДВА']:
        raise LadderOfferError('Замените слова-заглушки на настоящую лесенку')


@transaction.atomic
def send_offer(offer: LadderOffer) -> LadderOffer:
    prepare_for_publication(offer)
    offer.status = LadderOffer.STATUS_SENT
    offer.sent_at = timezone.now()
    offer.admin_note = ''
    offer.save(update_fields=['status', 'sent_at', 'admin_note', 'updated_at'])
    offer_id = offer.pk

    def _notify():
        try:
            from games.ops.telegram.bot.notify import notify_new_ladder_offer
            notify_new_ladder_offer(offer_id)
        except Exception:
            # Не валим отправку из‑за TG.
            import logging
            logging.getLogger('application').exception(
                'Failed to notify admin about ladder offer %s', offer_id,
            )

    transaction.on_commit(_notify)
    return offer


@notifies_author('offer.accepted', 'ladder')
@transaction.atomic
def accept_offer(offer: LadderOffer, *, at_number: int | None = None) -> LadderOffer:
    """Принять отправленную лесенку: привязать тот же TaskGroup к номеру в расписании."""
    from django.db import IntegrityError

    offer = (
        LadderOffer.objects.select_for_update()
        .select_related('task_group', 'accepted_link')
        .get(pk=offer.pk)
    )
    if offer.status != LadderOffer.STATUS_SENT:
        raise LadderOfferError('Принять можно только отправленную лесенку')
    if offer.accepted_link_id:
        # Отправленное предложение слота не держит: revision его снимает.
        raise LadderOfferError('Предложение уже стоит в расписании №{}'.format(offer.accepted_link.number))
    # Public results exclude TaskGroup.authors; without this relation the
    # submitter shows up in the standings of their own ladder.
    if getattr(offer.user, 'profile', None) is not None:
        offer.task_group.authors.add(offer.user.profile)
    rows = list_ladder_rows()
    max_num = max((r.number for r in rows), default=0)
    target = at_number if at_number is not None else (max_num + 1)
    try:
        link = attach_existing_task_group(offer.task_group, at_number=target)
    except LadderSupportError as exc:
        raise LadderOfferError(str(exc)) from exc
    except IntegrityError as exc:
        raise LadderOfferError(
            'Конфликт номера в расписании — обновите страницу и повторите'
        ) from exc
    from games.sections.placement_share import adopt_offer_share_hash
    adopt_offer_share_hash(link, offer.share_hash)
    offer.accepted_link = link
    offer.status = LadderOffer.STATUS_ACCEPTED
    offer.accepted_at = timezone.now()
    offer.save(update_fields=['accepted_link', 'status', 'accepted_at', 'updated_at'])
    return offer


@notifies_author('offer.returned', 'ladder')
@transaction.atomic
def request_revision(offer: LadderOffer, *, admin_note: str = '') -> LadderOffer:
    # Under the lock accept takes: a concurrent accept must not leave a draft with a slot.
    offer = LadderOffer.objects.select_for_update().select_related('accepted_link').get(pk=offer.pk)
    if offer.status not in (LadderOffer.STATUS_SENT, LadderOffer.STATUS_ACCEPTED):
        raise LadderOfferError('На доработку можно отправить только отправленную или принятую')
    # Вышедший выпуск остаётся принятым (withdraw бросает ошибку); правки в нём —
    # через staff allow_non_draft.
    # Будущий выпуск уходит из расписания целиком: слот удаляется, следующие
    # сдвигаются. После доработки и повторного accept он встаёт заново.
    if offer.accepted_link_id:
        try:
            withdrawn = withdraw_ladder_for_revision(offer.accepted_link)
        except LadderSupportError as exc:
            raise LadderOfferError(str(exc)) from exc
        if withdrawn:
            offer.refresh_from_db()
    offer.status = LadderOffer.STATUS_DRAFT
    offer.admin_note = (admin_note or '').strip()
    offer.save(update_fields=['status', 'admin_note', 'updated_at'])
    return offer


def list_user_offers(user: User) -> list[OfferRow]:
    qs = _offers_queryset_base().filter(user=user).order_by('-updated_at')
    return [serialize_offer(o) for o in qs]


def list_user_authored_ladders(user: User) -> list[dict[str, Any]]:
    """Published ladders that name ``user`` among their authors but came from no offer of theirs.

    Rows have the keys the "Мои Лесенки" list reads from an offer; ``play_url``
    is the slot's own share hash, which opens the ladder after it leaves the
    free archive window too.
    """
    from django.db.models import Prefetch

    from games.daily.catalog.ladder import is_ladder_number_published
    from games.models import GameTaskGroup
    from games.sections.paths import section_play_path

    try:
        game = get_ladder_game()
    except LadderSupportError:
        return []
    links = (
        GameTaskGroup.objects.filter(
            game=game, is_deferred=False, task_group__authors__user=user,
        )
        .exclude(task_group__ladder_offer__user=user)
        .select_related('task_group')
        .prefetch_related(
            Prefetch('task_group__tasks', queryset=Task.objects.filter(number='1')),
        )
        .distinct()
    )
    rows = []
    for link in links:
        try:
            number = int(link.number)
        except (TypeError, ValueError):
            continue
        if not is_ladder_number_published(game, number):
            continue
        if not link.share_hash:
            link.save(update_fields=['share_hash'])  # save() allocates it
        task = next(iter(link.task_group.tasks.all()), None)
        payload = _parse_task_payload(task)
        published_at = ladder_publish_at(game, number)
        rows.append({
            'id': 'slot-{}'.format(link.pk),
            'kind': 'slot',
            'status_label': 'Вышла',
            'share_hash': link.share_hash,
            'play_url': section_play_path(LADDER_GAME_ID, link.share_hash),
            'production_number': number,
            'production_publish_date': published_at.date().isoformat() if published_at else None,
            'admin_note': '',
            'word_count': int(payload.get('word_count') or 0),
            'words_preview': payload.get('words_preview') or '',
            'words': list(payload.get('words') or []),
            'can_edit': False,
        })
    rows.sort(key=lambda row: -row['production_number'])
    return rows


def list_sent_offers() -> list[OfferRow]:
    qs = (
        _offers_queryset_base()
        .filter(status=LadderOffer.STATUS_SENT)
        .order_by('-sent_at', '-updated_at')
    )
    return [serialize_offer(o) for o in qs]


def list_revision_offers() -> list[OfferRow]:
    qs = (
        _offers_queryset_base()
        .filter(status=LadderOffer.STATUS_DRAFT, sent_at__isnull=False)
        .order_by('-updated_at')
    )
    return [serialize_offer(o) for o in qs]


def offer_for_link(link_id: int) -> Optional[LadderOffer]:
    return (
        _offers_queryset_base()
        .filter(accepted_link_id=link_id)
        .first()
    )


def offers_by_link_ids(link_ids: list[int]) -> dict[int, OfferRow]:
    if not link_ids:
        return {}
    qs = _offers_queryset_base().filter(accepted_link_id__in=link_ids)
    return {o.accepted_link_id: serialize_offer(o) for o in qs if o.accepted_link_id}


@transaction.atomic
def reset_raddle_progress(
    *,
    task: Task,
    game_id: str = LADDER_GAME_ID,
    user: Optional[User] = None,
    team=None,
    anon_key: Optional[str] = None,
) -> int:
    """Атомарно удалить прогресс и UI-черновики актора по заданию."""
    from games.models import Game
    try:
        game = Game.objects.get(pk=game_id)
    except Game.DoesNotExist as exc:
        raise LadderOfferError('Игра не найдена') from exc

    attempt_qs = Attempt.manager.filter(task=task, game=game)
    chain_qs = ChainTaskState.objects.filter(task=task, game=game)
    ui_qs = RaddleUiState.objects.filter(task=task, game=game)
    hint_ids = list(task.hints.values_list('id', flat=True))
    hint_qs = HintAttempt.objects.filter(hint_id__in=hint_ids) if hint_ids else HintAttempt.objects.none()

    if team is not None:
        attempt_qs = attempt_qs.filter(team=team, user__isnull=True, anon_key__isnull=True)
        chain_qs = chain_qs.filter(team=team, user__isnull=True, anon_key__isnull=True)
        ui_qs = ui_qs.filter(team=team, user__isnull=True, anon_key__isnull=True)
        hint_qs = hint_qs.filter(team=team, user__isnull=True, anon_key__isnull=True)
    elif user is not None:
        attempt_qs = attempt_qs.filter(user=user, team__isnull=True, anon_key__isnull=True)
        chain_qs = chain_qs.filter(user=user, team__isnull=True, anon_key__isnull=True)
        ui_qs = ui_qs.filter(user=user, team__isnull=True, anon_key__isnull=True)
        hint_qs = hint_qs.filter(user=user, team__isnull=True, anon_key__isnull=True)
    elif anon_key:
        attempt_qs = attempt_qs.filter(anon_key=anon_key, team__isnull=True, user__isnull=True)
        chain_qs = chain_qs.filter(anon_key=anon_key, team__isnull=True, user__isnull=True)
        ui_qs = ui_qs.filter(anon_key=anon_key, team__isnull=True, user__isnull=True)
        hint_qs = hint_qs.filter(anon_key=anon_key, team__isnull=True, user__isnull=True)
    else:
        raise LadderOfferError('Нужен актор для сброса')

    n = attempt_qs.count()
    # Chain.last_attempt → SET_NULL, можно удалять attempts.
    chain_qs.delete()
    ui_qs.delete()
    hint_qs.delete()
    attempt_qs.delete()
    from games.daily.timing.reset import delete_progress_timing
    delete_progress_timing(
        game=game, task_group=task.task_group, team=team, user=user, anon_key=anon_key,
    )
    from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
    reconcile_task_group_actors(
        game_id=game_id,
        task_group_id=task.task_group_id,
        actor_keys={(
            team.pk if team is not None else None,
            user.pk if user is not None else None,
            anon_key,
        )},
        # Only this actor's attempts went away, so only its completion can
        # change. Re-checking every actor of the group made each Ladder
        # tutorial visit (it resets the board) cost ~1000 queries and 2-5 s.
        include_group_actors=False,
    )
    # attempt_revision is task-wide. Do not rotate it for an actor-scoped
    # reset: that would make other actors' still-valid attempts look stale.
    return n


@transaction.atomic
def reset_all_raddle_progress(
    *,
    task: Task,
    game_id: str = LADDER_GAME_ID,
) -> dict[str, int]:
    """Сбросить прогресс всех акторов по заданию (попытки, chain, подсказки)."""
    from games.models import Game
    try:
        game = Game.objects.get(pk=game_id)
    except Game.DoesNotExist as exc:
        raise LadderOfferError('Игра не найдена') from exc

    attempt_qs = Attempt.manager.filter(task=task, game=game)
    chain_qs = ChainTaskState.objects.filter(task=task, game=game)
    ui_qs = RaddleUiState.objects.filter(task=task, game=game)
    hint_ids = list(task.hints.values_list('id', flat=True))
    hint_qs = (
        HintAttempt.objects.filter(hint_id__in=hint_ids)
        if hint_ids
        else HintAttempt.objects.none()
    )
    actor_keys = set()
    ui_state_qs = RaddleUiState.objects.filter(task=task, game=game)
    for queryset in (attempt_qs, chain_qs, ui_state_qs):
        actor_keys.update(
            (team_id, user_id, anon_key)
            for team_id, user_id, anon_key in queryset.filter(
                replay_slot__isnull=True,
            ).values_list('team_id', 'user_id', 'anon_key')
        )
    from games.models import PlayerCompletedGame
    actor_keys.update(
        (team_id, user_id, anon_key)
        for team_id, user_id, anon_key in PlayerCompletedGame.objects.filter(
            game=game, task_group=task.task_group,
        ).values_list('team_id', 'user_id', 'anon_key')
    )
    n_attempts = attempt_qs.count()
    n_chains = chain_qs.count()
    n_ui_states = ui_qs.count()
    n_hints = hint_qs.count()
    chain_qs.delete()
    ui_qs.delete()
    hint_qs.delete()
    attempt_qs.delete()
    from games.daily.timing.reset import delete_progress_timing
    delete_progress_timing(game=game, task_group=task.task_group, everyone=True)
    from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
    reconcile_task_group_actors(
        game_id=game_id,
        task_group_id=task.task_group_id,
        actor_keys=actor_keys,
    )
    Task.objects.filter(pk=task.pk).update(attempt_revision=uuid.uuid4())
    return {
        'attempts': n_attempts,
        'chains': n_chains,
        'ui_states': n_ui_states,
        'hint_attempts': n_hints,
    }


def offer_is_production_published(offer: LadderOffer, *, now=None) -> bool:
    """Принятая лесенка уже вышла по расписанию (МСК)."""
    if not offer.accepted_link_id:
        return False
    try:
        number = int(offer.accepted_link.number)
    except (TypeError, ValueError, AttributeError):
        return False
    from games.daily.catalog.ladder import is_ladder_number_published
    return is_ladder_number_published(get_ladder_game(), number, now)


def can_access_offer_hash(offer: LadderOffer, user, *, now=None) -> bool:
    """A valid opaque hash remains public throughout the offer lifecycle.

    Publication embargoes apply to numeric schedule URLs, not to explicit share
    links.  Keeping this helper separate from the numeric publication check is
    important when an accepted offer points at a future schedule slot.
    """
    return True


def dashboard_offers_context() -> dict[str, Any]:
    offers = list_sent_offers()
    revisions = list_revision_offers()
    return {
        'sent_offers': offers,
        'sent_offers_json': [o.to_dict() for o in offers],
        'revision_offers': revisions,
        'revision_offers_json': [o.to_dict() for o in revisions],
    }
