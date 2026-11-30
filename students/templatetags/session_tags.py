"""Template-тег шкалы прогресса активной сессии (занятия).

Подключается в базовом шаблоне студента (sidebar_student.html), поэтому
шкала автоматически видна на ЛЮБОЙ странице шага — упражнение, тест,
видео, материал — без правки каждого шаблона отдельно.
"""

from django import template

register = template.Library()


@register.inclusion_tag('includes/session_progress_bar.html', takes_context=True)
def session_progress_bar(context):
    """Рендерит шкалу прогресса, если у студента есть активная сессия."""
    request = context.get('request')
    empty = {'sp_session': None}

    if request is None or not request.user.is_authenticated:
        return empty

    session_id = request.session.get('active_lesson_session')
    if not session_id:
        return empty

    # Ленивая загрузка, чтобы не тянуть модели при каждом рендере без сессии
    from teachers.models import LessonSession
    from students.models import CourseEnrollment
    from students.views_sessions import get_session_progress

    try:
        session = LessonSession.objects.select_related('module__course').get(pk=session_id)
    except LessonSession.DoesNotExist:
        return empty

    enrollment = CourseEnrollment.objects.filter(
        student=request.user, course=session.module.course
    ).first()
    if enrollment is None:
        return empty

    done, total = get_session_progress(enrollment, session)
    if total == 0:
        return empty

    percent = round(done / total * 100)

    return {
        'sp_session': session,
        'sp_done': done,
        'sp_total': total,
        'sp_percent': percent,
        'sp_course_pk': session.module.course.pk,
    }
