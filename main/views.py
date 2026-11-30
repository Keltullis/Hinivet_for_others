from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.views.decorators.http import require_POST
from .models import Post, PostLike


def home(request):
    return render(request, 'main/home.html')


def ivent(request):
    return render(request, 'main/ivent.html')


def books(request):
    return render(request, 'main/books.html')


def social(request):
    """Страница социальной сети с постами"""
    posts = Post.objects.filter(is_published=True).select_related('author').prefetch_related('likes')
    
    # Добавляем информацию о лайках для текущего пользователя
    if request.user.is_authenticated:
        user_liked_posts = set(
            PostLike.objects.filter(user=request.user).values_list('post_id', flat=True)
        )
    else:
        user_liked_posts = set()
    
    # Помечаем посты, которые лайкнул текущий пользователь
    for post in posts:
        post.user_has_liked = post.id in user_liked_posts
    
    return render(request, 'main/social.html', {
        'posts': posts,
    })


def post_detail(request, post_id):
    """Детальная страница поста"""
    post = get_object_or_404(Post, id=post_id, is_published=True)
    
    # Увеличиваем счетчик просмотров атомарно на уровне БД (F-выражение):
    # обычное `post.views_count += 1; post.save()` теряет просмотры при
    # параллельных запросах (оба читают одно значение, пишут одно и то же)
    Post.objects.filter(pk=post.pk).update(views_count=F('views_count') + 1)
    post.views_count += 1  # актуальное значение для отображения в шаблоне
    
    # Проверяем, лайкнул ли пользователь пост
    user_has_liked = False
    if request.user.is_authenticated:
        user_has_liked = PostLike.objects.filter(post=post, user=request.user).exists()
    
    return render(request, 'main/post_detail.html', {
        'post': post,
        'user_has_liked': user_has_liked,
    })


@login_required
@require_POST
def toggle_like(request, post_id):
    """Переключение лайка на посте"""
    post = get_object_or_404(Post, id=post_id)
    
    like, created = PostLike.objects.get_or_create(post=post, user=request.user)
    
    if not created:
        # Лайк уже существует — удаляем его
        like.delete()
        liked = False
    else:
        liked = True
    
    return JsonResponse({
        'liked': liked,
        'likes_count': post.likes_count
    })
