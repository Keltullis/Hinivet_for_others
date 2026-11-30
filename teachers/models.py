from django.db import models
from django.conf import settings
from django.utils import timezone
from django.core.validators import MinValueValidator, MaxValueValidator
import uuid
import json


# ---------------------------------------------------------------------------
# Мягкое удаление (корзина)
# ---------------------------------------------------------------------------

class SoftDeleteQuerySet(models.QuerySet):
    """QuerySet с поддержкой мягкого удаления."""

    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def dead(self):
        return self.filter(deleted_at__isnull=False)

    def delete(self):
        """Массовое удаление через queryset — тоже мягкое."""
        return super().update(deleted_at=timezone.now())

    def hard_delete(self):
        return super().delete()


class SoftDeleteManager(models.Manager):
    """Менеджер по умолчанию: скрывает удалённые объекты во ВСЕХ запросах
    (включая обратные связи вида course.modules.all())."""

    def get_queryset(self):
        return SoftDeleteQuerySet(self.model, using=self._db).filter(deleted_at__isnull=True)


class AllObjectsManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    """Менеджер для доступа ко всем объектам, включая корзину."""
    pass


class SoftDeleteModel(models.Model):
    """Абстрактная база для контента с корзиной.

    - `Model.objects`      — только живые объекты (используется везде по умолчанию)
    - `Model.all_objects`  — все объекты, включая удалённые (для корзины/восстановления)
    - `obj.soft_delete()`  — переместить в корзину
    - `obj.restore()`      — восстановить из корзины
    """

    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="Удалён")

    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    class Meta:
        abstract = True
        # Обратные связи и каскады работают с базовым менеджером,
        # чтобы FK-целостность не ломалась для объектов в корзине
        base_manager_name = 'all_objects'

    def soft_delete(self):
        if self.deleted_at is None:
            self.deleted_at = timezone.now()
            self.save(update_fields=['deleted_at'])

    def restore(self):
        if self.deleted_at is not None:
            self.deleted_at = None
            self.save(update_fields=['deleted_at'])

    @property
    def is_deleted(self):
        return self.deleted_at is not None


class Course(models.Model):
    VISIBILITY_CHOICES = [
        ('public', 'Открытый'),
        ('private', 'Закрытый (по коду)'),
        ('draft', 'Черновик'),
    ]

    # Режим открытия заданий для студентов
    UNLOCK_MODE_CHOICES = [
        ('sequential', 'По порядку — следующее задание открывается после выполнения предыдущего'),
        ('module', 'По модулям — модули открываются по порядку, задания внутри модуля доступны сразу'),
        ('free', 'Свободный — все задания открыты сразу'),
    ]

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='courses')
    title = models.CharField(max_length=200, verbose_name="Название курса")
    description = models.TextField(blank=True, verbose_name="Описание")
    image = models.ImageField(upload_to='courses/images/', blank=True, null=True)
    visibility = models.CharField(max_length=20, choices=VISIBILITY_CHOICES, default='draft')
    access_code = models.CharField(max_length=10, blank=True, null=True, unique=True, verbose_name="Код доступа")
    unlock_mode = models.CharField(
        max_length=20, choices=UNLOCK_MODE_CHOICES, default='sequential',
        verbose_name="Порядок открытия заданий",
        help_text="Как студенты получают доступ к заданиям курса",
    )
    is_published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Курс"
        verbose_name_plural = "Курсы"
        ordering = ['order', '-created_at']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.visibility == 'private' and not self.access_code:
            self.access_code = self.generate_access_code()
        elif self.visibility != 'private':
            self.access_code = None
        super().save(*args, **kwargs)

    def generate_access_code(self):
        return uuid.uuid4().hex[:8].upper()

    def get_total_items_count(self):
        count = 0
        for module in self.modules.all():
            count += module.items.count()
        return count
    
    def get_total_modules_count(self):
        return self.modules.count()
    
    def get_total_lessons_count(self):
        count = 0
        for module in self.modules.all():
            count += module.items.filter(item_type='lesson').count()
        return count
    
    def get_total_exercises_count(self):
        count = 0
        for module in self.modules.all():
            count += module.items.filter(item_type='exercise').count()
        return count
    
    def get_total_tests_count(self):
        count = 0
        for module in self.modules.all():
            count += module.items.filter(item_type='test').count()
        return count


