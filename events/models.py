"""Глобальные ивенты платформы: массовые квизы-чемпионаты для всех пользователей.

Создаёт и проводит модератор. Участвуют все: студенты и преподаватели.
Все итоги сохраняются (EventParticipant / EventAnswer) и доступны после ивента.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class Event(models.Model):
    """Ивент-чемпионат: например, общий квиз на 1000+ участников."""

    TYPE_QUIZ = 'quiz'
    TYPE_CHOICES = [
        (TYPE_QUIZ, 'Квиз-чемпионат'),
    ]

    STATUS_DRAFT = 'draft'
    STATUS_ANNOUNCED = 'announced'
    STATUS_LIVE = 'live'
    STATUS_FINISHED = 'finished'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Черновик'),
        (STATUS_ANNOUNCED, 'Анонсирован'),
        (STATUS_LIVE, 'Идёт'),
        (STATUS_FINISHED, 'Завершён'),
    ]

    title = models.CharField('Название', max_length=200)
    description = models.TextField('Описание', blank=True)
    event_type = models.CharField('Тип', max_length=20, choices=TYPE_CHOICES, default=TYPE_QUIZ)
    status = models.CharField('Статус', max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    prize_note = models.CharField('Приз / что на кону', max_length=250, blank=True)

    scheduled_at = models.DateTimeField('Начало')
    started_at = models.DateTimeField('Фактический старт', null=True, blank=True)
    finished_at = models.DateTimeField('Завершение', null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='created_events', verbose_name='Создатель',
    )

    # Состояние живой игры (для переподключений)
    current_question_index = models.IntegerField('Текущий вопрос', default=-1)
    question_started_at = models.DateTimeField('Вопрос запущен', null=True, blank=True)
    question_revealed = models.BooleanField('Ответ показан', default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Ивент'
        verbose_name_plural = 'Ивенты'
        ordering = ['-scheduled_at']

    def __str__(self):
        return self.title

    @property
    def is_joinable(self):
        return self.status in (self.STATUS_ANNOUNCED, self.STATUS_LIVE)

    @property
    def questions_count(self):
        return self.questions.count()

    @property
    def participants_count(self):
        return self.participants.count()


class EventQuestion(models.Model):
    """Вопрос ивент-квиза. Варианты хранятся JSON-списком
    [{"text": str, "is_correct": bool}, ...] — как в живых уроках."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='questions')
    text = models.TextField('Вопрос')
    options = models.JSONField('Варианты', default=list)
    time_limit = models.PositiveIntegerField('Секунд на ответ', default=20)
    points = models.PositiveIntegerField('Максимум баллов', default=1000)
    order = models.PositiveIntegerField('Порядок', default=0)

    class Meta:
        verbose_name = 'Вопрос ивента'
        verbose_name_plural = 'Вопросы ивентов'
        ordering = ['order']

    def __str__(self):
        return f'{self.event_id}#{self.order}: {self.text[:40]}'

    @property
    def correct_index(self):
        for i, o in enumerate(self.options):
            if o.get('is_correct'):
                return i
        return -1


