"""
Слой логики ручной проверки. Подключается к submit-флоу студента
(students.views.exercise_submit / speaking_submit / test_submit) и к карточке
курса (students.views.course_learn) минимальными вызовами.

Принцип: приложение private_courses НЕ дублирует данные teachers/students,
а лишь добавляет «ворота» проверки. Блок засчитывается (ItemProgress.mark_completed)
только после того, как преподаватель нажал «Зачтено».

ВАЖНО (изменено):
- Упражнение типа «speaking» (произношение) ВСЕГДА уходит на ручную проверку,
  независимо от типа курса и галочки преподавателя.
- Для остальных заданий ручная проверка применяется только в приватных курсах
  и только если преподаватель включил флаг requires_review.
"""
from django.utils import timezone

from .models import ItemReviewSetting, ReviewSubmission


def set_review_required(module_item, required, instructions=''):
    """Включить/выключить ручную проверку для элемента модуля."""
    setting, _ = ItemReviewSetting.objects.get_or_create(module_item=module_item)
    setting.requires_review = bool(required)
    if instructions:
        setting.instructions = instructions
    setting.save()
    return setting


def get_review_required(module_item):
    """Текущее значение флага ручной проверки (для формы редактирования)."""
    if module_item is None:
        return False
    setting = getattr(module_item, 'review_setting', None)
    return bool(setting and setting.requires_review)


def _is_speaking_item(module_item):
    """True, если элемент — упражнение на произношение (speaking)."""
    if module_item is None or module_item.item_type != 'exercise':
        return False
    exercise = getattr(module_item, 'exercise', None)
    return bool(exercise and exercise.exercise_type == 'speaking')


def requires_manual_review(module_item):
    """
    True, если для элемента нужна ручная проверка преподавателем.

    - speaking (произношение) -> ВСЕГДА True (в любом курсе);
    - иначе -> только в приватном курсе И при включённом флаге проверки.
    """
    if module_item is None:
        return False

    if _is_speaking_item(module_item):
        return True

    course = module_item.module.course
    if course.visibility != 'private':
        return False

    setting = getattr(module_item, 'review_setting', None)
    return bool(setting and setting.requires_review)


def latest_submission(enrollment, module_item):
    return (
        ReviewSubmission.objects
        .filter(enrollment=enrollment, module_item=module_item)
        .order_by('-submitted_at')
        .first()
    )


def can_submit(enrollment, module_item):
    """
    Может ли студент отправить (или переотправить) решение на проверку.
    - нет отправок -> можно
    - последняя на проверке -> нельзя (ждём преподавателя)
    - последняя зачтена -> нельзя (уже пройдено)
    - последняя не зачтена -> можно только если преподаватель выдал попытку
    """
    last = latest_submission(enrollment, module_item)
    if last is None:
        return True
    if last.is_pending or last.is_approved:
        return False
    return last.retry_allowed


def submit_for_review(enrollment, module_item, student, auto_score=0,
                      exercise_attempt=None, test_attempt=None,
                      student_answers=None):
    """
    Создаёт отправку со статусом «на проверке» и помечает прогресс как начатый,
    НО НЕ завершённый. Возвращает (submission, created).
    Если отправка уже на проверке/зачтена — возвращает текущую без дублей.

    student_answers — необязательный «сырой» ответ студента (dict/list),
    чтобы преподаватель видел, что именно прислал студент, даже если
    упражнение не хранит ответы по отдельным элементам.
    """
    last = latest_submission(enrollment, module_item)
    if last is not None and (last.is_pending or last.is_approved):
        return last, False

    submission = ReviewSubmission.objects.create(
        enrollment=enrollment,
        module_item=module_item,
        student=student,
        auto_score=_clamp_percent(auto_score),
        exercise_attempt=exercise_attempt,
        test_attempt=test_attempt,
        student_answers=student_answers or {},
        status=ReviewSubmission.STATUS_PENDING,
    )

    _ensure_progress_started(enrollment, module_item)
    return submission, True


def _ensure_progress_started(enrollment, module_item):
    from students.models import ItemProgress
    progress, _ = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=module_item,
    )
    if progress.started_at is None:
        progress.started_at = timezone.now()
        progress.save(update_fields=['started_at'])
    return progress


