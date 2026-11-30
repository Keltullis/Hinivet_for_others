from django.contrib import admin

from .models import (
    Event, EventAnswer, EventParticipant, EventQuestion,
    EventRewardGrant, UserCosmetic,
)


class EventQuestionInline(admin.TabularInline):
    model = EventQuestion
    extra = 0


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ('title', 'event_type', 'status', 'scheduled_at', 'created_by')
    list_filter = ('status', 'event_type')
    search_fields = ('title',)
    inlines = [EventQuestionInline]


@admin.register(EventParticipant)
class EventParticipantAdmin(admin.ModelAdmin):
    list_display = ('event', 'user', 'score', 'correct_count', 'rank')
    list_filter = ('event',)
    search_fields = ('user__username',)


@admin.register(EventAnswer)
class EventAnswerAdmin(admin.ModelAdmin):
    list_display = ('participant', 'question', 'option_index', 'is_correct', 'points_awarded')
    list_filter = ('is_correct',)


@admin.register(UserCosmetic)
class UserCosmeticAdmin(admin.ModelAdmin):
    list_display = ('user', 'kind', 'code', 'is_active', 'source_event', 'granted_at')
    list_filter = ('kind', 'code', 'is_active')
    search_fields = ('user__username',)


@admin.register(EventRewardGrant)
class EventRewardGrantAdmin(admin.ModelAdmin):
    list_display = ('event', 'user', 'rank', 'xp_awarded', 'created_at')
    list_filter = ('event',)
    search_fields = ('user__username',)
    readonly_fields = ('created_at',)
