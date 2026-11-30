from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import CustomUser, UserSettings, TeacherProfile


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    list_display = ['username', 'email', 'first_name', 'last_name', 'is_teacher', 'is_moderator', 'is_active']
    list_filter = ['is_teacher', 'is_moderator', 'is_editor', 'is_staff', 'is_active']
    search_fields = ['username', 'email', 'first_name', 'last_name']

    fieldsets = UserAdmin.fieldsets + (
        ('Дополнительно', {
            'fields': ('is_teacher', 'is_editor', 'is_moderator', 'phone', 'avatar', 'bio')
        }),
        ('Для преподавателей', {
            'fields': ('specialization', 'experience_years'),
            'classes': ('collapse',)
        }),
        ('Для студентов', {
            'fields': ('learning_languages', 'level'),
            'classes': ('collapse',)
        }),
        ('Социальные сети', {
            'fields': ('telegram', 'vk', 'instagram', 'youtube'),
            'classes': ('collapse',)
        }),
        ('Уведомления', {
            'fields': ('email_notifications', 'telegram_notifications', 'new_student_notify', 'test_complete_notify'),
            'classes': ('collapse',)
        }),
    )

    def get_readonly_fields(self, request, obj=None):
        """Назначать модераторов может ТОЛЬКО суперпользователь."""
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            readonly.append('is_moderator')
        return readonly


@admin.register(TeacherProfile)
class TeacherProfileAdmin(admin.ModelAdmin):
    list_display = ['user', 'education']
    search_fields = ['user__username', 'user__email']


@admin.register(UserSettings)
class UserSettingsAdmin(admin.ModelAdmin):
    list_display = ['user', 'theme', 'font_size', 'language', 'updated_at']
    list_filter = ['theme', 'language']
    search_fields = ['user__username', 'user__email']
    readonly_fields = ['created_at', 'updated_at']
