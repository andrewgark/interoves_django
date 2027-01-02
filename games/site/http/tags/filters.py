import json
import re

from django.template.defaulttags import register
from django.utils.http import url_has_allowed_host_and_scheme

from games.club.access.game import game_is_going_now
from games.models import GameTaskGroup, Registration


@register.simple_tag(takes_context=True)
def ui(context, text, lang=None):
    """A Russian interface string, in English where the page is English.

    ``{% ui "Правила" %}`` follows ``ui_lang`` of the page; ``lang=`` overrides
    it for a block that carries its own language (a hub card).
    """
    from games.site.ui_copy import ui as translate

    return translate(text, lang or context.get('ui_lang'))


@register.simple_tag(takes_context=True)
def auth_next(context):
    """Return a safe local post-login target, falling back to the current URL."""
    request = context.get('request')
    if request is None:
        return '/'
    candidate = (request.GET.get('next') or '').strip()
    # Django's check also rejects '/\host' and similar, which browsers treat
    # as another host.
    if candidate.startswith('/') and url_has_allowed_host_and_scheme(candidate, allowed_hosts=None):
        return candidate
    # Results-table view state (pinned snapshot, sort, filters, paging) gave
    # every table variant its own login links; crawlers followed them as an
    # endless URL space. After login the table opens fresh for its month.
    params = request.GET.copy()
    for key in _AUTH_NEXT_DROPPED_PARAMS:
        params.pop(key, None)
    query = params.urlencode()
    return request.path + ('?' + query if query else '')


_AUTH_NEXT_DROPPED_PARAMS = (
    'snapshot', 'snapshot_view', 'sort', 'actors', 'page', 'anchor', 'loaded', 'limit', 'partial',
)


@register.filter
def same_results_actor(actor, current_actor):
    """Compare result actors by stable team/user/anonymous identity."""
    from games.results.table.context import results_actors_match

    return results_actors_match(actor, current_actor)


@register.filter
def results_row_key(actor):
    """An opaque per-actor key, so progressive loading can drop repeated rows.

    Hashed: the anonymous identity is a browser key and must not reach the page.
    """
    import hashlib

    from games.results.table.context import results_actor_identity

    identity = results_actor_identity(actor)
    if identity is None:
        return ''
    return hashlib.sha256(':'.join(identity).encode()).hexdigest()[:16]


@register.filter
def masked_blocks(value):
    """Закрытые слова Цензурки («████а») в названии карточки — приглушёнными блоками."""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    return mark_safe(re.sub(
        '(█+)', r'<span class="task-title-mask">\1</span>', escape(str(value or '')),
    ))


@register.filter
def public_author(value):
    """Hide legacy Telegram suffixes from author labels shown on game pages."""
    return re.sub(r'\s*\(@[A-Za-z0-9_]{1,64}\)\s*$', '', str(value or '')).strip()


@register.filter(name='one_more')
def one_more(_1, _2):
    return _1, _2


@register.filter
def task_item_start_ids(tasks):
    """Ids of the tasks that open a new item: 2 after 1.2, not 1.2 after 1.1.

    The first task is left out. The task board puts a wider gap above these
    than between the parts of one item."""
    starts = set()
    previous = None
    for index, task in enumerate(tasks or ()):
        number = str(getattr(task, 'number', '') or '')
        item = number.split('.', 1)[0] if '.' in number else None
        if index and (item is None or item != previous):
            starts.add(task.id)
        previous = item
    return starts


@register.filter
def get_item(dictionary, key):
    if hasattr(dictionary, 'get'):
        return dictionary.get(key)
    try:
        return dictionary[key]
    except (TypeError, KeyError, IndexError):
        return None


@register.filter
def has_multi_task_group(task_group_to_tasks):
    """True when some group holds more than one task, so the results table
    needs its second header row of task numbers."""
    groups = task_group_to_tasks.values() if hasattr(task_group_to_tasks, 'values') else ()
    return any(len(tasks or ()) > 1 for tasks in groups)


