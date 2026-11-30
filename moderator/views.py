"""Панель модератора — полный мониторинг и управление платформой.

БЕЗОПАСНОСТЬ (несколько уровней):
1. По умолчанию доступ ТОЛЬКО у суперпользователя. Чтобы пускать также
   пользователей с is_moderator=True, добавьте в settings.py:
       MODERATOR_ALLOW_MODERATORS = True
2. Каждая попытка входа (успешная и отклонённая) пишется в журнал доступа
   с IP-адресом и браузером.
3. Каждое изменение данных пишется в журнал действий (полный аудит).
4. Все страницы панели отдаются с запретом кэширования — после выхода
   из аккаунта страницы нельзя увидеть кнопкой «Назад».
5. Все изменяющие действия — только POST + CSRF; удаление пользователя
   требует ввода его имени для подтверждения.
"""

from functools import wraps

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db.models import Avg, Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import ModeratorAccessLog, ModeratorActionLog

User = get_user_model()


# ==================== ДОСТУП ====================

def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        return xff.split(',')[0].strip()[:45] or None
    return request.META.get('REMOTE_ADDR') or None


def _is_allowed(user):
    """Кто имеет доступ к панели."""
    if user.is_superuser:
        return True
    if getattr(settings, 'MODERATOR_ALLOW_MODERATORS', False):
        return bool(getattr(user, 'is_moderator', False))
    return False


def _log_access(request, allowed):
    try:
        ModeratorAccessLog.objects.create(
            user=request.user if request.user.is_authenticated else None,
            username_attempted=getattr(request.user, 'username', '') or '',
            ip_address=_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:300],
            path=request.path[:300],
            was_allowed=allowed,
        )
    except Exception:
        pass  # журнал не должен ломать панель


def log_action(request, action, target='', details=''):
    """Аудит всех изменяющих действий."""
    try:
        ModeratorActionLog.objects.create(
            actor=request.user,
            action=action,
            target_repr=str(target)[:300],
            details=str(details)[:2000],
            ip_address=_client_ip(request),
        )
    except Exception:
        pass


def moderator_required(view_func):
    """Пускает только суперпользователя (и модераторов, если разрешено в settings).

    Отклонённые попытки всегда пишутся в журнал. Успешный вход пишется
    один раз за сессию, чтобы не раздувать журнал.
    """
    @wraps(view_func)
    @never_cache
    @login_required
    def _wrapped(request, *args, **kwargs):
        if not _is_allowed(request.user):
            _log_access(request, allowed=False)
            messages.error(request, 'У вас нет доступа к панели модератора.')
            return redirect('users:dashboard')
        if not request.session.get('mod_access_logged'):
            _log_access(request, allowed=True)
            request.session['mod_access_logged'] = True
        return view_func(request, *args, **kwargs)
    return _wrapped


# ==================== ПОИСК МОДЕЛЕЙ ====================

_model_cache = {}


def get_model(name):
    """Находит модель по имени класса в любом приложении проекта."""
    if name in _model_cache:
        return _model_cache[name]
    for model in apps.get_models():
        if model.__name__ == name:
            _model_cache[name] = model
            return model
    _model_cache[name] = None
    return None


def safe_count(model_name, **filters):
    model = get_model(model_name)
    if model is None:
        return 0
    try:
        return model.objects.filter(**filters).count() if filters else model.objects.count()
    except Exception:
        return 0


def safe_recent(model_name, order_field='-created_at', limit=8, select=None):
    model = get_model(model_name)
    if model is None:
        return []
    try:
        qs = model.objects.all()
        if select:
            qs = qs.select_related(*select)
        return list(qs.order_by(order_field)[:limit])
    except Exception:
        return []


# ==================== ГЛАВНАЯ ПАНЕЛЬ ====================

@moderator_required
def dashboard(request):
    now = timezone.now()
    week_ago = now - timezone.timedelta(days=7)
    day_ago = now - timezone.timedelta(days=1)

    stats = {
        # Пользователи
        'total_users': User.objects.count(),
        'teachers': User.objects.filter(is_teacher=True).count(),
        'students': User.objects.filter(is_teacher=False, is_superuser=False).count(),
        'new_users_week': User.objects.filter(date_joined__gte=week_ago).count(),
        'active_today': User.objects.filter(last_login__gte=day_ago).count(),
        'blocked_users': User.objects.filter(is_active=False).count(),

        # Обучение
        'courses': safe_count('Course'),
        'published_courses': safe_count('Course', is_published=True),
        'enrollments': safe_count('CourseEnrollment'),
        'enrollments_week': safe_count('CourseEnrollment', enrolled_at__gte=week_ago),
        'videos': safe_count('Video'),
        'tests': safe_count('Test'),
        'test_attempts': safe_count('TestAttempt'),
        'test_attempts_week': safe_count('TestAttempt', started_at__gte=week_ago),
        'live_lessons': safe_count('LiveLesson'),

        # Общение и контент
        'chat_messages': safe_count('Message'),
        'messages_week': safe_count('Message', created_at__gte=week_ago),
        'reels': safe_count('Reel'),
        'posts': safe_count('Post'),
        'reel_comments': safe_count('ReelComment'),

        # Сигналы
        'security_violations': safe_count('SecurityViolation'),
        'unresolved_feedback': safe_count('Feedback', is_resolved=False),
        'ideas': safe_count('Idea'),
    }

    context = {
        'stats': stats,
        'recent_users': User.objects.order_by('-date_joined')[:8],
        'recent_violations': safe_recent('SecurityViolation', '-last_attempt', 6, select=['user']),
        'recent_feedback': safe_recent('Feedback', '-created_at', 6, select=['user']),
        'recent_enrollments': safe_recent('CourseEnrollment', '-enrolled_at', 8, select=['student', 'course']),
        'recent_actions': ModeratorActionLog.objects.select_related('actor')[:6],
        'active_section': 'dashboard',
    }
    return render(request, 'moderator/dashboard.html', context)


