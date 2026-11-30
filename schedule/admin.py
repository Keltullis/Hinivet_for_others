from django.contrib import admin

from .models import ScheduleEntry


@admin.register(ScheduleEntry)
class ScheduleEntryAdmin(admin.ModelAdmin):
    list_display = ('title', 'teacher', 'date', 'start_time', 'end_time', 'entry_type', 'is_online')
    list_filter = ('entry_type', 'is_online', 'date')
    search_fields = ('title', 'teacher__username', 'teacher__first_name', 'teacher__last_name')
    date_hierarchy = 'date'
    autocomplete_fields = ('teacher',)
    list_per_page = 30
