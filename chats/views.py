from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import GroupChatForm
from .models import (
    ChatMembership, ChatRoom, Message, SupportSettings, UserPresence,
)
from .utils import compress_image

User = get_user_model()

MAX_CHAT_FILE_SIZE = 1024 * 1024 * 1024          # 20 МБ на один файл
MAX_FILES_PER_MESSAGE = 5                       # до 5 файлов в одной отправке
ALLOWED_IMAGE_EXT = {'jpg', 'jpeg', 'png', 'gif', 'webp'}
ALLOWED_FILE_EXT = ALLOWED_IMAGE_EXT | {
    'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
    'txt', 'zip', 'rar', 'mp3', 'mp4', 'm4a', 'wav', 'ogg', 'webm',
}


def teacher_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        user = request.user
        is_teacher = getattr(user, 'is_teacher', False)
        is_moderator = getattr(user, 'is_moderator', False) or user.is_superuser
        if not (is_teacher or is_moderator):
            raise PermissionDenied('Чаты доступны только преподавателям.')
        return view_func(request, *args, **kwargs)
    return wrapper


def _broadcast(room_id, payload):
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        async_to_sync(layer.group_send)(f'chat_{room_id}', payload)
    except Exception as e:
        print(f'⚠️ channel_layer error: {e}')


def _message_payload(msg):
    sender = msg.sender
    room = msg.room

    is_support_reply = room.is_support and (
        getattr(sender, 'is_moderator', False) or sender.is_superuser
    )

    if is_support_reply:
        sender_name = 'Тех. поддержка'
        avatar_url = ''
        try:
            avatar_url = SupportSettings.load().avatar_url
        except Exception:
            pass
    else:
        sender_name = sender.get_full_name() or sender.username
        avatar_url = ''
        if getattr(sender, 'avatar', None):
            try:
                avatar_url = sender.avatar.url
            except ValueError:
                avatar_url = ''

    file_url = ''
    file_name = ''
    file_size = ''
    if msg.file:
        try:
            file_url = msg.file.url
            file_name = msg.file_name()
            file_size = msg.file_size_display()
        except (ValueError, OSError):
            pass

    return {
        'message_id': msg.pk,
        'content': msg.content,
        'message_type': msg.message_type,
        'file_url': file_url,
        'file_name': file_name,
        'file_size': file_size,
        'sender_id': sender.pk,
        'sender_name': sender_name,
        'sender_avatar': avatar_url,
        'created_at': timezone.localtime(msg.created_at).strftime('%H:%M'),
        'is_edited': msg.is_edited,
        'is_deleted': msg.is_deleted,
    }


@teacher_required
def chat_list(request):
    UserPresence.touch(request.user)

    support_room, _ = ChatRoom.get_or_create_support(request.user)
    support_settings = SupportSettings.load()

    rooms = (
        ChatRoom.objects.filter(participants=request.user, is_support=False)
        .prefetch_related('participants')
        .order_by('-updated_at')
    )

    rooms_data = [{
        'room': room,
        'display_name': room.get_display_name(request.user),
        'other': room.get_other_participant(request.user),
        'last_message': room.last_message,
        'unread': room.unread_count(request.user),
    } for room in rooms]

    search = request.GET.get('q', '').strip()
    teachers = User.objects.filter(is_teacher=True).exclude(pk=request.user.pk)
    if search:
        teachers = teachers.filter(
            Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(username__icontains=search)
        )

    online_ids = UserPresence.online_ids(teachers.values_list('pk', flat=True))

    return render(request, 'chats/chat_list.html', {
        'rooms_data': rooms_data,
        'teachers': teachers,
        'search': search,
        'online_ids': online_ids,
        'support_room': support_room,
        'support_last_message': support_room.last_message,
        'support_unread': support_room.unread_count(request.user),
        'support_online': support_settings.is_online,
        'support_avatar': support_settings.avatar_url,
    })


@teacher_required
@require_POST
def start_direct(request, teacher_id):
    other = get_object_or_404(User, pk=teacher_id, is_teacher=True)
    if other == request.user:
        return redirect('chats:chat_list')
    room, _ = ChatRoom.get_or_create_direct(request.user, other)
    return redirect('chats:chat_room', room_id=room.pk)


@teacher_required
def group_create(request):
    if request.method == 'POST':
        form = GroupChatForm(request.POST, user=request.user)
        if form.is_valid():
            room = ChatRoom.objects.create(
                name=form.cleaned_data['name'],
                is_group=True,
                created_by=request.user,
            )
            ChatMembership.objects.create(room=room, user=request.user, is_admin=True)
            for teacher in form.cleaned_data['participants']:
                ChatMembership.objects.create(room=room, user=teacher)
            messages.success(request, f'Групповой чат «{room.name}» создан.')
            return redirect('chats:chat_room', room_id=room.pk)
    else:
        form = GroupChatForm(user=request.user)
    return render(request, 'chats/group_create.html', {'form': form})


