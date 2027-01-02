"""Предложения салатиков от пользователей (идея или полный пазл → accept)."""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Optional

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from games.abyss.service import drops_fallback
from games.club.offers.profiles import (
    normalize_telegram_handle,
    profile_display_name,
    profile_ready_for_offers,
)
from games.console.games.salad import (
    WordSaladSupportError,
    attach_existing_task_group,
    ensure_word_salad_game,
    get_word_salad_game,
    list_word_salad_rows,
    withdraw_word_salad_for_revision,
)
from games.daily.catalog.word_salad import word_salad_publish_at
from games.daily.page.section import WORD_SALAD_GAME_ID
from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    Task,
    TaskGroup,
    WordSaladOffer,
)
from games.notifications.catalog import notifies_author
from games.puzzles.salad.rules import (
    apply_words_unordered_tag,
    format_grid_text,
    format_words_text,
    parse_grid,
    parse_near_words,
    parse_rare_words,
    parse_task_data,
    parse_words,
    serialize_task_data,
    task_data_signature,
    validate_puzzle,
    words_keep_order,
)

_RESERVED_SALAD_SEGMENTS = frozenset({
    'today', 'last', 'progress', 'results', 'teaser', 'o', 'share', 'offer',
})
_SHARE_HASH_RE = re.compile(r'^[a-f0-9]{16,32}$')
_PLACEHOLDER_GRID = ['A', 'B', 'C', 'D', 'H', 'G', 'F', 'E', 'I', 'J', 'K', 'L', 'P', 'O', 'N', 'M']
_PLACEHOLDER_WORDS = ['ABCDEFGHIJKLMNOP']
# A new grid makes every player's finds meaningless: their paths spell other words.
GRID_LOCKED_ERROR = (
    'Салатик выходил в Бездне, и в его сетке искали слова: её не поменять. '
    'Тему, слова, находки вне зачёта и «почти ответы» править можно, а новую сетку — выложить новым Салатиком.'
)
AUTHOR_TAG = 'author'


def apply_author_tag(task: Task, author: str) -> None:
    tags = dict(task.tags or {})
    value = (author or '').strip()
    if value:
        tags[AUTHOR_TAG] = value
    else:
        tags.pop(AUTHOR_TAG, None)
    task.tags = tags


class WordSaladOfferError(Exception):
    """Ошибка операции с предложением салатика."""


class GridLockedError(WordSaladOfferError):
    """Сетку Салатика, который уже решали игроки, не поменять."""


def _new_share_hash() -> str:
    from games.sections.placement_share import allocate_share_hash

    try:
        return allocate_share_hash()
    except RuntimeError as exc:
        raise WordSaladOfferError('Не удалось сгенерировать share_hash') from exc


def is_share_hash_segment(segment: str) -> bool:
    seg = (segment or '').strip().lower()
    if not seg or seg in _RESERVED_SALAD_SEGMENTS:
        return False
    return bool(_SHARE_HASH_RE.match(seg))


def get_offer_by_share_hash(share_hash: str) -> Optional[WordSaladOffer]:
    seg = (share_hash or '').strip().lower()
    if not is_share_hash_segment(seg):
        return None
    return (
        WordSaladOffer.objects.select_related('task_group', 'user', 'accepted_link')
        .filter(
            share_hash=seg,
            kind=WordSaladOffer.KIND_FULL,
            task_group__isnull=False,
        )
        .first()
    )


def _task_for_offer(offer: WordSaladOffer) -> Optional[Task]:
    if not offer.task_group_id:
        return None
    tg = offer.task_group
    cache = getattr(tg, '_prefetched_objects_cache', None) or {}
    if 'tasks' in cache:
        for t in tg.tasks.all():
            if str(t.number) == '1':
                return t
        return None
    return Task.objects.filter(task_group_id=offer.task_group_id, number='1').first()


def _offers_queryset_base():
    return WordSaladOffer.objects.select_related(
        'task_group', 'accepted_link', 'user', 'user__profile',
    )


def _is_placeholder(grid, words) -> bool:
    if list(grid) != _PLACEHOLDER_GRID:
        return False
    normalized = [''.join(ch for ch in str(w).upper() if ch.isalpha()) for w in words]
    return normalized == _PLACEHOLDER_WORDS


