from django import forms
from django.forms import inlineformset_factory
from .models import (
    Course, Module, Lesson, Exercise, ExerciseItem,
    Test, TestQuestion, TestAnswer, Video, Material, TeacherMaterial, MaterialCategory
)
from vocabulary.models import Word


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ['title', 'description', 'image', 'visibility', 'access_code', 'unlock_mode', 'is_published', 'order']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название курса'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание курса',
                'rows': 4
            }),
            'image': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': 'image/*'
            }),
            'visibility': forms.Select(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition'
            }),
            'access_code': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition font-mono',
                'placeholder': 'Код доступа (только для закрытых курсов)',
                'required': False
            }),
            'is_published': forms.CheckboxInput(attrs={
                'class': 'w-5 h-5 rounded border-2 border-duo-card bg-duo-bg checked:bg-duo-green focus:ring-duo-green'
            }),
            'order': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'min': 0
            }),
        }
        labels = {
            'title': 'Название курса',
            'description': 'Описание',
            'image': 'Обложка курса',
            'visibility': 'Видимость',
            'access_code': 'Код доступа',
            'is_published': 'Опубликовать курс',
            'order': 'Порядок отображения',
        }


class ModuleForm(forms.ModelForm):
    class Meta:
        model = Module
        fields = ['course', 'title', 'description', 'order']
        widgets = {
            'course': forms.Select(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition'
            }),
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название модуля'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание модуля',
                'rows': 3
            }),
            'order': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'min': 0
            }),
        }
        labels = {
            'course': 'Курс',
            'title': 'Название модуля',
            'description': 'Описание',
            'order': 'Порядок',
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user:
            self.fields['course'].queryset = Course.objects.filter(teacher=user)


class LessonForm(forms.ModelForm):
    class Meta:
        model = Lesson
        fields = ['title', 'summary', 'content', 'featured_image', 'pdf_file', 'presentation_file', 'document_file', 'is_published', 'order']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название урока'
            }),
            'summary': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Краткое описание урока (будет отображаться в списке)',
                'rows': 3
            }),
            'content': forms.Textarea(attrs={
                'class': 'w-full',
                'id': 'lesson-content-editor',
                'rows': 20
            }),
            'featured_image': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': 'image/*'
            }),
            'pdf_file': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': '.pdf'
            }),
            'presentation_file': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': '.ppt,.pptx'
            }),
            'document_file': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': '.doc,.docx'
            }),
            'is_published': forms.CheckboxInput(attrs={
                'class': 'w-5 h-5 rounded border-2 border-duo-card bg-duo-bg checked:bg-duo-green focus:ring-duo-green'
            }),
            'order': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'min': 0
            }),
        }
        labels = {
            'title': 'Название урока',
            'summary': 'Краткое описание',
            'content': 'Содержание урока',
            'featured_image': 'Главное изображение',
            'pdf_file': 'PDF файл',
            'presentation_file': 'Презентация',
            'document_file': 'Документ',
            'is_published': 'Опубликовать урок',
            'order': 'Порядок отображения',
        }


class ExerciseForm(forms.ModelForm):
    words = forms.ModelMultipleChoiceField(
        queryset=Word.objects.all(),
        required=False,
        widget=forms.SelectMultiple(attrs={'class': 'hidden'}),
        label="Слова для словаря"
    )
    
    class Meta:
        model = Exercise
        fields = ['title', 'description', 'time_limit', 'points', 'words']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название упражнения'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание упражнения',
                'rows': 3
            }),
            'time_limit': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': '0 = без ограничения',
                'min': 0
            }),
            'points': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'min': 0
            }),
        }
        labels = {
            'title': 'Название',
            'description': 'Описание',
            'time_limit': 'Ограничение времени (сек)',
            'points': 'Баллы за выполнение',
            'words': 'Слова для словаря',
        }


class ExerciseItemForm(forms.ModelForm):
    class Meta:
        model = ExerciseItem
        fields = ['question', 'answer', 'options', 'hint', 'explanation', 'audio_file', 'image']
        widgets = {
            'question': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Вопрос или задание',
                'rows': 2
            }),
            'answer': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Правильный ответ'
            }),
            'hint': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Подсказка (необязательно)'
            }),
            'explanation': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Объяснение (необязательно)',
                'rows': 2
            }),
        }


ExerciseItemFormSet = inlineformset_factory(
    Exercise, ExerciseItem,
    form=ExerciseItemForm,
    extra=1,
    can_delete=True
)


class TestForm(forms.ModelForm):
    class Meta:
        model = Test
        fields = ['title', 'description', 'time_limit', 'passing_score', 'shuffle_questions', 'show_correct_answers', 'max_attempts']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название теста'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание теста',
                'rows': 3
            }),
            'time_limit': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': '0 = без ограничения',
                'min': 0
            }),
            'passing_score': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'min': 0,
                'max': 100
            }),
            'max_attempts': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': '0 = без ограничения',
                'min': 0
            }),
            'shuffle_questions': forms.CheckboxInput(attrs={
                'class': 'w-5 h-5 rounded border-2 border-duo-card bg-duo-bg checked:bg-duo-green focus:ring-duo-green'
            }),
            'show_correct_answers': forms.CheckboxInput(attrs={
                'class': 'w-5 h-5 rounded border-2 border-duo-card bg-duo-bg checked:bg-duo-green focus:ring-duo-green'
            }),
        }
        labels = {
            'title': 'Название теста',
            'description': 'Описание',
            'time_limit': 'Ограничение времени (мин)',
            'passing_score': 'Проходной балл (%)',
            'shuffle_questions': 'Перемешивать вопросы',
            'show_correct_answers': 'Показывать правильные ответы',
            'max_attempts': 'Максимум попыток',
        }


class TestQuestionForm(forms.ModelForm):
    class Meta:
        model = TestQuestion
        fields = ['question_type', 'question_text', 'image', 'points']
        widgets = {
            'question_type': forms.Select(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition'
            }),
            'question_text': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Текст вопроса',
                'rows': 3
            }),
            'image': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': 'image/*'
            }),
            'points': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'min': 1
            }),
        }
        labels = {
            'question_type': 'Тип вопроса',
            'question_text': 'Текст вопроса',
            'image': 'Изображение',
            'points': 'Баллы',
        }


class TestAnswerForm(forms.ModelForm):
    class Meta:
        model = TestAnswer
        fields = ['answer_text', 'is_correct']
        widgets = {
            'answer_text': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Вариант ответа'
            }),
            'is_correct': forms.CheckboxInput(attrs={
                'class': 'w-5 h-5 rounded border-2 border-duo-card bg-duo-bg checked:bg-duo-green focus:ring-duo-green'
            }),
        }


TestAnswerFormSet = inlineformset_factory(
    TestQuestion, TestAnswer,
    form=TestAnswerForm,
    extra=4,
    can_delete=True
)


class VideoForm(forms.ModelForm):
    class Meta:
        model = Video
        fields = ['title', 'description', 'video_type', 'video_url', 'video_file', 'thumbnail']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название видео'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание видео',
                'rows': 3
            }),
            'video_type': forms.Select(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition'
            }),
            'video_url': forms.URLInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'https://youtube.com/watch?v=...'
            }),
            'video_file': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': 'video/*'
            }),
            'thumbnail': forms.FileInput(attrs={
                'class': 'hidden',
                'accept': 'image/*'
            }),
        }
        labels = {
            'title': 'Название',
            'description': 'Описание',
            'video_type': 'Тип видео',
            'video_url': 'Ссылка на видео',
            'video_file': 'Видеофайл',
            'thumbnail': 'Превью',
        }


class MaterialForm(forms.ModelForm):
    class Meta:
        model = Material
        fields = ['title', 'description', 'material_type', 'file']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название материала'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание материала',
                'rows': 3
            }),
            'material_type': forms.Select(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition'
            }),
            'file': forms.FileInput(attrs={
                'class': 'hidden'
            }),
        }
        labels = {
            'title': 'Название',
            'description': 'Описание',
            'material_type': 'Тип материала',
            'file': 'Файл',
        }


class TeacherMaterialForm(forms.ModelForm):
    class Meta:
        model = TeacherMaterial
        fields = ['category', 'title', 'description', 'file', 'is_published']
        widgets = {
            'category': forms.Select(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition'
            }),
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'placeholder': 'Название материала'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition resize-none',
                'placeholder': 'Описание материала',
                'rows': 3
            }),
            'file': forms.FileInput(attrs={
                'class': 'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl focus:border-duo-green outline-none transition',
                'accept': '.pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.jpg,.jpeg,.png,.zip,.rar,.mp3,.mp4'
            }),
            'is_published': forms.CheckboxInput(attrs={
                'class': 'w-5 h-5 rounded border-2 border-duo-card bg-duo-bg checked:bg-duo-green focus:ring-duo-green'
            }),
        }
        labels = {
            'category': 'Категория',
            'title': 'Название',
            'description': 'Описание',
            'file': 'Файл',
            'is_published': 'Опубликован',
        }