@teacher_required
def chat_room(request, room_id):
    room = get_object_or_404(
        ChatRoom.objects.prefetch_related('participants'),
        pk=room_id,
        participants=request.user,
    )

    UserPresence.touch(request.user)

    chat_messages = list(
        room.messages.select_related('sender').order_by('created_at')[:300]
    )

    room.memberships.filter(user=request.user).update(last_read_at=timezone.now())
    membership = room.memberships.filter(user=request.user).first()

    available_teachers = User.objects.none()
    if room.is_group:
        available_teachers = (
            User.objects.filter(is_teacher=True)
            .exclude(pk__in=room.participants.values_list('pk', flat=True))
            .order_by('first_name', 'last_name', 'username')
        )

    support_settings = SupportSettings.load() if room.is_support else None
    other = room.get_other_participant(request.user)

    other_online = False
    participants_online = {}
    if room.is_group:
        pids = list(room.participants.values_list('pk', flat=True))
        online_set = UserPresence.online_ids(pids)
        participants_online = {pid: (pid in online_set) for pid in pids}
    elif other:
        other_online = UserPresence.is_online(other)

    return render(request, 'chats/chat_room.html', {
        'room': room,
        'display_name': room.get_display_name(request.user),
        'chat_messages': chat_messages,
        'is_admin': bool(membership and membership.is_admin),
        'other': other,
        'other_online': other_online,
        'participants_online': participants_online,
        'available_teachers': available_teachers,
        'support_online': support_settings.is_online if support_settings else False,
        'support_avatar': support_settings.avatar_url if support_settings else '',
        'max_files_per_message': MAX_FILES_PER_MESSAGE,
    })


@teacher_required
def support_status(request):
    support_settings = SupportSettings.load()
    return JsonResponse({'online': support_settings.is_online})


@teacher_required
@require_POST
def group_add_participants(request, room_id):
    room = get_object_or_404(ChatRoom, pk=room_id, is_group=True, participants=request.user)
    membership = room.memberships.filter(user=request.user).first()
    if not membership or not membership.is_admin:
        raise PermissionDenied('Добавлять участников может только администратор группы.')

    ids = request.POST.getlist('teachers')
    added = 0
    for teacher in User.objects.filter(pk__in=ids, is_teacher=True):
        _obj, created = ChatMembership.objects.get_or_create(room=room, user=teacher)
        if created:
            added += 1
    if added:
        messages.success(request, f'Добавлено участников: {added}.')
    return redirect('chats:chat_room', room_id=room.pk)


@teacher_required
@require_POST
def leave_room(request, room_id):
    room = get_object_or_404(
        ChatRoom, pk=room_id, is_group=True, is_support=False, participants=request.user
    )
    room.memberships.filter(user=request.user).delete()
    messages.info(request, f'Вы покинули чат «{room.name}».')
    if not room.memberships.exists():
        room.delete()
    return redirect('chats:chat_list')


# ---------- Загрузка одного файла (вызывается по одному на каждый файл) ----------

@teacher_required
@require_POST
def message_upload(request, room_id):
    """Принимает ОДИН файл, создаёт сообщение, broadcast в WS."""
    room = get_object_or_404(ChatRoom, pk=room_id, participants=request.user)

    f = request.FILES.get('file')
    if not f:
        return JsonResponse({'error': 'Файл не выбран'}, status=400)
    if f.size > MAX_CHAT_FILE_SIZE:
        return JsonResponse({'error': f'{f.name}: больше 20 МБ'}, status=400)

    ext = f.name.rsplit('.', 1)[-1].lower() if '.' in f.name else ''
    if ext not in ALLOWED_FILE_EXT:
        return JsonResponse({'error': f'{f.name}: недопустимый тип'}, status=400)

    mtype = Message.TYPE_IMAGE if ext in ALLOWED_IMAGE_EXT else Message.TYPE_FILE

    file_obj = f
    if mtype == Message.TYPE_IMAGE:
        compressed = compress_image(f)
        if compressed is not None:
            file_obj = compressed

    msg = Message.objects.create(
        room=room, sender=request.user,
        content='', file=file_obj, message_type=mtype,
    )
    room.save(update_fields=['updated_at'])
    room.memberships.filter(user=request.user).update(last_read_at=timezone.now())

    payload = _message_payload(msg)
    _broadcast(room.pk, {'type': 'chat_message', **payload})

    return JsonResponse({'success': True, 'message_id': msg.pk})


# ---------- Редактирование / удаление ----------

@teacher_required
@require_POST
def message_edit(request, message_id):
    msg = get_object_or_404(Message.objects.select_related('room'), pk=message_id)
    room = msg.room

    if not room.participants.filter(pk=request.user.pk).exists():
        raise PermissionDenied()
    if msg.sender_id != request.user.pk:
        return JsonResponse({'error': 'Можно редактировать только свои сообщения'}, status=403)
    if msg.is_deleted or msg.message_type != Message.TYPE_TEXT:
        return JsonResponse({'error': 'Это сообщение нельзя редактировать'}, status=400)

    new_content = (request.POST.get('content') or '').strip()
    if not new_content or len(new_content) > 5000:
        return JsonResponse({'error': 'Пустое или слишком длинное сообщение'}, status=400)

    msg.content = new_content
    msg.edited_at = timezone.now()
    msg.save(update_fields=['content', 'edited_at'])

    _broadcast(room.pk, {
        'type': 'chat_message_edited',
        'message_id': msg.pk,
        'content': msg.content,
        'edited_at': timezone.localtime(msg.edited_at).strftime('%H:%M'),
    })
    return JsonResponse({'success': True})


@teacher_required
@require_POST
def message_delete(request, message_id):
    msg = get_object_or_404(Message.objects.select_related('room'), pk=message_id)
    room = msg.room

    if not room.participants.filter(pk=request.user.pk).exists():
        raise PermissionDenied()
    if msg.sender_id != request.user.pk:
        return JsonResponse({'error': 'Можно удалять только свои сообщения'}, status=403)

    msg.is_deleted = True
    msg.content = ''
    if msg.file:
        try:
            msg.file.delete(save=False)
        except Exception:
            pass
        msg.file = None
    msg.save(update_fields=['is_deleted', 'content', 'file'])

    _broadcast(room.pk, {
        'type': 'chat_message_deleted',
        'message_id': msg.pk,
    })
    return JsonResponse({'success': True})