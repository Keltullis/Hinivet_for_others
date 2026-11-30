"""
Сервис истории версий: снимки и откат для курсов, модулей, уроков, упражнений и тестов.

Использование:
    from teachers.services import versioning
    versioning.create_snapshot(lesson, request.user, comment="Изменён контент")
    versioning.restore_version(version, request.user)

ВАЖНО (сохранение прогресса студентов):
    ItemProgress ссылается на ModuleItem с on_delete=CASCADE. Поэтому при
    откате структура модулей восстанавливается «НА МЕСТЕ» — существующие
    ModuleItem обновляются, а не удаляются и пересоздаются. Удаляются только
    те элементы, которых нет в снимке; создаются только действительно новые.
    Так прогресс студентов по сохранившимся элементам не теряется.
"""

from django.db import transaction

from ..models import (
    ContentVersion, Course, Module, ModuleItem,
    Lesson, Exercise, ExerciseItem, Test, TestQuestion, TestAnswer,
)


# ---------------------------------------------------------------------------
# Построение снимков
# ---------------------------------------------------------------------------

def _snapshot_lesson(lesson):
    return {
        'title': lesson.title,
        'content': lesson.content,
        'summary': lesson.summary,
        'is_published': lesson.is_published,
        'pdf_file': lesson.pdf_file.name if lesson.pdf_file else None,
        'presentation_file': lesson.presentation_file.name if lesson.presentation_file else None,
        'document_file': lesson.document_file.name if lesson.document_file else None,
        'featured_image': lesson.featured_image.name if lesson.featured_image else None,
    }


def _snapshot_exercise(exercise):
    return {
        'title': exercise.title,
        'exercise_type': exercise.exercise_type,
        'description': exercise.description,
        'config': exercise.get_config(),
        'time_limit': exercise.time_limit,
        'points': exercise.points,
        'items': [
            {
                'question': i.question,
                'answer': i.answer,
                'options': i.options,
                'hint': i.hint,
                'explanation': i.explanation,
                'audio_file': i.audio_file.name if i.audio_file else None,
                'image': i.image.name if i.image else None,
                'order': i.order,
            }
            for i in exercise.items.all().order_by('order')
        ],
    }


def _snapshot_test(test):
    return {
        'title': test.title,
        'description': test.description,
        'time_limit': test.time_limit,
        'passing_score': test.passing_score,
        'shuffle_questions': test.shuffle_questions,
        'show_correct_answers': test.show_correct_answers,
        'max_attempts': test.max_attempts,
        'questions': [
            {
                'question_type': q.question_type,
                'question_text': q.question_text,
                'image': q.image.name if q.image else None,
                'points': q.points,
                'order': q.order,
                'config': q.config,
                'answers': [
                    {
                        'answer_text': a.answer_text,
                        'is_correct': a.is_correct,
                        'order': a.order,
                    }
                    for a in q.answers.all().order_by('order')
                ],
            }
            for q in test.questions.all().order_by('order')
        ],
    }


def _snapshot_item(i):
    return {
        # id сохраняем для точного сопоставления при откате (см. _restore_module_items)
        'id': i.id,
        'item_type': i.item_type,
        'title': i.title,
        'order': i.order,
        'lesson_id': i.lesson_id,
        'exercise_id': i.exercise_id,
        'test_id': i.test_id,
        'video_id': i.video_id,
        'material_id': i.material_id,
        'teacher_material_id': i.teacher_material_id,
    }


def _snapshot_module(module):
    return {
        'title': module.title,
        'description': module.description,
        'order': module.order,
        'items': [_snapshot_item(i) for i in module.items.all().order_by('order')],
    }


def _snapshot_course(course):
    return {
        'title': course.title,
        'description': course.description,
        'visibility': course.visibility,
        'is_published': course.is_published,
        'modules': [
            {
                'id': m.id,
                'title': m.title,
                'description': m.description,
                'order': m.order,
                'items': _snapshot_module(m)['items'],
            }
            for m in course.modules.all().order_by('order')
        ],
    }


_SNAPSHOT_BUILDERS = {
    'lesson': _snapshot_lesson,
    'exercise': _snapshot_exercise,
    'test': _snapshot_test,
    'module': _snapshot_module,
    'course': _snapshot_course,
}

_MODEL_BY_TYPE = {
    'lesson': Lesson,
    'exercise': Exercise,
    'test': Test,
    'module': Module,
    'course': Course,
}


def content_type_of(obj):
    for ctype, model in _MODEL_BY_TYPE.items():
        if isinstance(obj, model):
            return ctype
    raise ValueError(f"Версионирование не поддерживается для {type(obj).__name__}")