def approve(submission, teacher, score=None, comment=''):
    """Зачесть решение. Здесь и только здесь блок становится завершённым."""
    final_score = submission.auto_score if score is None else _clamp_percent(score)

    submission.status = ReviewSubmission.STATUS_APPROVED
    submission.final_score = final_score
    submission.teacher_comment = comment
    submission.reviewed_by = teacher
    submission.reviewed_at = timezone.now()
    submission.retry_allowed = False
    submission.save()

    from students.models import ItemProgress
    progress, _ = ItemProgress.objects.get_or_create(
        enrollment=submission.enrollment,
        module_item=submission.module_item,
    )
    progress.mark_completed(score=final_score)

    _notify(
        submission.student,
        title="Задание зачтено",
        message=f"Преподаватель зачёл задание «{submission.module_item.title}» ({final_score}%).",
        notification_type='success',
        course=submission.course,
    )
    return submission


def reject(submission, teacher, comment=''):
    """Не зачесть решение. Блок остаётся незачтённым."""
    submission.status = ReviewSubmission.STATUS_REJECTED
    submission.teacher_comment = comment
    submission.reviewed_by = teacher
    submission.reviewed_at = timezone.now()
    submission.retry_allowed = False
    submission.save()

    _notify(
        submission.student,
        title="Задание не зачтено",
        message=f"Преподаватель не зачёл задание «{submission.module_item.title}». {comment}".strip(),
        notification_type='reminder',
        course=submission.course,
    )
    return submission


def save_without_decision(submission, teacher, comment='', score=None):
    """Сохранить без решения — сохранить комментарий/оценку, НЕ меняя статус."""
    if comment:
        submission.teacher_comment = comment
    if score is not None:
        submission.final_score = _clamp_percent(score)
    submission.reviewed_by = teacher
    submission.save()
    return submission


def grant_attempt(submission, teacher, comment=''):
    """Выдать попытку — разрешить студенту переотправить решение."""
    submission.status = ReviewSubmission.STATUS_REJECTED
    submission.retry_allowed = True
    if comment:
        submission.teacher_comment = comment
    submission.reviewed_by = teacher
    submission.reviewed_at = timezone.now()
    submission.save()

    _notify(
        submission.student,
        title="Выдана новая попытка",
        message=f"Преподаватель открыл повторную попытку для задания «{submission.module_item.title}».",
        notification_type='info',
        course=submission.course,
    )
    return submission


def get_item_status(enrollment, module_item):
    """Возвращает строковый статус проверки для отрисовки в course_learn."""
    if not requires_manual_review(module_item):
        return None
    last = latest_submission(enrollment, module_item)
    return last.status if last else None


def build_review_status_map(enrollment):
    """
    {module_item_id: {'status': 'pending'|'approved'|'rejected',
                      'can_open': bool}} для всех элементов курса,
    где применяется ручная проверка и есть хотя бы одна отправка.

    can_open == True значит, что студенту разрешено (пере)открыть задание
    (нет отправок ИЛИ выдана повторная попытка). На pending/approved —
    задание заблокировано от повторного решения.
    """
    result = {}
    submissions = (
        ReviewSubmission.objects
        .filter(enrollment=enrollment)
        .select_related('module_item', 'module_item__module',
                        'module_item__module__course', 'module_item__exercise')
        .order_by('module_item_id', '-submitted_at')
    )
    seen = set()
    for sub in submissions:
        if sub.module_item_id in seen:
            continue
        seen.add(sub.module_item_id)
        if not requires_manual_review(sub.module_item):
            continue
        if sub.is_pending or sub.is_approved:
            can_open = False
        else:
            can_open = sub.retry_allowed
        result[sub.module_item_id] = {
            'status': sub.status,
            'can_open': can_open,
        }
    return result


def _clamp_percent(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, value))


def _notify(user, title, message, notification_type='info', course=None):
    """Уведомление студенту через существующую модель students.Notification."""
    try:
        from students.models import Notification
        link = ''
        if course is not None:
            link = f"/students/courses/{course.pk}/learn/"
        Notification.objects.create(
            user=user,
            title=title,
            message=message,
            notification_type=notification_type,
            link=link,
        )
    except Exception:
        pass