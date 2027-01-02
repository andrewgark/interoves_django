from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from games.console.feed.preview import ActorSpec, preview_task_group_url
from games.console.http.schedule import (
    SlotTitles,
    build_schedule_page_context,
    defer_future_slot,
    delete_future_slot,
    effective_schedule_number,
    last_published_number as schedule_last_published,
    reorder_schedule,
    restore_deferred_slot,
    save_publish_start_date,
    withdraw_offer_slot,
)
from games.daily.catalog.word_salad import (
    WORD_SALAD_DEFAULT_PUBLISH_START,
    WORD_SALAD_PUBLISH_START_TAG,
    is_word_salad_number_published,
    word_salad_publish_at,
    word_salad_publish_start,
)
from games.daily.page.section import MOSCOW, WORD_SALAD_GAME_ID
from games.models import CheckerType, Game, GameTaskGroup, Project, Task, TaskGroup
from games.puzzles.salad.rules import (
    apply_words_unordered_tag,
    format_grid_text,
    format_words_text,
    parse_task_payload,
    parse_task_puzzle,
    serialize_task_data,
    task_data_signature,
    validate_puzzle,
    words_keep_order,
)
from games.puzzles.salad.word_likes import word_vote_totals

WORD_SALAD_SECTION_TITLE = 'Салатик'
TITLES = SlotTitles(name=WORD_SALAD_SECTION_TITLE + ' #{n}', label='salad:{n}')
WORD_SALAD_SECTION_ICON = '🥗'
_OLD_SECTION_TITLES = frozenset({'Словесный Салат', 'Словесный салат', 'Салат'})

_DEFAULT_GRID = ['A', 'B', 'C', 'D', 'H', 'G', 'F', 'E', 'I', 'J', 'K', 'L', 'P', 'O', 'N', 'M']
_DEFAULT_WORDS = ['ABCDEFGHIJKLMNOP']
_PREVIEW_SPEC = ActorSpec(kind='anon', anon_key='support-preview', play_mode='personal')
AUTHOR_TAG = 'author'


def _apply_author_tag(task: Task, author: str) -> None:
    tags = dict(task.tags or {})
    value = (author or '').strip()
    if value:
        tags[AUTHOR_TAG] = value
    else:
        tags.pop(AUTHOR_TAG, None)
    task.tags = tags


def _salad_title(number: int) -> str:
    return TITLES.auto_name(number)


class WordSaladSupportError(Exception):
    pass


@dataclass(frozen=True)
class WordSaladRow:
    link_id: int
    task_group_id: int
    task_id: Optional[int]
    number: int
    name: str
    theme: str
    publish_date: Optional[str]
    is_published: bool
    is_today: bool
    grid_preview: str
    words_preview: str
    words_count: int
    author: str
    preview_url: str
    site_url: str = ''
    is_deferred: bool = False
    intro_is_important: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ensure_project():
    project, _ = Project.objects.get_or_create(pk='sections')
    return project


def _ensure_checker_type() -> CheckerType:
    checker, _ = CheckerType.objects.get_or_create(pk='word_salad')
    return checker


def _is_legacy_game_title(value: str | None) -> bool:
    text = (value or '').strip()
    return not text or text in _OLD_SECTION_TITLES


def ensure_word_salad_game() -> Game:
    project = _ensure_project()
    defaults = {
        'name': WORD_SALAD_SECTION_TITLE,
        'outside_name': WORD_SALAD_SECTION_TITLE,
        'no_html_name': WORD_SALAD_SECTION_TITLE,
        'author': 'Interoves',
        'author_extra': '',
        'project': project,
        'start_time': timezone.now(),
        'end_time': timezone.now() + timedelta(days=3650),
        'visible_start_time': None,
        'visible_end_time': None,
        'is_ready': True,
        'is_testing': False,
        'is_registrable': False,
        'requires_ticket': False,
        'is_playable': True,
        'is_tournament': False,
        'game_url': '',
        'answers_url': '',
        'standings_url': '',
        'theme': 'Сетка 4×4: найдите все слова по соседним буквам.',
        'tags': {WORD_SALAD_PUBLISH_START_TAG: WORD_SALAD_DEFAULT_PUBLISH_START},
    }
    game, created = Game.objects.get_or_create(pk=WORD_SALAD_GAME_ID, defaults=defaults)
    if created:
        return game
    project_changed = getattr(game, 'project_id', None) != 'sections'
    if project_changed:
        game.project = project
    changed = []
    if _is_legacy_game_title(game.name):
        game.name = WORD_SALAD_SECTION_TITLE
        changed.append('name')
    if _is_legacy_game_title(game.outside_name):
        game.outside_name = WORD_SALAD_SECTION_TITLE
        changed.append('outside_name')
    if _is_legacy_game_title(game.no_html_name):
        game.no_html_name = WORD_SALAD_SECTION_TITLE
        changed.append('no_html_name')
    if not game.author or game.author == 'support':
        game.author = 'Interoves'
        changed.append('author')
    if not game.is_ready:
        game.is_ready = True
        changed.append('is_ready')
    if not game.is_playable:
        game.is_playable = True
        changed.append('is_playable')
    tags = dict(game.tags or {})
    if not tags.get(WORD_SALAD_PUBLISH_START_TAG):
        tags[WORD_SALAD_PUBLISH_START_TAG] = WORD_SALAD_DEFAULT_PUBLISH_START
        game.tags = tags
        changed.append('tags')
    if changed or project_changed:
        game.save()
    return game