class EventParticipant(models.Model):
    """Участие пользователя в ивенте. Итоги сохраняются навсегда."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='participants')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='event_participations',
    )
    score = models.PositiveIntegerField('Баллы', default=0)
    correct_count = models.PositiveIntegerField('Верных ответов', default=0)
    rank = models.PositiveIntegerField('Итоговое место', null=True, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Участник ивента'
        verbose_name_plural = 'Участники ивентов'
        unique_together = [('event', 'user')]
        ordering = ['-score']

    def __str__(self):
        return f'{self.user} @ {self.event}'


class EventAnswer(models.Model):
    """Ответ участника на вопрос — для честной статистики и разборов."""

    participant = models.ForeignKey(EventParticipant, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(EventQuestion, on_delete=models.CASCADE, related_name='answers')
    option_index = models.IntegerField('Выбранный вариант')
    is_correct = models.BooleanField('Верно', default=False)
    points_awarded = models.PositiveIntegerField('Начислено баллов', default=0)
    answered_in = models.FloatField('Секунд на ответ', default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Ответ на вопрос ивента'
        verbose_name_plural = 'Ответы на вопросы ивентов'
        unique_together = [('participant', 'question')]

    def __str__(self):
        return f'{self.participant} → q{self.question_id} ({self.option_index})'


# ============================================================
# КОСМЕТИЧЕСКИЕ НАГРАДЫ (рамки аватара, баннеры профиля)
# ============================================================

# Каталог косметики — определяется кодом, чтобы CSS жил рядом с наградой.
COSMETIC_FRAMES = {
    'frame_gold': {
        'name': 'Золото чемпиона',
        'desc': 'За 1 место в ивенте',
        'css': 'conic-gradient(from 0deg, #ffd700, #fff3b0, #f2a91e, #ffd700)',
    },
    'frame_silver': {
        'name': 'Серебро арены',
        'desc': 'За 2 место в ивенте',
        'css': 'conic-gradient(from 0deg, #e8e8f0, #ffffff, #9aa2b8, #e8e8f0)',
    },
    'frame_bronze': {
        'name': 'Бронзовая слава',
        'desc': 'За 3 место в ивенте',
        'css': 'conic-gradient(from 0deg, #cd7f32, #ffd8a8, #a05a20, #cd7f32)',
    },
}

COSMETIC_BANNERS = {
    'banner_champion': {
        'name': 'Знамя чемпиона',
        'desc': 'За 1 место в ивенте',
        'css': ('radial-gradient(circle at 80% 20%, rgba(255,255,255,.25), transparent 45%), '
                'linear-gradient(120deg, #b8860b 0%, #ffd700 55%, #f2a91e 100%)'),
    },
    'banner_arena': {
        'name': 'Ночная арена',
        'desc': 'За 2-3 место в ивенте',
        'css': ('radial-gradient(circle at 15% 85%, rgba(242,169,30,.35), transparent 45%), '
                'linear-gradient(120deg, #16171f 0%, #2a2313 60%, #57430f 100%)'),
    },
    'banner_top10': {
        'name': 'Топ-10 арены',
        'desc': 'За место в топ-10 ивента',
        'css': ('radial-gradient(circle at 85% 15%, rgba(124,106,255,.4), transparent 50%), '
                'linear-gradient(120deg, #1b1c26 0%, #33306b 60%, #7c6aff 100%)'),
    },
}

# Награды по местам: (xp, [коды косметики])
RANK_REWARDS = {
    1: (500, ['frame_gold', 'banner_champion']),
    2: (400, ['frame_silver', 'banner_arena']),
    3: (300, ['frame_bronze', 'banner_arena']),
}
TOP10_REWARD = (150, ['banner_top10'])  # места 4-10


class UserCosmetic(models.Model):
    """Косметика пользователя, полученная за ивенты."""

    KIND_FRAME = 'frame'
    KIND_BANNER = 'banner'
    KIND_CHOICES = [(KIND_FRAME, 'Рамка аватара'), (KIND_BANNER, 'Баннер профиля')]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='cosmetics',
    )
    kind = models.CharField('Тип', max_length=10, choices=KIND_CHOICES)
    code = models.CharField('Код', max_length=40)
    is_active = models.BooleanField('Включена', default=False)
    source_event = models.ForeignKey(
        Event, on_delete=models.SET_NULL, null=True, blank=True, related_name='granted_cosmetics',
    )
    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Косметика пользователя'
        verbose_name_plural = 'Косметика пользователей'
        unique_together = [('user', 'kind', 'code')]

    def __str__(self):
        return f'{self.user} · {self.code}'

    @property
    def info(self):
        catalog = COSMETIC_FRAMES if self.kind == self.KIND_FRAME else COSMETIC_BANNERS
        return catalog.get(self.code, {'name': self.code, 'desc': '', 'css': ''})


class EventRewardGrant(models.Model):
    """Журнал наград за ивент: сколько XP и какая косметика выданы."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='reward_grants')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='event_rewards',
    )
    rank = models.PositiveIntegerField('Место')
    xp_awarded = models.PositiveIntegerField('XP', default=0)
    cosmetics = models.JSONField('Косметика', default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Награда за ивент'
        verbose_name_plural = 'Награды за ивенты'
        unique_together = [('event', 'user')]

    def __str__(self):
        return f'{self.user} #{self.rank} @ {self.event}'


def _grant_xp(user, amount):
    """Начисляет XP в профиль студента, если он есть (преподаватели без профиля — пропуск)."""
    try:
        from students.models import StudentProfile
        profile = StudentProfile.objects.filter(user=user).first()
        if profile:
            profile.add_xp(amount)
            return True
    except Exception as exc:  # noqa: BLE001
        print(f'[events] grant xp error: {exc!r}')
    return False


def award_top10(event):
    """Выдаёт награды топ-10 участникам завершённого ивента (идемпотентно)."""
    top = list(
        event.participants.filter(rank__isnull=False, rank__lte=10)
        .select_related('user').order_by('rank')
    )
    results = []
    for p in top:
        if EventRewardGrant.objects.filter(event=event, user=p.user).exists():
            continue
        xp, cosmetic_codes = RANK_REWARDS.get(p.rank, TOP10_REWARD)
        _grant_xp(p.user, xp)
        granted = []
        for code in cosmetic_codes:
            kind = UserCosmetic.KIND_FRAME if code in COSMETIC_FRAMES else UserCosmetic.KIND_BANNER
            _, created = UserCosmetic.objects.get_or_create(
                user=p.user, kind=kind, code=code,
                defaults={'source_event': event},
            )
            if created:
                granted.append(code)
        EventRewardGrant.objects.create(
            event=event, user=p.user, rank=p.rank, xp_awarded=xp, cosmetics=granted,
        )
        results.append({'user_id': p.user_id, 'rank': p.rank, 'xp': xp, 'cosmetics': granted})
    return results


def finalize_event_ranks(event):
    """Проставляет итоговые места по баллам (при равенстве — кто раньше набрал)."""
    participants = list(
        event.participants.order_by('-score', '-correct_count', 'joined_at')
    )
    for i, p in enumerate(participants, start=1):
        p.rank = i
    EventParticipant.objects.bulk_update(participants, ['rank'])
    event.status = Event.STATUS_FINISHED
    event.finished_at = timezone.now()
    event.save(update_fields=['status', 'finished_at'])
    try:
        award_top10(event)
    except Exception as exc:  # noqa: BLE001
        print(f'[events] award_top10 error: {exc!r}')
    return participants
