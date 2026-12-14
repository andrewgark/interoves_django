import shlex
from datetime import datetime, timedelta, timezone as dt_timezone

from django.db import connection
from django.db.models import Max, Q
from django.utils import timezone

from games.club.access.game import game_has_ended, game_has_started
from games.club.billing.tickets import (
    stuck_pending_ticket_count,
    stuck_pending_ticket_requests,
)
from games.models import (
    Attempt,
    BugReport,
    CorporateGameOrder,
    Game,
    GameTaskGroup,
    Registration,
    Task,
    TicketRequest,
)
from games.ops.telegram.bot.notify import _escape, _join_lines
from games.ops.telegram.bot.people import moscow_time, team_html
from games.ops.telegram.links import (
    admin_url,
    bug_report_support_url,
    game_site_url,
    game_support_url,
    support_url,
)
from games.ops.telegram.transport.config import (
    admin_is_muted,
    announce_chat_ids,
    clear_admin_mute,
    set_admin_mute,
)
from games.ops.workers.jobs.recheck import recheck_team_task_all_chronological


def _help_text() -> str:
    return _join_lines([
        '<b>Команды админ-чата</b>',
        '',
        '/status — health, деплой, очереди',
        '/pending — неразобранные баги, билеты, корпоративы',
        '/game &lt;id&gt; — сводка по игре',
        '/stuck &lt;id&gt; [мин] — команды без прогресса',
        '/preflight &lt;id&gt; — чеклист перед стартом',
        '/extend &lt;id&gt; &lt;мин&gt; — продлить end_time',
        '/broadcast &lt;id&gt; &lt;текст&gt; — сообщение игрокам на сайте',
        '/recheck &lt;attempt_id&gt; — перепроверить посылки',
        '/deploy — версия деплоя',
        '/db — размер БД и фоновые миграции',
        '/infra — webhook и чаты бота',
        '/digest — дайджест за сутки',
        '/report [дата] — дневной отчёт за вчера или за дату (2026-12-13, 13.12)',
        '/report week [дата] — недельный отчёт за прошлую неделю или за неделю с датой',
        '/ladder — превью сегодняшней лесенки (картинка в этот чат)',
        '/salad — превью сегодняшнего салатика (картинка в этот чат)',
        '/mute &lt;мин&gt; — заглушить рутину',
        '/unmute — включить уведомления',
        '/gift [@username] 1|N|forever — создать код подарка',
        '',
        'Ответ на баг: ответьте (Reply) на сообщение бота о баге — текст уйдёт автору.',
        '',
        'Публичные (личка и чаты): /des, /des_results',
        'Чат-мод: бот шлёт анонсы в группы из TELEGRAM_ANNOUNCE_CHAT_IDS.',
        'Включить анонсы игры: tags.telegram_announce = true у игры.',
    ])


def handle_admin_command(text: str, *, telegram_user_id=None) -> str:
    text = (text or '').strip()
    if not text:
        return 'Пустая команда. /help'

    if text.startswith('/'):
        parts = text.split(maxsplit=1)
        command = parts[0].lower().split('@')[0]
        args_text = parts[1] if len(parts) > 1 else ''
    else:
        command = text.lower()
        args_text = ''

    try:
        args = shlex.split(args_text)
    except ValueError as exc:
        return 'Ошибка разбора аргументов: {}'.format(exc)

    handlers = {
        '/start': _cmd_help,
        '/help': _cmd_help,
        '/status': _cmd_status,
        '/pending': _cmd_pending,
        '/game': _cmd_game,
        '/stuck': _cmd_stuck,
        '/preflight': _cmd_preflight,
        '/extend': _cmd_extend,
        '/broadcast': _cmd_broadcast,
        '/recheck': _cmd_recheck,
        '/deploy': _cmd_deploy,
        '/db': _cmd_db,
        '/infra': _cmd_infra,
        '/digest': _cmd_digest,
        '/report': _cmd_report,
        '/ladder': _cmd_ladder,
        '/salad': _cmd_salad,
        '/mute': _cmd_mute,
        '/unmute': _cmd_unmute,
        '/gift': _cmd_gift,
    }
    handler = handlers.get(command)
    if handler is None:
        return 'Неизвестная команда. /help'
    if command == '/gift':
        return handler(args, telegram_user_id=telegram_user_id)
    return handler(args)


