from django.contrib import admin

from .models import (
    LessonParticipant,
    LessonReview,
    LiveLesson,
    LiveQuiz,
    LiveQuizAnswer,
    LiveQuizOption,
    LiveQuizParticipant,
    LiveQuizQuestion,
)


class LessonParticipantInline(admin.TabularInline):
    model = LessonParticipant
    extra = 0
    readonly_fields = (
        "student",
        "joined_at",
        "left_at",
        "is_online",
        "total_seconds",
    )
    can_delete = False


@admin.register(LiveLesson)
class LiveLessonAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "course",
        "teacher",
        "scheduled_at",
        "duration_minutes",
        "status",
        "created_at",
    )
    list_filter = ("status", "scheduled_at")
    search_fields = ("title", "course__title", "teacher__username")
    filter_horizontal = ("materials",)
    inlines = [LessonParticipantInline]


class LiveQuizOptionInline(admin.TabularInline):
    model = LiveQuizOption
    extra = 0


@admin.register(LiveQuizQuestion)
class LiveQuizQuestionAdmin(admin.ModelAdmin):
    list_display = ("text", "quiz", "order", "time_limit", "points")
    inlines = [LiveQuizOptionInline]


class LiveQuizQuestionInline(admin.TabularInline):
    model = LiveQuizQuestion
    extra = 0


@admin.register(LiveQuiz)
class LiveQuizAdmin(admin.ModelAdmin):
    list_display = ("title", "lesson", "status", "created_at")
    list_filter = ("status",)
    inlines = [LiveQuizQuestionInline]


@admin.register(LiveQuizParticipant)
class LiveQuizParticipantAdmin(admin.ModelAdmin):
    list_display = ("student", "quiz", "score", "correct_count", "joined_at")
    search_fields = ("student__username",)


@admin.register(LiveQuizAnswer)
class LiveQuizAnswerAdmin(admin.ModelAdmin):
    list_display = (
        "participant",
        "question",
        "selected_option",
        "is_correct",
        "time_taken",
        "points_awarded",
    )
    list_filter = ("is_correct",)


@admin.register(LessonReview)
class LessonReviewAdmin(admin.ModelAdmin):
    list_display = ("lesson", "student", "rating", "short_comment", "created_at")
    list_filter = ("rating", "created_at")
    search_fields = ("lesson__title", "student__username", "comment")
    readonly_fields = ("lesson", "student", "rating", "comment", "created_at")

    @admin.display(description="Отзыв")
    def short_comment(self, obj):
        if not obj.comment:
            return "—"
        return obj.comment[:60] + ("…" if len(obj.comment) > 60 else "")