@register.filter
def currency_symbol(currency):
    """Use familiar symbols in UI while keeping ISO codes in payment data."""
    return {
        'AMD': '֏',
        'EUR': '€',
    }.get(str(currency or '').upper(), currency or '')


@register.filter
def payment_status_label(status):
    """Russian labels for ticket/donation statuses shown in player UI."""
    return {
        'Pending': 'Ожидает',
        'Accepted': 'Оплачен',
        'Confirmed': 'Пришёл',
        'Rejected': 'Отклонён',
    }.get(str(status or ''), status or '')


@register.filter
def order_by(queryset, args):
    args = [x.strip() for x in args.split(',')]
    return queryset.order_by(*args)


@register.filter
def minimize_digits(points):
    str_points = str(points)
    cleaned_points = str_points
    if '.' in str_points or ',' in str_points:
        cleaned_points = str_points.rstrip('0').rstrip('.,')
        try:
            if '.' in cleaned_points:
                a, b = cleaned_points.split('.')
                cleaned_points = '{}.{}'.format(a, b[:3])
        except Exception:
            pass
    if not cleaned_points:
        cleaned_points = '0'
    return cleaned_points


@register.filter
def vote_count(value):
    """Короткий счётчик ▲▼: 999, 1,2K, 12K, 1,2M. Округление вниз — не
    завышаем. Должен совпадать с shortCount() в static/js/vote_stack.js."""
    try:
        n = max(0, int(value or 0))
    except (TypeError, ValueError):
        return value
    for base, suffix in ((1_000_000, 'M'), (1_000, 'K')):
        if n >= base:
            if n < base * 10:
                tenths = n * 10 // base
                whole, frac = divmod(tenths, 10)
                return f'{whole},{frac}{suffix}' if frac else f'{whole}{suffix}'
            if n < base * 1000 or suffix == 'M':
                return f'{n // base}{suffix}'
    return str(n)


@register.filter
def vote_lead(likes, dislikes):
    """Кто ведёт в голосовалке ▲▼: up / down / tie / none (для data-lead)."""
    likes, dislikes = int(likes or 0), int(dislikes or 0)
    if likes > dislikes:
        return 'up'
    if dislikes > likes:
        return 'down'
    return 'tie' if likes else 'none'


@register.filter
def sub_clamp0(a, b):
    """
    a - b, clamped to 0. Works with Decimal/int/str (comma or dot).
    """
    if a is None:
        a = 0
    if b is None:
        b = 0
    try:
        # Decimal-safe when possible
        return max(0, a - b)
    except Exception:
        try:
            af = float(str(a).strip().replace(',', '.'))
        except Exception:
            af = 0.0
        try:
            bf = float(str(b).strip().replace(',', '.'))
        except Exception:
            bf = 0.0
        return max(0, af - bf)


def _ru_plural_form_int(n, one, few, many):
    n = abs(int(n))
    n_mod_100 = n % 100
    if 11 <= n_mod_100 <= 14:
        return many
    n_mod_10 = n % 10
    if n_mod_10 == 1:
        return one
    if 2 <= n_mod_10 <= 4:
        return few
    return many


@register.filter
def ru_points_word(points):
    """
    Русское склонение для "балл".
    - целые: 1 балл / 2-4 балла / 5+ баллов (с 11-14 исключением)
    - дробные: 1.5 балла, 0.5 балла, 2.1 балла
    """
    if points is None:
        return 'баллов'
    s = str(points).strip().replace(',', '.')
    # Для дробных чисел в русском обычно используется род. ед.: "балла"
    if '.' in s:
        try:
            # если после чистки это всё же целое (например "2.0") — склоняем как целое
            if float(s).is_integer():
                return _ru_plural_form_int(int(float(s)), 'балл', 'балла', 'баллов')
        except Exception:
            pass
        return 'балла'
    try:
        return _ru_plural_form_int(int(s), 'балл', 'балла', 'баллов')
    except Exception:
        return 'баллов'


