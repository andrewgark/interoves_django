"""Порошок, предложенный игроком: черновик → на проверке → принят.

Устроен как предложение Криптика (games.puzzles.cryptic.models): у черновика
нет задания, решать его можно по ссылке ``/poroshki/<share_hash>/``, принятый
встаёт в конец расписания с тем же ``share_hash``, а выложенный в Бездну
получает своё задание (``task_group``) без места в расписании.
"""

from django.conf import settings
from django.db import models


class PoroshokOffer(models.Model):
    STATUS_DRAFT = 'draft'
    STATUS_SENT = 'sent'
    STATUS_ACCEPTED = 'accepted'
    STATUS_ABYSS = 'abyss'
    STATUS_VARIANTS = (
        (STATUS_DRAFT, 'Черновик'),
        (STATUS_SENT, 'На проверке'),
        (STATUS_ACCEPTED, 'Принят'),
        (STATUS_ABYSS, 'В Бездне'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='poroshok_offers', on_delete=models.CASCADE,
    )
    status = models.CharField(max_length=16, choices=STATUS_VARIANTS, default=STATUS_DRAFT, db_index=True)
    share_hash = models.CharField(max_length=32, unique=True, db_index=True)
    lines = models.TextField(blank=True, default='', verbose_name='первые три строки')
    answer = models.CharField(max_length=128, blank=True, default='', verbose_name='последняя строка')
    answers = models.TextField(blank=True, default='', verbose_name='другие правильные ответы')
    syllable_check = models.BooleanField(default=True, verbose_name='проверять, что в ответе два слога')
    comment = models.TextField(blank=True, default='', verbose_name='комментарий для редакторов')
    admin_note = models.TextField(blank=True, default='', verbose_name='заметка редактора при возврате')
    accepted_link = models.ForeignKey(
        'games.GameTaskGroup', related_name='accepted_poroshok_offers',
        blank=True, null=True, on_delete=models.SET_NULL,
    )
    # Задание для Бездны: создаётся при первой публикации, при следующих обновляется.
    task_group = models.ForeignKey(
        'games.TaskGroup', related_name='abyss_poroshok_offers',
        blank=True, null=True, on_delete=models.SET_NULL,
    )
    # Кто из редакторов принял или вернул на доработку последним.
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='reviewed_poroshok_offers',
        blank=True, null=True, on_delete=models.SET_NULL,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    sent_at = models.DateTimeField(blank=True, null=True)
    # Сообщение о нём в админ-чате: его кнопки гаснут, когда автор отзывает предложение.
    admin_message_id = models.BigIntegerField(blank=True, null=True)
    accepted_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        app_label = 'games'
        ordering = ['-updated_at']
        verbose_name = 'предложение порошка'
        verbose_name_plural = 'предложения порошков'

    def __str__(self):
        return 'PoroshokOffer #{} [{}] {}'.format(self.pk, self.status, self.answer or self.user_id)

    @property
    def status_label(self):
        if self.status == self.STATUS_DRAFT and self.sent_at:
            return 'На доработке'
        return dict(self.STATUS_VARIANTS).get(self.status, self.status)

    @property
    def poem_lines(self) -> list[str]:
        from games.daily.catalog.poroshki import split_lines

        return split_lines(self.lines)

    def can_author_edit(self) -> bool:
        return self.status == self.STATUS_DRAFT

    def play_url(self) -> str:
        return '/poroshki/{}/'.format(self.share_hash)
