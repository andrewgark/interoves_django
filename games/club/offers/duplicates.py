"""Была ли уже такая Алфавитка, Цензурка или порошок: поиск дублей для автора и редактора.

``find_duplicates`` находит всё и предназначен редактору. Автору показывают
только ``author_note``: слово или статья — это ответ, и честное «занято» про
сегодняшний или будущий выпуск позволяло бы узнавать ответы перебором. Поэтому
такие совпадения автор не видит, а чужие предложения и запрещённые слова тоже.

Порошки сравниваем по трём строкам, без ответа: совпадение его не выдаёт,
поэтому про вышедший порошок автору говорим сразу и с номером.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from typing import Iterable, Optional

from django.utils import timezone

from games.daily.page.section import MOSCOW, SCHEDULES
from games.models import (
    AbyssEntry,
    AlphabettyOffer,
    CensorlyOffer,
    Game,
    GameTaskGroup,
    PlayerCompletedGame,
    PoroshokOffer,
    Task,
)
from games.puzzles.alphabetty.core import normalize_word

ALPHABETTY = 'alphabetty'
CENSORLY = 'censorly'
POROSHKI = 'poroshki'
NOTHING_FOUND = 'Среди вышедших такой не было.'

DAILY = 'daily'
ABYSS = 'abyss'
OFFER = 'offer'
BANNED = 'banned'


@dataclass(frozen=True)
class Duplicate:
    """Одно совпадение; поля без смысла для ``where`` остаются пустыми."""

    where: str
    url: str = ''
    number: Optional[int] = None
    publish_date: Optional[date] = None
    is_deferred: bool = False
    link_id: Optional[int] = None
    task_group_id: Optional[int] = None
    label: str = ''
    status: str = ''
    status_label: str = ''
    offer_id: Optional[int] = None
    user_id: Optional[int] = None
    user_name: str = ''


@dataclass(frozen=True)
class AuthorNote:
    """Что можно сказать автору. ``blocks`` — предлагать в ежедневные бесполезно."""

    text: str
    short: str
    url: str = ''
    blocks: bool = False

    def to_dict(self) -> dict:
        return {'text': self.text, 'short': self.short, 'url': self.url, 'blocks': self.blocks}


def duplicate_key(game_id: str, value: str) -> str:
    text = str(value or '').strip()
    first_line = text.splitlines()[0].strip() if text else ''
    return normalize_word(first_line) if game_id == ALPHABETTY else first_line


def _daily_links(game: Game) -> dict[int, GameTaskGroup]:
    return {
        link.task_group_id: link for link in GameTaskGroup.objects.filter(game=game)
        if str(link.deferred_number if link.is_deferred else link.number).isdigit()
    }


def _daily_match(game: Game, link: GameTaskGroup) -> Duplicate:
    number = int(link.deferred_number if link.is_deferred else link.number)
    publish_at = None if link.is_deferred else SCHEDULES[game.pk].publish_at(game, number)
    return Duplicate(
        where=DAILY, url='/{}/{}/'.format(game.pk, number), number=number,
        publish_date=publish_at.astimezone(MOSCOW).date() if publish_at else None,
        is_deferred=link.is_deferred, link_id=link.pk, task_group_id=link.task_group_id,
    )


def _daily(game: Game, keys: set[str]):
    links = _daily_links(game)
    # Только answer: в tags Цензурки лежит вся статья (~700 КБ на задание).
    answers = Task.objects.filter(task_group_id__in=list(links), number='1').values_list('task_group_id', 'answer')
    for task_group_id, answer in answers:
        key = duplicate_key(game.pk, answer)
        if key in keys:
            yield key, _daily_match(game, links[task_group_id])


def _offers(game_id: str, keys: set[str]):
    from games.abyss.kinds import author_name
    from games.abyss.service import LIVE_STATUSES

    related = ('user', 'user__profile')
    if game_id == ALPHABETTY:
        offers = AlphabettyOffer.objects.filter(word__in=keys).select_related(*related)
    else:
        offers = CensorlyOffer.objects.filter(party__wiki_title__in=keys).select_related('party', *related)
    offers = list(offers)
    entries = {
        entry.offer_id: entry for entry in AbyssEntry.objects.filter(
            kind=game_id, offer_id__in=[offer.pk for offer in offers], status__in=LIVE_STATUSES,
        )
    }
    for offer in offers:
        word = offer.word if game_id == ALPHABETTY else offer.party.wiki_title
        key = duplicate_key(game_id, word)
        if key not in keys:  # сравнение в MySQL мягче нашего
            continue
        url = offer.play_url() if game_id == ALPHABETTY else offer.party.play_url()
        entry = entries.get(offer.pk)
        yield key, Duplicate(
            where=ABYSS if entry else OFFER, url=url, label=entry.label if entry else '',
            status=entry.status if entry else offer.status,
            status_label=entry.get_status_display() if entry else offer.status_label,
            offer_id=offer.pk, user_id=offer.user_id, user_name=author_name(offer),
            link_id=offer.accepted_link_id,
        )


def find_duplicates(game_id: str, values: Iterable[str]) -> dict[str, list[Duplicate]]:
    """Все совпадения по ключу (``duplicate_key``), включая секретные для автора."""
    keys = {duplicate_key(game_id, value) for value in values} - {''}
    game = Game.objects.filter(pk=game_id).first()
    found: dict[str, list[Duplicate]] = defaultdict(list)
    if not keys or game is None:
        return found
    for key, match in _daily(game, keys):
        found[key].append(match)
    for key, match in _offers(game_id, keys):
        found[key].append(match)
    if game_id == ALPHABETTY:
        from games.console.people.banned import banned_word_set

        for key in keys & banned_word_set(game):
            found[key].append(Duplicate(where=BANNED))
    return found


def without_offer(matches: Iterable[Duplicate], offer) -> list[Duplicate]:
    """Совпадения без самого предложения и выпуска, которым оно стало."""
    return [
        match for match in matches
        if match.offer_id != offer.pk
        and not (match.where == DAILY and match.link_id == offer.accepted_link_id)
    ]


def _today() -> date:
    return timezone.now().astimezone(MOSCOW).date()


def _format_date(value: date) -> str:
    return value.strftime('%d.%m.%Y')


def _daily_note(game_id: str, match: Duplicate, user) -> Optional[AuthorNote]:
    today = _today()
    if match.publish_date is None or match.publish_date > today:
        return None
    solved = PlayerCompletedGame.objects.filter(
        user=user, game_id=game_id, task_group_id=match.task_group_id,
    ).exclude(result=PlayerCompletedGame.RESULT_FAILED).exists()
    if match.publish_date == today:
        if not solved:
            return None
        return AuthorNote('Это сегодняшний выпуск.', 'сегодняшняя', match.url, True)
    if solved:
        return AuthorNote(
            'Такая уже была: №{}, {}.'.format(match.number, _format_date(match.publish_date)),
            'уже была, №{}'.format(match.number), match.url, True,
        )
    # Без номера: иначе автор узнает ответ выпуска, который не решал.
    return AuthorNote('Такая уже была в ежедневных.', 'уже была', '', True)


def author_note(game_id: str, matches: Iterable[Duplicate], user) -> Optional[AuthorNote]:
    """Самое важное из того, что автору можно знать; None — сказать нечего."""
    matches = list(matches)
    for match in matches:
        note = _daily_note(game_id, match, user) if match.where == DAILY else None
        if note is not None:
            return note
    own = [match for match in matches if match.offer_id is not None and match.user_id == user.pk]
    others_in_abyss = any(
        match.where == ABYSS and match.status == AbyssEntry.STATUS_PUBLISHED and match.user_id != user.pk
        for match in matches
    )
    if others_in_abyss:
        # Статью из Бездны в ежедневные не принимают, слово — можно.
        return AuthorNote('Такая уже есть в Бездне.', 'уже в Бездне', '', game_id == CENSORLY)
    if own:
        match = own[0]
        if match.status == 'draft':
            return AuthorNote('У вас уже есть такой черновик.', 'ваш черновик', match.url)
        return AuthorNote(
            'Вы её уже предлагали: {}.'.format(match.status_label.lower()), 'вы уже предлагали', match.url,
            blocks=match.status in ('sent', 'accepted') or (match.where == ABYSS and game_id == CENSORLY),
        )
    return None


# --- порошки: те же строки, пусть с опечаткой или другим знаком ----------------

# Строка-зачин бывает у разных порошков, поэтому нужны две одинаковые из трёх
# или почти одинаковые буквы всего стиха.
SAME_POEM_LINES = 2
SAME_POEM_RATIO = 0.85


def _poem_key(lines) -> tuple[str, ...]:
    return tuple(re.sub(r'[^а-яa-z0-9]', '', str(line).lower().replace('ё', 'е')) for line in lines)


def same_poem(first: tuple[str, ...], second: tuple[str, ...]) -> bool:
    if len(first) != len(second) or not all(first) or not all(second):
        return False
    if sum(a == b for a, b in zip(first, second)) >= SAME_POEM_LINES:
        return True
    matcher = SequenceMatcher(None, ''.join(first), ''.join(second), autojunk=False)
    return matcher.quick_ratio() >= SAME_POEM_RATIO and matcher.ratio() >= SAME_POEM_RATIO


def _known_poroshki() -> list[tuple[tuple[str, ...], Duplicate]]:
    from games.abyss.kinds import author_name
    from games.abyss.service import LIVE_STATUSES
    from games.daily.catalog.poroshki import LINES_TAG, split_lines

    game = Game.objects.filter(pk=POROSHKI).first()
    if game is None:
        return []
    links = _daily_links(game)
    known = [
        (_poem_key(split_lines((tags or {}).get(LINES_TAG))), _daily_match(game, links[task_group_id]))
        for task_group_id, tags in Task.objects.filter(
            task_group_id__in=list(links), is_removed=False,
        ).values_list('task_group_id', 'tags')
    ]
    entries = {
        entry.offer_id: entry for entry in AbyssEntry.objects.filter(kind=POROSHKI, status__in=LIVE_STATUSES)
    }
    for offer in PoroshokOffer.objects.exclude(lines='').select_related('user', 'user__profile'):
        entry = entries.get(offer.pk)
        known.append((_poem_key(offer.poem_lines), Duplicate(
            where=ABYSS if entry else OFFER, url=offer.play_url(), label=entry.label if entry else '',
            status=entry.status if entry else offer.status,
            status_label=entry.get_status_display() if entry else offer.status_label,
            offer_id=offer.pk, user_id=offer.user_id, user_name=author_name(offer),
            link_id=offer.accepted_link_id,
        )))
    return known


def poroshok_author_note(lines: Iterable[str], user, offer=None) -> Optional[AuthorNote]:
    """Что сказать автору порошка; будущие выпуски и чужие предложения не выдаём."""
    key = _poem_key(lines)
    if len(key) != 3 or not all(key):
        return None
    matches = [match for known, match in _known_poroshki() if same_poem(key, known)]
    if offer is not None:
        matches = without_offer(matches, offer)
    today = _today()
    for match in matches:
        if match.where == DAILY and match.publish_date is not None and match.publish_date <= today:
            return AuthorNote(
                'Такой порошок уже был: №{}, {}.'.format(match.number, _format_date(match.publish_date)),
                'уже был, №{}'.format(match.number), match.url, True,
            )
    own = [match for match in matches if match.offer_id is not None and match.user_id == user.pk]
    for match in own:
        if match.where == OFFER and match.status in ('sent', 'accepted'):
            return AuthorNote(
                'Вы его уже предлагали: {}.'.format(match.status_label.lower()), 'вы уже предлагали', match.url, True,
            )
    if any(match.where == ABYSS and match.status == AbyssEntry.STATUS_PUBLISHED for match in matches):
        return AuthorNote('Такой порошок уже есть в Бездне.', 'уже в Бездне')
    if any(match.status == 'draft' for match in own):
        return AuthorNote('У вас уже есть такой черновик.', 'ваш черновик')
    return None


def _editor_text(match: Duplicate) -> str:
    if match.where == BANNED:
        return 'слово в запрещённых'
    if match.where == DAILY:
        if match.is_deferred:
            return 'отложенный выпуск №{}'.format(match.number)
        if match.publish_date is None:
            return 'выпуск №{}'.format(match.number)
        when = _format_date(match.publish_date)
        today = _today()
        if match.publish_date == today:
            return 'сегодняшний выпуск №{}'.format(match.number)
        if match.publish_date < today:
            verb = 'уже выходил' if match.url.startswith('/{}/'.format(POROSHKI)) else 'уже вышла'
            return '{}, №{}, {}'.format(verb, match.number, when)
        return 'стоит в расписании, №{}, {}'.format(match.number, when)
    if match.where == ABYSS:
        return ' '.join(filter(None, ['в Бездне', match.label, '({})'.format(match.status_label.lower())]))
    return 'предложение #{}, {}'.format(match.offer_id, match.user_name or 'без имени')


def _for_editor(matches: Iterable[Duplicate]) -> list[dict]:
    # Черновики и «не выбранные» решению не мешают, принятые видны как выпуск.
    return [
        {'text': _editor_text(match), 'url': match.url} for match in matches
        if match.where != OFFER or match.status == 'sent'
    ]


def editor_duplicates(game_id: str, offers: list) -> dict[int, list[dict]]:
    """{offer.pk: [{text, url}]} для консоли и админ-чата. Автору не отдавать."""
    if game_id == POROSHKI:
        known = _known_poroshki() if offers else []
        return {
            offer.pk: _for_editor(without_offer(
                [match for key, match in known if same_poem(_poem_key(offer.poem_lines), key)], offer,
            )) for offer in offers
        }
    values = {
        offer.pk: offer.word if game_id == ALPHABETTY else offer.party.wiki_title for offer in offers
    }
    found = find_duplicates(game_id, values.values())
    return {
        offer.pk: _for_editor(without_offer(found.get(duplicate_key(game_id, values[offer.pk]), ()), offer))
        for offer in offers
    }