@register.filter
def ru_punkt_word(n):
    """
    Русское склонение для "пункт" по целому числу: 1 пункт / 2-4 пункта / 5+ пунктов (11-14 исключение).
    """
    try:
        return _ru_plural_form_int(int(n), 'пункт', 'пункта', 'пунктов')
    except Exception:
        return 'пунктов'


@register.filter
def ru_attempt_word(n):
    """1 попытка / 2–4 попытки / 5+ попыток (11–14 — попыток)."""
    try:
        return _ru_plural_form_int(int(n), 'попытка', 'попытки', 'попыток')
    except Exception:
        return 'попыток'


@register.filter
def ru_day_word(n):
    """1 день / 2–4 дня / 5+ дней (11–14 — дней)."""
    try:
        return _ru_plural_form_int(int(n), 'день', 'дня', 'дней')
    except Exception:
        return 'дней'


@register.filter
def ru_plural(n, forms):
    """``{{ n|ru_plural:"друг,друга,друзей" }}`` → the form for n (without n)."""
    one, few, many = (part.strip() for part in str(forms).split(','))
    try:
        return _ru_plural_form_int(int(n), one, few, many)
    except (TypeError, ValueError):
        return many


@register.filter
def ru_player_word(n):
    """1 игрок / 2–4 игрока / 5+ игроков (11–14 — игроков)."""
    try:
        return _ru_plural_form_int(int(n), 'игрок', 'игрока', 'игроков')
    except Exception:
        return 'игроков'


def _en_plural(n, one, many):
    try:
        return one if abs(float(str(n).replace(',', '.'))) == 1 else many
    except (TypeError, ValueError):
        return many


@register.filter
def ui_points_word(points, lang=None):
    """«балл» in Russian, «point» on a page in English: ``{{ n|ui_points_word:ui_lang }}``."""
    if lang == 'en':
        return _en_plural(points, 'point', 'points')
    return ru_points_word(points)


@register.filter
def ui_attempt_word(n, lang=None):
    if lang == 'en':
        return _en_plural(n, 'attempt', 'attempts')
    return ru_attempt_word(n)


@register.filter
def ui_player_word(n, lang=None):
    if lang == 'en':
        return _en_plural(n, 'player', 'players')
    return ru_player_word(n)


@register.simple_tag
def meta_bar_hint_penalty(ai, task, alphabetty_hints=None):
    """Штраф подсказок для meta-bar: у алфавитки — буквенные (−1 каждая)."""
    if getattr(task, 'task_type', None) == 'alphabetty':
        from games.puzzles.alphabetty.play import ALPHABETTY_HINT_PENALTY
        if alphabetty_hints not in (None, ''):
            try:
                return max(0, int(alphabetty_hints)) * ALPHABETTY_HINT_PENALTY
            except (TypeError, ValueError):
                pass
        return ai.get_sum_hint_penalty() if ai else 0
    return ai.get_sum_hint_penalty() if ai else 0


@register.filter
def ru_iz_punkt_word(n):
    """
    Русское склонение для "из N пунктов" (родительный падеж):
    - 1: "пункта"
    - 2-4: "пунктов"
    - 5+: "пунктов"
    (11-14 исключение тоже даёт "пунктов")
    """
    try:
        return _ru_plural_form_int(int(n), 'пункта', 'пунктов', 'пунктов')
    except Exception:
        return 'пунктов'


@register.filter
def get_new_attempt_number(n):
    if not n:
        return 1
    return int(n) + 1


@register.filter
def access_play_without_team(game, team):
    return game.has_access('play_without_team', team=team)


@register.filter
def access_play_with_team(game, team):
    return game.has_access('play_with_team', team=team)


@register.filter
def access_play(game, team):
    return game.has_access('play', team=team)


@register.filter
def access_is_registered(game, team):
    return game.has_access('is_registered', team=team)


@register.filter
def access_register(game, team):
    return game.has_access('register', team=team)


