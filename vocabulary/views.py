from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.db.models import Q
from django.utils import timezone
import json
import random

from .models import Word, UserWord, Language
from .services import get_or_create_word, get_user_vocabulary_stats


# ============================================================
#  СТУДЕНТ: Мой словарь
# ============================================================

@login_required
def my_words(request):
    user_words = UserWord.objects.filter(user=request.user).select_related('word', 'word__language')

    status = request.GET.get('status', '').strip()
    if status in {'new', 'learning', 'due', 'learned'}:
        if status == 'due':
            now = timezone.now()
            user_words = user_words.filter(
                Q(next_review__lte=now) | Q(next_review__isnull=True)
            ).exclude(status='learned')
        else:
            user_words = user_words.filter(status=status)

    search = request.GET.get('search', '').strip()
    if search:
        user_words = user_words.filter(
            Q(word__word__icontains=search) |
            Q(word__translation__icontains=search) |
            Q(word__transcription__icontains=search)
        )

    user_words = user_words.order_by('-added_at')

    paginator = Paginator(user_words, 24)
    page = request.GET.get('page')
    page_obj = paginator.get_page(page)

    # ✅ Получаем статистику для отображения на странице (НЕ перезаписываем stats для сайдбара)
    vocab_stats = get_user_vocabulary_stats(request.user)

    context = {
        'page_obj': page_obj,
        'user_words': page_obj,
        'vocab_stats': vocab_stats,  # ← используем vocab_stats вместо stats
        'status_filter': status,
        'search': search,
        # stats для сайдбара автоматически добавляется из контекстного процессора
    }
    return render(request, 'vocabulary/my_words.html', context)


@login_required
@require_POST
def delete_user_word(request, pk):
    user_word = get_object_or_404(UserWord, pk=pk, user=request.user)
    word_text = user_word.word.word
    user_word.delete()
    messages.success(request, f'Слово «{word_text}» удалено из словаря.')
    return redirect('vocabulary:my_words')


@login_required
@require_POST
def add_word_manually(request):
    """Студент может добавить слово в свой словарь вручную."""
    data = {
        'word': request.POST.get('word', ''),
        'translation': request.POST.get('translation', ''),
        'transcription': request.POST.get('transcription', ''),
        'part_of_speech': request.POST.get('part_of_speech', 'noun'),
        'example': request.POST.get('example', ''),
    }
    word, _ = get_or_create_word(data, user=request.user)
    if word is None:
        messages.error(request, 'Укажите слово и перевод.')
        return redirect('vocabulary:my_words')

    UserWord.objects.get_or_create(user=request.user, word=word, defaults={'status': 'new'})
    messages.success(request, f'Слово «{word.word}» добавлено в словарь.')
    return redirect('vocabulary:my_words')


# ============================================================
#  СТУДЕНТ: Повторение (карточки SM-2)
# ============================================================

@login_required
def review(request):
    """Страница повторения: показывает слова, у которых next_review <= now."""
    now = timezone.now()
    due_words = UserWord.objects.filter(
        user=request.user
    ).filter(
        Q(next_review__lte=now) | Q(next_review__isnull=True)
    ).exclude(status='learned').select_related('word')

    cards = []
    word_pool = list(
        Word.objects.exclude(id__in=[uw.word_id for uw in due_words]).values_list('translation', flat=True)[:200]
    )

    for uw in due_words:
        word = uw.word
        # Готовим варианты ответа (один правильный + 3 случайных)
        distractors = [t for t in word_pool if t != word.translation]
        random.shuffle(distractors)
        options = [word.translation] + distractors[:3]
        random.shuffle(options)

        cards.append({
            'user_word_id': uw.id,
            'word': word.word,
            'translation': word.translation,
            'transcription': word.transcription,
            'part_of_speech': word.get_part_of_speech_display(),
            'example': word.example,
            'example_translation': word.example_translation,
            'audio_url': word.audio.url if word.audio else '',
            'image_url': word.image.url if word.image else '',
            'options': options,
        })

    # ✅ Получаем статистику для отображения на странице (НЕ перезаписываем stats для сайдбара)
    vocab_stats = get_user_vocabulary_stats(request.user)

    context = {
        'cards': cards,
        # Экранируем '<', чтобы слово вида "</script>..." не могло вырваться из тега <script> (stored XSS)
        'cards_json': json.dumps(cards, ensure_ascii=False).replace('<', '\\u003c'),
        'cards_count': len(cards),
        'vocab_stats': vocab_stats,  # ← используем vocab_stats вместо stats
        # stats для сайдбара автоматически добавляется из контекстного процессора
    }
    return render(request, 'vocabulary/review.html', context)


@login_required
@require_POST
def review_submit(request):
    """
    Принимает результат повторения одной карточки.
    JSON body: { "user_word_id": int, "quality": "again|hard|good|easy" }
    Возвращает обновлённый next_review и начисленный XP.
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, TypeError):
        data = {}

    user_word_id = data.get('user_word_id')
    quality = data.get('quality', 'good')

    user_word = get_object_or_404(UserWord, pk=user_word_id, user=request.user)
    xp = user_word.apply_review(quality)

    # Начисляем XP в профиль студента, если он существует
    awarded_xp = 0
    if xp:
        try:
            from students.models import StudentProfile
            profile, _ = StudentProfile.objects.get_or_create(user=request.user)
            profile.add_xp(xp)
            profile.update_streak()
            awarded_xp = xp
        except Exception:
            awarded_xp = 0

    return JsonResponse({
        'success': True,
        'status': user_word.status,
        'interval': user_word.interval,
        'next_review': user_word.next_review.isoformat() if user_word.next_review else None,
        'xp': awarded_xp,
    })


# ============================================================
#  ПРЕПОДАВАТЕЛЬ: AJAX для виджета слов в упражнении
# ============================================================

@login_required
@require_POST
def vocabulary_add_word(request):
    """
    AJAX: создаёт (или находит) слово в общем хранилище и возвращает его данные.
    Используется виджетом добавления слов в форме упражнения.
    """
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, TypeError):
        payload = request.POST

    language = None
    language_id = payload.get('language')
    if language_id:
        language = Language.objects.filter(pk=language_id).first()

    word, created = get_or_create_word(payload, user=request.user, language=language)
    if word is None:
        return JsonResponse({'success': False, 'error': 'Укажите слово и перевод.'}, status=400)

    return JsonResponse({
        'success': True,
        'created': created,
        'word': {
            'id': word.id,
            'word': word.word,
            'translation': word.translation,
            'transcription': word.transcription,
            'part_of_speech': word.get_part_of_speech_display(),
        }
    })


@login_required
def vocabulary_search_words(request):
    """AJAX autocomplete: поиск существующих слов для подключения к упражнению."""
    query = request.GET.get('q', '').strip()
    words = Word.objects.all()
    if query:
        words = words.filter(
            Q(word__icontains=query) | Q(translation__icontains=query)
        )
    words = words.order_by('word')[:20]

    results = [{
        'id': w.id,
        'word': w.word,
        'translation': w.translation,
        'transcription': w.transcription,
        'part_of_speech': w.get_part_of_speech_display(),
    } for w in words]

    return JsonResponse({'results': results})
