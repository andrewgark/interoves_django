"""Как задания попадают в Бездну и уходят из неё.

Три пути внутрь:

* автор отправил задание в ежедневные с галочкой «если не возьмут — в
  Бездну» (``set_fallback``), и модератор нажал «В Бездну» — задание сразу
  опубликовано (``publish_offer``);
* модератор нажал «В Бездну» без такого согласия — Бездну предлагают автору,
  и задание выходит, когда автор согласится (``accept_invitation``);
* автор выкладывает черновик сам (``request_publication``): первые задания
  нового автора ждут проверки, у проверенного автора выходят сразу.

Автор может снять задание (``withdraw``), модератор — скрыть (``moderate``);
в обоих случаях предложение возвращается автору черновиком.

Жалобы игроков (обычная кнопка «Сообщить о проблеме») приходят в админ-чат с
кнопкой «Скрыть из Бездны»; после жалоб от ``COMPLAINTS_TO_HOLD`` разных
игроков задание само уходит из списков (``held``) до решения модератора
(``complaint_filed``).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from games.abyss.kinds import get_kind
from games.abyss.models import AbyssEntry

logger = logging.getLogger('application')

# Статус предложения, пока его запись в Бездне invited, pending или published
# (у каждой модели offer свой STATUS_ABYSS с этим значением). Такое
# предложение не правится автором и не стоит в очереди «отправленных».
OFFER_STATUS_ABYSS = 'abyss'
LIVE_STATUSES = (
    AbyssEntry.STATUS_INVITED, AbyssEntry.STATUS_PENDING, AbyssEntry.STATUS_PUBLISHED, AbyssEntry.STATUS_HELD,
)
# Модератор может скрыть задание в этих статусах; одобрить — ждущее проверки или придержанное.
HIDEABLE_STATUSES = (AbyssEntry.STATUS_PENDING, AbyssEntry.STATUS_PUBLISHED, AbyssEntry.STATUS_HELD)
# Жалобы от стольких разных игроков убирают задание из списков до решения модератора.
COMPLAINTS_TO_HOLD = 3
# Автор без проверки: столько его заданий уже вышло (в Бездне или в ежедневных).
TRUSTED_AFTER = 2
# Предложения всех типов: принятое в ежедневные тоже делает автора проверенным.
OFFER_MODELS = ('LadderOffer', 'WordSaladOffer', 'AlphabettyOffer', 'CrypticOffer', 'CensorlyOffer', 'PoroshokOffer')


class AbyssError(Exception):
    """Ошибка с готовым текстом для модератора или автора."""


def abyss_public() -> bool:
    """Раздел открыт всем; до запуска его видят только staff."""
    return bool(getattr(settings, 'ABYSS_PUBLIC', False))


def abyss_visible_to(user) -> bool:
    if abyss_public():
        return True
    return bool(getattr(user, 'is_authenticated', False) and getattr(user, 'is_staff', False))


def entry_for_offer(kind_key: str, offer_id: int) -> AbyssEntry | None:
    return AbyssEntry.objects.filter(kind=kind_key, offer_id=offer_id).first()


def author_is_trusted(user) -> bool:
    """Два вышедших задания и ни одного скрытого модератором (даже если его потом вернули)."""
    from games import models

    entries = AbyssEntry.objects.filter(author=user)
    if entries.filter(hidden_at__isnull=False).exists():
        return False
    count = entries.filter(status=AbyssEntry.STATUS_PUBLISHED).count()
    for name in OFFER_MODELS:
        if count >= TRUSTED_AFTER:
            break
        model = getattr(models, name)
        count += model.objects.filter(user=user, status=model.STATUS_ACCEPTED).count()
    return count >= TRUSTED_AFTER


def _kind(kind_key: str):
    kind = get_kind(kind_key)
    if kind is None:
        raise AbyssError('Этот тип заданий пока не выкладывается в Бездну')
    return kind


def _lock(kind, offer):
    return kind.model.objects.select_for_update().select_related('user', *kind.related).get(pk=offer.pk)


def _lock_entry(kind, offer) -> AbyssEntry | None:
    return AbyssEntry.objects.select_for_update().filter(kind=kind.key, offer_id=offer.pk).first()


def _build_task(kind, offer) -> None:
    """Криптику задание собирают при публикации; ошибка откатит всю публикацию."""
    try:
        kind.build_task(offer)
    except kind.error as exc:
        raise AbyssError(str(exc)) from exc


def _check_playable(kind, offer) -> None:
    if not offer.task_group_id or not kind.play_url(offer):
        raise AbyssError('Это предложение нельзя решить по ссылке')


def _catalog_changed() -> None:
    """Каталог кешируется (games.abyss.catalog): сбросить после коммита."""
    from games.abyss.catalog import invalidate_catalog

    transaction.on_commit(invalidate_catalog)


def _credit_author(offer) -> None:
    """Как при приёме в ежедневные: автор не попадает в таблицу результатов своего задания."""
    profile = getattr(offer.user, 'profile', None)
    if profile is not None and offer.task_group_id:
        offer.task_group.authors.add(profile)


def _check_not_in_twice(offer, entry) -> None:
    """Одно задание — одна запись: партию Цензурки по статье могли предложить двое."""
    others = AbyssEntry.objects.filter(task_group_id=offer.task_group_id, status__in=LIVE_STATUSES)
    if entry is not None:
        others = others.exclude(pk=entry.pk)
    if others.exists():
        raise AbyssError('Это задание уже в Бездне')


def _check_not_scheduled(offer) -> None:
    """Задание из ежедневного расписания в Бездну не идёт: Бездна раскрыла бы выпуск.

    Так бывает у Цензурки: статью из чужого принятого предложения можно
    выложить своим. Собственные ссылки случайных игр — не расписание.
    """
    from games.models import GameTaskGroup

    links = GameTaskGroup.objects.filter(task_group_id=offer.task_group_id).exclude(
        GameTaskGroup.random_game_link_q(),
    )
    if links.exists():
        raise AbyssError('Это задание уже стоит в ежедневных')


def _next_number(kind) -> int:
    """Следующий «Б-N» этого типа. Блокирует пронумерованные записи типа:
    две публикации сразу не получат один номер."""
    taken = list(
        AbyssEntry.objects.select_for_update().filter(kind=kind.key, number__isnull=False)
        .values_list('number', flat=True)
    )
    return max(taken, default=0) + 1


def _save_entry(kind, offer, entry, *, status, by=None, note='', by_author=None, before=None):
    now = timezone.now()
    fields = {
        'task_group_id': offer.task_group_id,
        'author_id': offer.user_id,
        'status': status,
        'moderator_note': note,
    }
    if by_author is not None:
        fields['by_author'] = by_author
    if before is not None:
        fields['offer_status_before'] = before
    if status == AbyssEntry.STATUS_PUBLISHED:
        fields['published_at'] = now
        fields['published_by'] = by
        if entry is None or not entry.number:
            fields['number'] = _next_number(kind)
    if status in LIVE_STATUSES:
        _check_not_in_twice(offer, entry)
        _check_not_scheduled(offer)
    if status == AbyssEntry.STATUS_PUBLISHED:
        _credit_author(offer)
    _catalog_changed()
    if entry is None:
        return AbyssEntry.objects.create(kind=kind.key, offer_id=offer.pk, **fields)
    for name, value in fields.items():
        setattr(entry, name, value)
    entry.save()
    return entry


def _set_offer_status(offer, status, *, note=None) -> None:
    offer.status = status
    fields = ['status', 'updated_at']
    if note is not None:
        offer.admin_note = note
        fields.append('admin_note')
    offer.save(update_fields=fields)


def _after_commit_notify_author(kind_key, offer, notification_kind) -> None:
    """Автору пишем, только когда Бездна открыта всем: до запуска ссылка вела бы в 404."""
    if not abyss_public():
        return

    def send():
        from games.notifications.catalog import notify_offer

        try:
            notify_offer(notification_kind, kind_key, offer)
        except Exception:
            # Уведомление не должно отменять уже принятое решение.
            logger.exception('Failed to notify author: %s %s:%s', notification_kind, kind_key, offer.pk)

    transaction.on_commit(send)


def _after_commit_notify_admin(entry_id, *, edited=False) -> None:
    def send():
        from games.ops.telegram.bot.notify import notify_abyss_entry

        try:
            notify_abyss_entry(entry_id, edited=edited)
        except Exception:
            logger.exception('Failed to notify admin about abyss entry %s', entry_id)

    transaction.on_commit(send)


def notify_admin_about_edit(entry_id) -> None:
    """Автор поправил задание в Бездне: карточка с ним, каким оно стало, в админ-чат."""
    _after_commit_notify_admin(entry_id, edited=True)


@transaction.atomic
def set_fallback(kind_key: str, offer, enabled: bool) -> None:
    """Галочка при отправке в ежедневные: «если не возьмут — опубликовать в Бездне»."""
    kind = _kind(kind_key)
    entry = _lock_entry(kind, offer)
    if entry is not None and entry.status in LIVE_STATUSES:
        return
    if enabled:
        # Запись знает задание с самого начала: Криптику его собирают уже здесь.
        _build_task(kind, offer)
        _save_entry(kind, offer, entry, status=AbyssEntry.STATUS_FALLBACK)
    elif entry is not None and entry.status == AbyssEntry.STATUS_FALLBACK:
        entry.delete()


def drop_fallback(kind_key: str, offer_id: int) -> None:
    """Предложение больше не ждёт решения по ежедневным: согласие «если не возьмут — в Бездну» не нужно.

    Его спрашивают заново при каждой отправке (``set_fallback``).
    """
    AbyssEntry.objects.filter(kind=kind_key, offer_id=offer_id, status=AbyssEntry.STATUS_FALLBACK).delete()


def drops_fallback(kind_key: str):
    """Декоратор решения редакторов (принять, не брать, на доработку), которое возвращает предложение."""
    import functools

    def decorate(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            offer = func(*args, **kwargs)
            drop_fallback(kind_key, offer.pk)
            return offer
        return wrapper
    return decorate


@transaction.atomic
def publish_offer(kind_key: str, offer, *, by=None, note: str = '') -> AbyssEntry:
    """Модератор: «в ежедневные не берём, но в Бездну — да».

    С согласием автора задание выходит сразу, без него — Бездну предлагают
    автору. Возвращает запись: её статус говорит, что произошло.
    """
    kind = _kind(kind_key)
    offer = _lock(kind, offer)
    if offer.status == OFFER_STATUS_ABYSS:
        raise AbyssError('Уже в Бездне')
    if offer.status != kind.model.STATUS_SENT:
        raise AbyssError('В Бездну можно выложить только отправленное предложение')
    _build_task(kind, offer)
    _check_playable(kind, offer)
    entry = _lock_entry(kind, offer)
    consented = entry is not None and entry.status == AbyssEntry.STATUS_FALLBACK
    status = AbyssEntry.STATUS_PUBLISHED if consented else AbyssEntry.STATUS_INVITED
    before = offer.status
    _set_offer_status(offer, OFFER_STATUS_ABYSS, note=(note or '').strip())
    entry = _save_entry(kind, offer, entry, status=status, by=by, by_author=False, before=before)
    _after_commit_notify_author(kind.key, offer, 'offer.abyss' if consented else 'offer.abyss_invite')
    return entry


def _check_author(offer, user) -> None:
    if user is None or offer.user_id != getattr(user, 'pk', None):
        raise AbyssError('Это не ваше задание')


@transaction.atomic
def request_publication(kind_key: str, offer, user) -> AbyssEntry:
    """Автор выкладывает свой черновик в Бездну сам."""
    kind = _kind(kind_key)
    offer = _lock(kind, offer)
    _check_author(offer, user)
    # Только черновик: отправленное ждёт решения по ежедневным, а принятое
    # (даже возвращённое на доработку) — будущий или вышедший выпуск.
    if offer.status not in kind.publishable_statuses or offer.accepted_link_id:
        raise AbyssError(
            'В Бездну можно выложить только черновик' if kind.publishable_statuses == ('draft',)
            else 'Это предложение уже нельзя выложить в Бездну'
        )
    try:
        kind.prepare(offer)
    except kind.error as exc:
        raise AbyssError(str(exc)) from exc
    _build_task(kind, offer)
    _check_playable(kind, offer)
    _check_weekly_limit(kind, user)
    trusted = author_is_trusted(user)
    if not trusted and kind.max_pending:
        waiting = AbyssEntry.objects.filter(author=user, kind=kind.key, status=AbyssEntry.STATUS_PENDING).count()
        if waiting >= kind.max_pending:
            raise AbyssError('Дождитесь, пока мы посмотрим ваши задания, которые уже ждут проверки')
    entry = _lock_entry(kind, offer)
    status = AbyssEntry.STATUS_PUBLISHED if trusted else AbyssEntry.STATUS_PENDING
    before = offer.status
    _set_offer_status(offer, OFFER_STATUS_ABYSS, note='')
    entry = _save_entry(kind, offer, entry, status=status, by_author=True, before=before)
    _after_commit_notify_admin(entry.pk)
    return entry


WEEK = timedelta(days=7)


def weekly_quota(kind, user) -> dict | None:
    """Недельный лимит автора: {limit, used, left, frees_at}; None — у типа лимита нет.

    Считается только выложенное автором самим: задания, выложенные
    модератором из очереди предложений, лимит не занимают. ``frees_at`` —
    когда освободится место (ждущие проверки освобождают его, только
    когда их посмотрят).
    """
    if not kind.weekly_limit or user is None:
        return None
    now = timezone.now()
    since = now - WEEK
    entries = AbyssEntry.objects.filter(author=user, kind=kind.key, by_author=True).filter(
        Q(status=AbyssEntry.STATUS_PENDING)
        | Q(published_at__gte=since)
        | Q(hidden_at__gte=since),
    )
    used = 0
    frees = []
    for entry in entries.only('status', 'published_at', 'hidden_at'):
        used += 1
        if entry.status == AbyssEntry.STATUS_PENDING and entry.published_at is None:
            continue
        times = [t for t in (entry.published_at, entry.hidden_at) if t is not None and t >= since]
        if times:
            frees.append(max(times) + WEEK)
    return {
        'limit': kind.weekly_limit,
        'used': used,
        'left': max(0, kind.weekly_limit - used),
        'frees_at': min(frees) if frees else None,
    }


def quota_text(kind_key: str, user) -> str:
    """Строка для страницы автора: сколько ещё можно выложить в Бездну на этой неделе."""
    kind = get_kind(kind_key)
    quota = weekly_quota(kind, user) if kind is not None else None
    if quota is None:
        return ''
    if quota['left'] > 0:
        return 'Сами вы можете выложить в Бездну ещё {} из {} за неделю.'.format(quota['left'], quota['limit'])
    return 'Лимит Бездны на неделю исчерпан. {}'.format(_when_frees(quota))


def _check_weekly_limit(kind, user) -> None:
    """Лёгкий тип: не больше ``weekly_limit`` заданий, выложенных автором за 7 дней.

    Считаются ждущие проверки, вышедшие за неделю и скрытые за неделю: снять
    и выложить заново лимит не обходит.
    """
    quota = weekly_quota(kind, user)
    if quota is not None and quota['left'] <= 0:
        raise AbyssError('За неделю можно выложить не больше {} заданий типа «{}». {}'.format(
            kind.weekly_limit, kind.label, _when_frees(quota),
        ))


def _when_frees(quota) -> str:
    from django.utils import formats

    if quota['frees_at'] is None:
        return 'Место освободится, когда мы посмотрим ваши задания.'
    return 'Следующее можно будет выложить {}.'.format(
        formats.date_format(timezone.localtime(quota['frees_at']), 'j E, H:i'),
    )


@transaction.atomic
def accept_invitation(kind_key: str, offer, user) -> AbyssEntry:
    kind = _kind(kind_key)
    offer = _lock(kind, offer)
    _check_author(offer, user)
    entry = _lock_entry(kind, offer)
    if entry is None or entry.status != AbyssEntry.STATUS_INVITED:
        raise AbyssError('Приглашение в Бездну уже неактуально')
    return _save_entry(kind, offer, entry, status=AbyssEntry.STATUS_PUBLISHED)


def _return_status(kind, entry) -> str:
    """Куда вернуть снятое автором: не выходившее — откуда пришло, иначе ``return_status``.

    Отправленную Цензурку, которую автор выложил сам и передумал до проверки,
    редакторы ещё не смотрели: она возвращается в их очередь. Вышедшую в
    ежедневные уже не берут, она становится «не выбранной».
    """
    before = entry.offer_status_before
    if entry.status == AbyssEntry.STATUS_PENDING and entry.published_at is None and before in kind.publishable_statuses:
        return before
    return kind.return_status


@transaction.atomic
def withdraw(kind_key: str, offer, user) -> AbyssEntry:
    """Автор снимает задание, отказывается от приглашения или от проверки."""
    kind = _kind(kind_key)
    offer = _lock(kind, offer)
    _check_author(offer, user)
    entry = _lock_entry(kind, offer)
    if entry is None or entry.status not in LIVE_STATUSES:
        raise AbyssError('Задания нет в Бездне')
    _set_offer_status(offer, _return_status(kind, entry))
    entry.status = AbyssEntry.STATUS_WITHDRAWN
    entry.save(update_fields=['status', 'updated_at'])
    _catalog_changed()
    return entry


@transaction.atomic
def moderate(entry_id: int, *, approve: bool, by=None, note: str = '') -> AbyssEntry:
    """Модератор: опубликовать ждущее проверки, вернуть придержанное по жалобам или скрыть."""
    entry = AbyssEntry.objects.select_for_update().filter(pk=entry_id).first()
    if entry is None:
        raise AbyssError('Задание не найдено')
    kind = _kind(entry.kind)
    offer = kind.model.objects.select_for_update().select_related('user').filter(pk=entry.offer_id).first()
    if offer is None:
        raise AbyssError('Предложение удалено')
    if approve and entry.status == AbyssEntry.STATUS_HELD:
        # Жалобы не подтвердились: задание возвращается на своё место в «Новых».
        entry.status = AbyssEntry.STATUS_PUBLISHED
        entry.complaints_since = timezone.now()
        entry.save(update_fields=['status', 'complaints_since', 'updated_at'])
        _catalog_changed()
        return entry
    if approve:
        if entry.status != AbyssEntry.STATUS_PENDING:
            raise AbyssError('Уже решено: {}'.format(entry.get_status_display().lower()))
        entry = _save_entry(kind, offer, entry, status=AbyssEntry.STATUS_PUBLISHED, by=by)
        _after_commit_notify_author(kind.key, offer, 'offer.abyss')
        return entry
    if entry.status not in HIDEABLE_STATUSES:
        raise AbyssError('Уже решено: {}'.format(entry.get_status_display().lower()))
    note = (note or '').strip()
    _close_complaints(entry)
    _set_offer_status(offer, kind.return_status, note=note)
    entry.status = AbyssEntry.STATUS_HIDDEN
    entry.moderator_note = note
    entry.hidden_at = timezone.now()
    entry.save(update_fields=['status', 'moderator_note', 'hidden_at', 'updated_at'])
    _catalog_changed()
    _after_commit_notify_author(kind.key, offer, 'offer.abyss_hidden')
    return entry


@transaction.atomic
def set_hidden_note(entry_id: int, note: str) -> AbyssEntry:
    """Причина скрытия, присланная модератором после «Скрыть»: её увидит автор.

    Уведомление ``offer.abyss_hidden`` берёт заметку предложения в момент
    показа, а его копия в Telegram уходит через пару минут: ответ, пришедший
    раньше, попадёт и туда.
    """
    entry = AbyssEntry.objects.select_for_update().filter(pk=entry_id).first()
    if entry is None:
        raise AbyssError('Задание не найдено')
    if entry.status != AbyssEntry.STATUS_HIDDEN:
        raise AbyssError('Задание уже не скрыто: {}'.format(entry.get_status_display().lower()))
    kind = _kind(entry.kind)
    offer = kind.model.objects.select_for_update().filter(pk=entry.offer_id).first()
    if offer is None:
        raise AbyssError('Предложение удалено')
    note = (note or '').strip()
    entry.moderator_note = note
    entry.save(update_fields=['moderator_note', 'updated_at'])
    offer.admin_note = note
    offer.save(update_fields=['admin_note', 'updated_at'])
    return entry


# ---- жалобы игроков ---------------------------------------------------------

def _complaints(entry):
    """Жалобы на задание записи, после публикации или после «Вернуть»; без автора."""
    from games.models import BugReport

    since = entry.complaints_since or entry.published_at
    reports = BugReport.objects.filter(task__task_group_id=entry.task_group_id).exclude(user_id=entry.author_id)
    if since is not None:
        reports = reports.filter(time__gte=since)
    return reports


def complaint_entry(task_group_id) -> AbyssEntry | None:
    """Запись Бездны, к которой относится жалоба: вышедшая или придержанная."""
    return AbyssEntry.objects.filter(
        task_group_id=task_group_id,
        status__in=(AbyssEntry.STATUS_PUBLISHED, AbyssEntry.STATUS_HELD),
    ).first()


def complaint_reporters(entry) -> int:
    """Сколько разных игроков или команд пожаловались; все анонимы вместе — за одного.

    Аноним меняет ключ, просто очистив cookies: иначе три жалобы с одного
    браузера убирали бы чужое задание из списков.
    """
    seen = set()
    for user_id, team_id in _complaints(entry).values_list('user_id', 'team_id'):
        seen.add(('user', user_id) if user_id else ('team', team_id) if team_id else ('anon',))
    return len(seen)


@transaction.atomic
def complaint_filed(report) -> AbyssEntry | None:
    """Жалоба на задание из Бездны: на ``COMPLAINTS_TO_HOLD``-й задание уходит из списков.

    Возвращает запись, если её только что придержали.
    """
    entry = complaint_entry(report.task.task_group_id) if report.task_id else None
    if entry is None or not entry.is_published:
        return None
    entry = AbyssEntry.objects.select_for_update().get(pk=entry.pk)
    if not entry.is_published or complaint_reporters(entry) < COMPLAINTS_TO_HOLD:
        return None
    entry.status = AbyssEntry.STATUS_HELD
    entry.save(update_fields=['status', 'updated_at'])
    _catalog_changed()
    transaction.on_commit(lambda: _notify_held(entry.pk))
    return entry


def _notify_held(entry_id) -> None:
    try:
        from games.ops.telegram.bot.notify import notify_abyss_entry

        notify_abyss_entry(entry_id)
    except Exception:
        logger.exception('event=abyss_held_notify_failed entry=%s', entry_id)


def _close_complaints(entry) -> None:
    """Скрыли задание — его жалобы рассмотрены."""
    from games.models import BugReport

    _complaints(entry).filter(status=BugReport.STATUS_PENDING).update(status=BugReport.STATUS_REVIEWED)


# ---- состояние для страницы автора -----------------------------------------

STATE_LABELS = {
    AbyssEntry.STATUS_FALLBACK: ('', 'Если не возьмут в ежедневные, выложим в Бездну.'),
    AbyssEntry.STATUS_INVITED: (
        'Можно в Бездну',
        'В ежедневные не взяли, но задание можно выложить в Бездну: там его решат все желающие.',
    ),
    AbyssEntry.STATUS_PENDING: ('Ждёт проверки', 'Посмотрим и выложим в Бездну.'),
    AbyssEntry.STATUS_PUBLISHED: ('В Бездне', ''),
    AbyssEntry.STATUS_HELD: ('Ждёт проверки', 'Игроки пожаловались: пока смотрим, задания нет в списках Бездны.'),
    AbyssEntry.STATUS_HIDDEN: ('Убрано из Бездны', ''),
    AbyssEntry.STATUS_WITHDRAWN: ('Снято из Бездны', ''),
}


def published_hint(row) -> str:
    """Как задание принимают игроки: для строки автора (``row`` из каталога)."""
    if row is None:
        return ''
    if row.is_sunk:
        return 'Утонуло: много дизлайков. В списках Бездны его нет, по ссылке оно открывается.'
    if not row.solves:
        return 'Пока никто не решил.'
    text = 'Решили: {}.'.format(row.solves)
    if row.like_percent is not None:
        text += ' Лайков {}% из {} голосов.'.format(row.like_percent, row.votes)
    elif row.votes:
        text += ' Голосов пока мало: {}.'.format(row.votes)
    return text


def author_states(kind_key: str, offer_ids) -> dict[int, dict]:
    """Состояние в Бездне для строк «Мои …»: {offer_id: {status, label, hint, editable, path, results_url}}.

    ``editable`` — автор может править задание, пока оно в Бездне (games.abyss.editing);
    ``path`` и ``results_url`` — номерной адрес задания и его таблицы («» до первого выхода).
    """
    from games.abyss.catalog import shared_rows
    from games.abyss.editing import entry_played, live_status_editable
    from games.abyss.results import results_url

    kind = get_kind(kind_key)
    states = {}
    rows = None
    for entry in AbyssEntry.objects.filter(kind=kind_key, offer_id__in=list(offer_ids)):
        if entry.status not in STATE_LABELS:
            continue
        label, hint = STATE_LABELS[entry.status]
        if entry.status == AbyssEntry.STATUS_PUBLISHED:
            if rows is None:
                rows = {row.entry_id: row for row in shared_rows()}
            hint = published_hint(rows.get(entry.pk))
        states[entry.offer_id] = {
            'status': entry.status, 'label': label, 'hint': hint, 'was_published': entry.published_at is not None,
            # Решали не только автор: ответ (сетка Салатика) не меняется (games.abyss.editing).
            'played': entry_played(entry),
            'editable': live_status_editable(kind, entry.status),
            'path': entry.path, 'results_url': results_url(entry),
        }
    return states


def attach_states(kind_key: str, rows: list[dict]) -> list[dict]:
    """Добавить ``abyss`` к сериализованным предложениям (на месте и вернуть)."""
    # У Лесенок в списке есть и вышедшие слоты без предложения: id «slot-N».
    ids = [row['id'] for row in rows if isinstance(row.get('id'), int)]
    states = author_states(kind_key, ids)
    kind = get_kind(kind_key)
    for row in rows:
        state = states.get(row['id']) if isinstance(row.get('id'), int) else None
        # Согласие важно, только пока предложение ждёт решения: у принятого,
        # отклонённого или возвращённого на доработку подсказка обманывала бы.
        if state is not None and state['status'] == AbyssEntry.STATUS_FALLBACK and row.get('status') != 'sent':
            state = None
        if state is not None and _left_the_abyss(kind, state, row):
            # У Цензурки снятое и скрытое становится «не выбранным», как
            # отклонённое редакторами: пометка говорит, что случилось на самом деле.
            row['status_label'] = state['label']
        row['abyss'] = state
    return rows


def _left_the_abyss(kind, state, row) -> bool:
    if kind is None or kind.return_status == 'draft' or row.get('status') != kind.return_status:
        return False
    return state['status'] == AbyssEntry.STATUS_HIDDEN or (
        state['status'] == AbyssEntry.STATUS_WITHDRAWN and state['was_published']
    )
