import json
import logging

from django.contrib.auth.views import LoginView
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from games.console.feed.chain import build_chain_context, format_chain_state
from games.console.feed.live import get_live_feed
from games.console.feed.preview import (
    ActorSpec,
    build_preview_game_context,
    build_preview_task_group_context,
    parse_actor_spec,
)
from games.console.feed.social import (
    SocialSupportError,
    create_post_with_plan as social_create_post_with_plan,
    delete_post as social_delete_post,
    get_post as social_get_post,
    list_posts as social_list_posts,
    publish_network as social_publish_network,
    regenerate_image_state as social_regenerate_image_state,
    request_post_image_regeneration as social_request_post_image_regeneration,
    serialize_post as social_serialize_post,
    sync_from_telegram as social_sync_from_telegram,
    update_post as social_update_post,
)
from games.console.feed.stats import collect_support_stats
from games.console.feed.stuck import get_stuck_teams
from games.console.games.catalog import get_all_games_by_project
from games.console.games.censorly import (
    CensorlySupportError,
    accept_censorly_offer,
    generate_from_title as censorly_create_from_title,
    generate_random as censorly_create_random,
    list_censorly_offers,
    list_random_rows as censorly_list_random_rows,
    list_schedule_rows,
    queue_article_audit as censorly_queue_article_audit,
    refetch_article_text as censorly_refetch_article_text,
    reject_censorly_offer,
    reset_my_progress as censorly_reset_my_progress,
)
from games.console.games.sections import get_sections_dashboard
from games.console.http.access import support_console_required
from games.console.http.queues import dashboard_context as queues_dashboard_context
from games.console.people.actor import (
    build_anon_context,
    build_game_context,
    build_team_context,
    build_user_context,
)
from games.console.people.pending import get_pending_queue
from games.console.people.search import search
from games.models import (
    CensorlyCategory,
    CensorlyObjectType,
    CensorlyPoolEntry,
    Game,
    Team,
)
from games.puzzles.censorly.article.admin import (
    DIFFICULTIES as CENSORLY_POOL_DIFFICULTIES,
    pool_rows,
    save_pool_entry,
    taxonomy as censorly_pool_taxonomy,
)
from games.puzzles.censorly.article.wiki import WikiFetchError, fetch_article
from games.puzzles.censorly.text.tokenize import build_puzzle_payload, title_content_lemmas
from games.site.http.request_util import json_boolean_field, parse_json_object_body

logger = logging.getLogger('games.support.views')


def _json_body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


def _json_object_body(request):
    """Parse a JSON request whose top-level value must be an object."""
    return parse_json_object_body(request)


class SupportLoginView(LoginView):
    template_name = 'support/login.html'
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.get_redirect_url() or reverse('support:hub')


def _feed_kwargs_from_request(request):
    kind = request.GET.get('kind', 'all')
    if kind not in ('all', 'attempts', 'hints'):
        kind = 'all'
    status = request.GET.get('status') or None
    if status and status not in ('Ok', 'Pending', 'Partial', 'Wrong'):
        status = None
    hours_raw = request.GET.get('hours')
    hours = None
    if hours_raw:
        try:
            hours = int(hours_raw)
        except (TypeError, ValueError):
            hours = None
    per_page = 50
    per_page_raw = request.GET.get('per_page')
    if per_page_raw:
        try:
            per_page = min(200, max(10, int(per_page_raw)))
        except (TypeError, ValueError):
            pass
    page = 1
    page_raw = request.GET.get('page')
    if page_raw:
        try:
            page = max(1, int(page_raw))
        except (TypeError, ValueError):
            pass
    return {
        'kind': kind,
        'status': status,
        'hours': hours,
        'page': page,
        'per_page': per_page,
    }


def _feed_filters(request):
    return {
        'kind': request.GET.get('kind', 'all'),
        'status': request.GET.get('status', ''),
        'hours': request.GET.get('hours', ''),
        'page': request.GET.get('page', ''),
        'per_page': request.GET.get('per_page', ''),
    }


