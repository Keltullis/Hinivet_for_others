from .models import StudentProfile, CourseEnrollment, Notification, StudentAchievement

def student_sidebar_data(request):
    context = {
        'stats': {
            'level': 1,
            'current_level_xp': 0,
            'xp_for_next_level': 100,
            'xp_points': 0,
            'streak_days': 0,
            'achievements_count': 0,
            'courses_in_progress': 0,
            'courses_completed': 0,
        },
        'unread_notifications_count': 0,
        'new_achievements_count': 0,
    }
    
    if request.user.is_authenticated:
        profile, created = StudentProfile.objects.get_or_create(
            user=request.user
        )
        
        achievements_count = StudentAchievement.objects.filter(
            student=request.user
        ).count()
        
        new_achievements_count = StudentAchievement.objects.filter(
            student=request.user,
            is_seen=False
        ).count()
        
        courses_in_progress = CourseEnrollment.objects.filter(
            student=request.user,
            status='active'
        ).count()
        
        courses_completed = CourseEnrollment.objects.filter(
            student=request.user,
            status='completed'
        ).count()
        
        unread_count = Notification.objects.filter(
            user=request.user,
            is_read=False
        ).count()
        
        context['stats'] = {
            'level': profile.get_level(),
            'current_level_xp': profile.get_current_level_xp(),
            'xp_for_next_level': profile.get_xp_for_next_level(),
            'xp_points': profile.xp_points,
            'streak_days': profile.streak_days,
            'achievements_count': achievements_count,
            'courses_in_progress': courses_in_progress,
            'courses_completed': courses_completed,
        }
        
        context['unread_notifications_count'] = unread_count
        context['new_achievements_count'] = new_achievements_count
    
    return context


def user_stats(request):
    """Псевдоним для student_sidebar_data (для совместимости)"""
    return student_sidebar_data(request)