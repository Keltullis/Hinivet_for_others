"""Журналы панели модератора в Django-админке — только для чтения.

Журнал аудита нельзя редактировать или подделать даже из админки.
"""

from django.contrib import admin

from .models import ModeratorAccessLog, ModeratorActionLog


@admin.register(ModeratorAccessLog)
class ModeratorAccessLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'username_attempted', 'ip_address', 'path', 'was_allowed')
    list_filter = ('was_allowed', 'created_at')
    search_fields = ('username_attempted', 'ip_address', 'path')
    date_hierarchy = 'created_at'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ModeratorActionLog)
class ModeratorActionLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'action', 'target_repr', 'ip_address')
    list_filter = ('action', 'created_at')
    search_fields = ('target_repr', 'details', 'actor__username')
    date_hierarchy = 'created_at'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