@register.filter
def access_needs_registration(game):
    """Турнир с регистрацией, игра ещё не закончилась (не зависит от команды)."""
    return game.has_access('needs_registration', team=None)


@register.filter
def access_see_results(game, team):
    return game.has_access('see_results', team=team)


@register.filter
def access_see_tournament_results(game, team):
    return game.has_access('see_tournament_results', team=team)


@register.filter
def access_see_answer(game, team):
    return game.has_access('see_answer', team=team)


@register.filter
def access_read_googledoc(game, team):
    return game.has_access('read_googledoc', team=team)


@register.filter
def is_going_now(game):
    return game_is_going_now(game)


@register.filter
def get_not_guessed_tiles(wall, attempts_info):
    return wall.get_not_guessed_tiles(attempts_info)


@register.filter
def get_guessed_tiles(wall, attempts_info):
    return wall.get_guessed_tiles(attempts_info)


@register.filter
def get_show_status(attempt):
    from games.puzzles import get_puzzle
    puzzle = get_puzzle(attempt.task.task_type)
    shower = getattr(puzzle, 'show_status', None) if puzzle is not None else None
    if shower is not None:
        return shower(attempt)
    if attempt.task.task_type in ('default', 'with_tag', 'distribute_to_teams', 'autohint', 'proportions', 'grid-puzzle', 'html_forms'):
        return attempt.status
    raise Exception('Unknown task_type {}'.format(attempt.task.task_type))


def _chain_progress_signature(attempt):
    """Что уже решено после попытки. Подсказки и штраф баллов сюда не входят.

    None — у попытки нет читаемого состояния, и прогресс остаётся на совести баллов.
    """
    task_type = getattr(getattr(attempt, 'task', None), 'task_type', None)
    try:
        state = json.loads(getattr(attempt, 'state', None) or '')
    except (TypeError, ValueError):
        return None
    if not isinstance(state, dict):
        return None
    from games.puzzles import get_puzzle
    puzzle = get_puzzle(task_type)
    signature = getattr(puzzle, 'progress_signature', None) if puzzle is not None else None
    if signature is not None:
        return signature(state)
    return None


def _signature_grew(previous, current):
    """Текущее решённое множество строго шире предыдущего, без потерь."""
    if not previous or not current or previous[0] != current[0]:
        return False
    if previous[0] == 'slots':
        old = dict(previous[1])
        new = dict(current[1])
        if set(old) - set(new):
            return False
        grew = False
        for line, indexes in new.items():
            before = set(old.get(line, ()))
            after = set(indexes)
            if not before <= after:
                return False
            grew = grew or before < after
        return grew
    for before, after in zip(previous[1:], current[1:]):
        before_set = set(before)
        after_set = set(after)
        if not before_set <= after_set:
            return False
        if before_set < after_set:
            return True
    return False


def _chain_progress_ids(items, order):
    """Попытки, которые расширили решённую часть, даже если балл не вырос."""
    from games.puzzles import get_puzzle

    progressed = set()
    seen = {}
    raddle_solved = {}
    for index in order:
        attempt = items[index]
        task = getattr(attempt, 'task', None)
        task_type = getattr(task, 'task_type', None)
        key = (task_type, getattr(task, 'pk', None))
        puzzle = get_puzzle(task_type)
        opener = getattr(puzzle, 'submission_opened', None) if puzzle is not None else None
        if opener is not None:
            opened, solved_now = opener(attempt, raddle_solved.get(key, set()))
            if opened:
                progressed.add(id(attempt))
            if solved_now is not None:
                raddle_solved[key] = solved_now
            continue
        signature = _chain_progress_signature(attempt)
        if signature is None:
            continue
        previous = seen.get(key)
        if previous is None:
            previous = (signature[0],) + tuple(() for _ in signature[1:])
        if _signature_grew(previous, signature):
            progressed.add(id(attempt))
        seen[key] = signature
    return progressed


