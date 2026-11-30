from django.db import models
from django.conf import settings
from django.utils import timezone
from teachers.models import Course, Module, ModuleItem, Lesson, Exercise, ExerciseItem, Test, TestQuestion, Video, Material
import json


class StudentProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='student_profile')
    avatar = models.ImageField(upload_to='students/avatars/', blank=True, null=True)
    bio = models.TextField(blank=True, verbose_name="О себе")
    xp_points = models.PositiveIntegerField(default=0, verbose_name="Очки опыта")
    streak_days = models.PositiveIntegerField(default=0, verbose_name="Дни подряд")
    last_activity = models.DateTimeField(null=True, blank=True)
    has_seen_tour = models.BooleanField(default=False, verbose_name="Просмотрел онбординг")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Профиль студента"
        verbose_name_plural = "Профили студентов"

    def __str__(self):
        return f"Профиль {self.user.username}"

    def update_streak(self):
        now = timezone.now()
        if self.last_activity:
            diff = (now.date() - self.last_activity.date()).days
            if diff == 0:
                pass
            elif diff == 1:
                self.streak_days += 1
            else:
                self.streak_days = 1
        else:
            self.streak_days = 1
        self.last_activity = now
        self.save(update_fields=['streak_days', 'last_activity'])

    def add_xp(self, points):
        self.xp_points += points
        self.save(update_fields=['xp_points'])

    def get_level(self):
        xp = self.xp_points
        level = 1
        xp_needed = 100
        while xp >= xp_needed:
            xp -= xp_needed
            level += 1
            xp_needed = int(xp_needed * 1.5)
        return level

    def get_xp_for_next_level(self):
        xp = self.xp_points
        xp_needed = 100
        level = 1
        while xp >= xp_needed:
            xp -= xp_needed
            level += 1
            xp_needed = int(xp_needed * 1.5)
        return xp_needed

    def get_current_level_xp(self):
        xp = self.xp_points
        xp_needed = 100
        while xp >= xp_needed:
            xp -= xp_needed
            xp_needed = int(xp_needed * 1.5)
        return xp


