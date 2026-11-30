from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django.db.models import Count, Max

from .models import (
    Module, ModuleItem, Course, Lesson, Exercise, Test
)
from students.models import ItemProgress, TestAttempt


@receiver(post_save, sender=ItemProgress)
def update_course_progress(sender, instance, created, **kwargs):
    """
    Обновление прогресса курса когда студент завершает элемент.
    """
    if not instance.is_completed:
        return
    
    module = instance.module_item.module
    
    # Проверяем, завершен ли весь модуль
    total_items = module.items.filter().count()
    completed_items = ItemProgress.objects.filter(
        enrollment=instance.enrollment,
        module_item__module=module,
        is_completed=True
    ).count()
    
    if total_items > 0 and completed_items >= total_items:
        # Модуль полностью завершен
        # Здесь можно создать уведомление или выдать достижения
        pass


@receiver(post_save, sender=TestAttempt)
def update_test_attempt_progress(sender, instance, created, **kwargs):
    """
    Обновление прогресса теста при завершении попытки.
    """
    # Проверяем, завершен ли тест (completed_at заполнен)
    if not instance.completed_at:
        return
    
    # Находим ModuleItem связанный с этим тестом
    from teachers.models import ModuleItem
    
    try:
        module_item = ModuleItem.objects.filter(test=instance.test).first()
        if module_item:
            progress = ItemProgress.objects.get(
                enrollment=instance.enrollment,
                module_item=module_item
            )
            progress.score = instance.score
            progress.max_score = instance.max_score
            progress.percentage = instance.percentage
            progress.is_completed = instance.is_passed
            progress.attempts = progress.attempts + 1
            if instance.is_passed:
                progress.completed_at = instance.completed_at
            progress.save()
    except ItemProgress.DoesNotExist:
        pass


@receiver(post_save, sender=ModuleItem)
def set_item_order(sender, instance, created, **kwargs):
    """
    Auto-set item order on creation if not specified.
    """
    if created and instance.order == 0:
        max_order = ModuleItem.objects.filter(
            module=instance.module
        ).exclude(pk=instance.pk).count()
        
        instance.order = max_order + 1
        instance.save(update_fields=['order'])


@receiver(post_save, sender=Module)
def set_module_order(sender, instance, created, **kwargs):
    """
    Auto-set module order on creation if not specified.
    """
    if created and instance.order == 0:
        max_order = Module.objects.filter(
            course=instance.course
        ).exclude(pk=instance.pk).count()
        
        instance.order = max_order + 1
        instance.save(update_fields=['order'])


@receiver(post_delete, sender=ModuleItem)
def reorder_items_on_delete(sender, instance, **kwargs):
    """
    Reorder remaining items when one is deleted.
    """
    items = ModuleItem.objects.filter(
        module=instance.module
    ).order_by('order')
    
    for i, item in enumerate(items, start=1):
        if item.order != i:
            item.order = i
            item.save(update_fields=['order'])


@receiver(post_delete, sender=Module)
def reorder_modules_on_delete(sender, instance, **kwargs):
    """
    Reorder remaining modules when one is deleted.
    """
    modules = Module.objects.filter(
        course=instance.course
    ).order_by('order')
    
    for i, module in enumerate(modules, start=1):
        if module.order != i:
            module.order = i
            module.save(update_fields=['order'])