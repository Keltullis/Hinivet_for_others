"""
Автоматическое создание снимков версий при сохранении контента.

Подключение: импортируется в конце teachers/models.py (или в AppConfig.ready()).
Дедупликация встроена в versioning.create_snapshot — если данные не изменились,
новая версия не создаётся.
"""

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Course, Module, Lesson, Exercise, Test


def _owner_of(instance):
    if isinstance(instance, Module):
        return instance.course.teacher
    return instance.teacher


def _auto_snapshot(instance, comment):
    # Ленивый импорт — избегаем циклического импорта models <-> services
    from .services import versioning
    try:
        versioning.create_snapshot(instance, _owner_of(instance), comment=comment)
    except Exception:
        # Версионирование не должно ломать основной сценарий сохранения
        pass


@receiver(post_save, sender=Lesson, dispatch_uid='version_lesson')
def snapshot_lesson(sender, instance, created, **kwargs):
    _auto_snapshot(instance, 'Урок создан' if created else 'Урок изменён')


@receiver(post_save, sender=Exercise, dispatch_uid='version_exercise')
def snapshot_exercise(sender, instance, created, **kwargs):
    _auto_snapshot(instance, 'Упражнение создано' if created else 'Упражнение изменено')


@receiver(post_save, sender=Test, dispatch_uid='version_test')
def snapshot_test(sender, instance, created, **kwargs):
    _auto_snapshot(instance, 'Тест создан' if created else 'Тест изменён')


@receiver(post_save, sender=Module, dispatch_uid='version_module')
def snapshot_module(sender, instance, created, **kwargs):
    _auto_snapshot(instance, 'Модуль создан' if created else 'Модуль изменён')


@receiver(post_save, sender=Course, dispatch_uid='version_course')
def snapshot_course(sender, instance, created, **kwargs):
    _auto_snapshot(instance, 'Курс создан' if created else 'Курс изменён')
