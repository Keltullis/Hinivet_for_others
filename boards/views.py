"""boards/views.py — HTTP-часть интерактивных досок.

Преподаватель: список досок по курсам, создание, управление (ключ, права,
закрытие), загрузка картинок. Студент: список открытых досок курса, вход по
ключу, сама доска. Все «командные» действия — POST с CSRF; изменения состояния
рассылаются подключённым клиентам через channel layer (см. realtime.py).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Count
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from students.models import CourseEnrollment
from teachers.models import Course

from . import access as acl
from . import realtime
from .images import ImageError, store_image
from .models import Board, BoardElement, BoardImage, BoardParticipant, generate_access_key

KEY_ATTEMPTS_LIMIT = 8
KEY_ATTEMPTS_WINDOW = 10 * 60


def _teacher_board_or_404(request, board_id):
    return get_object_or_404(Board.objects.select_related('course'), pk=board_id, teacher=request.user)


def _wants_json(request):
    return request.headers.get('x-requested-with') == 'XMLHttpRequest' or \
        'application/json' in request.headers.get('accept', '')


# ============================================================================
# ПРЕПОДАВАТЕЛЬ
# ============================================================================

@login_required
def teacher_boards(request):
    courses = Course.objects.filter(teacher=request.user).order_by('title')
    boards = (
        Board.objects.filter(teacher=request.user)
        .select_related('course')
        .annotate(elements_count=Count('elements', distinct=True))
        .order_by('status', '-created_at')
    )

    open_boards, closed_boards = [], []
    for board in boards:
        board.online_count = acl.presence_count(board.pk) if board.is_open else 0
        (open_boards if board.is_open else closed_boards).append(board)

    context = {
        'courses': courses,
        'open_boards': open_boards,
        'closed_boards': closed_boards[:30],
        'selected_course_id': request.GET.get('course', ''),
    }
    return render(request, 'boards/teacher_boards.html', context)


@login_required
@require_POST
def board_create(request):
    course = get_object_or_404(Course, pk=request.POST.get('course'), teacher=request.user)
    title = (request.POST.get('title') or '').strip()[:120] or f'Доска — {timezone.localtime():%d.%m %H:%M}'

    board = Board(
        course=course,
        teacher=request.user,
        title=title,
        students_can_edit=request.POST.get('students_can_edit') == 'on',
    )
    if request.POST.get('require_key') == 'on':
        board.access_key = generate_access_key()
        board.key_version = 1
    board.save()

    messages.success(request, f'Доска «{board.title}» создана.')
    return redirect('boards:board', board_id=board.pk)


@login_required
@require_POST
def board_toggle_edit(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    board.students_can_edit = not board.students_can_edit
    board.save(update_fields=['students_can_edit', 'updated_at'])
    realtime.broadcast(board, {'t': 'settings', 'students_can_edit': board.students_can_edit})
    return JsonResponse({'ok': True, 'students_can_edit': board.students_can_edit})


@login_required
@require_POST
def board_set_key(request, board_id):
    """Установить новый ключ (или сменить существующий). Все текущие
    студенты теряют доступ и должны ввести новый ключ."""
    board = _teacher_board_or_404(request, board_id)
    board.set_new_key()
    realtime.broadcast(board, {'t': 'key_rotated', 'key_version': board.key_version})
    return JsonResponse({'ok': True, 'access_key': board.access_key, 'requires_key': True})


@login_required
@require_POST
def board_remove_key(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    board.remove_key()
    realtime.broadcast(board, {'t': 'key_removed'})
    return JsonResponse({'ok': True, 'access_key': '', 'requires_key': False})


@login_required
@require_POST
def board_clear(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    BoardElement.objects.filter(board=board).delete()
    realtime.broadcast(board, {'t': 'clear', 'by': request.user.id})
    return JsonResponse({'ok': True})


@login_required
@require_POST
def board_close(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    if board.is_open:
        board.close()
        realtime.broadcast(board, {'t': 'closed'})
    if _wants_json(request):
        return JsonResponse({'ok': True, 'status': board.status})
    messages.info(request, f'Доска «{board.title}» закрыта.')
    return redirect('boards:teacher_boards')


@login_required
@require_POST
def board_reopen(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    if not board.is_open:
        board.reopen()
    messages.success(request, f'Доска «{board.title}» снова открыта.')
    return redirect('boards:board', board_id=board.pk)


@login_required
@require_POST
def board_delete(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    if board.is_open:
        realtime.broadcast(board, {'t': 'closed'})
    for image in board.images.all():
        image.file.delete(save=False)
    title = board.title
    board.delete()
    messages.success(request, f'Доска «{title}» удалена.')
    return redirect('boards:teacher_boards')


@login_required
@require_POST
def board_rename(request, board_id):
    board = _teacher_board_or_404(request, board_id)
    title = (request.POST.get('title') or '').strip()[:120]
    if not title:
        return JsonResponse({'ok': False, 'error': 'Пустое название'}, status=400)
    board.title = title
    board.save(update_fields=['title', 'updated_at'])
    realtime.broadcast(board, {'t': 'renamed', 'title': title})
    return JsonResponse({'ok': True, 'title': title})


# ============================================================================
# СТУДЕНТ
# ============================================================================

@login_required
@require_GET
def course_active_boards(request, course_id):
    """JSON: открытые доски курса для записанного студента (для панели в course_learn)."""
    enrolled = CourseEnrollment.objects.filter(student=request.user, course_id=course_id).exists()
    if not enrolled:
        return JsonResponse({'boards': []})

    boards = Board.objects.filter(course_id=course_id, status=Board.STATUS_OPEN).order_by('-created_at')
    admitted_versions = dict(
        BoardParticipant.objects.filter(board__in=boards, user=request.user)
        .values_list('board_id', 'key_version')
    )

    payload = []
    for board in boards:
        admitted = (not board.requires_key) or admitted_versions.get(board.pk) == board.key_version
        payload.append({
            'id': str(board.pk),
            'title': board.title,
            'requires_key': board.requires_key,
            'admitted': admitted,
            'online': acl.presence_count(board.pk),
            'can_edit': board.students_can_edit,
            'url': reverse('boards:board', kwargs={'board_id': board.pk}),
        })
    return JsonResponse({'boards': payload})


@login_required
@require_POST
def board_join(request, board_id):
    """Вход студента на доску. Если нужен ключ — проверяем с rate-limit."""
    board = get_object_or_404(Board, pk=board_id)

    if not acl.student_can_see_board(request.user, board):
        raise Http404

    if board.requires_key and not acl.is_admitted(request.user, board):
        attempts_key = f'boards:keytries:{board.pk}:{request.user.pk}'
        attempts = cache.get(attempts_key, 0)
        if attempts >= KEY_ATTEMPTS_LIMIT:
            return JsonResponse({'ok': False, 'error': 'Слишком много попыток. Подождите 10 минут.'}, status=429)

        key = (request.POST.get('key') or '')
        if not board.check_key(key):
            cache.set(attempts_key, attempts + 1, KEY_ATTEMPTS_WINDOW)
            return JsonResponse({'ok': False, 'error': 'Неверный ключ доступа.'}, status=403)

        cache.delete(attempts_key)
        acl.admit(request.user, board)

    return JsonResponse({'ok': True, 'url': reverse('boards:board', kwargs={'board_id': board.pk})})


# ============================================================================
# ОБЩЕЕ: страница доски, картинки
# ============================================================================

@login_required
def board_page(request, board_id):
    board = get_object_or_404(Board.objects.select_related('course'), pk=board_id)
    access = acl.resolve_access(request.user, board)

    if access is None:
        if acl.student_can_see_board(request.user, board):
            # Записан на курс, но не введён ключ — на страницу курса, там панель досок с формой ключа
            messages.warning(request, f'Для входа на доску «{board.title}» нужен ключ доступа от преподавателя.')
            return redirect('students:course_learn', pk=board.course_id)
        raise Http404

    if access.is_teacher:
        back_url = reverse('boards:teacher_boards')
    else:
        back_url = reverse('students:course_learn', kwargs={'pk': board.course_id})

    config = {
        'boardId': str(board.pk),
        'title': board.title,
        'role': access.role,
        'canEdit': access.can_edit,
        'isOpen': board.is_open,
        'studentsCanEdit': board.students_can_edit,
        'requiresKey': board.requires_key,
        'accessKey': board.access_key if access.is_teacher else '',
        'me': {'id': request.user.id, 'name': acl.display_name(request.user)},
        'wsPath': f'/ws/boards/{board.pk}/',
        'urls': {
            'upload': reverse('boards:image_upload', kwargs={'board_id': board.pk}),
            'image': reverse('boards:image', kwargs={'board_id': board.pk, 'image_id': '00000000-0000-0000-0000-000000000000'}),
            'toggleEdit': reverse('boards:toggle_edit', kwargs={'board_id': board.pk}),
            'setKey': reverse('boards:set_key', kwargs={'board_id': board.pk}),
            'removeKey': reverse('boards:remove_key', kwargs={'board_id': board.pk}),
            'clear': reverse('boards:clear', kwargs={'board_id': board.pk}),
            'close': reverse('boards:close', kwargs={'board_id': board.pk}),
            'rename': reverse('boards:rename', kwargs={'board_id': board.pk}),
            'back': back_url,
        },
    }

    context = {
        'board': board,
        'access': access,
        'config': config,
        'back_url': back_url,
    }
    return render(request, 'boards/board.html', context)


@login_required
@require_POST
def image_upload(request, board_id):
    board = get_object_or_404(Board, pk=board_id)
    access = acl.resolve_access(request.user, board)
    if access is None:
        raise Http404
    if not access.can_edit or not board.is_open:
        return JsonResponse({'ok': False, 'error': 'Редактирование запрещено.'}, status=403)

    uploaded = request.FILES.get('file')
    if uploaded is None:
        return JsonResponse({'ok': False, 'error': 'Файл не получен.'}, status=400)

    try:
        image = store_image(board, request.user, uploaded)
    except ImageError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    return JsonResponse({
        'ok': True,
        'id': str(image.pk),
        'url': reverse('boards:image', kwargs={'board_id': board.pk, 'image_id': image.pk}),
        'width': image.width,
        'height': image.height,
    })


@login_required
@require_GET
def image_serve(request, board_id, image_id):
    """Картинки отдаём только участникам доски — не через открытый MEDIA_URL."""
    board = get_object_or_404(Board, pk=board_id)
    if acl.resolve_access(request.user, board) is None:
        raise Http404
    image = get_object_or_404(BoardImage, pk=image_id, board=board)
    response = FileResponse(image.file.open('rb'), content_type='image/webp')
    response['Cache-Control'] = 'private, max-age=86400'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