def _cmd_help(_args) -> str:
    return _help_text()


def _cmd_gift(args, *, telegram_user_id=None) -> str:
    from django.contrib.auth import get_user_model

    from games.club.billing.gifts.offers import create_gift, gift_duration_label
    from games.models import Profile
    from games.ops.telegram.transport.api import send_message

    if len(args) == 1:
        recipient = ''
        duration = args[0].strip().lower()
    elif len(args) == 2:
        recipient = args[0].strip()
        duration = args[1].strip().lower()
    else:
        return 'Формат: /gift [@username|numeric Telegram ID] 1|N|forever'

    profile = None
    if recipient:
        profile_qs = Profile.objects.filter(telegram_verified=True)
        if recipient.startswith('@'):
            profile = profile_qs.filter(
                Q(telegram_username__iexact=recipient[1:])
                | Q(telegram_handle__iexact=recipient[1:])
            ).first()
        else:
            try:
                profile = profile_qs.filter(telegram_user_id=int(recipient)).first()
            except ValueError:
                profile = None
        if profile is None:
            return 'Получатель не найден. Для ручного кода используйте /gift 1|N|forever.'

    is_forever = duration in ('forever', 'навсегда', '永久')
    try:
        duration_months = None if is_forever else int(duration)
    except ValueError:
        return 'Срок должен быть числом месяцев или forever.'
    creator = (
        Profile.objects.filter(telegram_user_id=telegram_user_id, telegram_verified=True)
        .select_related('user').values_list('user', flat=True).first()
    )
    User = get_user_model()
    creator = User.objects.filter(pk=creator).first() if creator else User.objects.filter(is_superuser=True).first()
    if creator is None:
        return 'Не найден аккаунт администратора для аудита подарка.'
    try:
        created = create_gift(
            created_by=creator,
            recipient_telegram_user_id=profile.telegram_user_id if profile else None,
            recipient_telegram_username=profile.telegram_username if profile else '',
            duration_months=duration_months,
            is_forever=is_forever,
            created_by_telegram_user_id=telegram_user_id,
        )
    except ValueError as exc:
        return str(exc)

    gift = created.gift
    from django.conf import settings
    base_url = (getattr(settings, 'SITE_BASE_URL', '') or 'https://interoves.com').rstrip('/')
    text = (
        '🎁 <b>Вам подарок — подписка Inter Oves на {}</b>\n\n'
        'Откройте <a href="{}/subscription/">страницу подписки</a> и введите код:\n'
        '<code>{}</code>'
    ).format(gift_duration_label(gift), base_url, created.code)
    delivered = bool(profile and profile.telegram_user_id and send_message(profile.telegram_user_id, text))
    if delivered:
        gift.sent_at = timezone.now()
        gift.save(update_fields=['sent_at'])
    recipient_label = (
        '@{}'.format(profile.telegram_username or profile.telegram_user_id)
        if profile else 'без привязки Telegram'
    )
    delivery_note = '' if delivered else (
        '\n\n<b>Сообщение для получателя:</b>\n{}\n'
        'Перешлите этот текст получателю вручную.'
    ).format(text)
    return 'Подарок создан для {} на {}. Код: <code>{}</code>{}'.format(
        recipient_label,
        gift_duration_label(gift),
        created.code,
        delivery_note,
    )


def _get_game(game_id: str) -> Game | None:
    if not game_id:
        return None
    return Game.objects.filter(pk=game_id).first()


