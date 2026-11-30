from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import FeedbackForm, IdeaForm, validate_attachments
from .models import Feedback, FeedbackImage, Idea, IdeaVote, MAX_ATTACHMENTS


# Анти-спам: не больше N обращений от пользователя за час.
FEEDBACK_HOURLY_LIMIT = 5


def _user_active_idea(user):
    """
    Активная (блокирующая повтор) идея пользователя или None.
    Идея со статусом REMOVED не блокирует — можно отправить заново.
    """
    return (
        Idea.objects.filter(user=user, status__in=Idea.BLOCKING_STATUSES)
        .order_by("-created_at")
        .first()
    )


def _is_ajax(request):
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


@login_required
@require_POST
def submit_feedback(request):
    """Вопрос / обратная связь / ошибка + до 4 фото. Всё уходит в админку.

    Ограничения против спама:
    - не больше FEEDBACK_HOURLY_LIMIT обращений в час;
    - не больше ОДНОГО НЕобработанного обращения в каждой категории
      (question / feedback / bug). Как только админ пометит is_resolved=True,
      пользователь снова может отправить сообщение в этой категории.
    """
    from datetime import timedelta
    from django.utils import timezone

    recent_count = Feedback.objects.filter(
        user=request.user,
        created_at__gte=timezone.now() - timedelta(hours=1),
    ).count()
    if recent_count >= FEEDBACK_HOURLY_LIMIT:
        return JsonResponse(
            {"ok": False, "error": "Слишком много обращений. Попробуйте позже."},
            status=429,
        )

    # Категорию читаем ДО валидации формы, чтобы выдать осмысленную ошибку
    # на попытку отправить второе сообщение в уже открытую категорию.
    category = (request.POST.get("fb-category") or Feedback.CATEGORY_FEEDBACK).strip()
    if category not in dict(Feedback.CATEGORY_CHOICES):
        category = Feedback.CATEGORY_FEEDBACK

    if Feedback.objects.filter(
        user=request.user, category=category, is_resolved=False
    ).exists():
        label = dict(Feedback.CATEGORY_CHOICES).get(category, "этой категории")
        return JsonResponse(
            {
                "ok": False,
                "blocked": True,
                "category": category,
                "error": (
                    f"У вас уже есть необработанное обращение в категории «{label}». "
                    "Дождитесь ответа, прежде чем отправить новое."
                ),
            },
            status=409,
        )

    form = FeedbackForm(request.POST, prefix="fb")
    files = request.FILES.getlist("fb-images")

    attachments_error = None
    try:
        files = validate_attachments(files)
    except forms.ValidationError as e:
        attachments_error = e.messages[0]

    if form.is_valid() and not attachments_error:
        feedback = form.save(commit=False)
        feedback.user = request.user
        feedback.save()
        for f in files:
            FeedbackImage.objects.create(feedback=feedback, image=f)
        return JsonResponse(
            {
                "ok": True,
                "message": "Спасибо! Ваше сообщение отправлено.",
                "category": feedback.category,
            }
        )

    error = attachments_error or "Пожалуйста, напишите сообщение."
    return JsonResponse({"ok": False, "error": error}, status=400)


@login_required
@require_POST
def submit_idea(request):
    """
    Запрос функции / идея. Один пользователь — одна активная идея.
    Сначала идея уходит в админку (статус NEW).
    """
    active_idea = _user_active_idea(request.user)
    if active_idea is not None:
        return JsonResponse(
            {
                "ok": False,
                "blocked": True,
                "error": (
                    f"Вы уже отправили предложение «{active_idea.title}» — "
                    "дождитесь решения администрации."
                ),
            },
            status=409,
        )

    form = IdeaForm(request.POST, prefix="idea")
    if form.is_valid():
        idea = form.save(commit=False)
        idea.user = request.user
        idea.status = Idea.STATUS_NEW
        idea.save()
        return JsonResponse(
            {"ok": True, "message": "Спасибо за идею! Она отправлена на рассмотрение."}
        )

    return JsonResponse(
        {"ok": False, "error": "У идеи должно быть название."}, status=400
    )


@login_required
def roadmap(request):
    """Публичная дорожная карта: три колонки + секция «Отправлено»."""
    visible = Idea.PUBLIC_STATUSES + [Idea.STATUS_SHIPPED]
    ideas = (
        Idea.objects.filter(status__in=visible)
        .annotate(num_votes=Count("votes"))
        .order_by("-num_votes", "-created_at")
    )

    voted_ids = set(
        IdeaVote.objects.filter(user=request.user, idea__in=ideas).values_list(
            "idea_id", flat=True
        )
    )

    columns = [
        {
            "key": Idea.STATUS_REVIEWING,
            "title": "На рассмотрении",
            "dot": "#22c55e",
            "ideas": [i for i in ideas if i.status == Idea.STATUS_REVIEWING],
        },
        {
            "key": Idea.STATUS_PLANNED,
            "title": "Запланировано",
            "dot": "#3b82f6",
            "ideas": [i for i in ideas if i.status == Idea.STATUS_PLANNED],
        },
        {
            "key": Idea.STATUS_IN_PROGRESS,
            "title": "В процессе",
            "dot": "#a855f7",
            "ideas": [i for i in ideas if i.status == Idea.STATUS_IN_PROGRESS],
        },
    ]
    shipped = [i for i in ideas if i.status == Idea.STATUS_SHIPPED]

    context = {
        "columns": columns,
        "shipped": shipped,
        "voted_ids": voted_ids,
        "active_idea": _user_active_idea(request.user),
        "idea_form": IdeaForm(prefix="idea"),
    }
    return render(request, "feedback/roadmap.html", context)


@login_required
@require_POST
def vote(request, idea_id):
    """Переключение голоса за идею (клик). Возвращает JSON."""
    visible = Idea.PUBLIC_STATUSES + [Idea.STATUS_SHIPPED]
    idea = get_object_or_404(Idea, pk=idea_id, status__in=visible)

    existing = IdeaVote.objects.filter(idea=idea, user=request.user).first()
    if existing:
        existing.delete()
        voted = False
    else:
        IdeaVote.objects.create(idea=idea, user=request.user)
        voted = True

    count = idea.votes.count()
    if _is_ajax(request):
        return JsonResponse({"ok": True, "voted": voted, "count": count})
    return redirect("feedback:roadmap")