# ==================== ПОЛЬЗОВАТЕЛИ ====================

@moderator_required
def users_list(request):
    qs = User.objects.all().order_by('-date_joined')

    q = request.GET.get('q', '').strip()
    role = request.GET.get('role', '')
    status = request.GET.get('status', '')

    if q:
        qs = qs.filter(
            Q(username__icontains=q) | Q(email__icontains=q) |
            Q(first_name__icontains=q) | Q(last_name__icontains=q)
        )
    if role == 'teacher':
        qs = qs.filter(is_teacher=True)
    elif role == 'student':
        qs = qs.filter(is_teacher=False, is_superuser=False)
    elif role == 'moderator':
        qs = qs.filter(Q(is_moderator=True) | Q(is_superuser=True))
    if status == 'active':
        qs = qs.filter(is_active=True)
    elif status == 'blocked':
        qs = qs.filter(is_active=False)

    paginator = Paginator(qs, 25)
    page = paginator.get_page(request.GET.get('page'))

    context = {
        'page': page,
        'q': q,
        'role': role,
        'status': status,
        'active_section': 'users',
    }
    return render(request, 'moderator/users.html', context)


@moderator_required
def user_detail(request, pk):
    person = get_object_or_404(User, pk=pk)

    def qs_for(model_name, field, order='-id', limit=10):
        model = get_model(model_name)
        if model is None:
            return []
        try:
            return list(model.objects.filter(**{field: person}).order_by(order)[:limit])
        except Exception:
            return []

    enrollments = qs_for('CourseEnrollment', 'student', '-enrolled_at', 20)
    test_attempts = qs_for('TestAttempt', 'student', '-started_at', 10)
    violations = qs_for('SecurityViolation', 'user', '-last_attempt', 10)
    feedback_items = qs_for('Feedback', 'user', '-created_at', 5)

    teacher_courses = qs_for('Course', 'teacher', '-created_at', 20) if person.is_teacher else []

    counters = {
        'messages': safe_count('Message', sender=person),
        'posts': safe_count('Post', author=person),
        'reels': safe_count('Reel', author=person),
        'video_progress': safe_count('VideoProgress', student=person),
        'achievements': safe_count('StudentAchievement', student=person),
        'words': safe_count('UserWord', user=person),
    }

    Notification = get_model('Notification')
    notification_types = Notification.NOTIFICATION_TYPE_CHOICES if Notification else []

    # Может ли текущий модератор управлять этим аккаунтом
    can_manage = (not person.is_superuser) and person.pk != request.user.pk

    context = {
        'person': person,
        'enrollments': enrollments,
        'test_attempts': test_attempts,
        'violations': violations,
        'feedback_items': feedback_items,
        'teacher_courses': teacher_courses,
        'counters': counters,
        'notification_types': notification_types,
        'can_manage': can_manage,
        'recent_actions_on_user': ModeratorActionLog.objects.filter(
            target_repr__icontains=f'@{person.username}'
        ).select_related('actor')[:8],
        'active_section': 'users',
    }
    return render(request, 'moderator/user_detail.html', context)


def _guard_target(request, person):
    """Общие запреты: нельзя трогать суперпользователей и самого себя."""
    if person.is_superuser:
        return 'Нельзя изменять аккаунт суперпользователя.'
    if person.pk == request.user.pk:
        return 'Нельзя изменять собственный аккаунт через панель.'
    return None


@moderator_required
@require_POST
def user_toggle_active(request, pk):
    """Блокировка/разблокировка пользователя."""
    person = get_object_or_404(User, pk=pk)
    error = _guard_target(request, person)
    if error:
        messages.error(request, error)
        return redirect('moderator:user_detail', pk=pk)

    person.is_active = not person.is_active
    person.save(update_fields=['is_active'])
    target = f'{person.get_full_name() or person.username} (@{person.username})'
    if person.is_active:
        log_action(request, 'user_unblock', target)
        messages.success(request, f'Пользователь {person.username} разблокирован.')
    else:
        log_action(request, 'user_block', target)
        messages.warning(request, f'Пользователь {person.username} заблокирован.')
    return redirect('moderator:user_detail', pk=pk)


@moderator_required
@require_POST
def user_update(request, pk):
    """Редактирование основных данных и ролей пользователя."""
    person = get_object_or_404(User, pk=pk)
    error = _guard_target(request, person)
    if error:
        messages.error(request, error)
        return redirect('moderator:user_detail', pk=pk)

    first_name = request.POST.get('first_name', '').strip()[:150]
    last_name = request.POST.get('last_name', '').strip()[:150]
    email = request.POST.get('email', '').strip()[:254]

    if email:
        try:
            validate_email(email)
        except ValidationError:
            messages.error(request, 'Некорректный email.')
            return redirect('moderator:user_detail', pk=pk)
        if User.objects.exclude(pk=person.pk).filter(email__iexact=email).exists():
            messages.error(request, 'Этот email уже занят другим пользователем.')
            return redirect('moderator:user_detail', pk=pk)

    changes = []
    if first_name != person.first_name:
        changes.append(f'имя: «{person.first_name}» → «{first_name}»')
        person.first_name = first_name
    if last_name != person.last_name:
        changes.append(f'фамилия: «{person.last_name}» → «{last_name}»')
        person.last_name = last_name
    if email != (person.email or ''):
        changes.append(f'email: «{person.email}» → «{email}»')
        person.email = email

    # Роли может менять только суперпользователь
    if request.user.is_superuser:
        is_teacher = request.POST.get('is_teacher') == 'on'
        is_moderator = request.POST.get('is_moderator') == 'on'
        if is_teacher != person.is_teacher:
            changes.append(f'преподаватель: {person.is_teacher} → {is_teacher}')
            person.is_teacher = is_teacher
        if hasattr(person, 'is_moderator') and is_moderator != person.is_moderator:
            changes.append(f'модератор: {person.is_moderator} → {is_moderator}')
            person.is_moderator = is_moderator

    if not changes:
        messages.info(request, 'Изменений нет.')
        return redirect('moderator:user_detail', pk=pk)

    person.save()
    log_action(request, 'user_update', f'@{person.username}', '; '.join(changes))
    messages.success(request, f'Данные пользователя {person.username} обновлены.')
    return redirect('moderator:user_detail', pk=pk)


