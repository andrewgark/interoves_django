"""Salad offer. Same app and table as when it lived in games.models."""

from django.conf import settings
from django.db import models


class WordSaladOffer(models.Model):
    """Предложение салатика: идея без сетки или полный играбельный пазл."""

    STATUS_DRAFT = 'draft'
    STATUS_SENT = 'sent'
    STATUS_ACCEPTED = 'accepted'
    # В ежедневные не взяли, но задание выложено в Бездну (games.abyss).
    STATUS_ABYSS = 'abyss'
    STATUS_VARIANTS = (
        (STATUS_DRAFT, 'Черновик'),
        (STATUS_SENT, 'Отправлена'),
        (STATUS_ACCEPTED, 'Принята'),
        (STATUS_ABYSS, 'В Бездне'),
    )

    KIND_IDEA = 'idea'
    KIND_FULL = 'full'
    KIND_VARIANTS = (
        (KIND_IDEA, 'Идея'),
        (KIND_FULL, 'Салатик'),
    )

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name='word_salad_offers',
        on_delete=models.CASCADE,
    )
    kind = models.CharField(
        max_length=16,
        choices=KIND_VARIANTS,
        default=KIND_FULL,
        db_index=True,
    )
    status = models.CharField(
        max_length=16,
        choices=STATUS_VARIANTS,
        default=STATUS_DRAFT,
        db_index=True,
    )
    share_hash = models.CharField(max_length=32, unique=True, db_index=True)
    theme = models.TextField(blank=True, default='')
    author = models.CharField(max_length=200, blank=True, default='')
    idea_text = models.TextField(blank=True, default='')
    suggested_words = models.TextField(blank=True, default='')
    grid_text = models.TextField(blank=True, default='')
    words_text = models.TextField(blank=True, default='')
    rare_words_text = models.TextField(blank=True, default='')
    near_words_text = models.TextField(blank=True, default='')
    comment = models.TextField(
        blank=True,
        default='',
        verbose_name='комментарий для Андрея',
    )
    admin_note = models.TextField(
        blank=True,
        default='',
        verbose_name='заметка Андрея при возврате на доработку',
    )
    task_group = models.OneToOneField(
        'games.TaskGroup',
        related_name='word_salad_offer',
        on_delete=models.CASCADE,
        blank=True,
        null=True,
    )
    accepted_link = models.ForeignKey(
        'games.GameTaskGroup',
        related_name='accepted_word_salad_offers',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
    )
    converted_from = models.ForeignKey(
        'self',
        related_name='converted_offers',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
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
        verbose_name = 'предложение салатика'
        verbose_name_plural = 'предложения салатиков'

    def __str__(self):
        return 'WordSaladOffer #{} [{}] {}'.format(
            self.pk, self.status, self.theme or self.user_id,
        )

    @property
    def status_label(self):
        if self.status == self.STATUS_DRAFT and (self.sent_at or self.accepted_at):
            return 'На доработке'
        return dict(self.STATUS_VARIANTS).get(self.status, self.status)

    @property
    def kind_label(self):
        return dict(self.KIND_VARIANTS).get(self.kind, self.kind)

    def can_author_edit(self):
        if self.status != self.STATUS_DRAFT:
            return False
        if self.accepted_link_id:
            try:
                number = int(self.accepted_link.number)
            except (TypeError, ValueError, AttributeError):
                number = None
            if number is not None:
                from games.daily.catalog.word_salad import is_word_salad_number_published
                from games.models import Game
                game = Game.objects.filter(pk='salad').first()
                if game is not None and is_word_salad_number_published(game, number):
                    return False
        return True

    def play_url(self):
        if self.kind != self.KIND_FULL or not self.share_hash:
            return ''
        return '/salad/{}/'.format(self.share_hash)


class SaladFindSuggestion(models.Model):
    """Игрок предлагает другую категорию для слова в салатике.

    Одна строка на слово задания, пока предложение ждёт решения; голоса
    игроков — в ``SaladFindVote``. Решает админ (ежедневные и задания без
    автора) или автор салатика (Бездна, кастомные).
    """

    CATEGORY_WRONG = 'wrong'
    CATEGORY_EXTRA = 'extra'
    CATEGORY_RARE = 'rare'
    CATEGORY_NEAR = 'near'
    CATEGORY_ANSWER = 'answer'
    CATEGORY_VARIANTS = (
        (CATEGORY_WRONG, 'Не принимается'),
        (CATEGORY_EXTRA, 'Находка не по теме'),
        (CATEGORY_RARE, 'Находка вне зачёта'),
        (CATEGORY_NEAR, 'Почти ответ'),
        (CATEGORY_ANSWER, 'Ответ'),
    )

    STATUS_PENDING = 'pending'
    STATUS_APPLIED = 'applied'
    STATUS_REJECTED = 'rejected'
    STATUS_VARIANTS = (
        (STATUS_PENDING, 'Ждёт решения'),
        (STATUS_APPLIED, 'Принято'),
        (STATUS_REJECTED, 'Отклонено'),
    )

    RECIPIENT_ADMIN = 'admin'
    RECIPIENT_AUTHOR = 'author'
    RECIPIENT_VARIANTS = (
        (RECIPIENT_ADMIN, 'Админ'),
        (RECIPIENT_AUTHOR, 'Автор'),
    )

    id = models.AutoField(primary_key=True)
    task = models.ForeignKey('games.Task', related_name='salad_find_suggestions', on_delete=models.CASCADE)
    offer = models.ForeignKey(
        WordSaladOffer,
        related_name='find_suggestions',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
    )
    word = models.CharField(max_length=64)
    current_category = models.CharField(max_length=16, choices=CATEGORY_VARIANTS)
    recipient = models.CharField(max_length=16, choices=RECIPIENT_VARIANTS, db_index=True)
    status = models.CharField(max_length=16, choices=STATUS_VARIANTS, default=STATUS_PENDING, db_index=True)
    decided_category = models.CharField(max_length=16, choices=CATEGORY_VARIANTS, blank=True, default='')
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name='decided_salad_find_suggestions',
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
        indexes = [models.Index(fields=['task', 'word', 'status'], name='games_sfs_task_word_status')]
        verbose_name = 'предложение находки в салатике'
        verbose_name_plural = 'предложения находок в салатиках'

    def __str__(self):
        return 'SaladFindSuggestion #{} [{}] {} → task {}'.format(self.pk, self.status, self.word, self.task_id)


class SaladFindVote(models.Model):
    """Голос одного игрока: какую категорию он предлагает слову."""

    id = models.AutoField(primary_key=True)
    suggestion = models.ForeignKey(SaladFindSuggestion, related_name='votes', on_delete=models.CASCADE)
    category = models.CharField(max_length=16, choices=SaladFindSuggestion.CATEGORY_VARIANTS)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name='salad_find_votes',
        blank=True,
        null=True,
        on_delete=models.CASCADE,
    )
    anon_key = models.CharField(max_length=64, blank=True, null=True, db_index=True)
    # Необязательное «почему» от игрока: видят админ и автор.
    comment = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'games'
        ordering = ['created_at', 'id']


