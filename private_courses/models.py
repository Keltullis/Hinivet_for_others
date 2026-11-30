from django.db import models
from django.conf import settings
from django.utils import timezone


class ItemReviewSetting(models.Model):
    """
    Тонкая настройка ручной проверки поверх teachers.ModuleItem.
    Мы НЕ трогаем модель teachers.ModuleItem, а храним флаг здесь.

    Ручная проверка обычных заданий имеет смысл только для приватных курсов
    (Course.visibility == 'private'). Упражнения «speaking» проверяются всегда
    (см. services.requires_manual_review).
    """
    module_item = models.OneToOneField(
        'teachers.ModuleItem',
        on_delete=models.CASCADE,
        related_name='review_setting',
        verbose_name="Элемент модуля",
    )
    requires_review = models.BooleanField(
        default=False,
        verbose_name="Требует ручной проверки преподавателем",
    )
    instructions = models.TextField(
        blank=True,
        verbose_name="Инструкция для проверяющего",
        help_text="Необязательная заметка преподавателю: на что обратить внимание при проверке.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Настройка проверки задания"
        verbose_name_plural = "Настройки проверки заданий"

    def __str__(self):
        flag = "вкл" if self.requires_review else "выкл"
        return f"{self.module_item} — проверка {flag}"


class ReviewSubmission(models.Model):
    """
    Отправка решения студента на ручную проверку преподавателю.
    Каждая отправка — отдельная запись (история попыток).
    Актуальный статус блока = статус последней отправки.
    """
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'На проверке'),
        (STATUS_APPROVED, 'Зачтено'),
        (STATUS_REJECTED, 'Не зачтено'),
    ]

    enrollment = models.ForeignKey(
        'students.CourseEnrollment',
        on_delete=models.CASCADE,
        related_name='review_submissions',
        verbose_name="Запись на курс",
    )
    module_item = models.ForeignKey(
        'teachers.ModuleItem',
        on_delete=models.CASCADE,
        related_name='review_submissions',
        verbose_name="Элемент модуля",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='review_submissions',
        verbose_name="Студент",
    )

    # Источник решения (одно из двух, в зависимости от типа задания)
    exercise_attempt = models.ForeignKey(
        'students.ExerciseAttempt',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='review_submissions',
        verbose_name="Попытка упражнения",
    )
    test_attempt = models.ForeignKey(
        'students.TestAttempt',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='review_submissions',
        verbose_name="Попытка теста",
    )

    # «Сырой» ответ студента — на случай упражнений, которые не хранят ответы
    # по отдельным элементам (matching, word_scramble и т.п.). Чтобы у
    # преподавателя всё равно было что посмотреть.
    student_answers = models.JSONField(
        default=dict, blank=True,
        verbose_name="Ответ студента (сырой)",
    )

    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING,
        verbose_name="Статус",
    )
    auto_score = models.PositiveIntegerField(
        default=0,
        verbose_name="Авто-балл (%)",
        help_text="Процент, посчитанный системой до проверки преподавателем.",
    )
    final_score = models.PositiveIntegerField(
        default=0,
        verbose_name="Итоговый балл (%)",
        help_text="Балл, который выставил преподаватель при зачёте.",
    )
    teacher_comment = models.TextField(
        blank=True,
        verbose_name="Комментарий преподавателя",
    )
    retry_allowed = models.BooleanField(
        default=False,
        verbose_name="Выдана попытка",
        help_text="Преподаватель разрешил студенту переотправить решение.",
    )

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='reviewed_submissions',
        verbose_name="Проверил",
    )

    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Отправка на проверку"
        verbose_name_plural = "Отправки на проверку"
        ordering = ['-submitted_at']
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['enrollment', 'module_item']),
        ]

    def __str__(self):
        return f"{self.student} — {self.module_item} ({self.get_status_display()})"

    @property
    def is_pending(self):
        return self.status == self.STATUS_PENDING

    @property
    def is_approved(self):
        return self.status == self.STATUS_APPROVED

    @property
    def is_rejected(self):
        return self.status == self.STATUS_REJECTED

    @property
    def course(self):
        return self.module_item.module.course

    @property
    def attempt(self):
        """Единая точка доступа к попытке независимо от типа задания."""
        return self.exercise_attempt or self.test_attempt

    @property
    def is_speaking(self):
        """True, если это упражнение на произношение."""
        if self.module_item.item_type != 'exercise':
            return False
        ex = getattr(self.module_item, 'exercise', None)
        return bool(ex and ex.exercise_type == 'speaking')
