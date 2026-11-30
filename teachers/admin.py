from django.contrib import admin
from .models import (
    Course, Module, ModuleItem, Lesson, 
    Exercise, ExerciseItem, Test, TestQuestion, TestAnswer,
    Video, Material, Notification, MaterialCategory, TeacherMaterial
)


class ExerciseItemInline(admin.TabularInline):
    model = ExerciseItem
    extra = 1
    fields = ['question', 'answer', 'order']
    ordering = ['order']


class TestQuestionInline(admin.TabularInline):
    model = TestQuestion
    extra = 1
    fields = ['question_text', 'question_type', 'points', 'order']
    ordering = ['order']


class TestAnswerInline(admin.TabularInline):
    model = TestAnswer
    extra = 2
    fields = ['answer_text', 'is_correct', 'order']


class ModuleItemInline(admin.TabularInline):
    model = ModuleItem
    extra = 0
    fields = ['item_type', 'title', 'order']
    ordering = ['order']
    show_change_link = True


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ['title', 'teacher', 'visibility', 'is_published', 'order', 'created_at']
    list_filter = ['visibility', 'is_published', 'created_at']
    search_fields = ['title', 'description', 'teacher__username']
    list_editable = ['order', 'is_published']
    readonly_fields = ['access_code', 'created_at', 'updated_at']


@admin.register(Module)
class ModuleAdmin(admin.ModelAdmin):
    list_display = ['title', 'course', 'order', 'created_at']
    list_filter = ['course', 'created_at']
    search_fields = ['title', 'description', 'course__title']
    list_editable = ['order']
    inlines = [ModuleItemInline]


@admin.register(ModuleItem)
class ModuleItemAdmin(admin.ModelAdmin):
    list_display = ['title', 'module', 'item_type', 'order', 'created_at']
    list_filter = ['item_type', 'module__course']
    search_fields = ['title', 'module__title']
    list_editable = ['order']


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    list_display = ['title', 'teacher', 'created_at', 'updated_at']
    search_fields = ['title', 'content', 'teacher__username']
    list_filter = ['created_at']


@admin.register(Exercise)
class ExerciseAdmin(admin.ModelAdmin):
    list_display = ['title', 'teacher', 'exercise_type', 'points', 'time_limit', 'created_at']
    list_filter = ['exercise_type', 'created_at']
    search_fields = ['title', 'description', 'teacher__username']
    list_editable = ['points']
    inlines = [ExerciseItemInline]


@admin.register(ExerciseItem)
class ExerciseItemAdmin(admin.ModelAdmin):
    list_display = ['exercise', 'question', 'order']
    search_fields = ['question', 'answer', 'exercise__title']


@admin.register(Test)
class TestAdmin(admin.ModelAdmin):
    list_display = ['title', 'teacher', 'passing_score', 'time_limit', 'max_attempts', 'created_at']
    list_filter = ['shuffle_questions', 'show_correct_answers', 'created_at']
    search_fields = ['title', 'description', 'teacher__username']
    list_editable = ['passing_score']
    inlines = [TestQuestionInline]


@admin.register(TestQuestion)
class TestQuestionAdmin(admin.ModelAdmin):
    list_display = ['question_text', 'test', 'question_type', 'points', 'order']
    list_filter = ['question_type', 'test']
    search_fields = ['question_text', 'test__title']
    list_editable = ['points', 'order']
    inlines = [TestAnswerInline]


@admin.register(TestAnswer)
class TestAnswerAdmin(admin.ModelAdmin):
    list_display = ['answer_text', 'question', 'is_correct', 'order']
    list_filter = ['is_correct']
    search_fields = ['answer_text', 'question__question_text']


@admin.register(Video)
class VideoAdmin(admin.ModelAdmin):
    list_display = ['title', 'teacher', 'video_type', 'duration', 'created_at']
    list_filter = ['video_type', 'created_at']
    search_fields = ['title', 'description', 'teacher__username']


@admin.register(Material)
class MaterialAdmin(admin.ModelAdmin):
    list_display = ['title', 'teacher', 'material_type', 'get_file_size', 'created_at']
    list_filter = ['material_type', 'created_at']
    search_fields = ['title', 'description', 'teacher__username']


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ['title', 'user', 'notification_type', 'is_read', 'created_at']
    list_filter = ['notification_type', 'is_read', 'created_at']
    search_fields = ['title', 'message', 'user__username']
    list_editable = ['is_read']


@admin.register(MaterialCategory)
class MaterialCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'order', 'created_at']
    list_editable = ['order']
    search_fields = ['name', 'description']
    prepopulated_fields = {'slug': ('name',)}


@admin.register(TeacherMaterial)
class TeacherMaterialAdmin(admin.ModelAdmin):
    list_display = ['title', 'category', 'teacher', 'file_type', 'downloads_count', 'is_published', 'created_at']
    list_filter = ['category', 'file_type', 'is_published', 'created_at']
    search_fields = ['title', 'description', 'teacher__username']
    list_editable = ['is_published']
    readonly_fields = ['file_type', 'file_size', 'downloads_count']