@moderator_required
@require_POST
def user_reset_password(request, pk):
    """Сброс пароля: генерируется временный пароль, показывается один раз."""
    person = get_object_or_404(User, pk=pk)
    error = _guard_target(request, person)
    if error:
        messages.error(request, error)
        return redirect('moderator:user_detail', pk=pk)

    new_password = get_random_string(12, 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789')
    person.set_password(new_password)
    person.save(update_fields=['password'])
    log_action(request, 'user_password', f'@{person.username}')
    messages.success(
        request,
        f'Новый пароль для {person.username}: {new_password} — покажите его пользователю, '
        f'больше он нигде не отобразится.'
    )
    return redirect('moderator:user_detail', pk=pk)


@moderator_required
@require_POST
def user_delete(request, pk):
    """Удаление пользователя. Только суперпользователь + подтверждение именем."""
    person = get_object_or_404(User, pk=pk)
    if not request.user.is_superuser:
        messages.error(request, 'Удалять пользователей может только суперпользователь.')
        return redirect('moderator:user_detail', pk=pk)
    error = _guard_target(request, person)
    if error:
        messages.error(request, error)
        return redirect('moderator:user_detail', pk=pk)

    confirm = request.POST.get('confirm_username', '').strip()
    if confirm != person.username:
        messages.error(request, 'Имя пользователя для подтверждения не совпадает — удаление отменено.')
        return redirect('moderator:user_detail', pk=pk)

    target = f'{person.get_full_name() or person.username} (@{person.username}, id={person.pk})'
    person.delete()
    log_action(request, 'user_delete', target)
    messages.warning(request, f'Пользователь {confirm} полностью удалён.')
    return redirect('moderator:users')


# ==================== УВЕДОМЛЕНИЯ ====================

def _validate_notification_input(title, message, ntype, link, valid_types):
    """Валидация входных данных уведомления. Возвращает текст ошибки или None."""
    if not title:
        return 'Укажите заголовок уведомления.'
    if len(title) > 200:
        return 'Заголовок слишком длинный (максимум 200 символов).'
    if not message:
        return 'Укажите текст уведомления.'
    if len(message) > 2000:
        return 'Текст уведомления слишком длинный (максимум 2000 символов).'
    if ntype not in valid_types:
        return 'Недопустимый тип уведомления.'
    if link:
        if len(link) > 500:
            return 'Ссылка слишком длинная (максимум 500 символов).'
        ok = link.startswith('/') or link.startswith('https://') or link.startswith('http://')
        if not ok or link.startswith('//') or link.lower().startswith('javascript:'):
            return 'Ссылка должна начинаться с "/" (внутренняя) или "http(s)://".'
    return None


@moderator_required
def notifications_page(request):
    """Страница рассылки уведомлений: форма + история рассылок."""
    from students.models import Notification, NotificationBroadcast

    broadcasts = (
        NotificationBroadcast.objects
        .select_related('created_by')
        .prefetch_related('recipients')
        .order_by('-created_at')[:30]
    )

    context = {
        'notification_types': Notification.NOTIFICATION_TYPE_CHOICES,
        'audiences': NotificationBroadcast.AUDIENCE_CHOICES,
        'broadcasts': broadcasts,
        'total_users': User.objects.filter(is_active=True).count(),
        'total_students': User.objects.filter(is_active=True, is_teacher=False, is_superuser=False).count(),
        'total_teachers': User.objects.filter(is_active=True, is_teacher=True).count(),
        'active_section': 'notifications',
    }
    return render(request, 'moderator/notifications.html', context)


@moderator_required
def notifications_user_search(request):
    """JSON-поиск пользователей для выбора получателей (минимум 2 символа)."""
    from django.http import JsonResponse

    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})

    users = (
        User.objects.filter(is_active=True)
        .filter(
            Q(username__icontains=q) | Q(email__icontains=q) |
            Q(first_name__icontains=q) | Q(last_name__icontains=q)
        )
        .order_by('username')[:12]
    )
    return JsonResponse({'results': [
        {
            'id': u.pk,
            'username': u.username,
            'full_name': u.get_full_name(),
            'email': u.email or '',
            'is_teacher': u.is_teacher,
        }
        for u in users
    ]})


