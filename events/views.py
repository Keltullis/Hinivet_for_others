"""Ивенты платформы.

Модератор: создание, конструктор вопросов, проведение (host).
Пользователи (студенты и преподаватели): список ивентов и арена участия.
"""

import json
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from .models import (
    Event, EventParticipant, EventQuestion,
    UserCosmetic, COSMETIC_FRAMES, COSMETIC_BANNERS,
)


def _parent_template(user):
    """Ивенты видят и студенты, и преподаватели — каждый в своём sidebar."""
    if getattr(user, 'is_teacher', False):
        return 'teachers/sidebar_teacher.html'
    return 'students/sidebar_student.html'


def moderator_required(view_func):
    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        if not (request.user.is_moderator or request.user.is_superuser):
            messages.error(request, 'У вас нет доступа к управлению ивентами.')
            return redirect('events:list')
        return view_func(request, *args, **kwargs)
    return _wrapped


# ==================== КОСМЕТИКА: НАСТРОЙКИ ПРОФИЛЯ ====================

@login_required
def my_cosmetics(request):
    """JSON: вся косметика пользователя для страницы настроек профиля."""
    owned = list(UserCosmetic.objects.filter(user=request.user))
    def serialize(kind, catalog):
        items = []
        for c in owned:
            if c.kind != kind:
                continue
            info = catalog.get(c.code, {})
            items.append({
                'code': c.code,
                'name': info.get('name', c.code),
                'desc': info.get('desc', ''),
                'css': info.get('css', ''),
                'active': c.is_active,
            })
        return items
    return JsonResponse({
        'frames': serialize(UserCosmetic.KIND_FRAME, COSMETIC_FRAMES),
        'banners': serialize(UserCosmetic.KIND_BANNER, COSMETIC_BANNERS),
    })