@support_console_required
def hub(request):
    query = (request.GET.get('q') or '').strip()
    results = search(query) if query else []
    return render(request, 'support/hub.html', {
        'page_title': 'Support',
        'query': query,
        'results': results,
    })


@support_console_required
def games_browse(request):
    project_id = (request.GET.get('project') or '').strip() or None
    return render(request, 'support/games.html', {
        'page_title': 'Игры',
        'game_groups': get_all_games_by_project(project_id=project_id),
        'project_id': project_id or '',
    })


@support_console_required
def sections_dashboard(request):
    return render(request, 'support/sections.html', {
        'page_title': 'Разделы',
        'sections': get_sections_dashboard(),
    })


@support_console_required
def stats_dashboard(request):
    hours_raw = request.GET.get('hours', '24')
    try:
        hours = max(1, min(168, int(hours_raw)))
    except (TypeError, ValueError):
        hours = 24
    return render(request, 'support/stats.html', {
        'page_title': 'Статистика',
        'stats': collect_support_stats(hours=hours),
        'hours': hours,
    })


@support_console_required
def queues_dashboard(request):
    return render(request, 'support/queues.html', queues_dashboard_context())


@support_console_required
def actor_team(request, team_name):
    team = Team.objects.filter(name=team_name).first()
    if team is None:
        raise Http404('Team not found')
    feed_kwargs = _feed_kwargs_from_request(request)
    ctx = build_team_context(team, feed_kwargs=feed_kwargs)
    ctx.update({
        'page_title': ctx['actor_title'],
        'feed_filters': _feed_filters(request),
        'actor_spec': ActorSpec(kind='team', team_name=team.name, play_mode='team'),
    })
    return render(request, 'support/actor.html', ctx)


@support_console_required
def actor_user(request, user_id):
    from django.contrib.auth.models import User

    user = User.objects.select_related('profile').filter(pk=user_id).first()
    if user is None:
        raise Http404('User not found')
    feed_kwargs = _feed_kwargs_from_request(request)
    ctx = build_user_context(user, feed_kwargs=feed_kwargs)
    ctx.update({
        'page_title': ctx['actor_title'],
        'feed_filters': _feed_filters(request),
        'actor_spec': ActorSpec(kind='user', user_id=user.pk, play_mode='personal'),
    })
    return render(request, 'support/actor.html', ctx)


@support_console_required
def actor_anon(request, anon_key):
    if not anon_key:
        raise Http404('Anon key required')
    feed_kwargs = _feed_kwargs_from_request(request)
    ctx = build_anon_context(anon_key, feed_kwargs=feed_kwargs)
    ctx.update({
        'page_title': ctx['actor_title'],
        'feed_filters': _feed_filters(request),
        'actor_spec': ActorSpec(kind='anon', anon_key=anon_key, play_mode='personal'),
    })
    return render(request, 'support/actor.html', ctx)


@support_console_required
def game_dashboard(request, game_id):
    game = Game.objects.filter(pk=game_id).first()
    if game is None:
        raise Http404('Game not found')
    feed_kwargs = _feed_kwargs_from_request(request)
    ctx = build_game_context(game, feed_kwargs=feed_kwargs)
    minutes_raw = request.GET.get('stuck_minutes', '30')
    try:
        stuck_minutes = int(minutes_raw)
    except (TypeError, ValueError):
        stuck_minutes = 30
    ctx.update({
        'page_title': game.outside_name or game.name or game.id,
        'feed_filters': _feed_filters(request),
        'stuck_teams': get_stuck_teams(game, minutes=stuck_minutes),
        'stuck_minutes': stuck_minutes,
    })
    return render(request, 'support/game.html', ctx)


@support_console_required
def preview_game(request, game_id):
    game = Game.objects.filter(pk=game_id).first()
    if game is None:
        raise Http404('Game not found')
    spec = parse_actor_spec(request)
    ctx = build_preview_game_context(game, spec)
    return render(request, 'support/preview_game.html', ctx)


@support_console_required
def preview_task_group(request, game_id, task_group_number):
    spec = parse_actor_spec(request)
    ctx = build_preview_task_group_context(game_id, task_group_number, spec)
    return render(request, 'support/preview_task_group.html', ctx)