@moderator_required
@require_POST
def notifications_send(request):
    """Создание и мгновенная отправка рассылки из панели модератора."""
    from students.models import Notification, NotificationBroadcast

    title = request.POST.get('title', '').strip()
    message = request.POST.get('message', '').strip()
    ntype = request.POST.get('notification_type', 'system').strip()
    link = request.POST.get('link', '').strip()
    audience = request.POST.get('audience', '').strip()
    redirect_to = request.POST.get('next', '') or 'moderator:notifications'

    valid_types = {value for value, _ in Notification.NOTIFICATION_TYPE_CHOICES}
    valid_audiences = {value for value, _ in NotificationBroadcast.AUDIENCE_CHOICES}

    error = _validate_notification_input(title, message, ntype, link, valid_types)
    if error is None and audience not in valid_audiences:
        error = 'Выберите аудиторию рассылки.'

    selected_users = []
    if error is None and audience == 'selected':
        try:
            ids = [int(x) for x in request.POST.getlist('user_ids') if str(x).strip()]
        except (TypeError, ValueError):
            ids = []
        ids = list(dict.fromkeys(ids))[:500]  # без дублей, максимум 500 за раз
        selected_users = list(User.objects.filter(pk__in=ids, is_active=True))
        if not selected_users:
            error = 'Выберите хотя бы одного получателя.'

    if error:
        messages.error(request, error)
        if redirect_to.startswith('moderator:user_detail:'):
            return redirect('moderator:user_detail', pk=int(redirect_to.rsplit(':', 1)[1]))
        return redirect('moderator:notifications')

    broadcast = NotificationBroadcast.objects.create(
        title=title,
        message=message,
        notification_type=ntype,
        link=link,
        audience=audience,
        created_by=request.user,
    )
    if audience == 'selected':
        broadcast.recipients.set(selected_users)

    count = broadcast.send()
    log_action(request, 'notification_send', f'«{title}»', f'аудитория: {audience}, получателей: {count}')
    messages.success(
        request,
        f'Уведомление «{title}» отправлено. Получателей: {count}.'
    )
    if redirect_to.startswith('moderator:user_detail:'):
        return redirect('moderator:user_detail', pk=int(redirect_to.rsplit(':', 1)[1]))
    return redirect('moderator:notifications')


# ==================== КОНТЕНТ ====================

@moderator_required
def content_overview(request):
    courses = []
    Course = get_model('Course')
    if Course:
        try:
            courses = list(
                Course.objects.select_related('teacher')
                .annotate(students_count=Count('enrollments', distinct=True))
                .order_by('-created_at')[:50]
            )
        except Exception:
            courses = list(Course.objects.select_related('teacher').order_by('-created_at')[:50])

    context = {
        'courses': courses,
        'videos': safe_recent('Video', '-created_at', 20, select=['teacher']),
        'tests': safe_recent('Test', '-created_at', 20, select=['teacher']),
        'materials': safe_recent('Material', '-created_at', 20, select=['teacher']),
        'live_lessons': safe_recent('LiveLesson', '-created_at', 20, select=['teacher', 'course']),
        'active_section': 'content',
    }
    return render(request, 'moderator/content.html', context)


@moderator_required
@require_POST
def course_toggle_published(request, pk):
    """Снять курс с публикации / опубликовать (модерация контента)."""
    Course = get_model('Course')
    if Course is None:
        messages.error(request, 'Модель курсов не найдена.')
        return redirect('moderator:content')
    course = get_object_or_404(Course, pk=pk)
    course.is_published = not course.is_published
    course.save(update_fields=['is_published'])
    action = 'course_publish' if course.is_published else 'course_unpublish'
    log_action(request, action, f'«{course.title}» (id={course.pk})')
    if course.is_published:
        messages.success(request, f'Курс «{course.title}» опубликован.')
    else:
        messages.warning(request, f'Курс «{course.title}» снят с публикации.')
    return redirect('moderator:content')


# ==================== АКТИВНОСТЬ ====================

@moderator_required
def activity_monitor(request):
    context = {
        'messages_feed': safe_recent('Message', '-created_at', 30, select=['sender', 'room']),
        'posts_feed': safe_recent('Post', '-created_at', 15, select=['author']),
        'reels_feed': safe_recent('Reel', '-created_at', 15, select=['author']),
        'reel_comments_feed': safe_recent('ReelComment', '-created_at', 15, select=['user', 'reel']),
        'enrollments_feed': safe_recent('CourseEnrollment', '-enrolled_at', 20, select=['student', 'course']),
        'test_attempts_feed': safe_recent('TestAttempt', '-started_at', 20, select=['student', 'test']),
        'active_section': 'activity',
    }
    return render(request, 'moderator/activity.html', context)


# ==================== БЕЗОПАСНОСТЬ ====================

VIOLATION_TYPE_LABELS = {
    'screenshot': 'Скриншот',
    'copy': 'Копирование',
    'tab_switch': 'Уход со вкладки',
    'devtools': 'DevTools',
    'paste': 'Вставка',
    'print': 'Печать',
    'save': 'Сохранение страницы',
    'context_menu': 'Контекстное меню',
    'select_text': 'Выделение текста',
}


def parse_user_agent(ua):
    """Короткая человекочитаемая подпись браузера и ОС из User-Agent.

    Порядок проверок важен: Chrome содержит 'Safari', Edge содержит 'Chrome',
    Опера содержит 'Chrome' и т.д. Также помечаем экзотические/анти-детект
    браузеры, которыми чаще всего пытаются обходить ограничения.
    """
    if not ua:
        return {'browser': '—', 'os': '', 'mobile': False, 'suspicious': False}
    u = ua.lower()

    # Явные признаки автоматизации/обхода — их стоит подсветить
    suspicious = any(k in u for k in (
        'headless', 'phantomjs', 'selenium', 'puppeteer', 'playwright',
        'electron', 'python-requests', 'curl/', 'wget/', 'bot', 'spider',
    ))

    if 'yabrowser' in u:
        browser = 'Яндекс.Браузер'
    elif 'edg/' in u or 'edge/' in u:
        browser = 'Edge'
    elif 'opr/' in u or 'opera' in u:
        browser = 'Opera'
    elif 'samsungbrowser' in u:
        browser = 'Samsung Browser'
    elif 'firefox/' in u:
        browser = 'Firefox'
    elif 'chrome/' in u or 'crios/' in u:
        browser = 'Chrome'
    elif 'safari/' in u:
        browser = 'Safari'
    else:
        browser = 'Неизвестный'
        suspicious = True

    if 'android' in u:
        os_name, mobile = 'Android', True
    elif 'iphone' in u or 'ipad' in u or 'ipod' in u:
        os_name, mobile = 'iOS', True
    elif 'windows' in u:
        os_name, mobile = 'Windows', False
    elif 'mac os' in u or 'macintosh' in u:
        os_name, mobile = 'macOS', False
    elif 'linux' in u:
        os_name, mobile = 'Linux', False
    else:
        os_name, mobile = '', False

    return {'browser': browser, 'os': os_name, 'mobile': mobile, 'suspicious': suspicious}