def _cmd_status(_args) -> str:
    from django.conf import settings

    from games.models import AlphabettyDictSuggestion
    from games.ops.telegram.transport.api import get_webhook_info

    pending_bugs = BugReport.objects.filter(status='Pending').count()
    pending_tickets = TicketRequest.objects.filter(status='Pending').count()
    stuck_tickets = stuck_pending_ticket_count()
    pending_orders = CorporateGameOrder.objects.filter(email_sent=False).count()
    pending_dict = AlphabettyDictSuggestion.objects.filter(
        status=AlphabettyDictSuggestion.STATUS_PENDING,
    ).count()

    db_ok = True
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except Exception:
        db_ok = False

    webhook = get_webhook_info() or {}
    mute = 'да' if admin_is_muted() else 'нет'
    version = getattr(settings, 'SITE_DEPLOY_VERSION', '') or '—'

    return _join_lines([
        '<b>Состояние</b>',
        '',
        'Версия: <code>{}</code>'.format(_escape(version)),
        'База: {}'.format('✅ отвечает' if db_ok else '❌ не отвечает'),
        'Уведомления заглушены: {}'.format(mute),
        'Ждут разбора: 🐞 {} · 🎫 {} · 🔤 {}'.format(pending_bugs, pending_tickets, pending_dict),
        'Корпоративные заявки без письма: {}'.format(pending_orders),
        'Зависшие билеты (оплата &gt; 30 мин): {}'.format(stuck_tickets),
        'Чатов для анонсов: {}'.format(len(announce_chat_ids())),
        'Webhook: {}'.format(_escape(webhook.get('url') or '—')),
        '<a href="{}">Очередь в /support</a>'.format(_escape(support_url('/support/pending/'))),
    ])


def _ticket_line(ticket) -> str:
    return '#{} · {} · {} {}'.format(
        ticket.pk, team_html(ticket.team), ticket.money, _escape(ticket.currency),
    )


def _cmd_pending(_args) -> str:
    from games.models import AlphabettyDictSuggestion

    lines = ['<b>Ждут разбора</b>', '']

    pending_bugs = BugReport.objects.filter(status='Pending')
    bugs = pending_bugs.select_related('task').order_by('-time')[:5]
    if bugs:
        lines.append('<b>Баги:</b>')
        for bug in bugs:
            lines.append('<a href="{}">#{}</a> · {} · задание {} · {}'.format(
                _escape(bug_report_support_url(bug)), bug.pk, _escape(bug.game_id),
                _escape(getattr(bug.task, 'number', bug.task_id)),
                _escape(' '.join((bug.text or '').split())[:60]),
            ))
        extra = pending_bugs.count() - len(bugs)
        if extra > 0:
            lines.append('… и ещё {}'.format(extra))
        lines.append('')

    stuck = list(stuck_pending_ticket_requests().select_related('team')[:5])
    if stuck:
        lines.append('<b>Зависшие билеты (оплата &gt; 30 мин):</b>')
        lines.extend(_ticket_line(ticket) for ticket in stuck)
        extra_stuck = stuck_pending_ticket_count() - len(stuck)
        if extra_stuck > 0:
            lines.append('… и ещё {}'.format(extra_stuck))
        lines.append('')

    tickets = TicketRequest.objects.filter(status='Pending').select_related('team').order_by('-time')[:5]
    if tickets:
        lines.append('<b>Билеты:</b>')
        lines.extend(_ticket_line(ticket) for ticket in tickets)
        lines.append('')

    pending_dict = AlphabettyDictSuggestion.objects.filter(status=AlphabettyDictSuggestion.STATUS_PENDING)
    dict_suggestions = pending_dict.order_by('-updated_at')[:5]
    if dict_suggestions:
        lines.append('<b>Словарь Алфавитки:</b>')
        for item in dict_suggestions:
            lines.append('#{} · <code>{}</code> · голосов {}'.format(
                item.pk, _escape(item.word), item.suggest_count,
            ))
        extra_dict = pending_dict.count() - len(dict_suggestions)
        if extra_dict > 0:
            lines.append('… и ещё {}'.format(extra_dict))
        lines.append('')

    orders = CorporateGameOrder.objects.order_by('-created_at')[:3]
    if orders:
        lines.append('<b>Корпоративные заявки (последние):</b>')
        for order in orders:
            lines.append('#{} · {} · {}'.format(
                order.pk, _escape(order.company_name), moscow_time(order.created_at, '%d.%m'),
            ))
        lines.append('')

    if len(lines) == 2:
        lines.append('Очереди пусты.')
    else:
        lines.append('<a href="{}">Очередь в /support</a>'.format(_escape(support_url('/support/pending/'))))
    return _join_lines(lines)


