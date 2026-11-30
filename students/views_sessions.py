"""students/views_sessions.py — прохождение сессий (занятий в стиле Duolingo).

Механика:
- Студент нажимает на сессию на дорожке курса -> session_start запоминает
  активную сессию в request.session и отправляет на первый незавершённый шаг.
- Каждый элемент по завершении возвращает студента в course_learn, а тот
  (через get_active_session_redirect) автоматически перебрасывает на
  следующий шаг сессии — получается бесшовный поток «шаг за шагом».
- Когда все шаги завершены — экран «Поздравляем!» со статистикой.
- Если студент вышел из шага, не завершив его, авторедирект не зацикливает:
  повторный переход на тот же шаг не выполняется, вместо этого course_learn
  показывает баннер «Продолжить сессию».

Безопасность: только записанный на курс студент (enrollment обязателен),
доступ к шагам проверяет enrollment.can_access_item (сервер, не шаблон).
"""

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from teachers.models import LessonSession

from .models import CourseEnrollment, ItemProgress

SESSION_KEY = 'active_lesson_session'
LAST_REDIRECT_KEY = 'als_last_redirect'


def _ordered_items(session):
    """Шаги сессии в порядке прохождения."""
    return list(session.items.order_by('order'))


def _next_incomplete_item(enrollment, session):
    """Первый незавершённый шаг сессии (или None, если всё пройдено)."""
    completed_ids = set(
        ItemProgress.objects.filter(
            enrollment=enrollment, is_completed=True,
            module_item__session=session,
        ).values_list('module_item_id', flat=True)
    )
    for item in _ordered_items(session):
        if item.pk not in completed_ids:
            return item
    return None


def get_session_progress(enrollment, session):
    """(завершено, всего) по шагам сессии."""
    items = _ordered_items(session)
    if not items:
        return 0, 0
    completed = ItemProgress.objects.filter(
        enrollment=enrollment, is_completed=True,
        module_item__session=session,
    ).count()
    return completed, len(items)


def get_next_item_after(request, enrollment, item):
    """Сессионно-осведомлённая замена enrollment.get_next_item().

    Вызывается из view завершения элемента (урок, видео и т.д.).
    Если завершённый элемент — шаг АКТИВНОЙ сессии, возвращает следующий
    незавершённый шаг ЭТОЙ сессии (или None, если сессия пройдена —
    course_learn сам отправит на поздравление). Шаги сессии могут идти
    в модуле не подряд, поэтому обычный get_next_item здесь ошибается.

    Иначе — обычное поведение get_next_item (следующий по порядку модуля).
    """
    active_id = request.session.get(SESSION_KEY)
    item_session_id = getattr(item, 'session_id', None)

    if active_id and item_session_id and active_id == item_session_id:
        try:
            session = LessonSession.objects.get(pk=active_id)
        except LessonSession.DoesNotExist:
            request.session.pop(SESSION_KEY, None)
            request.session.pop(LAST_REDIRECT_KEY, None)
            return enrollment.get_next_item()

        next_item = _next_incomplete_item(enrollment, session)
        if next_item is not None and next_item.pk not in enrollment.get_locked_item_ids():
            # Обновляем метку, чтобы авторедирект course_learn не считал
            # переход «повторным» и не оборвал поток
            request.session[LAST_REDIRECT_KEY] = next_item.pk
            return next_item
        # Сессия завершена (или следующий шаг заблокирован) — None:
        # вызывающий код отправит на course_learn, а тот покажет поздравление
        return None

    return enrollment.get_next_item()


def get_active_session_redirect(request, course, enrollment):
    """Вызывается из course_learn. Возвращает redirect на следующий шаг
    активной сессии, redirect на поздравление — или None (обычный рендер).

    Защита от зацикливания: на один и тот же шаг автоматически не
    перенаправляем дважды подряд — если студент вернулся, не завершив шаг,
    он остаётся на странице курса (там будет баннер «Продолжить»).
    """
    session_id = request.session.get(SESSION_KEY)
    if not session_id:
        return None

    try:
        session = LessonSession.objects.get(pk=session_id, module__course=course)
    except LessonSession.DoesNotExist:
        request.session.pop(SESSION_KEY, None)
        request.session.pop(LAST_REDIRECT_KEY, None)
        return None

    next_item = _next_incomplete_item(enrollment, session)

    if next_item is None:
        # Все шаги пройдены — поздравление (ключ чистит session_congrats)
        return redirect('students:session_congrats', pk=session.pk)

    if next_item.pk in enrollment.get_locked_item_ids():
        # Шаг заблокирован (например, требует проверки преподавателя)
        request.session.pop(SESSION_KEY, None)
        request.session.pop(LAST_REDIRECT_KEY, None)
        return None

    if request.session.get(LAST_REDIRECT_KEY) == next_item.pk:
        # Уже отправляли на этот шаг — студент вышел, не завершив.
        # Не зацикливаем, показываем страницу курса с баннером.
        return None

    request.session[LAST_REDIRECT_KEY] = next_item.pk
    return redirect('students:item_start', pk=next_item.pk)


