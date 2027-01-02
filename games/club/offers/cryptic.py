"""Криптики от игроков: черновик → на проверке → принят редактором.

Редакторы — группа консоли «Cryptics» и support. Принятый криптик встаёт
в конец расписания через консоль раздела (те же проверки, что у дня,
созданного руками), автором дня записывается предложивший игрок.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import asdict, dataclass
from typing import Any, Optional

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from games.abyss.service import drops_fallback
from games.club.offers.editors import take_day_back
from games.club.offers.profiles import profile_display_name, profile_ready_for_offers
from games.console.games.simple_daily import AUTHOR_FIELD, SimpleDailyError
from games.daily.catalog.cryptic import CRYPTIC_GAME_ID, answer_error, cryptic_editor_preview
from games.models import CrypticOffer
from games.notifications.catalog import notifies_author
from games.puzzles.cryptic.explain import ExplainError, explanation_html, letters, validate as validate_explanation

logger = logging.getLogger('application')

CLUE_MAX = 600
# Offers waiting for editors from one player: past this, sending waits.
MAX_PENDING_PER_USER = 10
ANSWER_MAX = 120
EXPLAIN_MAX = 1200
COMMENT_MAX = 4000
# A new answer makes every player's guesses meaningless: right becomes wrong.
ANSWER_LOCKED_ERROR = (
    'Криптик выходил в Бездне, и его уже решали: ответ не поменять. '
    'Подсказку, длину и разбор править можно, а другой ответ — выложить новым Криптиком.'
)


class CrypticOfferError(Exception):
    """Сообщение показывается игроку или редактору как есть."""


OfferError = CrypticOfferError
OFFER_MODEL = CrypticOffer
KIND = CRYPTIC_GAME_ID
# Что правят автор и редактор; те же ключи у полей дня в консоли.
CONTENT_FIELDS = ('clue', 'answer', 'enumeration', 'markup', 'formula')


@dataclass
class OfferRow:
    id: int
    status: str
    status_label: str
    share_hash: str
    play_url: str
    clue: str
    answer: str
    enumeration: str
    shown_enumeration: str
    markup: str
    formula: str
    comment: str
    admin_note: str
    created_at: Optional[str]
    sent_at: Optional[str]
    accepted_number: Optional[str]
    can_edit: bool
    user_name: str
    reviewed_by: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _iso(value):
    return value.isoformat() if value else None


def _name(user) -> str:
    if user is None:
        return ''
    profile = getattr(user, 'profile', None)
    return profile_display_name(profile) if profile is not None else user.username


def serialize_offer(offer: CrypticOffer) -> OfferRow:
    return OfferRow(
        id=offer.pk,
        status=offer.status,
        status_label=offer.status_label,
        share_hash=offer.share_hash,
        play_url=offer.play_url(),
        clue=offer.clue,
        answer=offer.answer,
        enumeration=offer.enumeration,
        shown_enumeration=offer.shown_enumeration,
        markup=offer.markup,
        formula=offer.formula,
        comment=offer.comment,
        admin_note=offer.admin_note,
        created_at=_iso(offer.created_at),
        sent_at=_iso(offer.sent_at),
        accepted_number=offer.accepted_link.number if offer.accepted_link_id else None,
        can_edit=offer.can_author_edit(),
        user_name=_name(offer.user),
        reviewed_by=_name(offer.reviewed_by),
    )


def _base_queryset():
    return CrypticOffer.objects.select_related('user', 'user__profile', 'accepted_link', 'reviewed_by__profile')


def list_user_offers(user: User) -> list[OfferRow]:
    return [serialize_offer(o) for o in _base_queryset().filter(user=user).order_by('-updated_at')[:200]]


def editor_extra(offers: list) -> dict[int, dict[str, Any]]:
    """Готовый HTML разбора для консоли редакторов."""
    return {offer.pk: {'explanation_html': explanation_html(
        clue=offer.clue, answer=offer.answer, markup=offer.markup, formula=offer.formula,
    )} for offer in offers}


def get_offer_by_share_hash(share_hash: str) -> Optional[CrypticOffer]:
    from games.sections.placement_share import is_share_hash_segment

    token = (share_hash or '').strip().lower()
    if not is_share_hash_segment(token):
        return None
    return _base_queryset().filter(share_hash=token).first()


def can_access_offer_hash(offer: CrypticOffer, user, *, now=None) -> bool:
    """Таймер идёт только у криптика в Бездне: черновик играется без него."""
    return offer.status == CrypticOffer.STATUS_ABYSS


def _new_share_hash() -> str:
    from games.sections.placement_share import allocate_share_hash

    try:
        return allocate_share_hash()
    except RuntimeError as exc:
        raise CrypticOfferError('Не удалось создать ссылку, попробуйте ещё раз') from exc


def create_offer(user: User) -> CrypticOffer:
    profile = getattr(user, 'profile', None)
    if profile is None:
        raise CrypticOfferError('Нужен профиль')
    ready, _missing = profile_ready_for_offers(profile)
    if not ready:
        raise CrypticOfferError('Заполните профиль и привяжите Telegram')
    return CrypticOffer.objects.create(user=user, share_hash=_new_share_hash())


def _clean(value, limit) -> str:
    return str(value or '').strip()[:limit]


@transaction.atomic
def update_offer_content(offer: CrypticOffer, *, clue='', answer='', enumeration='', markup='',
                         formula='', comment='', allow_non_draft=False, played=False) -> CrypticOffer:
    """Черновик сохраняется как есть (автосохранение); проверка — при отправке.

    ``allow_non_draft`` — правка автором в Бездне: сохраняется только криптик,
    готовый к отправке, и задание собирается заново.

    ``played`` — криптик выходил в Бездне и его решали (правка в Бездне или
    снятого черновика): буквы ответа не меняются, пробелы и дефисы — можно.
    """
    offer = CrypticOffer.objects.select_for_update().get(pk=offer.pk)
    if not allow_non_draft and not offer.can_author_edit():
        raise CrypticOfferError('Криптик уже у редакторов: редактировать нельзя')
    puzzle_before = _puzzle_fields(offer)
    offer.clue = _clean(clue, CLUE_MAX)
    # Shown to players after solving, like the editors' answers: in capitals.
    offer.answer = ' '.join(_clean(answer, ANSWER_MAX).upper().split())
    offer.enumeration = _clean(enumeration, 64)
    offer.markup = _clean(markup, EXPLAIN_MAX)
    offer.formula = _clean(formula, EXPLAIN_MAX)
    offer.comment = _clean(comment, COMMENT_MAX)
    if played and letters(offer.answer) != letters(puzzle_before[1]):
        raise CrypticOfferError(ANSWER_LOCKED_ERROR)
    if offer.status != CrypticOffer.STATUS_DRAFT:
        check_offer(offer, for_players=offer.status == CrypticOffer.STATUS_ABYSS)
    offer.save(update_fields=['clue', 'answer', 'enumeration', 'markup', 'formula', 'comment', 'updated_at'])
    # The comment is for editors only: the task is rebuilt when what players see changes.
    if offer.status == CrypticOffer.STATUS_ABYSS and _puzzle_fields(offer) != puzzle_before:
        build_abyss_task(offer)
    return offer


def _puzzle_fields(offer: CrypticOffer) -> tuple:
    return (offer.clue, offer.answer, offer.enumeration, offer.markup, offer.formula)


def check_offer(offer: CrypticOffer, *, for_players: bool = False) -> None:
    """Готов ли криптик к отправке: подсказка, ответ, маска и разбор.

    Редакторам хватает разбора словами в комментарии: подробный (разметка и
    формула) необязателен, но если начат — должен сойтись. ``for_players`` —
    Бездна: там решают без редакторов, и подсказки строятся из подробного разбора.
    """
    if not offer.clue:
        raise CrypticOfferError('Напишите подсказку')
    if not offer.answer:
        raise CrypticOfferError('Напишите ответ')
    # The answer is shown as-is after solving: no markup, only Russian words.
    error = answer_error(offer.answer, offer.enumeration)
    if error:
        raise CrypticOfferError(error)
    if offer.markup or offer.formula:
        if not offer.markup or not offer.formula:
            raise CrypticOfferError(
                'Допишите подробный разбор: нужны и разметка, и формула. Или сотрите его и опишите разбор словами'
            )
        try:
            validate_explanation(clue=offer.clue, answer=offer.answer, markup=offer.markup, formula=offer.formula)
        except ExplainError as exc:
            raise CrypticOfferError(str(exc)) from exc
    elif for_players:
        raise CrypticOfferError('В Бездну — только с подробным разбором: допишите разметку и формулу')
    elif not offer.comment:
        raise CrypticOfferError('Добавьте разбор: опишите словами, как получается ответ, или запишите подробно')


def preview(*, clue='', answer='', enumeration='', markup='', formula='') -> dict[str, Any]:
    """Как в консоли: HTML разбора, ошибки, предупреждения и годность ответа с маской."""
    return cryptic_editor_preview(
        clue=_clean(clue, CLUE_MAX), answer=_clean(answer, ANSWER_MAX), enumeration=_clean(enumeration, 64),
        markup=_clean(markup, EXPLAIN_MAX), formula=_clean(formula, EXPLAIN_MAX),
    )


@transaction.atomic
def send_offer(offer: CrypticOffer) -> CrypticOffer:
    offer = CrypticOffer.objects.select_for_update().get(pk=offer.pk)
    if offer.status != CrypticOffer.STATUS_DRAFT:
        raise CrypticOfferError('Отправить можно только черновик')
    check_offer(offer)
    pending = CrypticOffer.objects.filter(user_id=offer.user_id, status=CrypticOffer.STATUS_SENT).count()
    if pending >= MAX_PENDING_PER_USER:
        raise CrypticOfferError(
            'У редакторов уже {} ваших криптиков. Дождитесь ответа по ним'.format(pending)
        )
    offer.status = CrypticOffer.STATUS_SENT
    offer.sent_at = timezone.now()
    offer.admin_note = ''
    offer.save(update_fields=['status', 'sent_at', 'admin_note', 'updated_at'])
    offer_id = offer.pk

    def _notify():
        try:
            from games.ops.telegram.bot.notify import notify_new_cryptic_offer

            notify_new_cryptic_offer(offer_id)
        except Exception:
            # Telegram must not fail the player's submission.
            logger.exception('Failed to notify editors about cryptic offer %s', offer_id)

    transaction.on_commit(_notify)
    return offer


@notifies_author('offer.accepted', 'cryptic')
@drops_fallback('cryptic')
@transaction.atomic
def accept_offer(offer: CrypticOffer, *, reviewer: User | None = None) -> CrypticOffer:
    """В конец расписания; автор дня — предложивший игрок."""
    from games.console.games.simple_daily_sections import console_for
    from games.models import TaskGroup
    from games.sections.placement_share import adopt_offer_share_hash

    offer = CrypticOffer.objects.select_for_update().select_related('user__profile').get(pk=offer.pk)
    if offer.status != CrypticOffer.STATUS_SENT:
        raise CrypticOfferError('Этот криптик уже обработан')
    try:
        check_offer(offer)
    except CrypticOfferError as exc:
        raise CrypticOfferError('Нельзя принять: {}'.format(exc)) from exc
    profile = getattr(offer.user, 'profile', None)
    console = console_for(CRYPTIC_GAME_ID)
    try:
        item = console.create(at_number=10 ** 6, fields=_day_fields(offer))
    except SimpleDailyError as exc:
        raise CrypticOfferError(str(exc)) from exc
    if profile is not None:
        TaskGroup.objects.get(pk=item['task_group_id']).authors.add(profile)
    from games.models import GameTaskGroup

    link = GameTaskGroup.objects.get(pk=item['link_id'])
    adopt_offer_share_hash(link, offer.share_hash)
    offer.accepted_link = link
    offer.status = CrypticOffer.STATUS_ACCEPTED
    offer.accepted_at = timezone.now()
    offer.reviewed_by = reviewer
    offer.save(update_fields=['accepted_link', 'status', 'accepted_at', 'reviewed_by', 'updated_at'])
    return offer


def prepare_for_publication(offer: CrypticOffer) -> None:
    """Перед Бездной: черновик, который можно отправить, и с подробным разбором."""
    check_offer(offer, for_players=True)


def _day_fields(offer: CrypticOffer) -> dict[str, str]:
    """Поля дня в консоли раздела: так криптик выглядит, как в ежедневных."""
    profile = getattr(offer.user, 'profile', None)
    return {
        'clue': offer.clue,
        'answer': offer.answer,
        'enumeration': offer.enumeration,
        'markup': offer.markup,
        'formula': offer.formula,
        AUTHOR_FIELD: profile_display_name(profile) if profile is not None else offer.user.username,
    }


def build_abyss_task(offer: CrypticOffer) -> None:
    """Задание для Бездны: у черновика его нет; после правок обновляется то же."""
    from games.console.games.simple_daily_sections import console_for

    try:
        task_group = console_for(CRYPTIC_GAME_ID).standalone_task_group(
            _day_fields(offer), label='cryptic:abyss:{}'.format(offer.pk), task_group=offer.task_group,
        )
    except SimpleDailyError as exc:
        raise CrypticOfferError(str(exc)) from exc
    if offer.task_group_id != task_group.pk:
        offer.task_group = task_group
        offer.save(update_fields=['task_group', 'updated_at'])


@notifies_author('offer.returned', 'cryptic')
@drops_fallback('cryptic')
@transaction.atomic
def request_revision(offer: CrypticOffer, *, admin_note: str = '', reviewer: User | None = None) -> CrypticOffer:
    offer = CrypticOffer.objects.select_for_update().get(pk=offer.pk)
    if offer.status not in (CrypticOffer.STATUS_SENT, CrypticOffer.STATUS_ACCEPTED):
        raise CrypticOfferError('Вернуть можно только криптик на проверке или принятый')
    # Ещё не вышедший день уходит из расписания, после доработки встанет заново.
    take_day_back(sys.modules[__name__], offer)
    offer.status = CrypticOffer.STATUS_DRAFT
    offer.admin_note = _clean(admin_note, COMMENT_MAX)
    offer.reviewed_by = reviewer
    offer.save(update_fields=['status', 'admin_note', 'reviewed_by', 'updated_at'])
    return offer


def _draft_checker(offer: CrypticOffer):
    """The day's checker: a draft accepts exactly what the accepted day will."""
    from games.puzzles.core.check_runtime import EqualsWithPossibleSpacesChecker

    return EqualsWithPossibleSpacesChecker(offer.answer)


