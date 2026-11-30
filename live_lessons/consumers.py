"""
LiveLessonConsumer — серверная логика живого урока и викторины.

Принципы:
1. ВСЁ ВРЕМЯ СЧИТАЕТСЯ НА СЕРВЕРЕ. Клиенты получают готовое remaining
   (сколько секунд осталось) и просто тикают вниз. Часы браузера не важны.
2. ХОД ВИКТОРИНЫ УПРАВЛЯЕТСЯ СЕРВЕРОМ: таймер вопроса — asyncio-задача,
   авто-показ правильного ответа, авто-переход к следующему вопросу.
   Если все ответили раньше — вопрос закрывается досрочно.
3. Время ответа студента считается на сервере (от старта вопроса до
   получения сообщения) — накрутить очки, подделав time_taken, нельзя.
4. Присутствие устойчиво к нескольким вкладкам: студент считается
   офлайн только когда закрыто ПОСЛЕДНЕЕ его соединение.
5. Урок стартует только явным действием преподавателя (action=start_lesson).

Протокол (клиент -> сервер):
  { action: "start_lesson" }                     — преподаватель: начать урок
  { action: "start_quiz",    quiz_id }           — преподаватель: лобби
  { action: "launch_quiz" }                      — преподаватель: первый вопрос
  { action: "next_question" }                    — преподаватель: дальше вручную
  { action: "reveal" }                           — преподаватель: показать ответ
  { action: "stop_quiz" }                        — преподаватель: завершить викторину
  { action: "end_lesson" }                       — преподаватель: закончить урок
  { action: "join_quiz",     quiz_id }           — студент: вход в викторину
  { action: "submit_answer", question_id, option_id }

Протокол (сервер -> клиенты):
  state, lesson_started, participants, quiz_lobby, quiz_lobby_update,
  question_start, answer_accepted, answer_progress, question_reveal,
  quiz_leaderboard, teacher_stats, lesson_ended, error

ВАЖНО: серверные таймеры и счётчики соединений хранятся в памяти процесса.
Это корректно для стандартного запуска (daphne, один процесс). Для
многопроцессного деплоя их нужно вынести в Redis/воркер.
"""

import asyncio
from collections import defaultdict

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db import IntegrityError
from django.db.models import F
from django.utils import timezone

from students.models import CourseEnrollment

from .models import (
    LessonParticipant,
    LiveLesson,
    LiveQuiz,
    LiveQuizAnswer,
    LiveQuizOption,
    LiveQuizParticipant,
    LiveQuizQuestion,
)

# Сколько секунд показывается правильный ответ перед авто-переходом дальше
REVEAL_SECONDS = 6


def _avatar_url(user):
    """URL аватара пользователя или None (безопасно, если файла нет)."""
    try:
        avatar = getattr(user, "avatar", None)
        if avatar:
            return avatar.url
    except Exception:
        pass
    return None