def _filtered_violations_qs(request, SecurityViolation):
    """Общий фильтр для страницы и CSV-экспорта."""
    qs = SecurityViolation.objects.select_related('user', 'test').order_by('-last_attempt')
    vtype = request.GET.get('type', '')
    if vtype and vtype in VIOLATION_TYPE_LABELS:
        qs = qs.filter(violation_type=vtype)
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(user__username__icontains=q) |
            Q(user__email__icontains=q) |
            Q(user__first_name__icontains=q) |
            Q(user__last_name__icontains=q)
        )
    period = request.GET.get('period', '')
    now = timezone.now()
    if period == 'today':
        qs = qs.filter(last_attempt__date=now.date())
    elif period == 'week':
        qs = qs.filter(last_attempt__gte=now - timezone.timedelta(days=7))
    elif period == 'month':
        qs = qs.filter(last_attempt__gte=now - timezone.timedelta(days=30))
    return qs


@moderator_required
def security_monitor(request):
    violations = []
    type_stats = []
    total_incidents = 0
    SecurityViolation = get_model('SecurityViolation')
    if SecurityViolation:
        try:
            qs = _filtered_violations_qs(request, SecurityViolation)
            paginator = Paginator(qs, 20)
            violations = paginator.get_page(request.GET.get('page'))
            # Человекочитаемая подпись браузера/устройства для каждой записи
            for v in violations:
                v.ua_info = parse_user_agent(v.user_agent)

            # Сводка по типам (по всем записям, без учёта фильтров)
            raw_stats = (
                SecurityViolation.objects.values('violation_type')
                .annotate(total=Sum('violation_count'), rows=Count('id'))
                .order_by('-total')
            )
            type_stats = []
            for s in raw_stats:
                s['label'] = VIOLATION_TYPE_LABELS.get(s['violation_type'], s['violation_type'])
                total_incidents += s['total'] or 0
                type_stats.append(s)
        except Exception:
            violations = []

    top_violators = []
    if SecurityViolation:
        try:
            top_violators = (
                SecurityViolation.objects
                .values('user__username', 'user__id', 'user__email')
                .annotate(total=Sum('violation_count'), types=Count('violation_type', distinct=True))
                .order_by('-total')[:10]
            )
        except Exception:
            top_violators = []

    # Журнал доступа в саму панель — тоже часть безопасности
    access_log = ModeratorAccessLog.objects.select_related('user')[:30]

    context = {
        'violations': violations,
        'type_stats': type_stats,
        'total_incidents': total_incidents,
        'violation_types': VIOLATION_TYPE_LABELS,
        'top_violators': top_violators,
        'blocked_users': User.objects.filter(is_active=False).order_by('-date_joined')[:20],
        'access_log': access_log,
        'cur_type': request.GET.get('type', ''),
        'cur_q': request.GET.get('q', ''),
        'cur_period': request.GET.get('period', ''),
        'active_section': 'security',
    }
    return render(request, 'moderator/security.html', context)


@moderator_required
def violations_export(request):
    """Выгрузка журнала нарушений в CSV (учитывает активные фильтры)."""
    SecurityViolation = get_model('SecurityViolation')
    if SecurityViolation is None:
        messages.error(request, 'Модель нарушений не найдена.')
        return redirect('moderator:security')

    import csv
    from django.http import HttpResponse

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="security_violations.csv"'
    response.write('\ufeff')  # BOM, чтобы Excel открыл кириллицу
    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Логин', 'Имя', 'Фамилия', 'Email', 'Тип нарушения',
                     'Кол-во', 'Тест', 'IP', 'Первое', 'Последнее', 'User Agent'])
    qs = _filtered_violations_qs(request, SecurityViolation)
    for v in qs.iterator():
        writer.writerow([
            v.user.username, v.user.first_name, v.user.last_name,
            v.user.email or '',
            VIOLATION_TYPE_LABELS.get(v.violation_type, v.violation_type),
            v.violation_count,
            v.test.title if v.test else '',
            v.ip_address or '',
            timezone.localtime(v.created_at).strftime('%d.%m.%Y %H:%M'),
            timezone.localtime(v.last_attempt).strftime('%d.%m.%Y %H:%M'),
            (v.user_agent or '')[:200],
        ])
    log_action(request, 'violations_export', f'фильтры: {request.GET.urlencode() or "нет"}')
    return response


@moderator_required
@require_POST
def violations_clear_user(request, user_id):
    """Сброс ВСЕХ нарушений пользователя одной кнопкой (ложные срабатывания)."""
    SecurityViolation = get_model('SecurityViolation')
    if SecurityViolation is None:
        messages.error(request, 'Модель нарушений не найдена.')
        return redirect('moderator:security')
    target_user = get_object_or_404(User, pk=user_id)
    deleted, _ = SecurityViolation.objects.filter(user=target_user).delete()
    log_action(request, 'violations_clear_user', f'@{target_user.username}', f'удалено {deleted} записей')
    messages.success(request, f'Все нарушения пользователя {target_user.username} сброшены ({deleted}).')
    return redirect('moderator:security')


@moderator_required
@require_POST
def violation_clear(request, pk):
    """Удаление записи о нарушении (например, ложное срабатывание)."""
    SecurityViolation = get_model('SecurityViolation')
    if SecurityViolation is None:
        messages.error(request, 'Модель нарушений не найдена.')
        return redirect('moderator:security')
    violation = get_object_or_404(SecurityViolation, pk=pk)
    target = f'@{violation.user.username}: {violation.violation_type} x{violation.violation_count}'
    violation.delete()
    log_action(request, 'violation_clear', target)
    messages.success(request, 'Запись о нарушении удалена.')
    return redirect('moderator:security')


