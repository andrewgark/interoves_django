from dataclasses import dataclass
from types import SimpleNamespace
from typing import Dict, Iterable, Optional, Set, Tuple

from games.models import Attempt, HintAttempt, Task
from games.results.util import better_status

EPS = 1e-9


@dataclass(frozen=True)
class Actor:
    """
    Single actor bucket for attempts/hints.
    Exactly one of (team_id, user_id, anon_key) must be set.
    """

    team_id: Optional[str] = None
    user_id: Optional[int] = None
    anon_key: Optional[str] = None

    def filter_kwargs(self) -> Dict:
        if self.team_id is not None:
            return {"team_id": self.team_id, "user__isnull": True, "anon_key__isnull": True}
        if self.user_id is not None:
            return {"user_id": self.user_id, "team__isnull": True, "anon_key__isnull": True}
        if self.anon_key is not None:
            return {"anon_key": self.anon_key, "team__isnull": True, "user__isnull": True}
        raise ValueError("Actor: pass team_id, user_id, or anon_key")


def task_effective_max_points(task: Task) -> float:
    try:
        return float(task.get_results_max_points())
    except Exception:
        try:
            return float(task.get_points())
        except Exception:
            return 0.0


def _best_attempt(attempts: Iterable[Attempt]) -> Optional[Attempt]:
    best = None
    for a in attempts or []:
        if best is None:
            best = a
            continue
        if (a.points or 0) > (best.points or 0):
            best = a
            continue
        if (a.points or 0) == (best.points or 0) and better_status(a.status, best.status):
            best = a
    return best


def _sum_hint_penalty(hint_attempts: Iterable[HintAttempt]) -> float:
    from games.puzzles.raddle import RaddlePuzzle
    total = 0.0
    for ha in hint_attempts or []:
        try:
            if not getattr(ha, "is_real_request", False):
                continue
            hint = getattr(ha, "hint", None)
            if hint is None:
                continue
            if RaddlePuzzle.skips_hint_penalty(hint):
                continue
            total += float(getattr(hint, "points_penalty", 0) or 0)
        except Exception:
            continue
    return max(0.0, total)


def actor_task_result_points(
    *,
    task: Task,
    actor: Actor,
    mode: str = "general",
    game=None,
    include_other_games: bool = False,
) -> Tuple[float, bool]:
    """
    Returns (result_points, has_attempts_or_hints).

    - result_points = max(0, best_attempt.points - sum_hint_penalty)
    - best_attempt is chosen by max(points), then by better_status

    game is used for tournament-mode filtering and for scoping attempts/hints unless include_other_games=True.
    """
    task_ids = [task.id] if task and task.id else []
    out = bulk_actor_task_result_points(
        task_ids=task_ids,
        actor=actor,
        mode=mode,
        game=game,
        include_other_games=include_other_games,
    )
    if not task_ids:
        return 0.0, False
    pts, has_any, _status = out.get(task.id, (0.0, False, None))
    return pts, has_any


def bulk_actor_task_result_points(
    *,
    task_ids: Iterable[int],
    actor: Actor,
    mode: str = "general",
    game=None,
    include_other_games: bool = False,
) -> Dict[int, Tuple[float, bool, Optional[str]]]:
    """
    Bulk compute per-task result points for one actor.

    Returns: {task_id: (result_points, has_attempts_or_hints, best_status)}.
    """
    task_ids = [int(tid) for tid in (task_ids or []) if tid is not None]
    if not task_ids:
        return {}

    if mode == "general":
        return _bulk_actor_task_result_points_sql(
            task_ids=task_ids,
            actor=actor,
            game=game,
            include_other_games=include_other_games,
        )

    return _bulk_actor_task_result_points_orm(
        task_ids=task_ids,
        actor=actor,
        mode=mode,
        game=game,
        include_other_games=include_other_games,
    )


