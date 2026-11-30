from django.db import models
from django.conf import settings
from django.utils import timezone
from datetime import timedelta


class Language(models.Model):
    """Справочник языков (English, Spanish, Chinese и т.д.)."""
    name = models.CharField(max_length=100, verbose_name="Название")
    code = models.CharField(max_length=10, unique=True, verbose_name="Код", help_text="en, es, zh ...")
    flag_emoji = models.CharField(max_length=10, blank=True, verbose_name="Флаг (эмодзи)")
    is_active = models.BooleanField(default=True, verbose_name="Активен")
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок")

    class Meta:
        verbose_name = "Язык"
        verbose_name_plural = "Языки"
        ordering = ['order', 'name']

    def __str__(self):
        return f"{self.name} ({self.code})"


class Word(models.Model):
    """Глобальное хранилище всех слов."""
    PART_OF_SPEECH_CHOICES = [
        ('noun', 'Существительное'),
        ('verb', 'Глагол'),
        ('adjective', 'Прилагательное'),
        ('adverb', 'Наречие'),
        ('preposition', 'Предлог'),
        ('phrase', 'Фраза'),
        ('other', 'Другое'),
    ]

    word = models.CharField(max_length=200, verbose_name="Слово (иностранное)")
    translation = models.CharField(max_length=300, verbose_name="Перевод (русский)")
    transcription = models.CharField(max_length=200, blank=True, verbose_name="Транскрипция")
    part_of_speech = models.CharField(
        max_length=20, choices=PART_OF_SPEECH_CHOICES, default='noun',
        verbose_name="Часть речи"
    )
    example = models.TextField(blank=True, verbose_name="Пример использования")
    example_translation = models.TextField(blank=True, verbose_name="Перевод примера")
    image = models.ImageField(upload_to='vocabulary/images/', blank=True, null=True, verbose_name="Изображение")
    audio = models.FileField(upload_to='vocabulary/audio/', blank=True, null=True, verbose_name="Аудио")
    language = models.ForeignKey(
        Language, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='words', verbose_name="Язык"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_words', verbose_name="Создал"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Слово"
        verbose_name_plural = "Слова"
        ordering = ['word']
        indexes = [
            models.Index(fields=['word']),
            models.Index(fields=['translation']),
        ]

    def __str__(self):
        return f"{self.word} — {self.translation}"

    def get_part_of_speech_short(self):
        short = {
            'noun': 'сущ.',
            'verb': 'гл.',
            'adjective': 'прил.',
            'adverb': 'нар.',
            'preposition': 'предл.',
            'phrase': 'фраза',
            'other': '',
        }
        return short.get(self.part_of_speech, '')


class UserWord(models.Model):
    """Слово в личном словаре конкретного студента (с прогрессом SM-2)."""
    STATUS_CHOICES = [
        ('new', 'Новое'),
        ('learning', 'Изучается'),
        ('due', 'На повторении'),
        ('learned', 'Выучено'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='user_words', verbose_name="Студент"
    )
    word = models.ForeignKey(
        Word, on_delete=models.CASCADE,
        related_name='user_words', verbose_name="Слово"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='new', verbose_name="Статус")

    correct_count = models.PositiveIntegerField(default=0, verbose_name="Правильных ответов")
    wrong_count = models.PositiveIntegerField(default=0, verbose_name="Ошибок")

    # Параметры SM-2
    repetitions = models.PositiveIntegerField(default=0, verbose_name="Число успешных повторений")
    interval = models.PositiveIntegerField(default=0, verbose_name="Текущий интервал (дни)")
    ease_factor = models.FloatField(default=2.5, verbose_name="Коэффициент лёгкости")

    last_reviewed = models.DateTimeField(null=True, blank=True, verbose_name="Последнее повторение")
    next_review = models.DateTimeField(null=True, blank=True, verbose_name="Следующее повторение")
    added_at = models.DateTimeField(auto_now_add=True, verbose_name="Добавлено")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Слово студента"
        verbose_name_plural = "Слова студентов"
        ordering = ['-added_at']
        unique_together = ['user', 'word']
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['user', 'next_review']),
        ]

    def __str__(self):
        return f"{self.user.username} — {self.word.word} ({self.get_status_display()})"

    @property
    def is_due(self):
        if self.next_review is None:
            return True
        return self.next_review <= timezone.now()

    @property
    def accuracy(self):
        total = self.correct_count + self.wrong_count
        if total == 0:
            return 0
        return round(self.correct_count / total * 100)

    def apply_review(self, quality):
        """
        Применяет результат повторения по алгоритму SM-2 и возвращает кол-во начисленных XP.

        quality:
            'again' (0) — снова
            'hard'  (3) — сложно
            'good'  (4) — хорошо
            'easy'  (5) — легко
        """
        quality_map = {'again': 0, 'hard': 3, 'good': 4, 'easy': 5}
        q = quality_map.get(quality, 4)

        now = timezone.now()
        self.last_reviewed = now

        if q < 3:
            # Неправильный ответ — сбрасываем прогресс, повтор сегодня
            self.wrong_count += 1
            self.repetitions = 0
            self.interval = 0
            self.status = 'learning'
            self.next_review = now
            xp = 0
        else:
            self.correct_count += 1
            # Обновляем ease factor по формуле SM-2
            self.ease_factor = max(
                1.3,
                self.ease_factor + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
            )

            if self.repetitions == 0:
                self.interval = 1 if q == 4 else (4 if q == 5 else 1)
            elif self.repetitions == 1:
                self.interval = 3
            elif self.repetitions == 2:
                self.interval = 7
            elif self.repetitions == 3:
                self.interval = 16
            else:
                self.interval = int(round(self.interval * self.ease_factor))

            self.repetitions += 1
            self.next_review = now + timedelta(days=self.interval)

            # Статус: выучено после устойчивого интервала
            if self.interval >= 35 or self.repetitions >= 5:
                self.status = 'learned'
            else:
                self.status = 'due'

            xp = 5 if q == 5 else 4 if q == 4 else 2

        self.save()
        return xp