@support_console_required
def pending_queue(request):
    return render(request, 'support/pending.html', {
        'page_title': 'Pending',
        'items': get_pending_queue(),
    })


@support_console_required
def bug_report_detail(request, report_id):
    from games.models import BugReport
    from games.ops.telegram.links import game_site_url, task_play_url
    from games.site.pages.play.bug_diagnostics import diagnostic_view

    report = (
        BugReport.objects
        .select_related('task', 'task__task_group', 'game', 'team', 'user', 'user__profile')
        .filter(pk=report_id)
        .first()
    )
    if report is None:
        raise Http404('Report not found')
    if report.team_id:
        actor_label = report.team.visible_name or report.team.name
        actor_url = reverse('support:actor_team', kwargs={'team_name': report.team_id})
    elif report.user_id:
        profile = getattr(report.user, 'profile', None)
        actor_label = (
            '{} {}'.format(profile.first_name, profile.last_name).strip() if profile else ''
        ) or report.user.username
        actor_url = reverse('support:actor_user', kwargs={'user_id': report.user_id})
    elif report.anon_key:
        actor_label = 'Аноним ··{}'.format(report.anon_key[-8:])
        actor_url = reverse('support:actor_anon', kwargs={'anon_key': report.anon_key})
    else:
        actor_label, actor_url = '—', ''
    return render(request, 'support/bug_report.html', {
        'page_title': 'Баг #{}'.format(report.pk),
        'report': report,
        'status_label': report.status_label_ru(),
        'thread': list(report.messages.select_related('author_user', 'author_user__profile')),
        'actor_label': actor_label,
        'actor_url': actor_url,
        'can_reply': bool(report.user_id),
        'game_url': game_site_url(report.game) if report.game_id else '',
        'task_url': task_play_url(report.game, report.task) if report.game_id and report.task_id else '',
        'is_pending': report.status == BugReport.STATUS_PENDING,
        'client': diagnostic_view(report.metadata),
    })


@support_console_required
def live_dashboard(request):
    hours_raw = request.GET.get('hours', '2')
    try:
        hours = max(1, min(24, int(hours_raw)))
    except (TypeError, ValueError):
        hours = 2
    poll_raw = request.GET.get('poll', '30')
    try:
        poll_seconds = max(0, min(300, int(poll_raw)))
    except (TypeError, ValueError):
        poll_seconds = 30
    game_id = (request.GET.get('game') or '').strip() or None
    games, feed = get_live_feed(hours=hours, game_id=game_id)
    return render(request, 'support/live.html', {
        'page_title': 'Live',
        'games': games,
        'feed': feed,
        'hours': hours,
        'poll_seconds': poll_seconds,
        'game_id': game_id or '',
    })


@support_console_required
def live_feed_json(request):
    hours_raw = request.GET.get('hours', '2')
    try:
        hours = max(1, min(24, int(hours_raw)))
    except (TypeError, ValueError):
        hours = 2
    game_id = (request.GET.get('game') or '').strip() or None
    games, feed = get_live_feed(hours=hours, game_id=game_id)
    rows = []
    for item in feed:
        rows.append({
            'time': item.time.isoformat() if item.time else None,
            'kind': item.kind,
            'actor_label': item.actor_label,
            'actor_url': item.actor_url,
            'game_id': item.game_id,
            'status': item.status,
            'detail': item.detail,
            'submission_text': item.submission_text,
            'correct_answer': item.correct_answer,
            'object_id': item.object_id,
            'chain_url': item.chain_url,
        })
    return JsonResponse({
        'games': [g.id for g in games],
        'rows': rows,
    })


@support_console_required
def chain_attempt(request, attempt_id):
    ctx = build_chain_context(attempt_id)
    if not ctx:
        raise Http404('Chain context not found')
    ctx['state_formatter'] = format_chain_state
    ctx['formatted_chain_states'] = {
        row.game_mode: format_chain_state(row.state)
        for row in ctx['chain_rows']
    }
    return render(request, 'support/chain.html', ctx)


