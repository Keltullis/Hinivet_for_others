"""
Сервисные функции для приложения vocabulary.

Главная точка интеграции с приложением students:
вызывайте add_words_to_user_vocabulary(user, exercise) при открытии/завершении упражнения.
"""
from django.utils import timezone

from .models import UserWord, Word


def add_words_to_user_vocabulary(user, exercise):
    """
    Создаёт записи UserWord для всех слов, привязанных к упражнению (exercise.words).
    Если запись уже существует — просто обновляет added_at (поднимает слово вверх).

    Безопасно вызывать многократно. Возвращает количество НОВЫХ добавленных слов.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return 0

    words_qs = getattr(exercise, 'words', None)
    if words_qs is None:
        return 0

    words = list(words_qs.all())
    if not words:
        return 0

    existing = set(
        UserWord.objects.filter(user=user, word__in=words).values_list('word_id', flat=True)
    )

    new_count = 0
    now = timezone.now()
    new_objects = []
    for word in words:
        if word.id in existing:
            UserWord.objects.filter(user=user, word=word).update(added_at=now)
        else:
            new_objects.append(UserWord(user=user, word=word, status='new'))
            new_count += 1

    if new_objects:
        UserWord.objects.bulk_create(new_objects, ignore_conflicts=True)

    return new_count


def get_or_create_word(data, user=None, language=None):
    """
    Находит существующее слово (по слову + переводу) или создаёт новое.
    data — dict с ключами word, translation, transcription, part_of_speech,
    example, example_translation.
    Возвращает (Word, created).
    """
    word_text = (data.get('word') or '').strip()
    translation = (data.get('translation') or '').strip()
    if not word_text or not translation:
        return None, False

    word, created = Word.objects.get_or_create(
        word=word_text,
        translation=translation,
        defaults={
            'transcription': (data.get('transcription') or '').strip(),
            'part_of_speech': data.get('part_of_speech') or 'noun',
            'example': (data.get('example') or '').strip(),
            'example_translation': (data.get('example_translation') or '').strip(),
            'language': language,
            'created_by': user if (user and getattr(user, 'is_authenticated', False)) else None,
        }
    )

    if not created:
        changed = False
        for field, key in [
            ('transcription', 'transcription'),
            ('example', 'example'),
            ('example_translation', 'example_translation'),
        ]:
            value = (data.get(key) or '').strip()
            if value and not getattr(word, field):
                setattr(word, field, value)
                changed = True
        if changed:
            word.save()

    return word, created


def get_user_vocabulary_stats(user):
    """Возвращает агрегированную статистику словаря студента."""
    qs = UserWord.objects.filter(user=user)
    total = qs.count()
    learned = qs.filter(status='learned').count()
    learning = qs.filter(status='learning').count()
    new = qs.filter(status='new').count()
    due = sum(1 for uw in qs.only('next_review', 'status') if uw.is_due and uw.status != 'learned')

    in_progress = total - learned

    return {
        'total': total,
        'learned': learned,
        'learning': learning,
        'new': new,
        'due': due,
        'in_progress': in_progress,
        'progress_percent': round(learned / total * 100) if total else 0,
    }