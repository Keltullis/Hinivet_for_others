"""
Сервис дублирования контента: уроки, упражнения, тесты, модули, курсы.

Файлы (FileField/ImageField) копируются ссылкой на тот же файл в storage —
физического дублирования не происходит, что экономит место.
"""

import logging

from django.db import transaction

from ..models import (
    Course, Module, ModuleItem,
    Lesson, Exercise, Test,
)

logger = logging.getLogger(__name__)


def _copy_title(title, suffix=" (копия)", max_length=200):
    new_title = f"{title}{suffix}"
    if len(new_title) > max_length:
        new_title = title[: max_length - len(suffix)] + suffix
    return new_title


@transaction.atomic
def duplicate_lesson(lesson, user):
    items = None  # уроки не имеют дочерних элементов
    new_lesson = Lesson.objects.create(
        teacher=user,
        title=_copy_title(lesson.title),
        content=lesson.content,
        summary=lesson.summary,
        pdf_file=lesson.pdf_file.name if lesson.pdf_file else None,
        presentation_file=lesson.presentation_file.name if lesson.presentation_file else None,
        document_file=lesson.document_file.name if lesson.document_file else None,
        featured_image=lesson.featured_image.name if lesson.featured_image else None,
        is_published=False,  # копия всегда черновик
        order=lesson.order,
    )
    return new_lesson


@transaction.atomic
def duplicate_exercise(exercise, user):
    new_exercise = Exercise.objects.create(
        teacher=user,
        title=_copy_title(exercise.title),
        exercise_type=exercise.exercise_type,
        description=exercise.description,
        config=exercise.get_config(),
        time_limit=exercise.time_limit,
        points=exercise.points,
        lesson=exercise.lesson,
    )
    new_exercise.words.set(exercise.words.all())
    for item in exercise.items.all().order_by('order'):
        item.pk = None
        item.exercise = new_exercise
        item.save()
    return new_exercise


@transaction.atomic
def duplicate_test(test, user):
    new_test = Test.objects.create(
        teacher=user,
        title=_copy_title(test.title),
        description=test.description,
        time_limit=test.time_limit,
        passing_score=test.passing_score,
        shuffle_questions=test.shuffle_questions,
        show_correct_answers=test.show_correct_answers,
        max_attempts=test.max_attempts,
    )
    for question in test.questions.all().order_by('order'):
        answers = list(question.answers.all().order_by('order'))
        question.pk = None
        question.test = new_test
        question.save()
        for answer in answers:
            answer.pk = None
            answer.question = question
            answer.save()
    return new_test


def _copy_module_items(source_module, target_module):
    # bulk_create: один INSERT вместо N — важно для больших модулей.
    # Используем *_id, чтобы не тянуть связанные объекты из БД.
    ModuleItem.objects.bulk_create([
        ModuleItem(
            module=target_module,
            item_type=item.item_type,
            title=item.title,
            order=item.order,
            lesson_id=item.lesson_id,
            exercise_id=item.exercise_id,
            test_id=item.test_id,
            video_id=item.video_id,
            material_id=item.material_id,
            teacher_material_id=item.teacher_material_id,
        )
        for item in source_module.items.all().order_by('order')
    ])


@transaction.atomic
def duplicate_module(module, target_course=None, add_copy_suffix=True):
    """
    Дублировать модуль. Если target_course указан — копия создаётся в нём
    (переиспользование модуля в другом курсе), иначе — в том же курсе.
    Сами уроки/тесты/упражнения не дублируются — копируется только состав.
    """
    course = target_course or module.course
    max_order = course.modules.count()
    new_module = Module.objects.create(
        course=course,
        title=_copy_title(module.title) if add_copy_suffix and course == module.course else module.title,
        description=module.description,
        order=max_order,
    )
    _copy_module_items(module, new_module)
    return new_module


@transaction.atomic
def duplicate_course(course, user):
    """Дублировать курс целиком: все модули и их состав. Копия создаётся черновиком."""
    new_course = Course.objects.create(
        teacher=user,
        title=_copy_title(course.title),
        description=course.description,
        image=course.image.name if course.image else None,
        visibility='draft',
        is_published=False,
        order=course.order,
    )
    for module in course.modules.all().order_by('order'):
        new_module = Module.objects.create(
            course=new_course,
            title=module.title,
            description=module.description,
            order=module.order,
        )
        _copy_module_items(module, new_module)
    return new_course