def _puzzle_is_playable(offer: WordSaladOffer, task: Optional[Task]) -> bool:
    if offer.kind != WordSaladOffer.KIND_FULL or task is None:
        return False
    try:
        grid, words = parse_task_data(task.checker_data, '')
        if _is_placeholder(grid, words):
            return False
        validate_puzzle(grid, words)
        return True
    except ValueError:
        return False


def _ensure_full_task(offer: WordSaladOffer) -> Task:
    task = _task_for_offer(offer)
    if task is None:
        raise WordSaladOfferError('Задание салатика не найдено')
    return task


def _apply_theme(task: Task, theme: str) -> None:
    task.theme = (theme or '').strip()[:500]


def _placeholder_checker_data() -> str:
    return serialize_task_data(_PLACEHOLDER_GRID, _PLACEHOLDER_WORDS)


def _try_apply_draft_puzzle(
    task: Task, *, theme: str, grid_text: str, words_text: str, rare_words_text: str,
    near_words_text: str = '',
) -> None:
    _apply_theme(task, theme)
    try:
        grid = parse_grid(grid_text)
        words = parse_words(words_text)
        parse_rare_words(rare_words_text)
        parse_near_words(near_words_text)
        checker_data = serialize_task_data(grid, words, rare_words_text, near_words_text)
    except ValueError:
        # Не оставляем предыдущий валидный пазл: иначе hash/send смотрят в устаревший checker_data.
        task.checker_data = _placeholder_checker_data()
        task.answer = ''
        task.save(update_fields=['theme', 'checker_data', 'answer'])
        return
    task.checker_data = checker_data
    task.answer = ''
    task.save(update_fields=['theme', 'checker_data', 'answer'])


def _salad_game():
    """Game, в котором записаны посылки всех Салатиков; None — нет игры (нет и игроков)."""
    from games.models import Game

    return Game.objects.filter(pk=WORD_SALAD_GAME_ID).first()


def _checked_checker_data(offer: WordSaladOffer) -> str:
    """checker_data готового Салатика из полей предложения; ошибка — с текстом для автора."""
    try:
        grid, words = validate_puzzle(
            offer.grid_text, offer.words_text, offer.rare_words_text, offer.near_words_text,
        )
    except ValueError as exc:
        if not (offer.grid_text or '').strip() and not (offer.words_text or '').strip():
            raise WordSaladOfferError('Замените заглушку на настоящий салатик') from exc
        raise WordSaladOfferError(str(exc)) from exc
    if _is_placeholder(grid, words):
        raise WordSaladOfferError('Замените заглушку на настоящий салатик')
    if not (offer.theme or '').strip():
        raise WordSaladOfferError('Укажите тему')
    return serialize_task_data(grid, words, offer.rare_words_text, offer.near_words_text)


def _apply_ready_puzzle(task: Task, offer: WordSaladOffer, *, keep_grid: bool = False) -> bool:
    """В задание попадает только готовый Салатик, неполный — ошибка.

    True — изменились сетка или списки слов. Иначе checker_data не трогаем: в нём
    снимок словаря, который пишет перепроверка. ``keep_grid`` — другая сетка — GridLockedError.
    """
    checker_data = _checked_checker_data(offer)
    if keep_grid and parse_task_data(checker_data, '')[0] != parse_task_data(task.checker_data, task.answer)[0]:
        raise GridLockedError(GRID_LOCKED_ERROR)
    previous_theme = task.theme
    _apply_theme(task, offer.theme)
    fields = ['theme'] if task.theme != previous_theme else []
    changed = task_data_signature(checker_data) != task_data_signature(task.checker_data, task.answer)
    if changed:
        task.checker_data = checker_data
        task.answer = ''
        fields += ['checker_data', 'answer']
    if fields:
        task.save(update_fields=fields)
    return changed