class SaladDictWord(models.Model):
    """Слово, добавленное в словарь находок не по теме поверх файла словаря."""

    SOURCE_ADMIN = 'admin'
    SOURCE_AUTHOR = 'author'
    SOURCE_VARIANTS = (
        (SOURCE_ADMIN, 'Админ'),
        (SOURCE_AUTHOR, 'Автор салатика'),
    )

    id = models.AutoField(primary_key=True)
    word = models.CharField(max_length=64, unique=True)
    source = models.CharField(max_length=16, choices=SOURCE_VARIANTS, default=SOURCE_ADMIN)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name='salad_dict_words',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
    )
    suggestion = models.ForeignKey(
        SaladFindSuggestion,
        related_name='dict_words',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'games'
        ordering = ['-created_at']
        verbose_name = 'слово словаря Салатиков'
        verbose_name_plural = 'слова словаря Салатиков'

    def __str__(self):
        return self.word


class SaladWordLike(models.Model):
    """Like or dislike of one answer of a salad.

    Keyed by the normalized word, not by its number: the vote stays with its
    word when the answers are removed or reordered.
    """

    team = models.ForeignKey(
        'games.Team', related_name='salad_word_likes',
        blank=True, null=True, on_delete=models.SET_NULL,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='salad_word_likes',
        blank=True, null=True, on_delete=models.SET_NULL,
    )
    anon_key = models.CharField(max_length=64, blank=True, null=True, db_index=True)
    task = models.ForeignKey('games.Task', related_name='salad_word_likes', on_delete=models.CASCADE)
    word = models.CharField(max_length=64)
    value = models.SmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'games'
        verbose_name = 'лайк слова салатика'
        verbose_name_plural = 'лайки слов салатиков'
        constraints = [
            models.UniqueConstraint(fields=('task', 'word', 'team'), name='uniq_salad_word_like_team'),
            models.UniqueConstraint(fields=('task', 'word', 'user'), name='uniq_salad_word_like_user'),
            models.UniqueConstraint(fields=('task', 'word', 'anon_key'), name='uniq_salad_word_like_anon'),
        ]

    def __str__(self):
        actor = self.team or self.user or self.anon_key
        return '{} to {} of task {} by {}'.format(
            'Like' if self.value == 1 else 'Dislike', self.word, self.task_id, actor,
        )