# ==================== ТЕСТЫ: НАРУШЕНИЯ ПО КУРСАМ ====================

@moderator_required
def tests_monitor(request):
    """Каскадный разбор: курс -> тест -> студенты -> нарушения конкретного студента.

    Всё через GET-параметры (course, test, student), так что любое состояние
    страницы можно открыть по прямой ссылке или обновить без потери контекста.
    """
    Course = get_model('Course')
    Test = get_model('Test')
    SecurityViolation = get_model('SecurityViolation')
    TestAttempt = get_model('TestAttempt')
    CourseEnrollment = get_model('CourseEnrollment')

    courses = Course.objects.order_by('title') if Course else []

    selected_course = None
    tests = []
    selected_test = None
    students = []
    selected_student = None
    student_violations = []
    student_attempts = []

    course_id = request.GET.get('course')
    if Course and course_id:
        selected_course = Course.objects.filter(pk=course_id).first()

    if selected_course and Test:
        # Тесты курса ищем через структуру модулей (ModuleItem -> Module -> Course)
        tests = (
            Test.objects
            .filter(moduleitem__module__course=selected_course)
            .distinct()
            .order_by('title')
        )

    test_id = request.GET.get('test')
    if test_id and tests:
        selected_test = next((t for t in tests if str(t.pk) == str(test_id)), None)

    if selected_course and CourseEnrollment:
        # Студенты курса + агрегаты нарушений (по выбранному тесту или по всем тестам курса)
        enrollments = (
            CourseEnrollment.objects
            .filter(course=selected_course)
            .select_related('student')
            .order_by('student__first_name', 'student__username')
        )
        viol_filter = {}
        if SecurityViolation:
            if selected_test:
                viol_filter['test'] = selected_test
            else:
                viol_filter['test__in'] = list(tests) if tests else []
        for enr in enrollments:
            total = 0
            types_count = 0
            if SecurityViolation and (selected_test or tests):
                agg = (
                    SecurityViolation.objects
                    .filter(user=enr.student, **viol_filter)
                    .aggregate(total=Sum('violation_count'), types=Count('violation_type', distinct=True))
                )
                total = agg['total'] or 0
                types_count = agg['types'] or 0
            students.append({
                'user': enr.student,
                'enrolled_at': enr.enrolled_at,
                'progress': enr.progress_percent,
                'violations_total': total,
                'violation_types': types_count,
            })
        # Нарушители — наверх списка
        students.sort(key=lambda s: -s['violations_total'])

    student_id = request.GET.get('student')
    if student_id and selected_course:
        selected_student = User.objects.filter(pk=student_id).first()

    if selected_student and SecurityViolation:
        sv_qs = SecurityViolation.objects.filter(user=selected_student).select_related('test', 'attempt')
        if selected_test:
            sv_qs = sv_qs.filter(test=selected_test)
        elif tests:
            sv_qs = sv_qs.filter(test__in=list(tests))
        student_violations = list(sv_qs.order_by('-last_attempt'))
        for v in student_violations:
            v.ua_info = parse_user_agent(v.user_agent)

        if TestAttempt:
            at_qs = TestAttempt.objects.filter(student=selected_student).select_related('test')
            if selected_test:
                at_qs = at_qs.filter(test=selected_test)
            elif tests:
                at_qs = at_qs.filter(test__in=list(tests))
            student_attempts = list(at_qs.order_by('-started_at')[:20])

    context = {
        'courses': courses,
        'selected_course': selected_course,
        'tests': tests,
        'selected_test': selected_test,
        'students': students,
        'selected_student': selected_student,
        'student_violations': student_violations,
        'student_attempts': student_attempts,
        'active_section': 'tests',
    }
    return render(request, 'moderator/tests_security.html', context)


# ==================== ОБРАТНАЯ СВЯЗЬ ====================

@moderator_required
def feedback_monitor(request):
    feedback_page = []
    Feedback = get_model('Feedback')
    if Feedback:
        try:
            qs = Feedback.objects.select_related('user').order_by('is_resolved', '-created_at')
            paginator = Paginator(qs, 25)
            feedback_page = paginator.get_page(request.GET.get('page'))
        except Exception:
            feedback_page = []

    ideas = []
    Idea = get_model('Idea')
    if Idea:
        try:
            ideas = list(Idea.objects.select_related('user').order_by('-votes_count', '-created_at')[:30])
        except Exception:
            ideas = []

    context = {
        'feedback_page': feedback_page,
        'ideas': ideas,
        'active_section': 'feedback',
    }
    return render(request, 'moderator/feedback.html', context)


@moderator_required
@require_POST
def feedback_toggle_resolved(request, pk):
    """Отметить обращение решённым / открыть заново."""
    Feedback = get_model('Feedback')
    if Feedback is None:
        messages.error(request, 'Модель обратной связи не найдена.')
        return redirect('moderator:feedback')
    item = get_object_or_404(Feedback, pk=pk)
    item.is_resolved = not item.is_resolved
    item.save(update_fields=['is_resolved'])
    who = f'@{item.user.username}' if getattr(item, 'user', None) else 'аноним'
    if item.is_resolved:
        log_action(request, 'feedback_resolve', f'обращение #{item.pk} от {who}')
        messages.success(request, 'Обращение отмечено как решённое.')
    else:
        log_action(request, 'feedback_reopen', f'обращение #{item.pk} от {who}')
        messages.info(request, 'Обращение открыто заново.')
    return redirect('moderator:feedback')


# ==================== ЖУРНАЛ ====================

