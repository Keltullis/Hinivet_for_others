"""boards/models.py — интерактивные доски курса.

Board            — доска, привязана к курсу и его преподавателю.
BoardParticipant — студент, допущенный на доску (ввёл ключ или ключ не нужен).
BoardElement     — один объект на холсте (штрих, фигура, текст, стикер, картинка).
BoardImage       — загруженная картинка (перекодирована в WebP, отдаётся через view с проверкой доступа).

Безопасность:
- доступ студента = запись на курс + доска открыта + (ключ не нужен ИЛИ участник
  допущен по ТЕКУЩЕЙ версии ключа). Смена ключа (key_version += 1) автоматически
  выбрасывает всех, кто входил по старому ключу;
- данные элементов валидируются на сервере (boards/schemas.py) — клиент не может
  сохранить произвольный JSON, гигантские штрихи или ссылки на чужие картинки.
"""

import hmac
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from teachers.models import Course

KEY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # без 0/O, 1/I — удобно диктовать
KEY_LENGTH = 6


def generate_access_key():
    return ''.join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_LENGTH))


class Board(models.Model):
    STATUS_OPEN = 'open'
    STATUS_CLOSED = 'closed'
    STATUS_CHOICES = [
        (STATUS_OPEN, 'Открыта'),
        (STATUS_CLOSED, 'Закрыта'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='boards', verbose_name='Курс')
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='owned_boards', verbose_name='Преподаватель')
    title = models.CharField(max_length=120, verbose_name='Название')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_OPEN)
    students_can_edit = models.BooleanField(default=True, verbose_name='Студенты могут рисовать')

    # Ключ доступа. Пустая строка — ключ не требуется (доска открыта всем студентам курса).
    access_key = models.CharField(max_length=16, blank=True, default='', verbose_name='Ключ доступа')
    # Увеличивается при каждой установке/смене ключа: участники со старой версией теряют доступ.
    key_version = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Доска'
        verbose_name_plural = 'Доски'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['course', 'status']),
        ]

    def __str__(self):
        return f'{self.title} ({self.course.title})'

    @property
    def is_open(self):
        return self.status == self.STATUS_OPEN

    @property
    def requires_key(self):
        return bool(self.access_key)

    @property
    def group_name(self):
        return f'board_{self.pk.hex}'

    def check_key(self, candidate):
        if not self.access_key:
            return True
        candidate = (candidate or '').strip().upper()
        return hmac.compare_digest(self.access_key, candidate)

    def set_new_key(self):
        """Установить новый ключ. Все ранее допущенные студенты должны ввести его заново."""
        self.access_key = generate_access_key()
        self.key_version += 1
        self.save(update_fields=['access_key', 'key_version', 'updated_at'])

    def remove_key(self):
        self.access_key = ''
        self.save(update_fields=['access_key', 'updated_at'])

    def close(self):
        self.status = self.STATUS_CLOSED
        self.closed_at = timezone.now()
        self.save(update_fields=['status', 'closed_at', 'updated_at'])

    def reopen(self):
        self.status = self.STATUS_OPEN
        self.closed_at = None
        self.save(update_fields=['status', 'closed_at', 'updated_at'])


class BoardParticipant(models.Model):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='participants')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='board_participations')
    key_version = models.PositiveIntegerField(default=0, help_text='Версия ключа, по которой допущен')
    joined_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Участник доски'
        verbose_name_plural = 'Участники досок'
        unique_together = ['board', 'user']

    def __str__(self):
        return f'{self.user} @ {self.board.title}'


class BoardElement(models.Model):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='elements')
    element_id = models.CharField(max_length=36, help_text='UUID, сгенерированный клиентом и проверенный сервером')
    kind = models.CharField(max_length=16)
    data = models.JSONField(default=dict)
    z_index = models.IntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='board_elements')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Элемент доски'
        verbose_name_plural = 'Элементы досок'
        unique_together = ['board', 'element_id']
        ordering = ['z_index', 'created_at']

    def __str__(self):
        return f'{self.kind} {self.element_id[:8]}'

    def to_client(self):
        payload = dict(self.data)
        payload['id'] = self.element_id
        payload['kind'] = self.kind
        payload['z'] = self.z_index
        payload['by'] = self.created_by_id
        return payload


def board_image_upload_to(instance, filename):
    # Имя файла всегда наше (UUID) — оригинальное имя пользователя не используется
    return f'boards/{instance.board_id.hex}/{instance.pk.hex}.webp'


class BoardImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name='images')
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                    related_name='board_images')
    file = models.FileField(upload_to=board_image_upload_to)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size_bytes = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Картинка доски'
        verbose_name_plural = 'Картинки досок'

    def __str__(self):
        return f'image {self.pk.hex[:8]} ({self.width}x{self.height})'
