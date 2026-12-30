"""Предложения Криптиков и порошков для консоли раздела: как у Лесенок и Салатиков.

Вкладки «Отправленные» и «На доработке», правка до приёма и возврат принятого
(support_daily_console.js, ``mountOffers``). Модуль предложений раздела
(``SimpleDailySection.offers_module``) даёт ``OFFER_MODEL``, ``OfferError``,
``CONTENT_FIELDS``, ``serialize_offer``, ``update_offer_content``, ``preview``
и ``editor_extra`` — готовый HTML и замечания к списку предложений.
"""

from __future__ import annotations

from typing import Any, Iterable

from games.club.offers.profiles import normalize_telegram_handle


def _queryset(module):
    return module.OFFER_MODEL.objects.select_related(
        'user', 'user__profile', 'accepted_link', 'reviewed_by__profile',
    )


def _rows(module, offers: Iterable) -> list[dict[str, Any]]:
    from games.abyss.editing import was_published

    offers = list(offers)
    extra = module.editor_extra(offers)
    rows = []
    for offer in offers:
        profile = getattr(offer.user, 'profile', None)
        rows.append({
            **module.serialize_offer(offer).to_dict(),
            'updated_at': offer.updated_at.isoformat(),
            'telegram_handle': normalize_telegram_handle(getattr(profile, 'telegram_handle', '') or ''),
            'accepted_link_id': offer.accepted_link_id,
            'production_number': offer.accepted_link.number if offer.accepted_link_id else None,
            # Уже решали в Бездне: ответ не меняет и редактор.
            'answer_locked': was_published(module.KIND, offer),
            **extra.get(offer.pk, {}),
        })
    return rows


def payload(module) -> dict[str, list]:
    """``offers`` — на проверке, ``revisions`` — возвращены автору и ещё не присланы снова."""
    model = module.OFFER_MODEL
    return {
        'offers': _rows(module, _queryset(module).filter(status=model.STATUS_SENT).order_by('sent_at')),
        'revisions': _rows(module, _queryset(module).filter(
            status=model.STATUS_DRAFT, sent_at__isnull=False,
        ).order_by('-updated_at')),
    }


def by_link(module, link_ids) -> dict[str, dict]:
    """Чей это день: ``{link_id: {…}}`` для метки «автор», Telegram и кнопки «на доработку»."""
    out = {}
    for offer in _queryset(module).filter(accepted_link_id__in=list(link_ids)):
        profile = getattr(offer.user, 'profile', None)
        out[str(offer.accepted_link_id)] = {
            'id': offer.pk, 'status': offer.status,
            'telegram_handle': normalize_telegram_handle(getattr(profile, 'telegram_handle', '') or ''),
        }
    return out


def get_offer(module, **lookup):
    return _queryset(module).filter(**lookup).first()


def row(module, offer) -> dict[str, Any]:
    return _rows(module, [get_offer(module, pk=offer.pk)])[0]


def save(module, offer, fields: dict[str, str]):
    """Правка редактором до приёма; комментарий автора не трогаем."""
    from games.abyss.editing import was_published

    model = module.OFFER_MODEL
    # Отправленное или возвращённое: черновик, который не присылали, — дело автора.
    if not (offer.status == model.STATUS_SENT or (offer.status == model.STATUS_DRAFT and offer.sent_at)):
        raise module.OfferError('Править можно только то, что на проверке или на доработке')
    # A field the form did not send keeps its value; a ticked box is '1'.
    raw = {key: fields.get(key, getattr(offer, key)) for key in module.CONTENT_FIELDS}
    content = {key: '1' if value is True else str(value or '') for key, value in raw.items()}
    return module.update_offer_content(
        offer, **content, comment=offer.comment, allow_non_draft=True,
        played=was_published(module.KIND, offer),
    )


def take_day_back(module, offer) -> None:
    """Снять принятый день с расписания; правки редакторов в нём остаются у автора.

    Вызывают под блокировкой предложения. Вышедший день снять нельзя.
    """
    from games.abyss.editing import was_published
    from games.console.games.simple_daily import SimpleDailyError
    from games.console.games.simple_daily_sections import console_for

    link = offer.accepted_link
    if link is None:
        return
    console = console_for(module.KIND)
    try:
        fields = console.detail(link.pk)['fields']
        console.withdraw_for_revision(link)
    except SimpleDailyError as exc:
        raise module.OfferError(str(exc)) from exc
    # Удаление слота вернуло предложение в очередь (cascade_delete_link).
    offer.refresh_from_db()
    keep = {'answer', 'answers'} if was_published(module.KIND, offer) else set()
    for key in module.CONTENT_FIELDS:
        if key in fields and key not in keep:
            setattr(offer, key, fields[key] == '1' if key == 'syllable_check' else fields[key])
    offer.save(update_fields=[*module.CONTENT_FIELDS, 'updated_at'])
