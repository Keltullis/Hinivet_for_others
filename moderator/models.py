"""Модели панели модератора: журналы доступа и действий.

Эти журналы — основа безопасности панели:
- ModeratorAccessLog фиксирует КАЖДУЮ попытку входа в панель (включая отказы),
  с IP-адресом и браузером — вы всегда видите, кто пытался попасть внутрь.
- ModeratorActionLog фиксирует каждое изменение, сделанное через панель, —
  полный аудит: кто, что, когда и с кем сделал.
"""

from django.conf import settings
from django.db import models


class ModeratorAccessLog(models.Model):
    """Попытка доступа к панели модератора (успешная или отклонённая)."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='moderator_access_logs',
        verbose_name='Пользователь',
    )
    username_attempted = models.CharField(
        max_length=150, blank=True, default='',
        verbose_name='Имя пользователя (на момент попытки)',
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name='IP-адрес')
    user_agent = models.CharField(max_length=300, blank=True, default='', verbose_name='Браузер')
    path = models.CharField(max_length=300, blank=True, default='', verbose_name='Страница')
    was_allowed = models.BooleanField(default=False, verbose_name='Доступ разрешён')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='Время')

    class Meta:
        verbose_name = 'Попытка доступа в панель'
        verbose_name_plural = 'Журнал доступа в панель'
        ordering = ['-created_at']

    def __str__(self):
        status = 'OK' if self.was_allowed else 'ОТКАЗ'
        return f'[{status}] {self.username_attempted or "аноним"} @ {self.ip_address}'


class ModeratorActionLog(models.Model):
    """Действие модератора, изменившее данные (полный аудит)."""

    ACTION_CHOICES = [
        ('user_block', 'Блокировка пользователя'),
        ('user_unblock', 'Разблокировка пользователя'),
        ('user_update', 'Изменение данных пользователя'),
        ('user_password', 'Сброс пароля пользователя'),
        ('user_delete', 'Удаление пользователя'),
        ('course_publish', 'Публикация курса'),
        ('course_unpublish', 'Снятие курса с публикации'),
        ('feedback_resolve', 'Обращение отмечено решённым'),
        ('feedback_reopen', 'Обращение открыто заново'),
        ('violation_clear', 'Сброс нарушений'),
        ('notification_send', 'Рассылка уведомления'),
        ('other', 'Другое'),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, related_name='moderator_actions',
        verbose_name='Кто выполнил',
    )
    action = models.CharField(max_length=40, choices=ACTION_CHOICES, verbose_name='Действие')
    target_repr = models.CharField(
        max_length=300, blank=True, default='',
        verbose_name='Объект',
        help_text='Текстовое описание объекта — сохраняется даже после его удаления.',
    )
    details = models.TextField(blank=True, default='', verbose_name='Детали')
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name='IP-адрес')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='Время')

    class Meta:
        verbose_name = 'Действие модератора'
        verbose_name_plural = 'Журнал действий модератора'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.actor} — {self.get_action_display()} — {self.target_repr}'