def get_word_salad_game() -> Game:
    try:
        return Game.objects.get(pk=WORD_SALAD_GAME_ID)
    except Game.DoesNotExist as exc:
        raise WordSaladSupportError('Игра word_salad не найдена') from exc


def _task_for_link(link: GameTaskGroup) -> Optional[Task]:
    return Task.objects.filter(task_group_id=link.task_group_id, number='1').first()


def _sorted_links():
    game = Game.objects.filter(pk=WORD_SALAD_GAME_ID).first()
    if game is None:
        return GameTaskGroup.objects.none()
    return GameTaskGroup.order_queryset_by_number(
        GameTaskGroup.objects.filter(game=game).select_related('task_group'),
        reverse=False, include_deferred=True,
    )


def _temporary_number(links: list[GameTaskGroup]) -> int:
    numbers = []
    for link in links:
        try:
            numbers.append(int(link.number))
        except (TypeError, ValueError):
            continue
    return max(numbers, default=0) + 10_000


_sync_link_titles = TITLES.sync_link


_renumber_links = TITLES.renumber


def _validated_checker_data(grid_value, words_value, rare_words_value=None, near_words_value=None) -> str:
    try:
        validate_puzzle(grid_value, words_value, rare_words_value, near_words_value)
        return serialize_task_data(grid_value, words_value, rare_words_value, near_words_value)
    except ValueError as exc:
        raise WordSaladSupportError(str(exc)) from exc


def _preview_text(values, *, max_items=3):
    values = [v for v in values if v]
    if not values:
        return '—'
    preview = ' → '.join(values[:max_items])
    if len(values) > max_items:
        preview += ' → …'
    return preview


def _tasks_for_links(links: list[GameTaskGroup]) -> dict[int, Task]:
    task_group_ids = {link.task_group_id for link in links}
    if not task_group_ids:
        return {}
    return {
        task.task_group_id: task
        for task in Task.objects.filter(task_group_id__in=task_group_ids, number='1')
    }


def _grid_preview(grid):
    if not grid:
        return '—'
    return ' '.join(grid[:4]) + ' / ' + ' '.join(grid[4:8])


def _site_urls_by_task_group(task_group_ids) -> dict[int, str]:
    from games.sections.placement_share import site_urls_by_task_group
    return site_urls_by_task_group(WORD_SALAD_GAME_ID, task_group_ids)


def list_word_salad_rows(*, now: datetime | None = None) -> list[WordSaladRow]:
    now = now or timezone.now()
    today = now.astimezone(MOSCOW).date()
    game = Game.objects.filter(pk=WORD_SALAD_GAME_ID).first()
    links = list(_sorted_links())
    tasks_by_group = _tasks_for_links(links)
    site_urls = _site_urls_by_task_group(link.task_group_id for link in links)
    rows = []
    for link in links:
        number = effective_schedule_number(link)
        if number is None:
            continue
        task = tasks_by_group.get(link.task_group_id)
        grid = []
        words = []
        author = ''
        if task is not None:
            author = str((task.tags or {}).get(AUTHOR_TAG) or '')
            try:
                grid, words, _rare_words = parse_task_payload(task.checker_data, '')
            except Exception:
                grid, words = [], []
        published_at = word_salad_publish_at(game, number) if game is not None else None
        rows.append(WordSaladRow(
            link_id=link.pk,
            task_group_id=link.task_group_id,
            task_id=task.pk if task else None,
            number=number,
            name=link.name or _salad_title(number),
            theme=(task.theme or '').strip() if task is not None else '',
            publish_date=published_at.date().isoformat() if published_at else None,
            is_published=(
                (not link.is_deferred and is_word_salad_number_published(game, number, now))
                if game is not None else False
            ),
            is_today=bool(not link.is_deferred and published_at and published_at.date() == today),
            grid_preview=_grid_preview(grid),
            words_preview=_preview_text(words),
            words_count=len(words),
            author=author,
            is_deferred=link.is_deferred,
            intro_is_important=bool(task is not None and task.text and task.text_is_important),
            preview_url=preview_task_group_url(
                WORD_SALAD_GAME_ID,
                number,
                _PREVIEW_SPEC,
            ),
            site_url=site_urls.get(link.task_group_id, ''),
        ))
    return rows