@moderator_required
def logs_page(request):
    """Полный аудит: действия модераторов и попытки доступа в панель."""
    tab = request.GET.get('tab', 'actions')

    actions_qs = ModeratorActionLog.objects.select_related('actor')
    access_qs = ModeratorAccessLog.objects.select_related('user')

    action_filter = request.GET.get('action', '')
    if action_filter:
        actions_qs = actions_qs.filter(action=action_filter)
    denied_only = request.GET.get('denied') == '1'
    if denied_only:
        access_qs = access_qs.filter(was_allowed=False)

    if tab == 'access':
        page = Paginator(access_qs, 40).get_page(request.GET.get('page'))
    else:
        tab = 'actions'
        page = Paginator(actions_qs, 40).get_page(request.GET.get('page'))

    context = {
        'tab': tab,
        'page': page,
        'action_filter': action_filter,
        'denied_only': denied_only,
        'action_choices': ModeratorActionLog.ACTION_CHOICES,
        'denied_count': ModeratorAccessLog.objects.filter(was_allowed=False).count(),
        'active_section': 'logs',
    }
    return render(request, 'moderator/logs.html', context)


# ==================== ТЕХ. ПОДДЕРЖКА ====================

@moderator_required
def support_inbox(request):
    """Входящие обращения преподавателей в тех. поддержку."""
    from chats.models import ChatRoom, SupportSettings

    SupportSettings.mark_moderator_seen()
    support_settings = SupportSettings.load()

    rooms = (
        ChatRoom.objects.filter(is_support=True)
        .select_related('created_by')
        .prefetch_related('participants')
        .order_by('-updated_at')
    )

    rooms_data = []
    for room in rooms:
        teacher = room.support_teacher
        if teacher is None:
            continue
        # Не показываем модератору его собственный teacher-чат:
        # у одного человека может быть сразу is_teacher и is_moderator.
        if teacher.pk == request.user.pk:
            continue

        last_message = room.last_message
        membership = room.memberships.filter(user=request.user).first()
        unread_qs = room.messages.filter(sender=teacher, is_deleted=False)
        if membership and membership.last_read_at:
            unread_qs = unread_qs.filter(created_at__gt=membership.last_read_at)

        rooms_data.append({
            'room': room,
            'teacher': teacher,
            'last_message': last_message,
            'unread': unread_qs.count(),
        })

    context = {
        'rooms_data': rooms_data,
        'support_settings': support_settings,
        'active_section': 'support',
    }
    return render(request, 'moderator/support.html', context)


@moderator_required
def support_room(request, room_id):
    """Чат модератора с конкретным преподавателем."""
    from chats.models import ChatMembership, ChatRoom, SupportSettings

    SupportSettings.mark_moderator_seen()
    support_settings = SupportSettings.load()

    room = get_object_or_404(
        ChatRoom.objects.prefetch_related('participants'),
        pk=room_id,
        is_support=True,
    )
    teacher = room.support_teacher

    ChatMembership.objects.get_or_create(room=room, user=request.user)
    room.memberships.filter(user=request.user).update(last_read_at=timezone.now())

    chat_messages = room.messages.select_related('sender').order_by('created_at')[:300]

    context = {
        'room': room,
        'teacher': teacher,
        'chat_messages': chat_messages,
        'support_settings': support_settings,
        'active_section': 'support',
    }
    return render(request, 'moderator/support_room.html', context)


@moderator_required
@require_POST
def support_avatar(request):
    """Смена аватара тех. поддержки."""
    from chats.models import SupportSettings

    support_settings = SupportSettings.load()
    if request.FILES.get('avatar'):
        if support_settings.avatar:
            support_settings.avatar.delete(save=False)
        support_settings.avatar = request.FILES['avatar']
        support_settings.save()
        messages.success(request, 'Аватар тех. поддержки обновлён.')
    else:
        messages.error(request, 'Выберите файл изображения.')
    return redirect(request.POST.get('next') or 'moderator:support')


# ==================== КОНТРОЛЬ ПРЕПОДАВАТЕЛЕЙ ====================

def _fact_duration_minutes(lesson):
    """Фактическая длительность урока в минутах (None, если не проводился)."""
    if lesson.started_at and lesson.ended_at:
        return int((lesson.ended_at - lesson.started_at).total_seconds() // 60)
    return None


@moderator_required
def teachers_list(request):
    """Все преподаватели платформы со сводкой по урокам и активности."""
    LiveLesson = get_model('LiveLesson')

    qs = User.objects.filter(is_teacher=True).order_by('-last_login')
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(username__icontains=q) | Q(email__icontains=q) |
            Q(first_name__icontains=q) | Q(last_name__icontains=q)
        )

    paginator = Paginator(qs, 25)
    page = paginator.get_page(request.GET.get('page'))

    rows = []
    for t in page.object_list:
        courses_count = safe_count('Course', teacher=t)
        finished = live_total = participants_total = 0
        total_minutes = 0
        last_lesson_at = None
        if LiveLesson is not None:
            lessons = LiveLesson.objects.filter(teacher=t)
            live_total = lessons.count()
            for lesson in lessons:
                if lesson.status == 'finished':
                    finished += 1
                    dur = _fact_duration_minutes(lesson)
                    if dur:
                        total_minutes += dur
                if lesson.started_at and (last_lesson_at is None or lesson.started_at > last_lesson_at):
                    last_lesson_at = lesson.started_at
            participants_total = safe_count('LessonParticipant', lesson__teacher=t)
        rows.append({
            'teacher': t,
            'courses': courses_count,
            'lessons_total': live_total,
            'lessons_finished': finished,
            'total_minutes': total_minutes,
            'participants_total': participants_total,
            'last_lesson_at': last_lesson_at,
        })

    context = {
        'page': page,
        'rows': rows,
        'q': q,
        'active_section': 'teachers',
    }
    return render(request, 'moderator/teachers.html', context)


