import json
import logging

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import CustomUser, UserSettings
from .forms import (
    CustomAuthenticationForm,
    LoginWithCaptchaForm,
    PasswordResetSetForm,
    PasswordResetStartForm,
    RegistrationStartForm,
    UserProfileForm,
    TeacherProfileForm,
    VerificationCodeForm,
)
from .services import captcha as captcha_service
from .services import email_verification
from .services.email_verification import VerificationError

logger = logging.getLogger(__name__)


# ==================== RATE LIMITING ====================

def _client_ip(request):
    """IP клиента с учётом reverse-proxy (первый адрес в X-Forwarded-For)."""
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', 'unknown')


def _is_rate_limited(request, action, limit, window_seconds):
    """Простой rate limiting на кэше: не более `limit` попыток за окно.

    Считает только неуспешные/чувствительные POST-попытки. Не требует
    внешних зависимостей; при memcached/redis работает атомарно.
    """
    key = f'rl:{action}:{_client_ip(request)}'
    added = cache.add(key, 1, timeout=window_seconds)
    if added:
        return False
    try:
        count = cache.incr(key)
    except ValueError:  # ключ истёк между add и incr
        cache.add(key, 1, timeout=window_seconds)
        return False
    return count > limit


# ==================== КАПЧА ====================

@never_cache
def captcha_image_view(request, captcha_id):
    """Отдаёт PNG капчи. 404 если истекла или уже использована."""
    png = captcha_service.get_image(captcha_id)
    if png is None:
        return HttpResponse(status=404)
    return HttpResponse(png, content_type='image/png')


@never_cache
@require_POST
def captcha_refresh_view(request):
    """Выдаёт новую капчу (кнопка «Обновить» на формах)."""
    if _is_rate_limited(request, 'captcha_new', limit=30, window_seconds=300):
        return JsonResponse({'error': 'Слишком часто'}, status=429)
    captcha_id = captcha_service.generate()
    return JsonResponse({'captcha_id': captcha_id})


def _new_captcha_context():
    """captcha_id для первичного рендера формы с капчей."""
    return {'captcha_id': captcha_service.generate()}


# ==================== АВТОРИЗАЦИЯ И РЕГИСТРАЦИЯ ====================

def register_view(request):
    """Шаг 1 регистрации: данные + капча -> код на почту.

    Аккаунт НЕ создаётся до подтверждения кода: данные (с уже
    захэшированным паролем) живут 10 минут в кэше под одноразовым токеном.
    """
    if request.user.is_authenticated:
        return redirect('users:dashboard')

    if request.method == 'POST':
        # Защита от массовых регистраций: 10 отправок кода в час с IP
        if _is_rate_limited(request, 'register', limit=10, window_seconds=3600):
            messages.error(request, 'Слишком много попыток регистрации. Попробуйте позже.')
            form = RegistrationStartForm()
        else:
            form = RegistrationStartForm(request.POST)
            if form.is_valid():
                # Хэшируем пароль СЕЙЧАС — сырой пароль в кэш не попадает
                from django.contrib.auth.hashers import make_password
                try:
                    token = email_verification.start_registration(
                        form.cleaned_data['email'],
                        {
                            'username': form.cleaned_data['username'],
                            'password_hash': make_password(form.cleaned_data['password1']),
                        },
                    )
                except VerificationError as e:
                    messages.error(request, str(e))
                else:
                    request.session['reg_token'] = token
                    return redirect('users:register_verify')
    else:
        form = RegistrationStartForm()

    context = {'form': form, **_new_captcha_context()}
    return render(request, 'users/register.html', context)


