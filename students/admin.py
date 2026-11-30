from django import forms
from django.contrib import admin, messages

from .models import (
    StudentProfile,
    CourseEnrollment,
    ItemProgress,
    TestAttempt,
    TestAnswerSubmission,
    ExerciseAttempt,
    ExerciseItemAttempt,
    VideoProgress,
    Achievement,
    StudentAchievement,
    Notification,
    NotificationBroadcast,
    SecurityViolation
)


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = ['user', 'xp_points', 'streak_days', 'last_activity', 'created_at']
    list_filter = ['created_at']
    search_fields = ['user__username', 'user__email', 'bio']
    readonly_fields = ['xp_points', 'streak_days', 'last_activity', 'created_at', 'updated_at']


@admin.register(CourseEnrollment)
class CourseEnrollmentAdmin(admin.ModelAdmin):
    list_display = ['student', 'course', 'status', 'progress_percent', 'enrolled_at']
    list_filter = ['status', 'enrolled_at']
    search_fields = ['student__username', 'course__title']
    list_editable = ['status']
    readonly_fields = ['enrolled_at', 'completed_at', 'progress_percent']


@admin.register(ItemProgress)
class ItemProgressAdmin(admin.ModelAdmin):
    list_display = ['enrollment', 'module_item', 'is_completed', 'score', 'attempts', 'completed_at']
    list_filter = ['is_completed', 'created_at']
    search_fields = ['enrollment__student__username', 'module_item__title']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(TestAttempt)
class TestAttemptAdmin(admin.ModelAdmin):
    list_display = ['student', 'test', 'percentage', 'is_passed', 'started_at', 'completed_at']
    list_filter = ['is_passed', 'started_at']
    search_fields = ['student__username', 'test__title']
    readonly_fields = ['started_at', 'completed_at', 'score', 'max_score', 'percentage']


@admin.register(TestAnswerSubmission)
class TestAnswerSubmissionAdmin(admin.ModelAdmin):
    list_display = ['attempt', 'question', 'is_correct', 'created_at']
    list_filter = ['is_correct', 'created_at']
    search_fields = ['attempt__student__username', 'question__question_text']
    readonly_fields = ['created_at']


@admin.register(ExerciseAttempt)
class ExerciseAttemptAdmin(admin.ModelAdmin):
    list_display = ['student', 'exercise', 'percentage', 'started_at', 'completed_at']
    list_filter = ['started_at', 'completed_at']
    search_fields = ['student__username', 'exercise__title']
    readonly_fields = ['started_at', 'completed_at', 'score', 'max_score', 'percentage']


@admin.register(ExerciseItemAttempt)
class ExerciseItemAttemptAdmin(admin.ModelAdmin):
    list_display = ['attempt', 'exercise_item', 'is_correct', 'created_at']
    list_filter = ['is_correct', 'created_at']
    search_fields = ['attempt__student__username', 'exercise_item__question']
    readonly_fields = ['created_at']


@admin.register(VideoProgress)
class VideoProgressAdmin(admin.ModelAdmin):
    list_display = ['student', 'video', 'watched_seconds', 'total_seconds', 'is_completed', 'updated_at']
    list_filter = ['is_completed', 'created_at']
    search_fields = ['student__username', 'video__title']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(Achievement)
class AchievementAdmin(admin.ModelAdmin):
    list_display = ['name', 'condition', 'rarity', 'xp_reward', 'is_active', 'order']
    list_filter = ['rarity', 'is_active']
    search_fields = ['name', 'description']
    list_editable = ['is_active', 'order', 'xp_reward']
    ordering = ['order', 'name']
    fieldsets = (
        ('Основная информация', {
            'fields': ('name', 'description')
        }),
        ('Условие получения', {
            'fields': ('condition',),
            'description': 'Просто выбери условие из списка!'
        }),
        ('Внешний вид', {
            'fields': ('icon', 'icon_emoji', 'rarity')
        }),
        ('Награда и настройки', {
            'fields': ('xp_reward', 'is_active', 'order')
        }),
    )