@support_console_required
def censorly_pool(request):
    return render(request, 'support/censorly_pool.html', {'taxonomy': censorly_pool_taxonomy()})


@support_console_required
@require_GET
def censorly_pool_list(request):
    rows = pool_rows()
    parent = request.GET.get('category', '')
    child = request.GET.get('subcategory', '')
    difficulty = request.GET.get('difficulty', '')
    try:
        offset = max(0, int(request.GET.get('offset', 0)))
    except (TypeError, ValueError):
        offset = 0
    if parent or child:
        wanted = parent + ('/' + child if child else '')
        rows = {title: row for title, row in rows.items() if any(
            path == wanted or (not child and (path == parent or path.startswith(parent + '/'))) for path in row['topics']
        )}
    if difficulty:
        rows = {title: row for title, row in rows.items() if row['difficulty'] == difficulty}
    if not parent and not child:
        return JsonResponse({'ok': True, 'groups': {}, 'total': 0, 'next_offset': None, 'select_category': True})
    # Avoid rendering thousands of article rows at once. Category lists can be
    # large, so the support UI requests another page when needed.
    ordered = sorted(rows.values(), key=lambda row: row['title'].casefold())
    total = len(ordered)
    page = ordered[offset:offset + 120]
    grouped = {level: [] for level in ('легко', 'средне', 'сложно', 'очень сложно')}
    for row in page:
        grouped.setdefault(row['difficulty'] or 'без сложности', []).append(row)
    next_offset = offset + len(page) if offset + len(page) < total else None
    return JsonResponse({'ok': True, 'groups': grouped, 'total': total, 'next_offset': next_offset})


