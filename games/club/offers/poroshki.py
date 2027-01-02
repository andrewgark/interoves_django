"""Порошки от игроков: черновик → на проверке → принят редактором.

Тот же путь, что у Криптиков (games.club.offers.cryptic). Редакторы — группа
консоли «Poroshki» и support. Предлагают свои порошки, поэтому источник не
нужен: день подписан игроком (``PLAYER_TAG`` в консоли раздела).
"""

from __future__ import annotations

import logging
import re
import sys
from dataclasses import asdict, dataclass
from typing import Any, Optional

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from games.abyss.service import drops_fallback
from games.club.offers.duplicates import editor_duplicates, poroshok_author_note
from games.club.offers.editors import take_day_back
from games.club.offers.profiles import profile_display_name, profile_ready_for_offers
from games.console.games.simple_daily import AUTHOR_FIELD, SimpleDailyError
from games.daily.catalog import poroshki as P
from games.models import PoroshokOffer
from games.notifications.catalog import notifies_author

logger = logging.getLogger('application')

LINES_MAX = 600
LINE_MAX = 120
ANSWER_MAX = 60
ANSWERS_MAX = 600
COMMENT_MAX = 4000
# Offers waiting for editors from one player: past this, sending waits.
MAX_PENDING_PER_USER = 10
# Only letters: a line of checker_data starting with «?» or holding «=>» is a command.
_ANSWER_RE = re.compile(r'[a-zа-яё]+(?:[ -][a-zа-яё]+)*', re.I)
# A new answer makes every player's guesses meaningless: right becomes wrong.
ANSWER_LOCKED_ERROR = (
    'Порошок выходил в Бездне, и его уже решали: последнюю строку не поменять. '
    'Остальное править можно, а другую концовку — выложить новым порошком.'
)


class PoroshokOfferError(Exception):
    """Сообщение показывается игроку или редактору как есть."""


OfferError = PoroshokOfferError
OFFER_MODEL = PoroshokOffer
KIND = P.POROSHKI_GAME_ID
# Что правят автор и редактор; те же ключи у полей дня в консоли.
CONTENT_FIELDS = ('lines', 'answer', 'answers', 'syllable_check')


@dataclass
class OfferRow:
    id: int
    status: str
    status_label: str
    share_hash: str
    play_url: str
    lines: str
    answer: str
    answers: str
    syllable_check: bool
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
    return (profile_display_name(profile) if profile is not None else '') or user.username


