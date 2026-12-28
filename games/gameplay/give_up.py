"""«Сдаться» в адвент-календаре и криптиках.

Когда все подсказки дня взяты (у дня без подсказок — сразу), а ответа нет, игрок может сдаться: за это
снимается вся стоимость задания, и от его имени отправляется авторский ответ,
как ответ по 💡💡 в Лесенке. Задание считается решённым на 0 баллов, ответ
и разбор открываются, следующие дни не ждут.

Штраф — служебная подсказка задания (``Hint`` с ``desc=give_up``): так он
идёт через тот же учёт подсказок, что и остальные штрафы, в результаты,
проекции дня и снимки, и не пропадает при перепроверке попыток. Игроку и
редактору консоли эта подсказка не показывается (``Task.get_hints``).
"""

from __future__ import annotations

GIVE_UP_DESC = 'give_up'
# Число, потому что номер подсказки проверяется валидатором; последний по порядку.
GIVE_UP_HINT_NUMBER = '999'


def is_give_up_hint(hint) -> bool:
    return (getattr(hint, 'desc', None) or '') == GIVE_UP_DESC


def taken_hint_numbers(ai) -> list[str]:
    """Номера взятых игроком подсказок без «сдаться»."""
    if ai is None:
        return []
    return [number for number in ai.get_hint_numbers() if number != GIVE_UP_HINT_NUMBER]


def gave_up(ai) -> bool:
    return ai is not None and GIVE_UP_HINT_NUMBER in ai.get_hint_numbers()


def can_give_up(game, task, ai) -> bool:
    """Кнопка «Сдаться»: все подсказки дня взяты (у дня без подсказок — сразу), ответа нет.

    Буквы ответа (``games.gameplay.letter_hints``) покупать для этого не нужно.
    """
    from games.daily.catalog.simple_daily import is_simple_daily_game
    from games.gameplay.letter_hints import is_letter_hint

    if not is_simple_daily_game(getattr(game, 'id', None)) or task is None:
        return False
    if ai is not None and ai.is_solved():
        return False
    hints = [hint for hint in task.get_hints() if not is_letter_hint(hint)]
    taken = set(taken_hint_numbers(ai))
    return all(hint.number in taken for hint in hints)


def author_answer(task) -> str:
    """Ответ, который засчитает чекер: первый принимаемый у адвента, иначе ответ задания."""
    if getattr(task, 'checker_id', None) == 'puzzlehunt':
        for line in str(task.checker_data or '').replace('\r', '').split('\n'):
            line = line.strip()
            if line and not line.startswith('?'):
                return line
    return str(task.answer or '').strip()


def give_up_hint(task):
    """Служебная подсказка-штраф задания; штраф — текущая стоимость задания."""
    from games.models import Hint

    penalty = task.get_points() or 0
    hint = Hint.objects.filter(task=task, desc=GIVE_UP_DESC).first()
    if hint is None:
        return Hint.objects.create(
            task=task, number=GIVE_UP_HINT_NUMBER, desc=GIVE_UP_DESC, text='',
            points_penalty=penalty,
        )
    if hint.points_penalty != penalty:
        hint.points_penalty = penalty
        hint.save(update_fields=['points_penalty'])
    return hint


def is_give_up_attempt(attempt) -> bool:
    """Попытка, которую отправила «Сдаться»: первая у игрока после взятия штрафа.

    Перепроверка (``games.ops.workers.jobs.recheck.recheck``) подставляет в неё
    текущий авторский ответ: исправленный в консоли ответ не делает сдачу
    нерешённой, а штраф остаётся.
    """
    from games.models import Attempt, HintAttempt

    if attempt.task_id is None or attempt.time is None:
        return False
    actor = {'team_id': attempt.team_id, 'user_id': attempt.user_id, 'anon_key': attempt.anon_key}
    taken = (
        HintAttempt.objects.filter(
            hint__task_id=attempt.task_id, hint__desc=GIVE_UP_DESC, is_real_request=True,
            replay_slot_id=attempt.replay_slot_id, **actor,
        )
        .order_by('time')
        .values_list('time', flat=True)
        .first()
    )
    if taken is None or attempt.time < taken:
        return False
    first = (
        Attempt.manager.filter(
            task_id=attempt.task_id, game_id=attempt.game_id, replay_slot_id=attempt.replay_slot_id,
            time__gte=taken, **actor,
        )
        .order_by('time', 'pk')
        .values_list('pk', flat=True)
        .first()
    )
    return first == attempt.pk