@support_console_required
@require_POST
def censorly_pool_save(request):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    title = str(body.get('title') or '').strip()
    replacement = str(body.get('replacement_title') or title).strip()
    rows = pool_rows()
    old = rows.get(title)
    if title and old is None:
        return JsonResponse({'ok': False, 'error': 'Статья не найдена'}, status=404)
    if old is None and not replacement:
        return JsonResponse({'ok': False, 'error': 'Укажите статью'}, status=400)
    topics = body.get('topics', old['topics'] if old else [])
    types = body.get('types', old['types'] if old else [])
    difficulty = body.get('difficulty', old['difficulty'] if old else 'средне')
    enabled = body.get('enabled', old['enabled'] if old else True)
    if not isinstance(enabled, bool):
        return JsonResponse({'ok': False, 'error': 'Некорректный статус статьи'}, status=400)
    if old is None or replacement != title:
        try:
            article = fetch_article(replacement)
        except WikiFetchError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
        payload = build_puzzle_payload(wiki_title=article.title, body_text=article.extract)
        if not title_content_lemmas(payload):
            return JsonResponse({'ok': False, 'error': 'В названии статьи нет угадываемых слов'}, status=400)
        replacement = article.title
    if replacement != title and replacement in rows:
        return JsonResponse(
            {'ok': False, 'error': 'Статья с таким названием уже есть в пуле'},
            status=409,
        )
    try:
        with transaction.atomic():
            save_pool_entry(replacement, topics, types, difficulty, enabled)
            if title and title != replacement:
                CensorlyPoolEntry.objects.update_or_create(title=title, defaults={
                    'topics': old['topics'], 'object_types': old['types'], 'difficulty': old['difficulty'], 'enabled': False,
                })
    except (TypeError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except IntegrityError:
        return JsonResponse({'ok': False, 'error': 'Статья с таким названием уже есть в пуле'}, status=409)
    return JsonResponse({'ok': True})


@support_console_required
@require_POST
def censorly_pool_difficulty_save(request):
    body = _json_object_body(request)
    updates = body.get('updates') if body is not None else None
    if not isinstance(updates, list) or not updates or len(updates) > 120:
        return JsonResponse({'ok': False, 'error': 'Некорректный список изменений'}, status=400)

    rows = pool_rows()
    normalized = {}
    for item in updates:
        if not isinstance(item, dict):
            return JsonResponse({'ok': False, 'error': 'Некорректное изменение сложности'}, status=400)
        title = item.get('title')
        difficulty = item.get('difficulty')
        if not isinstance(title, str) or title not in rows:
            return JsonResponse({'ok': False, 'error': 'Статья не найдена в пуле'}, status=404)
        if difficulty not in CENSORLY_POOL_DIFFICULTIES:
            return JsonResponse({'ok': False, 'error': 'Некорректная сложность'}, status=400)
        normalized[title] = difficulty

    try:
        with transaction.atomic():
            for title, difficulty in normalized.items():
                row = rows[title]
                entry, _ = CensorlyPoolEntry.objects.get_or_create(
                    title=title,
                    defaults={
                        'topics': row['topics'],
                        'object_types': row['types'],
                        'difficulty': row['difficulty'],
                        'enabled': row['enabled'],
                    },
                )
                entry.difficulty = difficulty
                entry.save(update_fields=('difficulty', 'updated_at'))
    except IntegrityError:
        return JsonResponse({'ok': False, 'error': 'Не удалось сохранить сложность'}, status=409)
    return JsonResponse({'ok': True, 'saved': len(normalized)})


@support_console_required
@require_POST
def censorly_pool_taxonomy_save(request):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    kind = body.get('kind')
    action = body.get('action')
    name = str(body.get('name') or '').strip()
    try:
        if kind == 'category':
            if action == 'create' and body.get('id'):
                raise ValueError('Для создания категории не передавайте id')
            node = CensorlyCategory.objects.filter(pk=body.get('id')).first() if body.get('id') else None
            if action not in ('create', 'save', 'delete'):
                raise ValueError('Неизвестное действие')
            if action == 'delete':
                if node is None:
                    raise ValueError('Категория не найдена')
                if node.children.exists() or node.pool_entries.exists():
                    raise ValueError('Сначала перенесите подкатегории и снимите тег со статей')
                node.delete()
            else:
                if not name or len(name) > 120 or '/' in name:
                    raise ValueError('Название должно быть длиной до 120 символов и без символа /')
                sort_order = int(body.get('sort_order') or 0)
                if sort_order < 0:
                    raise ValueError('Порядок не может быть отрицательным')
                is_active = body.get('is_active', node.is_active if node else True)
                if not isinstance(is_active, bool):
                    raise ValueError('Некорректный статус категории')
                parent_id = body.get('parent_id') or None
                parent = CensorlyCategory.objects.filter(pk=parent_id).first() if parent_id else None
                if parent_id and parent is None:
                    raise ValueError('Родительская категория не найдена')
                if parent and not parent.is_active and (node is None or node.parent_id != parent.pk):
                    raise ValueError('Нельзя переместить категорию к выключенному родителю')
                if is_active and parent and not parent.is_active:
                    raise ValueError('Сначала включите родительскую категорию')
                if node and parent and (parent.pk == node.pk or node.pk in parent.get_ancestors_ids()):
                    raise ValueError('Нельзя переместить категорию внутрь самой себя')
                duplicate = CensorlyCategory.objects.filter(parent=parent, name__iexact=name)
                if node:
                    duplicate = duplicate.exclude(pk=node.pk)
                if duplicate.exists():
                    raise ValueError('Такое название уже есть на этом уровне')
                if node is None and action != 'create':
                    raise ValueError('Категория не найдена')
                node = node or CensorlyCategory()
                node.name, node.parent = name, parent
                node.sort_order = sort_order
                node.is_active = is_active
                node.save()
        elif kind == 'type':
            if action == 'create' and body.get('id'):
                raise ValueError('Для создания типа не передавайте id')
            item = CensorlyObjectType.objects.filter(pk=body.get('id')).first() if body.get('id') else None
            if action == 'delete':
                if item is None:
                    raise ValueError('Тип не найден')
                if item.pool_entries.exists():
                    raise ValueError('Сначала снимите этот тип со статей')
                item.delete()
            elif action in ('create', 'save'):
                if not name or len(name) > 120:
                    raise ValueError('Название должно быть длиной до 120 символов')
                sort_order = int(body.get('sort_order') or 0)
                if sort_order < 0:
                    raise ValueError('Порядок не может быть отрицательным')
                is_active = body.get('is_active', item.is_active if item else True)
                if not isinstance(is_active, bool):
                    raise ValueError('Некорректный статус типа')
                if item is None and action != 'create':
                    raise ValueError('Тип не найден')
                if CensorlyObjectType.objects.filter(name__iexact=name).exclude(pk=item.pk if item else None).exists():
                    raise ValueError('Такой тип уже существует')
                item = item or CensorlyObjectType()
                item.name, item.sort_order = name, sort_order
                item.is_active = is_active
                item.save()
            else:
                raise ValueError('Неизвестное действие')
        else:
            raise ValueError('Неизвестный вид тега')
    except (ValueError, TypeError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except IntegrityError:
        return JsonResponse({'ok': False, 'error': 'Такое название уже существует'}, status=409)
    return JsonResponse({'ok': True, 'taxonomy': censorly_pool_taxonomy()})


@support_console_required
@require_GET
def censorly_random_list(request):
    return JsonResponse({'ok': True, 'rows': [row.to_dict() for row in censorly_list_random_rows()]})


@support_console_required
@require_GET
def censorly_offers_list(request):
    return JsonResponse({'ok': True, 'offers': list_censorly_offers()})


@support_console_required
@require_POST
def censorly_offer_accept(request, offer_id):
    try:
        offer = accept_censorly_offer(offer_id)
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'number': offer.accepted_link.number,
        'offers': list_censorly_offers(),
        'rows': [row.to_dict() for row in list_schedule_rows()],
    })