@register.filter
def attempts_with_status(attempts):
    """
    Помечает попытки для списка: 'ok' / 'partial' / 'wrong' / 'pending'.
    Для цепочечных заданий статус попытки часто описывает всё задание, а не этот ход.
    Ход частично верный, если вырос балл или расширилось решённое множество.
    Подсказка сама по себе множество не расширяет и остаётся неверной.
    """
    from decimal import Decimal

    from games.models import CHAIN_TASK_TYPES

    items = list(attempts or [])
    gained_ids = set()
    order = sorted(range(len(items)), key=lambda i: getattr(items[i], 'time', None) or 0)
    best = Decimal('0')
    for i in order:
        a = items[i]
        if getattr(a.task, 'task_type', None) not in CHAIN_TASK_TYPES:
            continue
        try:
            pts = Decimal(str(a.points or 0))
        except (ArithmeticError, ValueError, TypeError):
            pts = Decimal('0')
        if pts > best:
            gained_ids.add(id(a))
            best = pts
    progress_ids = _chain_progress_ids(items, order)
    from games.puzzles.core.check_runtime import KEEP_GOING_STATE

    result = []
    for a in items:
        is_chain = getattr(a.task, 'task_type', None) in CHAIN_TASK_TYPES
        if a.status == 'Ok':
            mark = 'ok'
        elif a.status == 'Pending':
            # Pending is a review state, not evidence that the submitted
            # chain step was wrong.  Never replace it with a progress verdict.
            mark = 'pending'
        elif is_chain:
            mark = 'partial' if id(a) in gained_ids or id(a) in progress_ids else 'wrong'
        elif a.status == 'Partial':
            mark = 'partial'
        elif a.status == 'Wrong' and a.state == KEEP_GOING_STATE:
            mark = 'keep_going'
        elif a.status == 'Wrong':
            mark = 'wrong'
        else:
            mark = 'pending'
        label = {
            'ok': 'верно',
            'partial': 'частично',
            'keep_going': 'продолжайте',
            'wrong': 'неверно',
            'pending': 'проверяется',
        }[mark]
        result.append({'attempt': a, 'mark': mark, 'label': label})
    return result


@register.filter
def get_diff_points(attempt):
    from games.puzzles import get_puzzle
    puzzle = get_puzzle(attempt.task.task_type)
    points = getattr(puzzle, 'diff_points', None) if puzzle is not None else None
    if points is not None:
        return points(attempt)
    if attempt.task.task_type in ('default', 'with_tag', 'distribute_to_teams', 'autohint', 'proportions', 'grid-puzzle', 'html_forms'):
        return 0
    raise Exception('Unknown task_type {}'.format(attempt.task.task_type))


@register.filter
def get_exptiles(wall_attempts_info, mode):
    wall, attempts_info = wall_attempts_info
    return wall.get_exptiles(attempts_info, mode)


@register.filter
def json_encode(obj):
    return json.dumps(obj)


@register.filter
def get_wall_tile_stop_guessing_class(wall_attempts_info, mode):
    wall, attempts_info = wall_attempts_info
    if wall.guessing_tiles_is_over(attempts_info, mode=mode):
        return 'wall-tile-stop-guessing'
    return ''


@register.filter
def hint_was_taken(attempts_info, hint):
    for hint_attempt in attempts_info.hint_attempts:
        if hint_attempt.hint == hint:
            return True
    return False


@register.filter
def all_not_taken_required_hints(attempts_info, hint):
    already_taken = set([hint_attempt.hint for hint_attempt in attempts_info.hint_attempts])
    res = []
    for required_hint in hint.required_hints.all():
        if required_hint not in already_taken:
            res.append(required_hint)
    if len(res) == 0:
        return False
    if len(res) == 1:
        return 'подсказки {}'.format(res[0].number)
    return 'подсказок {}'.format(
        ', '.join([str(x.number) for x in sorted(res, key=lambda h: h.key_sort())])
    )

@register.filter
def wall_tile_has_image(tile_text):
    return tile_text.startswith('IMAGE_ID=') or tile_text.startswith('image_id=')