class CourseEnrollment(models.Model):
    STATUS_CHOICES = [
        ('active', 'Активный'),
        ('completed', 'Завершен'),
        ('paused', 'Приостановлен'),
    ]

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='enrollments')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='enrollments')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    enrolled_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    progress_percent = models.PositiveIntegerField(default=0)
    last_accessed = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Запись на курс"
        verbose_name_plural = "Записи на курсы"
        unique_together = ['student', 'course']
        ordering = ['-enrolled_at']

    def __str__(self):
        return f"{self.student.username} - {self.course.title}"

    def update_progress(self):
        total_items = self.course.get_total_items_count()
        if total_items == 0:
            self.progress_percent = 0
        else:
            completed_items = ItemProgress.objects.filter(
                enrollment=self,
                is_completed=True
            ).count()
            self.progress_percent = int((completed_items / total_items) * 100)

        if self.progress_percent == 100 and self.status != 'completed':
            self.status = 'completed'
            self.completed_at = timezone.now()

        self.save(update_fields=['progress_percent', 'status', 'completed_at'])

    def get_next_item(self):
        for module in self.course.modules.order_by('order'):
            for item in module.items.order_by('order'):
                progress = ItemProgress.objects.filter(
                    enrollment=self,
                    module_item=item
                ).first()
                if not progress or not progress.is_completed:
                    return item
        return None

    def can_access_item(self, item):
        """Может ли студент открыть элемент — с учётом режима курса.

        Режимы (course.unlock_mode):
        - 'free'       — всё открыто всегда;
        - 'module'     — открыт весь текущий модуль, следующий модуль
                         открывается после завершения всех элементов текущего;
        - 'sequential' — классика: строго по одному, друг за другом.
        Элемент с флагом is_always_open открыт в любом режиме.
        """
        if getattr(item, 'is_always_open', False):
            return True

        mode = getattr(self.course, 'unlock_mode', 'sequential')

        if mode == 'free':
            return True

        completed_ids = set(
            ItemProgress.objects.filter(
                enrollment=self, is_completed=True
            ).values_list('module_item_id', flat=True)
        )

        if mode == 'module':
            for module in self.course.modules.order_by('order'):
                if module.pk == item.module_id:
                    return True
                for module_item in module.items.order_by('order'):
                    if getattr(module_item, 'is_always_open', False):
                        continue
                    if module_item.pk not in completed_ids:
                        return False
            return True

        for module in self.course.modules.order_by('order'):
            for module_item in module.items.order_by('order'):
                if module_item.pk == item.pk:
                    return True
                if getattr(module_item, 'is_always_open', False):
                    continue
                if module_item.pk not in completed_ids:
                    return False
        return True

    def get_locked_item_ids(self):
        """Множество id заблокированных элементов курса — за один проход."""
        mode = getattr(self.course, 'unlock_mode', 'sequential')
        if mode == 'free':
            return set()

        completed_ids = set(
            ItemProgress.objects.filter(
                enrollment=self, is_completed=True
            ).values_list('module_item_id', flat=True)
        )

        locked = set()

        if mode == 'module':
            prev_modules_done = True
            for module in self.course.modules.order_by('order'):
                items = list(module.items.order_by('order'))
                if not prev_modules_done:
                    for it in items:
                        if not getattr(it, 'is_always_open', False):
                            locked.add(it.pk)
                else:
                    for it in items:
                        if getattr(it, 'is_always_open', False):
                            continue
                        if it.pk not in completed_ids:
                            prev_modules_done = False
            return locked

        found_uncompleted = False
        for module in self.course.modules.order_by('order'):
            for it in module.items.order_by('order'):
                if getattr(it, 'is_always_open', False):
                    continue
                if it.pk in completed_ids:
                    continue
                if not found_uncompleted:
                    found_uncompleted = True
                else:
                    locked.add(it.pk)
        return locked


class ItemProgress(models.Model):
    enrollment = models.ForeignKey(CourseEnrollment, on_delete=models.CASCADE, related_name='item_progress')
    module_item = models.ForeignKey(ModuleItem, on_delete=models.CASCADE, related_name='progress_records')
    is_completed = models.BooleanField(default=False)
    score = models.PositiveIntegerField(default=0)
    max_score = models.PositiveIntegerField(default=100)
    attempts = models.PositiveIntegerField(default=0)
    time_spent = models.PositiveIntegerField(default=0, verbose_name="Время (сек)")
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Прогресс по элементу"
        verbose_name_plural = "Прогресс по элементам"
        unique_together = ['enrollment', 'module_item']

    def __str__(self):
        return f"{self.enrollment.student.username} - {self.module_item.title}"

    def mark_completed(self, score=100):
        first_completion = not self.is_completed

        self.is_completed = True
        self.score = max(self.score, score) if not first_completion else score
        self.completed_at = timezone.now()
        self.attempts += 1
        self.save()

        self.enrollment.update_progress()

        if not first_completion:
            return

        try:
            profile = self.enrollment.student.student_profile
            xp_earned = self.module_item.get_points()
            profile.add_xp(xp_earned)
            profile.update_streak()
        except StudentProfile.DoesNotExist:
            pass


