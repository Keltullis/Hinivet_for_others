from django.db import models
from django.conf import settings
from django.utils import timezone
import uuid
import os


# Maximum number of messages (comments + replies combined) a single user
# may post under one reel.
MAX_COMMENTS_PER_USER_PER_REEL = 5


def reel_video_path(instance, filename):
    """Generate unique path for reel videos"""
    ext = filename.split('.')[-1]
    filename = f"{uuid.uuid4()}.{ext}"
    return os.path.join('reels/videos/', filename)


def reel_thumbnail_path(instance, filename):
    """Generate unique path for reel thumbnails"""
    ext = filename.split('.')[-1]
    filename = f"{uuid.uuid4()}.{ext}"
    return os.path.join('reels/thumbnails/', filename)


def reel_overlay_path(instance, filename):
    """Generate unique path for overlay images"""
    ext = filename.split('.')[-1]
    filename = f"{uuid.uuid4()}.{ext}"
    return os.path.join('reels/overlays/', filename)


class Reel(models.Model):
    """Model for short video content (reels/shorts)"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reels'
    )

    # Video content
    video = models.FileField(upload_to=reel_video_path)
    video_compressed = models.FileField(
        upload_to=reel_video_path,
        blank=True,
        null=True,
        help_text="Compressed version for streaming"
    )
    thumbnail = models.ImageField(
        upload_to=reel_thumbnail_path,
        blank=True,
        null=True
    )

    # Content
    description = models.TextField(max_length=2200, blank=True)

    # Overlay data stored as JSON (text overlays, stickers, filters, trims...)
    overlay_data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Stores text overlays, stickers, image positions and edit settings"
    )

    # Stats
    views_count = models.PositiveIntegerField(default=0)
    likes_count = models.PositiveIntegerField(default=0)
    comments_count = models.PositiveIntegerField(default=0)

    # Video metadata
    duration = models.FloatField(default=0, help_text="Duration in seconds")
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)

    # Status
    is_published = models.BooleanField(default=True)
    is_processed = models.BooleanField(default=False, help_text="Video compression complete")

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Рилс'
        verbose_name_plural = 'Рилсы'

    def __str__(self):
        return f"Reel by {self.author.username} - {self.created_at.strftime('%Y-%m-%d')}"

    @property
    def playback_url(self):
        """Prefer the compressed version for playback to save bandwidth."""
        if self.video_compressed:
            return self.video_compressed.url
        return self.video.url

    def increment_views(self):
        """Increment view count"""
        self.views_count = models.F('views_count') + 1
        self.save(update_fields=['views_count'])
        self.refresh_from_db(fields=['views_count'])

    def update_likes_count(self):
        """Update likes count from related likes"""
        self.likes_count = self.likes.count()
        self.save(update_fields=['likes_count'])

    def update_comments_count(self):
        """Update comments count (all active comments + replies)"""
        self.comments_count = self.comments.filter(is_active=True).count()
        self.save(update_fields=['comments_count'])

    def user_comment_count(self, user):
        """How many active messages (comments + replies) the user has on this reel."""
        if not user or not user.is_authenticated:
            return 0
        return self.comments.filter(user=user, is_active=True).count()

    def user_can_comment(self, user):
        """Whether the user is still under the per-reel comment limit."""
        if not user or not user.is_authenticated:
            return False
        return self.user_comment_count(user) < MAX_COMMENTS_PER_USER_PER_REEL

    def user_remaining_comments(self, user):
        """Remaining messages the user can post under this reel."""
        if not user or not user.is_authenticated:
            return 0
        return max(0, MAX_COMMENTS_PER_USER_PER_REEL - self.user_comment_count(user))


class ReelLike(models.Model):
    """Model for reel likes"""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reel_likes'
    )
    reel = models.ForeignKey(
        Reel,
        on_delete=models.CASCADE,
        related_name='likes'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'reel')
        verbose_name = 'Лайк рилса'
        verbose_name_plural = 'Лайки рилсов'

    def __str__(self):
        return f"{self.user.username} liked {self.reel.id}"


class ReelComment(models.Model):
    """Model for reel comments (supports one level of replies)"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reel_comments'
    )
    reel = models.ForeignKey(
        Reel,
        on_delete=models.CASCADE,
        related_name='comments'
    )
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='replies'
    )

    text = models.TextField(max_length=1000)
    likes_count = models.PositiveIntegerField(default=0)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']
        verbose_name = 'Комментарий рилса'
        verbose_name_plural = 'Комментарии рилсов'

    def __str__(self):
        return f"Comment by {self.user.username} on {self.reel.id}"


class ReelCommentLike(models.Model):
    """Model for comment likes"""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reel_comment_likes'
    )
    comment = models.ForeignKey(
        ReelComment,
        on_delete=models.CASCADE,
        related_name='likes'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'comment')
        verbose_name = 'Лайк комментария'
        verbose_name_plural = 'Лайки комментариев'


class ReelView(models.Model):
    """Track individual views for analytics"""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='reel_views'
    )
    reel = models.ForeignKey(
        Reel,
        on_delete=models.CASCADE,
        related_name='view_records'
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    session_key = models.CharField(max_length=40, null=True, blank=True)
    watch_duration = models.FloatField(default=0, help_text="Seconds watched")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Просмотр рилса'
        verbose_name_plural = 'Просмотры рилсов'


class ReelOverlayImage(models.Model):
    """Store overlay images for reels"""
    reel = models.ForeignKey(
        Reel,
        on_delete=models.CASCADE,
        related_name='overlay_images'
    )
    image = models.ImageField(upload_to=reel_overlay_path)
    position_x = models.FloatField(default=50, help_text="X position in percentage")
    position_y = models.FloatField(default=50, help_text="Y position in percentage")
    scale = models.FloatField(default=1.0)
    rotation = models.FloatField(default=0)
    start_time = models.FloatField(default=0, help_text="When to show (seconds)")
    end_time = models.FloatField(null=True, blank=True, help_text="When to hide (seconds)")
    z_index = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['z_index']
        verbose_name = 'Изображение-наложение'
        verbose_name_plural = 'Изображения-наложения'


# ---------------------------------------------------------------------------
# Очистка файлов с диска при удалении записей.
# Сигналы срабатывают и при одиночном, и при массовом удалении
# (в том числе из админки), чтобы на VPS не копились осиротевшие видео.
# ---------------------------------------------------------------------------
from django.db.models.signals import post_delete  # noqa: E402
from django.dispatch import receiver  # noqa: E402


def _delete_file(field_file):
    """Безопасно удалить файл FileField из хранилища."""
    if not field_file or not field_file.name:
        return
    storage, name = field_file.storage, field_file.name
    try:
        if storage.exists(name):
            storage.delete(name)
    except Exception:
        # Файл мог быть удалён вручную — запись в БД важнее.
        pass


@receiver(post_delete, sender=Reel)
def reel_delete_files(sender, instance, **kwargs):
    """Удаляем видео, сжатую версию и обложку вместе с рилсом."""
    deleted = set()
    for field_file in (instance.video, instance.video_compressed, instance.thumbnail):
        if field_file and field_file.name and field_file.name not in deleted:
            deleted.add(field_file.name)
            _delete_file(field_file)


@receiver(post_delete, sender=ReelOverlayImage)
def overlay_delete_files(sender, instance, **kwargs):
    _delete_file(instance.image)
