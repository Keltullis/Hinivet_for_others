import json
from functools import wraps

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.db.models import Count, Q

from teachers.models import Course
from .models import ReviewSubmission
from . import services


def teacher_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not (getattr(request.user, 'is_teacher', False) or request.user.is_superuser):
            return HttpResponseForbidden('Доступно только преподавателям.')
        return view_func(request, *args, **kwargs)
    return wrapper


def _teacher_submissions(teacher):
    return (
        ReviewSubmission.objects
        .filter(module_item__module__course__teacher=teacher)
        .select_related(
            'student', 'module_item', 'module_item__module',
            'module_item__module__course', 'module_item__exercise',
            'enrollment', 'exercise_attempt', 'test_attempt',
        )
        .prefetch_related(
            'exercise_attempt__speaking_recordings',
            'exercise_attempt__item_attempts__exercise_item',
            'test_attempt__answers__question',
        )
    )


def _s(v):
    if v is None:
        return ''
    if isinstance(v, (list, tuple)):
        return ', '.join(_s(x) for x in v)
    return str(v)


def _status(ans, correct):
    if not correct:
        return 'unknown'
    if not ans:
        return 'incorrect'
    return 'correct' if _s(ans).strip().lower() == _s(correct).strip().lower() else 'incorrect'


def _format_student_answers(submission):
    module_item = submission.module_item
    if module_item.item_type == 'test':
        return _format_test_answers(submission)
    return _format_exercise_answers(submission)


def _format_test_answers(submission):
    attempt = submission.test_attempt
    if not attempt:
        return []
    items = []
    for ans in (attempt.answers
                .select_related('question')
                .prefetch_related('question__answers')
                .order_by('question__order')):
        q = ans.question
        prompt = q.question_text
        q_answers = list(q.answers.all())
        cfg = q.config or {}

        selected = ans.selected_answers if isinstance(ans.selected_answers, list) else []
        raw_text = (ans.text_answer or '').strip()

        if q.question_type in ('single', 'multiple'):
            try:
                ids_int = [int(x) for x in selected]
            except (TypeError, ValueError):
                ids_int = []
            chosen = [a.answer_text for a in q_answers if a.id in ids_int]
            user_answer = ', '.join(chosen) if chosen else '—'
            correct_answer = ', '.join(a.answer_text for a in q_answers if a.is_correct)

        elif q.question_type == 'text':
            user_answer = raw_text or '—'
            correct_answer = ', '.join(a.answer_text for a in q_answers if a.is_correct)

        elif q.question_type == 'true_false':
            low = raw_text.lower()
            if low in ('true', 'верно', '1'):
                user_answer = 'Верно'
            elif low in ('false', 'неверно', '0'):
                user_answer = 'Неверно'
            elif selected:
                try:
                    aid = int(selected[0])
                except (TypeError, ValueError, IndexError):
                    aid = None
                a = next((x for x in q_answers if x.id == aid), None)
                user_answer = a.answer_text if a else (raw_text or '—')
            else:
                user_answer = raw_text or '—'
            correct_answer = ', '.join(a.answer_text for a in q_answers if a.is_correct)

        elif q.question_type == 'fill_blank':
            answers_map = {}
            if raw_text:
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, dict):
                        answers_map = parsed
                except (ValueError, TypeError):
                    pass

            if answers_map:
                def _key(k):
                    try:
                        return (0, int(k))
                    except (TypeError, ValueError):
                        return (1, str(k))

                parts = []
                for key in sorted(answers_map.keys(), key=_key):
                    try:
                        idx = int(key)
                        label = f"Пропуск {idx + 1}"
                    except (TypeError, ValueError):
                        label = f"Пропуск {key}"
                    parts.append(f"{label}: {answers_map[key]}")
                user_answer = '; '.join(parts)
            else:
                user_answer = raw_text or '—'

            cfg_blanks = cfg.get('blanks', []) or []
            if cfg_blanks:
                correct_answer = ', '.join(str(b) for b in cfg_blanks)
            else:
                correct_answer = ', '.join(a.answer_text for a in q_answers if a.is_correct)

        elif q.question_type == 'matching':
            matches = {}
            if raw_text:
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, dict):
                        matches = parsed
                except (ValueError, TypeError):
                    pass

            if matches:
                user_answer = '; '.join(f"{k} → {v}" for k, v in matches.items())
            else:
                user_answer = raw_text or '—'

            cfg_pairs = cfg.get('pairs', []) or []
            if cfg_pairs:
                correct_answer = '; '.join(
                    f"{p.get('left', '')} → {p.get('right', '')}"
                    for p in cfg_pairs
                )
            else:
                correct_answer = ''

        elif q.question_type == 'ordering':
            user_answer = '—'
            if raw_text:
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, list):
                        user_answer = ' → '.join(str(x) for x in parsed)
                except (ValueError, TypeError):
                    pass
                if user_answer == '—':
                    user_answer = raw_text

            cfg_items = cfg.get('items', []) or []
            if cfg_items:
                correct_answer = ' → '.join(str(i.get('text', '')) for i in cfg_items)
            else:
                correct_answer = ''

        else:
            user_answer = raw_text or '—'
            correct_answer = ''

        items.append({
            'prompt': prompt,
            'answer': user_answer or '—',
            'correct_answer': correct_answer,
            'status': 'correct' if ans.is_correct else 'incorrect',
        })
    return items