class TestAttempt(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='test_attempts')
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name='attempts')
    enrollment = models.ForeignKey(CourseEnrollment, on_delete=models.CASCADE, related_name='test_attempts', null=True, blank=True)
    score = models.PositiveIntegerField(default=0)
    max_score = models.PositiveIntegerField(default=0)
    percentage = models.PositiveIntegerField(default=0)
    is_passed = models.BooleanField(default=False)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    time_spent = models.PositiveIntegerField(default=0, verbose_name="Время (сек)")

    class Meta:
        verbose_name = "Попытка теста"
        verbose_name_plural = "Попытки тестов"
        ordering = ['-started_at']

    def __str__(self):
        return f"{self.student.username} - {self.test.title} ({self.percentage}%)"

    def calculate_results(self):
        total_points = self.test.get_total_points()
        earned_points = sum(
            ans.question.points
            for ans in self.answers.filter(is_correct=True)
        )

        self.max_score = total_points
        self.score = earned_points
        self.percentage = int((earned_points / total_points * 100)) if total_points > 0 else 0
        self.is_passed = self.percentage >= self.test.passing_score
        self.save(update_fields=['score', 'max_score', 'percentage', 'is_passed'])


class TestAnswerSubmission(models.Model):
    attempt = models.ForeignKey(TestAttempt, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(TestQuestion, on_delete=models.CASCADE)
    selected_answers = models.JSONField(default=list)
    text_answer = models.TextField(blank=True, default='')
    is_correct = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Ответ на вопрос"
        verbose_name_plural = "Ответы на вопросы"

    def __str__(self):
        return f"{self.attempt.student.username} - Q{self.question.pk}"

    def check_answer(self):
        if self.question.question_type == 'text':
            correct_answer = self.question.answers.filter(is_correct=True).first()
            if correct_answer:
                self.is_correct = self.text_answer.strip().lower() == correct_answer.answer_text.strip().lower()

        elif self.question.question_type == 'true_false':
            correct_answer = self.question.answers.filter(is_correct=True).first()
            if correct_answer:
                selected_answer_id = self.selected_answers[0] if self.selected_answers else None
                if selected_answer_id:
                    selected_answer = self.question.answers.filter(pk=selected_answer_id).first()
                    self.is_correct = selected_answer and selected_answer.is_correct
                else:
                    self.is_correct = False

        elif self.question.question_type == 'fill_blank':
            try:
                user_answers = json.loads(self.text_answer) if self.text_answer else {}
                correct_answers = {}
                for answer in self.question.answers.filter(is_correct=True).order_by('order'):
                    correct_answers[str(answer.order)] = answer.answer_text

                all_correct = True
                for i in range(len(correct_answers)):
                    user_val = user_answers.get(str(i), '')
                    correct_val = correct_answers.get(str(i), '')
                    if user_val != correct_val:
                        all_correct = False
                        break
                self.is_correct = all_correct
            except Exception:
                self.is_correct = False

        elif self.question.question_type == 'matching':
            # FIX: источник правды — question.config['pairs'] (то же, что рендерит
            # фронт в test_take.html). Раньше код читал answers.answer_text с
            # разделителем "→", из-за чего проверка всегда давала «неверно»,
            # если учитель заполнил только config.pairs через форму.
            try:
                user_matches = json.loads(self.text_answer) if self.text_answer else {}
                if not isinstance(user_matches, dict):
                    user_matches = {}

                config = self.question.config or {}
                config_pairs = config.get('pairs', []) or []

                correct_pairs = {}
                if config_pairs:
                    for p in config_pairs:
                        left = str(p.get('left', '')).strip()
                        right = str(p.get('right', '')).strip()
                        if left:
                            correct_pairs[left] = right
                else:
                    # Фолбэк на старый формат answers ("left → right")
                    for answer in self.question.answers.filter(is_correct=True).order_by('order'):
                        pair_str = answer.answer_text or ''
                        if '→' in pair_str:
                            parts = pair_str.split('→', 1)
                            left = parts[0].strip()
                            right = parts[1].strip() if len(parts) > 1 else ''
                            if left:
                                correct_pairs[left] = right

                if not correct_pairs:
                    self.is_correct = False
                else:
                    all_correct = (
                        len(user_matches) == len(correct_pairs)
                        and all(
                            str(user_matches.get(k, '')).strip() == v
                            for k, v in correct_pairs.items()
                        )
                    )
                    self.is_correct = all_correct
            except Exception:
                self.is_correct = False

        elif self.question.question_type == 'ordering':
            try:
                user_order_data = json.loads(self.text_answer) if self.text_answer else []

                config = self.question.config
                items = config.get('items', [])
                correct_order = [item['text'] for item in items]

                if isinstance(user_order_data, list):
                    self.is_correct = (user_order_data == correct_order)
                else:
                    correct_order_from_answers = []
                    for answer in self.question.answers.filter(is_correct=True).order_by('order'):
                        correct_order_from_answers.append(answer.answer_text)

                    if items:
                        order_map = {}
                        for key, value in user_order_data.items():
                            if '_order_' in key:
                                parts = key.split('_order_')
                                if len(parts) == 2:
                                    try:
                                        item_index = int(parts[1]) - 1
                                        order_map[item_index] = int(value)
                                    except ValueError:
                                        pass

                        sorted_items = sorted(items, key=lambda x: order_map.get(items.index(x), 999))
                        user_order_old = [item['text'] for item in sorted_items]
                        self.is_correct = (user_order_old == correct_order_from_answers)
                    else:
                        self.is_correct = False
            except Exception:
                self.is_correct = False

        else:
            correct_ids = set(
                self.question.answers.filter(is_correct=True).values_list('id', flat=True)
            )
            selected_ids = set(self.selected_answers)
            self.is_correct = correct_ids == selected_ids

        self.save(update_fields=['is_correct'])
        return self.is_correct


class ExerciseAttempt(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='exercise_attempts')
    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name='attempts')
    enrollment = models.ForeignKey(CourseEnrollment, on_delete=models.CASCADE, related_name='exercise_attempts', null=True, blank=True)
    score = models.PositiveIntegerField(default=0)
    max_score = models.PositiveIntegerField(default=0)
    percentage = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    time_spent = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Попытка упражнения"
        verbose_name_plural = "Попытки упражнений"
        ordering = ['-started_at']

    def __str__(self):
        return f"{self.student.username} - {self.exercise.title}"