def _cmd_game(args) -> str:
    if not args:
        return 'Использование: /game &lt;id&gt;'
    game = _get_game(args[0])
    if game is None:
        return 'Игра «{}» не найдена.'.format(_escape(args[0]))

    registrations = Registration.objects.filter(game=game).count()
    pending_bugs = BugReport.objects.filter(game=game, status='Pending').count()
    started = game_has_started(game)
    ended = game_has_ended(game)
    start = timezone.localtime(game.get_visible_start_time()).strftime('%d.%m.%Y %H:%M')
    end = timezone.localtime(game.get_visible_end_time()).strftime('%d.%m.%Y %H:%M')

    return _join_lines([
        '<b>{}</b>'.format(_escape(game.get_no_html_name())),
        '',
        'ID: <code>{}</code>'.format(_escape(game.id)),
        'Старт: {} · Конец: {}'.format(start, end),
        'Статус: {}{}'.format(
            'идёт' if started and not ended else ('завершена' if ended else 'ещё не началась'),
            '' if game.is_ready else ' · ⚠️ не готова (is_ready выключен)',
        ),
        'Регистрации: {}'.format(registrations),
        'Неразобранные баги: {}'.format(pending_bugs),
        '<a href="{}">Сайт</a> · <a href="{}">Открыть в /support</a>'.format(
            _escape(game_site_url(game)),
            _escape(game_support_url(game)),
        ),
    ])


def _cmd_stuck(args) -> str:
    if not args:
        return 'Использование: /stuck &lt;game_id&gt; [minutes=30]'
    game = _get_game(args[0])
    if game is None:
        return 'Игра не найдена.'
    minutes = int(args[1]) if len(args) > 1 else 30
    cutoff = timezone.now() - timedelta(minutes=minutes)

    task_ids = list(
        Task.objects.filter(task_group__game_links__game=game, is_removed=False)
        .values_list('pk', flat=True)
        .distinct()
    )
    if not task_ids:
        return 'У игры нет заданий.'

    recent_ok_teams = set(
        Attempt.manager.filter(
            game=game, task_id__in=task_ids, status='Ok', time__gte=cutoff,
        ).exclude(team__isnull=True).values_list('team_id', flat=True)
    )

    stuck = []
    for reg in Registration.objects.filter(game=game).select_related('team'):
        team = reg.team
        if team is None or team.is_hidden or team.is_tester:
            continue
        if team.pk in recent_ok_teams:
            continue
        last_attempt = Attempt.manager.filter(game=game, team=team).aggregate(last=Max('time'))['last']
        stuck.append((team.visible_name or team.name, last_attempt))

    stuck.sort(key=lambda row: row[1] or datetime.min.replace(tzinfo=dt_timezone.utc))
    lines = [
        '<b>Застряли · {}</b>'.format(_escape(game.get_no_html_name())),
        'Нет Ok-посылок за последние {} мин.'.format(minutes),
        '',
    ]
    for name, last_attempt in stuck[:15]:
        when = timezone.localtime(last_attempt).strftime('%H:%M') if last_attempt else '—'
        lines.append('• {} (последняя посылка {})'.format(_escape(name), when))
    if len(stuck) > 15:
        lines.append('… и ещё {}'.format(len(stuck) - 15))
    if not stuck:
        lines.append('Все активные команды с недавним прогрессом.')
    return _join_lines(lines)


def _cmd_preflight(args) -> str:
    if not args:
        return 'Использование: /preflight &lt;game_id&gt;'
    game = _get_game(args[0])
    if game is None:
        return 'Игра не найдена.'

    links = GameTaskGroup.objects.filter(game=game).count()
    tasks = Task.objects.filter(task_group__game_links__game=game, is_removed=False).distinct()
    task_count = tasks.count()
    without_checker = tasks.filter(checker__isnull=True, task_group__checker__isnull=True).count()
    hidden = Task.objects.filter(task_group__game_links__game=game, is_removed=True).distinct().count()
    registrations = Registration.objects.filter(game=game).count()

    issues = []
    if not game.is_ready:
        issues.append('is_ready = False')
    if links == 0:
        issues.append('нет кругов (GameTaskGroup)')
    if task_count == 0:
        issues.append('нет видимых заданий')
    if without_checker:
        issues.append('{} заданий без чекера'.format(without_checker))
    if registrations == 0:
        issues.append('нет регистраций')

    lines = [
        '<b>Preflight · {}</b>'.format(_escape(game.get_no_html_name())),
        '',
        'Кругов: {} · Заданий: {} · Скрытых: {}'.format(links, task_count, hidden),
        'Регистрации: {}'.format(registrations),
        'Announce chat: {}'.format('on' if (game.tags or {}).get('telegram_announce') else 'off'),
    ]
    if issues:
        lines.extend(['', '⚠️ ' + '; '.join(issues)])
    else:
        lines.extend(['', '✅ Критичных проблем не видно.'])
    return _join_lines(lines)


