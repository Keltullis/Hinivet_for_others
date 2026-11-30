from django.contrib.auth.models import AbstractUser
from django.db import models


class CustomUser(AbstractUser):
    """Расширенная модель пользователя для языковой школы."""

    LEARNING_LANGUAGE_CHOICES = [
        ('english', 'Английский'),
        ('spanish', 'Испанский'),
        ('chinese', 'Китайский'),
    ]

    OCCUPATION_CHOICES = [
        ('undergraduate', 'Студент бакалавриата'),
        ('graduate', 'Аспирант'),
        ('school', 'Ученик старшей школы/младшего колледжа'),
        ('professional', 'Работающий профессионал'),
        ('parent', 'Родитель'),
        ('teacher', 'Учителя'),
        ('professor', 'Профессора'),
        ('other', 'Другое'),
    ]

    groups = models.ManyToManyField(
        'auth.Group',
        verbose_name='groups',
        blank=True,
        help_text='The groups this user belongs to.',
        related_name='customuser_set',
        related_query_name='customuser',
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        verbose_name='user permissions',
        blank=True,
        help_text='Specific permissions for this user.',
        related_name='customuser_set',
        related_query_name='customuser',
    )

    is_teacher = models.BooleanField(
        default=False,
        verbose_name='Преподаватель',
        help_text='Отметьте, если пользователь является преподавателем'
    )
    is_editor = models.BooleanField(
        default=False,
        verbose_name='Редактор рилсов',
        help_text='Отметьте, если пользователь может создавать рилсы'
    )
    is_moderator = models.BooleanField(
        default=False,
        verbose_name='Модератор',
        help_text='Доступ к панели модератора. Назначить может только суперпользователь.'
    )
    phone = models.CharField(max_length=20, blank=True, verbose_name='Телефон')
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True, verbose_name='Аватар')
    bio = models.TextField(blank=True, verbose_name='О себе')

    # Поля для преподавателей
    specialization = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Специализация',
        help_text='Например: Английский, Китайский, Испанский'
    )
    experience_years = models.PositiveIntegerField(
        default=0,
        verbose_name='Опыт работы (лет)'
    )

    # Поля для студентов
    learning_languages = models.CharField(
        max_length=100,
        blank=True,
        choices=LEARNING_LANGUAGE_CHOICES,
        verbose_name='Изучаемый язык'
    )
    level = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='Уровень',
        help_text='Текущий уровень владения языком'
    )

    # Онбординг
    occupation = models.CharField(
        max_length=50,
        blank=True,
        choices=OCCUPATION_CHOICES,
        verbose_name='Род занятий'
    )
    onboarding_completed = models.BooleanField(
        default=False,
        verbose_name='Онбординг завершён'
    )

    # Социальные сети и уведомления
    telegram = models.CharField(max_length=100, blank=True, verbose_name='Telegram')
    vk = models.URLField(blank=True, verbose_name='ВКонтакте')
    instagram = models.CharField(max_length=100, blank=True, verbose_name='Instagram')
    youtube = models.URLField(blank=True, verbose_name='YouTube')
    email_notifications = models.BooleanField(default=True, verbose_name='Email уведомления')
    telegram_notifications = models.BooleanField(default=False, verbose_name='Telegram уведомления')
    new_student_notify = models.BooleanField(default=True, verbose_name='Уведомлять о новых студентах')
    test_complete_notify = models.BooleanField(default=True, verbose_name='Уведомлять о завершении тестов')

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return f"{self.get_full_name() or self.username}"

    @property
    def role(self):
        """Возвращает роль пользователя для совместимости с teachers app."""
        return 'teacher' if self.is_teacher else 'student'

    @property
    def can_moderate(self):
        """Доступ к панели модератора: модератор или суперпользователь."""
        return self.is_moderator or self.is_superuser


class TeacherProfile(models.Model):
    """Профиль преподавателя (дополнительные данные)."""

    user = models.OneToOneField(
        CustomUser,
        on_delete=models.CASCADE,
        related_name='teacher_profile',
        verbose_name='Пользователь'
    )
    certificates = models.TextField(blank=True, verbose_name='Сертификаты')
    education = models.TextField(blank=True, verbose_name='Образование')
    teaching_style = models.TextField(blank=True, verbose_name='Стиль преподавания')

    class Meta:
        verbose_name = 'Профиль преподавателя'
        verbose_name_plural = 'Профили преподавателей'

    def __str__(self):
        return f"Профиль: {self.user}"


class UserSettings(models.Model):
    """Настройки визуала пользователя."""

    THEME_CHOICES = [
        ('dark', 'Тёмная'),
        ('light', 'Светлая'),
    ]

    FONT_SIZE_CHOICES = [
        (12, '12px'),
        (13, '13px'),
        (14, '14px'),
        (15, '15px'),
        (16, '16px'),
        (17, '17px'),
        (18, '18px'),
        (19, '19px'),
        (20, '20px'),
    ]

    LANGUAGE_CHOICES = [
        ('ru', 'Русский'),
        ('en', 'English'),
    ]

    user = models.OneToOneField(
        CustomUser,
        on_delete=models.CASCADE,
        related_name='settings',
        verbose_name='Пользователь'
    )

    theme = models.CharField(
        max_length=10,
        default='dark',
        choices=THEME_CHOICES,
        verbose_name='Тема оформления'
    )

    font_size = models.IntegerField(
        default=16,
        choices=FONT_SIZE_CHOICES,
        verbose_name='Размер шрифта (px)'
    )

    language = models.CharField(
        max_length=5,
        default='ru',
        choices=LANGUAGE_CHOICES,
        verbose_name='Язык интерфейса'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Настройки пользователя'
        verbose_name_plural = 'Настройки пользователей'

    def __str__(self):
        return f"Настройки {self.user}"

    def get_css_variables(self):
        """Возвращает CSS переменные для применения стилей."""
        if self.theme == 'dark':
            bg_color = '#0F172A'
            text_color = '#ffffff'
            card_bg = '#1E293B'
            border_color = '#334155'
            sidebar_bg = '#1E293B'
            sidebar_text_color = '#ffffff'
            input_bg = '#1E293B'
        else:
            bg_color = '#f3f4f6'
            text_color = '#1f2937'
            card_bg = '#ffffff'
            border_color = '#e5e7eb'
            sidebar_bg = '#ffffff'
            sidebar_text_color = '#1f2937'
            input_bg = '#ffffff'

        return {
            '--bg-color': bg_color,
            '--text-color': text_color,
            '--card-bg': card_bg,
            '--border-color': border_color,
            '--sidebar-bg': sidebar_bg,
            '--sidebar-text-color': sidebar_text_color,
            '--font-size-base': f'{self.font_size}px',
            '--input-bg': input_bg,
        }


# Alias для совместимости
User = CustomUser
