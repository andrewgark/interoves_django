"""Helpers for results table display contexts and actor filters."""

from django.db.models import Q
from django.utils import timezone

from games.models import ClubEntitlement, ClubSubscription, PersonalResultsParticipant


def results_column_count(task_groups, mode='general'):
    fixed_columns = 4 if mode == 'tournament' else 3
    return fixed_columns + sum(
        group.get_n_tasks_for_results() for group in (task_groups or [])
    )


def result_cell_class(points, maximum, *, has_attempts=True, unknown_class=''):
    """Classify one result cell consistently across live and cached tables."""
    if not has_attempts:
        return ''
    if maximum is None:
        return unknown_class
    try:
        points = float(points or 0)
        maximum = float(maximum or 0)
    except (TypeError, ValueError):
        points = 0.0
        maximum = 0.0
    if maximum > 0 and points >= maximum - 1e-9:
        return 'cell-full'
    if points <= 0:
        return 'cell-zero'
    return 'cell-partial'


def empty_results_rows_context():
    return {
        'teams_sorted': [],
        'team_to_list_attempts_info': {},
        'team_to_cells': {},
        'team_to_score': {},
        'team_to_place': {},
        'team_to_max_best_time': {},
    }


ACTOR_FILTER_KINDS = ('user', 'team', 'anon')
# kind, label, icon, accusative for the «Скрыть …»/«Показать …» tooltip.
ACTOR_FILTER_DEFS = (
    ('user', 'Игроки', 'ph-user', 'игроков'),
    ('team', 'Команды', 'ph-users', 'команды'),
    ('anon', 'Анонимы', 'ph-detective', 'анонимов'),
)


def results_actor_filter_types(request):
    """Actor kinds of the «Показывать» filter; an empty or unknown list means all."""
    raw = request.GET.get('actors')
    if raw is None:
        return set(ACTOR_FILTER_KINDS)
    selected = {
        value.strip() for value in str(raw).split(',') if value.strip()
    } & set(ACTOR_FILTER_KINDS)
    return selected or set(ACTOR_FILTER_KINDS)


def actor_filter_items(selected, url_for_actors):
    """Checkbox chips of «Показывать»; ``url_for_actors`` gets the next ``actors`` value.

    The last checked kind is locked: an empty table is never one click away.
    """
    selected = set(selected) & set(ACTOR_FILTER_KINDS)
    items = []
    for kind, label, icon, accusative in ACTOR_FILTER_DEFS:
        active = kind in selected
        locked = active and len(selected) == 1
        next_types = selected - {kind} if active else selected | {kind}
        if locked:
            title = 'Хотя бы один тип должен остаться'
        else:
            title = ('Скрыть ' if active else 'Показать ') + accusative
        items.append({
            'kind': kind,
            'label': label,
            'icon': icon,
            'active': active,
            'locked': locked,
            'title': title,
            'url': None if locked else url_for_actors(
                ','.join(value for value in ACTOR_FILTER_KINDS if value in next_types)
            ),
        })
    return items


def results_actor_filter_urls(request):
    """Build links that toggle actor types while preserving other filters."""

    def url_for_actors(actors):
        params = request.GET.copy()
        params.pop('page', None)
        params.pop('partial', None)
        params.pop('loaded', None)
        params['actors'] = actors
        query = params.urlencode()
        return request.path + ('?' + query if query else '')

    return actor_filter_items(results_actor_filter_types(request), url_for_actors)


def results_actor_kind(actor):
    if getattr(actor, 'is_team_results_row', False):
        return 'team'
    if getattr(actor, 'anon_key', None):
        return 'anon'
    return 'user'


def results_actor_identity(actor):
    """Return the stable identity used across results rendering layers."""
    if actor is None:
        return None
    if getattr(actor, 'is_team_results_row', False):
        return ('team', str(getattr(actor, 'pk', '')))
    user_id = getattr(actor, 'user_id', None)
    if user_id is not None:
        return ('user', str(user_id))
    anon_key = getattr(actor, 'anon_key', None)
    if anon_key:
        return ('anon', str(anon_key))
    return None


def results_actors_match(left, right):
    left_identity = results_actor_identity(left)
    return left_identity is not None and left_identity == results_actor_identity(right)


def results_me_participants(request, play_mode, *, anon_key_from_request):
    me_personal = None
    me_anon_participant = None
    if play_mode == 'personal':
        if request.user.is_authenticated:
            me_personal = PersonalResultsParticipant(user=request.user)
        else:
            anon_key = anon_key_from_request(request)
            if anon_key:
                me_anon_participant = PersonalResultsParticipant(anon_key=anon_key)
    return me_personal, me_anon_participant


def club_subscriber_user_ids(actors):
    user_ids = {
        actor.user_id for actor in actors
        if getattr(actor, 'user_id', None) is not None
        and not getattr(actor, 'is_team_results_row', False)
    }
    if not user_ids:
        return set()
    paid_ids = set(ClubSubscription.objects.filter(
        user_id__in=user_ids,
        paid_until__gt=timezone.now(),
    ).values_list('user_id', flat=True))
    paid_ids.update(ClubEntitlement.objects.filter(
        user_id__in=user_ids,
        revoked_at__isnull=True,
        starts_at__lte=timezone.now(),
        kind__in=(ClubEntitlement.KIND_GIFT, ClubEntitlement.KIND_MANUAL),
    ).filter(Q(ends_at__isnull=True) | Q(ends_at__gt=timezone.now())).values_list('user_id', flat=True))
    return paid_ids


def attach_results_club_badges(data):
    actors = data.get('teams_sorted') or []
    subscriber_ids = club_subscriber_user_ids(actors)
    data['team_to_club_subscriber'] = {
        actor: getattr(actor, 'user_id', None) in subscriber_ids
        for actor in actors
    }
    return data


def attach_results_profile_links(data, viewer=None):
    """Map the rows of the current page to player pages this viewer may open."""
    from games.community.visibility import player_urls_for_users

    actors = data.get('teams_sorted') or []
    personal = [
        actor for actor in actors
        if getattr(actor, 'user_id', None) is not None
        and not getattr(actor, 'is_team_results_row', False)
    ]
    urls = player_urls_for_users((actor.user_id for actor in personal), viewer)
    data['team_to_player_url'] = {
        actor: urls[actor.user_id] for actor in personal if actor.user_id in urls
    }
    friend_ids = viewer_friend_ids(viewer) if personal else set()
    data['team_to_is_friend'] = {actor: True for actor in personal if actor.user_id in friend_ids}
    return data


def viewer_friend_ids(viewer):
    """Friends of the viewer for the handshake mark in results tables."""
    if not getattr(viewer, 'is_authenticated', False):
        return set()
    from games.community.friends import friend_user_ids

    return friend_user_ids(viewer.pk)
