from django.contrib import admin
from django.utils.html import format_html

from .models import Feedback, FeedbackImage, Idea, IdeaVote


class FeedbackImageInline(admin.TabularInline):
    model = FeedbackImage
    extra = 0
    readonly_fields = ("preview",)
    fields = ("preview", "image")

    def preview(self, obj):
        if obj.image:
            return format_html(
                '<img src="{}" style="max-height:120px;border-radius:8px" />',
                obj.image.url,
            )
        return "—"

    preview.short_description = "Просмотр"


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("id", "category", "short_message", "user", "is_resolved", "created_at")
    list_filter = ("category", "is_resolved", "created_at")
    search_fields = ("message", "user__username", "user__email")
    list_editable = ("is_resolved",)
    readonly_fields = ("created_at",)
    inlines = [FeedbackImageInline]
    date_hierarchy = "created_at"

    def short_message(self, obj):
        return (obj.message[:60] + "…") if len(obj.message) > 60 else obj.message

    short_message.short_description = "Сообщение"


class IdeaVoteInline(admin.TabularInline):
    model = IdeaVote
    extra = 0
    readonly_fields = ("user", "created_at")
    can_delete = False


@admin.register(Idea)
class IdeaAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "status", "votes_count", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("title", "description", "user__username", "user__email")
    list_editable = ("status",)
    readonly_fields = ("created_at", "updated_at", "votes_count")
    inlines = [IdeaVoteInline]
    date_hierarchy = "created_at"

    actions = [
        "make_reviewing",
        "make_planned",
        "make_in_progress",
        "make_shipped",
        "make_removed",
    ]

    @admin.action(description="На рассмотрении")
    def make_reviewing(self, request, queryset):
        queryset.update(status=Idea.STATUS_REVIEWING)

    @admin.action(description="Запланировано")
    def make_planned(self, request, queryset):
        queryset.update(status=Idea.STATUS_PLANNED)

    @admin.action(description="В процессе")
    def make_in_progress(self, request, queryset):
        queryset.update(status=Idea.STATUS_IN_PROGRESS)

    @admin.action(description="Отправлено")
    def make_shipped(self, request, queryset):
        queryset.update(status=Idea.STATUS_SHIPPED)

    @admin.action(description="Убрать")
    def make_removed(self, request, queryset):
        queryset.update(status=Idea.STATUS_REMOVED)


@admin.register(IdeaVote)
class IdeaVoteAdmin(admin.ModelAdmin):
    list_display = ("idea", "user", "created_at")
    search_fields = ("idea__title", "user__username")