def register_verify_view(request):
    """Шаг 2 регистрации: ввод кода из письма -> создание аккаунта."""
    if request.user.is_authenticated:
        return redirect('users:dashboard')

    token = request.session.get('reg_token')
    email = email_verification.get_pending_email(token, 'register')
    if not email:
        messages.error(request, 'Сессия регистрации истекла. Начните заново.')
        return redirect('users:register')

    if request.method == 'POST':
        form = VerificationCodeForm(request.POST)
        if form.is_valid():
            try:
                data = email_verification.verify_code(
                    token, form.cleaned_data['code'], 'register')
            except VerificationError as e:
                form.add_error('code', str(e))
            else:
                request.session.pop('reg_token', None)
                # Гонка: за время ввода кода username/email могли занять
                if (CustomUser.objects.filter(username=data['username']).exists()
                        or CustomUser.objects.filter(email__iexact=data['email']).exists()):
                    messages.error(
                        request,
                        'Имя пользователя или email уже заняты. Начните регистрацию заново.')
                    return redirect('users:register')

                with transaction.atomic():
                    user = CustomUser(
                        username=data['username'],
                        email=data['email'],
                        password=data['password_hash'],  # уже хэш
                    )
                    user.save()
                    UserSettings.objects.get_or_create(user=user)
                login(request, user)
                logger.info('Регистрация подтверждена: id=%s username=%s',
                            user.pk, user.username)
                return redirect('users:onboarding')
    else:
        form = VerificationCodeForm()

    return render(request, 'users/register_verify.html', {
        'form': form,
        'email': email,
    })


@login_required
def onboarding_view(request):
    """Пошаговая настройка профиля после регистрации.

    Шаг 1 — выбор изучаемого языка.
    Шаг 2 — что лучше всего описывает пользователя.
    Шаг 3 — личная информация (полное имя).
    """
    user = request.user

    # Если онбординг уже пройден — отправляем в кабинет.
    if user.onboarding_completed:
        return redirect('users:dashboard')

    if request.method == 'POST':
        language = request.POST.get('learning_languages', '').strip()
        occupation = request.POST.get('occupation', '').strip()
        # Длина ограничена размером полей модели (first_name/last_name — 150)
        first_name = request.POST.get('first_name', '').strip()[:150]
        last_name = request.POST.get('last_name', '').strip()[:150]

        # Валидация против choices: произвольные строки в БД не попадают
        valid_languages = {v for v, _ in CustomUser.LEARNING_LANGUAGE_CHOICES}
        valid_occupations = {v for v, _ in CustomUser.OCCUPATION_CHOICES}

        user.learning_languages = language if language in valid_languages else ''
        user.occupation = occupation if occupation in valid_occupations else ''
        user.first_name = first_name
        user.last_name = last_name

        user.onboarding_completed = True
        user.save(update_fields=[
            'learning_languages', 'occupation', 'first_name', 'last_name',
            'onboarding_completed',
        ])

        messages.success(request, 'Добро пожаловать в Hinivet!')
        return redirect('users:dashboard')

    context = {
        'language_choices': CustomUser.LEARNING_LANGUAGE_CHOICES,
        'occupation_choices': CustomUser.OCCUPATION_CHOICES,
    }
    return render(request, 'users/onboarding.html', context)


# После скольких неудачных попыток входа появляется капча
LOGIN_CAPTCHA_THRESHOLD = 3
_LOGIN_FAILS_KEY = 'loginfails:{}'


def _login_fail_count(request):
    return cache.get(_LOGIN_FAILS_KEY.format(_client_ip(request)), 0)


def _register_login_fail(request):
    key = _LOGIN_FAILS_KEY.format(_client_ip(request))
    if not cache.add(key, 1, timeout=900):  # окно 15 минут
        try:
            cache.incr(key)
        except ValueError:
            cache.add(key, 1, timeout=900)


