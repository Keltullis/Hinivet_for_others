from django.contrib import admin

from .models import (
    ChatMembership,
    ChatRoom,
    Message,
    SupportSettings,
    UserPresence,
)


class ChatMembershipInline(admin.TabularInline):
    model = ChatMembership
    extra = 0
    raw_id_fields = ('user',)


@admin.register(ChatRoom)
class ChatRoomAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'is_group', 'is_support', 'created_by', 'created_at', 'updated_at')
    list_filter = ('is_group', 'is_support', 'created_at')
    search_fields = ('name',)
    inlines = [ChatMembershipInline]


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ('sender', 'room', 'message_type', 'short_content', 'is_deleted', 'created_at')
    list_filter = ('message_type', 'is_deleted', 'created_at')
    search_fields = ('content', 'sender__username')
    raw_id_fields = ('room', 'sender')
    readonly_fields = ('created_at', 'edited_at')

    @admin.display(description='Сообщение')
    def short_content(self, obj):
        if obj.is_deleted:
            return '— удалено —'
        if obj.content:
            return obj.content[:60]
        return f'[{obj.get_message_type_display()}]'


@admin.register(SupportSettings)
class SupportSettingsAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'moderator_last_seen')
    readonly_fields = ('moderator_last_seen',)

    def has_add_permission(self, request):
        return not SupportSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(UserPresence)
class UserPresenceAdmin(admin.ModelAdmin):
    list_display = ('user', 'last_seen')
    search_fields = ('user__username', 'user__email')
    readonly_fields = ('last_seen',)

    def has_add_permission(self, request):
        return False