@register.filter
def get_wall_tile_image(tile_text, image_manager):
    image_id = tile_text[len('IMAGE_ID='):]
    return image_manager.get_image(image_id)


@register.filter
def wall_tile_has_audio(tile_text):
    return tile_text.startswith('AUDIO_ID=') or tile_text.startswith('audio_id=')


@register.filter
def get_wall_tile_audio(tile_text, audio_manager):
    audio_id = tile_text[len('AUDIO_ID='):]
    return audio_manager.get_audio(audio_id)


@register.filter
def wall_tile_has_link(tile_text):
    parts = sorted(tile_text.split('&'))
    if len(parts) != 2:
        return False
    return (parts[0].startswith('ID=') or parts[0].startswith('id=')) or \
           (parts[1].startswith('LINK=') or parts[1].startswith('link=')) 


@register.filter
def get_wall_tile_link_html(tile_text):
    parts = sorted(tile_text.split('&'))
    link = parts[1][len('LINK='):]
    element_id = parts[0][len('ID='):]
    return f'<a href="{link}" style="text-decoration: underline blue;color: blue !important;font-size: 30px;line-height:80px;">{element_id}</a>'


def _game_image_url(game):
    return game.image.url if game.image else ''


@register.simple_tag
def distribute_text_to_team_tag(task, team, game=None):
    data = json.loads(task.text)
    g = game or GameTaskGroup.resolve_game_for_task(task)
    team_number = None
    # Missing template variables (e.g. anon user → no profile) resolve to '' — not None.
    reg_fn = getattr(team, 'get_team_reg_number', None)
    if g is not None and callable(reg_fn):
        team_number = reg_fn(g)
    if team_number is None:
        distr_text = 'Увидеть уникальную раздатку могут только зарегистрированные во время игры команды.'
    elif team_number > len(data['list']):
        distr_text = 'Похоже, зарегистрировалось слишком много команд, и вам ничего не досталось. Напишите про это в чат участников, постараемся исправить.'
    else:
        distr_text = data['list'][team_number]

    return '{}<br>\n{}'.format(
        data['text'],
        distr_text
    )


@register.filter
def word_salad_theme(theme):
    """Theme for the salad widget: strip a stored «Тема:» so the label is not doubled."""
    from games.puzzles.salad.rules import theme_from_text
    return theme_from_text(theme)


@register.filter
def get_available_referents(game, team):
    referents = []
    game_registrations = Registration.objects.filter(game=game)
    for r in game_registrations:
        if r.team.referer == team:
            referent = r.team
            referent_registrations = Registration.objects.filter(team=team, with_referent=referent)
            if len(referent_registrations) < 3:
                referents.append(referent)
    return referents


