import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from students.models import CourseEnrollment
from teachers.models import Course, TeacherMaterial

from .forms import LiveLessonForm
from .models import (
    LessonReview,
    LiveLesson,
    LiveQuiz,
    LiveQuizAnswer,
    LiveQuizOption,
    LiveQuizParticipant,
    LiveQuizQuestion,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


MAX_UPLOAD_MB = 50
MAX_LESSON_MATERIALS = 5


def _material_field_names():
    return {f.name for f in TeacherMaterial._meta.get_fields()}


def _create_teacher_material(teacher, uploaded_file):
    """Создаёт материал в библиотеке преподавателя из загруженного файла.

    Написано «оборонительно»: подстраивается под реальные поля модели
    TeacherMaterial (title/name, category обязательная или нет и т.д.).
    """
    names = _material_field_names()
    kwargs = {"teacher": teacher, "file": uploaded_file}
    base_name = uploaded_file.name.rsplit("/", 1)[-1]
    if "title" in names:
        kwargs["title"] = base_name[:200]
    elif "name" in names:
        kwargs["name"] = base_name[:200]

    if "category" in names:
        cat_field = TeacherMaterial._meta.get_field("category")
        if cat_field.is_relation and not cat_field.null:
            CatModel = cat_field.related_model
            cat_names = {f.name for f in CatModel._meta.get_fields()}
            label_field = "name" if "name" in cat_names else "title"
            lookup = {label_field: "Live-уроки"}
            if "teacher" in cat_names:
                lookup["teacher"] = teacher
            category, _ = CatModel.objects.get_or_create(**lookup)
            kwargs["category"] = category

    return TeacherMaterial.objects.create(**kwargs)


def _handle_material_uploads(request, lesson):
    """Загрузка новых файлов из формы урока: файл попадает в библиотеку
    преподавателя и сразу прикрепляется к уроку. Возвращает список ошибок."""
    errors = []
    files = request.FILES.getlist("new_materials")
    if not files:
        return errors

    already = lesson.materials.count()
    free_slots = max(0, MAX_LESSON_MATERIALS - already)
    if len(files) > free_slots:
        errors.append(
            f"К уроку можно прикрепить не более {MAX_LESSON_MATERIALS} материалов "
            f"(свободно мест: {free_slots})."
        )
        files = files[:free_slots]

    for f in files:
        if f.size > MAX_UPLOAD_MB * 1024 * 1024:
            errors.append(f"Файл «{f.name}» больше {MAX_UPLOAD_MB} МБ — пропущен.")
            continue
        try:
            material = _create_teacher_material(request.user, f)
            lesson.materials.add(material)
        except Exception:
            errors.append(f"Не удалось сохранить файл «{f.name}».")
    return errors


def _is_teacher_of(user, lesson):
    return lesson.teacher_id == user.id or lesson.course.teacher_id == user.id


def _is_enrolled(user, course):
    return CourseEnrollment.objects.filter(student=user, course=course).exists()


def _serialize_quiz(quiz):
    """Сериализация викторины для гидратации конструктора на клиенте."""
    if quiz is None:
        return None
    return {
        "id": quiz.id,
        "title": quiz.title,
        "status": quiz.status,
        "questions": [
            {
                "text": q.text,
                "time_limit": q.time_limit,
                "points": q.points,
                "options": [
                    {"text": o.text, "is_correct": o.is_correct}
                    for o in q.options.order_by("order")
                ],
            }
            for q in quiz.questions.order_by("order").prefetch_related("options")
        ],
    }


def _lesson_status_payload(lesson):
    """Единый формат статуса урока для всех клиентов.

    ВАЖНО: seconds_to_start считается на сервере — клиент никогда не
    сравнивает своё локальное время с временем сервера. Это чинит все
    случаи «таймер показывает ерунду» из-за сбитых часов у студента.
    """
    return {
        "has_lesson": True,
        "title": lesson.title,
        "description": lesson.description,
        "state": lesson.computed_state(),
        "status": lesson.status,
        "scheduled_at": timezone.localtime(lesson.scheduled_at).isoformat(),
        # Epoch (мс) — клиент форматирует дату сам в СВОЁМ часовом поясе
        "scheduled_ts": int(lesson.scheduled_at.timestamp() * 1000),
        "duration_minutes": lesson.duration_minutes,
        "seconds_to_start": int(lesson.seconds_to_start()),
        "can_enter": lesson.student_can_enter(),
        "join_url": reverse(
            "live_lessons:lesson_join", kwargs={"room_code": lesson.room_code}
        ),
        "room_code": str(lesson.room_code),
    }


# ---------------------------------------------------------------------------
# Teacher: список уроков курса
# ---------------------------------------------------------------------------


@login_required
def lesson_list(request, course_id):
    """Все живые уроки курса: предстоящие, идущие и прошедшие."""
    course = get_object_or_404(Course, pk=course_id)
    if course.teacher_id != request.user.id:
        return redirect("teachers:course_list")

    lessons = (
        LiveLesson.objects.filter(course=course)
        .prefetch_related("materials")
        .annotate(
            participant_count=Count("participants", distinct=True),
            avg_rating=Avg("reviews__rating"),
        )
    )
    live = [l for l in lessons if l.status == LiveLesson.STATUS_LIVE]
    upcoming = sorted(
        (l for l in lessons if l.status == LiveLesson.STATUS_SCHEDULED),
        key=lambda l: l.scheduled_at,
    )
    past = sorted(
        (
            l
            for l in lessons
            if l.status in (LiveLesson.STATUS_FINISHED, LiveLesson.STATUS_CANCELLED)
        ),
        key=lambda l: l.scheduled_at,
        reverse=True,
    )

    return render(
        request,
        "live_lessons/lesson_list.html",
        {"course": course, "live": live, "upcoming": upcoming, "past": past},
    )


# ---------------------------------------------------------------------------
# Teacher: создание / редактирование / отмена / удаление
# ---------------------------------------------------------------------------


@login_required
def lesson_create(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    if course.teacher_id != request.user.id:
        return redirect("teachers:course_list")

    if request.method == "POST":
        form = LiveLessonForm(request.POST, request.FILES, teacher=request.user)
        if form.is_valid():
            lesson = form.save(commit=False)
            lesson.course = course
            lesson.teacher = request.user
            lesson.save()
            form.save_m2m()
            upload_errors = _handle_material_uploads(request, lesson)
            for err in upload_errors:
                messages.warning(request, err)
            messages.success(request, "Урок запланирован.")
            return redirect("live_lessons:lesson_list", course_id=course.pk)
    else:
        form = LiveLessonForm(teacher=request.user)

    return render(
        request,
        "live_lessons/lesson_form.html",
        {"form": form, "course": course, "lesson": None},
    )


@login_required
def lesson_edit(request, room_code):
    lesson = get_object_or_404(
        LiveLesson.objects.select_related("course"), room_code=room_code
    )
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")
    if lesson.status != LiveLesson.STATUS_SCHEDULED:
        messages.error(request, "Редактировать можно только запланированный урок.")
        return redirect("live_lessons:lesson_list", course_id=lesson.course_id)

    if request.method == "POST":
        form = LiveLessonForm(
            request.POST, request.FILES, instance=lesson, teacher=request.user
        )
        if form.is_valid():
            form.save()
            upload_errors = _handle_material_uploads(request, lesson)
            for err in upload_errors:
                messages.warning(request, err)
            messages.success(request, "Изменения сохранены.")
            return redirect("live_lessons:lesson_list", course_id=lesson.course_id)
    else:
        form = LiveLessonForm(instance=lesson, teacher=request.user)

    return render(
        request,
        "live_lessons/lesson_form.html",
        {"form": form, "course": lesson.course, "lesson": lesson},
    )


@login_required
@require_POST
def lesson_cancel(request, room_code):
    lesson = get_object_or_404(LiveLesson, room_code=room_code)
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")
    lesson.cancel()
    messages.success(request, "Урок отменён.")
    return redirect("live_lessons:lesson_list", course_id=lesson.course_id)


@login_required
@require_POST
def lesson_reopen(request, room_code):
    """Вернуть завершённый урок в запланированные.

    Спасательный круг: если урок оказался завершён по ошибке (случайный клик,
    тест), преподаватель может вернуть его, не создавая новый.
    """
    lesson = get_object_or_404(LiveLesson, room_code=room_code)
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")
    if lesson.status != LiveLesson.STATUS_FINISHED:
        messages.error(request, "Вернуть можно только завершённый урок.")
        return redirect("live_lessons:lesson_list", course_id=lesson.course_id)

    lesson.status = LiveLesson.STATUS_SCHEDULED
    lesson.started_at = None
    lesson.ended_at = None
    lesson.save(update_fields=["status", "started_at", "ended_at", "updated_at"])
    messages.success(request, "Урок возвращён в запланированные.")
    return redirect("live_lessons:lesson_list", course_id=lesson.course_id)


@login_required
@require_POST
def lesson_delete(request, room_code):
    lesson = get_object_or_404(
        LiveLesson.objects.select_related("course"), room_code=room_code
    )
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")
    if lesson.status == LiveLesson.STATUS_LIVE:
        messages.error(request, "Нельзя удалить урок, который идёт прямо сейчас.")
        return redirect("live_lessons:lesson_list", course_id=lesson.course_id)

    course_pk = lesson.course_id
    lesson.delete()
    messages.success(request, "Урок удалён.")
    return redirect("live_lessons:lesson_list", course_id=course_pk)


# ---------------------------------------------------------------------------
# Teacher: комна��а урока
# ---------------------------------------------------------------------------


@login_required
def lesson_room_teacher(request, room_code):
    lesson = get_object_or_404(
        LiveLesson.objects.select_related("course"), room_code=room_code
    )
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")
    if lesson.status == LiveLesson.STATUS_CANCELLED:
        messages.error(request, "Этот урок отменён.")
        return redirect("live_lessons:lesson_list", course_id=lesson.course_id)
    if lesson.status == LiveLesson.STATUS_FINISHED:
        return redirect("live_lessons:lesson_summary", room_code=lesson.room_code)

    # ВАЖНО: урок больше НЕ стартует автоматически при открытии страницы.
    # Преподаватель запускает его явной кнопкой «Начать урок» (через WebSocket).

    quiz = lesson.quizzes.order_by("-created_at").first()

    return render(
        request,
        "live_lessons/lesson_room_teacher.html",
        {
            "lesson": lesson,
            "materials": lesson.materials.all(),
            "quiz": quiz,
            # ВАЖНО: передаём объект, а не json.dumps-строку — фильтр
            # json_script в шаблоне сериализует сам. Двойное кодирование
            # ломало JSON.parse на клиенте и убивало весь скрипт комнаты.
            "quiz_data_json": _serialize_quiz(quiz),
            "room_code": str(lesson.room_code),
            "seconds_to_start": int(lesson.seconds_to_start()),
        },
    )


@login_required
def lesson_summary(request, room_code):
    """Итоги завершённого урока: посещаемость, викторина, отзывы."""
    lesson = get_object_or_404(
        LiveLesson.objects.select_related("course"), room_code=room_code
    )
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")

    participants = lesson.participants.select_related("student").order_by("joined_at")
    quiz = (
        lesson.quizzes.exclude(status=LiveQuiz.STATUS_DRAFT)
        .order_by("-created_at")
        .first()
    )
    quiz_rows = []
    if quiz:
        quiz_rows = list(
            quiz.participants.select_related("student").order_by(
                "-score", "joined_at"
            )
        )
    reviews = lesson.reviews.select_related("student").order_by("-created_at")
    avg_rating = reviews.aggregate(avg=Avg("rating"))["avg"]

    duration = None
    if lesson.started_at and lesson.ended_at:
        duration = int((lesson.ended_at - lesson.started_at).total_seconds() // 60)

    return render(
        request,
        "live_lessons/lesson_summary.html",
        {
            "base_template": "teachers/sidebar_teacher.html",
            "lesson": lesson,
            "participants": participants,
            "quiz": quiz,
            "quiz_rows": quiz_rows,
            "quiz_question_count": quiz.question_count() if quiz else 0,
            "reviews": reviews,
            "avg_rating": avg_rating,
            "duration_minutes_fact": duration,
        },
    )


# ---------------------------------------------------------------------------
# Teacher: викт��р��на
# ---------------------------------------------------------------------------


@login_required
def quiz_builder(request, room_code):
    """Отдельная страница конструктора вик��ори��ы.

    Доступна заранее из списка уроков — викторину можно подготовить
    за неделю до занятия. Автосохранение: вопросы не теряются при
    перезагрузке страницы или закрытии браузера.
    """
    lesson = get_object_or_404(
        LiveLesson.objects.select_related("course"), room_code=room_code
    )
    if not _is_teacher_of(request.user, lesson):
        return redirect("teachers:course_list")
    if lesson.status in (LiveLesson.STATUS_FINISHED, LiveLesson.STATUS_CANCELLED):
        messages.error(request, "Урок уже завершён — викторину изменить нельзя.")
        return redirect("live_lessons:lesson_list", course_id=lesson.course_id)

    quiz = lesson.quizzes.order_by("-created_at").first()
    return render(
        request,
        "live_lessons/quiz_builder.html",
        {
            "lesson": lesson,
            "quiz_data_json": _serialize_quiz(quiz),
        },
    )


@login_required
@require_POST
def quiz_save(request, room_code):
    """Создание/обновление викторины из конструкто��а (JSON) с валидацией."""
    lesson = get_object_or_404(LiveLesson, room_code=room_code)
    if not _is_teacher_of(request.user, lesson):
        return JsonResponse({"error": "forbidden"}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)

    questions = payload.get("questions", [])
    if not questions:
        return JsonResponse({"error": "Добавьте хотя бы один вопрос"}, status=400)

    # Валидация до записи в базу — чтобы не сохранить «битую» викторину
    for i, q in enumerate(questions, start=1):
        text = (q.get("text") or "").strip()
        options = q.get("options") or []
        filled = [o for o in options if (o.get("text") or "").strip()]
        if not text:
            return JsonResponse(
                {"error": f"Вопрос {i}: введите текст вопроса"}, status=400
            )
        if len(filled) < 2:
            return JsonResponse(
                {"error": f"Вопрос {i}: нужно минимум 2 варианта ответа"}, status=400
            )
        if len(filled) > 4:
            return JsonResponse(
                {"error": f"Вопрос {i}: максимум 4 варианта ответа"}, status=400
            )
        if not any(o.get("is_correct") for o in filled):
            return JsonResponse(
                {"error": f"Вопрос {i}: отметьте правильный ответ"}, status=400
            )

    running = lesson.quizzes.filter(status__in=LiveQuiz.RUNNING_STATUSES).exists()
    if running:
        return JsonResponse(
            {"error": "Викторина уже запущена — дождитесь её завершения"},
            status=409,
        )

    lesson.quizzes.filter(status=LiveQuiz.STATUS_DRAFT).delete()
    quiz = LiveQuiz.objects.create(
        lesson=lesson,
        title=(payload.get("title") or "Викторина").strip()[:200],
        status=LiveQuiz.STATUS_DRAFT,
    )

    def _safe_int(value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    for q_index, q in enumerate(questions):
        time_limit = min(max(_safe_int(q.get("time_limit"), 20), 5), 120)
        points = min(max(_safe_int(q.get("points"), 1000), 100), 10000)
        question = LiveQuizQuestion.objects.create(
            quiz=quiz,
            text=(q.get("text") or "").strip()[:500],
            order=q_index,
            time_limit=time_limit,
            points=points,
        )
        o_index = 0
        for opt in q.get("options", []):
            text = (opt.get("text") or "").strip()
            if not text:
                continue
            LiveQuizOption.objects.create(
                question=question,
                text=text[:300],
                is_correct=bool(opt.get("is_correct")),
                order=o_index,
            )
            o_index += 1

    return JsonResponse(
        {"success": True, "quiz_id": quiz.id, "quiz": _serialize_quiz(quiz)}
    )


@login_required
def quiz_participant_history(request, room_code, participant_id):
    """История ответов конкретного студента (для преподавателя)."""
    lesson = get_object_or_404(LiveLesson, room_code=room_code)
    if not _is_teacher_of(request.user, lesson):
        return JsonResponse({"error": "forbidden"}, status=403)

    participant = get_object_or_404(
        LiveQuizParticipant.objects.select_related("student", "quiz"),
        pk=participant_id,
        quiz__lesson=lesson,
    )
    answers = (
        LiveQuizAnswer.objects.filter(participant=participant)
        .select_related("question", "selected_option")
        .order_by("question__order")
    )
    data = [
        {
            "question": a.question.text,
            "selected": (
                a.selected_option.text if a.selected_option else "— нет ответа —"
            ),
            "is_correct": a.is_correct,
            "time_taken": round(a.time_taken, 1),
            "points": a.points_awarded,
        }
        for a in answers
    ]
    return JsonResponse(
        {
            "name": participant.display_name,
            "email": participant.student.email,
            "score": participant.score,
            "correct_count": participant.correct_count,
            "answers": data,
        }
    )


# ---------------------------------------------------------------------------
# Student: вход в комнату + отзыв
# ---------------------------------------------------------------------------


@login_required
def lesson_join(request, room_code):
    lesson = get_object_or_404(
        LiveLesson.objects.select_related("course"), room_code=room_code
    )
    if not _is_enrolled(request.user, lesson.course):
        return redirect("students:course_detail", pk=lesson.course_id)

    if lesson.status in (LiveLesson.STATUS_FINISHED, LiveLesson.STATUS_CANCELLED):
        messages.info(request, "Этот урок уже завершён.")
        return redirect("students:course_learn", pk=lesson.course_id)

    if not lesson.student_can_enter():
        messages.info(
            request,
            f"Комната откроется за {LiveLesson.JOIN_BEFORE_MINUTES} минут до начала урока.",
        )
        return redirect("students:course_learn", pk=lesson.course_id)

    has_review = LessonReview.objects.filter(
        lesson=lesson, student=request.user
    ).exists()

    return render(
        request,
        "live_lessons/lesson_room_student.html",
        {
            "lesson": lesson,
            "materials": lesson.materials.all(),
            "room_code": str(lesson.room_code),
            "lesson_state": lesson.computed_state(),
            "seconds_to_start": int(lesson.seconds_to_start()),
            "has_review": has_review,
        },
    )


@login_required
@require_POST
def lesson_review(request, room_code):
    lesson = get_object_or_404(LiveLesson, room_code=room_code)
    if not _is_enrolled(request.user, lesson.course):
        return JsonResponse({"error": "forbidden"}, status=403)

    # Отзыв можно оставить только на урок, который реально шёл:
    # идущий (модалка появляется в момент завершения) или завершённый.
    if lesson.status not in (LiveLesson.STATUS_LIVE, LiveLesson.STATUS_FINISHED):
        return JsonResponse(
            {"error": "Отзыв можно оставить после проведения урока"}, status=400
        )

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)

    try:
        rating = int(payload.get("rating", 0))
    except (TypeError, ValueError):
        rating = 0
    if rating < 1 or rating > 5:
        return JsonResponse({"error": "Оценка должна быть от 1 до 5"}, status=400)

    LessonReview.objects.update_or_create(
        lesson=lesson,
        student=request.user,
        defaults={
            "rating": rating,
            "comment": (payload.get("comment") or "").strip()[:2000],
        },
    )
    return JsonResponse({"success": True})


# ---------------------------------------------------------------------------
# API: статус ближайшего урока курса (для плашки студента)
# ---------------------------------------------------------------------------


@login_required
def course_lesson_status(request, course_id):
    course = get_object_or_404(Course, pk=course_id)

    # Доступ: только преподаватель курса или записанный студент.
    # Иначе любой залогиненный пользователь мог бы получить room_code
    # и join_url чужого урока простым перебором course_id.
    is_teacher = course.teacher_id == request.user.id
    if not is_teacher and not _is_enrolled(request.user, course):
        return JsonResponse({"has_lesson": False})

    # Приоритет: идущий урок, иначе ближайший запланированный
    lesson = LiveLesson.objects.filter(
        course=course, status=LiveLesson.STATUS_LIVE
    ).first()
    if lesson is None:
        lesson = (
            LiveLesson.objects.filter(
                course=course, status=LiveLesson.STATUS_SCHEDULED
            )
            .order_by("scheduled_at")
            .first()
        )

    if not lesson:
        return JsonResponse({"has_lesson": False})

    payload = _lesson_status_payload(lesson)
    # Преподавателю курса дополнительно отдаём ссылку на его комнату
    if is_teacher:
        payload["teacher_room_url"] = reverse(
            "live_lessons:lesson_room_teacher", kwargs={"room_code": lesson.room_code}
        )
    return JsonResponse(payload)
