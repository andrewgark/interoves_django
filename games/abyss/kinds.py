"""Типы заданий Бездны: как показать предложение каждого типа в каталоге.

Новый тип подключается одной записью в ``ABYSS_KINDS``: каталогу, главной и
модерации больше ничего знать о нём не нужно. Название в каталоге не должно
выдавать ответ: у Алфавитки это само слово, поэтому её ``title`` пустой, а
у Цензурки — название статьи с закрытыми словами, как в начале игры. У
Лесенки название то же, что в её шапке: своё или «От НАРУТО до НАРУТО».

Алфавитку и Цензурку собрать легко (одно слово, одна статья), поэтому у них
недельный лимит на автора (``weekly_limit``) и не больше двух заданий на
проверке у нового автора (``max_pending``): иначе Бездну быстро завалило бы.

Цензурку автор выкладывает из черновика, отправленной или «не выбранной»
(``publishable_statuses``): статья своя, правок нет, выложить её можно и в
обход редакторов. Снятая и скрытая становится «не выбранной» (``return_status``). Задание — партия по статье;
её может предложить и другой игрок, но в Бездне одна статья лежит один раз.

У черновиков Криптика и порошка нет задания: его собирает ``build_abyss_task`` модуля
предложений при каждой публикации (``builds_task``).

Задание, которое уже в Бездне, автор правит сам, как админ в консоли
(``live_edit``, см. ``games.abyss.editing``). Алфавитку так не поправить: её
слово и есть задание, другое слово — другое задание. Цензурку тоже нет: её
задание — партия по статье, общая для всех, кто эту статью предложил.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from django.utils.module_loading import import_string

TITLE_LIMIT = 90


@dataclass(frozen=True)
class AbyssKind:
    key: str
    label: str          # «Лесенка»: подпись в карточке
    plural: str         # «Лесенки»: чип фильтра
    ph_icon: str        # иконка раздела, как в меню
    game_id: str        # Game, в котором решается задание
    model_path: str
    title: Callable     # offer -> str без спойлера, может быть пустым
    play_url: Callable  # offer -> share-ссылка
    # Модуль предложений этого типа (games.club.offers.*): оттуда берутся
    # prepare_for_publication, serialize_offer и класс ошибки.
    offers_module: str
    error_name: str
    task_type: str      # тип задания для текста в админ-чате (puzzle_text.PUZZLE_LINES)
    author_page: str    # url name страницы «Мои …»
    # Сколько заданий этого типа автор может выложить сам за 7 дней (None — без лимита).
    weekly_limit: int | None = None
    # Сколько его заданий этого типа может одновременно ждать проверки (None — сколько угодно).
    max_pending: int | None = None
    # Из каких статусов автор выкладывает предложение сам и куда оно возвращается.
    publishable_statuses: tuple[str, ...] = ('draft',)
    return_status: str = 'draft'
    # select_related и prefetch_related для каталога: что нужно title и play_url.
    related: tuple[str, ...] = ()
    prefetch: tuple[str, ...] = ()
    # Задание создаётся при публикации (build_abyss_task модуля предложений).
    builds_task: bool = False
    # Автор правит задание и в Бездне (update_offer_content с allow_non_draft).
    live_edit: bool = False
    # Таймер находит задание по хэшу предложения (games.site.views.daily.timing):
    # модуль предложений даёт get_offer_by_share_hash и can_access_offer_hash.
    # У Цензурки хэш — партии, её таймер идёт как у случайной игры.
    timed_by_offer_hash: bool = True

    @property
    def model(self):
        return import_string(self.model_path)

    def _offers(self, name):
        return import_string('{}.{}'.format(self.offers_module, name))

    def prepare(self, offer) -> None:
        """Проверка черновика перед публикацией; ошибка — kind.error с готовым текстом."""
        self._offers('prepare_for_publication')(offer)

    def build_task(self, offer) -> None:
        if self.builds_task:
            self._offers('build_abyss_task')(offer)

    @property
    def error(self):
        return self._offers(self.error_name)

    def serialize(self, offer) -> dict:
        return self._offers('serialize_offer')(offer).to_dict()


def _clip(text: str) -> str:
    value = ' '.join(str(text or '').split())
    if len(value) > TITLE_LIMIT:
        value = value[:TITLE_LIMIT - 1].rstrip() + '…'
    return value


def _censorly_title(offer) -> str:
    from games.models import Task
    from games.puzzles.censorly.article.teaser import archive_title

    task = (
        Task.objects.filter(task_group_id=offer.party.task_group_id)
        .only('pk', 'attempt_revision').order_by('number', 'pk').first()
    )
    return archive_title(task)


def _ladder_url(offer) -> str:
    return '/ladder/{}/'.format(offer.share_hash) if offer.share_hash else ''


ABYSS_KINDS: dict[str, AbyssKind] = {
    kind.key: kind for kind in (
        AbyssKind(
            key='ladder',
            label='Лесенка',
            plural='Лесенки',
            ph_icon='ladder',
            game_id='ladder',
            model_path='games.puzzles.raddle.models.LadderOffer',
            title=lambda offer: _clip(import_string('games.club.offers.ladder.offer_title')(offer)),
            play_url=_ladder_url,
            offers_module='games.club.offers.ladder',
            error_name='LadderOfferError',
            task_type='raddle',
            author_page='ui_create_ladder',
            prefetch=('task_group__tasks',),
            live_edit=True,
        ),
        AbyssKind(
            key='salad',
            label='Салатик',
            plural='Салатики',
            ph_icon='bowl-food',
            game_id='salad',
            model_path='games.puzzles.salad.models.WordSaladOffer',
            title=lambda offer: _clip(offer.theme),
            play_url=lambda offer: offer.play_url(),
            offers_module='games.club.offers.salad',
            error_name='WordSaladOfferError',
            task_type='word_salad',
            author_page='ui_create_salad',
            live_edit=True,
        ),
        AbyssKind(
            key='alphabetty',
            label='Алфавитка',
            plural='Алфавитки',
            ph_icon='text-aa',
            game_id='alphabetty',
            model_path='games.puzzles.alphabetty.models.AlphabettyOffer',
            title=lambda offer: '',  # слово — это ответ
            play_url=lambda offer: offer.play_url(),
            offers_module='games.club.offers.alphabetty',
            error_name='AlphabettyOfferError',
            task_type='alphabetty',
            author_page='new_create_alphabetty',
            weekly_limit=3,
            max_pending=2,
        ),
        AbyssKind(
            key='censorly',
            label='Цензурка',
            plural='Цензурки',
            ph_icon='newspaper',
            game_id='censorly',
            model_path='games.puzzles.censorly.models.CensorlyOffer',
            title=lambda offer: _clip(_censorly_title(offer)),  # закрытое, как в начале игры
            play_url=lambda offer: offer.party.play_url(),
            offers_module='games.club.offers.censorly',
            error_name='CensorlyOfferError',
            task_type='censorly',
            author_page='ui_create_censorly',
            weekly_limit=3,
            max_pending=2,
            publishable_statuses=('draft', 'sent', 'rejected'),
            return_status='rejected',
            related=('party',),
            # Статья — общая партия, её могут предложить и другие: автор её не правит.
            live_edit=False,
            timed_by_offer_hash=False,
        ),
        AbyssKind(
            key='cryptic',
            label='Криптик',
            plural='Криптики',
            ph_icon='key',
            game_id='cryptic',
            model_path='games.puzzles.cryptic.models.CrypticOffer',
            title=lambda offer: _clip(offer.clue),  # подсказка — само задание, не ответ
            play_url=lambda offer: offer.play_url(),
            offers_module='games.club.offers.cryptic',
            error_name='CrypticOfferError',
            task_type='cryptic',
            author_page='ui_create_cryptic',
            builds_task=True,
            live_edit=True,
        ),
        AbyssKind(
            key='poroshki',
            label='Порошок',
            plural='Порошки',
            ph_icon='feather',
            game_id='poroshki',
            model_path='games.puzzles.poroshki.models.PoroshokOffer',
            title=lambda offer: _clip(next(iter(offer.poem_lines), '')),  # первая строка, не ответ
            play_url=lambda offer: offer.play_url(),
            offers_module='games.club.offers.poroshki',
            error_name='PoroshokOfferError',
            task_type='poroshki',
            author_page='ui_create_poroshki',
            builds_task=True,
            live_edit=True,
        ),
    )
}


def get_kind(key: str) -> AbyssKind | None:
    return ABYSS_KINDS.get(key)


def author_name(offer) -> str:
    """Подпись автора: та, что он сам указал для публикации, иначе имя из профиля."""
    signature = ' '.join(str(getattr(offer, 'author', '') or '').split())
    if signature:
        return signature
    from games.club.offers.profiles import profile_display_name

    profile = getattr(offer.user, 'profile', None)
    return profile_display_name(profile) if profile is not None else ''


def keys_in_hub_order() -> list[str]:
    """Типы Бездны в порядке игр на главной; тип не с главной — в конце."""
    from games.sections.hub import HUB_DAILY_SECTION_IDS

    by_game = {kind.game_id: key for key, kind in ABYSS_KINDS.items()}
    order = [by_game[game_id] for game_id in HUB_DAILY_SECTION_IDS if game_id in by_game]
    return order + [key for key in ABYSS_KINDS if key not in order]
