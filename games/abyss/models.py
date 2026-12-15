"""Запись каталога Бездны. App label — games, как у остальных моделей."""

from django.conf import settings
from django.db import models


class AbyssEntry(models.Model):
    """Предложение игрока, выложенное в Бездну.

    ``kind`` — ключ типа из ``games.abyss.kinds`` (ladder, salad, …);
    ``offer_id`` — pk предложения этого типа. Одно предложение — одна запись:
    повторная публикация снятого задания возвращает ту же запись.

    Пока запись ``invited``, ``pending`` или ``published``, предложение стоит
    в статусе ``abyss`` (автор не правит). Снятое или скрытое задание
    возвращается автору черновиком.
    """

    # Автор отправил задание в ежедневные и согласен на Бездну, если не возьмут.
    STATUS_FALLBACK = 'fallback'
    # В ежедневные не взяли, согласия не было: Бездну предложили автору.
    STATUS_INVITED = 'invited'
    STATUS_PENDING = 'pending'
    STATUS_PUBLISHED = 'published'
    # Игроки пожаловались (games.abyss.complaints): убрано из списков до решения модератора.
    STATUS_HELD = 'held'
    STATUS_HIDDEN = 'hidden'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_VARIANTS = (
        (STATUS_FALLBACK, 'Согласие на Бездну'),
        (STATUS_INVITED, 'Предложено автору'),
        (STATUS_PENDING, 'Ждёт проверки'),
        (STATUS_PUBLISHED, 'Опубликовано'),
        (STATUS_HELD, 'Скрыто по жалобам'),
        (STATUS_HIDDEN, 'Скрыто модератором'),
        (STATUS_WITHDRAWN, 'Снято автором'),
    )

    kind = models.CharField(max_length=16)
    offer_id = models.PositiveIntegerField()
    task_group = models.ForeignKey(
        'games.TaskGroup', related_name='abyss_entries', on_delete=models.CASCADE,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='abyss_entries', on_delete=models.CASCADE,
    )
    status = models.CharField(max_length=16, choices=STATUS_VARIANTS, default=STATUS_PENDING)
    # Кто выложил: модератор из очереди предложений или автор сам.
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='published_abyss_entries',
        blank=True, null=True, on_delete=models.SET_NULL,
    )
    moderator_note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(blank=True, null=True)
    # Последний раз, когда модератор убрал задание. Переживает повторную
    # публикацию: по нему автор теряет статус проверенного.
    hidden_at = models.DateTimeField(blank=True, null=True)
    # Модератор вернул задание после жалоб: считаются только жалобы позже.
    complaints_since = models.DateTimeField(blank=True, null=True)
    # Автор выложил сам (а не модератор из очереди предложений): только такие
    # считаются в недельном лимите.
    by_author = models.BooleanField(default=False)
    # Статус предложения до Бездны: снятое до проверки возвращается туда же
    # (отправленная Цензурка — обратно в очередь редакторов).
    offer_status_before = models.CharField(max_length=16, blank=True, default='')
    # «Лесенка №Б-7»: свой номер у каждого типа, выдаётся при первой публикации
    # и не переиспользуется. Адрес /abyss/<kind>/b-<number>/ — публичная ссылка
    # Бездны; хэш предложения знает только автор.
    number = models.PositiveIntegerField(blank=True, null=True)
    # Сложность по шкале ежедневных той же игры (games.abyss.difficulty):
    # результат расчёта, когда считали и надо ли пересчитать (кто-то начал или решил).
    difficulty = models.JSONField(default=dict, blank=True)
    difficulty_at = models.DateTimeField(blank=True, null=True)
    difficulty_dirty = models.BooleanField(default=True)

    class Meta:
        app_label = 'games'
        ordering = ['-published_at']
        verbose_name = 'задание Бездны'
        verbose_name_plural = 'задания Бездны'
        constraints = [
            models.UniqueConstraint(fields=('kind', 'offer_id'), name='uniq_abyss_entry_offer'),
            models.UniqueConstraint(fields=('kind', 'number'), name='uniq_abyss_entry_number'),
        ]
        indexes = [
            models.Index(fields=('status', 'published_at'), name='games_abyss_status_pub_idx'),
        ]

    def __str__(self):
        return 'AbyssEntry #{} [{} {}] {}'.format(self.pk, self.kind, self.offer_id, self.status)

    @property
    def is_published(self) -> bool:
        return self.status == self.STATUS_PUBLISHED

    @property
    def label(self) -> str:
        """«Б-7»; пустая строка, пока задание не выходило."""
        return 'Б-{}'.format(self.number) if self.number else ''

    @property
    def path(self) -> str:
        return '/abyss/{}/b-{}/'.format(self.kind, self.number) if self.number else ''
