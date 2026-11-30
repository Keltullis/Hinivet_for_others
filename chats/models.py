from django.conf import settings
from django.db import models
from django.utils import timezone


class ChatRoom(models.Model):
    """Чат-комната: личный диалог, групповой чат или чат тех. поддержки."""

    name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='Название',
        help_text='Обязательно только для групповых чатов'
    )
    is_group = models.BooleanField(default=False, verbose_name='Групповой чат')
    is_support = models.BooleanField(
        default=False,
        verbose_name='Чат тех. поддержки',
        help_text='Личный чат преподавателя с технической поддержкой'
    )
    participants = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through='ChatMembership',
        related_name='chat_rooms',
        verbose_name='Участники'
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_chat_rooms',
        verbose_name='Создатель'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        verbose_name = 'Чат'
        verbose_name_plural = 'Чаты'
        ordering = ['-updated_at']

    def __str__(self):
        if self.is_support:
            teacher = self.support_teacher
            return f"Поддержка: {teacher}" if teacher else "Поддержка"
        if self.is_group:
            return f"Группа: {self.name}"
        users = list(self.participants.all()[:2])
        return "Диалог: " + " — ".join(str(u) for u in users)

    @property
    def support_teacher(self):
        """Владелец чата тех. поддержки — тот, для кого он создан.

        created_by проставляется в ChatRoom.get_or_create_support и надёжнее
        перебора participants: у одного аккаунта может быть сразу is_teacher=True
        и is_moderator=True, и тогда «первый по списку» даст неверный результат.
        """
        if not self.is_support:
            return None
        return self.created_by

    def get_display_name(self, user):
        """Название чата с точки зрения конкретного пользователя."""
        if self.is_support:
            return 'Тех. поддержка'
        if self.is_group:
            return self.name or 'Групповой чат'
        other = self.participants.exclude(pk=user.pk).first()
        if other:
            return other.get_full_name() or other.username
        return 'Диалог'

    def get_other_participant(self, user):
        """Собеседник в личном диалоге."""
        if self.is_group:
            return None
        return self.participants.exclude(pk=user.pk).first()

    @property
    def last_message(self):
        return self.messages.order_by('-created_at').first()

    def unread_count(self, user):
        """Количество непрочитанных сообщений для пользователя."""
        membership = self.memberships.filter(user=user).first()
        if not membership:
            return 0
        qs = self.messages.exclude(sender=user).filter(is_deleted=False)
        if membership.last_read_at:
            qs = qs.filter(created_at__gt=membership.last_read_at)
        return qs.count()

    @classmethod
    def get_or_create_direct(cls, user_a, user_b):
        """Найти или создать личный диалог между двумя преподавателями."""
        room = (
            cls.objects.filter(is_group=False, is_support=False, participants=user_a)
            .filter(participants=user_b)
            .first()
        )
        if room:
            return room, False
        room = cls.objects.create(is_group=False, created_by=user_a)
        ChatMembership.objects.create(room=room, user=user_a)
        ChatMembership.objects.create(room=room, user=user_b)
        return room, True

    @classmethod
    def get_or_create_support(cls, teacher):
        """Найти или создать чат тех. поддержки для преподавателя.

        created_by = teacher — именно он считается владельцем этого чата;
        от него отталкивается support_teacher и логика поддержки.
        """
        room = cls.objects.filter(is_support=True, created_by=teacher).first()
        if room:
            return room, False
        room = cls.objects.create(is_support=True, created_by=teacher)
        ChatMembership.objects.create(room=room, user=teacher)
        return room, True


class ChatMembership(models.Model):
    """Участие пользователя в чате (для отметок о прочтении и админов групп)."""

    room = models.ForeignKey(
        ChatRoom,
        on_delete=models.CASCADE,
        related_name='memberships',
        verbose_name='Чат'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='chat_memberships',
        verbose_name='Пользователь'
    )
    is_admin = models.BooleanField(default=False, verbose_name='Администратор группы')
    joined_at = models.DateTimeField(auto_now_add=True, verbose_name='Присоединился')
    last_read_at = models.DateTimeField(null=True, blank=True, verbose_name='Прочитано до')

    class Meta:
        verbose_name = 'Участник чата'
        verbose_name_plural = 'Участники чатов'
        unique_together = ('room', 'user')

    def __str__(self):
        return f"{self.user} в {self.room}"