class Module(SoftDeleteModel):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='modules')
    title = models.CharField(max_length=200, verbose_name="Название модуля")
    description = models.TextField(blank=True, verbose_name="Описание")
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(SoftDeleteModel.Meta):
        verbose_name = "Модуль"
        verbose_name_plural = "Модули"
        ordering = ['order', 'created_at']

    def __str__(self):
        return f"{self.course.title} - {self.title}"
    
    def get_total_items_count(self):
        return self.items.count()


class LessonSession(models.Model):
    """Сессия (занятие) внутри модуля — как урок в Duolingo.

    Преподаватель группирует несколько элементов (упражнения, тест, материал)
    в одну сессию. На дорожке курса студент видит один пункт вместо десятков
    отдельных карточек, а внутри проходит все шаги подряд с финальным
    экраном «Поздравляем».
    """
    ICON_CHOICES = [
        ('star', 'Звезда'),
        ('book', 'Книга'),
        ('dumbbell', 'Тренировка'),
        ('trophy', 'Трофей'),
        ('chat', 'Диалог'),
        ('headphones', 'Аудирование'),
        ('mic', 'Произношение'),
        ('puzzle', 'Головоломка'),
    ]

    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name='sessions')
    title = models.CharField(max_length=200, verbose_name="Название сессии")
    description = models.CharField(max_length=300, blank=True, verbose_name="Короткое описание")
    icon = models.CharField(max_length=20, choices=ICON_CHOICES, default='star', verbose_name="Значок")
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Сессия"
        verbose_name_plural = "Сессии"
        ordering = ['order', 'created_at']

    def __str__(self):
        return f"{self.module.title} — {self.title}"

    def get_items(self):
        """Элементы сессии в порядке прохождения."""
        return self.items.select_related(
            'lesson', 'exercise', 'test', 'video', 'material', 'teacher_material'
        ).order_by('order', 'created_at')

    def get_total_xp(self):
        return sum(i.get_points() for i in self.items.all())


