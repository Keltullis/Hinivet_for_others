from django.conf import settings
from django.db import models

# Максимальное количество фото, которое можно прикрепить к одному обращению.
MAX_ATTACHMENTS = 4


class Feedback(models.Model):
    """
    Обращение пользователя: вопрос, обратная связь или сообщение об ошибке.
    Всё улетает в админку — здесь нет публичного вывода.
    """

    CATEGORY_QUESTION = "question"
    CATEGORY_FEEDBACK = "feedback"
    CATEGORY_BUG = "bug"

    CATEGORY_CHOICES = [
        (CATEGORY_QUESTION, "Вопрос"),
        (CATEGORY_FEEDBACK, "Обратная связь"),
        (CATEGORY_BUG, "Ошибка"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="feedbacks",
        verbose_name="Пользователь",
    )
    category = models.CharField(
        "Категория",
        max_length=20,
        choices=CATEGORY_CHOICES,
        default=CATEGORY_FEEDBACK,
    )
    message = models.TextField("Сообщение")
    is_resolved = models.BooleanField("Обработано", default=False)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Обращение"
        verbose_name_plural = "Обращения"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} — {self.user or 'аноним'} ({self.created_at:%d.%m.%Y})"


class FeedbackImage(models.Model):
    """Прикреплённое к обращению фото (до 4 штук)."""

    feedback = models.ForeignKey(
        Feedback,
        on_delete=models.CASCADE,
        related_name="images",
        verbose_name="Обращение",
    )
    image = models.ImageField("Изображение", upload_to="feedback/%Y/%m/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Фото обращения"
        verbose_name_plural = "Фото обращений"

    def __str__(self):
        return f"Фото #{self.pk} к обращению #{self.feedback_id}"


class Idea(models.Model):
    """
    Предложенная пользователем идея / запрос функции.

    Поток:
      1. Пользователь отправляет идею -> статус NEW (ждёт решения в админке).
      2. Админ выбирает колонку: REVIEWING / PLANNED / IN_PROGRESS / SHIPPED
         -> идея появляется на публичной "Дорожной карте".
      3. Если админ ставит статус REMOVED (или удаляет запись) — только тогда
         пользователь снова сможет отправить предложение.
    """

    STATUS_NEW = "new"
    STATUS_REVIEWING = "reviewing"
    STATUS_PLANNED = "planned"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_SHIPPED = "shipped"
    STATUS_REMOVED = "removed"

    STATUS_CHOICES = [
        (STATUS_NEW, "Новое"),
        (STATUS_REVIEWING, "На рассмотрении"),
        (STATUS_PLANNED, "Запланировано"),
        (STATUS_IN_PROGRESS, "В процессе"),
        (STATUS_SHIPPED, "Отправлено"),
        (STATUS_REMOVED, "Убрано"),
    ]

    # Статусы-колонки на публичной дорожной карте.
    PUBLIC_STATUSES = [STATUS_REVIEWING, STATUS_PLANNED, STATUS_IN_PROGRESS]
    # Статусы, при которых пользователь НЕ может отправить новую идею.
    BLOCKING_STATUSES = [
        STATUS_NEW,
        STATUS_REVIEWING,
        STATUS_PLANNED,
        STATUS_IN_PROGRESS,
        STATUS_SHIPPED,
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ideas",
        verbose_name="Автор",
    )
    title = models.CharField("Название", max_length=150)
    description = models.TextField("Подробности", blank=True)
    status = models.CharField(
        "Статус",
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_NEW,
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Обновлено", auto_now=True)

    class Meta:
        verbose_name = "Идея"
        verbose_name_plural = "Идеи (дорожная карта)"
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def votes_count(self):
        return self.votes.count()

    @property
    def is_public(self):
        return self.status in self.PUBLIC_STATUSES


class IdeaVote(models.Model):
    """Голос пользователя за идею. Один пользователь — один голос за идею."""

    idea = models.ForeignKey(
        Idea,
        on_delete=models.CASCADE,
        related_name="votes",
        verbose_name="Идея",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="idea_votes",
        verbose_name="Пользователь",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Голос"
        verbose_name_plural = "Голоса"
        constraints = [
            models.UniqueConstraint(fields=["idea", "user"], name="unique_idea_vote")
        ]

    def __str__(self):
        return f"{self.user} → {self.idea}"