class ExerciseItemAttempt(models.Model):
    attempt = models.ForeignKey(ExerciseAttempt, on_delete=models.CASCADE, related_name='item_attempts')
    exercise_item = models.ForeignKey(ExerciseItem, on_delete=models.CASCADE)
    user_answer = models.TextField()
    is_correct = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Ответ на элемент упражнения"
        verbose_name_plural = "Ответы на элементы упражнений"

    def check_answer(self):
        correct_answer = self.exercise_item.answer.strip().lower()
        user_answer = self.user_answer.strip().lower()

        config = self.attempt.exercise.get_config()
        case_sensitive = config.get('case_sensitive', False)

        if case_sensitive:
            self.is_correct = self.exercise_item.answer.strip() == self.user_answer.strip()
        else:
            self.is_correct = correct_answer == user_answer

        self.save(update_fields=['is_correct'])
        return self.is_correct


class VideoProgress(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='video_progress')
    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='progress')
    enrollment = models.ForeignKey(CourseEnrollment, on_delete=models.CASCADE, related_name='video_progress', null=True, blank=True)
    watched_seconds = models.PositiveIntegerField(default=0)
    total_seconds = models.PositiveIntegerField(default=0)
    is_completed = models.BooleanField(default=False)
    last_position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Прогресс просмотра видео"
        verbose_name_plural = "Прогресс просмотра видео"
        unique_together = ['student', 'video', 'enrollment']

    def __str__(self):
        return f"{self.student.username} - {self.video.title}"

    def update_progress(self, current_position, total_duration):
        self.last_position = current_position
        self.total_seconds = total_duration

        if current_position > self.watched_seconds:
            self.watched_seconds = current_position

        if total_duration > 0 and (self.watched_seconds / total_duration) >= 0.9:
            self.is_completed = True

        self.save(update_fields=['last_position', 'total_seconds', 'watched_seconds', 'is_completed'])


