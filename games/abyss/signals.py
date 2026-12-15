"""Бездна слушает жалобы и решения: придержать задание, поздравить автора, пересчитать сложность."""

from __future__ import annotations

import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

# Telegram's receivers connect first: a bug report's message goes out before «пока не в списках».
import games.ops.telegram.signals  # noqa: F401
from games.models import BugReport, PlayerCompletedGame, PlayerStartedGame

logger = logging.getLogger('application')


@receiver(post_save, sender=BugReport, dispatch_uid='abyss-complaint')
def abyss_complaint(sender, instance, created, **kwargs):
    if not created or instance.report_type == BugReport.REPORT_TYPE_CENSORLY_WORD_MATCH:
        return
    report_id = instance.pk

    def run():
        from games.abyss.service import complaint_filed

        try:
            report = BugReport.objects.select_related('task').filter(pk=report_id).first()
            if report is not None:
                complaint_filed(report)
        except Exception:
            logger.exception('event=abyss_complaint_failed report=%s', report_id)

    transaction.on_commit(run)


def _mark_difficulty_dirty(task_group_id) -> None:
    def run():
        from games.abyss.difficulty import mark_dirty

        try:
            mark_dirty(task_group_id)
        except Exception:
            logger.exception('event=abyss_difficulty_mark_failed task_group=%s', task_group_id)

    transaction.on_commit(run)


@receiver(post_save, sender=PlayerStartedGame, dispatch_uid='abyss-start')
def abyss_start(sender, instance, created, **kwargs):
    if created:
        _mark_difficulty_dirty(instance.task_group_id)


@receiver(post_save, sender=PlayerCompletedGame, dispatch_uid='abyss-solve')
def abyss_solve(sender, instance, created, **kwargs):
    if created:
        _mark_difficulty_dirty(instance.task_group_id)
    if not created or instance.result == PlayerCompletedGame.RESULT_FAILED:
        return
    task_group_id, user_id = instance.task_group_id, instance.user_id

    def run():
        from games.abyss.milestones import solve_recorded

        try:
            solve_recorded(task_group_id, user_id)
        except Exception:
            logger.exception('event=abyss_solve_milestone_failed task_group=%s', task_group_id)

    transaction.on_commit(run)
