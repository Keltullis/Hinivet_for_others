"""
Сервис корзины (мягкое удаление).

Принципы:
- Все операции проверяют владельца (teacher/course__teacher) — IDOR исключён.
- Мягкое удаление и снятие размещений из курсов выполняются в одной транзакции.
- Автоочистка: объекты старше TRASH_RETENTION_DAYS удаляются навсегда.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from ..models import (
    Exercise,
    Lesson,
    Module,
    ModuleItem,
    Test,
    TeacherMaterial,
    Video,
)

TRASH_RETENTION_DAYS = 30

# content_type -> (модель, имя поля владельца, имя FK в ModuleItem или None)
TRASH_REGISTRY = {
    'lesson': (Lesson, 'teacher', 'lesson'),
    'exercise': (Exercise, 'teacher', 'exercise'),
    'test': (Test, 'teacher', 'test'),
    'video': (Video, 'teacher', 'video'),
    'material': (TeacherMaterial, 'teacher', 'teacher_material'),
    'module': (Module, 'course__teacher', None),
}


class TrashError(Exception):
    """Ошибка операции с корзиной с сообщением для пользователя."""


def _get_owned(model, owner_field, user, pk, *, include_deleted=False):
    manager = model.all_objects if include_deleted else model.objects
    try:
        return manager.get(pk=pk, **{owner_field: user})
    except model.DoesNotExist:
        raise TrashError('Объект не найден или у вас нет прав на него.')


@transaction.atomic
def soft_delete(user, content_type, pk):
    """Переместить объект в корзину.

    Для элементов контента дополнительно удаляются размещения (ModuleItem)
    в курсах — иначе удалённый элемент продолжил бы отображаться студентам.
    Возвращает количество курсов, из которых элемент был убран.
    """
    if content_type not in TRASH_REGISTRY:
        raise TrashError('Неизвестный тип контента.')
    model, owner_field, item_fk = TRASH_REGISTRY[content_type]
    obj = _get_owned(model, owner_field, user, pk)

    removed_placements = 0
    if item_fk:
        placements = ModuleItem.objects.filter(**{item_fk: obj})
        removed_placements = placements.count()
        placements.delete()
    # Для модуля размещения не трогаем: его элементы остаются в БД,
    # а сам модуль скрывается из курса менеджером мягкого удаления.

    obj.soft_delete()
    return removed_placements


def restore(user, content_type, pk):
    """Восстановить объект из корзины (возвращается в библиотеку)."""
    if content_type not in TRASH_REGISTRY:
        raise TrashError('Неизвестный тип контента.')
    model, owner_field, _ = TRASH_REGISTRY[content_type]
    obj = _get_owned(model, owner_field, user, pk, include_deleted=True)
    if not obj.is_deleted:
        raise TrashError('Объект не находится в корзине.')
    obj.restore()
    return obj


def _cleanup_files(obj):
    """Физически удаляет файлы объекта из хранилища перед окончательным
    удалением записи. Ошибки хранилища не должны блокировать удаление."""
    file_fields = ('video_file', 'compressed_video', 'thumbnail', 'file', 'image', 'audio_file')
    for field in file_fields:
        f = getattr(obj, field, None)
        if f:
            try:
                f.delete(save=False)
            except Exception:
                pass  # файл мог быть удалён вручную или хранилище недоступно


def hard_delete(user, content_type, pk):
    """Удалить объект навсегда. Разрешено только для объектов в корзине."""
    if content_type not in TRASH_REGISTRY:
        raise TrashError('Неизвестный тип контента.')
    model, owner_field, _ = TRASH_REGISTRY[content_type]
    obj = _get_owned(model, owner_field, user, pk, include_deleted=True)
    if not obj.is_deleted:
        raise TrashError('Сначала переместите объект в корзину.')
    _cleanup_files(obj)
    obj.delete()  # экземплярный delete() — настоящий (мягкий только у queryset)


def list_trash(user):
    """Содержимое корзины пользователя: список словарей, новые сверху."""
    entries = []
    type_labels = {
        'lesson': 'Урок', 'exercise': 'Упражнение', 'test': 'Тест',
        'video': 'Видео', 'material': 'Материал', 'module': 'Модуль',
    }
    for ctype, (model, owner_field, _) in TRASH_REGISTRY.items():
        qs = model.all_objects.dead().filter(**{owner_field: user})
        for obj in qs.only('id', 'title', 'deleted_at')[:200]:
            expires = obj.deleted_at + timedelta(days=TRASH_RETENTION_DAYS)
            days_left = max(0, (expires - timezone.now()).days)
            entries.append({
                'type': ctype,
                'type_label': type_labels[ctype],
                'id': obj.pk,
                'title': obj.title,
                'deleted_at': obj.deleted_at,
                'days_left': days_left,
            })
    entries.sort(key=lambda e: e['deleted_at'], reverse=True)
    return entries


def purge_expired(user=None):
    """Окончательно удалить объекты, лежащие в корзине дольше срока хранения.

    Вызывается из management-команды (cron) и лениво при открытии корзины.
    Возвращает количество удалённых объектов.
    """
    cutoff = timezone.now() - timedelta(days=TRASH_RETENTION_DAYS)
    purged = 0
    for ctype, (model, owner_field, _) in TRASH_REGISTRY.items():
        qs = model.all_objects.filter(deleted_at__lt=cutoff)
        if user is not None:
            qs = qs.filter(**{owner_field: user})
        # Сначала чистим файлы (итерируем), затем удаляем записи одним запросом
        ids = []
        for obj in qs:
            _cleanup_files(obj)
            ids.append(obj.pk)
        if ids:
            model.all_objects.filter(pk__in=ids).hard_delete()
            purged += len(ids)
    return purged
