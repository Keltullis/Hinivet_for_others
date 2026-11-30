import threading

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.db.models import Count
from teachers.models import Test
from .models import (
    TestAttempt, ItemProgress, Notification, StudentProfile,
    CourseEnrollment, Achievement, StudentAchievement,
    ExerciseAttempt, VideoProgress
)

# Защита от каскадной рекурсии: выдача достижения начисляет XP -> save профиля ->
# сигнал профиля -> повторная полная проверка -> ... Флаг делает вложенные
# проверки no-op в рамках одного потока/запроса.
_achievement_check_state = threading.local()


def check_and_award_achievement(user, condition_code):
    """Проверяет и выдает одно достижение по коду условия (обратная совместимость)."""
    return _award_achievements(user, {condition_code})


def _award_achievements(user, condition_codes):
    """
    Выдаёт пользователю все ещё не полученные достижения из condition_codes.
    Батчево: 2 запроса на чтение вместо 2-3 запросов на каждый код.
    """
    if not condition_codes:
        return None

    achievements = list(
        Achievement.objects.filter(condition__in=condition_codes, is_active=True)
    )
    if not achievements:
        return None

    earned_ids = set(
        StudentAchievement.objects.filter(
            student=user, achievement__in=achievements
        ).values_list('achievement_id', flat=True)
    )
    new_achievements = [a for a in achievements if a.id not in earned_ids]
    if not new_achievements:
        return None

    total_xp_reward = 0
    notifications = []
    last_awarded = None
    for achievement in new_achievements:
        # get_or_create вместо create — защита от гонки параллельных запросов
        student_achievement, created = StudentAchievement.objects.get_or_create(
            student=user, achievement=achievement
        )
        if not created:
            continue
        last_awarded = student_achievement
        total_xp_reward += achievement.xp_reward or 0
        notifications.append(Notification(
            user=user,
            title='🏆 Новое достижение!',
            message=f'Поздравляем! Вы получили достижение "{achievement.name}"',
            notification_type='achievement',
            link='/students/achievements/'
        ))

    if notifications:
        Notification.objects.bulk_create(notifications)

    # XP за все выданные достижения начисляем одним save профиля
    if total_xp_reward > 0:
        try:
            user.student_profile.add_xp(total_xp_reward)
        except StudentProfile.DoesNotExist:
            pass

    return last_awarded


def check_all_achievements(user):
    """
    Проверяет все достижения для пользователя.

    Оптимизировано: пороговые коды собираются в один набор и выдаются батчево
    (~8 запросов на подсчёты + 2 на выдачу вместо ~120). Повторный вход в рамках
    одного потока (каскад сигналов от начисления XP) — no-op.
    """
    if getattr(_achievement_check_state, 'running', False):
        return
    _achievement_check_state.running = True
    try:
        try:
            profile = user.student_profile
        except StudentProfile.DoesNotExist:
            profile = StudentProfile.objects.create(user=user)

        codes = {'register'}

        # Профиль
        if user.avatar:
            codes.add('upload_avatar')
        if profile.bio:
            codes.add('fill_bio')

        def add_thresholds(value, template, thresholds):
            for t in thresholds:
                if value >= t:
                    codes.add(template.format(t))

        # Курсы (один агрегирующий запрос вместо двух count)
        enrollments = CourseEnrollment.objects.filter(student=user)
        enrolled_count = enrollments.count()
        completed_count = enrollments.filter(status='completed').count()
        if enrolled_count >= 1:
            codes.add('enroll_1_course')
        add_thresholds(enrolled_count, 'enroll_{}_courses', [3, 5, 10])
        if completed_count >= 1:
            codes.add('complete_1_course')
        add_thresholds(completed_count, 'complete_{}_courses', [3, 5, 10])

        # Уроки
        lessons_completed = ItemProgress.objects.filter(
            enrollment__student=user,
            module_item__item_type='lesson',
            is_completed=True
        ).count()
        if lessons_completed >= 1:
            codes.add('complete_1_lesson')
        add_thresholds(lessons_completed, 'complete_{}_lessons', [5, 10, 25, 50, 100])

        # Тесты
        tests_passed = TestAttempt.objects.filter(student=user, is_passed=True).count()
        perfect_tests = TestAttempt.objects.filter(student=user, percentage=100).count()
        if tests_passed >= 1:
            codes.add('complete_1_test')
        add_thresholds(tests_passed, 'complete_{}_tests', [5, 10, 25, 50])
        if perfect_tests >= 1:
            codes.add('perfect_1_test')
        add_thresholds(perfect_tests, 'perfect_{}_tests', [5, 10, 25])

        # Упражнения
        exercises_completed = ExerciseAttempt.objects.filter(
            student=user,
            completed_at__isnull=False
        ).count()
        if exercises_completed >= 1:
            codes.add('complete_1_exercise')
        add_thresholds(exercises_completed, 'complete_{}_exercises', [5, 10, 25, 50])

        # Видео
        videos_watched = VideoProgress.objects.filter(
            student=user,
            is_completed=True
        ).count()
        if videos_watched >= 1:
            codes.add('watch_1_video')
        add_thresholds(videos_watched, 'watch_{}_videos', [5, 10, 25, 50])

        # Серия дней / XP / уровни — без доп. запросов
        add_thresholds(profile.streak_days, 'streak_{}_days', [3, 7, 14, 30, 60, 100])
        add_thresholds(profile.xp_points, 'earn_{}_xp', [100, 500, 1000, 5000, 10000])
        add_thresholds(profile.get_level(), 'reach_level_{}', [5, 10, 20, 50])

        _award_achievements(user, codes)
    finally:
        _achievement_check_state.running = False
    


