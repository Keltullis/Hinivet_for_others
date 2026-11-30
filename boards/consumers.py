"""boards/consumers.py — WebSocket доски.

Протокол (JSON, поле "t" — тип):

Клиент -> сервер
  add     {el}                 создать элемент (сохраняется)
  update  {el}                 заменить элемент целиком (сохраняется)
  delete  {ids:[...]}          удалить элементы (сохраняется)
  stroke  {id, pts, start,...} промежуточные точки штриха (только ретрансляция)
  drag    {ids, dx, dy}        предпросмотр перетаскивания (только ретрансляция)
  cursor  {x, y}               позиция курсора (только ретрансляция)
  ping                         heartbeat присутствия

Сервер -> клиент
  init      {elements, settings, me, users}
  add / update / delete / clear / stroke / drag / cursor  — как выше, плюс "by": user_id
  settings  {students_can_edit}
  presence  {users}
  renamed   {title}
  closed                       доска закрыта — клиент отключается
  kicked    {reason}           доступ отозван (сменился ключ)
  error     {code, msg}

Защита:
- доступ проверяется при подключении через access.resolve_access (те же
  правила, что у HTTP), права на редактирование — на КАЖДОЙ операции;
- все данные проходят schemas.validate_*; сырые данные не сохраняются;
- студент меняет/удаляет только СВОИ элементы, очистка доски — только учитель;
- лимиты: размер сообщения, частота сообщений (token bucket), число элементов.
"""

import json
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db import IntegrityError, transaction
from django.db.models import Max

from . import access as acl
from . import schemas
from .models import Board, BoardElement, BoardImage

MAX_MESSAGE_BYTES = 256 * 1024

# Token bucket: (ёмкость, пополнение в секунду)
LIMIT_PERSIST = (30, 15.0)      # add / update / delete
LIMIT_EPHEMERAL = (120, 60.0)   # cursor / stroke / drag


class TokenBucket:
    def __init__(self, capacity, refill_per_sec):
        self.capacity = capacity
        self.refill = refill_per_sec
        self.tokens = float(capacity)
        self.updated = time.monotonic()

    def take(self):
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.refill)
        self.updated = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


