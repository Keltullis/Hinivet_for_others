from django import forms

from .models import Word, Language


WIDGET_INPUT = (
    'w-full px-4 py-3 bg-duo-bg border-2 border-duo-card rounded-xl '
    'focus:border-duo-green outline-none transition'
)


class WordForm(forms.ModelForm):
    """Форма создания/редактирования слова в общем хранилище."""
    class Meta:
        model = Word
        fields = [
            'word', 'translation', 'transcription', 'part_of_speech',
            'example', 'example_translation', 'image', 'audio', 'language',
        ]
        widgets = {
            'word': forms.TextInput(attrs={'class': WIDGET_INPUT, 'placeholder': 'Слово на иностранном языке'}),
            'translation': forms.TextInput(attrs={'class': WIDGET_INPUT, 'placeholder': 'Перевод на русский'}),
            'transcription': forms.TextInput(attrs={'class': WIDGET_INPUT, 'placeholder': '/trænsˈkrɪpʃn/'}),
            'part_of_speech': forms.Select(attrs={'class': WIDGET_INPUT}),
            'example': forms.Textarea(attrs={'class': WIDGET_INPUT + ' resize-none', 'rows': 2, 'placeholder': 'Пример использования'}),
            'example_translation': forms.Textarea(attrs={'class': WIDGET_INPUT + ' resize-none', 'rows': 2, 'placeholder': 'Перевод примера'}),
            'image': forms.FileInput(attrs={'class': 'hidden', 'accept': 'image/*'}),
            'audio': forms.FileInput(attrs={'class': 'hidden', 'accept': 'audio/*'}),
            'language': forms.Select(attrs={'class': WIDGET_INPUT}),
        }
        labels = {
            'word': 'Слово',
            'translation': 'Перевод',
            'transcription': 'Транскрипция',
            'part_of_speech': 'Часть речи',
            'example': 'Пример',
            'example_translation': 'Перевод примера',
            'image': 'Изображение',
            'audio': 'Аудио',
            'language': 'Язык',
        }


class QuickWordForm(forms.Form):
    """
    Лёгкая форма для виджета быстрого добавления слова в упражнении.
    Используется AJAX-эндпоинтом teachers (vocabulary_add_word).
    """
    word = forms.CharField(max_length=200)
    translation = forms.CharField(max_length=300)
    transcription = forms.CharField(max_length=200, required=False)
    part_of_speech = forms.ChoiceField(choices=Word.PART_OF_SPEECH_CHOICES, required=False)
    example = forms.CharField(required=False)
    example_translation = forms.CharField(required=False)
    language = forms.ModelChoiceField(queryset=Language.objects.all(), required=False)
