import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.utils import timezone


class ChatConsumer(AsyncWebsocketConsumer):
    """WebSocket-консьюмер чата преподавателей и тех. поддержки."""

    async def connect(self):
        self.room_id = self.scope['url_route']['kwargs']['room_id']
        self.room_group_name = f'chat_{self.room_id}'
        self.user = self.scope['user']

        if not self.user.is_authenticated:
            await self.close()
            return

        allowed = await self.check_access()
        if not allowed:
            await self.close()
            return

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

        await self.touch_presence()

    async def disconnect(self, close_code):
        if hasattr(self, 'room_group_name'):
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
        except (json.JSONDecodeError, TypeError):
            return

        msg_type = data.get('type', 'message')

        if msg_type == 'message':
            content = (data.get('content') or '').strip()
            if not content or len(content) > 5000:
                return

            message = await self.save_message(content)
            await self.channel_layer.group_send(
                self.room_group_name,
                {'type': 'chat_message', **message},
            )

        elif msg_type == 'typing':
            await self.touch_presence()
            sender_name = (self.user.get_full_name() or self.user.username or 'Собеседник').strip()
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'chat_typing',
                    'sender_id': self.user.id,
                    'sender_name': sender_name or 'Собеседник',
                    'is_typing': bool(data.get('is_typing')),
                },
            )

        elif msg_type == 'read':
            await self.mark_read()
            await self.channel_layer.group_send(
                self.room_group_name,
                {'type': 'chat_read', 'sender_id': self.user.id},
            )

        elif msg_type == 'ping':
            await self.touch_presence()

    # ---- Обработчики событий группы ----

    async def chat_message(self, event):
        await self.send(text_data=json.dumps({
            'type': 'message',
            'message_id': event.get('message_id'),
            'content': event.get('content', ''),
            'message_type': event.get('message_type', 'text'),
            'file_url': event.get('file_url', ''),
            'file_name': event.get('file_name', ''),
            'file_size': event.get('file_size', ''),
            'sender_id': event.get('sender_id'),
            'sender_name': event.get('sender_name', ''),
            'sender_avatar': event.get('sender_avatar', ''),
            'created_at': event.get('created_at', ''),
            'is_edited': event.get('is_edited', False),
        }))

    async def chat_message_edited(self, event):
        await self.send(text_data=json.dumps({
            'type': 'message_edited',
            'message_id': event['message_id'],
            'content': event['content'],
            'edited_at': event['edited_at'],
        }))

    async def chat_message_deleted(self, event):
        await self.send(text_data=json.dumps({
            'type': 'message_deleted',
            'message_id': event['message_id'],
        }))

    async def chat_typing(self, event):
        if event['sender_id'] != self.user.id:
            await self.send(text_data=json.dumps({
                'type': 'typing',
                'sender_id': event['sender_id'],
                'sender_name': event['sender_name'],
                'is_typing': event['is_typing'],
            }))

    async def chat_read(self, event):
        if event['sender_id'] != self.user.id:
            await self.send(text_data=json.dumps({
                'type': 'read',
                'sender_id': event['sender_id'],
            }))

    # ---- Работа с БД ----

    @database_sync_to_async
    def check_access(self):
        from .models import ChatMembership, ChatRoom

        can_moderate = getattr(self.user, 'is_moderator', False) or self.user.is_superuser

        is_member = ChatMembership.objects.filter(
            room_id=self.room_id, user=self.user
        ).exists()

        if is_member:
            if self.user.is_teacher or can_moderate:
                return True
            return False

        if can_moderate:
            room = ChatRoom.objects.filter(pk=self.room_id, is_support=True).first()
            if room:
                ChatMembership.objects.get_or_create(room=room, user=self.user)
                return True

        return False

    @database_sync_to_async
    def save_message(self, content):
        from .models import ChatRoom, Message, SupportSettings, UserPresence

        room = ChatRoom.objects.get(pk=self.room_id)
        message = Message.objects.create(room=room, sender=self.user, content=content)
        room.save(update_fields=['updated_at'])
        room.memberships.filter(user=self.user).update(last_read_at=timezone.now())
        UserPresence.touch(self.user)

        can_moderate = getattr(self.user, 'is_moderator', False) or self.user.is_superuser

        if room.is_support and can_moderate:
            support = SupportSettings.load()
            SupportSettings.mark_moderator_seen()
            sender_name = 'Тех. поддержка'
            avatar_url = support.avatar_url
        else:
            sender_name = self.user.get_full_name() or self.user.username
            avatar_url = ''
            if getattr(self.user, 'avatar', None):
                try:
                    avatar_url = self.user.avatar.url
                except ValueError:
                    avatar_url = ''

        return {
            'message_id': message.id,
            'content': message.content,
            'message_type': 'text',
            'file_url': '',
            'file_name': '',
            'file_size': '',
            'sender_id': self.user.id,
            'sender_name': sender_name,
            'sender_avatar': avatar_url,
            'created_at': timezone.localtime(message.created_at).strftime('%H:%M'),
            'is_edited': False,
        }

    @database_sync_to_async
    def mark_read(self):
        from .models import ChatMembership
        ChatMembership.objects.filter(
            room_id=self.room_id, user=self.user
        ).update(last_read_at=timezone.now())

    @database_sync_to_async
    def touch_presence(self):
        from .models import UserPresence
        UserPresence.touch(self.user)