class ModuleItem(models.Model):
    ITEM_TYPE_CHOICES = [
        ('lesson', 'Урок'),
        ('exercise', 'Упражнение'),
        ('test', 'Тест'),
        ('video', 'Видеоурок'),
        ('material', 'Материал'),
    ]

    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name='items')
    session = models.ForeignKey(
        LessonSession, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='items', verbose_name="Сессия",
        help_text="Если задана — элемент проходится внутри сессии, а не отдельной карточкой",
    )
    item_type = models.CharField(max_length=20, choices=ITEM_TYPE_CHOICES)
    title = models.CharField(max_length=200)
    order = models.PositiveIntegerField(default=0)
    is_always_open = models.BooleanField(
        default=False,
        verbose_name="Всегда открыт",
        help_text="Элемент доступен студентам сразу, независимо от порядка прохождения курса",
    )
    
    lesson = models.ForeignKey('Lesson', on_delete=models.SET_NULL, null=True, blank=True)
    exercise = models.ForeignKey('Exercise', on_delete=models.SET_NULL, null=True, blank=True)
    test = models.ForeignKey('Test', on_delete=models.SET_NULL, null=True, blank=True)
    video = models.ForeignKey('Video', on_delete=models.SET_NULL, null=True, blank=True)
    material = models.ForeignKey('Material', on_delete=models.SET_NULL, null=True, blank=True)
    teacher_material = models.ForeignKey('TeacherMaterial', on_delete=models.SET_NULL, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Элемент модуля"
        verbose_name_plural = "Элементы модулей"
        ordering = ['order', 'created_at']

    def __str__(self):
        return f"{self.module.title} - {self.title}"

    def get_content_object(self):
        if self.item_type == 'lesson' and self.lesson:
            return self.lesson
        elif self.item_type == 'exercise' and self.exercise:
            return self.exercise
        elif self.item_type == 'test' and self.test:
            return self.test
        elif self.item_type == 'video' and self.video:
            return self.video
        elif self.item_type == 'material' and self.teacher_material:
            return self.teacher_material
        elif self.item_type == 'material' and self.material:
            return self.material
        return None

    # Единый источник правды по XP за элемент курса.
    # ВАЖНО: эти же значения использует ItemProgress.mark_completed (students/models.py) —
    # то, что показывается в course_learn.html, ровно совпадает с тем, что начисляется.
    XP_BY_ITEM_TYPE = {
        'lesson': 10,
        'exercise': 15,
        'test': 20,
        'video': 5,
        'material': 5,
    }

    def get_points(self):
        """Реальные баллы (XP) за элемент — ровно те, что начислит mark_completed."""
        return self.XP_BY_ITEM_TYPE.get(self.item_type, 10)


class Lesson(SoftDeleteModel):
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='lessons')
    title = models.CharField(max_length=200, verbose_name="Название урока")
    content = models.TextField(blank=True, verbose_name="Содержание урока (HTML)")
    summary = models.TextField(blank=True, verbose_name="Краткое описание")
    
    pdf_file = models.FileField(upload_to='lessons/pdf/', blank=True, null=True, verbose_name="PDF файл")
    presentation_file = models.FileField(upload_to='lessons/presentations/', blank=True, null=True, verbose_name="Презентация (PPT/PPTX)")
    document_file = models.FileField(upload_to='lessons/documents/', blank=True, null=True, verbose_name="Документ (DOC/DOCX)")
    
    featured_image = models.ImageField(upload_to='lessons/images/', blank=True, null=True, verbose_name="Главное изображение")
    
    is_published = models.BooleanField(default=False, verbose_name="Опубликован")
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(SoftDeleteModel.Meta):
        verbose_name = "Урок"
        verbose_name_plural = "Уроки"
        ordering = ['order', '-created_at']

    def __str__(self):
        return self.title
    
    def get_file_type_icon(self, file_field):
        if not file_field:
            return None
        ext = file_field.name.split('.')[-1].lower()
        icons = {
            'pdf': 'fas fa-file-pdf',
            'ppt': 'fas fa-file-powerpoint',
            'pptx': 'fas fa-file-powerpoint',
            'doc': 'fas fa-file-word',
            'docx': 'fas fa-file-word',
            'jpg': 'fas fa-file-image',
            'jpeg': 'fas fa-file-image',
            'png': 'fas fa-file-image',
            'mp4': 'fas fa-file-video',
        }
        return icons.get(ext, 'fas fa-file')


class Exercise(SoftDeleteModel):
    EXERCISE_TYPE_CHOICES = [
        ('flashcards', 'Карточки'),
        ('fill_blanks', 'Заполни пропуски'),
        ('matching', 'Сопоставление'),
        ('word_scramble', 'Собери слово'),
        ('sentence_builder', 'Построй предложение'),
        ('speaking', 'Говорение'),
        ('listening', 'Аудирование'),
        ('multiple_choice', 'Выбор ответа'),
    ]

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='exercises')
    title = models.CharField(max_length=200, verbose_name="Название упражнения")
    exercise_type = models.CharField(max_length=30, choices=EXERCISE_TYPE_CHOICES, verbose_name="Тип упражнения")
    description = models.TextField(blank=True, verbose_name="Описание")
    config = models.JSONField(default=dict, blank=True, verbose_name="Конфигурация")
    time_limit = models.PositiveIntegerField(default=0, verbose_name="Ограничение времени (сек)", help_text="0 = без ограничения")
    points = models.PositiveIntegerField(default=10, verbose_name="Баллы за выполнение")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    lesson = models.ForeignKey(Lesson, on_delete=models.SET_NULL, null=True, blank=True, related_name='exercises')
    
    # Слова для словаря
    words = models.ManyToManyField('vocabulary.Word', blank=True, related_name='exercises', verbose_name="Слова для словаря")

    class Meta(SoftDeleteModel.Meta):
        verbose_name = "Упражнение"
        verbose_name_plural = "Упражнения"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} ({self.get_exercise_type_display()})"

    def get_config(self):
        if isinstance(self.config, str):
            try:
                return json.loads(self.config)
            except json.JSONDecodeError:
                return {}
        return self.config or {}

    def set_config(self, data):
        self.config = data