def draft_client_spec(offer: CrypticOffer) -> dict[str, Any]:
    """Spec for the draft page to check answers itself (static/js/offline_verify.js)."""
    from games.puzzles.core.client_spec import hash_set_spec

    checker = _draft_checker(offer)
    # Per offer, like spec_salt per task: equal answers of two offers hash apart.
    salt = 'cryptic-offer:{}'.format(offer.pk)
    return hash_set_spec(salt, checker.bool_check.normalize_ops, dict.fromkeys(checker.data, 'Ok'))


def draft_hints(offer: CrypticOffer) -> list[dict[str, Any]]:
    """The day's three hints (games/puzzles/cryptic/hints.py), free on the draft page.

    Each ``html`` is the whole hint box after taking hints 1…number, as on the day.
    """
    from games.puzzles.cryptic.explain import hint_htmls
    from games.puzzles.cryptic.hints import HINT_BUTTONS, HINT_TITLES, shown_hint_html

    htmls = hint_htmls(clue=offer.clue, answer=offer.answer, markup=offer.markup, formula=offer.formula)
    if htmls is None:
        return []
    return [
        {'number': number, 'button': button, 'title': title,
         'html': shown_hint_html(htmls, range(1, number + 1))}
        for number, (button, title) in enumerate(zip(HINT_BUTTONS, HINT_TITLES), start=1)
    ]


def check_draft_answer(offer: CrypticOffer, text: str, *, give_up: bool = False) -> dict[str, Any]:
    """Проверка на странице черновика: без попыток и без очков.

    ``give_up`` — «Сдаться»: ответ и разбор без проверки, как в дне после всех подсказок.
    """
    if not give_up:
        if not letters(text):
            return {'ok': False, 'empty': True}
        if not _draft_checker(offer).bool_check(text):
            return {'ok': False}
    explanation = ''
    if offer.markup and offer.formula:
        try:
            explanation = explanation_html(
                clue=offer.clue, answer=offer.answer, markup=offer.markup, formula=offer.formula,
            )
        except ExplainError:
            explanation = ''
    return {'ok': True, 'answer': offer.answer, 'explanation_html': explanation}