class Message(models.Model):
    """Сообщение в чате."""

    TYPE_TEXT = 'text'
    TYPE_IMAGE = 'image'
    TYPE_FILE = 'file'
    TYPE_CHOICES = [
        (TYPE_TEXT, 'Текст'),
        (TYPE_IMAGE, 'Изображение'),
        (TYPE_FILE, 'Файл'),
    ]

    room = models.ForeignKey(
        ChatRoom,
        on_delete=models.CASCADE,
        related_name='messages',
        verbose_name='Чат'
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='sent_chat_messages',
        verbose_name='Отправитель'
    )
    content = models.TextField(blank=True, default='', verbose_name='Текст сообщения')
    file = models.FileField(
        upload_to='chats/%Y/%m/',
        blank=True, null=True,
        verbose_name='Файл'
    )
    message_type = models.CharField(
        max_length=10, choices=TYPE_CHOICES, default=TYPE_TEXT,
        verbose_name='Тип сообщения'
    )
    edited_at = models.DateTimeField(null=True, blank=True, verbose_name='Изменено')
    is_deleted = models.BooleanField(default=False, verbose_name='Удалено')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Отправлено')

    class Meta:
        verbose_name = 'Сообщение'
        verbose_name_plural = 'Сообщения'
        ordering = ['created_at']

    def __str__(self):
        preview = self.content[:40] if self.content else f'[{self.get_message_type_display()}]'
        return f"{self.sender}: {preview}"

    @property
    def is_edited(self):
        return self.edited_at is not None

    def file_name(self):
        if not self.file:
            return ''
        return self.file.name.rsplit('/', 1)[-1]

    def file_size_display(self):
        if not self.file:
            return ''
        try:
            size = float(self.file.size)
        except (ValueError, OSError):
            return ''
        for unit in ('Б', 'КБ', 'МБ', 'ГБ'):
            if size < 1024:
                if unit == 'Б':
                    return f"{int(size)} {unit}"
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} ТБ"


class SupportSettings(models.Model):
    """Настройки тех. поддержки (единственная запись)."""

    avatar = models.ImageField(
        upload_to='support/',
        blank=True,
        null=True,
        verbose_name='Аватар поддержки'
    )
    moderator_last_seen = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Модератор был в сети'
    )

    ONLINE_WINDOW_SECONDS = 180

    class Meta:
        verbose_name = 'Настройки поддержки'
        verbose_name_plural = 'Настройки поддержки'

    def __str__(self):
        return 'Настройки тех. поддержки'

    @classmethod
    def load(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj

    @classmethod
    def mark_moderator_seen(cls):
        obj = cls.load()
        now = timezone.now()
        if obj.moderator_last_seen is None or (now - obj.moderator_last_seen).total_seconds() > 60:
            obj.moderator_last_seen = now
            obj.save(update_fields=['moderator_last_seen'])

    @property
    def is_online(self):
        if not self.moderator_last_seen:
            return False
        return (timezone.now() - self.moderator_last_seen).total_seconds() < self.ONLINE_WINDOW_SECONDS

    @property
    def avatar_url(self):
        if self.avatar:
            try:
                return self.avatar.url
            except ValueError:
                return ''
        return ''


class UserPresence(models.Model):
    """Presence: последняя активность пользователя в чатах."""

    ONLINE_WINDOW_SECONDS = 180

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='chat_presence',
        verbose_name='Пользователь'
    )
    last_seen = models.DateTimeField(auto_now=True, verbose_name='Был в сети')

    class Meta:
        verbose_name = 'Присутствие в чатах'
        verbose_name_plural = 'Присутствие в чатах'

    def __str__(self):
        return f"{self.user} — {self.last_seen:%d.%m.%Y %H:%M}"

    @classmethod
    def touch(cls, user):
        if not user or not user.is_authenticated:
            return
        cls.objects.update_or_create(user=user)

    @classmethod
    def is_online(cls, user, seconds=None):
        if not user:
            return False
        window = seconds if seconds is not None else cls.ONLINE_WINDOW_SECONDS
        cutoff = timezone.now() - timezone.timedelta(seconds=window)
        return cls.objects.filter(user=user, last_seen__gte=cutoff).exists()

    @classmethod
    def online_ids(cls, user_ids, seconds=None):
        window = seconds if seconds is not None else cls.ONLINE_WINDOW_SECONDS
        cutoff = timezone.now() - timezone.timedelta(seconds=window)
        return set(
            cls.objects.filter(user_id__in=list(user_ids), last_seen__gte=cutoff)
            .values_list('user_id', flat=True)
        )