from .models import UserWord
from django.utils import timezone

def vocabulary_stats(request):
    if request.user.is_authenticated:
        due_count = UserWord.objects.filter(
            user=request.user,
            next_review__lte=timezone.now(),
            status__in=['learning', 'due']
        ).count()
        return {'vocabulary_due_count': due_count}
    return {'vocabulary_due_count': 0}