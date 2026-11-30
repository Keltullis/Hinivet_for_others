"""Глобальный поиск по всему сайту.

Ищет по: разделам платформы (навигация), курсам, материалам и ивентам.
Возвращает JSON для живого дропдауна в шапке.

Подключение: path('search/', include('sitesearch.urls')) в корневой urls.py.
INSTALLED_APPS не требуется (нет моделей и шаблонов внутри приложения).
"""

import logging

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.urls import NoReverseMatch, reverse


# ---------- Реестр разделов: (название, ключевые слова, url name, роль) ----------
# роль: 'student' | 'teacher' | 'all'
PAGES = [
    ('Главная (дашборд)', 'главная дашборд домой обзор home dashboard', 'students:dashboard', 'student'),
    ('Каталог курсов', 'каталог курсы записаться найти курс catalog courses', 'students:course_catalog', 'student'),
    ('Мои курсы', 'мои курсы обучение продолжить my courses', 'students:my_courses', 'student'),
    ('Курс по коду', 'код доступа приватный курс присоединиться join code', 'students:course_join_by_code', 'student'),
    ('Мой профиль', 'профиль настройки аккаунт аватар имя оформление рамка баннер profile settings', 'students:profile', 'student'),
    ('Достижения', 'достижения награды ачивки медали achievements', 'students:achievements', 'student'),
    ('Рейтинг', 'рейтинг лидерборд топ таблица лидеров leaderboard', 'students:leaderboard', 'student'),
    ('Уведомления', 'уведомления оповещения notifications', 'students:notifications', 'student'),
    ('Материалы', 'материалы файлы документы скачать materials', 'students:materials', 'student'),
    ('Мой словарь', 'словарь слова лексика vocabulary words', 'vocabulary:my_words', 'student'),
    ('Повторение слов', 'повторение слов карточки тренировка review', 'vocabulary:review', 'student'),
    ('Роадмап и идеи', 'роадмап идеи предложения фидбек roadmap feedback', 'feedback:roadmap', 'student'),

    ('Ивенты', 'ивенты события турнир чемпионат квиз арена events', 'events:list', 'all'),
    ('Чаты', 'чат чаты сообщения переписка написать chats messages', 'chats:chat_list', 'all'),

    ('Дашборд преподавателя', 'главная дашборд обзор dashboard', 'teachers:dashboard', 'teacher'),
    ('Мои курсы (преподавание)', 'мои курсы создать курс courses', 'teachers:course_list', 'teacher'),
    ('Модули', 'модули структура modules', 'teachers:module_list', 'teacher'),
    ('Уроки', 'уроки создать урок lessons', 'teachers:lesson_list', 'teacher'),
    ('Упражнения', 'упражнения задания exercises', 'teachers:exercise_list', 'teacher'),
    ('Тесты', 'тесты вопросы tests', 'teachers:test_list', 'teacher'),
    ('Видео', 'видео ролики videos', 'teachers:video_list', 'teacher'),
    ('Материалы (преподавание)', 'материалы файлы materials', 'teachers:material_list', 'teacher'),
    ('Аналитика', 'аналитика статистика графики analytics', 'teachers:analytics', 'teacher'),
    ('Прогресс студентов', 'прогресс студенты успеваемость progress', 'teachers:course_progress_select', 'teacher'),
    ('Проверка заданий', 'проверка заданий ревью review', 'private_courses:review_dashboard', 'teacher'),
    ('Настройки преподавателя', 'настройки аккаунт профиль settings', 'teachers:settings', 'teacher'),
    ('Уведомления (преподавание)', 'уведомления notifications', 'teachers:notifications', 'teacher'),
]


logger = logging.getLogger(__name__)


def _safe_reverse(name):
    try:
        return reverse(name)
    except NoReverseMatch:
        return None


@login_required
def global_search(request):
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})

    ql = q.lower()
    is_teacher = getattr(request.user, 'is_teacher', False)
    role = 'teacher' if is_teacher else 'student'
    results = []

    # 1. Разделы платформы
    for title, keywords, url_name, page_role in PAGES:
        if page_role not in (role, 'all'):
            continue
        if ql in title.lower() or ql in keywords:
            url = _safe_reverse(url_name)
            if url:
                results.append({'type': 'page', 'title': title, 'sub': 'Раздел платформы', 'url': url})

    # 2. Курсы
    try:
        from teachers.models import Course
        courses = Course.objects.filter(
            Q(title__icontains=q) | Q(description__icontains=q),
            is_published=True,
        )[:5]
        for c in courses:
            if is_teacher:
                url = _safe_reverse('teachers:course_list') or '#'
            else:
                url = reverse('students:course_detail', args=[c.pk])
            results.append({'type': 'course', 'title': c.title, 'sub': 'Курс', 'url': url})
    except Exception as exc:  # noqa: BLE001
        logger.warning('courses search error: %r', exc)

    # 3. Ивенты
    try:
        from events.models import Event
        events = Event.objects.filter(title__icontains=q).exclude(status='draft')[:4]
        for e in events:
            results.append({
                'type': 'event', 'title': e.title,
                'sub': 'Ивент · ' + e.get_status_display(),
                'url': reverse('events:arena', args=[e.pk]),
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning('events search error: %r', exc)

    # 4. Материалы (для студентов) — ведём в раздел материалов
    if not is_teacher:
        try:
            from teachers.models import Material
            materials_url = _safe_reverse('students:materials')
            if materials_url:
                materials = Material.objects.filter(title__icontains=q)[:4]
                for m in materials:
                    results.append({
                        'type': 'material', 'title': m.title, 'sub': 'Материал',
                        'url': materials_url,
                    })
        except Exception as exc:  # noqa: BLE001
            logger.warning('materials search error: %r', exc)

    return JsonResponse({'results': results[:14]})