class BoardConsumer(AsyncWebsocketConsumer):

    # ------------------------------------------------------------------ connect
    async def connect(self):
        self.user = self.scope.get('user')
        board_id = self.scope['url_route']['kwargs']['board_id']

        if self.user is None or not self.user.is_authenticated:
            await self.close(code=4001)
            return

        state = await self._load_board_and_access(board_id)
        if state is None:
            await self.close(code=4003)
            return

        self.board, self.access = state
        self.group = self.board.group_name
        self.students_can_edit = self.board.students_can_edit
        self.bucket_persist = TokenBucket(*LIMIT_PERSIST)
        self.bucket_ephemeral = TokenBucket(*LIMIT_EPHEMERAL)
        self.display_name = acl.display_name(self.user)
        self.joined_group = False

        await self.channel_layer.group_add(self.group, self.channel_name)
        self.joined_group = True
        await self.accept()

        elements = await self._load_elements()
        users = await self._presence_touch()

        await self._send({
            't': 'init',
            'elements': elements,
            'settings': {
                'students_can_edit': self.students_can_edit,
                'title': self.board.title,
                'is_open': self.board.is_open,
            },
            'me': {'id': self.user.id, 'name': self.display_name, 'role': self.access.role,
                   'can_edit': self.can_edit},
            'users': users,
        })
        await self._group({'t': 'presence', 'users': users})

    async def disconnect(self, code):
        if getattr(self, 'joined_group', False):
            await self.channel_layer.group_discard(self.group, self.channel_name)
            users = await self._presence_leave()
            await self._group({'t': 'presence', 'users': users})

    # ------------------------------------------------------------------ receive
    async def receive(self, text_data=None, bytes_data=None):
        if bytes_data is not None or text_data is None:
            return
        if len(text_data) > MAX_MESSAGE_BYTES:
            await self._error('too_large', 'Сообщение слишком большое')
            return
        try:
            msg = json.loads(text_data)
        except ValueError:
            await self._error('bad_json', 'Некорректный JSON')
            return
        if not isinstance(msg, dict):
            return

        kind = msg.get('t')
        if kind == 'ping':
            users = await self._presence_touch()
            await self._send({'t': 'pong', 'users': users})
            return

        if kind in ('cursor', 'stroke', 'drag'):
            if not self.bucket_ephemeral.take():
                return  # молча отбрасываем: это только предпросмотр
            await self._handle_ephemeral(kind, msg)
            return

        if kind in ('add', 'update', 'delete'):
            if not self.bucket_persist.take():
                await self._error('rate_limited', 'Слишком много действий, подождите секунду')
                return
            if not self.can_edit:
                await self._error('forbidden', 'Редактирование отключено')
                return
            if not self.board.is_open:
                await self._error('closed', 'Доска закрыта')
                return
            handler = getattr(self, f'_op_{kind}')
            try:
                await handler(msg)
            except schemas.ValidationError as exc:
                await self._error('invalid', f'Отклонено сервером: {exc}')
            return

    # ------------------------------------------------------------------ helpers
    @property
    def can_edit(self):
        if self.access.is_teacher:
            return True
        return self.students_can_edit

    async def _send(self, payload):
        await self.send(text_data=json.dumps(payload, ensure_ascii=False))

    async def _group(self, payload):
        await self.channel_layer.group_send(self.group, {'type': 'board.event', 'payload': payload})

    async def _error(self, code, msg):
        await self._send({'t': 'error', 'code': code, 'msg': msg})

    # ------------------------------------------------------------------ ephemeral
    async def _handle_ephemeral(self, kind, msg):
        try:
            if kind == 'cursor':
                payload = {
                    't': 'cursor',
                    'x': schemas._num(msg.get('x', 0), -schemas.COORD_LIMIT, schemas.COORD_LIMIT, 'x'),
                    'y': schemas._num(msg.get('y', 0), -schemas.COORD_LIMIT, schemas.COORD_LIMIT, 'y'),
                }
            elif kind == 'stroke':
                if not self.can_edit:
                    return
                payload = schemas.validate_live_stroke(msg)
                payload['t'] = 'stroke'
            else:
                if not self.can_edit:
                    return
                payload = schemas.validate_drag(msg)
                payload['t'] = 'drag'
        except schemas.ValidationError:
            return
        payload['by'] = self.user.id
        payload['name'] = self.display_name
        await self._group(payload)

    # ------------------------------------------------------------------ persisted ops
    async def _op_add(self, msg):
        element_id = schemas.validate_element_id((msg.get('el') or {}).get('id'))
        result = await self._db_add(element_id, msg.get('el'))
        if result is None:
            await self._error('limit', 'На доске слишком много объектов')
            return
        await self._group({'t': 'add', 'el': result, 'by': self.user.id})

    async def _op_update(self, msg):
        element_id = schemas.validate_element_id((msg.get('el') or {}).get('id'))
        result = await self._db_update(element_id, msg.get('el'))
        if result == 'forbidden':
            await self._error('forbidden', 'Можно менять только свои объекты')
            return
        if result is None:
            return
        await self._group({'t': 'update', 'el': result, 'by': self.user.id})

    async def _op_delete(self, msg):
        ids = msg.get('ids')
        if not isinstance(ids, list) or not ids or len(ids) > schemas.MAX_DELETE_BATCH:
            raise schemas.ValidationError('ids')
        clean_ids = [schemas.validate_element_id(i) for i in ids]
        deleted = await self._db_delete(clean_ids)
        if deleted:
            await self._group({'t': 'delete', 'ids': deleted, 'by': self.user.id})
        elif len(clean_ids) and not self.access.is_teacher:
            await self._error('forbidden', 'Можно удалять только свои объекты')

    # ------------------------------------------------------------------ group events
    async def board_event(self, event):
        payload = event['payload']
        kind = payload.get('t')

        if kind == 'settings':
            self.students_can_edit = bool(payload.get('students_can_edit'))
            payload = dict(payload, can_edit=self.can_edit)

        elif kind == 'key_rotated':
            # Ключ сменился: студенты, вошедшие по старому, теряют доступ
            if not self.access.is_teacher:
                await self._send({'t': 'kicked', 'reason': 'Преподаватель сменил ключ доступа. Введите новый ключ.'})
                await self.close(code=4004)
                return
            return

        elif kind == 'key_removed':
            return  # Ничего не меняет для уже подключённых

        elif kind == 'closed':
            self.board.status = Board.STATUS_CLOSED
            await self._send(payload)
            if not self.access.is_teacher:
                await self.close(code=4005)
            return

        await self._send(payload)

    # ------------------------------------------------------------------ database
    @database_sync_to_async
    def _load_board_and_access(self, board_id):
        try:
            board = Board.objects.select_related('course').get(pk=board_id)
        except (Board.DoesNotExist, ValueError):
            return None
        access = acl.resolve_access(self.user, board)
        if access is None:
            return None
        return board, access

    @database_sync_to_async
    def _load_elements(self):
        return [
            el.to_client()
            for el in BoardElement.objects.filter(board=self.board).order_by('z_index', 'created_at')
        ]

    @database_sync_to_async
    def _presence_touch(self):
        return acl.presence_touch(self.board.pk, self.user.id, self.display_name, self.access.role)

    @database_sync_to_async
    def _presence_leave(self):
        return acl.presence_leave(self.board.pk, self.user.id)

    def _board_image_ids(self):
        return {str(i) for i in BoardImage.objects.filter(board=self.board).values_list('pk', flat=True)}

    @database_sync_to_async
    def _db_add(self, element_id, raw):
        image_ids = self._board_image_ids() if isinstance(raw, dict) and raw.get('kind') == 'image' else set()
        kind, data = schemas.validate_element(raw, image_ids=image_ids)

        if BoardElement.objects.filter(board=self.board).count() >= schemas.MAX_ELEMENTS_PER_BOARD:
            return None
        max_z = BoardElement.objects.filter(board=self.board).aggregate(m=Max('z_index'))['m'] or 0
        try:
            with transaction.atomic():  # savepoint: после IntegrityError соединение остаётся рабочим
                element = BoardElement.objects.create(
                    board=self.board, element_id=element_id, kind=kind, data=data,
                    z_index=max_z + 1, created_by=self.user,
                )
        except IntegrityError:
            # Повтор того же id (например, переотправка после reconnect) — обновляем свой элемент
            element = BoardElement.objects.get(board=self.board, element_id=element_id)
            if element.created_by_id != self.user.id and not self.access.is_teacher:
                raise schemas.ValidationError('duplicate id')
            element.kind, element.data = kind, data
            element.save(update_fields=['kind', 'data', 'updated_at'])
        return element.to_client()

    @database_sync_to_async
    def _db_update(self, element_id, raw):
        try:
            element = BoardElement.objects.get(board=self.board, element_id=element_id)
        except BoardElement.DoesNotExist:
            return None
        if not self.access.is_teacher and element.created_by_id != self.user.id:
            return 'forbidden'

        image_ids = self._board_image_ids() if element.kind == 'image' else set()
        raw = dict(raw or {})
        raw['kind'] = element.kind  # тип менять нельзя
        kind, data = schemas.validate_element(raw, image_ids=image_ids)
        if kind == 'image' and data['image'] != element.data.get('image'):
            raise schemas.ValidationError('image: cannot be replaced')

        element.data = data
        element.save(update_fields=['data', 'updated_at'])
        return element.to_client()

    @database_sync_to_async
    def _db_delete(self, ids):
        qs = BoardElement.objects.filter(board=self.board, element_id__in=ids)
        if not self.access.is_teacher:
            qs = qs.filter(created_by=self.user)
        deleted_ids = list(qs.values_list('element_id', flat=True))
        if deleted_ids:
            qs.delete()
        return deleted_ids
