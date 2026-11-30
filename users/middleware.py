"""Middleware разграничения доступа по ролям.

Проверяет КАЖДЫЙ запрос: если пользователь зашёл на URL чужой роли —
мгновенно перенаправляет его в собственный кабинет. Роль читается из
базы данных при каждом запросе, поэтому смена галочки в админке
применяется сразу, без перезахода.

Подключение (settings.py, после AuthenticationMiddleware):

    MIDDLEWARE = [
        ...
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'users.middleware.RoleAccessMiddleware',
        ...
    ]
"""

from django.contrib import messages
from django.contrib.messages.api import MessageFailure
from django.shortcuts import redirect


def _safe_message(request, level_func, text):
    """Добавляет сообщение, если система сообщений уже инициализирована.

    Наш middleware может стоять в списке MIDDLEWARE выше MessageMiddleware —
    в этом случае request._messages ещё не существует и messages.* падает
    с MessageFailure. Само перенаправление важнее уведомления, поэтому
    ошибку просто игнорируем.
    """
    try:
        level_func(request, text)
    except MessageFailure:
        pass


class RoleAccessMiddleware:
    """Жёсткое разграничение кабинетов преподавателя, студента и модератора."""

    # Префиксы URL, защищённые по ролям
    TEACHER_PREFIX = '/teacher/'
    STUDENT_PREFIX = '/students/'
    MODERATOR_PREFIX = '/moderator/'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path

        is_teacher_area = path.startswith(self.TEACHER_PREFIX)
        is_student_area = path.startswith(self.STUDENT_PREFIX)
        is_moderator_area = path.startswith(self.MODERATOR_PREFIX)

        if not (is_teacher_area or is_student_area or is_moderator_area):
            return self.get_response(request)

        # Неавторизованных — на страницу входа
        if not request.user.is_authenticated:
            return redirect('users:login')

        user = request.user

        # Кабинет модератора: только is_moderator или суперпользователь
        if is_moderator_area and not (user.is_moderator or user.is_superuser):
            _safe_message(request, messages.error, 'У вас нет доступа к панели модератора.')
            return redirect('users:dashboard')

        # Модератор активен в своей панели — обновляем онлайн-статус
        # тех. поддержки (его видят преподаватели в чате поддержки)
        if is_moderator_area and (user.is_moderator or user.is_superuser):
            try:
                from chats.models import SupportSettings
                SupportSettings.mark_moderator_seen()
            except Exception:
                pass  # приложение чатов может быть не смигрировано

        # Кабинет преподавателя: только преподаватели
        if is_teacher_area and not user.is_teacher:
            _safe_message(request, messages.error, 'Доступ к кабинету преподавателя есть только у преподавателей.')
            return redirect('students:dashboard')

        # Кабинет студента: преподавателям здесь делать нечего
        if is_student_area and user.is_teacher:
            _safe_message(request, messages.info, 'Вы преподаватель — ваш кабинет находится здесь.')
            return redirect('teachers:dashboard')

        return self.get_response(request)
