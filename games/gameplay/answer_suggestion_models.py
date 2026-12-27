"""Другие ответы, которые предлагают игроки (Порошки: своя концовка).

Одна строка на вариант ответа задания (по ключу проверки), голоса игроков —
в ``AnswerSuggestionVote``. Решает админ кнопками в админ-чате Telegram:
принять (вариант становится правильным ответом), «почти» (игрок увидит
«Продолжайте!») или отклонить.
"""

from django.conf import settings
from django.db import models


class AnswerSuggestion(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_ALMOST = 'almost'
    STATUS_REJECTED = 'rejected'
    STATUS_VARIANTS = (
        (STATUS_PENDING, 'Ждёт решения'),
        (STATUS_ACCEPTED, 'Принят'),
        (STATUS_ALMOST, 'Почти'),
        (STATUS_REJECTED, 'Отклонён'),
    )

    id = models.AutoField(primary_key=True)
    task = models.ForeignKey('games.Task', related_name='answer_suggestions', on_delete=models.CASCADE)
    # Как написал первый предложивший; ``key`` — по нему ответы сравнивает проверка.
    text = models.CharField(max_length=100)
    key = models.CharField(max_length=100)
    status = models.CharField(max_length=16, choices=STATUS_VARIANTS, default=STATUS_PENDING, db_index=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name='decided_answer_suggestions',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
    )
    decided_at = models.DateTimeField(blank=True, null=True)
    page_path = models.CharField(max_length=300, blank=True, default='')
    admin_message_id = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'games'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['task', 'key', 'status'], name='games_asug_task_key_status')]
        verbose_name = 'предложенный ответ'
        verbose_name_plural = 'предложенные ответы'

    def __str__(self):
        return 'AnswerSuggestion #{} [{}] {} → task {}'.format(self.pk, self.status, self.text, self.task_id)


class AnswerSuggestionVote(models.Model):
    """Один игрок предложил этот вариант (и, может быть, объяснил почему)."""

    id = models.AutoField(primary_key=True)
    suggestion = models.ForeignKey(AnswerSuggestion, related_name='votes', on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name='answer_suggestion_votes',
        blank=True,
        null=True,
        on_delete=models.CASCADE,
    )
    anon_key = models.CharField(max_length=64, blank=True, null=True, db_index=True)
    comment = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'games'
        ordering = ['created_at', 'id']