def _bulk_actor_task_result_points_sql(
    *,
    task_ids: list,
    actor: Actor,
    game=None,
    include_other_games: bool = False,
) -> Dict[int, Tuple[float, bool, Optional[str]]]:
    """Best-attempt + hint penalty for one actor (general mode).

    This path is intentionally actor-scoped.  Reading the matching attempt
    rows ordered by task and best-attempt precedence is cheaper than asking
    MySQL to build a window-function derived table for every task partition.
    """
    from django.db.models import Case, F, IntegerField, Value, When

    from games.puzzles.raddle import RaddlePuzzle

    att_qs = Attempt.manager.filter(
        task_id__in=task_ids, skip=False, replay_slot__isnull=True,
    ).filter(**actor.filter_kwargs())
    if (game is not None) and (not include_other_games):
        att_qs = att_qs.filter(game=game)

    status_rank = Case(
        When(status='Ok', then=Value(3)),
        When(status='Partial', then=Value(2)),
        When(status='Pending', then=Value(1)),
        When(status='Wrong', then=Value(0)),
        default=Value(-1),
        output_field=IntegerField(),
    )
    best_rows = (
        att_qs.annotate(
            status_rank=status_rank,
        )
        .order_by(
            'task_id',
            F('points').desc(),
            F('status_rank').desc(),
            'time',
            'pk',
        )
        .values('task_id', 'points', 'status')
    )
    best_by = {}
    for row in best_rows:
        # The ordering makes the first row per task the same best attempt that
        # the previous ROW_NUMBER() query selected.
        best_by.setdefault(row['task_id'], row)
    has_attempt_tasks = set(best_by)

    hint_rows = list(
        HintAttempt.objects.filter(
            hint__task_id__in=task_ids, is_real_request=True,
            replay_slot__isnull=True,
        )
        .filter(**actor.filter_kwargs())
        .values('hint__task_id', 'hint__desc', 'hint__points_penalty')
    )
    penalties: Dict[int, float] = {tid: 0.0 for tid in task_ids}
    has_hint_tasks: Set[int] = set()
    for hr in hint_rows:
        tid = hr['hint__task_id']
        if tid not in penalties:
            continue
        has_hint_tasks.add(tid)
        if RaddlePuzzle.skips_hint_penalty(SimpleNamespace(desc=hr['hint__desc'])):
            continue
        try:
            penalties[tid] += float(hr['hint__points_penalty'] or 0)
        except (TypeError, ValueError):
            pass

    result: Dict[int, Tuple[float, bool, Optional[str]]] = {}
    for tid in task_ids:
        best = best_by.get(tid)
        best_points = float(best['points'] or 0) if best else 0.0
        best_status = best['status'] if best else None
        penalty = penalties.get(tid, 0.0)
        pts = max(0.0, best_points - penalty)
        has_any = (tid in has_attempt_tasks) or (tid in has_hint_tasks)
        result[tid] = (pts, has_any, best_status)
    return result