def create_snapshot(obj, user, comment=''):
    """Создать снимок объекта. Пропускает создание, если данные не изменились с последней версии."""
    ctype = content_type_of(obj)
    snapshot = _SNAPSHOT_BUILDERS[ctype](obj)

    last = ContentVersion.objects.filter(content_type=ctype, object_id=obj.pk).first()
    if last and last.snapshot == snapshot:
        return None  # ничего не изменилось — не плодим версии

    version = ContentVersion.objects.create(
        content_type=ctype,
        object_id=obj.pk,
        snapshot=snapshot,
        comment=comment[:255],
        created_by=user,
    )
    _prune_old_versions(ctype, obj.pk)
    return version


def _prune_old_versions(ctype, object_id):
    ids_to_keep = list(
        ContentVersion.objects
        .filter(content_type=ctype, object_id=object_id)
        .order_by('-created_at')
        .values_list('id', flat=True)[:ContentVersion.MAX_VERSIONS_PER_OBJECT]
    )
    ContentVersion.objects.filter(
        content_type=ctype, object_id=object_id
    ).exclude(id__in=ids_to_keep).delete()


# ---------------------------------------------------------------------------
# Откат к версии
# ---------------------------------------------------------------------------

def _restore_lesson(lesson, data):
    lesson.title = data.get('title', lesson.title)
    lesson.content = data.get('content', '')
    lesson.summary = data.get('summary', '')
    lesson.is_published = data.get('is_published', lesson.is_published)
    # Файлы восстанавливаем ссылкой на имя (файлы физически не удаляются при правках)
    lesson.pdf_file.name = data.get('pdf_file') or ''
    lesson.presentation_file.name = data.get('presentation_file') or ''
    lesson.document_file.name = data.get('document_file') or ''
    lesson.featured_image.name = data.get('featured_image') or ''
    lesson.save()


def _restore_exercise(exercise, data):
    exercise.title = data.get('title', exercise.title)
    exercise.description = data.get('description', '')
    exercise.config = data.get('config', {})
    exercise.time_limit = data.get('time_limit', 0)
    exercise.points = data.get('points', 10)
    exercise.save()
    # ExerciseItem не имеет FK прогресса студентов (прогресс живёт на уровне
    # ModuleItem), поэтому пересоздание здесь безопасно.
    exercise.items.all().delete()
    for item in data.get('items', []):
        obj = ExerciseItem(
            exercise=exercise,
            question=item.get('question', ''),
            answer=item.get('answer', ''),
            options=item.get('options', []),
            hint=item.get('hint', ''),
            explanation=item.get('explanation', ''),
            order=item.get('order', 0),
        )
        if item.get('audio_file'):
            obj.audio_file.name = item['audio_file']
        if item.get('image'):
            obj.image.name = item['image']
        obj.save()


def _restore_test(test, data):
    test.title = data.get('title', test.title)
    test.description = data.get('description', '')
    test.time_limit = data.get('time_limit', 0)
    test.passing_score = data.get('passing_score', 60)
    test.shuffle_questions = data.get('shuffle_questions', False)
    test.show_correct_answers = data.get('show_correct_answers', True)
    test.max_attempts = data.get('max_attempts', 0)
    test.save()
    # Аналогично: попытки тестов (TestAttempt) ссылаются на Test, а не на
    # TestQuestion, поэтому пересоздание вопросов не трогает результаты.
    test.questions.all().delete()
    for q in data.get('questions', []):
        question = TestQuestion(
            test=test,
            question_type=q.get('question_type', 'single'),
            question_text=q.get('question_text', ''),
            points=q.get('points', 1),
            order=q.get('order', 0),
            config=q.get('config', {}),
        )
        if q.get('image'):
            question.image.name = q['image']
        question.save()
        for a in q.get('answers', []):
            TestAnswer.objects.create(
                question=question,
                answer_text=a.get('answer_text', ''),
                is_correct=a.get('is_correct', False),
                order=a.get('order', 0),
            )


_ITEM_CONTENT_FKS = (
    'lesson_id', 'exercise_id', 'test_id',
    'video_id', 'material_id', 'teacher_material_id',
)


def _item_content_key(item_type, data_or_obj):
    """Стабильный ключ элемента: тип + ссылка на контент.

    Работает и со словарём снимка, и с объектом ModuleItem, поэтому один
    и тот же элемент курса опознаётся до и после правок структуры.
    """
    if isinstance(data_or_obj, dict):
        values = tuple(data_or_obj.get(fk) for fk in _ITEM_CONTENT_FKS)
    else:
        values = tuple(getattr(data_or_obj, fk) for fk in _ITEM_CONTENT_FKS)
    return (item_type,) + values


