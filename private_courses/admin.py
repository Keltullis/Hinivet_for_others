from django.contrib import admin
from .models import ItemReviewSetting, ReviewSubmission


@admin.register(ItemReviewSetting)
class ItemReviewSettingAdmin(admin.ModelAdmin):
    list_display = ('module_item', 'requires_review', 'updated_at')
    list_filter = ('requires_review',)
    search_fields = ('module_item__title',)
    autocomplete_fields = ('module_item',)


@admin.register(ReviewSubmission)
class ReviewSubmissionAdmin(admin.ModelAdmin):
    list_display = (
        'student', 'module_item', 'status', 'auto_score',
        'final_score', 'submitted_at', 'reviewed_by',
    )
    list_filter = ('status', 'submitted_at')
    search_fields = (
        'student__username', 'module_item__title',
        'module_item__module__course__title',
    )
    raw_id_fields = (
        'enrollment', 'module_item', 'student',
        'exercise_attempt', 'test_attempt', 'reviewed_by',
    )
    readonly_fields = ('submitted_at', 'reviewed_at')
