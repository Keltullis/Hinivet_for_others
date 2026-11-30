from django.conf import settings
from django.db import models


class ScheduleEntry(models.Model):
    """Занятие в расписании преподавателя (привязано к конкретной дате)."""

    TYPE_CHOICES = [
        ('lesson', 'Урок'),
        ('consultation', 'Консультация'),
        ('exam', 'Экзамен / Зачёт'),
        ('speaking', 'Разговорная практика'),
        ('event', 'Мероприятие'),
        ('other', 'Другое'),
    ]

    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='schedule_entries',
        limit_choices_to={'is_teacher': True},
        verbose_name='Преподаватель',
    )
    date = models.DateField('Дата')
    start_time = models.TimeField('Начало')
    end_time = models.TimeField('Конец')
    title = models.CharField('Название', max_length=120)
    description = models.TextField('Описание', max_length=500, blank=True)
    entry_type = models.CharField(
        'Тип занятия', max_length=20, choices=TYPE_CHOICES, default='lesson'
    )
    is_online = models.BooleanField('Онлайн', default=False)
    link = models.CharField(
        'Ссылка на занятие', max_length=500, blank=True,
        help_text='Ссылка на видеовстречу или комнату (для онлайн-занятий)',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Занятие в расписании'
        verbose_name_plural = 'Занятия в расписании'
        ordering = ['date', 'start_time']
        indexes = [
            models.Index(fields=['teacher', 'date']),
        ]

    def __str__(self):
        return f'{self.title} — {self.date} {self.start_time:%H:%M}'
