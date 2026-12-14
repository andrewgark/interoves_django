"""Типы заданий Бездны: как показать предложение каждого типа в каталоге.

Новый тип подключается одной записью в ``ABYSS_KINDS``: каталогу, главной и
модерации больше ничего знать о нём не нужно. Название в каталоге не должно
выдавать ответ: у Цензурки это название статьи, у Алфавитки — само слово,
поэтому их ``title`` будет пустым.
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

    @property
    def model(self):
        return import_string(self.model_path)

    def _offers(self, name):
        return import_string('{}.{}'.format(self.offers_module, name))

    def prepare(self, offer) -> None:
        """Проверка черновика перед публикацией; ошибка — kind.error с готовым текстом."""
        self._offers('prepare_for_publication')(offer)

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
            title=lambda offer: _clip(offer.intro),
            play_url=_ladder_url,
            offers_module='games.club.offers.ladder',
            error_name='LadderOfferError',
            task_type='raddle',
            author_page='ui_create_ladder',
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