@dataclass
class OfferRow:
    id: int
    kind: str
    kind_label: str
    status: str
    status_label: str
    share_hash: str
    play_url: str
    theme: str
    author: str
    idea_text: str
    suggested_words: str
    grid_text: str
    words_text: str
    rare_words_text: str
    near_words_text: str
    words_unordered: bool
    comment: str
    admin_note: str
    created_at: Optional[str]
    updated_at: Optional[str]
    sent_at: Optional[str]
    accepted_at: Optional[str]
    production_number: Optional[int]
    production_publish_date: Optional[str]
    can_edit: bool
    is_playable: bool
    user_id: int
    user_name: str
    telegram_handle: str
    task_id: Optional[int]
    accepted_link_id: Optional[int]
    converted_from_id: Optional[int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def serialize_offer(offer: WordSaladOffer) -> OfferRow:
    task = _task_for_offer(offer)
    grid_text = offer.grid_text or ''
    words_text = offer.words_text or ''
    if not grid_text.strip() and not words_text.strip() and task is not None:
        try:
            grid, words = parse_task_data(task.checker_data, '')
            if not _is_placeholder(grid, words):
                grid_text = format_grid_text(grid)
                words_text = format_words_text(words)
        except ValueError:
            pass
    prod_number = None
    prod_date = None
    if offer.accepted_link_id:
        try:
            prod_number = int(offer.accepted_link.number)
        except (TypeError, ValueError, AttributeError):
            prod_number = None
        if prod_number:
            try:
                game = get_word_salad_game()
            except WordSaladSupportError:
                game = None
            if game is not None:
                pub = word_salad_publish_at(game, prod_number)
                prod_date = pub.date().isoformat() if pub else None
    profile = getattr(offer.user, 'profile', None)
    tg = normalize_telegram_handle(getattr(profile, 'telegram_handle', '') or '')
    user_name = profile_display_name(profile) if profile else offer.user.username
    author = ''
    if task is not None:
        author = str((task.tags or {}).get(AUTHOR_TAG) or '')
    author = author or offer.author or ''

    def _iso(dt):
        return dt.isoformat() if dt else None

    return OfferRow(
        id=offer.pk,
        kind=offer.kind,
        kind_label=offer.kind_label,
        status=offer.status,
        status_label=offer.status_label,
        share_hash=offer.share_hash,
        play_url=offer.play_url() if _puzzle_is_playable(offer, task) else '',
        theme=offer.theme or '',
        author=author,
        idea_text=offer.idea_text or '',
        suggested_words=offer.suggested_words or '',
        grid_text=grid_text,
        words_text=words_text,
        rare_words_text=offer.rare_words_text or '',
        near_words_text=offer.near_words_text or '',
        words_unordered=task is not None and words_keep_order(task),
        comment=offer.comment or '',
        admin_note=offer.admin_note or '',
        created_at=_iso(offer.created_at),
        updated_at=_iso(offer.updated_at),
        sent_at=_iso(offer.sent_at),
        accepted_at=_iso(offer.accepted_at),
        production_number=prod_number,
        production_publish_date=prod_date,
        can_edit=offer.can_author_edit(),
        is_playable=_puzzle_is_playable(offer, task),
        user_id=offer.user_id,
        user_name=user_name,
        telegram_handle=tg,
        task_id=task.pk if task else None,
        accepted_link_id=offer.accepted_link_id,
        converted_from_id=offer.converted_from_id,
    )


def _parse_kind(kind: str) -> str:
    value = (kind or WordSaladOffer.KIND_FULL).strip().lower()
    if value not in (WordSaladOffer.KIND_IDEA, WordSaladOffer.KIND_FULL):
        raise WordSaladOfferError('Неизвестный тип предложения')
    return value


@transaction.atomic
def create_offer(user: User, *, kind: str = WordSaladOffer.KIND_FULL) -> WordSaladOffer:
    if not hasattr(user, 'profile'):
        raise WordSaladOfferError('Нужен профиль')
    ready, missing = profile_ready_for_offers(user.profile)
    if not ready:
        raise WordSaladOfferError('Профиль не заполнен: {}'.format(', '.join(missing)))
    kind = _parse_kind(kind)
    display = profile_display_name(user.profile)
    if kind == WordSaladOffer.KIND_IDEA:
        return WordSaladOffer.objects.create(
            user=user,
            kind=kind,
            status=WordSaladOffer.STATUS_DRAFT,
            share_hash=_new_share_hash(),
            author=display,
        )
    try:
        checker = CheckerType.objects.get(id='word_salad')
    except CheckerType.DoesNotExist as exc:
        raise WordSaladOfferError('Тип проверки word_salad не найден') from exc
    task_group = TaskGroup.objects.create(
        label='salad_offer:pending',
        checker=checker,
        points=1,
        max_attempts=None,
        is_18_plus=False,
    )
    tags = {AUTHOR_TAG: display} if display else {}
    Task.objects.create(
        task_group=task_group,
        number='1',
        task_type='word_salad',
        checker=checker,
        checker_data=_placeholder_checker_data(),
        answer='',
        text='',
        tags=tags,
        points=1,
        max_attempts=None,
        is_removed=False,
    )
    return WordSaladOffer.objects.create(
        user=user,
        kind=kind,
        status=WordSaladOffer.STATUS_DRAFT,
        share_hash=_new_share_hash(),
        task_group=task_group,
        author=display,
    )


@transaction.atomic
def update_offer_content(
    offer: WordSaladOffer,
    *,
    theme: str = '',
    idea_text: str = '',
    suggested_words: str = '',
    grid_text: str = '',
    words_text: str = '',
    rare_words_text: str = '',
    near_words_text: str | None = '',
    words_unordered: bool | None = None,
    comment: str = '',
    author: str | None = None,
    allow_non_draft: bool = False,
    played: bool = False,
) -> WordSaladOffer:
    """``near_words_text=None`` keeps the offer's stored near-answers.

    ``words_unordered=None`` keeps the stored «Слова не по алфавиту» flag.

    ``allow_non_draft`` — правка админом в консоли или автором в Бездне. Тогда
    сохраняется только готовый Салатик, и если поменялись ответы, находки вне зачёта или
    почти ответы, посылки всех игроков перепроверяются в фоне.

    ``played`` — Салатик выходил в Бездне и его решали (автор правит его в Бездне
    или снятым черновиком): сетку не поменять, и даже у черновика в задание идёт
    только готовый Салатик, а новые ответы перепроверяют игроков. Неготовый
    черновик остаётся в предложении, игроки решают последний готовый.
    """
    if not allow_non_draft and not offer.can_author_edit():
        raise WordSaladOfferError('После отправки редактировать нельзя')
    offer.theme = (theme or '').strip()
    offer.comment = (comment or '').strip()
    if author is not None:
        offer.author = (author or '').strip()
    if offer.kind == WordSaladOffer.KIND_IDEA:
        offer.idea_text = (idea_text or '').strip()
        offer.suggested_words = (suggested_words or '').strip()
        idea_fields = [
            'theme', 'idea_text', 'suggested_words', 'comment', 'updated_at',
        ]
        if author is not None:
            idea_fields.append('author')
        offer.save(update_fields=idea_fields)
        return offer
    offer.grid_text = grid_text or ''
    offer.words_text = words_text or ''
    offer.rare_words_text = rare_words_text or ''
    if near_words_text is not None:
        offer.near_words_text = near_words_text
    task = _ensure_full_task(offer)
    is_draft = offer.status == WordSaladOffer.STATUS_DRAFT
    # Someone besides the author plays this task: it only changes into a ready puzzle.
    has_players = played or not is_draft
    answers_changed = False
    if not has_players:
        _try_apply_draft_puzzle(
            task,
            theme=offer.theme,
            grid_text=offer.grid_text,
            words_text=offer.words_text,
            rare_words_text=offer.rare_words_text,
            near_words_text=offer.near_words_text,
        )
    elif is_draft:
        try:
            answers_changed = _apply_ready_puzzle(task, offer, keep_grid=True)
        except GridLockedError:
            raise
        except WordSaladOfferError:
            pass  # An unfinished draft stays on the offer; players keep the last ready puzzle.
    else:
        answers_changed = _apply_ready_puzzle(task, offer, keep_grid=played)
    tags_before = dict(task.tags or {})
    if author is not None:
        apply_author_tag(task, offer.author)
    if words_unordered is not None:
        apply_words_unordered_tag(task, words_unordered)
    # A save rotates attempt_revision (the recheck fence): only when the tags changed.
    if dict(task.tags or {}) != tags_before:
        task.save(update_fields=['tags'])
    full_fields = [
        'theme', 'grid_text', 'words_text', 'rare_words_text', 'near_words_text',
        'comment', 'updated_at',
    ]
    if author is not None:
        full_fields.append('author')
    offer.save(update_fields=full_fields)
    game = _salad_game() if has_players else None
    if game is not None:
        from games.ops.workers.jobs.salad import enqueue_recheck_after_edit

        # После всех Task.save: каждое меняет attempt_revision, по которой перепроверка отсекает старое.
        enqueue_recheck_after_edit(
            task=task, game=game, answers_changed=answers_changed, include_dictionary_scan=True,
        )
    return offer


def prepare_for_publication(offer: WordSaladOffer) -> None:
    """Проверить черновик и записать сетку в задание: перед отправкой в ежедневные или в Бездну."""
    if offer.status != WordSaladOffer.STATUS_DRAFT:
        raise WordSaladOfferError('Отправить можно только черновик')
    if offer.kind == WordSaladOffer.KIND_IDEA:
        if not (offer.theme or '').strip():
            raise WordSaladOfferError('Укажите тему')
        if not (offer.idea_text or '').strip():
            raise WordSaladOfferError('Опишите идею')
    else:
        checker_data = _checked_checker_data(offer)
        task = _ensure_full_task(offer)
        _apply_theme(task, offer.theme)
        task.checker_data = checker_data
        task.answer = ''
        task.save(update_fields=['theme', 'checker_data', 'answer'])
        from games.ops.workers.jobs.salad import enqueue_word_salad_recheck

        # Attempts by hash, in the Abyss or in the schedule are all the salad
        # game's: a puzzle taken back and published again rechecks its players.
        game = _salad_game()
        if game is not None:
            enqueue_word_salad_recheck(task=task, game=game, include_dictionary_scan=True)


@transaction.atomic
def send_offer(offer: WordSaladOffer) -> WordSaladOffer:
    prepare_for_publication(offer)
    offer.status = WordSaladOffer.STATUS_SENT
    offer.sent_at = timezone.now()
    offer.admin_note = ''
    offer.save(update_fields=['status', 'sent_at', 'admin_note', 'updated_at'])
    offer_id = offer.pk

    def _notify():
        try:
            from games.ops.telegram.bot.notify import notify_new_word_salad_offer
            notify_new_word_salad_offer(offer_id)
        except Exception:
            import logging
            logging.getLogger('application').exception(
                'Failed to notify admin about word salad offer %s', offer_id,
            )

    transaction.on_commit(_notify)
    return offer


@notifies_author('offer.accepted', 'salad')
@drops_fallback('salad')
@transaction.atomic
def accept_offer(offer: WordSaladOffer, *, at_number: int | None = None) -> WordSaladOffer:
    from django.db import IntegrityError

    offer = (
        WordSaladOffer.objects.select_for_update()
        .select_related('task_group', 'accepted_link')
        .get(pk=offer.pk)
    )
    if offer.status != WordSaladOffer.STATUS_SENT:
        raise WordSaladOfferError('Принять можно только отправленный салатик')
    if offer.accepted_link_id:
        # Отправленное предложение слота не держит: revision его снимает.
        raise WordSaladOfferError('Предложение уже стоит в расписании №{}'.format(offer.accepted_link.number))
    if offer.kind == WordSaladOffer.KIND_IDEA:
        offer.status = WordSaladOffer.STATUS_ACCEPTED
        offer.accepted_at = timezone.now()
        offer.save(update_fields=['status', 'accepted_at', 'updated_at'])
        return offer
    # The profile "Автор" section and public results (which exclude the
    # submitter) both read TaskGroup.authors, not the textual author tag.
    if getattr(offer.user, 'profile', None) is not None:
        offer.task_group.authors.add(offer.user.profile)
    task = _ensure_full_task(offer)
    try:
        grid, words = parse_task_data(task.checker_data, '')
        validate_puzzle(grid, words)
    except ValueError as exc:
        raise WordSaladOfferError(str(exc)) from exc
    apply_author_tag(task, offer.author)
    task.save(update_fields=['tags'])
    ensure_word_salad_game()
    rows = list_word_salad_rows()
    max_num = max((r.number for r in rows), default=0)
    target = at_number if at_number is not None else (max_num + 1)
    try:
        link = attach_existing_task_group(offer.task_group, at_number=target)
    except WordSaladSupportError as exc:
        raise WordSaladOfferError(str(exc)) from exc
    except IntegrityError as exc:
        raise WordSaladOfferError(
            'Конфликт номера в расписании — обновите страницу и повторите'
        ) from exc
    from games.sections.placement_share import adopt_offer_share_hash
    adopt_offer_share_hash(link, offer.share_hash)
    offer.accepted_link = link
    offer.status = WordSaladOffer.STATUS_ACCEPTED
    offer.accepted_at = timezone.now()
    offer.save(update_fields=['accepted_link', 'status', 'accepted_at', 'updated_at'])
    return offer


@notifies_author('offer.returned', 'salad')
@drops_fallback('salad')
@transaction.atomic
def request_revision(offer: WordSaladOffer, *, admin_note: str = '') -> WordSaladOffer:
    # Under the lock accept takes: a concurrent accept must not leave a draft with a slot.
    offer = WordSaladOffer.objects.select_for_update().select_related('accepted_link').get(pk=offer.pk)
    if offer.status not in (WordSaladOffer.STATUS_SENT, WordSaladOffer.STATUS_ACCEPTED):
        raise WordSaladOfferError('На доработку можно отправить только отправленный или принятый')
    # Будущий выпуск уходит из расписания целиком: слот удаляется, следующие
    # сдвигаются. После доработки и повторного accept он встаёт заново.
    if offer.accepted_link_id:
        try:
            withdrawn = withdraw_word_salad_for_revision(offer.accepted_link)
        except WordSaladSupportError as exc:
            raise WordSaladOfferError(str(exc)) from exc
        if withdrawn:
            offer.refresh_from_db()
    offer.status = WordSaladOffer.STATUS_DRAFT
    offer.admin_note = (admin_note or '').strip()
    offer.save(update_fields=['status', 'admin_note', 'updated_at'])
    return offer


def list_user_offers(user: User) -> list[OfferRow]:
    qs = _offers_queryset_base().filter(user=user).order_by('-updated_at')
    return [serialize_offer(o) for o in qs]


@transaction.atomic
def convert_accepted_idea(offer: WordSaladOffer) -> WordSaladOffer:
    """Create an editable 4x4 draft from an accepted idea."""
    offer = WordSaladOffer.objects.select_for_update().get(pk=offer.pk)
    if offer.kind != WordSaladOffer.KIND_IDEA or offer.status != WordSaladOffer.STATUS_ACCEPTED:
        raise WordSaladOfferError('Превратить можно только принятую идею')
    existing = offer.converted_offers.filter(
        kind=WordSaladOffer.KIND_FULL,
        status=WordSaladOffer.STATUS_DRAFT,
    ).order_by('-updated_at').first()
    if existing is not None:
        return existing
    draft = create_offer(offer.user, kind=WordSaladOffer.KIND_FULL)
    draft.converted_from = offer
    draft.theme = offer.theme
    draft.idea_text = offer.idea_text
    draft.suggested_words = offer.suggested_words
    draft.comment = offer.comment
    draft.save(update_fields=['converted_from', 'theme', 'idea_text', 'suggested_words', 'comment', 'updated_at'])
    return draft


def list_sent_offers() -> list[OfferRow]:
    qs = (
        _offers_queryset_base()
        .filter(status=WordSaladOffer.STATUS_SENT)
        .order_by('-sent_at', '-updated_at')
    )
    return [serialize_offer(o) for o in qs]


def list_revision_offers() -> list[OfferRow]:
    """Sent once, then returned to the author: waiting for their revision."""
    qs = (
        _offers_queryset_base()
        .filter(status=WordSaladOffer.STATUS_DRAFT, sent_at__isnull=False)
        .order_by('-updated_at')
    )
    return [serialize_offer(o) for o in qs]


def offer_for_link(link_id: int) -> Optional[WordSaladOffer]:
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


def can_access_offer_hash(offer: WordSaladOffer, user, *, now=None) -> bool:
    return True


@transaction.atomic
def reset_salad_progress(
    *,
    task: Task,
    game_id: str = WORD_SALAD_GAME_ID,
    user: Optional[User] = None,
    team=None,
    anon_key: Optional[str] = None,
) -> int:
    from games.models import Game
    try:
        game = Game.objects.get(pk=game_id)
    except Game.DoesNotExist as exc:
        raise WordSaladOfferError('Игра не найдена') from exc

    attempt_qs = Attempt.manager.filter(task=task, game=game)
    chain_qs = ChainTaskState.objects.filter(task=task, game=game)
    if team is not None:
        attempt_qs = attempt_qs.filter(team=team, user__isnull=True, anon_key__isnull=True)
        chain_qs = chain_qs.filter(team=team, user__isnull=True, anon_key__isnull=True)
    elif user is not None:
        attempt_qs = attempt_qs.filter(user=user, team__isnull=True, anon_key__isnull=True)
        chain_qs = chain_qs.filter(user=user, team__isnull=True, anon_key__isnull=True)
    elif anon_key:
        attempt_qs = attempt_qs.filter(anon_key=anon_key, team__isnull=True, user__isnull=True)
        chain_qs = chain_qs.filter(anon_key=anon_key, team__isnull=True, user__isnull=True)
    else:
        raise WordSaladOfferError('Нужен актор для сброса')
    n = attempt_qs.count()
    chain_qs.delete()
    attempt_qs.delete()
    from games.daily.timing.reset import delete_progress_timing
    delete_progress_timing(
        game=game, task_group=task.task_group, team=team, user=user, anon_key=anon_key,
    )
    from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
    actor_key = (team.pk if team is not None else None, user.pk if user is not None else None, anon_key)
    reconcile_task_group_actors(
        game_id=game_id,
        task_group_id=task.task_group_id,
        actor_keys={actor_key},
    )
    # attempt_revision is task-wide: an actor-scoped reset must not
    # invalidate other actors' still-valid attempts.
    return n


@transaction.atomic
def reset_all_salad_progress(
    *,
    task: Task,
    game_id: str = WORD_SALAD_GAME_ID,
) -> dict[str, int]:
    from games.models import Game
    try:
        game = Game.objects.get(pk=game_id)
    except Game.DoesNotExist as exc:
        raise WordSaladOfferError('Игра не найдена') from exc

    attempt_qs = Attempt.manager.filter(task=task, game=game)
    chain_qs = ChainTaskState.objects.filter(task=task, game=game)
    actor_keys = set()
    for queryset in (attempt_qs, chain_qs):
        actor_keys.update(
            (team_id, user_id, anon_key)
            for team_id, user_id, anon_key in queryset.filter(replay_slot__isnull=True).values_list(
                'team_id', 'user_id', 'anon_key',
            )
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
    chain_qs.delete()
    attempt_qs.delete()
    from games.daily.timing.reset import delete_progress_timing
    delete_progress_timing(game=game, task_group=task.task_group, everyone=True)
    from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
    reconcile_task_group_actors(
        game_id=game_id,
        task_group_id=task.task_group_id,
        actor_keys=actor_keys,
    )
    # Rotate the attempt revision: it fences salad recheck jobs and the
    # dictionary scan. Players' pages no longer keep their finds in the
    # browser, so nothing comes back after this reset.
    Task.objects.filter(pk=task.pk).update(attempt_revision=uuid.uuid4())
    return {
        'attempts': n_attempts,
        'chains': n_chains,
        'hint_attempts': 0,
    }


def dashboard_offers_context() -> dict[str, Any]:
    offers = list_sent_offers()
    revisions = list_revision_offers()
    return {
        'sent_offers': offers,
        'sent_offers_json': [o.to_dict() for o in offers],
        'revision_offers': revisions,
        'revision_offers_json': [o.to_dict() for o in revisions],
    }