class ExerciseItem(models.Model):
    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name='items')
    question = models.TextField(verbose_name="Вопрос/Задание")
    answer = models.TextField(verbose_name="Правильный ответ")
    options = models.JSONField(default=list, blank=True, verbose_name="Варианты ответов")
    hint = models.TextField(blank=True, verbose_name="Подсказка")
    explanation = models.TextField(blank=True, verbose_name="Объяснение")
    audio_file = models.FileField(upload_to='exercises/audio/', blank=True, null=True)
    image = models.ImageField(upload_to='exercises/images/', blank=True, null=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Элемент упражнения"
        verbose_name_plural = "Элементы упражнений"
        ordering = ['order']

    def __str__(self):
        return f"{self.exercise.title} - {self.question[:50]}"


class Test(SoftDeleteModel):
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='tests')
    title = models.CharField(max_length=200, verbose_name="Название теста")
    description = models.TextField(blank=True, verbose_name="Описание")
    time_limit = models.PositiveIntegerField(default=0, verbose_name="Ограничение времени (мин)", help_text="0 = без ограничения")
    passing_score = models.PositiveIntegerField(default=60, validators=[MinValueValidator(0), MaxValueValidator(100)], verbose_name="Проходной балл (%)")
    shuffle_questions = models.BooleanField(default=False, verbose_name="Перемешивать вопросы")
    show_correct_answers = models.BooleanField(default=True, verbose_name="Показывать правильные ответы")
    max_attempts = models.PositiveIntegerField(default=0, verbose_name="Макс. попыток", help_text="0 = без ограничения")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(SoftDeleteModel.Meta):
        verbose_name = "Тест"
        verbose_name_plural = "Тесты"
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def get_total_points(self):
        return sum(q.points for q in self.questions.all())


class TestQuestion(models.Model):
    QUESTION_TYPE_CHOICES = [
        ('single', 'Один правильный ответ'),
        ('multiple', 'Несколько правильных ответов'),
        ('text', 'Текстовый ответ'),
        ('true_false', 'Верно/Неверно'),
        ('fill_blank', 'Заполнить пропуск'),
        ('matching', 'Сопоставление'),
        ('ordering', 'Упорядочить'),
    ]

    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name='questions')
    question_type = models.CharField(max_length=20, choices=QUESTION_TYPE_CHOICES, default='single')
    question_text = models.TextField(verbose_name="Текст вопроса")
    image = models.ImageField(upload_to='tests/questions/', blank=True, null=True)
    points = models.PositiveIntegerField(default=1, verbose_name="Баллы")
    order = models.PositiveIntegerField(default=0)
    
    config = models.JSONField(default=dict, blank=True, verbose_name="Конфигурация")

    class Meta:
        verbose_name = "Вопрос теста"
        verbose_name_plural = "Вопросы тестов"
        ordering = ['order']

    def __str__(self):
        return f"{self.test.title} - {self.question_text[:50]}"


class TestAnswer(models.Model):
    question = models.ForeignKey(TestQuestion, on_delete=models.CASCADE, related_name='answers')
    answer_text = models.TextField(verbose_name="Текст ответа")
    is_correct = models.BooleanField(default=False, verbose_name="Правильный ответ")
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Ответ на вопрос"
        verbose_name_plural = "Ответы на вопросы"
        ordering = ['order']

    def __str__(self):
        return f"{self.answer_text[:30]} ({'Верно' if self.is_correct else 'Неверно'})"