def serialize_offer(offer: PoroshokOffer) -> OfferRow:
    return OfferRow(
        id=offer.pk,
        status=offer.status,
        status_label=offer.status_label,
        share_hash=offer.share_hash,
        play_url=offer.play_url(),
        lines=offer.lines,
        answer=offer.answer,
        answers=offer.answers,
        syllable_check=offer.syllable_check,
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
    return PoroshokOffer.objects.select_related('user', 'user__profile', 'accepted_link', 'reviewed_by__profile')


def list_user_offers(user: User) -> list[OfferRow]:
    return [serialize_offer(o) for o in _base_queryset().filter(user=user).order_by('-updated_at')[:200]]


def editor_extra(offers: list) -> dict[int, dict[str, Any]]:
    """Стих с ответом, замечания о слогах и дубли — редакторам, автору не отдавать."""
    duplicates = editor_duplicates(KIND, offers)
    out = {}
    for offer in offers:
        shown = preview(lines=offer.lines, answer=offer.answer, syllable_check=offer.syllable_check)
        out[offer.pk] = {
            'poem_html': shown['html'], 'notes': shown['notes'], 'duplicates': duplicates[offer.pk],
        }
    return out


def get_offer_by_share_hash(share_hash: str) -> Optional[PoroshokOffer]:
    from games.sections.placement_share import is_share_hash_segment

    token = (share_hash or '').strip().lower()
    if not is_share_hash_segment(token):
        return None
    return _base_queryset().filter(share_hash=token).first()


def can_access_offer_hash(offer: PoroshokOffer, user, *, now=None) -> bool:
    """Таймер идёт только у порошка в Бездне: черновик играется без него."""
    return offer.status == PoroshokOffer.STATUS_ABYSS


def create_offer(user: User) -> PoroshokOffer:
    from games.sections.placement_share import allocate_share_hash

    profile = getattr(user, 'profile', None)
    if profile is None:
        raise PoroshokOfferError('Нужен профиль')
    ready, _missing = profile_ready_for_offers(profile)
    if not ready:
        raise PoroshokOfferError('Заполните профиль и привяжите Telegram')
    try:
        share_hash = allocate_share_hash()
    except RuntimeError as exc:
        raise PoroshokOfferError('Не удалось создать ссылку, попробуйте ещё раз') from exc
    return PoroshokOffer.objects.create(user=user, share_hash=share_hash)


def _flag(value) -> bool:
    return value is True or str(value or '').strip() in ('1', 'true', 'on')


def _answer_key(text) -> str:
    from games.gameplay.answer_suggestions import answer_key

    return answer_key(text)


def _puzzle_fields(offer: PoroshokOffer) -> tuple:
    return (offer.lines, offer.answer, offer.answers, offer.syllable_check)


@transaction.atomic
def update_offer_content(offer: PoroshokOffer, *, lines='', answer='', answers='', syllable_check=True,
                         comment='', allow_non_draft=False, played=False) -> PoroshokOffer:
    """Черновик сохраняется как есть (автосохранение); проверка — при отправке.

    ``allow_non_draft`` — правка автором в Бездне: сохраняется только порошок,
    готовый к отправке, и задание собирается заново.

    ``played`` — порошок выходил в Бездне и его решали (правка в Бездне или
    снятого черновика): последняя строка не меняется.
    """
    offer = PoroshokOffer.objects.select_for_update().get(pk=offer.pk)
    if not allow_non_draft and not offer.can_author_edit():
        raise PoroshokOfferError('Порошок уже у редакторов: редактировать нельзя')
    before = _puzzle_fields(offer)
    offer.lines = str(lines or '').replace('\r', '')[:LINES_MAX]
    offer.answer = P.clean_line(answer)[:ANSWER_MAX]
    offer.answers = str(answers or '').replace('\r', '')[:ANSWERS_MAX]
    offer.syllable_check = _flag(syllable_check)
    offer.comment = str(comment or '').strip()[:COMMENT_MAX]
    if played and _answer_key(offer.answer) != _answer_key(before[1]):
        raise PoroshokOfferError(ANSWER_LOCKED_ERROR)
    if offer.status != PoroshokOffer.STATUS_DRAFT:
        check_offer(offer)
    offer.save(update_fields=['lines', 'answer', 'answers', 'syllable_check', 'comment', 'updated_at'])
    # The comment is for editors only: the task is rebuilt when what players see changes.
    if offer.status == PoroshokOffer.STATUS_ABYSS and _puzzle_fields(offer) != before:
        build_abyss_task(offer)
    return offer


def content_error(*, lines: str, answer: str, answers: str = '', syllable_check: bool = True) -> str | None:
    """Чего не хватает порошку, чтобы его отправить, или None."""
    poem = P.split_lines(lines)
    if len(poem) != P.POEM_LINES:
        return 'Нужно ровно три строки, а их {}'.format(len(poem))
    if any(len(line) > LINE_MAX for line in poem):
        return 'Слишком длинная строка'
    answer = P.clean_line(answer)
    if not answer:
        return 'Напишите последнюю строку'
    for variant in [answer, *P.split_lines(answers)]:
        error = P.split_answer_error(variant, syllable_check=syllable_check, like=answer)
        if error:
            return error
        parts = P.answer_parts(variant)
        if not all(_ANSWER_RE.fullmatch(row) for row in ([parts.head, parts.tail] if parts.split else [variant])):
            return 'В «{}» могут быть только буквы (русские или латинские), пробелы и дефисы'.format(variant)
        if len(variant) > ANSWER_MAX:
            return 'Слишком длинный ответ: «{}»'.format(variant)
        if not parts.split and syllable_check and P.syllable_rule_applies(variant) and P.syllable_count(variant) != P.SYLLABLES:
            return 'В «{}» гласных {}, а не две: поправьте строку или выключите проверку двух слогов'.format(
                variant, P.syllable_count(variant),
            )
    return None


def check_offer(offer: PoroshokOffer) -> None:
    error = content_error(
        lines=offer.lines, answer=offer.answer, answers=offer.answers, syllable_check=offer.syllable_check,
    )
    if error:
        raise PoroshokOfferError(error)


def preview(*, lines='', answer='', answers='', syllable_check=True) -> dict[str, Any]:
    """Стих с ответом, что мешает отправить (``problem``) и советы о размере (``notes``)."""
    lines, answer = str(lines or '')[:LINES_MAX], P.clean_line(answer)[:ANSWER_MAX]
    answers = str(answers or '')[:ANSWERS_MAX]
    return {
        'html': P.solved_poem_html(P.split_lines(lines)[:P.POEM_LINES], answer),
        'empty': not lines.strip() and not answer,
        'problem': content_error(
            lines=lines, answer=answer, answers=answers, syllable_check=_flag(syllable_check),
        ),
        'gap': P.gap_note(P.split_lines(lines), answer),
        'notes': P.form_notes(P.split_lines(lines), answer),
    }


def prepare_for_publication(offer: PoroshokOffer) -> None:
    """Перед Бездной: черновик, который можно отправить."""
    check_offer(offer)


@transaction.atomic
def send_offer(offer: PoroshokOffer) -> PoroshokOffer:
    offer = PoroshokOffer.objects.select_for_update().get(pk=offer.pk)
    if offer.status != PoroshokOffer.STATUS_DRAFT:
        raise PoroshokOfferError('Отправить можно только черновик')
    check_offer(offer)
    note = poroshok_author_note(offer.poem_lines, offer.user, offer)
    if note is not None and note.blocks:
        raise PoroshokOfferError(note.text)
    pending = PoroshokOffer.objects.filter(user_id=offer.user_id, status=PoroshokOffer.STATUS_SENT).count()
    if pending >= MAX_PENDING_PER_USER:
        raise PoroshokOfferError('У редакторов уже {} ваших порошков. Дождитесь ответа по ним'.format(pending))
    offer.status = PoroshokOffer.STATUS_SENT
    offer.sent_at = timezone.now()
    offer.admin_note = ''
    offer.save(update_fields=['status', 'sent_at', 'admin_note', 'updated_at'])
    offer_id = offer.pk

    def _notify():
        try:
            from games.ops.telegram.bot.notify import notify_new_poroshok_offer

            notify_new_poroshok_offer(offer_id)
        except Exception:
            # Telegram must not fail the player's submission.
            logger.exception('Failed to notify editors about poroshok offer %s', offer_id)

    transaction.on_commit(_notify)
    return offer


@notifies_author('offer.accepted', 'poroshki')
@drops_fallback('poroshki')
@transaction.atomic
def accept_offer(offer: PoroshokOffer, *, reviewer: User | None = None) -> PoroshokOffer:
    """В конец расписания; автор дня — предложивший игрок."""
    from games.console.games.simple_daily_sections import console_for
    from games.models import GameTaskGroup, TaskGroup
    from games.sections.placement_share import adopt_offer_share_hash

    offer = PoroshokOffer.objects.select_for_update().select_related('user__profile').get(pk=offer.pk)
    if offer.status != PoroshokOffer.STATUS_SENT:
        raise PoroshokOfferError('Этот порошок уже обработан')
    try:
        check_offer(offer)
    except PoroshokOfferError as exc:
        raise PoroshokOfferError('Нельзя принять: {}'.format(exc)) from exc
    try:
        item = console_for(P.POROSHKI_GAME_ID).create(at_number=10 ** 6, fields=_day_fields(offer))
    except SimpleDailyError as exc:
        raise PoroshokOfferError(str(exc)) from exc
    profile = getattr(offer.user, 'profile', None)
    if profile is not None:
        TaskGroup.objects.get(pk=item['task_group_id']).authors.add(profile)
    link = GameTaskGroup.objects.get(pk=item['link_id'])
    adopt_offer_share_hash(link, offer.share_hash)
    offer.accepted_link = link
    offer.status = PoroshokOffer.STATUS_ACCEPTED
    offer.accepted_at = timezone.now()
    offer.reviewed_by = reviewer
    offer.save(update_fields=['accepted_link', 'status', 'accepted_at', 'reviewed_by', 'updated_at'])
    return offer


@notifies_author('offer.returned', 'poroshki')
@drops_fallback('poroshki')
@transaction.atomic
def request_revision(offer: PoroshokOffer, *, admin_note: str = '', reviewer: User | None = None) -> PoroshokOffer:
    offer = PoroshokOffer.objects.select_for_update().get(pk=offer.pk)
    if offer.status not in (PoroshokOffer.STATUS_SENT, PoroshokOffer.STATUS_ACCEPTED):
        raise PoroshokOfferError('Вернуть можно только порошок на проверке или принятый')
    # Ещё не вышедший день уходит из расписания, после доработки встанет заново.
    take_day_back(sys.modules[__name__], offer)
    offer.status = PoroshokOffer.STATUS_DRAFT
    offer.admin_note = str(admin_note or '').strip()[:COMMENT_MAX]
    offer.reviewed_by = reviewer
    offer.save(update_fields=['status', 'admin_note', 'reviewed_by', 'updated_at'])
    return offer


def _decided_suggestions(offer: PoroshokOffer) -> tuple[list[str], list[str]]:
    """Концовки игроков, принятые в Бездне: (правильные, «почти»); правка автора их не стирает."""
    from games.gameplay.answer_suggestion_models import AnswerSuggestion

    if not offer.task_group_id:
        return [], []
    rows = AnswerSuggestion.objects.filter(task__task_group_id=offer.task_group_id).order_by('decided_at', 'pk')
    return (
        [row.text for row in rows if row.status == AnswerSuggestion.STATUS_ACCEPTED],
        [row.text for row in rows if row.status == AnswerSuggestion.STATUS_ALMOST],
    )


def _day_fields(offer: PoroshokOffer) -> dict[str, str]:
    """Поля дня в консоли раздела: так порошок выглядит, как в ежедневных."""
    from games.console.games.simple_daily_sections import POROSHOK_PLAYER_FIELD

    accepted, almost = _decided_suggestions(offer)
    own = P.split_lines(offer.answers)
    keys = {_answer_key(text) for text in [offer.answer, *own]}
    return {
        'lines': '\n'.join(offer.poem_lines),
        'answer': offer.answer,
        'answers': '\n'.join([*own, *(text for text in accepted if _answer_key(text) not in keys)]),
        'keep_going': '\n'.join(text for text in almost if _answer_key(text) not in keys),
        'syllable_check': '1' if offer.syllable_check else '',
        AUTHOR_FIELD: _name(offer.user),
        POROSHOK_PLAYER_FIELD: '1',
    }


def build_abyss_task(offer: PoroshokOffer) -> None:
    """Задание для Бездны: у черновика его нет; после правок обновляется то же."""
    from games.console.games.simple_daily_sections import console_for

    try:
        task_group = console_for(P.POROSHKI_GAME_ID).standalone_task_group(
            _day_fields(offer), label='poroshki:abyss:{}'.format(offer.pk), task_group=offer.task_group,
        )
    except SimpleDailyError as exc:
        raise PoroshokOfferError(str(exc)) from exc
    if offer.task_group_id != task_group.pk:
        offer.task_group = task_group
        offer.save(update_fields=['task_group', 'updated_at'])


# --- страница черновика -------------------------------------------------------

def _accepted_keys(offer: PoroshokOffer) -> set[str]:
    return {_answer_key(text) for text in [offer.answer, *P.split_lines(offer.answers)]} - {''}


def draft_client_spec(offer: PoroshokOffer) -> dict[str, Any]:
    """Spec for the draft page to check answers itself (static/js/offline_verify.js)."""
    from games.puzzles.core.check_runtime import PuzzlehuntChecker
    from games.puzzles.core.client_spec import hash_set_spec

    # Per offer, like spec_salt per task: equal answers of two offers hash apart.
    salt = 'poroshok-offer:{}'.format(offer.pk)
    return hash_set_spec(salt, PuzzlehuntChecker.OPS, dict.fromkeys(_accepted_keys(offer), 'Ok'))


def draft_hints(offer: PoroshokOffer) -> list[dict[str, Any]]:
    """Подсказки дня, на странице черновика бесплатные; ``html`` — всё окно после подсказок 1…number."""
    htmls = P.hint_htmls(offer)
    if htmls is None:
        return []
    return [
        {'number': number, 'button': button, 'title': title, 'html': ''.join(htmls[:number])}
        for number, (button, title) in enumerate(zip(P.hint_buttons(offer), P.HINT_TITLES), start=1)
    ]


def content_ready(offer: PoroshokOffer) -> bool:
    """Черновик можно решать: есть три строки и ответ (слоги и буквы проверит отправка)."""
    parts = P.answer_parts(offer.answer)
    return (len(offer.poem_lines) == P.POEM_LINES and bool(_answer_key(parts.tail))
            and (not parts.split or bool(_answer_key(parts.head))))


def check_draft_answer(offer: PoroshokOffer, text: str, *, give_up: bool = False) -> dict[str, Any]:
    """Проверка на странице черновика: без попыток и без очков."""
    if not give_up:
        key = _answer_key(text)
        if not key:
            return {'ok': False, 'empty': True}
        if key not in _accepted_keys(offer):
            return {'ok': False}
    parts = P.answer_parts(offer.answer)
    if parts.split:
        return {'ok': True, 'answer': parts.tail, 'answer_head': parts.head}
    return {'ok': True, 'answer': offer.answer}