@receiver(post_save, sender=TestAttempt)
def notify_test_completion(sender, instance, created, **kwargs):
    """Уведомление о завершении теста и проверка достижений"""
    if instance.completed_at and not created:
        existing = Notification.objects.filter(
            user=instance.student,
            title='Тест завершен',
            link__contains=str(instance.pk)
        ).exists()
        
        if not existing:
            if instance.is_passed:
                message = f'Поздравляем! Вы успешно сдали тест "{instance.test.title}". Ваш результат: {instance.percentage}%'
                notification_type = 'success'
            else:
                message = f'Вы завершили тест "{instance.test.title}". Ваш результат: {instance.percentage}%. Попробуйте еще раз!'
                notification_type = 'info'
            
            Notification.objects.create(
                user=instance.student,
                title='Тест завершен',
                message=message,
                notification_type=notification_type,
                link=f'/students/tests/results/{instance.pk}/'
            )
        
        # Проверяем достижения
        check_all_achievements(instance.student)


@receiver(post_save, sender=ItemProgress)
def notify_item_completion(sender, instance, created, **kwargs):
    """Уведомление о завершении элемента и проверка достижений"""
    if instance.is_completed and not created:
        existing = Notification.objects.filter(
            user=instance.enrollment.student,
            title='Элемент завершен',
            message__contains=instance.module_item.title
        ).exists()
        
        if not existing:
            item_type_display = instance.module_item.get_item_type_display()
            Notification.objects.create(
                user=instance.enrollment.student,
                title=f'{item_type_display} завершен',
                message=f'Отлично! Вы успешно завершили "{instance.module_item.title}"',
                notification_type='success'
            )
        
        # Проверяем достижения
        check_all_achievements(instance.enrollment.student)


@receiver(post_save, sender=CourseEnrollment)
def check_enrollment_achievements(sender, instance, created, **kwargs):
    """Проверка достижений при записи на курс или завершении"""
    check_all_achievements(instance.student)


@receiver(post_save, sender=StudentProfile)
def check_profile_achievements(sender, instance, created, **kwargs):
    """
    Проверка достижений при создании/обновлении профиля.

    Оптимизировано: профиль сохраняется при КАЖДОМ начислении XP (add_xp),
    поэтому здесь проверяем только дешёвые достижения по полям самого профиля
    (XP, уровень, серия, био) — без единого count-запроса. Полная проверка
    (уроки, тесты, курсы) выполняется в сигналах соответствующих событий.
    """
    if getattr(_achievement_check_state, 'running', False):
        return

    codes = {'register'} if created else set()
    if instance.bio:
        codes.add('fill_bio')
    for t in [3, 7, 14, 30, 60, 100]:
        if instance.streak_days >= t:
            codes.add(f'streak_{t}_days')
    for t in [100, 500, 1000, 5000, 10000]:
        if instance.xp_points >= t:
            codes.add(f'earn_{t}_xp')
    level = instance.get_level()
    for t in [5, 10, 20, 50]:
        if level >= t:
            codes.add(f'reach_level_{t}')

    _achievement_check_state.running = True
    try:
        _award_achievements(instance.user, codes)
    finally:
        _achievement_check_state.running = False


@receiver(post_save, sender=VideoProgress)
def check_video_achievements(sender, instance, created, **kwargs):
    """Проверка достижений при просмотре видео"""
    if instance.is_completed:
        check_all_achievements(instance.student)


@receiver(post_save, sender=ExerciseAttempt)
def check_exercise_achievements(sender, instance, created, **kwargs):
    """Проверка достижений при выполнении упражнений"""
    if instance.completed_at:
        check_all_achievements(instance.student)
