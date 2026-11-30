import json
from datetime import date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from .models import ScheduleEntry

User = get_user_model()

WEEKDAY_NAMES = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница']
MAX_WEEK_OFFSET = 26  # полгода вперёд/назад


def _week_days(offset: int):
    """Пн–Пт недели со сдвигом offset от текущей."""
    today = date.today()
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    return [monday + timedelta(days=i) for i in range(5)]


def _clamp_offset(raw) -> int:
    try:
        offset = int(raw)
    except (TypeError, ValueError):
        return 0
    return max(-MAX_WEEK_OFFSET, min(MAX_WEEK_OFFSET, offset))


def _build_week(days, entries):
    """Собирает данные по дням для шаблона."""
    today = date.today()
    by_day = {d: [] for d in days}
    for e in entries:
        if e.date in by_day:
            by_day[e.date].append(e)
    return [
        {
            'name': WEEKDAY_NAMES[i],
            'date': d,
            'is_today': d == today,
            'entries': by_day[d],
        }
        for i, d in enumerate(days)
    ]


# ============================================================
# Студент: просмотр расписания преподавателя
# ============================================================

@login_required
def schedule_view(request):
    """Страница расписания: выбор преподавателя + недельная сетка."""
    teacher = None
    teacher_id = request.GET.get('teacher')
    if teacher_id:
        try:
            teacher = User.objects.get(
                pk=int(teacher_id), is_teacher=True, is_active=True
            )
        except (User.DoesNotExist, ValueError, TypeError):
            teacher = None

    offset = _clamp_offset(request.GET.get('week'))
    days = _week_days(offset)
    week = []
    total_entries = 0

    if teacher:
        entries = ScheduleEntry.objects.filter(
            teacher=teacher, date__range=(days[0], days[-1])
        )
        week = _build_week(days, entries)
        total_entries = sum(len(d['entries']) for d in week)

    context = {
        'teacher': teacher,
        'week': week,
        'week_offset': offset,
        'week_start': days[0],
        'week_end': days[-1],
        'total_entries': total_entries,
        'active_page': 'schedule',
    }
    return render(request, 'schedule/schedule_view.html', context)


@login_required
@require_GET
def api_teacher_search(request):
    """Живой поиск преподавателей для выпадающего списка."""
    q = (request.GET.get('q') or '').strip()
    if len(q) > 60:
        q = q[:60]

    teachers = User.objects.filter(is_teacher=True, is_active=True)
    if q:
        teachers = teachers.filter(
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
        )
    teachers = teachers.order_by('first_name', 'username')[:8]

    return JsonResponse({
        'results': [
            {
                'id': t.pk,
                'username': t.username,
                'name': (f'{t.first_name} {t.last_name}'.strip() or t.username),
            }
            for t in teachers
        ]
    })


# ============================================================
# Преподаватель: управление своим расписанием
# ============================================================

def _teacher_required(view):
    """Доступ только для активных преподавателей."""
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('users:login')
        if not getattr(request.user, 'is_teacher', False):
            return redirect('schedule:view')
        return view(request, *args, **kwargs)
    wrapper.__name__ = view.__name__
    return wrapper


@_teacher_required
def my_schedule(request):
    """Страница управления своим расписанием (для преподавателя)."""
    offset = _clamp_offset(request.GET.get('week'))
    days = _week_days(offset)
    entries = ScheduleEntry.objects.filter(
        teacher=request.user, date__range=(days[0], days[-1])
    )
    week = _build_week(days, entries)

    context = {
        'week': week,
        'week_offset': offset,
        'week_start': days[0],
        'week_end': days[-1],
        'entry_types': ScheduleEntry.TYPE_CHOICES,
        'active_page': 'schedule',
    }
    return render(request, 'schedule/my_schedule.html', context)


def _validate_entry_payload(data):
    """Валидация данных занятия. Возвращает (cleaned, error)."""
    title = (data.get('title') or '').strip()
    if not title:
        return None, 'Укажите название занятия.'
    if len(title) > 120:
        return None, 'Название слишком длинное (максимум 120 символов).'

    description = (data.get('description') or '').strip()
    if len(description) > 500:
        return None, 'Описание слишком длинное (максимум 500 символов).'

    entry_type = data.get('entry_type') or 'lesson'
    valid_types = {value for value, _ in ScheduleEntry.TYPE_CHOICES}
    if entry_type not in valid_types:
        return None, 'Недопустимый тип занятия.'

    try:
        entry_date = datetime.strptime(str(data.get('date')), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None, 'Некорректная дата.'

    try:
        start = datetime.strptime(str(data.get('start_time')), '%H:%M').time()
        end = datetime.strptime(str(data.get('end_time')), '%H:%M').time()
    except (ValueError, TypeError):
        return None, 'Некорректное время.'
    if end <= start:
        return None, 'Время окончания должно быть позже времени начала.'

    link = (data.get('link') or '').strip()
    if link:
        if len(link) > 500:
            return None, 'Ссылка слишком длинная.'
        lowered = link.lower()
        if not (lowered.startswith('https://') or lowered.startswith('http://')):
            return None, 'Ссылка должна начинаться с http:// или https://'
        if lowered.startswith('javascript:'):
            return None, 'Недопустимая ссылка.'

    return {
        'title': title,
        'description': description,
        'entry_type': entry_type,
        'date': entry_date,
        'start_time': start,
        'end_time': end,
        'is_online': bool(data.get('is_online')),
        'link': link,
    }, None


@_teacher_required
@require_POST
def entry_create(request):
    """Создание занятия (AJAX JSON)."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'success': False, 'error': 'Некорректный запрос.'}, status=400)

    cleaned, error = _validate_entry_payload(data)
    if error:
        return JsonResponse({'success': False, 'error': error}, status=400)

    # Ограничение на количество занятий в день (защита от спама)
    day_count = ScheduleEntry.objects.filter(
        teacher=request.user, date=cleaned['date']
    ).count()
    if day_count >= 20:
        return JsonResponse(
            {'success': False, 'error': 'Слишком много занятий в этот день.'},
            status=400,
        )

    entry = ScheduleEntry.objects.create(teacher=request.user, **cleaned)
    return JsonResponse({'success': True, 'id': entry.pk})


@_teacher_required
@require_POST
def entry_update(request, pk):
    """Редактирование занятия (AJAX JSON). Только своё."""
    entry = get_object_or_404(ScheduleEntry, pk=pk, teacher=request.user)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'success': False, 'error': 'Некорректный запрос.'}, status=400)

    cleaned, error = _validate_entry_payload(data)
    if error:
        return JsonResponse({'success': False, 'error': error}, status=400)

    for field, value in cleaned.items():
        setattr(entry, field, value)
    entry.save()
    return JsonResponse({'success': True})


@_teacher_required
@require_POST
def entry_delete(request, pk):
    """Удаление занятия. Только своё."""
    entry = get_object_or_404(ScheduleEntry, pk=pk, teacher=request.user)
    entry.delete()
    return JsonResponse({'success': True})
