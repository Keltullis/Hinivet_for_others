from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.db.models import Q

from students.models import (
    StudentProfile, StudentAchievement, CourseEnrollment, Achievement
)
from users.models import CustomUser


@login_required
def public_profile(request, username):
    """Публичный профиль студента — то, как личный кабинет выглядит для других."""
    target_user = get_object_or_404(CustomUser, username=username)

    # Если пользователь открыл свой же профиль — отправляем в личный кабинет
    if target_user == request.user:
        return redirect('students:profile')

    profile, _ = StudentProfile.objects.get_or_create(user=target_user)

    # Достижения студента
    earned_achievements = StudentAchievement.objects.filter(
        student=target_user
    ).select_related('achievement').order_by('-earned_at')
    achievements_total = Achievement.objects.filter(is_active=True).count()

    # Статистика по курсам
    courses_completed = CourseEnrollment.objects.filter(
        student=target_user, status='completed'
    ).count()
    courses_active = CourseEnrollment.objects.filter(
        student=target_user, status='active'
    ).count()

    # Позиция в общем рейтинге — ЕДИНОЕ правило для всего сайта
    # (то же, что и в students.views.get_global_rank): больше XP — выше,
    # при равном XP выше тот, кто зарегистрировался раньше (меньший user_id).
    # Поэтому место здесь всегда совпадает со строкой в лидерборде.
    rank = StudentProfile.objects.filter(
        Q(xp_points__gt=profile.xp_points) |
        Q(xp_points=profile.xp_points, user_id__lt=profile.user_id)
    ).count() + 1

    current_level_xp = profile.get_current_level_xp()
    xp_for_next_level = profile.get_xp_for_next_level()
    level_progress = (
        int(current_level_xp / xp_for_next_level * 100)
        if xp_for_next_level else 0
    )

    # ✅ ИСПОЛЬЗУЕМ profile_stats, ЧТОБЫ НЕ ПЕРЕЗАПИСЫВАТЬ stats ДЛЯ САЙДБАРА
    profile_stats = {
        'level': profile.get_level(),
        'xp_points': profile.xp_points,
        'current_level_xp': current_level_xp,
        'xp_for_next_level': xp_for_next_level,
        'streak_days': profile.streak_days,
        'achievements_count': earned_achievements.count(),
        'achievements_total': achievements_total,
        'courses_completed': courses_completed,
        'courses_active': courses_active,
        'rank': rank,
    }

    context = {
        'target_user': target_user,
        'profile': profile,
        'profile_stats': profile_stats,  # ← profile_stats, НЕ stats
        'level_progress': level_progress,
        'earned_achievements': earned_achievements,
        # stats для сайдбара автоматически добавляется из контекстного процессора
    }
    return render(request, 'public/profile.html', context)