def get_publish_start_iso() -> Optional[str]:
    game = Game.objects.filter(pk=WORD_SALAD_GAME_ID).first()
    if game is None:
        return None
    start = word_salad_publish_start(game)
    return start.date().isoformat() if start else None


@transaction.atomic
def set_publish_start(date_iso: str) -> str:
    return save_publish_start_date(
        ensure_word_salad_game(), WORD_SALAD_PUBLISH_START_TAG, date_iso,
        error_cls=WordSaladSupportError,
    )


def last_published_number(*, now: datetime | None = None) -> int:
    """Максимальный публичный № среди уже вышедших; 0, если таких нет."""
    return schedule_last_published(list_word_salad_rows(now=now))


def _publish_date_iso(link: GameTaskGroup) -> Optional[str]:
    number = effective_schedule_number(link)
    if link.is_deferred or not number:
        return None
    published_at = word_salad_publish_at(link.game, number)
    return published_at.date().isoformat() if published_at else None


def get_word_salad_detail(link_id: int) -> dict[str, Any]:
    link = (
        GameTaskGroup.objects.filter(game=get_word_salad_game(), pk=link_id)
        .select_related('task_group', 'game')
        .first()
    )
    if link is None:
        raise WordSaladSupportError('Салатик не найден')
    task = _task_for_link(link)
    if task is None:
        raise WordSaladSupportError('Задание не найдено')
    try:
        grid, words, rare_words, near_words = parse_task_puzzle(task.checker_data, '')
    except Exception as exc:
        raise WordSaladSupportError(str(exc)) from exc
    return {
        'link_id': link.pk,
        'task_group_id': link.task_group_id,
        'task_id': task.pk,
        'number': effective_schedule_number(link) or 0,
        'name': link.name,
        'publish_date': _publish_date_iso(link),
        'theme': task.theme or '',
        'intro': task.text or '',
        'intro_is_important': bool(task.text_is_important),
        'grid_text': format_grid_text(grid),
        'words_text': format_words_text(words),
        'rare_words_text': format_words_text(rare_words),
        'near_words_text': format_words_text(near_words),
        'words_count': len(words),
        'word_votes': word_vote_totals(task, words),
        'words_unordered': words_keep_order(task),
        'author': str((task.tags or {}).get(AUTHOR_TAG) or ''),
        'preview_url': preview_task_group_url(
            WORD_SALAD_GAME_ID,
            effective_schedule_number(link) or 0,
            _PREVIEW_SPEC,
        ),
        'site_url': _site_urls_by_task_group([link.task_group_id]).get(link.task_group_id, ''),
    }