@register.simple_tag
def simple_daily_share(game, task, ai, tg_number, share_host, share_path=''):
    """«Ваш результат» для адвента, криптиков и порошков, строки как у Алфавитки.

    🔑 Криптик №14, 🔄 попытки, 💡 подсказки (только взятые), ⏱️ время, 🔗 ссылка.
    ``share_path`` — номерной адрес задания из Бездны (tg_number «b-7»): «Криптик №Б-7».
    """
    from games.daily.catalog.simple_daily import is_simple_daily_game
    from games.puzzles.alphabetty.play import format_hints_label, ru_attempt_word
    from games.task_group.titles import edition_game_title

    game_id = getattr(game, 'id', None)
    if not is_simple_daily_game(game_id) or ai is None or not ai.is_solved():
        return None
    abyss_number = re.match(r'^b-([1-9][0-9]*)$', str(tg_number or '')) if share_path else None
    if abyss_number is None and (not tg_number or not str(tg_number).isdigit()):
        return None
    shown_number = 'Б-{}'.format(abyss_number.group(1)) if abyss_number else tg_number
    link_path = share_path.rstrip('/') if abyss_number else '/{}/{}'.format(game_id, tg_number)
    from games.daily.timing import elapsed_label_for_complete_attempts
    from games.sections.hub import SECTION_HUB_META

    meta = SECTION_HUB_META.get(game_id) or {}
    from games.daily.timing.statistics import single_answer_attempt_count

    attempts = list(ai.attempts or [])
    attempt_count = single_answer_attempt_count(attempts) or 0
    try:
        elapsed = elapsed_label_for_complete_attempts(attempts, game=game, task=task)
    except Exception:
        elapsed = ''
    if elapsed in ('0:00', '00:00'):
        elapsed = ''
    from games.site.ui_copy import LANG_EN, ui_lang_for_game

    english = ui_lang_for_game(game_id) == LANG_EN
    lines = []
    if attempt_count:
        if english:
            lines.append('🔄 {} {}'.format(attempt_count, 'attempt' if attempt_count == 1 else 'attempts'))
        else:
            lines.append('🔄 {} {}'.format(attempt_count, ru_attempt_word(attempt_count)))
    from games.gameplay.give_up import gave_up, taken_hint_numbers

    hint_total = len(task.get_hints()) if task is not None else 0
    taken = len(taken_hint_numbers(ai)) if hint_total else 0
    if taken:
        if english:
            lines.append('{} {} {}'.format('💡' * taken, taken, 'hint used' if taken == 1 else 'hints used'))
        else:
            lines.append(format_hints_label(taken))
    if gave_up(ai):
        lines.append('🏳️ Gave up' if english else '🏳️ Пришлось сдаться')
    if elapsed:
        lines.append('⏱️ {}'.format(elapsed))
    share = {
        'emoji': meta.get('icon') or '',
        'title': '{} {}{}'.format(edition_game_title(game), '#' if english else '№', shown_number),
        'lines': lines,
        'link': '{}{}'.format(share_host or 'interoves.com', link_path),
        'card_json': _simple_daily_share_card_json(
            game, task, attempts, shown_number, share_host,
            attempt_count=attempt_count, hints=taken, hint_total=hint_total, gave_up=gave_up(ai),
            play_path=link_path.lstrip('/'), scheduled=abyss_number is None,
        ),
    }
    return share


def _simple_daily_share_card_json(game, task, attempts, tg_number, share_host, *,
                                  attempt_count, hints, hint_total, gave_up=False,
                                  play_path=None, scheduled=True):
    """Картинка «Ваш результат»: у криптика загадка и пустые клетки, у порошка
    три строки и два слога вместо четвёртой, у адвента попытки.

    ``scheduled`` False — задание вне расписания (Бездна): без даты выпуска.
    """
    from games.daily.catalog.cryptic import task_enumeration
    from games.daily.page.share.card import (
        build_advent_share_payload,
        build_cryptic_share_payload,
        dumps_payload,
        elapsed_seconds_for,
        publish_date_for,
    )
    from games.task_group.titles import edition_game_title

    try:
        first = attempts[0] if attempts else None
        tags = getattr(task, 'tags', None) or {}
        common = {
            'number': tg_number,
            'date_value': publish_date_for(game, int(tg_number)) if scheduled else None,
            'elapsed_seconds': elapsed_seconds_for(
                game=game, task=task, user=getattr(first, 'user', None),
                anon_key=getattr(first, 'anon_key', None), attempts=attempts,
            ),
            'attempts': attempt_count,
            'author': str(tags.get('author') or ''),
            'brand_host': share_host or 'interoves.com',
            'play_path': play_path or '{}/{}'.format(game.id, tg_number),
        }
        if game.id == 'poroshki':
            from games.daily.catalog.poroshki import author_byline, shown_lines, task_lines
            from games.daily.page.share.card import build_poroshki_share_payload

            payload = build_poroshki_share_payload(
                hints=hints,
                hint_total=hint_total,
                gave_up=gave_up,
                lines=shown_lines(task_lines(task), task.answer),
                **{**common, 'author': author_byline(task)['name']},
            )
        elif game.id == 'cryptic':
            payload = build_cryptic_share_payload(
                hints=hints,
                hint_total=hint_total,
                gave_up=gave_up,
                clue=str(tags.get('cryptic_clue') or ''),
                enumeration=task_enumeration(task),
                **common,
            )
        else:
            from games.site.ui_copy import ui_lang_for_game

            payload = build_advent_share_payload(
                title=edition_game_title(game), hints=hints, gave_up=gave_up,
                locale=ui_lang_for_game(game), **common,
            )
    except Exception:
        # The text result still shows; only the picture button is gone.
        import logging
        logging.getLogger('application').exception(
            'simple_daily_share_card_failed game=%s number=%s', getattr(game, 'id', ''), tg_number,
        )
        return ''
    return dumps_payload(payload)


