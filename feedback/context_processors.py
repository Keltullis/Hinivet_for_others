"""Контекст-процессор для виджета обратной связи.

Отдаёт в шаблоны `feedback_open_categories` — множество категорий
(question/feedback/bug), по которым у пользователя уже есть необработанное
обращение. Виджет использует это, чтобы приглушить соответствующие вкладки.
"""
from .models import Feedback


def feedback_state(request):
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {'feedback_open_categories': set()}

    categories = set(
        Feedback.objects
        .filter(user=user, is_resolved=False)
        .values_list('category', flat=True)
    )
    return {'feedback_open_categories': categories}