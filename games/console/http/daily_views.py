"""Support console: общие страницы расписаний ежедневных игр.

Лесенки, Салатики, Алфавитки, Цензурки и Задания недели устроены одинаково:
слоты ``GameTaskGroup`` с публичным номером, дата №1, отложенные, вставка,
перестановка, удаление. У трёх игр ещё есть предложения авторов. Здесь одно
описание каждой игры (:class:`DailyConsole`) и одни view на все игры; у
игры своё только содержимое выпуска (create/update) и её особые действия.

Все JSON-ответы одной формы: ``{'ok': True, 'rows': [...], 'item': {...}}``;
у предложений ещё ``offer``, ``offers`` и ``revisions``. Ошибка всегда
``{'ok': False, 'error': '...'}``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import wraps
from types import ModuleType
from typing import Any, Callable, Optional

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import path, reverse
from django.views.decorators.http import require_GET, require_POST

from games.console.http.access import support_console_required
from games.site.http.request_util import json_boolean_field, parse_json_object_body

logger = logging.getLogger('games.support.daily')


class BadRequest(Exception):
    """Некорректный запрос из консоли (400)."""


class NotFound(Exception):
    """Объект не найден (404)."""


@dataclass(frozen=True)
class OfferAdapter:
    """Авторские предложения игры: модуль ``games.club.offers.<игра>``."""

    module_path: str
    model_path: str
    error_name: str
    reset_name: str
    # body → kwargs для update_offer_content (без offer и allow_non_draft).
    save_kwargs: Callable[[dict], dict]

    @property
    def module(self) -> ModuleType:
        import importlib

        return importlib.import_module(self.module_path)

    @property
    def model(self):
        from django.apps import apps

        return apps.get_model(self.model_path)

    @property
    def error_cls(self) -> type[Exception]:
        return getattr(self.module, self.error_name)

    def reset(self, task):
        return getattr(self.module, self.reset_name)(task=task)

    def payload(self) -> dict[str, list]:
        module = self.module
        return {
            'offers': [row.to_dict() for row in module.list_sent_offers()],
            'revisions': [row.to_dict() for row in module.list_revision_offers()],
        }

    def by_link_json(self, link_ids) -> dict[str, dict]:
        return {str(k): v.to_dict() for k, v in self.module.offers_by_link_ids(list(link_ids)).items()}


@dataclass(frozen=True)
class DailyConsole:
    """Одна ежедневная игра в консоли."""

    key: str  # префикс имён URL: support:<key>, support:<key>_save, …
    url_path: str  # /support/<url_path>/
    title: str
    template: str
    service: str  # модуль games.console.games.<…>
    error_name: str
    list_rows: str
    dashboard: str
    reorder: str
    publish_start: str
    delete: str
    defer: str
    restore: str
    # body → item (dict); None — создание особое (см. extra_urls).
    create: Optional[Callable[[dict], dict]] = None
    detail: str = ''
    # (link_id, body) → item.
    update: Optional[Callable[[int, dict], dict]] = None
    generate: str = ''
    forbid: str = ''
    # body → новый список запретов.
    unban: Optional[Callable[[dict], list]] = None
    offers: Optional[OfferAdapter] = None
    # Сбросить прогресс всех по выпуску из расписания.
    link_reset: bool = False
    # Пути отличаются от общих (Цензурки исторически: schedule/create/ …).
    paths: dict[str, str] = field(default_factory=dict)
    # (name_suffix, path, view) — особые действия игры.
    extra_urls: tuple = ()
    # Что ещё положить в конфиг страницы для JS.
    page_extra: Optional[Callable[[], dict]] = None
    today_label: str = 'сегодня'
    week_mode: bool = False
    generate_default: int = 10
    generate_max: int = 365

    def fn(self, name: str) -> Callable:
        import importlib

        return getattr(importlib.import_module(self.service), name)

    @property
    def error_cls(self) -> type[Exception]:
        return self.fn(self.error_name)

    def rows(self, rows=None) -> list[dict]:
        if rows is None:
            rows = self.fn(self.list_rows)()
        return [row.to_dict() if hasattr(row, 'to_dict') else row for row in rows]

    def url_name(self, op: str) -> str:
        return self.key if op == 'dashboard' else f'{self.key}_{op}'


# ---------------------------------------------------------------- helpers

def _error(message, status=400):
    return JsonResponse({'ok': False, 'error': str(message)}, status=status)


def _body(request) -> dict:
    """JSON-объект; форма — для старых клиентов и простых POST без тела."""
    if request.content_type == 'application/json':
        body = parse_json_object_body(request)
        if body is None:
            raise BadRequest('Некорректный JSON')
        return body
    return request.POST


def _int(value, message) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise BadRequest(message) from exc


def _list_field(body, name, *, required=False):
    value = body.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, list):
        raise BadRequest(f'{name} должен быть списком')
    return value


def _bool(body, name, default=False) -> bool:
    try:
        return json_boolean_field(body, name, default=default)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


def _text(body, name) -> str:
    return str(body.get(name) or '')


def _optional_bool(body, name):
    """None, если поля нет: старая вкладка не должна сбрасывать флаг."""
    return _bool(body, name) if name in body else None


def _optional_text(body, name):
    """None, если поля нет: старая вкладка не должна стирать новое поле."""
    return str(body.get(name) or '') if name in body else None


def json_view(view):
    """Перевести ошибки консоли в единый JSON-ответ."""
    @wraps(view)
    def wrapped(request, *args, game, **kwargs):
        console = CONSOLES[game]
        offer_errors = (console.offers.error_cls,) if console.offers else ()
        try:
            return view(request, *args, console=console, **kwargs)
        except BadRequest as exc:
            return _error(exc)
        except NotFound as exc:
            return _error(exc, status=404)
        except (console.error_cls, *offer_errors) as exc:
            return _error(exc)
        except Exception as exc:  # noqa: BLE001 — консоль показывает текст ошибки
            logger.exception('support %s %s failed', game, view.__name__)
            return _error(exc, status=500)

    return support_console_required(wrapped)


def _endpoint_templates(console: DailyConsole) -> dict[str, str]:
    """Имя действия → URL; ``{id}`` вместо id выпуска или предложения."""
    from django.urls import NoReverseMatch

    endpoints = {}
    for op, needs_id in _OPS:
        try:
            url = reverse(f'support:{console.url_name(op)}', args=[0] if needs_id else [])
        except NoReverseMatch:
            continue
        endpoints[op] = url.replace('/0/', '/{id}/') if needs_id else url
    for suffix, _path, _view in console.extra_urls:
        needs_id = '<int:' in _path
        url = reverse(f'support:{console.key}_{suffix}', args=[0] if needs_id else [])
        endpoints[suffix] = url.replace('/0/', '/{id}/') if needs_id else url
    return endpoints


def _offer(console: DailyConsole, offer_id) -> Any:
    offer = (
        console.offers.model.objects
        .select_related('task_group', 'accepted_link', 'user', 'user__profile')
        .filter(pk=offer_id)
        .first()
    )
    if offer is None:
        raise NotFound('Предложение не найдено')
    return offer


def _link_task(console: DailyConsole, link_id):
    from games.models import GameTaskGroup, Task

    link = GameTaskGroup.objects.filter(pk=link_id, game_id=_game_id(console)).first()
    if link is None:
        raise NotFound('Выпуск не найден')
    task = Task.objects.filter(task_group_id=link.task_group_id, number='1').first()
    if task is None:
        raise NotFound('В выпуске нет задания')
    return link, task


def _game_id(console: DailyConsole) -> str:
    return GAME_IDS[console.key]


def _offer_response(console: DailyConsole, offer=None, *, rows=False) -> JsonResponse:
    data = {'ok': True, **console.offers.payload()}
    if offer is not None:
        data['offer'] = console.offers.module.serialize_offer(offer).to_dict()
    if rows:
        data['rows'] = console.rows()
    return JsonResponse(data)


# ------------------------------------------------------------------ views

@support_console_required
def dashboard(request, *, game):
    console = CONSOLES[game]
    try:
        ctx = console.fn(console.dashboard)()
    except console.error_cls as exc:
        raise Http404(str(exc)) from exc
    rows = ctx.get('rows') or []
    config = {
        'endpoints': _endpoint_templates(console),
        'todayLabel': console.today_label,
        'weekMode': console.week_mode,
    }
    if console.offers:
        ctx.update(console.offers.module.dashboard_offers_context())
        config['offerByLink'] = console.offers.by_link_json(row.link_id for row in rows)
    if console.page_extra:
        config.update(console.page_extra())
    # ?edit=<link_id> — сразу открыть выпуск (ссылки из Telegram и других страниц).
    edit_raw = (request.GET.get('edit') or '').strip()
    if edit_raw.isdigit():
        config['initialEdit'] = int(edit_raw)
    ctx.update({
        'page_title': console.title,
        'schedule_title': console.title,
        'console_key': console.key,
        'console_config': config,
        'generate_default': console.generate_default,
        'generate_max': console.generate_max,
    })
    return render(request, console.template, ctx)


@require_GET
@json_view
def detail(request, link_id, *, console):
    try:
        item = console.fn(console.detail)(int(link_id))
    except console.error_cls as exc:
        raise NotFound(str(exc)) from exc
    return JsonResponse({'ok': True, 'item': item})


@require_POST
@json_view
def create(request, *, console):
    item = console.create(_body(request))
    rows = item.pop('rows', None) if isinstance(item, dict) else None
    return JsonResponse({'ok': True, 'item': item, 'rows': console.rows(rows)})


@require_POST
@json_view
def save(request, link_id, *, console):
    item = console.update(int(link_id), _body(request))
    return JsonResponse({'ok': True, 'item': item, 'rows': console.rows()})


@require_POST
@json_view
def reorder(request, *, console):
    order = _list_field(_body(request), 'order', required=True)
    ids = []
    for value in order:
        ids.append(_int(value, 'order должен быть списком id'))
    return JsonResponse({'ok': True, 'rows': console.rows(console.fn(console.reorder)(ids))})


@require_POST
@json_view
def publish_start(request, *, console):
    body = _body(request)
    date_iso = body.get('publish_start') or body.get('date')
    if not date_iso:
        raise BadRequest('Нужна дата №1 (YYYY-MM-DD)')
    new_date = console.fn(console.publish_start)(str(date_iso))
    return JsonResponse({'ok': True, 'publish_start': new_date, 'rows': console.rows()})


def _rows_op(attr):
    @require_POST
    @json_view
    def view(request, link_id, *, console):
        return JsonResponse({'ok': True, 'rows': console.rows(console.fn(getattr(console, attr))(int(link_id)))})

    view.__name__ = attr
    return view


delete = _rows_op('delete')
defer = _rows_op('defer')
restore = _rows_op('restore')


@require_POST
@json_view
def generate(request, *, console):
    n = _int(_body(request).get('n'), 'Нужно число выпусков n')
    result = console.fn(console.generate)(n)
    return JsonResponse({
        'ok': True,
        'created_count': result.get('created_count', 0),
        'rows': console.rows(result.get('rows')),
    })


@require_POST
@json_view
def forbid(request, link_id, *, console):
    result = console.fn(console.forbid)(int(link_id))
    return JsonResponse({'ok': True, 'rows': console.rows(result['rows']), 'banned': result['banned']})


@require_POST
@json_view
def unban(request, *, console):
    return JsonResponse({'ok': True, 'banned': console.unban(_body(request))})


@require_POST
@json_view
def reset_progress(request, link_id, *, console):
    _link, task = _link_task(console, link_id)
    return JsonResponse({'ok': True, 'reset': console.offers.reset(task)})


@require_POST
@json_view
def link_revision(request, link_id, *, console):
    body = _body(request)
    offer = console.offers.module.offer_for_link(int(link_id))
    if offer is None:
        raise NotFound('У этого выпуска нет автора в системе')
    if offer.status == console.offers.model.STATUS_DRAFT:
        raise BadRequest('Уже на доработке')
    offer = console.offers.module.request_revision(offer, admin_note=_text(body, 'admin_note'))
    return _offer_response(console, offer, rows=True)


@require_GET
@json_view
def offers_list(request, *, console):
    return _offer_response(console)


@require_GET
@json_view
def offer_detail(request, offer_id, *, console):
    offer = _offer(console, offer_id)
    return JsonResponse({'ok': True, 'offer': console.offers.module.serialize_offer(offer).to_dict()})


@require_POST
@json_view
def offer_save(request, offer_id, *, console):
    kwargs = console.offers.save_kwargs(_body(request))
    offer = console.offers.module.update_offer_content(
        _offer(console, offer_id),
        **kwargs,
        allow_non_draft=True,
    )
    return _offer_response(console, offer)


@require_POST
@json_view
def offer_accept(request, offer_id, *, console):
    offer = console.offers.module.accept_offer(_offer(console, offer_id))
    return _offer_response(console, offer, rows=True)


@require_POST
@json_view
def offer_revision(request, offer_id, *, console):
    note = _text(_body(request), 'admin_note')
    offer = console.offers.module.request_revision(_offer(console, offer_id), admin_note=note)
    return _offer_response(console, offer, rows=True)


@require_POST
@json_view
def offer_reset(request, offer_id, *, console):
    from games.models import Task

    offer = _offer(console, offer_id)
    task = Task.objects.filter(task_group_id=offer.task_group_id, number='1').first() if offer.task_group_id else None
    if task is None:
        raise NotFound('У предложения нет задания')
    return JsonResponse({'ok': True, 'reset': console.offers.reset(task)})


# (имя действия, нужен ли id в URL)
_OPS = (
    ('dashboard', False), ('detail', True), ('create', False), ('save', True),
    ('reorder', False), ('publish_start', False), ('delete', True), ('defer', True),
    ('restore', True), ('generate', False), ('forbid', True), ('unban', False),
    ('reset_progress', True), ('link_revision', True), ('offers', False),
    ('offer_detail', True), ('offer_save', True), ('offer_accept', True),
    ('offer_revision', True), ('offer_reset', True),
)

_DEFAULT_PATHS = {
    'dashboard': '',
    'detail': '<int:link_id>/',
    'create': 'create/',
    'save': '<int:link_id>/save/',
    'reorder': 'reorder/',
    'publish_start': 'publish-start/',
    'delete': '<int:link_id>/delete/',
    'defer': '<int:link_id>/defer/',
    'restore': '<int:link_id>/restore/',
    'generate': 'generate/',
    'forbid': '<int:link_id>/forbid/',
    'unban': 'unban/',
    'reset_progress': '<int:link_id>/reset-progress/',
    'link_revision': '<int:link_id>/request-revision/',
    'offers': 'offers/',
    'offer_detail': 'offers/<int:offer_id>/',
    'offer_save': 'offers/<int:offer_id>/save/',
    'offer_accept': 'offers/<int:offer_id>/accept/',
    'offer_revision': 'offers/<int:offer_id>/request-revision/',
    'offer_reset': 'offers/<int:offer_id>/reset-progress/',
}

_VIEWS = {
    'dashboard': dashboard, 'detail': detail, 'create': create, 'save': save,
    'reorder': reorder, 'publish_start': publish_start, 'delete': delete,
    'defer': defer, 'restore': restore, 'generate': generate, 'forbid': forbid,
    'unban': unban, 'reset_progress': reset_progress, 'link_revision': link_revision,
    'offers': offers_list, 'offer_detail': offer_detail, 'offer_save': offer_save,
    'offer_accept': offer_accept, 'offer_revision': offer_revision, 'offer_reset': offer_reset,
}


def _supported_ops(console: DailyConsole) -> list[str]:
    ops = ['dashboard', 'reorder', 'publish_start', 'delete', 'defer', 'restore']
    if console.detail:
        ops.append('detail')
    if console.create:
        ops.append('create')
    if console.update:
        ops.append('save')
    if console.generate:
        ops.append('generate')
    if console.forbid:
        ops.append('forbid')
    if console.unban:
        ops.append('unban')
    if console.offers:
        ops += ['link_revision', 'offers', 'offer_detail', 'offer_save',
                'offer_accept', 'offer_revision', 'offer_reset']
        if console.link_reset:
            ops.append('reset_progress')
    return ops


def urlpatterns_for(key: str) -> list:
    console = CONSOLES[key]
    kw = {'game': key}
    patterns = []
    # Особые действия раньше общих: «schedule/…» не должны перехватить <int:link_id>/.
    for suffix, route, view in console.extra_urls:
        patterns.append(path(f'{console.url_path}/{route}', view, kw, name=f'{key}_{suffix}'))
    ops = _supported_ops(console)
    # Статические пути раньше <int:…>/, иначе «offers/» и «create/» разберутся как id.
    ops.sort(key=lambda op: '<int:' in console.paths.get(op, _DEFAULT_PATHS[op]))
    for op in ops:
        route = console.paths.get(op, _DEFAULT_PATHS[op])
        patterns.append(path(f'{console.url_path}/{route}', _VIEWS[op], kw, name=console.url_name(op)))
    return patterns


# ------------------------------------------------------- game specifics

def _ladder_content(body, *, require_words):
    words = _list_field(body, 'words', required=require_words)
    hints = _list_field(body, 'hints', required=require_words)
    return {
        'words': words,
        'hints': hints,
        'emojis': _list_field(body, 'emojis'),
        'intro': _text(body, 'intro'),
        'author': _text(body, 'author'),
        'title': _text(body, 'title'),
        'mixed_script': _bool(body, 'mixed_script'),
        'intro_is_important': _bool(body, 'intro_is_important'),
    }


def _ladder_create(body):
    from games.console.games.ladder import create_ladder

    return create_ladder(
        at_number=_int(body.get('at_number'), 'Нужен at_number'),
        **_ladder_content(body, require_words=False),
    )


def _ladder_update(link_id, body):
    from games.console.games.ladder import update_ladder

    return update_ladder(link_id, **_ladder_content(body, require_words=True))


def _ladder_offer_kwargs(body):
    content = _ladder_content(body, require_words=True)
    # An offer has neither field: both are set on the edition once it is scheduled.
    content.pop('intro_is_important')
    content.pop('title')
    return {**content, 'comment': _text(body, 'comment')}


def _salad_create(body):
    from games.console.games.salad import create_word_salad

    at_number = body.get('at_number')
    return create_word_salad(at_number=at_number if at_number not in (None, '') else None)


def _salad_update(link_id, body):
    from games.console.games.salad import update_word_salad

    return update_word_salad(
        link_id,
        theme=_text(body, 'theme').strip(),
        grid_text=_text(body, 'grid_text'),
        words_text=_text(body, 'words_text'),
        rare_words_text=_text(body, 'rare_words_text'),
        near_words_text=_optional_text(body, 'near_words_text'),
        author=_text(body, 'author'),
        intro=_optional_text(body, 'intro'),
        intro_is_important=_bool(body, 'intro_is_important'),
        words_unordered=_optional_bool(body, 'words_unordered'),
    )


def _salad_offer_kwargs(body):
    return {
        'theme': _text(body, 'theme'),
        'idea_text': _text(body, 'idea_text'),
        'suggested_words': _text(body, 'suggested_words'),
        'grid_text': _text(body, 'grid_text'),
        'words_text': _text(body, 'words_text'),
        'rare_words_text': _text(body, 'rare_words_text'),
        'near_words_text': _optional_text(body, 'near_words_text'),
        'words_unordered': _optional_bool(body, 'words_unordered'),
        'comment': _text(body, 'comment'),
        'author': _text(body, 'author'),
    }


@require_POST
@json_view
def salad_near_candidates(request, *, console):
    """Формы ответов, которые сетка позволяет провести: кандидаты «Почти ответ»."""
    from games.puzzles.salad.near import suggest_near_answers

    body = _body(request)
    return JsonResponse({'ok': True, 'candidates': suggest_near_answers(
        _text(body, 'grid_text'), _text(body, 'words_text'),
        _text(body, 'rare_words_text'), _text(body, 'near_words_text'),
    )})


@require_POST
@json_view
def salad_recheck(request, link_id, *, console):
    from games.console.games.salad import recheck_word_salad

    return JsonResponse({'ok': True, 'recheck': recheck_word_salad(link_id)})


def _recheck_job(job_id):
    from games.models import WordSaladRecheckJob

    job = WordSaladRecheckJob.objects.filter(pk=job_id).first()
    if job is None:
        raise NotFound('Очередь не найдена')
    return job


@require_GET
@json_view
def salad_recheck_status(request, job_id, *, console):
    from games.ops.workers.jobs.salad import serialize_job

    return JsonResponse({'ok': True, 'recheck': serialize_job(_recheck_job(job_id))})


@require_POST
@json_view
def salad_recheck_retry(request, job_id, *, console):
    from games.ops.workers.jobs.salad import retry_word_salad_recheck, serialize_job

    return JsonResponse({'ok': True, 'recheck': serialize_job(retry_word_salad_recheck(_recheck_job(job_id).pk))})


def _alphabetty_create(body):
    from games.console.games.alphabetty import create_alphabetty

    word = body.get('word')
    return create_alphabetty(
        at_number=_int(body.get('at_number'), 'Нужен at_number'),
        word=str(word) if word else None,
    )


def _alphabetty_update(link_id, body):
    from games.console.games.alphabetty import update_alphabetty

    if body.get('word') is None:
        raise BadRequest('Нужно слово')
    return update_alphabetty(link_id, word=str(body.get('word')))


def _alphabetty_unban(body):
    from games.console.games.alphabetty import unban_alphabetty_word

    if not body.get('word'):
        raise BadRequest('Нужно слово')
    return unban_alphabetty_word(str(body.get('word')))


def _alphabetty_offer_kwargs(body):
    return {'word': _text(body, 'word'), 'comment': _text(body, 'comment')}


def _week_source_kwargs(body):
    kwargs = {}
    if body.get('source_task_group_id') not in (None, ''):
        kwargs['source_task_group_id'] = _int(body.get('source_task_group_id'), 'Некорректный source_task_group_id')
    if 'major' in body:
        major = body.get('major')
        kwargs['major'] = None if major in (None, '') else str(major)
    numbers = _list_field(body, 'task_numbers')
    if numbers is not None:
        kwargs['task_numbers'] = [str(x) for x in numbers]
    return kwargs


def _week_create(body):
    from games.console.games.week import create_week_task

    name = body.get('name')
    return create_week_task(
        at_number=_int(body.get('at_number'), 'Нужен at_number'),
        name=None if name is None else str(name),
        **_week_source_kwargs(body),
    )


def _week_update(link_id, body):
    from games.console.games.week import update_week_task

    source = _week_source_kwargs(body)
    name = body.get('name')
    if name is None and not source:
        raise BadRequest('Нужно название или источник')
    return update_week_task(link_id, name=None if name is None else str(name), **source)


def _week_unban(body):
    from games.console.games.week import unban_week_task_unit

    numbers = _list_field(body, 'task_numbers')
    return unban_week_task_unit(
        task_group_id=_int(body.get('task_group_id'), 'Нужен task_group_id'),
        task_numbers=None if numbers is None else [str(x) for x in numbers],
    )


@require_GET
@json_view
def week_pool(request, *, console):
    from games.console.games.week import get_pool_catalog

    return JsonResponse({'ok': True, 'games': get_pool_catalog()})


def _censorly_create(body):
    from games.console.games.censorly import create_at_number

    title = (_text(body, 'title') or _text(body, 'url')).strip() or None
    detail = create_at_number(_int(body.get('at_number'), 'Нужен at_number'), title_or_url=title)
    return detail


@require_POST
@json_view
def censorly_replace(request, link_id, *, console):
    from games.console.games.censorly import replace_censorly_article

    title = _text(_body(request), 'title').strip()
    if not title:
        raise BadRequest('Укажите статью')
    return JsonResponse({'ok': True, 'rows': console.rows(replace_censorly_article(int(link_id), title))})


def _censorly_page_extra():
    def tpl(name):
        return reverse(f'support:{name}', args=[0]).replace('/0/', '/{id}/')

    return {
        'suggestUrl': reverse('ui_create_censorly_suggest'),
        'censorly': {
            'randomList': reverse('support:censorly_random_list'),
            'random': reverse('support:censorly_random'),
            'fromTitle': reverse('support:censorly_from_title'),
            'offers': reverse('support:censorly_offers'),
            'offerAccept': tpl('censorly_offer_accept'),
            'offerReject': tpl('censorly_offer_reject'),
            'reset': reverse('support:censorly_reset_progress'),
            'refetch': reverse('support:censorly_refetch_text'),
            'audit': reverse('support:censorly_audit'),
        },
    }


GAME_IDS = {
    'ladders': 'ladder',
    'word_salad': 'salad',
    'alphabetty': 'alphabetty',
    'week_tasks': 'week_task',
    'censorly': 'censorly',
}

CONSOLES: dict[str, DailyConsole] = {}


def _register(console: DailyConsole) -> None:
    CONSOLES[console.key] = console


_register(DailyConsole(
    key='ladders',
    url_path='ladders',
    title='Лесенки',
    template='support/ladders.html',
    service='games.console.games.ladder',
    error_name='LadderSupportError',
    list_rows='list_ladder_rows',
    dashboard='dashboard_context',
    detail='get_ladder_detail',
    create=_ladder_create,
    update=_ladder_update,
    reorder='reorder_ladders',
    publish_start='set_publish_start',
    delete='delete_ladder',
    defer='defer_ladder',
    restore='restore_ladder',
    offers=OfferAdapter(
        module_path='games.club.offers.ladder',
        model_path='games.LadderOffer',
        error_name='LadderOfferError',
        reset_name='reset_all_raddle_progress',
        save_kwargs=_ladder_offer_kwargs,
    ),
    link_reset=True,
))

_register(DailyConsole(
    key='word_salad',
    url_path='salad',
    title='Салатик',
    template='support/word_salad.html',
    service='games.console.games.salad',
    error_name='WordSaladSupportError',
    list_rows='list_word_salad_rows',
    dashboard='dashboard_context',
    detail='get_word_salad_detail',
    create=_salad_create,
    update=_salad_update,
    reorder='reorder_word_salads',
    publish_start='set_publish_start',
    delete='delete_word_salad',
    defer='defer_word_salad',
    restore='restore_word_salad',
    offers=OfferAdapter(
        module_path='games.club.offers.salad',
        model_path='games.WordSaladOffer',
        error_name='WordSaladOfferError',
        reset_name='reset_all_salad_progress',
        save_kwargs=_salad_offer_kwargs,
    ),
    link_reset=True,
    extra_urls=(
        ('near_candidates', 'near-candidates/', salad_near_candidates),
        ('recheck', '<int:link_id>/recheck/', salad_recheck),
        ('recheck_status', 'recheck/<int:job_id>/', salad_recheck_status),
        ('recheck_retry', 'recheck/<int:job_id>/retry/', salad_recheck_retry),
    ),
))

_register(DailyConsole(
    key='alphabetty',
    url_path='alphabetty',
    title='Алфавитки',
    template='support/alphabetty.html',
    service='games.console.games.alphabetty',
    error_name='AlphabettySupportError',
    list_rows='list_alphabetty_rows',
    dashboard='alphabetty_dashboard_context',
    detail='get_alphabetty_detail',
    create=_alphabetty_create,
    update=_alphabetty_update,
    reorder='reorder_alphabetty',
    publish_start='set_publish_start',
    delete='delete_alphabetty',
    defer='defer_alphabetty',
    restore='restore_alphabetty',
    generate='generate_more',
    forbid='forbid_alphabetty',
    unban=_alphabetty_unban,
    offers=OfferAdapter(
        module_path='games.club.offers.alphabetty',
        model_path='games.AlphabettyOffer',
        error_name='AlphabettyOfferError',
        reset_name='reset_all_alphabetty_progress',
        save_kwargs=_alphabetty_offer_kwargs,
    ),
    link_reset=True,
))

_register(DailyConsole(
    key='week_tasks',
    url_path='week-tasks',
    title='Задания недели',
    template='support/week_tasks.html',
    service='games.console.games.week',
    error_name='WeekTaskSupportError',
    list_rows='list_week_task_rows',
    dashboard='week_task_dashboard_context',
    detail='get_week_task_detail',
    create=_week_create,
    update=_week_update,
    reorder='reorder_week_tasks',
    publish_start='set_publish_start',
    delete='delete_week_task',
    defer='defer_week_task',
    restore='restore_week_task',
    generate='generate_more',
    forbid='forbid_week_task',
    unban=_week_unban,
    extra_urls=(('pool', 'pool/', week_pool),),
    today_label='эта неделя',
    week_mode=True,
    generate_default=8,
    generate_max=52,
))

_register(DailyConsole(
    key='censorly',
    url_path='censorly',
    title='Цензурки',
    template='support/censorly.html',
    service='games.console.games.censorly',
    error_name='CensorlySupportError',
    list_rows='list_schedule_rows',
    dashboard='dashboard_context',
    create=_censorly_create,
    reorder='reorder_censorly',
    publish_start='set_publish_start',
    delete='delete_censorly',
    defer='defer_censorly',
    restore='restore_censorly',
    generate='generate_more',
    paths={
        'create': 'schedule/create/',
        'generate': 'schedule/generate/',
        'delete': 'schedule/<int:link_id>/delete/',
    },
    extra_urls=(('replace', 'schedule/<int:link_id>/edit/', censorly_replace),),
    page_extra=_censorly_page_extra,
    generate_default=5,
    generate_max=10,
))