@support_console_required
@require_POST
def censorly_offer_reject(request, offer_id):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'JSON должен быть объектом'}, status=400)
    try:
        reject_censorly_offer(offer_id, note=str(body.get('note') or ''))
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'offers': list_censorly_offers()})


@support_console_required
@require_POST
def censorly_generate_random(request):
    try:
        row = censorly_create_random()
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        logging.getLogger('games.support.views').exception('censorly generate random failed')
        return JsonResponse({'ok': False, 'error': str(exc)}, status=500)
    return JsonResponse({'ok': True, 'row': row.to_dict()})


@support_console_required
@require_POST
def censorly_generate_from_title(request):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    title = str(body.get('title') or body.get('url') or '').strip()
    if not title:
        return JsonResponse({'ok': False, 'error': 'Укажите заголовок или URL'}, status=400)
    try:
        row = censorly_create_from_title(title)
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        logging.getLogger('games.support.views').exception('censorly generate from title failed')
        return JsonResponse({'ok': False, 'error': str(exc)}, status=500)
    return JsonResponse({'ok': True, 'row': row.to_dict()})


@support_console_required
@require_POST
def censorly_reset_progress(request):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    share_hash = str(body.get('share_hash') or '').strip()
    number = str(body.get('number') or '').strip()
    try:
        deleted = censorly_reset_my_progress(
            user=request.user,
            share_hash=share_hash,
            number=number,
        )
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'deleted': deleted})


@support_console_required
@require_POST
def censorly_refetch_text(request):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    share_hash = str(body.get('share_hash') or '').strip()
    number = str(body.get('number') or '').strip()
    if not share_hash and not number:
        return JsonResponse({'ok': False, 'error': 'Нужна партия'}, status=400)
    try:
        detail = censorly_refetch_article_text(share_hash=share_hash, number=number)
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        logging.getLogger('games.support.views').exception('censorly refetch text failed')
        return JsonResponse({'ok': False, 'error': str(exc)}, status=500)
    return JsonResponse({'ok': True, **detail})


@support_console_required
@require_POST
def censorly_audit(request):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    share_hash = str(body.get('share_hash') or '').strip()
    number = str(body.get('number') or '').strip()
    if not share_hash and not number:
        return JsonResponse({'ok': False, 'error': 'Нужна партия'}, status=400)
    try:
        detail = censorly_queue_article_audit(share_hash=share_hash, number=number)
    except CensorlySupportError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, **detail})


def _social_error_response(exc: SocialSupportError, status=400):
    return JsonResponse({'ok': False, 'error': str(exc)}, status=status)


