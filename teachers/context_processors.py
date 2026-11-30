"""Контекст-процессор для сайдбара преподавателя.

Отдаёт во ВСЕ шаблоны переменные, которые читает sidebar_teacher.html:
    teacher_courses_count
    teacher_students_count
    pending_reviews_count
    unread_notifications_count

Для не-преподавателей возвращает нули — не мешает студентам/админам.
"""
from students.models import CourseEnrollment, Notification


def teacher_sidebar_data(request):
    empty = {
        'teacher_courses_count': 0,
        'teacher_students_count': 0,
        'pending_reviews_count': 0,
        'unread_notifications_count': 0,
    }

    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return empty
    if not (getattr(user, 'is_teacher', False) or user.is_superuser):
        return empty

    # Локальные импорты — чтобы не поймать циклический импорт на старте Django
    from teachers.models import Course
    try:
        from private_courses.models import ReviewSubmission
    except Exception:
        ReviewSubmission = None

    teacher_courses_count = Course.objects.filter(teacher=user).count()

    # Уникальные студенты на всех курсах преподавателя — один SQL-запрос
    teacher_students_count = (
        CourseEnrollment.objects
        .filter(course__teacher=user)
        .values('student_id')
        .distinct()
        .count()
    )

    pending_reviews_count = 0
    if ReviewSubmission is not None:
        pending_reviews_count = (
            ReviewSubmission.objects
            .filter(
                module_item__module__course__teacher=user,
                status=ReviewSubmission.STATUS_PENDING,
            )
            .count()
        )

    unread_notifications_count = Notification.objects.filter(
        user=user, is_read=False
    ).count()

    return {
        'teacher_courses_count': teacher_courses_count,
        'teacher_students_count': teacher_students_count,
        'pending_reviews_count': pending_reviews_count,
        'unread_notifications_count': unread_notifications_count,
    }