class Achievement(models.Model):
    CONDITION_CHOICES = [
        ('register', 'Зарегистрироваться на платформе'),
        ('upload_avatar', 'Загрузить аватар в профиле'),
        ('fill_bio', 'Заполнить описание о себе'),
        ('enroll_1_course', 'Записаться на 1 курс'),
        ('enroll_3_courses', 'Записаться на 3 курса'),
        ('enroll_5_courses', 'Записаться на 5 курсов'),
        ('enroll_10_courses', 'Записаться на 10 курсов'),
        ('complete_1_course', 'Завершить 1 курс'),
        ('complete_3_courses', 'Завершить 3 курса'),
        ('complete_5_courses', 'Завершить 5 курсов'),
        ('complete_10_courses', 'Завершить 10 курсов'),
        ('complete_1_lesson', 'Пройти 1 урок'),
        ('complete_5_lessons', 'Пройти 5 уроков'),
        ('complete_10_lessons', 'Пройти 10 уроков'),
        ('complete_25_lessons', 'Пройти 25 уроков'),
        ('complete_50_lessons', 'Пройти 50 уроков'),
        ('complete_100_lessons', 'Пройти 100 уроков'),
        ('complete_1_test', 'Пройти 1 тест'),
        ('complete_5_tests', 'Пройти 5 тестов'),
        ('complete_10_tests', 'Пройти 10 тестов'),
        ('complete_25_tests', 'Пройти 25 тестов'),
        ('complete_50_tests', 'Пройти 50 тестов'),
        ('perfect_1_test', 'Пройти 1 тест на 100%'),
        ('perfect_5_tests', 'Пройти 5 тестов на 100%'),
        ('perfect_10_tests', 'Пройти 10 тестов на 100%'),
        ('perfect_25_tests', 'Пройти 25 тестов на 100%'),
        ('complete_1_exercise', 'Выполнить 1 упражнение'),
        ('complete_5_exercises', 'Выполнить 5 упражнений'),
        ('complete_10_exercises', 'Выполнить 10 упражнений'),
        ('complete_25_exercises', 'Выполнить 25 упражнений'),
        ('complete_50_exercises', 'Выполнить 50 упражнений'),
        ('watch_1_video', 'Посмотреть 1 видео'),
        ('watch_5_videos', 'Посмотреть 5 видео'),
        ('watch_10_videos', 'Посмотреть 10 видео'),
        ('watch_25_videos', 'Посмотреть 25 видео'),
        ('watch_50_videos', 'Посмотреть 50 видео'),
        ('streak_3_days', 'Заниматься 3 дня подряд'),
        ('streak_7_days', 'Заниматься 7 дней подряд'),
        ('streak_14_days', 'Заниматься 14 дней подряд'),
        ('streak_30_days', 'Заниматься 30 дней подряд'),
        ('streak_60_days', 'Заниматься 60 дней подряд'),
        ('streak_100_days', 'Заниматься 100 дней подряд'),
        ('earn_100_xp', 'Набрать 100 XP'),
        ('earn_500_xp', 'Набрать 500 XP'),
        ('earn_1000_xp', 'Набрать 1000 XP'),
        ('earn_5000_xp', 'Набрать 5000 XP'),
        ('earn_10000_xp', 'Набрать 10000 XP'),
        ('reach_level_5', 'Достичь 5 уровня'),
        ('reach_level_10', 'Достичь 10 уровня'),
        ('reach_level_20', 'Достичь 20 уровня'),
        ('reach_level_50', 'Достичь 50 уровня'),
        ('fast_test', 'Пройти тест менее чем за 2 минуты'),
        ('fast_lesson', 'Завершить урок менее чем за 5 минут'),
        ('night_owl', 'Заниматься после полуночи'),
        ('early_bird', 'Заниматься до 6 утра'),
    ]

    RARITY_CHOICES = [
        ('common', 'Обычное'),
        ('uncommon', 'Необычное'),
        ('rare', 'Редкое'),
        ('epic', 'Эпическое'),
        ('legendary', 'Легендарное'),
    ]

    name = models.CharField(max_length=100, verbose_name="Название")
    description = models.TextField(verbose_name="Описание")
    condition = models.CharField(max_length=50, choices=CONDITION_CHOICES, unique=True, verbose_name="Условие получения")
    icon = models.ImageField(upload_to='achievements/icons/', blank=True, null=True, verbose_name="Иконка")
    icon_emoji = models.CharField(max_length=10, default='🏆', verbose_name="Эмодзи иконка")
    rarity = models.CharField(max_length=20, choices=RARITY_CHOICES, default='common', verbose_name="Редкость")
    xp_reward = models.PositiveIntegerField(default=0, verbose_name="Награда XP")
    is_active = models.BooleanField(default=True, verbose_name="Активно")
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок сортировки")
    created_at = models.DateTimeField(default=timezone.now, verbose_name="Дата создания")

    class Meta:
        verbose_name = "Достижение"
        verbose_name_plural = "Достижения"
        ordering = ['order', 'name']

    def __str__(self):
        return self.name

    def get_condition_display_text(self):
        return dict(self.CONDITION_CHOICES).get(self.condition, self.condition)

    def get_rarity_color(self):
        colors = {
            'common': '#9CA3AF',
            'uncommon': '#22C55E',
            'rare': '#3B82F6',
            'epic': '#A855F7',
            'legendary': '#F59E0B',
        }
        return colors.get(self.rarity, '#9CA3AF')


