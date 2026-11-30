"""WebSocket-консьюмер глобальных ивентов.

Одна группа на ивент: event_{id}. Ведущий — модератор, участники — любые
авторизованные пользователи. Протокол сообщений повторяет живые уроки
(question_start / answer_progress / question_reveal / quiz_leaderboard),
поэтому фронтенд-логика знакома и переиспользована.

Рассчитан на большое число участников: answer_progress шлётся
не чаще раза в секунду (троттлинг), полные списки участников не рассылаются.
"""

import asyncio
import json
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db import models
from django.utils import timezone

from .models import Event, EventAnswer, EventParticipant, EventQuestion, finalize_event_ranks

PROGRESS_THROTTLE = 1.0  # секунд между answer_progress


def _avatar_url(user):
    try:
        if getattr(user, 'avatar', None):
            return user.avatar.url
    except (ValueError, AttributeError):
        pass
    return None


def _display_name(user):
    full = (f'{user.first_name} {user.last_name}').strip()
    return full or user.username


class EventConsumer(AsyncWebsocketConsumer):
    # Троттлинг прогресса ответов на процесс: {event_id: last_sent_ts}
    _progress_ts = {}
    # Троттлинг lobby_update: {event_id: last_sent_ts} и отложенные досылки
    _lobby_ts = {}
    _lobby_flush_tasks = {}

    async def connect(self):
        self.user = self.scope['user']
        if not self.user.is_authenticated:
            await self.close()
            return
        self.event_id = int(self.scope['url_route']['kwargs']['event_id'])
        self.group = f'event_{self.event_id}'

        event = await self._get_event()
        if event is None:
            await self.close()
            return
        self.is_host = bool(self.user.is_superuser or getattr(self.user, 'is_moderator', False))
        # Черновик виден только модераторам — как и в HTTP-вью event_arena
        if event.status == Event.STATUS_DRAFT and not self.is_host:
            await self.close()
            return

        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        try:
            await self._send_state()
        except Exception as exc:  # noqa: BLE001 — не рвём сокет из-за ошибки состояния
            print(f'[events] _send_state error: {exc!r}')
            await self._error('Не удалось загрузить состояние ивента. Обновите страницу.')

    async def disconnect(self, code):
        await self.channel_layer.group_discard(self.group, self.channel_name)

    # ==================== Приём сообщений ====================

    async def receive(self, text_data=None, bytes_data=None):
        try:
            msg = json.loads(text_data)
        except (json.JSONDecodeError, TypeError):
            return
        action = msg.get('action')

        if action == 'join':
            await self._join()
        elif action == 'answer':
            await self._answer(msg)
        elif self.is_host:
            if action == 'start_event':
                await self._start_event()
            elif action == 'next_question':
                await self._next_question()
            elif action == 'reveal':
                await self._reveal()
            elif action == 'show_results':
                await self._show_results()
            elif action == 'end_event':
                await self._end_event()

    # ==================== Действия участника ====================

    async def _join(self):
        event = await self._get_event()
        if not event or not event.is_joinable:
            await self._error('Ивент недоступен для участия.')
            return
        await self._get_or_create_participant()
        count = await self._participants_count()
        await self.send(json.dumps({'type': 'joined', 'data': {'count': count}}))
        await self._broadcast_lobby(count)

    async def _broadcast_lobby(self, count):
        """
        Троттлинг lobby_update: при волне входов (сотни за секунду) не
        рассылаем O(N^2) сообщений — не чаще раза в секунду на процесс,
        с отложенной досылкой финального счётчика, чтобы последний вход
        в волне не оставил всех со старым числом.
        """
        now = time.monotonic()
        last = self._lobby_ts.get(self.event_id, 0)
        if now - last >= PROGRESS_THROTTLE:
            EventConsumer._lobby_ts[self.event_id] = now
            await self.channel_layer.group_send(
                self.group, {'type': 'ev.msg', 'payload': {'type': 'lobby_update', 'data': {'count': count}}},
            )
        elif self.event_id not in EventConsumer._lobby_flush_tasks:
            delay = max(0.05, PROGRESS_THROTTLE - (now - last))
            EventConsumer._lobby_flush_tasks[self.event_id] = asyncio.create_task(
                self._flush_lobby(delay)
            )

    async def _flush_lobby(self, delay):
        """Отложенная досылка актуального числа участников после троттлинга."""
        try:
            await asyncio.sleep(delay)
            count = await self._participants_count()
            EventConsumer._lobby_ts[self.event_id] = time.monotonic()
            await self.channel_layer.group_send(
                self.group, {'type': 'ev.msg', 'payload': {'type': 'lobby_update', 'data': {'count': count}}},
            )
        except Exception:  # noqa: BLE001 — фоновая задача не должна ронять процесс
            pass
        finally:
            EventConsumer._lobby_flush_tasks.pop(self.event_id, None)

    async def _answer(self, msg):
        event = await self._get_event()
        if not event or event.status != Event.STATUS_LIVE or event.question_revealed:
            return
        question = await self._current_question(event)
        if question is None:
            return
        option_index = msg.get('option_index')
        if not isinstance(option_index, int) or not (0 <= option_index < len(question.options)):
            return

        result = await self._save_answer(event, question, option_index)
        if result is None:
            return  # уже отвечал / не участник
        await self.send(json.dumps({'type': 'answer_accepted', 'data': result}))

        # Троттлинг: прогресс шлём не чаще раза в секунду
        now = time.monotonic()
        if now - self._progress_ts.get(self.event_id, 0) >= PROGRESS_THROTTLE:
            self._progress_ts[self.event_id] = now
            answered, total = await self._answer_progress(event, question)
            await self.channel_layer.group_send(
                self.group,
                {'type': 'ev.msg', 'payload': {'type': 'answer_progress', 'data': {'answered': answered, 'total': total}}},
            )

    # ==================== Действия ведущего ====================

    async def _start_event(self):
        event = await self._get_event()
        if not event or event.status not in (Event.STATUS_ANNOUNCED, Event.STATUS_DRAFT):
            return
        await self._update_event(
            event, status=Event.STATUS_LIVE, started_at=timezone.now(),
            current_question_index=-1, question_revealed=False,
        )
        count = await self._participants_count()
        await self.channel_layer.group_send(
            self.group, {'type': 'ev.msg', 'payload': {'type': 'event_started', 'data': {'count': count}}},
        )

    async def _next_question(self):
        event = await self._get_event()
        if not event or event.status != Event.STATUS_LIVE:
            return
        next_index = event.current_question_index + 1
        question = await self._question_at(event, next_index)
        if question is None:
            await self._show_results()
            return
        await self._update_event(
            event, current_question_index=next_index,
            question_started_at=timezone.now(), question_revealed=False,
        )
        total = await self._questions_count(event)
        await self.channel_layer.group_send(self.group, {'type': 'ev.msg', 'payload': {
            'type': 'question_start',
            'data': {
                'index': next_index, 'total': total,
                'text': question.text,
                'options': [{'text': o.get('text', '')} for o in question.options],
                'time_limit': question.time_limit,
                'points': question.points,
            },
        }})

    async def _reveal(self):
        event = await self._get_event()
        if not event or event.status != Event.STATUS_LIVE or event.current_question_index < 0:
            return
        question = await self._current_question(event)
        if question is None:
            return
        await self._update_event(event, question_revealed=True)
        distribution, correct_index = await self._reveal_stats(event, question)
        await self.channel_layer.group_send(self.group, {'type': 'ev.msg', 'payload': {
            'type': 'question_reveal',
            'data': {'correct_index': correct_index, 'distribution': distribution},
        }})

    async def _show_results(self):
        event = await self._get_event()
        if not event:
            return
        top, total = await self._leaderboard(event)
        await self.channel_layer.group_send(self.group, {'type': 'ev.msg', 'payload': {
            'type': 'event_leaderboard', 'data': {'top': top, 'total': total},
        }})

    async def _end_event(self):
        event = await self._get_event()
        if not event:
            return
        await database_sync_to_async(finalize_event_ranks)(event)
        top, total = await self._leaderboard(event)
        await self.channel_layer.group_send(self.group, {'type': 'ev.msg', 'payload': {
            'type': 'event_ended', 'data': {'top': top, 'total': total},
        }})

    # ==================== Рассылка ====================

    async def ev_msg(self, event):
        payload = event['payload']
        # Персонализация: участнику добавляем его позицию в лидерборде
        if payload['type'] in ('event_leaderboard', 'event_ended') and not self.is_host:
            mine = await self._my_rank()
            payload = {**payload, 'data': {**payload['data'], 'mine': mine}}
        await self.send(json.dumps(payload))

    async def _error(self, message):
        await self.send(json.dumps({'type': 'error', 'data': {'message': message}}))

    async def _send_state(self):
        event = await self._get_event()
        count = await self._participants_count()
        joined = await self._is_joined()
        state = {
            'status': event.status,
            'title': event.title,
            'count': count,
            'joined': joined,
            'current_question_index': event.current_question_index,
            'question_revealed': event.question_revealed,
        }
        if event.status == Event.STATUS_LIVE and event.current_question_index >= 0 and not event.question_revealed:
            q = await self._current_question(event)
            if q is not None:
                elapsed = 0
                if event.question_started_at:
                    elapsed = (timezone.now() - event.question_started_at).total_seconds()
                remaining = max(0, q.time_limit - elapsed)
                total = await self._questions_count(event)
                state['current_question'] = {
                    'index': event.current_question_index, 'total': total,
                    'text': q.text,
                    'options': [{'text': o.get('text', '')} for o in q.options],
                    'time_limit': q.time_limit, 'remaining': round(remaining, 1),
                    'points': q.points,
                }
        await self.send(json.dumps({'type': 'state', 'data': state}))

    # ==================== БД ====================

    @database_sync_to_async
    def _get_event(self):
        return Event.objects.filter(pk=self.event_id).first()

    @database_sync_to_async
    def _update_event(self, event, **fields):
        for k, v in fields.items():
            setattr(event, k, v)
        event.save(update_fields=list(fields.keys()))

    @database_sync_to_async
    def _get_or_create_participant(self):
        participant, _ = EventParticipant.objects.get_or_create(
            event_id=self.event_id, user=self.user,
        )
        return participant

    @database_sync_to_async
    def _is_joined(self):
        return EventParticipant.objects.filter(event_id=self.event_id, user=self.user).exists()

    @database_sync_to_async
    def _participants_count(self):
        return EventParticipant.objects.filter(event_id=self.event_id).count()

    @database_sync_to_async
    def _questions_count(self, event):
        return event.questions.count()

    @database_sync_to_async
    def _question_at(self, event, index):
        return event.questions.all()[index] if 0 <= index < event.questions.count() else None

    @database_sync_to_async
    def _current_question_sync(self, event):
        idx = event.current_question_index
        qs = list(event.questions.all()[idx:idx + 1]) if idx >= 0 else []
        return qs[0] if qs else None

    async def _current_question(self, event):
        return await self._current_question_sync(event)

    @database_sync_to_async
    def _save_answer(self, event, question, option_index):
        participant = EventParticipant.objects.filter(event=event, user=self.user).first()
        if participant is None:
            return None
        elapsed = 0.0
        if event.question_started_at:
            elapsed = (timezone.now() - event.question_started_at).total_seconds()
        # Серверная проверка таймера: небольшой люфт на сетевую задержку
        if elapsed > question.time_limit + 2:
            return None
        is_correct = question.correct_index == option_index
        points = 0
        if is_correct:
            # Как в живых уроках: чем быстрее, тем больше (минимум половина)
            ratio = max(0.0, 1.0 - elapsed / max(question.time_limit, 1))
            points = int(question.points * (0.5 + 0.5 * ratio))
        # Атомарно: get_or_create + unique_together защищают от двойного ответа
        # (даблклик, повтор пакета) — без гонки exists()→create()
        _, created = EventAnswer.objects.get_or_create(
            participant=participant, question=question,
            defaults={
                'option_index': option_index, 'is_correct': is_correct,
                'points_awarded': points, 'answered_in': round(elapsed, 2),
            },
        )
        if not created:
            return None  # уже отвечал
        if is_correct:
            # F() — атомарное обновление, не теряет баллы при параллельных ответах
            EventParticipant.objects.filter(pk=participant.pk).update(
                score=models.F('score') + points,
                correct_count=models.F('correct_count') + 1,
            )
            participant.refresh_from_db(fields=['score', 'correct_count'])
        return {'is_correct': is_correct, 'points': points, 'score': participant.score}

    @database_sync_to_async
    def _answer_progress(self, event, question):
        answered = EventAnswer.objects.filter(question=question).count()
        total = EventParticipant.objects.filter(event=event).count()
        return answered, total

    @database_sync_to_async
    def _reveal_stats(self, event, question):
        distribution = [0] * len(question.options)
        for a in EventAnswer.objects.filter(question=question).values_list('option_index', flat=True):
            if 0 <= a < len(distribution):
                distribution[a] += 1
        return distribution, question.correct_index

    @database_sync_to_async
    def _leaderboard(self, event):
        qs = (
            EventParticipant.objects.filter(event=event)
            .select_related('user')
            .order_by('-score', '-correct_count', 'joined_at')
        )
        total = qs.count()
        top = [
            {
                'rank': i + 1,
                'name': _display_name(p.user),
                'avatar': _avatar_url(p.user),
                'score': p.score,
                'correct_count': p.correct_count,
            }
            for i, p in enumerate(qs[:20])
        ]
        return top, total

    @database_sync_to_async
    def _my_rank(self):
        me = EventParticipant.objects.filter(event_id=self.event_id, user=self.user).first()
        if me is None:
            return None
        better = EventParticipant.objects.filter(event_id=self.event_id, score__gt=me.score).count()
        return {'rank': better + 1, 'score': me.score, 'correct_count': me.correct_count}