def get_active_session_banner(request, course, enrollment):
    """Данные для баннера «Продолжить сессию» в course_learn (или None)."""
    session_id = request.session.get(SESSION_KEY)
    if not session_id:
        return None
    try:
        session = LessonSession.objects.get(pk=session_id, module__course=course)
    except LessonSession.DoesNotExist:
        return None
    completed, total = get_session_progress(enrollment, session)
    return {
        'id': session.pk,
        'title': session.title,
        'icon': session.icon,
        'completed': completed,
        'total': total,
        'step': min(completed + 1, total),
    }


@login_required
def session_start(request, pk):
    """Начать (или продолжить) сессию: запомнить её и перейти к шагу."""
    session = get_object_or_404(
        LessonSession, pk=pk,
        module__course__is_published=True,
    )
    course = session.module.course
    enrollment = get_object_or_404(CourseEnrollment, student=request.user, course=course)

    next_item = _next_incomplete_item(enrollment, session)

    if next_item is None:
        # Сессия уже полностью пройдена — сразу поздравление (повторный просмотр)
        request.session.pop(SESSION_KEY, None)
        request.session.pop(LAST_REDIRECT_KEY, None)
        return redirect('students:session_congrats', pk=session.pk)

    if next_item.pk in enrollment.get_locked_item_ids():
        return redirect('students:course_learn', pk=course.pk)

    request.session[SESSION_KEY] = session.pk
    request.session[LAST_REDIRECT_KEY] = next_item.pk
    return redirect('students:item_start', pk=next_item.pk)


@login_required
def session_leave(request, pk):
    """Выйти из сессии (прогресс шагов сохраняется)."""
    request.session.pop(SESSION_KEY, None)
    request.session.pop(LAST_REDIRECT_KEY, None)
    session = get_object_or_404(LessonSession, pk=pk)
    return redirect('students:course_learn', pk=session.module.course_id)


@login_required
def session_congrats(request, pk):
    """Экран «Поздравляем!» после завершения всех шагов сессии."""
    session = get_object_or_404(
        LessonSession, pk=pk,
        module__course__is_published=True,
    )
    course = session.module.course
    enrollment = get_object_or_404(CourseEnrollment, student=request.user, course=course)

    # Сессия больше не активна
    request.session.pop(SESSION_KEY, None)
    request.session.pop(LAST_REDIRECT_KEY, None)

    items = _ordered_items(session)
    progress_qs = ItemProgress.objects.filter(
        enrollment=enrollment, is_completed=True, module_item__session=session,
    ).select_related('module_item')
    progress_by_item = {p.module_item_id: p for p in progress_qs}

    completed_count = len(progress_by_item)
    total_count = len(items)
    fully_completed = total_count > 0 and completed_count >= total_count

    if not fully_completed:
        # Не всё пройдено — на страницу курса, никаких фальшивых поздравлений
        return redirect('students:course_learn', pk=course.pk)

    total_xp = sum(item.get_points() for item in items)
    scores = [p.score for p in progress_by_item.values() if p.max_score]
    avg_score = int(sum(scores) / len(scores)) if scores else 100
    total_time = sum(p.time_spent for p in progress_by_item.values())

    steps = []
    for item in items:
        p = progress_by_item.get(item.pk)
        steps.append({
            'title': item.title,
            'item_type': item.item_type,
            'type_display': item.get_item_type_display(),
            'score': p.score if p else 0,
            'points': item.get_points(),
        })

    context = {
        'course': course,
        'session': session,
        'steps': steps,
        'total_xp': total_xp,
        'avg_score': avg_score,
        'total_time': total_time,
        'total_count': total_count,
    }
    return render(request, 'students/session_congrats.html', context)