def _bulk_actor_task_result_points_orm(
    *,
    task_ids: list,
    actor: Actor,
    mode: str = "general",
    game=None,
    include_other_games: bool = False,
) -> Dict[int, Tuple[float, bool, Optional[str]]]:
    # Attempts
    att_qs = Attempt.manager.filter(
        task_id__in=task_ids, skip=False, replay_slot__isnull=True,
    ).filter(**actor.filter_kwargs())
    if (game is not None) and (not include_other_games):
        att_qs = att_qs.filter(game=game)
    att_qs = att_qs.select_related("task", "game").order_by("time")
    attempts = list(att_qs)

    # Hint attempts
    hint_qs = (
        HintAttempt.objects.filter(
            hint__task_id__in=task_ids, replay_slot__isnull=True,
        )
        .filter(**actor.filter_kwargs())
        .select_related("hint", "hint__task")
        .order_by("time")
    )
    hint_attempts = list(hint_qs)

    if mode == "tournament":
        from games.models import Attempt as AttemptModel

        attempts = AttemptModel.manager.filter_attempts_with_mode(attempts, mode, hint_game=game)
        attempts = list(attempts)
        hint_attempts = AttemptModel.manager.filter_attempts_with_mode(
            hint_attempts, mode, is_hint_attempts=True, hint_game=game
        )
        hint_attempts = list(hint_attempts)

    task_to_attempts: Dict[int, list] = {tid: [] for tid in task_ids}
    for a in attempts:
        if a.task_id in task_to_attempts:
            task_to_attempts[a.task_id].append(a)

    task_to_hints: Dict[int, list] = {tid: [] for tid in task_ids}
    for ha in hint_attempts:
        tid = getattr(getattr(ha, "hint", None), "task_id", None)
        if tid in task_to_hints:
            task_to_hints[tid].append(ha)

    result: Dict[int, Tuple[float, bool, Optional[str]]] = {}
    for tid in task_ids:
        att = task_to_attempts.get(tid, [])
        hints = task_to_hints.get(tid, [])
        best = _best_attempt(att)
        best_points = float(getattr(best, "points", 0) or 0) if best is not None else 0.0
        best_status = getattr(best, "status", None) if best is not None else None
        penalty = _sum_hint_penalty(hints)
        pts = max(0.0, best_points - penalty)
        has_any = bool(att) or bool(hints)
        result[tid] = (pts, has_any, best_status)
    return result


def bulk_actor_task_progress(
    *,
    tasks: Iterable[Task],
    actor: Actor,
    mode: str = "general",
    game=None,
    include_other_games: bool = False,
) -> Tuple[Set[int], Dict[int, Tuple[float, bool, Optional[str]]]]:
    """Bulk-compute both solved task ids and scored progress for one actor."""
    tasks = list(tasks or [])
    if not tasks:
        return set(), {}
    task_ids = [t.id for t in tasks if t and t.id]
    pts_map = None
    if mode == "general" and include_other_games:
        from games.daily.projection import load_actor_task_result_points

        pts_map = load_actor_task_result_points(game, tasks, actor)
    if pts_map is None:
        pts_map = bulk_actor_task_result_points(
            task_ids=task_ids,
            actor=actor,
            mode=mode,
            game=game,
            include_other_games=include_other_games,
        )
    from games.daily.registry import MECHANICS_SINGLE_ANSWER, get_daily_game

    definition = get_daily_game(getattr(game, "id", None))
    single_answer = definition is not None and definition.mechanics == MECHANICS_SINGLE_ANSWER
    solved: Set[int] = set()
    for t in tasks:
        pts, _has_any, best_status = pts_map.get(t.id, (0.0, False, None))
        # Raddle: «решено» = все слова закрыты (status Ok), даже если очки < max
        # из‑за подсказок (🟨/🟥). Иначе на странице секции пропадают квадраты и зелёная подсветка.
        # Адвент и криптики так же: ответ принят — день решён, даже с подсказками
        # или после «Сдаться» на 0 баллов (games.gameplay.give_up).
        if best_status == "Ok" and (single_answer or getattr(t, "task_type", None) == "raddle"):
            solved.add(t.id)
            continue
        # get_results_max_points() parses replacements_lines text (~60ms/task on prod).
        # Skip when the actor has no scored progress on this task.
        if pts <= EPS:
            continue
        mp = task_effective_max_points(t)
        if mp > 0 and pts >= mp - EPS:
            solved.add(t.id)
    return solved, pts_map


def bulk_actor_solved_task_ids(
    *,
    tasks: Iterable[Task],
    actor: Actor,
    mode: str = "general",
    game=None,
    include_other_games: bool = False,
) -> Set[int]:
    solved, _pts_map = bulk_actor_task_progress(
        tasks=tasks,
        actor=actor,
        mode=mode,
        game=game,
        include_other_games=include_other_games,
    )
    return solved
