from django.contrib import admin
from django.utils.html import format_html
from .models import Reel, ReelLike, ReelComment, ReelCommentLike, ReelView, ReelOverlayImage


class ReelOverlayImageInline(admin.TabularInline):
    model = ReelOverlayImage
    extra = 0


@admin.register(Reel)
class ReelAdmin(admin.ModelAdmin):
    list_display = ['id', 'author', 'description_preview', 'views_count', 'likes_count',
                    'comments_count', 'is_published', 'is_processed', 'created_at']
    list_filter = ['is_published', 'is_processed', 'created_at']
    search_fields = ['author__username', 'author__first_name', 'author__last_name', 'description']
    readonly_fields = ['id', 'views_count', 'likes_count', 'comments_count',
                       'duration', 'width', 'height', 'is_processed',
                       'created_at', 'updated_at', 'video_preview']
    inlines = [ReelOverlayImageInline]

    fieldsets = (
        ('Основная информация', {
            'fields': ('id', 'author', 'description')
        }),
        ('Медиа', {
            'fields': ('video', 'video_preview', 'video_compressed', 'thumbnail')
        }),
        ('Настройки', {
            'fields': ('overlay_data', 'is_published')
        }),
        ('Статистика', {
            'fields': ('views_count', 'likes_count', 'comments_count',
                       'duration', 'width', 'height', 'is_processed')
        }),
        ('Даты', {
            'fields': ('created_at', 'updated_at')
        }),
    )

    def description_preview(self, obj):
        if obj.description:
            return obj.description[:50] + '...' if len(obj.description) > 50 else obj.description
        return '-'
    description_preview.short_description = 'Описание'

    def video_preview(self, obj):
        src = obj.video_compressed.url if obj.video_compressed else (obj.video.url if obj.video else None)
        if src:
            return format_html(
                '<video width="300" controls><source src="{}" type="video/mp4"></video>', src
            )
        return '-'
    video_preview.short_description = 'Превью видео'


@admin.register(ReelComment)
class ReelCommentAdmin(admin.ModelAdmin):
    list_display = ['id', 'author_name', 'reel', 'text_preview', 'is_reply',
                    'likes_count', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['user__username', 'user__first_name', 'user__last_name', 'text']
    readonly_fields = ['id', 'likes_count', 'created_at', 'updated_at']

    def author_name(self, obj):
        return obj.user.get_full_name() or obj.user.username
    author_name.short_description = 'Автор'

    def is_reply(self, obj):
        return obj.parent_id is not None
    is_reply.boolean = True
    is_reply.short_description = 'Ответ'

    def text_preview(self, obj):
        return obj.text[:50] + '...' if len(obj.text) > 50 else obj.text
    text_preview.short_description = 'Комментарий'


@admin.register(ReelLike)
class ReelLikeAdmin(admin.ModelAdmin):
    list_display = ['user', 'reel', 'created_at']
    list_filter = ['created_at']
    search_fields = ['user__username']


@admin.register(ReelView)
class ReelViewAdmin(admin.ModelAdmin):
    list_display = ['reel', 'user', 'ip_address', 'watch_duration', 'created_at']
    list_filter = ['created_at']
    search_fields = ['user__username', 'ip_address']
    readonly_fields = ['created_at']


@admin.register(ReelOverlayImage)
class ReelOverlayImageAdmin(admin.ModelAdmin):
    list_display = ['reel', 'position_x', 'position_y', 'scale', 'z_index']
    list_filter = ['reel']


@admin.register(ReelCommentLike)
class ReelCommentLikeAdmin(admin.ModelAdmin):
    list_display = ['user', 'comment', 'created_at']
    list_filter = ['created_at']