@transaction.atomic
def create_word_salad(
    *,
    at_number: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    game = ensure_word_salad_game()
    checker = _ensure_checker_type()
    links = list(_sorted_links())
    if at_number is None:
        at_number = len(links) + 1
    try:
        at_number = int(at_number)
    except (TypeError, ValueError) as exc:
        raise WordSaladSupportError('Некорректная позиция вставки') from exc
    if not 1 <= at_number <= len(links) + 1:
        raise WordSaladSupportError('Позиция вставки должна быть от 1 до {}'.format(len(links) + 1))
    locked_until = last_published_number(now=now)
    if at_number <= locked_until:
        raise WordSaladSupportError(
            'Нельзя вставлять среди уже вышедших Салатиков '
            '(доступно с №{})'.format(locked_until + 1)
        )
    number = _temporary_number(links)
    task_group = TaskGroup.objects.create(
        label=f'salad:{at_number}',
        checker=checker,
        points=1,
        max_attempts=None,
        is_18_plus=False,
    )
    Task.objects.create(
        task_group=task_group,
        number='1',
        task_type='word_salad',
        checker=checker,
        checker_data=_validated_checker_data(_DEFAULT_GRID, _DEFAULT_WORDS),
        answer='',
        text='',
        points=1,
        max_attempts=None,
        is_removed=False,
    )
    link = GameTaskGroup.objects.create(
        game=game,
        task_group=task_group,
        number=str(number),
        name=_salad_title(at_number),
    )
    links.insert(at_number - 1, link)
    _renumber_links(links)
    return get_word_salad_detail(link.pk)


@transaction.atomic
def attach_existing_task_group(
    task_group: TaskGroup,
    *,
    at_number: int,
    now: datetime | None = None,
) -> GameTaskGroup:
    """Вставить уже существующий TaskGroup в расписание Салатиков."""
    game = get_word_salad_game()
    if GameTaskGroup.objects.filter(game=game, task_group=task_group).exists():
        raise WordSaladSupportError('Этот набор заданий уже в расписании Салатиков')
    links = list(_sorted_links())
    try:
        at_number = int(at_number)
    except (TypeError, ValueError) as exc:
        raise WordSaladSupportError('Некорректная позиция вставки') from exc
    if at_number < 1:
        at_number = 1
    if at_number > len(links) + 1:
        at_number = len(links) + 1
    locked_until = last_published_number(now=now)
    if at_number <= locked_until:
        raise WordSaladSupportError(
            'Нельзя вставлять среди уже вышедших Салатиков '
            '(доступно с №{})'.format(locked_until + 1)
        )
    if (task_group.label or '').startswith('salad:') or not (task_group.label or '').strip():
        task_group.label = f'salad:{at_number}'
        task_group.save(update_fields=['label'])
    elif (task_group.label or '').startswith('salad_offer:'):
        task_group.label = f'salad:{at_number}'
        task_group.save(update_fields=['label'])
    number = _temporary_number(links)
    link = GameTaskGroup.objects.create(
        game=game,
        task_group=task_group,
        number=str(number),
        name=_salad_title(at_number),
    )
    links.insert(at_number - 1, link)
    _renumber_links(links)
    return link


@transaction.atomic
def update_word_salad(
    link_id: int,
    *,
    theme: str,
    grid_text: str,
    words_text: str,
    rare_words_text: str = '',
    near_words_text: str | None = '',
    author: str | None = None,
    intro: str | None = None,
    intro_is_important: bool = False,
    words_unordered: bool | None = None,
) -> dict[str, Any]:
    """Save a salad. ``near_words_text=None`` keeps the stored near-answers.

    ``words_unordered=None`` keeps the stored «Слова не по алфавиту» flag.
    """
    link = (
        GameTaskGroup.objects.filter(game=get_word_salad_game(), pk=link_id)
        .select_related('task_group', 'game')
        .first()
    )
    if link is None:
        raise WordSaladSupportError('Салатик не найден')
    task = _task_for_link(link)
    if task is None:
        raise WordSaladSupportError('Задание не найдено')
    if near_words_text is None:
        try:
            near_words_text = format_words_text(parse_task_puzzle(task.checker_data, '')[3])
        except (TypeError, ValueError):
            near_words_text = ''
    checker_data = _validated_checker_data(grid_text, words_text, rare_words_text, near_words_text)
    answers_changed = task_data_signature(task.checker_data, task.answer) != task_data_signature(checker_data)
    before = {field: getattr(task, field) for field in ('theme', 'text', 'text_is_important')}
    before_tags = dict(task.tags or {})
    task.theme = (theme or '').strip()[:500]
    if answers_changed:
        # Same puzzle: keep the stored payload with its dictionary snapshot.
        task.checker_data = checker_data
        task.answer = ''
    if intro is not None:
        task.text = intro.strip()
        task.text_is_important = bool(task.text and intro_is_important)
    if author is not None:
        _apply_author_tag(task, author)
    if words_unordered is not None:
        apply_words_unordered_tag(task, words_unordered)
    update_fields = [field for field, value in before.items() if getattr(task, field) != value]
    if answers_changed:
        update_fields += ['checker_data', 'answer']
    if dict(task.tags or {}) != before_tags:
        update_fields.append('tags')
    # Every Task.save() rotates attempt_revision and so fences a running
    # recheck: an unchanged salad is not saved at all.
    if update_fields:
        # The expensive actor reconciliation is represented by the durable
        # WordSaladRecheckJob below; do not also run the generic on-commit rebuild
        # inline in the support request.
        task.save(update_fields=update_fields, skip_semantics_reconciliation=True)
    # Task.save() schedules a live update on commit. The durable recheck job
    # below rebuilds actor projections after the new payload is committed.
    recheck_job = None
    queue_receipt = None
    from games.ops.workers.jobs.salad import enqueue_recheck_after_edit, serialize_enqueue_result

    enqueue_result = enqueue_recheck_after_edit(
        task=task, game=link.game, return_receipt=True, answers_changed=answers_changed,
        # The snapshot also excludes answers and side words, so refresh it
        # when any puzzle payload changes, not only when the grid changes.
        include_dictionary_scan=True,
    )
    if enqueue_result is not None:
        recheck_job = enqueue_result.job
        queue_receipt = serialize_enqueue_result(enqueue_result)
    number = effective_schedule_number(link) or 0
    if number:
        _sync_link_titles(link, number)
        link.save(update_fields=['name'])
    detail = get_word_salad_detail(link.pk)
    if recheck_job is not None:
        from games.ops.workers.jobs.salad import serialize_job
        detail['recheck_job'] = serialize_job(recheck_job)
        detail['queue_receipt'] = queue_receipt
    return detail


def recheck_word_salad(link_id: int) -> dict[str, Any]:
    link = (
        GameTaskGroup.objects.filter(game=get_word_salad_game(), pk=link_id)
        .select_related('task_group', 'game')
        .first()
    )
    if link is None:
        raise WordSaladSupportError('Салатик не найден')
    task = _task_for_link(link)
    if task is None:
        raise WordSaladSupportError('Задание не найдено')
    from games.ops.workers.jobs.salad import (
        enqueue_word_salad_recheck,
        serialize_enqueue_result,
        serialize_job,
    )
    enqueue_result = enqueue_word_salad_recheck(
        task=task, game=link.game, return_receipt=True,
        include_dictionary_scan=True,
    )
    job = enqueue_result.job
    # Keep the old response keys for support clients while the durable job is
    # now processed asynchronously.
    payload = serialize_job(job)
    return {
        'job': payload,
        'queue_receipt': serialize_enqueue_result(enqueue_result),
        'actors': 0,
        'credited': 0,
        **payload,
    }


def reorder_word_salads(ordered_link_ids: list[int], *, now: datetime | None = None) -> list[WordSaladRow]:
    """Выставить публичные номера 1..N по порядку link_id; вышедшие на месте."""
    return reorder_schedule(
        game=get_word_salad_game(), ordered_link_ids=ordered_link_ids, list_rows=list_word_salad_rows,
        renumber_links=_renumber_links, error_cls=WordSaladSupportError, now=now,
    )


@transaction.atomic
def delete_word_salad(
    link_id: int,
    *,
    now: datetime | None = None,
) -> list[WordSaladRow]:
    game = get_word_salad_game()
    return delete_future_slot(
        game=game,
        link_id=link_id,
        is_number_published=is_word_salad_number_published,
        renumber_links=_renumber_links,
        list_rows=list_word_salad_rows,
        error_cls=WordSaladSupportError,
        not_found_msg='Салатик не найден',
        published_msg='Нельзя удалять уже вышедший Салатик №{number}',
        now=now,
    )


def withdraw_word_salad_for_revision(link: GameTaskGroup, *, now: datetime | None = None) -> bool:
    """Убрать из расписания ещё не вышедший выпуск, отправленный на доработку."""
    return withdraw_offer_slot(
        link,
        is_number_published=is_word_salad_number_published,
        delete_slot=delete_word_salad,
        error_cls=WordSaladSupportError,
        published_msg='Салатик №{number} уже вышел: на доработку его не отправить',
        now=now,
    )


def defer_word_salad(link_id: int, *, now=None):
    return defer_future_slot(game=get_word_salad_game(), link_id=link_id,
        is_number_published=is_word_salad_number_published, renumber_links=_renumber_links,
        list_rows=list_word_salad_rows, error_cls=WordSaladSupportError,
        not_found_msg='Салатик не найден', published_msg='Нельзя откладывать уже вышедший Салатик №{number}', now=now)


def restore_word_salad(link_id: int, *, now=None):
    return restore_deferred_slot(game=get_word_salad_game(), link_id=link_id,
        renumber_links=_renumber_links, list_rows=list_word_salad_rows,
        error_cls=WordSaladSupportError, not_found_msg='Отложенный Салатик не найден', now=now)


def dashboard_context(
    *,
    edit_link_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    rows = list_word_salad_rows(now=now)
    detail = None
    if edit_link_id is not None:
        detail = get_word_salad_detail(edit_link_id)
    return {
        'page_title': WORD_SALAD_SECTION_TITLE,
        **build_schedule_page_context(
            rows,
            title=WORD_SALAD_SECTION_TITLE,
            prefix='word-salad',
            list_label='Список выпусков Салатика',
            publish_start=get_publish_start_iso(),
        ),
        'rows': rows,
        'rows_json': [r.to_dict() for r in rows],
        'detail': detail,
        'dashboard_url': reverse('support:word_salad'),
        'create_url': reverse('support:word_salad_create'),
        'section_url': reverse('support:sections'),
    }