@register.simple_tag
def bulb_hints(game, task, ai):
    """Подсказки 💡 у «Проверить» до решения (games.daily.bulb_hints), или None."""
    from games.daily.bulb_hints import bulb_hints_state

    return bulb_hints_state(game, task, ai)


@register.filter
def has_bulb_hints(game):
    """Подсказки игры идут 💡 у «Проверить», а не списком, как в Десяточке."""
    from games.daily.bulb_hints import has_bulb_hints as _has

    return _has(game)


@register.filter
def has_another_edition(game):
    """Новичку после выпуска есть какой ещё бесплатный открыть (/<игра>/first/)."""
    from games.daily.entry import has_another_edition as _has

    return _has(game)


@register.filter
def single_answer_game(game):
    """Ежедневная игра с одним заданием и одним ответом (адвент, Криптики…)."""
    from games.daily.catalog.simple_daily import is_simple_daily_game

    # A Game, or a dict with its id where templates are rendered on their own.
    game_id = game.get('id') if isinstance(game, dict) else getattr(game, 'id', None)
    return is_simple_daily_game(game_id)


@register.filter
def answer_suggestions_game(game):
    """После решения игрок может предложить свой ответ (реестр: ``answer_suggestions``)."""
    from games.daily.registry import get_daily_game

    game_id = game.get('id') if isinstance(game, dict) else getattr(game, 'id', None)
    definition = get_daily_game(game_id)
    return bool(definition is not None and definition.answer_suggestions)


@register.filter
def without_give_up(hint_numbers):
    """Номера подсказок в ячейке результатов без служебной «сдаться» (её показывает 🏳️).

    Открытые буквы ответа идут одной записью: «А» или «А×3».
    """
    from games.gameplay.give_up import GIVE_UP_HINT_NUMBER
    from games.gameplay.letter_hints import is_letter_number

    numbers = [number for number in hint_numbers or () if str(number) != GIVE_UP_HINT_NUMBER]
    shown = [number for number in numbers if not is_letter_number(number)]
    letters = len(numbers) - len(shown)
    if letters:
        shown.append('А' if letters == 1 else 'А×{}'.format(letters))
    return shown


@register.filter
def has_give_up(hint_numbers):
    from games.gameplay.give_up import GIVE_UP_HINT_NUMBER

    return any(str(number) == GIVE_UP_HINT_NUMBER for number in hint_numbers or ())


@register.simple_tag
def give_up_button(game, task, ai):
    """Штраф за «Сдаться» (стоимость задания) или None, если кнопки нет."""
    from games.gameplay.give_up import can_give_up

    if not can_give_up(game, task, ai):
        return None
    return {'penalty': task.get_points() or 0}


@register.simple_tag
def cryptic_explanation(task=None, clue='', answer='', markup='', formula=''):
    """Разбор криптика: из ``task.tags`` или из явных строк (примеры в правилах)."""
    from django.utils.safestring import mark_safe

    from games.puzzles.cryptic.explain import explanation_html

    if task is not None:
        tags = getattr(task, 'tags', None) or {}
        clue = tags.get('cryptic_clue') or ''
        answer = getattr(task, 'answer', '') or ''
        markup = tags.get('cryptic_markup') or ''
        formula = tags.get('cryptic_formula') or ''
    return mark_safe(explanation_html(clue=clue, answer=answer, markup=markup, formula=formula))