class Video(SoftDeleteModel):
    VIDEO_TYPE_CHOICES = [
        ('youtube', 'YouTube'),
        ('vimeo', 'Vimeo'),
        ('upload', 'Загруженное видео'),
        ('external', 'Внешняя ссылка'),
    ]

    LESSON_KIND_CHOICES = [
        ('regular', 'Обычное видео'),
        ('language', 'Видео на иностранном языке (интерактивные субтитры)'),
    ]

    AUDIO_LANGUAGE_CHOICES = [
        ('auto', 'Определить автоматически'),
        ('en', 'Английский'),
        ('zh', 'Китайский'),
        ('es', 'Испанский'),
        ('fr', 'Французский'),
        ('de', 'Немецкий'),
        ('it', 'Итальянский'),
        ('ru', 'Русский'),
    ]

    SUBTITLE_STATUS_CHOICES = [
        ('none', 'Без субтитров'),
        ('pending', 'В очереди'),
        ('processing', 'Генерация субтитров'),
        ('ready', 'Субтитры готовы'),
        ('error', 'Ошибка генерации'),
    ]

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='videos')
    title = models.CharField(max_length=200, verbose_name="Название видео")
    description = models.TextField(blank=True, verbose_name="Описание")
    video_type = models.CharField(max_length=20, choices=VIDEO_TYPE_CHOICES, default='youtube')
    video_url = models.URLField(blank=True, verbose_name="Ссылка на видео")
    video_file = models.FileField(upload_to='videos/original/', blank=True, null=True, verbose_name="Исходное видео")
    compressed_video = models.FileField(upload_to='videos/compressed/', blank=True, null=True, verbose_name="Сжатое видео")
    thumbnail = models.ImageField(upload_to='videos/thumbnails/', blank=True, null=True)
    duration = models.PositiveIntegerField(default=0, verbose_name="Длительность (сек)")
    file_size = models.PositiveIntegerField(default=0, verbose_name="Размер файла (байт)")
    is_processed = models.BooleanField(default=False, verbose_name="Видео обработано")
    processing_error = models.TextField(blank=True, verbose_name="Ошибка обработки")
    lesson_kind = models.CharField(
        max_length=20, choices=LESSON_KIND_CHOICES, default='regular',
        verbose_name="Тип видеоурока"
    )
    audio_language = models.CharField(
        max_length=10, choices=AUDIO_LANGUAGE_CHOICES, blank=True, default='',
        verbose_name="Язык речи в видео"
    )
    detected_language = models.CharField(max_length=10, blank=True, default='', verbose_name="Определённый язык")
    subtitle_status = models.CharField(
        max_length=20, choices=SUBTITLE_STATUS_CHOICES, default='none',
        verbose_name="Статус субтитров"
    )
    subtitle_error = models.TextField(blank=True, default='', verbose_name="Ошибка генерации субтитров")
    transcript = models.JSONField(
        default=list, blank=True, verbose_name="Транскрипт (слова с таймкодами)"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(SoftDeleteModel.Meta):
        verbose_name = "Видеоурок"
        verbose_name_plural = "Видеоуроки"
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def get_file_size_mb(self):
        if self.file_size:
            return round(self.file_size / (1024 * 1024), 2)
        return 0

    def is_language_video(self):
        return self.lesson_kind == 'language'

    def has_karaoke_subtitles(self):
        return (
            self.lesson_kind == 'language'
            and self.subtitle_status == 'ready'
            and bool(self.transcript)
        )

    def get_duration_formatted(self):
        if self.duration:
            minutes = self.duration // 60
            seconds = self.duration % 60
            return f"{minutes}:{seconds:02d}"
        return "0:00"

    def get_embed_url(self):
        if self.video_type == 'youtube':
            import re
            patterns = [
                r'(?:youtube\.com\/watch\?v=|youtu\.be\/|youtube\.com\/embed\/)([^&\n?#]+)',
            ]
            for pattern in patterns:
                match = re.search(pattern, self.video_url)
                if match:
                    return f"https://www.youtube.com/embed/{match.group(1)}"
        elif self.video_type == 'vimeo':
            import re
            match = re.search(r'vimeo\.com\/(\d+)', self.video_url)
            if match:
                return f"https://player.vimeo.com/video/{match.group(1)}"
        return self.video_url


class Material(models.Model):
    MATERIAL_TYPE_CHOICES = [
        ('document', 'Документ'),
        ('image', 'Изображение'),
        ('audio', 'Аудио'),
        ('archive', 'Архив'),
        ('other', 'Другое'),
    ]

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='materials')
    title = models.CharField(max_length=200, verbose_name="Название")
    description = models.TextField(blank=True, verbose_name="Описание")
    material_type = models.CharField(max_length=20, choices=MATERIAL_TYPE_CHOICES, default='document')
    file = models.FileField(upload_to='materials/')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Материал"
        verbose_name_plural = "Материалы"
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def get_file_size(self):
        if not self.file:
            return "0 B"
        
        try:
            if not self.file.storage.exists(self.file.name):
                return "Файл не найден"
            
            size = self.file.storage.size(self.file.name)
            
            for unit in ['B', 'KB', 'MB', 'GB']:
                if size < 1024:
                    return f"{size:.1f} {unit}"
                size /= 1024
            return f"{size:.1f} TB"
            
        except (FileNotFoundError, OSError, ValueError, AttributeError) as e:
            print(f"Ошибка при получении размера файла {self.file.name}: {e}")
            return "Ошибка"
    
    def file_exists(self):
        if not self.file:
            return False
        try:
            return self.file.storage.exists(self.file.name)
        except Exception:
            return False


