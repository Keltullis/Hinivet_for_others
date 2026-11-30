from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from .models import CustomUser, UserSettings
from .services import captcha as captcha_service

# Максимальный размер аватара — 5 МБ
MAX_AVATAR_SIZE = 5 * 1024 * 1024


def _validate_email_domain(email):
    """Регистрация разрешена только для доменов из
    settings.REGISTRATION_ALLOWED_EMAIL_DOMAINS (см. settings.py —
    список меняется без правки кода, через переменную окружения)."""
    allowed = getattr(settings, 'REGISTRATION_ALLOWED_EMAIL_DOMAINS', [])
    if not allowed:
        return  # список пуст — ограничение отключено
    domain = email.rsplit('@', 1)[-1].lower()
    if domain not in allowed:
        # Список разрешённых доменов намеренно не раскрываем
        raise forms.ValidationError(
            'Указанная вами почта недоступна для регистрации.'
        )


class CaptchaFieldMixin(forms.Form):
    """Добавляет к форме поля капчи. Проверка одноразовая:
    и при неверном вводе, и при верном капча сжигается."""

    captcha_id = forms.CharField(widget=forms.HiddenInput())
    captcha_answer = forms.CharField(
        label='Код с картинки',
        max_length=10,
        widget=forms.TextInput(attrs={
            'class': 'form-input',
            'placeholder': 'Введите символы с картинки',
            'autocomplete': 'off',
        }),
    )

    def clean(self):
        cleaned = super().clean()
        captcha_id = cleaned.get('captcha_id')
        answer = cleaned.get('captcha_answer')
        if not captcha_service.validate(captcha_id, answer):
            self.add_error('captcha_answer',
                           'Неверный код с картинки. Попробуйте ещё раз.')
        return cleaned


class AvatarValidationMixin:
    """Валидация загружаемого аватара: размер и тип файла.

    ImageField уже проверяет через Pillow, что файл — настоящее
    изображение; здесь дополнительно ограничиваем размер.
    """

    def clean_avatar(self):
        avatar = self.cleaned_data.get('avatar')
        if avatar and hasattr(avatar, 'size') and avatar.size > MAX_AVATAR_SIZE:
            raise forms.ValidationError('Размер аватара не должен превышать 5 МБ.')
        return avatar


class CustomUserCreationForm(UserCreationForm):
    """Форма регистрации пользователя.

    Регистрация состоит только из: имя пользователя, email, пароль и
    подтверждение пароля. Выбор языка, рода занятий и ввод полного имени
    вынесены в отдельный пошаговый онбординг после регистрации.
    """

    email = forms.EmailField(required=True, label='Email')

    class Meta:
        model = CustomUser
        fields = ['username', 'email', 'password1', 'password2']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            field.widget.attrs['class'] = 'form-input'
            if field_name == 'password1':
                field.label = 'Пароль'
            elif field_name == 'password2':
                field.label = 'Подтверждение пароля'

    def clean_email(self):
        """Email должен быть уникальным и с разрешённого домена."""
        email = self.cleaned_data.get('email', '').strip().lower()
        if email:
            _validate_email_domain(email)
            if CustomUser.objects.filter(email__iexact=email).exists():
                raise forms.ValidationError('Пользователь с таким email уже зарегистрирован.')
        return email


class RegistrationStartForm(CaptchaFieldMixin, CustomUserCreationForm):
    """Шаг 1 регистрации: данные + капча. Аккаунт НЕ создаётся —
    после валидации отправляется код на почту."""


class VerificationCodeForm(forms.Form):
    """Шаг 2: ввод 6-значного кода из письма."""

    code = forms.CharField(
        label='Код из письма',
        min_length=6,
        max_length=6,
        widget=forms.TextInput(attrs={
            'class': 'form-input code-input',
            'placeholder': '000000',
            'inputmode': 'numeric',
            'autocomplete': 'one-time-code',
            'pattern': '[0-9]{6}',
        }),
    )

    def clean_code(self):
        code = self.cleaned_data['code'].strip()
        if not code.isdigit():
            raise forms.ValidationError('Код состоит из 6 цифр.')
        return code


class PasswordResetStartForm(CaptchaFieldMixin, forms.Form):
    """Шаг 1 сброса пароля: email + капча."""

    email = forms.EmailField(
        label='Email',
        widget=forms.EmailInput(attrs={
            'class': 'form-input',
            'placeholder': 'Ваш email',
        }),
    )

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()


class PasswordResetSetForm(forms.Form):
    """Шаг 3 сброса пароля: новый пароль после подтверждения кода."""

    password1 = forms.CharField(
        label='Новый пароль',
        widget=forms.PasswordInput(attrs={'class': 'form-input'}),
    )
    password2 = forms.CharField(
        label='Подтверждение пароля',
        widget=forms.PasswordInput(attrs={'class': 'form-input'}),
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get('password1'), cleaned.get('password2')
        if p1 and p2:
            if p1 != p2:
                self.add_error('password2', 'Пароли не совпадают.')
            else:
                from django.contrib.auth.password_validation import validate_password
                validate_password(p1, self.user)
        return cleaned


class CustomAuthenticationForm(AuthenticationForm):
    """Форма входа."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].widget.attrs['class'] = 'form-input'
        self.fields['username'].widget.attrs['placeholder'] = 'Имя пользователя'
        self.fields['password'].widget.attrs['class'] = 'form-input'
        self.fields['password'].widget.attrs['placeholder'] = 'Пароль'


class LoginWithCaptchaForm(CaptchaFieldMixin, CustomAuthenticationForm):
    """Вход с капчей — включается после нескольких неудачных попыток."""


class ProfileEmailMixin:
    """Email в профиле должен оставаться уникальным (кроме самого себя)."""

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip().lower()
        if email:
            qs = CustomUser.objects.filter(email__iexact=email)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError('Этот email уже и��пользуется другим пользователем.')
        return email


class UserProfileForm(ProfileEmailMixin, AvatarValidationMixin, forms.ModelForm):
    """Форма редактирования профиля студента."""

    class Meta:
        model = CustomUser
        fields = ['first_name', 'last_name', 'email', 'phone', 'bio', 'avatar',
                  'learning_languages', 'level']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if field_name != 'avatar':
                field.widget.attrs['class'] = 'form-input'


class TeacherProfileForm(ProfileEmailMixin, AvatarValidationMixin, forms.ModelForm):
    """Форма редактирования профиля преподавателя."""

    class Meta:
        model = CustomUser
        fields = ['first_name', 'last_name', 'email', 'phone', 'bio',
                  'avatar', 'specialization', 'experience_years',
                  'telegram', 'vk', 'instagram', 'youtube',
                  'email_notifications', 'telegram_notifications',
                  'new_student_notify', 'test_complete_notify']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if field_name != 'avatar':
                field.widget.attrs['class'] = 'form-input'


class UserSettingsForm(forms.ModelForm):
    """Форма настроек визуала пользователя."""

    class Meta:
        model = UserSettings
        fields = ['theme', 'font_size', 'language']
        widgets = {
            'theme': forms.Select(attrs={'class': 'settings-select'}),
            'font_size': forms.Select(attrs={'class': 'settings-select'}),
            'language': forms.Select(attrs={'class': 'settings-select'}),
        }
