"""boards/access.py — единая точка проверки прав на доску.

Используется и HTTP-view, и WebSocket-consumer, чтобы правила не расходились.
"""

from dataclasses import dataclass

from django.core.cache import cache
from django.utils import timezone

from students.models import CourseEnrollment

from .models import Board, BoardParticipant

ROLE_TEACHER = 'teacher'
ROLE_STUDENT = 'student'

PRESENCE_TTL = 90          # секунд без heartbeat — считаем ушедшим
PRESENCE_CACHE_TTL = 60 * 60 * 6


@dataclass
class Access:
    role: str
    can_edit: bool

    @property
    def is_teacher(self):
        return self.role == ROLE_TEACHER


def resolve_access(user, board):
    """Вернуть Access или None, если пользователю на доску нельзя.

    Преподаватель-владелец: всегда, даже на закрытую доску (посмотреть/скачать).
    Студент: записан на курс + доска открыта + ключ (если он есть) подтверждён
    по текущей версии.
    """
    if user is None or not user.is_authenticated:
        return None

    if board.teacher_id == user.id:
        return Access(role=ROLE_TEACHER, can_edit=True)

    if not board.is_open:
        return None

    if not CourseEnrollment.objects.filter(student=user, course_id=board.course_id).exists():
        return None

    if board.requires_key:
        admitted = BoardParticipant.objects.filter(
            board=board, user=user, key_version=board.key_version,
        ).exists()
        if not admitted:
            return None

    return Access(role=ROLE_STUDENT, can_edit=board.students_can_edit)


def student_can_see_board(user, board):
    """Виден ли студенту сам факт существования открытой доски (для списка на курсе)."""
    return board.is_open and CourseEnrollment.objects.filter(
        student=user, course_id=board.course_id,
    ).exists()


def is_admitted(user, board):
    if not board.requires_key:
        return True
    return BoardParticipant.objects.filter(
        board=board, user=user, key_version=board.key_version,
    ).exists()


def admit(user, board):
    participant, _ = BoardParticipant.objects.update_or_create(
        board=board, user=user,
        defaults={'key_version': board.key_version},
    )
    return participant


# ---------------------------------------------------------------------------
# Присутствие (кто сейчас на доске). Хранится в кэше: с Redis в проде работает
# между воркерами, с LocMem — в рамках одного процесса (как и InMemoryChannelLayer).
# ---------------------------------------------------------------------------

def _presence_key(board_id):
    return f'boards:presence:{board_id}'


def _prune(entries):
    now = timezone.now().timestamp()
    return {uid: e for uid, e in entries.items() if now - e.get('ts', 0) <= PRESENCE_TTL}


def presence_touch(board_id, user_id, name, role):
    key = _presence_key(board_id)
    entries = _prune(cache.get(key) or {})
    entries[str(user_id)] = {'name': name, 'role': role, 'ts': timezone.now().timestamp()}
    cache.set(key, entries, PRESENCE_CACHE_TTL)
    return presence_list_from(entries)


def presence_leave(board_id, user_id):
    key = _presence_key(board_id)
    entries = _prune(cache.get(key) or {})
    entries.pop(str(user_id), None)
    cache.set(key, entries, PRESENCE_CACHE_TTL)
    return presence_list_from(entries)


def presence_list(board_id):
    entries = _prune(cache.get(_presence_key(board_id)) or {})
    return presence_list_from(entries)


def presence_list_from(entries):
    users = [
        {'id': int(uid), 'name': e['name'], 'role': e['role']}
        for uid, e in entries.items()
    ]
    users.sort(key=lambda u: (u['role'] != ROLE_TEACHER, u['name'].lower()))
    return users


def presence_count(board_id):
    return len(_prune(cache.get(_presence_key(board_id)) or {}))


def display_name(user):
    full = f'{user.first_name} {user.last_name}'.strip()
    return full or user.username