class MaterialCategory(models.Model):
    name = models.CharField(max_length=100, verbose_name="Название категории")
    slug = models.SlugField(unique=True, blank=True, verbose_name="URL-идентификатор")
    description = models.TextField(blank=True, verbose_name="Описание")
    icon = models.CharField(max_length=50, blank=True, default='fas fa-folder', verbose_name="Иконка")
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Категория материалов"
        verbose_name_plural = "Категории материалов"
        ordering = ['order', 'name']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            from django.utils.text import slugify
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class TeacherMaterial(SoftDeleteModel):
    category = models.ForeignKey(MaterialCategory, on_delete=models.CASCADE, related_name='teacher_materials', verbose_name="Категория")
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='teacher_materials', verbose_name="Преподаватель")
    title = models.CharField(max_length=200, verbose_name="Название материала")
    description = models.TextField(blank=True, verbose_name="Описание")
    file = models.FileField(upload_to='teacher_materials/', verbose_name="Файл")
    file_type = models.CharField(max_length=50, blank=True, verbose_name="Тип файла")
    file_size = models.PositiveIntegerField(default=0, verbose_name="Размер файла (байт)")
    downloads_count = models.PositiveIntegerField(default=0, verbose_name="Количество скачиваний")
    is_published = models.BooleanField(default=True, verbose_name="Опубликован")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(SoftDeleteModel.Meta):
        verbose_name = "Материал преподавателя"
        verbose_name_plural = "Материалы преподавателей"
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.file:
            self.file_type = self.file.name.split('.')[-1].lower()
            if self.file.size:
                self.file_size = self.file.size
        super().save(*args, **kwargs)

    def get_file_size_display(self):
        size = self.file_size
        if size:
            for unit in ['B', 'KB', 'MB', 'GB']:
                if size < 1024:
                    return f"{size:.1f} {unit}"
                size /= 1024
        return "0 B"

    def get_icon_class(self):
        icons = {
            'pdf': 'fas fa-file-pdf text-red-500',
            'doc': 'fas fa-file-word text-blue-500',
            'docx': 'fas fa-file-word text-blue-500',
            'ppt': 'fas fa-file-powerpoint text-orange-500',
            'pptx': 'fas fa-file-powerpoint text-orange-500',
            'xls': 'fas fa-file-excel text-green-500',
            'xlsx': 'fas fa-file-excel text-green-500',
            'jpg': 'fas fa-file-image text-purple-500',
            'jpeg': 'fas fa-file-image text-purple-500',
            'png': 'fas fa-file-image text-purple-500',
            'zip': 'fas fa-file-archive text-yellow-500',
            'rar': 'fas fa-file-archive text-yellow-500',
            'mp3': 'fas fa-file-audio text-pink-500',
            'mp4': 'fas fa-file-video text-indigo-500',
        }
        return icons.get(self.file_type, 'fas fa-file text-gray-500')