@login_required
@require_POST
def set_cosmetic(request):
    """Включить/выключить косметику. body: {kind: 'frame'|'banner', code: str|null}."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'bad json'}, status=400)

    kind = data.get('kind')
    code = data.get('code')  # None/'' => выключить всё этого типа
    if kind not in (UserCosmetic.KIND_FRAME, UserCosmetic.KIND_BANNER):
        return JsonResponse({'ok': False, 'error': 'bad kind'}, status=400)

    qs = UserCosmetic.objects.filter(user=request.user, kind=kind)
    qs.update(is_active=False)
    if code:
        item = qs.filter(code=code).first()
        if not item:
            return JsonResponse({'ok': False, 'error': 'not owned'}, status=403)
        item.is_active = True
        item.save(update_fields=['is_active'])
    return JsonResponse({'ok': True})


# ==================== ПОЛЬЗОВАТЕЛИ: СПИСОК И АРЕНА ====================

@login_required
def event_list(request):
    """Список ивентов для всех пользователей."""
    now = timezone.now()
    live = Event.objects.filter(status=Event.STATUS_LIVE).annotate(pcount=Count('participants'))
    upcoming = (
        Event.objects.filter(status=Event.STATUS_ANNOUNCED)
        .annotate(pcount=Count('participants')).order_by('scheduled_at')
    )
    finished = (
        Event.objects.filter(status=Event.STATUS_FINISHED)
        .annotate(pcount=Count('participants')).order_by('-finished_at')[:12]
    )

    # Мои результаты в завершённых ивентах
    finished_ids = list(finished.values_list('id', flat=True))
    my_results = {
        p.event_id: p for p in
        EventParticipant.objects.filter(user=request.user, event_id__in=finished_ids)
    }

    context = {
        'live_events': live,
        'upcoming_events': upcoming,
        'finished_events': finished,
        'my_results': my_results,
        'now': now,
        'parent_template': _parent_template(request.user),
    }
    return render(request, 'events/event_list.html', context)


@login_required
def event_arena(request, pk):
    """Арена ивента: живое участие или архив результатов."""
    event = get_object_or_404(Event, pk=pk)
    if event.status == Event.STATUS_DRAFT and not (request.user.is_moderator or request.user.is_superuser):
        messages.error(request, 'Ивент ещё не анонсирован.')
        return redirect('events:list')

    my_participation = EventParticipant.objects.filter(event=event, user=request.user).first()

    top_participants = []
    if event.status == Event.STATUS_FINISHED:
        top_participants = (
            event.participants.select_related('user').order_by('rank')[:100]
        )

    context = {
        'event': event,
        'my_participation': my_participation,
        'top_participants': top_participants,
        'parent_template': _parent_template(request.user),
    }
    return render(request, 'events/event_arena.html', context)


# ==================== МОДЕРАТОР: CRUD ====================

@moderator_required
def manage_list(request):
    """Все ивенты для модератора."""
    events = Event.objects.annotate(
        pcount=Count('participants', distinct=True),
        qcount=Count('questions', distinct=True),
    ).order_by('-scheduled_at')
    context = {'events': events, 'active_section': 'events'}
    return render(request, 'moderator/events/event_manage.html', context)


@moderator_required
def event_create(request):
    return _event_form(request, event=None)


@moderator_required
def event_edit(request, pk):
    event = get_object_or_404(Event, pk=pk)
    return _event_form(request, event=event)


def _event_form(request, event):
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()[:200]
        raw_when = request.POST.get('scheduled_at', '').strip()
        when = parse_datetime(raw_when) if raw_when else None
        if when is not None and timezone.is_naive(when):
            when = timezone.make_aware(when)
        if not title or when is None:
            messages.error(request, 'Название и корректное время начала обязательны.')
        else:
            if event is None:
                event = Event(created_by=request.user)
            event.title = title
            event.description = request.POST.get('description', '').strip()
            event.prize_note = request.POST.get('prize_note', '').strip()[:250]
            event.scheduled_at = when
            event.save()
            messages.success(request, f'Ивент «{event.title}» сохранён.')
            return redirect('events:manage_questions', pk=event.pk)
    context = {'event': event, 'active_section': 'events'}
    return render(request, 'moderator/events/event_form.html', context)


@moderator_required
@require_POST
def event_delete(request, pk):
    event = get_object_or_404(Event, pk=pk)
    title = event.title
    event.delete()
    messages.info(request, f'Ивент «{title}» удалён.')
    return redirect('events:manage')


@moderator_required
@require_POST
def event_announce(request, pk):
    """Публикация: ивент появляется у всех пользователей."""
    event = get_object_or_404(Event, pk=pk)
    if event.questions_count == 0:
        messages.error(request, 'Добавьте хотя бы один вопрос перед анонсом.')
        return redirect('events:manage_questions', pk=pk)
    event.status = Event.STATUS_ANNOUNCED
    event.save(update_fields=['status'])
    messages.success(request, f'Ивент «{event.title}» анонсирован — его видят все пользователи.')
    return redirect('events:manage')


# ==================== МОДЕРАТОР: КОНСТРУКТОР ВОПРОСОВ ====================

@moderator_required
def manage_questions(request, pk):
    event = get_object_or_404(Event, pk=pk)
    questions = [
        {
            'id': q.pk, 'text': q.text, 'options': q.options,
            'time_limit': q.time_limit, 'points': q.points,
        }
        for q in event.questions.all()
    ]
    context = {
        'event': event,
        'questions_json': json.dumps(questions, ensure_ascii=False),
        'active_section': 'events',
    }
    return render(request, 'moderator/events/event_builder.html', context)


@moderator_required
@require_POST
def save_questions(request, pk):
    """Сохраняет весь список вопросов (как в конструкторе живых уроков)."""
    event = get_object_or_404(Event, pk=pk)
    try:
        payload = json.loads(request.body)
        questions = payload.get('questions', [])
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'ok': False, 'error': 'Некорректные данные'}, status=400)

    if not isinstance(questions, list) or len(questions) > 200:
        return JsonResponse({'ok': False, 'error': 'Некорректные данные'}, status=400)

    def to_int(value, default, lo, hi):
        try:
            return max(lo, min(hi, int(value)))
        except (TypeError, ValueError):
            return default

    objs = []
    skipped_no_correct = 0
    for i, q in enumerate(questions):
        if not isinstance(q, dict):
            continue
        text = str(q.get('text') or '').strip()[:1000]
        raw_options = q.get('options') or []
        if not isinstance(raw_options, list):
            continue
        options = [
            {'text': str(o.get('text') or '').strip()[:300], 'is_correct': bool(o.get('is_correct'))}
            for o in raw_options[:4]
            if isinstance(o, dict) and str(o.get('text') or '').strip()
        ]
        if not text or len(options) < 2:
            continue
        # У вопроса обязан быть правильный ответ, иначе баллы не получит никто
        if not any(o['is_correct'] for o in options):
            skipped_no_correct += 1
            continue
        objs.append(EventQuestion(
            event=event,
            text=text,
            options=options,
            time_limit=to_int(q.get('time_limit'), 20, 5, 120),
            points=to_int(q.get('points'), 1000, 100, 5000),
            order=i,
        ))
    event.questions.all().delete()
    EventQuestion.objects.bulk_create(objs)
    resp = {'ok': True, 'saved': len(objs)}
    if skipped_no_correct:
        resp['warning'] = f'Пропущено вопросов без правильного ответа: {skipped_no_correct}'
    return JsonResponse(resp)


# ==================== МОДЕРАТОР: ПРОВЕДЕНИЕ ====================

@moderator_required
def event_host(request, pk):
    """Комната ведущего (модератора)."""
    event = get_object_or_404(Event, pk=pk)
    questions = [
        {
            'id': q.pk, 'text': q.text, 'options': q.options,
            'time_limit': q.time_limit, 'points': q.points,
        }
        for q in event.questions.all()
    ]
    context = {
        'event': event,
        'questions_json': json.dumps(questions, ensure_ascii=False),
        'active_section': 'events',
    }
    return render(request, 'moderator/events/event_host.html', context)
    