@moderator_required
def teacher_detail(request, pk):
    """Полное досье преподавателя: входы, курсы, все уроки с фактами."""
    person = get_object_or_404(User, pk=pk, is_teacher=True)
    LiveLesson = get_model('LiveLesson')
    CourseEnrollment = get_model('CourseEnrollment')

    # --- Курсы со счётчиками студентов ---
    Course = get_model('Course')
    courses = []
    if Course is not None:
        try:
            courses = list(
                Course.objects.filter(teacher=person)
                .annotate(students_count=Count('enrollments', distinct=True))
                .order_by('-created_at')
            )
        except Exception:
            courses = list(Course.objects.filter(teacher=person).order_by('-created_at'))

    # --- Все живые уроки с фактическими данными ---
    lessons = []
    totals = {'finished': 0, 'cancelled': 0, 'scheduled_or_live': 0,
              'total_minutes': 0, 'participants': 0}
    status_filter = request.GET.get('status', '')
    if LiveLesson is not None:
        lesson_qs = (
            LiveLesson.objects.filter(teacher=person)
            .select_related('course')
            .annotate(
                participant_count=Count('participants', distinct=True),
                avg_rating=Avg('reviews__rating'),
            )
            .order_by('-scheduled_at')
        )
        for lesson in lesson_qs:
            dur = _fact_duration_minutes(lesson)
            if lesson.status == 'finished':
                totals['finished'] += 1
                if dur:
                    totals['total_minutes'] += dur
            elif lesson.status == 'cancelled':
                totals['cancelled'] += 1
            else:
                totals['scheduled_or_live'] += 1
            totals['participants'] += lesson.participant_count
            if status_filter and lesson.status != status_filter:
                continue
            lessons.append({'obj': lesson, 'fact_minutes': dur})

    # --- Все студенты преподавателя (по записям на его курсы) ---
    students = []
    if CourseEnrollment is not None:
        try:
            seen = set()
            enrollments = (
                CourseEnrollment.objects.filter(course__teacher=person)
                .select_related('student', 'course')
                .order_by('student__last_name', 'student__first_name')
            )
            for e in enrollments:
                if e.student_id in seen:
                    continue
                seen.add(e.student_id)
                students.append(e.student)
        except Exception:
            pass

    context = {
        'person': person,
        'courses': courses,
        'lessons': lessons,
        'totals': totals,
        'students': students,
        'status_filter': status_filter,
        'active_section': 'teachers',
    }
    return render(request, 'moderator/teacher_detail.html', context)


@moderator_required
def teacher_lesson_detail(request, pk, lesson_id):
    """Разбор конкретного урока: каждый студент с почтой, временем входа
    и фактическим временем присутствия; викторина и отзывы."""
    person = get_object_or_404(User, pk=pk, is_teacher=True)
    LiveLesson = get_model('LiveLesson')
    if LiveLesson is None:
        messages.error(request, 'Приложение живых уроков не установлено.')
        return redirect('moderator:teacher_detail', pk=pk)

    lesson = get_object_or_404(
        LiveLesson.objects.select_related('course'), pk=lesson_id, teacher=person
    )

    participants = list(
        lesson.participants.select_related('student').order_by('joined_at')
    )
    part_rows = []
    for p in participants:
        part_rows.append({
            'student': p.student,
            'joined_at': p.joined_at,
            'left_at': p.left_at,
            'is_online': p.is_online,
            'minutes': p.current_total_seconds() // 60,
        })

    quiz = None
    quiz_rows = []
    LiveQuiz = get_model('LiveQuiz')
    if LiveQuiz is not None:
        quiz = (
            lesson.quizzes.exclude(status='draft').order_by('-created_at').first()
        )
        if quiz:
            quiz_rows = list(
                quiz.participants.select_related('student')
                .order_by('-score', 'joined_at')
            )

    reviews = list(lesson.reviews.select_related('student').order_by('-created_at'))
    avg_rating = None
    if reviews:
        avg_rating = sum(r.rating for r in reviews) / len(reviews)

    context = {
        'person': person,
        'lesson': lesson,
        'fact_minutes': _fact_duration_minutes(lesson),
        'part_rows': part_rows,
        'quiz': quiz,
        'quiz_rows': quiz_rows,
        'quiz_question_count': quiz.question_count() if quiz else 0,
        'reviews': reviews,
        'avg_rating': avg_rating,
        'active_section': 'teachers',
    }
    return render(request, 'moderator/teacher_lesson.html', context)


@moderator_required
def teacher_lesson_export(request, pk, lesson_id):
    """Выгрузка участников урока в CSV (имя, фамилия, почта, время)."""
    import csv

    from django.http import HttpResponse

    person = get_object_or_404(User, pk=pk, is_teacher=True)
    LiveLesson = get_model('LiveLesson')
    if LiveLesson is None:
        return redirect('moderator:teacher_detail', pk=pk)
    lesson = get_object_or_404(LiveLesson, pk=lesson_id, teacher=person)

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="lesson_{lesson.pk}_participants.csv"'
    )
    response.write('\ufeff')  # BOM для Excel
    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Имя', 'Фамилия', 'Логин', 'Почта', 'Вошёл', 'Вышел', 'Минут на уроке'])
    for p in lesson.participants.select_related('student').order_by('joined_at'):
        s = p.student
        writer.writerow([
            s.first_name, s.last_name, s.username, s.email,
            timezone.localtime(p.joined_at).strftime('%d.%m.%Y %H:%M'),
            timezone.localtime(p.left_at).strftime('%d.%m.%Y %H:%M') if p.left_at else '',
            p.current_total_seconds() // 60,
        ])
    log_action(request, 'export', f'Участники урока «{lesson.title}» (@{person.username})')
    return response