class StudentAchievement(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='achievements')
    achievement = models.ForeignKey(Achievement, on_delete=models.CASCADE)
    earned_at = models.DateTimeField(auto_now_add=True)
    is_seen = models.BooleanField(default=False, verbose_name="Просмотрено")

    class Meta:
        verbose_name = "Достижение студента"
        verbose_name_plural = "Достижения студентов"
        unique_together = ['student', 'achievement']

    def __str__(self):
        return f"{self.student.username} - {self.achievement.name}"


class Notification(models.Model):
    NOTIFICATION_TYPE_CHOICES = [
        ('info', 'Информация'),
        ('success', 'Успех'),
        ('achievement', 'Достижение'),
        ('reminder', 'Напоминание'),
        ('system', 'Системное'),
        ('warning', 'Предупреждение'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='student_notifications')
    title = models.CharField(max_length=200)
    message = models.TextField()
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPE_CHOICES, default='info')
    is_read = models.BooleanField(default=False)
    link = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Уведомление"
        verbose_name_plural = "Уведомления"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'is_read']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.title}"


class NotificationBroadcast(models.Model):
    """Рассылка уведомлений из админки: всем пользователям или выбранным."""

    AUDIENCE_CHOICES = [
        ('all', 'Все пользователи'),
        ('students', 'Только студенты'),
        ('teachers', 'Только преподаватели'),
        ('selected', 'Выбранные пользователи'),
    ]

    title = models.CharField(max_length=200, verbose_name="Заголовок")
    message = models.TextField(verbose_name="Текст уведомления")
    notification_type = models.CharField(
        max_length=20,
        choices=Notification.NOTIFICATION_TYPE_CHOICES,
        default='system',
        verbose_name="Тип (значок)",
    )
    link = models.CharField(
        max_length=500, blank=True,
        verbose_name="Ссылка",
        help_text="Необязательно. Например /students/courses/ — кнопка «Перейти» в виджете.",
    )
    audience = models.CharField(
        max_length=20, choices=AUDIENCE_CHOICES, default='all',
        verbose_name="Аудитория",
    )
    recipients = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True,
        related_name='notification_broadcasts',
        verbose_name="Получатели",
        help_text="Заполняется только если аудитория — «Выбранные пользователи».",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='sent_broadcasts',
        verbose_name="Отправитель",
    )
    sent_at = models.DateTimeField(null=True, blank=True, verbose_name="Отправлено")
    sent_count = models.PositiveIntegerField(default=0, verbose_name="Кол-во получателей")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Рассылка уведомлений"
        verbose_name_plural = "Рассылки уведомлений"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} ({self.get_audience_display()})"

    @property
    def is_sent(self):
        return self.sent_at is not None

    def get_recipients_queryset(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        qs = User.objects.filter(is_active=True)
        if self.audience == 'students':
            qs = qs.filter(is_teacher=False, is_superuser=False)
        elif self.audience == 'teachers':
            qs = qs.filter(is_teacher=True)
        elif self.audience == 'selected':
            qs = self.recipients.filter(is_active=True)
        return qs

    def send(self):
        """Создаёт Notification каждому получателю. Повторно не отправляет."""
        if self.is_sent:
            return 0
        users = list(self.get_recipients_queryset())
        Notification.objects.bulk_create([
            Notification(
                user=u,
                title=self.title,
                message=self.message,
                notification_type=self.notification_type,
                link=self.link,
            )
            for u in users
        ], batch_size=500)
        self.sent_at = timezone.now()
        self.sent_count = len(users)
        self.save(update_fields=['sent_at', 'sent_count'])
        return self.sent_count


class SecurityViolation(models.Model):
    VIOLATION_TYPES = [
        ('screenshot', 'Попытка скриншота'),
        ('copy', 'Попытка копирования'),
        ('tab_switch', 'Переключение вкладки'),
        ('devtools', 'Открытие инструментов разработчика'),
        ('paste', 'Попытка вставки'),
        ('print', 'Попытка печати'),
        ('save', 'Попытка сохранения страницы'),
        ('context_menu', 'Вызов контекстного меню'),
        ('select_text', 'Попытка выделения текста'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='security_violations')
    test = models.ForeignKey(Test, on_delete=models.CASCADE, null=True, blank=True, related_name='security_violations')
    attempt = models.ForeignKey('TestAttempt', on_delete=models.CASCADE, null=True, blank=True, related_name='security_violations')
    violation_type = models.CharField(max_length=30, choices=VIOLATION_TYPES)
    violation_count = models.PositiveIntegerField(default=1)
    last_attempt = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    user_agent = models.TextField(blank=True, verbose_name="User Agent")
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = "Нарушение безопасности"
        verbose_name_plural = "Нарушения безопасности"
        ordering = ['-last_attempt']
        unique_together = ['user', 'test', 'attempt', 'violation_type']

    def __str__(self):
        return f"{self.user.username} - {self.get_violation_type_display()} - {self.violation_count} раз(а)"

    def increment_count(self):
        self.violation_count += 1
        self.last_attempt = timezone.now()
        self.save(update_fields=['violation_count', 'last_attempt'])


# =============================================================================
# МОДЕЛЬ ДЛЯ ЗАПИСЕЙ ПРОИЗНОШЕНИЯ (SPEAKING)
# =============================================================================
class SpeakingRecording(models.Model):
    """Хранит аудиозаписи студента для упражнения «Произношение» (speaking)."""
    attempt = models.ForeignKey(
        'ExerciseAttempt',
        on_delete=models.CASCADE,
        related_name='speaking_recordings',
        verbose_name="Попытка упражнения",
    )
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок фразы")
    phrase_text = models.TextField(blank=True, verbose_name="Текст фразы")
    audio = models.FileField(
        upload_to='students/speaking/%Y/%m/',
        verbose_name="Аудиозапись",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Запись произношения"
        verbose_name_plural = "Записи произношения"
        ordering = ['order']

    def __str__(self):
        return f"{self.attempt} — фраза {self.order + 1}"