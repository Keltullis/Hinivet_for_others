from django import forms
from django.contrib.auth import get_user_model

User = get_user_model()


class GroupChatForm(forms.Form):
    """Форма создания группового чата преподавателей."""

    name = forms.CharField(
        label='Название группы',
        max_length=150,
        widget=forms.TextInput(attrs={
            'placeholder': 'Например: Кафедра английского языка',
        }),
    )
    participants = forms.ModelMultipleChoiceField(
        label='Участники',
        queryset=User.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        help_text='Выберите хотя бы одного преподавателя',
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = User.objects.filter(is_teacher=True)
        if user is not None:
            qs = qs.exclude(pk=user.pk)
        self.fields['participants'].queryset = qs.order_by('first_name', 'last_name', 'username')

    def clean_participants(self):
        participants = self.cleaned_data['participants']
        if not participants:
            raise forms.ValidationError('Выберите хотя бы одного участника.')
        return participants
