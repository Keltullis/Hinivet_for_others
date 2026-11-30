"""
Модели живых уроков.

Ключевые отличия от старой версии:
- scheduled_date + start_time объединены в одно поле scheduled_at (DateTimeField).
  Это убирает целый класс багов с часовыми поясами и «странным временем».
- Добавлена длительность урока (duration_minutes) — студенты видят, сколько
  урок продлится, а системе проще понимать «урок должен был закончиться».
- LessonParticipant накапливает реальное время присутствия (total_seconds),
  а не только флаг is_online — это честная посещаемость.
- Статусы и переходы между ними — только через методы start()/finish()/cancel(),
  никакой магии «открыл страницу — урок сам начался».
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from teachers.models import Course, TeacherMaterial


class LiveLesson(models.Model):
    """Урок в реальном времени, привязанный к курсу преподавателя."""

    STATUS_SCHEDULED = "scheduled"
    STATUS_LIVE = "live"
    STATUS_FINISHED = "finished"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_SCHEDULED, "Запланирован"),
        (STATUS_LIVE, "Идёт сейчас"),
        (STATUS_FINISHED, "Завершён"),
        (STATUS_CANCELLED, "Отменён"),
    ]

    # За сколько минут до начала студент может войти в комнату ожидания
    JOIN_BEFORE_MINUTES = 30
    # За сколько минут до начала плашка переключается в «скоро начнётся»
    SOON_WINDOW_MINUTES = 15

    room_code = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="live_lessons"
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="live_lessons"
    )
    title = models.CharField(max_length=200, verbose_name="Название урока")
    description = models.TextField(blank=True, verbose_name="Описание")
    conference_url = models.URLField(verbose_name="Ссылка на конференцию")
    scheduled_at = models.DateTimeField(verbose_name="Дата и время начала")
    duration_minutes = models.PositiveIntegerField(
        default=60, verbose_name="Длительность (мин)"
    )
    materials = models.ManyToManyField(
        TeacherMaterial,
        blank=True,
        related_name="live_lessons",
        verbose_name="Прикреплённые материалы",
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_SCHEDULED
    )
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Урок в реальном времени"
        verbose_name_plural = "Уроки в реальном времени"
        ordering = ["scheduled_at"]
        indexes = [
            models.Index(fields=["course", "status"]),
            models.Index(fields=["scheduled_at"]),
        ]

    def __str__(self):
        return f"{self.title} ({self.course.title})"

    # ------------------------------------------------------------------
    # Состояние
    # ------------------------------------------------------------------

    @property
    def is_active(self):
        """Урок ещё не прошёл (запланирован или идёт)."""
        return self.status in (self.STATUS_SCHEDULED, self.STATUS_LIVE)

    def seconds_to_start(self):
        """Сколько секунд осталось до начала (может быть отрицательным)."""
        return (self.scheduled_at - timezone.now()).total_seconds()

    def computed_state(self):
        """
        Состояние для плашек/комнаты (всегда считается на сервере):
        - 'live'      — урок идёт
        - 'finished'  — завершён
        - 'cancelled' — отменён
        - 'waiting'   — время наступило, ждём, пока преподаватель запустит
        - 'soon'      — начнётся в ближайшие SOON_WINDOW_MINUTES минут
        - 'today'     — сегодня, но позже
        - 'upcoming'  — не сегодня
        """
        if self.status == self.STATUS_LIVE:
            return "live"
        if self.status == self.STATUS_FINISHED:
            return "finished"
        if self.status == self.STATUS_CANCELLED:
            return "cancelled"

        diff = self.seconds_to_start()
        if diff <= 0:
            return "waiting"
        if diff <= self.SOON_WINDOW_MINUTES * 60:
            return "soon"
        now_local = timezone.localtime()
        start_local = timezone.localtime(self.scheduled_at)
        if now_local.date() == start_local.date():
            return "today"
        return "upcoming"

    def student_can_enter(self):
        """Студент может войти в комнату (в т.ч. в комнату ожидания)."""
        if self.status == self.STATUS_LIVE:
            return True
        if self.status != self.STATUS_SCHEDULED:
            return False
        return self.seconds_to_start() <= self.JOIN_BEFORE_MINUTES * 60

    # ------------------------------------------------------------------
    # Переходы статусов (единственный легальный способ менять статус)
    # ------------------------------------------------------------------

    def start(self):
        if self.status != self.STATUS_SCHEDULED:
            return
        self.status = self.STATUS_LIVE
        self.started_at = timezone.now()
        self.save(update_fields=["status", "started_at", "updated_at"])

    def finish(self):
        if self.status == self.STATUS_FINISHED:
            return
        self.status = self.STATUS_FINISHED
        self.ended_at = timezone.now()
        self.save(update_fields=["status", "ended_at", "updated_at"])
        # закрыть все онлайн-сессии участников и зачесть им время
        now = timezone.now()
        for p in self.participants.filter(is_online=True):
            p.close_session(now)

    def cancel(self):
        if self.status != self.STATUS_SCHEDULED:
            return
        self.status = self.STATUS_CANCELLED
        self.save(update_fields=["status", "updated_at"])

class LessonParticipant(models.Model):
    """Студент, подключавшийся к живому уроку. Копит реальное время присутствия."""

    lesson = models.ForeignKey(
        LiveLesson, on_delete=models.CASCADE, related_name="participants"
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="live_lesson_participations",
    )
    joined_at = models.DateTimeField(default=timezone.now, verbose_name="Первый вход")
    last_joined_at = models.DateTimeField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)
    is_online = models.BooleanField(default=False)
    total_seconds = models.PositiveIntegerField(
        default=0, verbose_name="Время в уроке (сек)"
    )

    class Meta:
        verbose_name = "Участник урока"
        verbose_name_plural = "Участники уроков"
        unique_together = ["lesson", "student"]
        ordering = ["joined_at"]

    def __str__(self):
        return f"{self.student} @ {self.lesson.title}"

    @property
    def display_name(self):
        full = f"{self.student.first_name} {self.student.last_name}".strip()
        return full or self.student.username

    @property
    def minutes_in_lesson(self):
        """Сколько минут студент реально провёл на уроке (учёт незакрытой сессии)."""
        return self.current_total_seconds() // 60

    def _session_start(self):
        """Начало текущей сессии, обрезанное по фактическому старту урока.

        Время, проведённое в комнате ожидания (до того как преподаватель
        нажал «Начать урок»), НЕ засчитывается в посещаемость.
        """
        start = self.last_joined_at
        if start is None:
            return None
        lesson_started = self.lesson.started_at
        if lesson_started is None:
            # Урок ещё не начался — присутствие пока не тикает
            return None
        if lesson_started > start:
            start = lesson_started
        return start

    def _session_seconds(self, now):
        """Секунды текущей открытой сессии на момент now (с защитами)."""
        start = self._session_start()
        if start is None:
            return 0
        # Не считать время после фактического конца урока
        end = now
        if self.lesson.ended_at and self.lesson.ended_at < end:
            end = self.lesson.ended_at
        seconds = max(0, int((end - start).total_seconds()))
        # Страховка от «зависших» сессий (рестарт сервера, обрыв без
        # disconnect): одна сессия не длиннее двух длительностей урока.
        cap = max(10, (self.lesson.duration_minutes or 60)) * 60 * 2
        return min(seconds, cap)

    def open_session(self):
        """Студент подключился (WebSocket connect)."""
        # Реконнект без корректного дисконнекта: сначала честно зачесть
        # предыдущую сессию, иначе её время потеряется или задвоится.
        if self.is_online and self.last_joined_at:
            self.close_session()
        self.is_online = True
        self.last_joined_at = timezone.now()
        self.left_at = None
        self.save(update_fields=["is_online", "last_joined_at", "left_at"])

    def close_session(self, now=None):
        """Студент отключился — зачесть время присутствия."""
        now = now or timezone.now()
        self.total_seconds += self._session_seconds(now)
        self.is_online = False
        self.left_at = now
        self.save(update_fields=["is_online", "left_at", "total_seconds"])

    def current_total_seconds(self):
        """Время присутствия с учётом текущей открытой сессии."""
        total = self.total_seconds
        if self.is_online:
            total += self._session_seconds(timezone.now())
        return total


class LiveQuiz(models.Model):
    """Живая викторина в рамках урока (стиль Kahoot)."""

    STATUS_DRAFT = "draft"
    STATUS_LOBBY = "lobby"
    STATUS_QUESTION = "question"
    STATUS_REVEAL = "reveal"
    STATUS_FINISHED = "finished"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Черновик"),
        (STATUS_LOBBY, "Лобби ожидания"),
        (STATUS_QUESTION, "Идёт вопрос"),
        (STATUS_REVEAL, "Показ результата"),
        (STATUS_FINISHED, "Завершена"),
    ]
    RUNNING_STATUSES = (STATUS_LOBBY, STATUS_QUESTION, STATUS_REVEAL)

    lesson = models.ForeignKey(
        LiveLesson, on_delete=models.CASCADE, related_name="quizzes"
    )
    title = models.CharField(max_length=200, default="Викторина")
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT
    )
    current_question_index = models.IntegerField(default=-1)
    current_question_started_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Викторина"
        verbose_name_plural = "Викторины"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} — {self.lesson.title}"

    def question_count(self):
        return self.questions.count()

    def current_question(self):
        return self.questions.filter(order=self.current_question_index).first()


class LiveQuizQuestion(models.Model):
    quiz = models.ForeignKey(
        LiveQuiz, on_delete=models.CASCADE, related_name="questions"
    )
    text = models.CharField(max_length=500, verbose_name="Вопрос")
    order = models.PositiveIntegerField(default=0)
    time_limit = models.PositiveIntegerField(
        default=20, verbose_name="Лимит времени (сек)"
    )
    points = models.PositiveIntegerField(default=1000, verbose_name="Максимум баллов")

    class Meta:
        verbose_name = "Вопрос викторины"
        verbose_name_plural = "Вопросы викторины"
        ordering = ["order"]

    def __str__(self):
        return self.text


class LiveQuizOption(models.Model):
    question = models.ForeignKey(
        LiveQuizQuestion, on_delete=models.CASCADE, related_name="options"
    )
    text = models.CharField(max_length=300, verbose_name="Вариант ответа")
    is_correct = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Вариант ответа"
        verbose_name_plural = "Варианты ответа"
        ordering = ["order"]

    def __str__(self):
        return self.text


class LiveQuizParticipant(models.Model):
    quiz = models.ForeignKey(
        LiveQuiz, on_delete=models.CASCADE, related_name="participants"
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="live_quiz_participations",
    )
    score = models.IntegerField(default=0)
    correct_count = models.PositiveIntegerField(default=0)
    joined_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Участник викторины"
        verbose_name_plural = "Участники викторины"
        unique_together = ["quiz", "student"]
        ordering = ["-score"]

    def __str__(self):
        return f"{self.student} — {self.score}"

    @property
    def display_name(self):
        full = f"{self.student.first_name} {self.student.last_name}".strip()
        return full or self.student.username


class LiveQuizAnswer(models.Model):
    quiz = models.ForeignKey(LiveQuiz, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(
        LiveQuizQuestion, on_delete=models.CASCADE, related_name="answers"
    )
    participant = models.ForeignKey(
        LiveQuizParticipant, on_delete=models.CASCADE, related_name="answers"
    )
    selected_option = models.ForeignKey(
        LiveQuizOption, on_delete=models.CASCADE, null=True, blank=True
    )
    is_correct = models.BooleanField(default=False)
    # Время ответа считается НА СЕРВЕРЕ (от старта вопроса до получения ответа),
    # клиентское время больше не используется — накрутить очки нельзя.
    time_taken = models.FloatField(default=0, verbose_name="Время ответа (сек)")
    points_awarded = models.IntegerField(default=0)
    answered_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Ответ в викторине"
        verbose_name_plural = "Ответы в викторине"
        unique_together = ["question", "participant"]
        ordering = ["answered_at"]

    def __str__(self):
        mark = "✓" if self.is_correct else "✗"
        return f"{self.participant} -> {self.question} ({mark})"


class LessonReview(models.Model):
    """Отзыв студента после завершения урока."""

    lesson = models.ForeignKey(
        LiveLesson, on_delete=models.CASCADE, related_name="reviews"
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lesson_reviews",
    )
    rating = models.PositiveSmallIntegerField(verbose_name="Оценка (1-5)")
    comment = models.TextField(blank=True, verbose_name="Отзыв")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Отзыв об уроке"
        verbose_name_plural = "Отзывы об уроках"
        unique_together = ["lesson", "student"]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} — {self.rating}★ ({self.lesson.title})"