def _format_exercise_answers(submission):
    raw = submission.student_answers
    if not raw:
        return []
    exercise = getattr(submission.module_item, 'exercise', None)
    if exercise is None:
        return []
    ex_type = exercise.exercise_type
    if hasattr(exercise, 'get_config'):
        cfg = exercise.get_config() or {}
    else:
        cfg = exercise.config or {}

    if isinstance(raw, dict):
        if isinstance(raw.get('answers'), list):
            raw = raw['answers']
        elif isinstance(raw.get('items'), list):
            raw = raw['items']
        else:
            raw = [{'index': k, 'value': v} for k, v in raw.items()]
    if not isinstance(raw, list):
        return []

    items = []

    if ex_type == 'word_scramble':
        words = cfg.get('words', []) or []
        for it in raw:
            if not isinstance(it, dict):
                continue
            idx = it.get('index', it.get('i', 0))
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = 0
            ans = _s(it.get('word') or it.get('answer') or it.get('value'))
            correct = ''
            hint = ''
            if 0 <= idx < len(words) and isinstance(words[idx], dict):
                correct = _s(words[idx].get('word'))
                hint = _s(words[idx].get('hint'))
            prompt = f"Слово #{idx + 1}"
            if hint:
                prompt += f" — подсказка: {hint}"
            items.append({
                'prompt': prompt,
                'answer': ans or '—',
                'correct_answer': correct,
                'status': _status(ans, correct),
            })

    elif ex_type == 'matching':
        pairs = cfg.get('pairs', []) or []
        for it in raw:
            if not isinstance(it, dict):
                continue
            left = _s(it.get('left') or it.get('left_item') or '')
            right = _s(it.get('right') or it.get('right_item') or '')

            li = it.get('left_index')
            if not left and li is not None:
                try:
                    li = int(li)
                    if 0 <= li < len(pairs) and isinstance(pairs[li], dict):
                        left = _s(pairs[li].get('left'))
                except (TypeError, ValueError):
                    pass
            ri = it.get('right_index')
            if not right and ri is not None:
                try:
                    ri = int(ri)
                    if 0 <= ri < len(pairs) and isinstance(pairs[ri], dict):
                        right = _s(pairs[ri].get('right'))
                except (TypeError, ValueError):
                    pass

            correct_right = ''
            for p in pairs:
                if isinstance(p, dict) and _s(p.get('left')).lower() == left.lower():
                    correct_right = _s(p.get('right'))
                    break

            items.append({
                'prompt': f"Соединить «{left or '—'}» с переводом",
                'answer': right or '—',
                'correct_answer': correct_right,
                'status': _status(right, correct_right),
            })

    elif ex_type == 'sentence_builder':
        sentences = cfg.get('sentences', []) or []
        for it in raw:
            if not isinstance(it, dict):
                continue
            idx = it.get('index', 0)
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = 0
            words = it.get('words') or it.get('sentence') or it.get('answer') or it.get('value')
            if isinstance(words, list):
                ans = ' '.join(_s(w) for w in words)
            else:
                ans = _s(words)
            correct = ''
            translation = ''
            if 0 <= idx < len(sentences) and isinstance(sentences[idx], dict):
                correct = _s(sentences[idx].get('text'))
                translation = _s(sentences[idx].get('translation'))
            prompt = f"Предложение #{idx + 1}"
            if translation:
                prompt += f" — перевод: {translation}"
            items.append({
                'prompt': prompt,
                'answer': ans or '—',
                'correct_answer': correct,
                'status': _status(ans, correct),
            })

    elif ex_type == 'fill_blanks':
        sentences = cfg.get('sentences', []) or []
        for it in raw:
            if not isinstance(it, dict):
                continue
            idx = it.get('index', 0)
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = 0
            ans = it.get('answers') or it.get('answer') or it.get('value')
            if isinstance(ans, list):
                ans_str = ', '.join(_s(a) for a in ans)
            else:
                ans_str = _s(ans)
            correct = ''
            sent_text = ''
            if 0 <= idx < len(sentences) and isinstance(sentences[idx], dict):
                correct = _s(sentences[idx].get('answer'))
                sent_text = _s(sentences[idx].get('text'))
            prompt = f"Пропуск #{idx + 1}"
            if sent_text:
                prompt += f" — {sent_text}"
            ok_variants = [v.strip().lower() for v in correct.split(',') if v.strip()]
            given = [v.strip().lower() for v in ans_str.split(',') if v.strip()]
            if ok_variants and given:
                st = 'correct' if all(g in ok_variants for g in given) else 'incorrect'
            else:
                st = 'unknown'
            items.append({
                'prompt': prompt,
                'answer': ans_str or '—',
                'correct_answer': correct,
                'status': st,
            })

    else:
        for it in raw:
            if isinstance(it, dict):
                parts = [f"{k}: {_s(v)}" for k, v in it.items()]
                items.append({
                    'prompt': '—',
                    'answer': '; '.join(parts),
                    'correct_answer': '',
                    'status': 'unknown',
                })
            else:
                items.append({
                    'prompt': '—',
                    'answer': _s(it),
                    'correct_answer': '',
                    'status': 'unknown',
                })
    return items