def login_view(request):
    """Вход в систему.

    После LOGIN_CAPTCHA_THRESHOLD неудачных попыток с одного IP форма
    требует капчу — перебор паролей ботами становится бессмысленным.
    """
    if request.user.is_authenticated:
        return redirect('users:dashboard')

    captcha_required = _login_fail_count(request) >= LOGIN_CAPTCHA_THRESHOLD
    FormClass = LoginWithCaptchaForm if captcha_required else CustomAuthenticationForm

    if request.method == 'POST':
        # Жёсткий предел: 15 попыток за 5 минут с одного IP
        if _is_rate_limited(request, 'login', limit=15, window_seconds=300):
            messages.error(request, 'Слишком много попыток входа. Подождите несколько минут.')
            context = {'form': FormClass(), 'captcha_required': captcha_required}
            if captcha_required:
                context.update(_new_captcha_context())
            return render(request, 'users/login.html', context)

        form = FormClass(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            cache.delete(_LOGIN_FAILS_KEY.format(_client_ip(request)))
            UserSettings.objects.get_or_create(user=user)
            messages.success(request, f'С возвращением, {user.first_name or user.username}!')
            return redirect('users:dashboard')

        _register_login_fail(request)
        logger.warning('Неудачная попытка входа: username=%s ip=%s',
                       request.POST.get('username', '')[:50], _client_ip(request))
        # Порог мог быть достигнут только что — пересчитываем
        captcha_required = _login_fail_count(request) >= LOGIN_CAPTCHA_THRESHOLD
    else:
        form = FormClass()

    context = {'form': form, 'captcha_required': captcha_required}
    if captcha_required:
        context.update(_new_captcha_context())
    return render(request, 'users/login.html', context)


# ==================== ВОССТАНОВЛЕНИЕ ПАРОЛЯ ====================

def password_reset_view(request):
    """Шаг 1: email + капча -> код на почту.

    Не раскрываем, существует ли email в базе (anti-enumeration):
    сообщение всегда одинаковое, переход на ввод кода происходит всегда.
    """
    if request.user.is_authenticated:
        return redirect('users:dashboard')

    if request.method == 'POST':
        if _is_rate_limited(request, 'pwreset', limit=8, window_seconds=3600):
            messages.error(request, 'Слишком много запросов. Попробуйте позже.')
            form = PasswordResetStartForm()
        else:
            form = PasswordResetStartForm(request.POST)
            if form.is_valid():
                email = form.cleaned_data['email']
                user = CustomUser.objects.filter(email__iexact=email).first()
                try:
                    if user:
                        token = email_verification.start_password_reset(email, user.pk)
                        request.session['pwreset_token'] = token
                    else:
                        # Фиктивный токен: страница кода выглядит одинаково,
                        # существование email не раскрывается
                        request.session['pwreset_token'] = ''
                        request.session['pwreset_fake_email'] = email
                except VerificationError as e:
                    messages.error(request, str(e))
                else:
                    return redirect('users:password_reset_verify')
    else:
        form = PasswordResetStartForm()

    context = {'form': form, **_new_captcha_context()}
    return render(request, 'users/password_reset.html', context)


def password_reset_verify_view(request):
    """Шаг 2: ввод кода из письма."""
    if request.user.is_authenticated:
        return redirect('users:dashboard')

    token = request.session.get('pwreset_token')
    fake_email = request.session.get('pwreset_fake_email')
    email = email_verification.get_pending_email(token, 'reset') if token else None

    if not email and not fake_email:
        messages.error(request, 'Сессия восстановления истекла. Начните заново.')
        return redirect('users:password_reset')

    if request.method == 'POST':
        form = VerificationCodeForm(request.POST)
        if form.is_valid():
            if not token:
                # email не существует — код всегда «неверный»
                form.add_error('code', 'Неверный код. Осталось попыток: 4.')
            else:
                try:
                    data = email_verification.verify_code(
                        token, form.cleaned_data['code'], 'reset')
                except VerificationError as e:
                    form.add_error('code', str(e))
                else:
                    request.session.pop('pwreset_token', None)
                    request.session['pwreset_user_id'] = data['user_id']
                    return redirect('users:password_reset_set')
    else:
        form = VerificationCodeForm()

    return render(request, 'users/password_reset_verify.html', {
        'form': form,
        'email': email or fake_email,
    })


def password_reset_set_view(request):
    """Шаг 3: установка нового пароля (код уже подтверждён)."""
    if request.user.is_authenticated:
        return redirect('users:dashboard')

    user_id = request.session.get('pwreset_user_id')
    if not user_id:
        return redirect('users:password_reset')

    user = CustomUser.objects.filter(pk=user_id).first()
    if not user:
        request.session.pop('pwreset_user_id', None)
        return redirect('users:password_reset')

    if request.method == 'POST':
        form = PasswordResetSetForm(request.POST, user=user)
        if form.is_valid():
            user.set_password(form.cleaned_data['password1'])
            user.save(update_fields=['password'])
            request.session.pop('pwreset_user_id', None)
            request.session.pop('pwreset_fake_email', None)
            logger.info('Пароль сброшен: user_id=%s', user.pk)
            messages.success(request, 'Пароль изменён. Войдите с новым паролем.')
            return redirect('users:login')
    else:
        form = PasswordResetSetForm(user=user)

    return render(request, 'users/password_reset_set.html', {'form': form})


def logout_view(request):
    """Выход из системы."""
    logout(request)
    messages.info(request, 'Вы вышли из системы')
    return redirect('main:home')


@login_required
def dashboard_view(request):
    """Главная страница личного кабинета - перенаправление по роли."""
    # Если пользователь ещё не прошёл онбординг — отправляем его туда.
    if not request.user.onboarding_completed:
        return redirect('users:onboarding')

    if request.user.is_moderator or request.user.is_superuser:
        return redirect('moderator:dashboard')
    if request.user.is_teacher:
        return redirect('teachers:dashboard')
    return redirect('students:dashboard')


# ==================== ПРОФИЛЬ ====================

@login_required
def profile_view(request):
    """Просмотр и редактирование профиля."""
    user = request.user

    FormClass = TeacherProfileForm if user.is_teacher else UserProfileForm

    if request.method == 'POST':
        form = FormClass(request.POST, request.FILES, instance=user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Профиль обновлён!')
            return redirect('users:profile')
    else:
        form = FormClass(instance=user)

    return render(request, 'users/profile.html', {'form': form})


# ==================== НАСТРОЙКИ ВИЗУАЛА ====================

@login_required
def settings_view(request):
    """Страница настроек визуала."""
    settings, created = UserSettings.objects.get_or_create(user=request.user)

    context = {
        'settings': settings,
        'unread_notifications_count': 0,
    }
    return render(request, 'users/settings.html', context)


@login_required
def get_user_settings(request):
    """API для получения настроек пользователя."""
    settings, created = UserSettings.objects.get_or_create(user=request.user)

    return JsonResponse({
        'theme': settings.theme,
        'font_size': settings.font_size,
        'language': settings.language,
        'css_variables': settings.get_css_variables(),
    })


@login_required
@require_POST
def save_user_settings(request):
    """API для сохранения настроек пользователя.

    Все значения проверяются по choices модели — произвольные строки или
    числа в БД не попадут. Текст исключений клиенту не раскрывается.
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'success': False, 'error': 'Некорректный формат данных'}, status=400)

    settings, created = UserSettings.objects.get_or_create(user=request.user)

    valid_themes = {v for v, _ in UserSettings.THEME_CHOICES}
    valid_sizes = {v for v, _ in UserSettings.FONT_SIZE_CHOICES}
    valid_languages = {v for v, _ in UserSettings.LANGUAGE_CHOICES}

    if 'theme' in data:
        if data['theme'] not in valid_themes:
            return JsonResponse({'success': False, 'error': 'Недопустимая тема'}, status=400)
        settings.theme = data['theme']

    if 'font_size' in data:
        try:
            font_size = int(data['font_size'])
        except (TypeError, ValueError):
            return JsonResponse({'success': False, 'error': 'Недопустимый размер шрифта'}, status=400)
        if font_size not in valid_sizes:
            return JsonResponse({'success': False, 'error': 'Недопустимый размер шрифта'}, status=400)
        settings.font_size = font_size

    if 'language' in data:
        if data['language'] not in valid_languages:
            return JsonResponse({'success': False, 'error': 'Недопустимый язык'}, status=400)
        settings.language = data['language']

    try:
        settings.save()
    except Exception:
        logger.exception('Ошибка сохранения настроек пользователя id=%s', request.user.pk)
        return JsonResponse({'success': False, 'error': 'Не удалось сохранить настройки'}, status=500)

    return JsonResponse({
        'success': True,
        'message': 'Настройки сохранены',
        'css_variables': settings.get_css_variables()
    })