@support_console_required
def social_dashboard(request):
    posts = social_list_posts()
    return render(request, 'support/social.html', {
        'page_title': 'Посты',
        'posts_json': posts,
    })


@support_console_required
@require_POST
def social_create(request):
    caption = (request.POST.get('caption') or '').strip()
    image = request.FILES.get('image')
    mode = (request.POST.get('mode') or 'draft').strip().lower()
    schedule_at = request.POST.get('schedule_at') or None
    networks = request.POST.getlist('networks')
    if not networks:
        raw = request.POST.get('networks') or ''
        networks = [n.strip() for n in raw.split(',') if n.strip()]
    try:
        post = social_create_post_with_plan(
            caption=caption,
            image_file=image,
            networks=networks,
            mode=mode,
            schedule_at=schedule_at,
        )
    except SocialSupportError as exc:
        return _social_error_response(exc)
    return JsonResponse({'ok': True, 'post': social_serialize_post(post)})


@support_console_required
@require_POST
def social_update(request, post_id):
    try:
        post = social_get_post(post_id)
    except SocialSupportError as exc:
        return _social_error_response(exc, status=404)
    caption = request.POST.get('caption')
    image = request.FILES.get('image')
    # JSON body fallback for caption-only edits
    if caption is None and not request.FILES:
        body = _json_object_body(request)
        if body is None:
            return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
        caption = body.get('caption')
    try:
        post = social_update_post(
            post,
            caption=caption if caption is not None else None,
            image_file=image,
        )
    except SocialSupportError as exc:
        return _social_error_response(exc)
    return JsonResponse({'ok': True, 'post': social_serialize_post(post)})


@support_console_required
@require_POST
def social_publish(request, post_id):
    body = _json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    try:
        force = json_boolean_field(body, 'force')
        immediate = json_boolean_field(body, 'immediate', default=True)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    try:
        post = social_get_post(post_id)
        post = social_publish_network(
            post,
            str(body.get('network') or ''),
            force=force,
            immediate=immediate,
            schedule_at=body.get('schedule_at') or body.get('queued_for'),
            action=str(body.get('action') or 'publish'),
        )
    except SocialSupportError as exc:
        return _social_error_response(exc, status=404 if 'not found' in str(exc).lower() else 400)
    return JsonResponse({'ok': True, 'post': social_serialize_post(post)})


@support_console_required
@require_POST
def social_sync_telegram(request, post_id):
    try:
        post = social_get_post(post_id)
        post = social_sync_from_telegram(post)
    except SocialSupportError as exc:
        return _social_error_response(exc, status=404 if 'not found' in str(exc).lower() else 400)
    return JsonResponse({'ok': True, 'post': social_serialize_post(post)})


@support_console_required
@require_POST
def social_regenerate_image(request, post_id):
    # The render itself runs on the integrations worker; see
    # request_post_image_regeneration for why it cannot run in Daphne.
    try:
        post = social_get_post(post_id)
        state = social_request_post_image_regeneration(post)
    except SocialSupportError as exc:
        return _social_error_response(exc, status=404 if 'not found' in str(exc).lower() else 400)
    return JsonResponse({'ok': True, 'job': state})


@support_console_required
@require_GET
def social_regenerate_image_status(request, post_id):
    try:
        post = social_get_post(post_id)
    except SocialSupportError as exc:
        return _social_error_response(exc, status=404)
    state = social_regenerate_image_state(post.pk)
    job_id = request.GET.get('job') or ''
    if state is None or (job_id and state.get('job_id') != job_id):
        return JsonResponse({'ok': False, 'error': 'Задача рендера потерялась (истекла или заменена)'}, status=404)
    data = {'ok': True, 'job': state}
    if state.get('status') == 'done':
        data['post'] = social_serialize_post(post)
    return JsonResponse(data)


@support_console_required
@require_POST
def social_delete(request, post_id):
    try:
        post = social_get_post(post_id)
        social_delete_post(post)
    except SocialSupportError as exc:
        return _social_error_response(exc, status=404)
    return JsonResponse({'ok': True, 'id': post_id})