def _cmd_extend(args) -> str:
    if len(args) < 2:
        return 'Использование: /extend &lt;game_id&gt; &lt;minutes&gt;'
    game = _get_game(args[0])
    if game is None:
        return 'Игра не найдена.'
    try:
        minutes = int(args[1])
    except ValueError:
        return 'minutes должны быть числом.'
    if minutes <= 0 or minutes > 24 * 60:
        return 'minutes: от 1 до 1440.'

    old_end = game.get_visible_end_time()
    game.end_time = old_end + timedelta(minutes=minutes)
    if game.visible_end_time is not None:
        game.visible_end_time = game.visible_end_time + timedelta(minutes=minutes)
    game.save()

    new_end = timezone.localtime(game.get_visible_end_time()).strftime('%d.%m.%Y %H:%M')
    return 'Конец игры «{}» продлён на {} мин.\nНовое время: {}'.format(
        _escape(game.get_no_html_name()), minutes, new_end,
    )


def _cmd_broadcast(args) -> str:
    if len(args) < 2:
        return 'Использование: /broadcast &lt;game_id&gt; &lt;текст&gt;'
    game = _get_game(args[0])
    if game is None:
        return 'Игра не найдена.'
    message = ' '.join(args[1:]).strip()
    if not message:
        return 'Пустой текст.'

    from games.realtime.track_compat import _broadcast_game_track_event_commit

    _broadcast_game_track_event_commit(
        game.id,
        'admin.broadcast',
        {'message': message, 'game_id': game.id},
    )
    # Players who opted into game notifications also keep it in their inbox.
    import uuid

    from games.notifications.game_events import notify_registered

    stored = notify_registered(game, 'game.broadcast', text=message[:2000], message_id=uuid.uuid4().hex[:12])
    return 'Broadcast отправлен в track.game.{}: {} (во входящие: {})'.format(
        _escape(game.id), _escape(message[:200]), stored,
    )


def _cmd_recheck(args) -> str:
    if not args:
        return 'Использование: /recheck &lt;attempt_id&gt;'
    try:
        attempt_id = int(args[0])
    except ValueError:
        return 'attempt_id должен быть числом.'

    try:
        result = recheck_team_task_all_chronological(None, attempt_id)
    except Exception as exc:
        return 'Recheck failed: {}'.format(_escape(exc))
    if getattr(result, 'total_actors', None) is not None:
        return 'Recheck поставлен в очередь для attempt #{} (job #{}).'.format(
            attempt_id, result.pk,
        )
    return 'Recheck запущен для attempt #{}.'.format(attempt_id)


def _cmd_deploy(_args) -> str:
    from django.conf import settings

    version = getattr(settings, 'SITE_DEPLOY_VERSION', '') or '—'
    return _join_lines([
        '<b>Deploy</b>',
        '',
        'SITE_DEPLOY_VERSION: <code>{}</code>'.format(_escape(version)),
        '<a href="{}">/meta/deploy-version/</a>'.format(admin_url('/meta/deploy-version/')),
    ])