@admin.register(StudentAchievement)
class StudentAchievementAdmin(admin.ModelAdmin):
    list_display = ['student', 'achievement', 'earned_at', 'is_seen']
    list_filter = ['earned_at', 'is_seen', 'achievement__rarity']
    search_fields = ['student__username', 'achievement__name']
    readonly_fields = ['earned_at']
    list_editable = ['is_seen']


@admin.register(Notification)
class StudentNotificationAdmin(admin.ModelAdmin):
    list_display = ['user', 'title', 'notification_type', 'is_read', 'created_at']
    list_filter = ['notification_type', 'is_read', 'created_at']
    search_fields = ['user__username', 'user__email', 'title', 'message']
    list_editable = ['is_read']
    readonly_fields = ['created_at']
    date_hierarchy = 'created_at'
    raw_id_fields = ['user']


class NotificationBroadcastForm(forms.ModelForm):
    class Meta:
        model = NotificationBroadcast
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        audience = cleaned.get('audience')
        recipients = cleaned.get('recipients')
        if audience == 'selected' and not recipients:
            raise forms.ValidationError(
                'Аудитория «Выбранные пользователи» требует хотя бы одного получателя.'
            )
        return cleaned


@admin.register(NotificationBroadcast)
class NotificationBroadcastAdmin(admin.ModelAdmin):
    form = NotificationBroadcastForm
    list_display = ['title', 'notification_type', 'audience', 'sent_count', 'sent_at', 'created_by']
    list_filter = ['notification_type', 'audience', 'sent_at']
    search_fields = ['title', 'message']
    readonly_fields = ['sent_at', 'sent_count', 'created_by', 'created_at']
    filter_horizontal = ['recipients']
    radio_fields = {'audience': admin.VERTICAL}

    fieldsets = (
        ('Содержимое', {
            'fields': ('title', 'message', 'notification_type', 'link'),
            'description': 'Тип определяет значок уведомления в виджете: '
                           'системное — шестерёнка, предупреждение — жёлтый треугольник, '
                           'успех — зелёная галочка, достижение — звезда, '
                           'информация — синий кружок, напоминание — часы.',
        }),
        ('Кому отправить', {
            'fields': ('audience', 'recipients'),
        }),
        ('Статус отправки', {
            'fields': ('sent_at', 'sent_count', 'created_by', 'created_at'),
        }),
    )

    def has_change_permission(self, request, obj=None):
        # Отправленную рассылку менять нельзя — только просматривать.
        # Защита от повторной отправки и дублей.
        if obj is not None and obj.is_sent:
            return False
        return super().has_change_permission(request, obj)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        """Отправляем ПОСЛЕ сохранения M2M (recipients), иначе
        «выбранные пользователи» будут пустыми в момент send()."""
        super().save_related(request, form, formsets, change)
        obj = form.instance
        if not obj.is_sent:
            count = obj.send()
            messages.success(request, f'Уведомление отправлено {count} пользователям.')


@admin.register(SecurityViolation)
class SecurityViolationAdmin(admin.ModelAdmin):
    list_display = ['user', 'violation_type', 'violation_count', 'test', 'attempt', 'last_attempt', 'ip_address']
    list_filter = ['violation_type', 'last_attempt', 'test']
    search_fields = ['user__username', 'user__email', 'ip_address']
    readonly_fields = ['created_at', 'last_attempt', 'violation_count']
    list_per_page = 50
    
    fieldsets = (
        ('Информация о нарушении', {
            'fields': ('user', 'violation_type', 'violation_count', 'test', 'attempt')
        }),
        ('Техническая информация', {
            'fields': ('user_agent', 'ip_address', 'created_at', 'last_attempt')
        }),
    )
    
    def has_add_permission(self, request):
        return False
    
    def has_change_permission(self, request, obj=None):
        return False