class Notification(models.Model):
    NOTIFICATION_TYPE_CHOICES = [
        ('info', 'Информация'),
        ('success', 'Успех'),
        ('warning', 'Предупреждение'),
        ('error', 'Ошибка'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='teacher_notifications')
    title = models.CharField(max_length=200)
    message = models.TextField()
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPE_CHOICES, default='info')
    is_read = models.BooleanField(default=False)
    link = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Уведомление"
        verbose_name_plural = "Уведомления"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} - {self.title}"


class StudentCourseStatus(models.Model):
    STATUS_CHOICES = [
        ('behind', 'Отстает'),
        ('at_risk', 'Под риском'),
        ('on_track', 'В норме'),
        ('ahead', 'Опережает'),
    ]
    
    enrollment = models.OneToOneField('students.CourseEnrollment', on_delete=models.CASCADE, related_name='status_tracking')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='on_track')
    completed_items_count = models.PositiveIntegerField(default=0)
    total_items_count = models.PositiveIntegerField(default=0)
    last_updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Статус студента на курсе"
        verbose_name_plural = "Статусы студентов на курсах"
    
    def __str__(self):
        return f"{self.enrollment.student.email} - {self.status}"
    
    def update_status(self):
        if self.total_items_count == 0:
            self.status = 'on_track'
            return
        
        progress_percentage = (self.completed_items_count / self.total_items_count) * 100
        
        if progress_percentage >= 80:
            self.status = 'ahead'
        elif progress_percentage >= 50:
            self.status = 'on_track'
        elif progress_percentage >= 25:
            self.status = 'at_risk'
        else:
            self.status = 'behind'
        
        self.save(update_fields=['status'])


class WeeklyActivity(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='weekly_activities')
    week_start = models.DateField()
    lessons_completed = models.PositiveIntegerField(default=0)
    exercises_completed = models.PositiveIntegerField(default=0)
    tests_completed = models.PositiveIntegerField(default=0)
    active_students_count = models.PositiveIntegerField(default=0)
    
    class Meta:
        verbose_name = "Еженедельная активность"
        verbose_name_plural = "Еженедельные активности"
        unique_together = ['course', 'week_start']
        ordering = ['-week_start']
    
    def __str__(self):
        return f"{self.course.title} - {self.week_start}"


class ContentVersion(models.Model):
    """Снимок состояния объекта (курс/модуль/урок/упражнение/тест) для истории изменений и отката."""

    CONTENT_TYPE_CHOICES = [
        ('course', 'Курс'),
        ('module', 'Модуль'),
        ('lesson', 'Урок'),
        ('exercise', 'Упражнение'),
        ('test', 'Тест'),
    ]

    MAX_VERSIONS_PER_OBJECT = 30

    content_type = models.CharField(max_length=20, choices=CONTENT_TYPE_CHOICES, db_index=True)
    object_id = models.PositiveIntegerField(db_index=True)
    snapshot = models.JSONField(verbose_name="Снимок данных")
    comment = models.CharField(max_length=255, blank=True, default='', verbose_name="Комментарий")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='content_versions'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Версия контента"
        verbose_name_plural = "Версии контента"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['content_type', 'object_id', '-created_at']),
        ]

    def __str__(self):
        return f"{self.get_content_type_display()} #{self.object_id} — {self.created_at:%d.%m.%Y %H:%M}"


# Регистрация автоснимков версий (в конце файла — все модели уже определены)
from . import signals_versioning  # noqa: E402,F401
