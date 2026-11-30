from django.db import models
from django.conf import settings
from django.utils import timezone


class Post(models.Model):
    """Модель поста для социальной сети школы"""
    
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='posts',
        verbose_name='Автор'
    )
    title = models.CharField(
        max_length=200, 
        verbose_name='Заголовок',
        blank=True
    )
    content = models.TextField(
        verbose_name='Текст поста'
    )
    image = models.ImageField(
        upload_to='posts/images/', 
        blank=True, 
        null=True,
        verbose_name='Изображение'
    )
    video = models.FileField(
        upload_to='posts/videos/', 
        blank=True, 
        null=True,
        verbose_name='Видео'
    )
    file = models.FileField(
        upload_to='posts/files/', 
        blank=True, 
        null=True,
        verbose_name='Файл'
    )
    created_at = models.DateTimeField(
        default=timezone.now,
        verbose_name='Дата создания'
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата обновления'
    )
    views_count = models.PositiveIntegerField(
        default=0,
        verbose_name='Количество просмотров'
    )
    is_published = models.BooleanField(
        default=True,
        verbose_name='Опубликован'
    )
    
    class Meta:
        verbose_name = 'Пост'
        verbose_name_plural = 'Посты'
        ordering = ['-created_at']
    
    def __str__(self):
        return self.title if self.title else f'Пост от {self.author.username}'
    
    @property
    def likes_count(self):
        # len(qs.all()) использует кэш prefetch_related('likes') — без него
        # .count() делал бы отдельный SQL-запрос на каждый пост в ленте (N+1)
        prefetched = getattr(self, '_prefetched_objects_cache', None)
        if prefetched is not None and 'likes' in prefetched:
            return len(prefetched['likes'])
        return self.likes.count()


class PostLike(models.Model):
    """Модель лайка для поста"""
    
    post = models.ForeignKey(
        Post, 
        on_delete=models.CASCADE, 
        related_name='likes',
        verbose_name='Пост'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='post_likes',
        verbose_name='Пользователь'
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата'
    )
    
    class Meta:
        verbose_name = 'Лайк'
        verbose_name_plural = 'Лайки'
        unique_together = ('post', 'user')
    
    def __str__(self):
        return f'{self.user.username} лайкнул {self.post}'
