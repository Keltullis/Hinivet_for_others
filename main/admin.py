from django.contrib import admin
from django.utils.html import format_html
from .models import Post, PostLike


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = ('title_display', 'author', 'created_at', 'views_count', 'likes_count_display', 'is_published', 'has_media')
    list_filter = ('is_published', 'created_at', 'author')
    search_fields = ('title', 'content', 'author__username')
    list_editable = ('is_published',)
    readonly_fields = ('views_count', 'created_at', 'updated_at', 'image_preview')
    date_hierarchy = 'created_at'
    
    fieldsets = (
        ('Основная информация', {
            'fields': ('author', 'title', 'content')
        }),
        ('Медиа', {
            'fields': ('image', 'image_preview', 'video', 'file'),
            'classes': ('collapse',)
        }),
        ('Настройки', {
            'fields': ('is_published',)
        }),
        ('Статистика', {
            'fields': ('views_count', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def title_display(self, obj):
        return obj.title if obj.title else f'Пост #{obj.id}'
    title_display.short_description = 'Заголовок'
    
    def likes_count_display(self, obj):
        count = obj.likes_count
        return format_html('<span style="color: #e74c3c;">❤ {}</span>', count)
    likes_count_display.short_description = 'Лайки'
    
    def has_media(self, obj):
        media = []
        if obj.image:
            media.append('🖼️')
        if obj.video:
            media.append('🎬')
        if obj.file:
            media.append('📎')
        return ' '.join(media) if media else '—'
    has_media.short_description = 'Медиа'
    
    def image_preview(self, obj):
        if obj.image:
            return format_html('<img src="{}" style="max-width: 300px; max-height: 200px; border-radius: 8px;" />', obj.image.url)
        return '—'
    image_preview.short_description = 'Превью изображения'


@admin.register(PostLike)
class PostLikeAdmin(admin.ModelAdmin):
    list_display = ('user', 'post', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('user__username', 'post__title')
    readonly_fields = ('created_at',)