def _cmd_db(_args) -> str:
    from games.models import Attempt as AttemptModel, ChainTaskState

    lines = ['<b>Database</b>', '', 'Engine: {}'.format(_escape(connection.vendor))]

    if connection.vendor == 'mysql':
        schema = connection.settings_dict.get('NAME', '')
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name, ROUND((data_length + index_length) / 1024 / 1024, 1)
                FROM information_schema.tables
                WHERE table_schema = %s AND table_name IN ('games_attempt', 'games_registration')
                """,
                [schema],
            )
            for table_name, size_mb in cursor.fetchall():
                lines.append('{}: {} MB'.format(table_name, size_mb))

    lines.extend([
        '',
        'Attempts: {}'.format(AttemptModel.objects.count()),
        'ChainTaskState: {}'.format(ChainTaskState.objects.count()),
    ])
    return _join_lines(lines)


def _cmd_infra(_args) -> str:
    from django.conf import settings

    from games.ops.telegram.transport.api import get_webhook_info
    from games.ops.telegram.transport.config import admin_chat_id

    webhook = get_webhook_info() or {}
    announce = announce_chat_ids()
    return _join_lines([
        '<b>Infra</b>',
        '',
        'Admin chat: <code>{}</code>'.format(_escape(admin_chat_id())),
        'Announce chats: {}'.format(', '.join('<code>{}</code>'.format(_escape(c)) for c in announce) or '—'),
        'Webhook URL: {}'.format(_escape(webhook.get('url') or '—')),
        'Pending updates: {}'.format(webhook.get('pending_update_count', '—')),
        'Secret configured: {}'.format('yes' if settings.TELEGRAM_WEBHOOK_SECRET else 'no'),
    ])


def _cmd_digest(_args) -> str:
    from games.ops.telegram.channels.digest import build_daily_digest

    return build_daily_digest()


REPORT_WEEK_WORDS = ('week', 'w', 'неделя', 'нед')
REPORT_USAGE = 'Использование: /report [дата] или /report week [дата]; дата 2026-12-13 или 13.12'


def _parse_report_day(value, today):
    for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    try:
        day = datetime.strptime('{}.{}'.format(value, today.year), '%d.%m.%Y').date()
    except ValueError:
        return None
    # A day without a year is the latest past one: 28.12 in January is last December.
    return day if day < today else day.replace(year=day.year - 1)


def _cmd_report(args) -> str:
    """The scheduled admin report, rebuilt on demand for any finished day or week."""
    from games.ops.telegram.bot.reports import build_admin_report
    from games.ops.telegram.models import TelegramAdminReport

    args = list(args)
    weekly = bool(args) and args[0].lower() in REPORT_WEEK_WORDS
    if weekly:
        args.pop(0)
    if len(args) > 1:
        return REPORT_USAGE
    now = timezone.localtime()
    today = now.date()
    day = None
    if args:
        day = _parse_report_day(args[0], today)
        if day is None:
            return REPORT_USAGE
    if weekly:
        # The report is built as at the Monday after the week holding ``day``.
        end = today - timedelta(days=today.weekday())
        if day is not None:
            end = day + timedelta(days=7 - day.weekday())
            if end > today:
                return 'Эта неделя ещё не закончилась.'
        kind = TelegramAdminReport.REPORT_WEEKLY
    else:
        end = today if day is None else day + timedelta(days=1)
        if end > today:
            return 'Этот день ещё не закончился.'
        kind = TelegramAdminReport.REPORT_DAILY
    at = timezone.make_aware(datetime.combine(end, datetime.min.time()), timezone.get_current_timezone())
    text, _kind, _period = build_admin_report(now=at + timedelta(minutes=25), kind=kind)
    return text


def _cmd_ladder(_args) -> str:
    from games.ops.telegram.channels.ladder import preview_ladder_to_admin

    ok, message = preview_ladder_to_admin()
    if ok:
        return 'Превью отправлено в этот чат.\n{}'.format(message)
    return 'Не удалось: {}'.format(message)


def _cmd_salad(_args) -> str:
    from games.ops.telegram.channels.salad import preview_salad_to_admin

    ok, message = preview_salad_to_admin()
    if ok:
        return 'Превью отправлено в этот чат.\n{}'.format(message)
    return 'Не удалось: {}'.format(message)


def _cmd_mute(args) -> str:
    if not args:
        return 'Использование: /mute &lt;minutes&gt;'
    try:
        minutes = int(args[0])
    except ValueError:
        return 'minutes должны быть числом.'
    if minutes <= 0:
        return 'minutes > 0'
    set_admin_mute(minutes)
    return 'Рутинные admin-уведомления заглушены на {} мин.'.format(minutes)


def _cmd_unmute(_args) -> str:
    clear_admin_mute()
    return 'Admin-уведомления снова включены.'