def _restore_module_items(module, items_data):
    """Восстановить состав модуля БЕЗ потери прогресса студентов.

    Вместо `items.all().delete()` + пересоздание (что каскадно уничтожало
    ItemProgress) выполняем сверку:
      1) сопоставляем элементы снимка с существующими — сначала по id
         (новые снимки его содержат), затем по контентному ключу
         (тип + lesson_id/test_id/... — для старых снимков без id);
      2) совпавшие элементы обновляем на месте (id сохраняется — прогресс жив);
      3) элементы, которых нет в снимке, удаляем;
      4) элементы, появившиеся только в снимке, создаём заново.
    """
    existing = list(module.items.all())
    by_id = {obj.id: obj for obj in existing}
    by_key = {}
    for obj in existing:
        # setdefault: при дублях контента сопоставляем первый свободный
        by_key.setdefault(_item_content_key(obj.item_type, obj), []).append(obj)

    matched_ids = set()

    for i in items_data:
        obj = None

        # 1. Точное совпадение по id из снимка
        snap_id = i.get('id')
        if snap_id and snap_id in by_id and snap_id not in matched_ids:
            obj = by_id[snap_id]

        # 2. Совпадение по контентному ключу (старые снимки без id)
        if obj is None:
            candidates = by_key.get(_item_content_key(i.get('item_type'), i), [])
            for cand in candidates:
                if cand.id not in matched_ids:
                    obj = cand
                    break

        if obj is not None:
            # Обновляем на месте — первичный ключ (и прогресс студентов) сохраняются
            matched_ids.add(obj.id)
            obj.item_type = i.get('item_type')
            obj.title = i.get('title', '')
            obj.order = i.get('order', 0)
            obj.lesson_id = i.get('lesson_id')
            obj.exercise_id = i.get('exercise_id')
            obj.test_id = i.get('test_id')
            obj.video_id = i.get('video_id')
            obj.material_id = i.get('material_id')
            obj.teacher_material_id = i.get('teacher_material_id')
            obj.save()
        else:
            # Элемент есть в снимке, но отсутствует сейчас — создаём
            ModuleItem.objects.create(
                module=module,
                item_type=i.get('item_type'),
                title=i.get('title', ''),
                order=i.get('order', 0),
                lesson_id=i.get('lesson_id'),
                exercise_id=i.get('exercise_id'),
                test_id=i.get('test_id'),
                video_id=i.get('video_id'),
                material_id=i.get('material_id'),
                teacher_material_id=i.get('teacher_material_id'),
            )

    # Элементы, добавленные после снимка, — удаляем (их в версии не было).
    # Прогресс по ним тоже удалится, но это корректно: элемент исчезает из курса.
    stale_ids = [obj.id for obj in existing if obj.id not in matched_ids]
    if stale_ids:
        ModuleItem.objects.filter(id__in=stale_ids, module=module).delete()


def _restore_module(module, data):
    module.title = data.get('title', module.title)
    module.description = data.get('description', '')
    module.save()
    _restore_module_items(module, data.get('items', []))


def _restore_course(course, data):
    course.title = data.get('title', course.title)
    course.description = data.get('description', '')
    course.visibility = data.get('visibility', course.visibility)
    course.save()
    # Восстанавливаем структуру существующих модулей; модули, созданные после снимка, не трогаем
    for m_data in data.get('modules', []):
        module = course.modules.filter(pk=m_data.get('id')).first()
        if module:
            module.title = m_data.get('title', module.title)
            module.description = m_data.get('description', '')
            module.order = m_data.get('order', module.order)
            module.save()
            _restore_module_items(module, m_data.get('items', []))


_RESTORERS = {
    'lesson': _restore_lesson,
    'exercise': _restore_exercise,
    'test': _restore_test,
    'module': _restore_module,
    'course': _restore_course,
}


@transaction.atomic
def restore_version(version, user):
    """Откатить объект к версии. Перед откатом сохраняет текущее состояние как новую версию."""
    model = _MODEL_BY_TYPE[version.content_type]
    obj = model.objects.get(pk=version.object_id)

    # Снимок текущего состояния — откат обратим
    create_snapshot(
        obj, user,
        comment=f"Автосохранение перед откатом к версии от {version.created_at:%d.%m.%Y %H:%M}",
    )

    _RESTORERS[version.content_type](obj, version.snapshot)

    create_snapshot(
        obj, user,
        comment=f"Откат к версии от {version.created_at:%d.%m.%Y %H:%M}",
    )
    return obj


def get_owner(version):
    """Владелец объекта версии (для проверки прав)."""
    model = _MODEL_BY_TYPE[version.content_type]
    obj = model.objects.filter(pk=version.object_id).first()
    if obj is None:
        return None
    if version.content_type == 'module':
        return obj.course.teacher
    return obj.teacher
