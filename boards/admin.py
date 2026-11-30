from django.contrib import admin

from .models import Board, BoardElement, BoardImage, BoardParticipant


@admin.register(Board)
class BoardAdmin(admin.ModelAdmin):
    list_display = ['title', 'course', 'teacher', 'status', 'students_can_edit', 'requires_key_display', 'created_at']
    list_filter = ['status', 'students_can_edit', 'created_at']
    search_fields = ['title', 'course__title', 'teacher__username']
    readonly_fields = ['id', 'key_version', 'created_at', 'updated_at', 'closed_at']
    raw_id_fields = ['course', 'teacher']

    @admin.display(boolean=True, description='Ключ')
    def requires_key_display(self, obj):
        return obj.requires_key


@admin.register(BoardParticipant)
class BoardParticipantAdmin(admin.ModelAdmin):
    list_display = ['board', 'user', 'key_version', 'joined_at', 'last_seen']
    search_fields = ['board__title', 'user__username']
    raw_id_fields = ['board', 'user']


@admin.register(BoardElement)
class BoardElementAdmin(admin.ModelAdmin):
    list_display = ['board', 'kind', 'element_id', 'created_by', 'z_index', 'updated_at']
    list_filter = ['kind']
    search_fields = ['board__title', 'element_id']
    raw_id_fields = ['board', 'created_by']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(BoardImage)
class BoardImageAdmin(admin.ModelAdmin):
    list_display = ['id', 'board', 'uploaded_by', 'width', 'height', 'size_bytes', 'created_at']
    raw_id_fields = ['board', 'uploaded_by']
    readonly_fields = ['created_at']