class LiveLessonConsumer(AsyncJsonWebsocketConsumer):
    # room_code -> asyncio.Task (авто-таймер текущего шага викторины)
    _timers: dict = {}
    # room_code -> {user_id: количество открытых соединений}
    _connections: dict = defaultdict(lambda: defaultdict(int))

    # ------------------------------------------------------------------
    # Подключение / отключение
    # ------------------------------------------------------------------

    async def connect(self):
        self.room_code = str(self.scope["url_route"]["kwargs"]["room_code"])
        self.group_name = f"live_lesson_{self.room_code}"
        self.user = self.scope["user"]
        self.joined = False

        if not self.user.is_authenticated:
            await self.close()
            return

        lesson = await self._get_lesson()
        if lesson is None or lesson.status == LiveLesson.STATUS_CANCELLED:
            await self.close()
            return

        self.lesson_id = lesson.id
        self.is_teacher = (
            lesson.teacher_id == self.user.id
            or lesson.course.teacher_id == self.user.id
        )

        # Студент должен быть записан на курс. Без этой проверки любой
        # залогиненный пользователь, узнавший room_code, мог бы войти
        # в комнату и участвовать в викторине.
        if not self.is_teacher and not await self._is_enrolled(lesson.course_id):
            await self.close()
            return

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        self.joined = True

        conns = LiveLessonConsumer._connections[self.room_code]
        conns[self.user.id] += 1

        if not self.is_teacher and conns[self.user.id] == 1:
            await self._participant_open_session()

        # Полное текущее состояние — новому подключившемуся (для реконнекта)
        await self.send_json({"type": "state", "data": await self._get_state()})
        # Обновлённый список участников — всем
        await self._broadcast("participants", await self._get_participants())

    async def disconnect(self, code):
        if not getattr(self, "joined", False):
            return
        conns = LiveLessonConsumer._connections[self.room_code]
        conns[self.user.id] = max(0, conns[self.user.id] - 1)
        if conns[self.user.id] == 0:
            conns.pop(self.user.id, None)
            if not self.is_teacher:
                await self._participant_close_session()
                await self._broadcast("participants", await self._get_participants())
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    # ------------------------------------------------------------------
    # Входящие действия
    # ------------------------------------------------------------------

    async def receive_json(self, content, **kwargs):
        action = content.get("action")

        if self.is_teacher:
            if action == "start_lesson":
                await self._start_lesson()
            elif action == "start_quiz":
                await self._teacher_start_quiz(content.get("quiz_id"))
            elif action == "launch_quiz":
                await self._advance_question()
            elif action == "next_question":
                self._cancel_timer()
                await self._advance_question()
            elif action == "reveal":
                self._cancel_timer()
                await self._reveal_current()
            elif action == "stop_quiz":
                self._cancel_timer()
                await self._finish_quiz()
            elif action == "end_lesson":
                await self._end_lesson()
        else:
            if action == "join_quiz":
                await self._student_join_quiz(content.get("quiz_id"))
            elif action == "submit_answer":
                await self._student_answer(content)

    # ------------------------------------------------------------------
    # Урок
    # ------------------------------------------------------------------

    async def _start_lesson(self):
        started = await self._start_lesson_db()
        if started:
            await self._broadcast("lesson_started", {})

    async def _end_lesson(self):
        self._cancel_timer()
        await self._end_lesson_db()
        await self._broadcast("lesson_ended", {})

    # ------------------------------------------------------------------
    # Викторина: управление преподавателем
    # ------------------------------------------------------------------

    async def _teacher_start_quiz(self, quiz_id):
        quiz = await self._reset_quiz_to_lobby(quiz_id)
        if quiz is None:
            await self.send_json(
                {"type": "error", "data": {"message": "Викторина не найдена"}}
            )
            return
        await self._broadcast(
            "quiz_lobby",
            {
                "quiz_id": quiz.id,
                "title": quiz.title,
                "question_count": await database_sync_to_async(quiz.question_count)(),
                "participants": [],
            },
        )

    async def _advance_question(self):
        data = await self._start_next_question_db()
        if data is None:
            await self._finish_quiz()
            return
        await self._broadcast("question_start", data)
        self._schedule(self._auto_reveal_after(data["question"]["time_limit"]))

    async def _auto_reveal_after(self, seconds):
        try:
            await asyncio.sleep(seconds)
            await self._reveal_current()
        except asyncio.CancelledError:
            pass

    async def _reveal_current(self):
        data = await self._reveal_current_db()
        if data is None:
            return
        await self._broadcast("question_reveal", data)
        await self._broadcast("teacher_stats", await self._get_teacher_stats())
        self._schedule(self._auto_next_after(REVEAL_SECONDS, data["is_last"]))

    async def _auto_next_after(self, seconds, is_last):
        try:
            await asyncio.sleep(seconds)
            if is_last:
                await self._finish_quiz()
            else:
                await self._advance_question()
        except asyncio.CancelledError:
            pass

    async def _finish_quiz(self):
        data = await self._finish_quiz_db()
        if data is None:
            return
        await self._broadcast("quiz_leaderboard", data)
        await self._broadcast("teacher_stats", await self._get_teacher_stats())

    # ------------------------------------------------------------------
    # Викторина: действия студента
    # ------------------------------------------------------------------

    async def _student_join_quiz(self, quiz_id):
        joined = await self._join_quiz_db(quiz_id)
        if joined:
            await self._broadcast(
                "quiz_lobby_update", await self._get_quiz_participants()
            )

    async def _student_answer(self, content):
        result = await self._submit_answer_db(
            content.get("question_id"), content.get("option_id")
        )
        if result is None:
            return

        # Личный результат — только этому студенту
        await self.send_json({"type": "answer_accepted", "data": result["personal"]})
        # Прогресс — всем (преподаватель видит «ответили X из Y»)
        await self._broadcast("answer_progress", result["progress"])

        # Все ответили — закрываем вопрос досрочно
        if result["progress"]["answered"] >= result["progress"]["total"] > 0:
            self._cancel_timer()
            await self._reveal_current()

    # ------------------------------------------------------------------
    # Таймеры
    # ------------------------------------------------------------------

    def _schedule(self, coro):
        self._cancel_timer()
        LiveLessonConsumer._timers[self.room_code] = asyncio.create_task(coro)

    def _cancel_timer(self):
        task = LiveLessonConsumer._timers.pop(self.room_code, None)
        if task and not task.done():
            task.cancel()

    # ------------------------------------------------------------------
    # Рассылка
    # ------------------------------------------------------------------

    async def _broadcast(self, msg_type, data):
        await self.channel_layer.group_send(
            self.group_name,
            {"type": "room.message", "msg_type": msg_type, "data": data},
        )

    async def room_message(self, event):
        await self.send_json({"type": event["msg_type"], "data": event["data"]})

    # ------------------------------------------------------------------
    # База данных
    # ------------------------------------------------------------------

    @database_sync_to_async
    def _get_lesson(self):
        return (
            LiveLesson.objects.select_related("course")
            .filter(room_code=self.room_code)
            .first()
        )

    @database_sync_to_async
    def _is_enrolled(self, course_id):
        return CourseEnrollment.objects.filter(
            student=self.user, course_id=course_id
        ).exists()

    @database_sync_to_async
    def _start_lesson_db(self):
        lesson = LiveLesson.objects.get(pk=self.lesson_id)
        if lesson.status != LiveLesson.STATUS_SCHEDULED:
            return False
        lesson.start()
        return True

    @database_sync_to_async
    def _end_lesson_db(self):
        lesson = LiveLesson.objects.get(pk=self.lesson_id)
        # завершить и активную викторину, если она осталась висеть
        lesson.quizzes.filter(status__in=LiveQuiz.RUNNING_STATUSES).update(
            status=LiveQuiz.STATUS_FINISHED
        )
        lesson.finish()

    @database_sync_to_async
    def _participant_open_session(self):
        participant, _ = LessonParticipant.objects.get_or_create(
            lesson_id=self.lesson_id, student=self.user
        )
        participant.open_session()

    @database_sync_to_async
    def _participant_close_session(self):
        participant = LessonParticipant.objects.filter(
            lesson_id=self.lesson_id, student=self.user
        ).first()
        if participant:
            participant.close_session()

    @database_sync_to_async
    def _get_participants(self):
        rows = LessonParticipant.objects.filter(
            lesson_id=self.lesson_id
        ).select_related("student")
        return [
            {
                "id": p.student_id,
                "name": p.display_name,
                "avatar": _avatar_url(p.student),
                "is_online": p.is_online,
                "minutes": p.current_total_seconds() // 60,
            }
            for p in rows
        ]

    @database_sync_to_async
    def _get_state(self):
        """Полное состояние для (пере)подключившегося клиента."""
        lesson = LiveLesson.objects.get(pk=self.lesson_id)
        state = {
            "lesson_status": lesson.status,
            "lesson_state": lesson.computed_state(),
            "seconds_to_start": int(lesson.seconds_to_start()),
            "quiz": None,
        }
        quiz = lesson.quizzes.order_by("-created_at").first()
        if quiz:
            state["quiz"] = {
                "id": quiz.id,
                "title": quiz.title,
                "status": quiz.status,
                "current_question_index": quiz.current_question_index,
                "question_count": quiz.question_count(),
            }
            # Если вопрос идёт прямо сейчас — отдаём его с оставшимся временем
            if quiz.status == LiveQuiz.STATUS_QUESTION:
                q = quiz.current_question()
                if q:
                    elapsed = 0
                    if quiz.current_question_started_at:
                        elapsed = (
                            timezone.now() - quiz.current_question_started_at
                        ).total_seconds()
                    remaining = max(0, q.time_limit - elapsed)
                    state["current_question"] = self._question_payload(
                        quiz, q, remaining
                    )
        return state

    @staticmethod
    def _question_payload(quiz, question, remaining=None):
        return {
            "index": question.order,
            "total": quiz.question_count(),
            "question": {
                "id": question.id,
                "text": question.text,
                "time_limit": question.time_limit,
                "remaining": (
                    remaining if remaining is not None else question.time_limit
                ),
                "points": question.points,
                "options": [
                    {"id": o.id, "text": o.text}
                    for o in question.options.order_by("order")
                ],
            },
        }

    @database_sync_to_async
    def _reset_quiz_to_lobby(self, quiz_id):
        quiz = LiveQuiz.objects.filter(pk=quiz_id, lesson_id=self.lesson_id).first()
        if quiz is None or quiz.question_count() == 0:
            return None
        # Перезапуск: чистим прошлые ответы и участников
        quiz.answers.all().delete()
        quiz.participants.all().delete()
        quiz.status = LiveQuiz.STATUS_LOBBY
        quiz.current_question_index = -1
        quiz.current_question_started_at = None
        quiz.save(
            update_fields=[
                "status",
                "current_question_index",
                "current_question_started_at",
            ]
        )
        return quiz

    def _active_quiz(self):
        return (
            LiveQuiz.objects.filter(lesson_id=self.lesson_id)
            .filter(status__in=LiveQuiz.RUNNING_STATUSES)
            .order_by("-created_at")
            .first()
        )

    @database_sync_to_async
    def _start_next_question_db(self):
        quiz = self._active_quiz()
        if quiz is None:
            return None
        next_index = quiz.current_question_index + 1
        question = quiz.questions.filter(order=next_index).first()
        if question is None:
            return None
        quiz.status = LiveQuiz.STATUS_QUESTION
        quiz.current_question_index = next_index
        quiz.current_question_started_at = timezone.now()
        quiz.save(
            update_fields=[
                "status",
                "current_question_index",
                "current_question_started_at",
            ]
        )
        return self._question_payload(quiz, question)

    @database_sync_to_async
    def _reveal_current_db(self):
        quiz = self._active_quiz()
        if quiz is None or quiz.status != LiveQuiz.STATUS_QUESTION:
            return None
        question = quiz.current_question()
        if question is None:
            return None

        quiz.status = LiveQuiz.STATUS_REVEAL
        quiz.save(update_fields=["status"])

        options = list(question.options.order_by("order"))
        answers = list(
            LiveQuizAnswer.objects.filter(question=question).select_related(
                "selected_option", "participant"
            )
        )
        counts = {o.id: 0 for o in options}
        for a in answers:
            if a.selected_option_id in counts:
                counts[a.selected_option_id] += 1

        top = list(
            quiz.participants.select_related("student").order_by("-score")[:5]
        )

        return {
            "question_id": question.id,
            "question_text": question.text,
            "index": question.order,
            "total": quiz.question_count(),
            "is_last": question.order >= quiz.question_count() - 1,
            "answered": len(answers),
            "correct_option_ids": [o.id for o in options if o.is_correct],
            "distribution": [
                {
                    "option_id": o.id,
                    "text": o.text,
                    "count": counts[o.id],
                    "is_correct": o.is_correct,
                }
                for o in options
            ],
            "top": [
                {
                    "name": p.display_name,
                    "avatar": _avatar_url(p.student),
                    "score": p.score,
                }
                for p in top
            ],
        }

    @database_sync_to_async
    def _finish_quiz_db(self):
        quiz = (
            LiveQuiz.objects.filter(lesson_id=self.lesson_id)
            .exclude(status=LiveQuiz.STATUS_DRAFT)
            .order_by("-created_at")
            .first()
        )
        if quiz is None:
            return None
        quiz.status = LiveQuiz.STATUS_FINISHED
        quiz.save(update_fields=["status"])

        ranked = list(quiz.participants.select_related("student").order_by("-score"))
        rows = [
            {
                "rank": i + 1,
                "participant_id": p.id,
                "name": p.display_name,
                "avatar": _avatar_url(p.student),
                "score": p.score,
                "correct_count": p.correct_count,
            }
            for i, p in enumerate(ranked)
        ]
        return {
            "quiz_id": quiz.id,
            "title": quiz.title,
            "top3": rows[:3],
            "all": rows,
        }

    @database_sync_to_async
    def _join_quiz_db(self, quiz_id):
        quiz = LiveQuiz.objects.filter(pk=quiz_id, lesson_id=self.lesson_id).first()
        if quiz is None or quiz.status == LiveQuiz.STATUS_FINISHED:
            return False
        LiveQuizParticipant.objects.get_or_create(quiz=quiz, student=self.user)
        return True

    @database_sync_to_async
    def _get_quiz_participants(self):
        quiz = self._active_quiz()
        if quiz is None:
            return {"participants": []}
        rows = quiz.participants.select_related("student").order_by("joined_at")
        return {
            "participants": [
                {
                    "name": p.display_name,
                    "avatar": _avatar_url(p.student),
                    "score": p.score,
                }
                for p in rows
            ]
        }

    @database_sync_to_async
    def _submit_answer_db(self, question_id, option_id):
        quiz = self._active_quiz()
        if quiz is None or quiz.status != LiveQuiz.STATUS_QUESTION:
            return None
        question = LiveQuizQuestion.objects.filter(pk=question_id, quiz=quiz).first()
        if question is None or question.order != quiz.current_question_index:
            return None
        participant, _ = LiveQuizParticipant.objects.get_or_create(
            quiz=quiz, student=self.user
        )
        if LiveQuizAnswer.objects.filter(
            question=question, participant=participant
        ).exists():
            return None  # уже отвечал

        # Время ответа считается НА СЕРВЕРЕ — честно для всех
        time_taken = 0.0
        if quiz.current_question_started_at:
            time_taken = max(
                0.0,
                (timezone.now() - quiz.current_question_started_at).total_seconds(),
            )
        time_taken = min(time_taken, float(question.time_limit))

        option = LiveQuizOption.objects.filter(pk=option_id, question=question).first()
        is_correct = bool(option and option.is_correct)

        # Kahoot-скоринг: быстрее ответил — больше очков (минимум 50%)
        points = 0
        if is_correct:
            ratio = time_taken / max(question.time_limit, 1)
            points = round(question.points * (1 - ratio / 2))

        # unique_together (question, participant) — вторая параллельная
        # попытка (две вкладки, двойной клик) упадёт здесь, а не задвоит очки.
        try:
            LiveQuizAnswer.objects.create(
                quiz=quiz,
                question=question,
                participant=participant,
                selected_option=option,
                is_correct=is_correct,
                time_taken=time_taken,
                points_awarded=points,
            )
        except IntegrityError:
            return None  # уже отвечал (гонка)

        # Атомарное начисление очков — без потерь при параллельных запросах
        updates = {"score": F("score") + points}
        if is_correct:
            updates["correct_count"] = F("correct_count") + 1
        LiveQuizParticipant.objects.filter(pk=participant.pk).update(**updates)
        participant.refresh_from_db(fields=["score", "correct_count"])

        answered = LiveQuizAnswer.objects.filter(question=question).count()
        total = quiz.participants.count()

        return {
            "personal": {
                "question_id": question.id,
                "is_correct": is_correct,
                "points": points,
                "score": participant.score,
            },
            "progress": {"answered": answered, "total": total},
        }

    @database_sync_to_async
    def _get_teacher_stats(self):
        quiz = (
            LiveQuiz.objects.filter(lesson_id=self.lesson_id)
            .exclude(status=LiveQuiz.STATUS_DRAFT)
            .order_by("-created_at")
            .first()
        )
        if quiz is None:
            return {"participants": []}
        rows = quiz.participants.select_related("student").order_by("-score")
        return {
            "participants": [
                {
                    "id": p.id,
                    "name": p.display_name,
                    "avatar": _avatar_url(p.student),
                    "score": p.score,
                    "correct_count": p.correct_count,
                }
                for p in rows
            ]
        }