@teacher_required
def review_dashboard(request):
    qs = _teacher_submissions(request.user)

    pending = qs.filter(status=ReviewSubmission.STATUS_PENDING).order_by('submitted_at')

    courses = (
        Course.objects
        .filter(teacher=request.user, modules__items__review_submissions__isnull=False)
        .annotate(
            pending_count=Count(
                'modules__items__review_submissions',
                filter=Q(modules__items__review_submissions__status=ReviewSubmission.STATUS_PENDING),
                distinct=True,
            ),
        )
        .distinct()
        .order_by('-pending_count', 'title')
    )

    context = {
        'pending_submissions': pending,
        'pending_total': pending.count(),
        'total_submissions': qs.count(),
        'courses': courses,
        'reviewed_recent': qs.exclude(
            status=ReviewSubmission.STATUS_PENDING
        ).order_by('-reviewed_at')[:10],
    }
    return render(request, 'private_courses/review_dashboard.html', context)


@teacher_required
def course_submissions(request, course_pk):
    course = get_object_or_404(Course, pk=course_pk, teacher=request.user)

    base = _teacher_submissions(request.user).filter(
        module_item__module__course=course
    )

    status = request.GET.get('status', 'pending')
    submissions = base
    if status in dict(ReviewSubmission.STATUS_CHOICES):
        submissions = submissions.filter(status=status)
    submissions = submissions.order_by('-submitted_at')

    context = {
        'course': course,
        'submissions': submissions,
        'status_filter': status,
        'status_choices': ReviewSubmission.STATUS_CHOICES,
        'counts': {
            'pending': base.filter(status=ReviewSubmission.STATUS_PENDING).count(),
            'approved': base.filter(status=ReviewSubmission.STATUS_APPROVED).count(),
            'rejected': base.filter(status=ReviewSubmission.STATUS_REJECTED).count(),
        },
    }
    return render(request, 'private_courses/course_submissions.html', context)


@teacher_required
def submission_detail(request, pk):
    submission = get_object_or_404(_teacher_submissions(request.user), pk=pk)

    attempt = submission.attempt
    answers = []
    speaking_recordings = []

    if submission.exercise_attempt:
        answers = list(
            submission.exercise_attempt.item_attempts
            .select_related('exercise_item')
            .all()
        )
        speaking_recordings = list(
            submission.exercise_attempt.speaking_recordings.all().order_by('order')
        )
    elif submission.test_attempt:
        answers = list(
            submission.test_attempt.answers
            .select_related('question')
            .all()
        )

    exercise = getattr(submission.module_item, 'exercise', None)

    context = {
        'submission': submission,
        'attempt': attempt,
        'answers': answers,
        'display_answers': _format_student_answers(submission),
        'speaking_recordings': speaking_recordings,
        'exercise': exercise,
        'is_exercise': submission.exercise_attempt_id is not None,
        'is_test': submission.test_attempt_id is not None,
        'is_speaking': submission.is_speaking,
        'raw_answers': submission.student_answers or {},
    }
    return render(request, 'private_courses/submission_detail.html', context)


@teacher_required
@require_POST
def submission_action(request, pk):
    submission = get_object_or_404(_teacher_submissions(request.user), pk=pk)

    action = request.POST.get('action')
    comment = request.POST.get('comment', '').strip()[:3000]
    raw_score = request.POST.get('score', '')
    score = raw_score if raw_score not in ('', None) else None

    if action == 'approve':
        services.approve(submission, request.user, score=score, comment=comment)
        messages.success(request, 'Задание зачтено студенту.')
    elif action == 'reject':
        services.reject(submission, request.user, comment=comment)
        messages.info(request, 'Задание отмечено как «не зачтено».')
    elif action == 'grant_attempt':
        services.grant_attempt(submission, request.user, comment=comment)
        messages.info(request, 'Студенту выдана повторная попытка.')
    elif action == 'save':
        services.save_without_decision(submission, request.user, comment=comment, score=score)
        messages.success(request, 'Сохранено. Решение пока не вынесено.')
    else:
        messages.error(request, 'Неизвестное действие.')
        return redirect('private_courses:submission_detail', pk=submission.pk)

    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect('private_courses:review_dashboard')