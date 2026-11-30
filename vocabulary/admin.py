from django.contrib import admin

from .models import Language, Word, UserWord


@admin.register(Language)
class LanguageAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'flag_emoji', 'is_active', 'order']
    list_editable = ['is_active', 'order']
    search_fields = ['name', 'code']


@admin.register(Word)
class WordAdmin(admin.ModelAdmin):
    list_display = ['word', 'translation', 'part_of_speech', 'transcription', 'language', 'created_at']
    list_filter = ['part_of_speech', 'language']
    search_fields = ['word', 'translation', 'transcription']
    autocomplete_fields = ['language']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(UserWord)
class UserWordAdmin(admin.ModelAdmin):
    list_display = ['user', 'word', 'status', 'correct_count', 'wrong_count', 'interval', 'next_review']
    list_filter = ['status']
    search_fields = ['user__username', 'word__word', 'word__translation']
    autocomplete_fields = ['user', 'word']
    readonly_fields = ['added_at', 'updated_at', 'last_reviewed']
