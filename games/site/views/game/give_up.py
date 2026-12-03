"""POST /give_up/<task_id>/: «Сдаться» в адвенте и криптиках (``games.gameplay.give_up``).

Сначала берётся служебная подсказка-штраф, потом от имени игрока уходит
авторский ответ обычной попыткой, как ответ по 💡💡 в Лесенке. Ответ
такой же, как у ``/send_attempt/``: страница перерисует карточку.
"""

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from games.gameplay.give_up import author_answer, can_give_up, give_up_hint
from games.gameplay.hints import create_hint_attempt
from games.gameplay.moves import REPLAY_REQUIRED, MoveContext, MoveInput, official_game_completed, submit_move
from games.models import Attempt
from games.site.http.exceptions import (
    DuplicateAttemptException,
    InvalidFormException,
    NoGameAccessException,
    NotAllRequiredHintsTakenException,
    TooManyAttemptsException,
)
from games.site.http.request_util import (
    get_public_task_or_404,
    is_browser_form_submission,
    redirect_after_browser_submission,
)
from games.site.session.gameplay_context import context_error_response
from games.site.views.game.attempt import _move_response
from games.site.views.game.context import resolve_move_context, submitter_profile


def process_give_up(request, task_id):
    task = get_public_task_or_404(task_id)
    ctx = resolve_move_context(request, task)
    if not isinstance(ctx, MoveContext):
        return ctx
    info = Attempt.manager.get_attempts_info(
        ctx.team, task, user=ctx.user, anon_key=ctx.anon_key, game=ctx.game,
        replay_slot=ctx.replay_slot,
    )
    if not can_give_up(ctx.game, task, info):
        return {'status': 'give_up_unavailable'}
    answer = author_answer(task)
    if not answer:
        return {'status': 'give_up_unavailable'}
    if ctx.replay_slot is None and official_game_completed(ctx):
        return dict(REPLAY_REQUIRED)

    profile = submitter_profile(request)
    try:
        create_hint_attempt(
            give_up_hint(task), team=ctx.team, user=ctx.user, anon_key=ctx.anon_key,
            game=ctx.game, replay_slot=ctx.replay_slot, requested_by_profile=profile,
        )
    except DuplicateAttemptException:
        # Штраф уже взят, а ответ не дошёл (обрыв связи): отправляем ответ снова.
        pass

    move = MoveInput(text=answer)
    outcome = submit_move(ctx, move, submitter_profile=profile, observer=request)
    if outcome.kind == 'replay_required':
        return dict(REPLAY_REQUIRED)
    result = {'status': 'ok', 'task_id': task.id}
    effects = outcome.effects
    if effects is not None:
        if effects.daily_timing:
            result['daily_timing'] = effects.daily_timing
        if effects.analytics_events:
            result['analytics_events'] = effects.analytics_events
    return _move_response(request, result, outcome, move)


@require_POST
def give_up(request, task_id):
    try:
        response = process_give_up(request, task_id)
    except DuplicateAttemptException:
        response = {'status': 'duplicate', 'task_id': task_id}
    except (NotAllRequiredHintsTakenException, TooManyAttemptsException):
        response = {'status': 'give_up_unavailable'}
    except InvalidFormException:
        response = {'status': 'invalid_form'}
    except NoGameAccessException:
        response = {'status': 'no_access'}
    context_response = context_error_response(response)
    if context_response is not None:
        if is_browser_form_submission(request):
            return redirect_after_browser_submission(request)
        return context_response
    if is_browser_form_submission(request):
        return redirect_after_browser_submission(request)
    return JsonResponse(response)
