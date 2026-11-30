from django import forms
from django.utils import timezone

from teachers.models import TeacherMaterial

from .models import LiveLesson

MAX_MATERIALS = 5


class LiveLessonForm(forms.ModelForm):
    """Форма создания/редактирования живого урока.

    Дата и время вводятся отдельными полями (так удобнее и привычнее),
    но в модель сохраняется единый aware-datetime scheduled_at.
    """

    scheduled_date = forms.DateField(
        label="Дата проведения",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    start_time = forms.TimeField(
        label="Время начала",
        widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        input_formats=["%H:%M", "%H:%M:%S"],
    )
    materials = forms.ModelMultipleChoiceField(
        queryset=TeacherMaterial.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Прикреплённые материалы",
    )
    # Часовой пояс браузера преподавателя (IANA, например "Asia/Yekaterinburg").
    # Заполняется автоматически скриптом в шаблоне. Благодаря этому «12:00»
    # означает 12:00 ПО ЧАСАМ ПРЕПОДАВАТЕЛЯ, а не по TIME_ZONE сервера.
    tz_name = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = LiveLesson
        fields = [
            "conference_url",
            "title",
            "description",
            "duration_minutes",
            "materials",
        ]
        widgets = {
            "conference_url": forms.URLInput(
                attrs={"placeholder": "https://zoom.us/j/..."}
            ),
            "title": forms.TextInput(attrs={"placeholder": "Название урока"}),
            "description": forms.Textarea(
                attrs={"rows": 4, "placeholder": "О чём будет урок"}
            ),
            "duration_minutes": forms.NumberInput(
                attrs={"min": 10, "max": 600, "placeholder": "60"}
            ),
        }

    def __init__(self, *args, teacher=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Длительность — необязательная: преподаватель не обязан знать заранее,
        # сколько продлится урок. Пусто = 60 минут по умолчанию.
        self.fields["duration_minutes"].required = False
        if teacher is not None:
            self.fields["materials"].queryset = TeacherMaterial.objects.filter(
                teacher=teacher
            ).select_related("category")
        # При редактировании — разложить scheduled_at обратно на дату и время
        if self.instance.pk and self.instance.scheduled_at:
            local = timezone.localtime(self.instance.scheduled_at)
            self.fields["scheduled_date"].initial = local.date()
            self.fields["start_time"].initial = local.time().strftime("%H:%M")

    def clean_materials(self):
        materials = self.cleaned_data.get("materials")
        if materials and materials.count() > MAX_MATERIALS:
            raise forms.ValidationError(
                f"Можно прикрепить не более {MAX_MATERIALS} материалов."
            )
        return materials

    def clean_duration_minutes(self):
        duration = self.cleaned_data.get("duration_minutes") or 60
        if duration < 10:
            raise forms.ValidationError("Минимальная длительность — 10 минут.")
        if duration > 600:
            raise forms.ValidationError("Максимальная длительность — 10 часов.")
        return duration

    def _teacher_timezone(self):
        """Часовой пояс преподавателя из скрытого поля, иначе — серверный."""
        tzname = (self.cleaned_data.get("tz_name") or "").strip()
        if tzname:
            try:
                from zoneinfo import ZoneInfo

                return ZoneInfo(tzname)
            except Exception:
                pass
        return timezone.get_current_timezone()

    def clean(self):
        cleaned = super().clean()
        date = cleaned.get("scheduled_date")
        time = cleaned.get("start_time")
        if date and time:
            naive = timezone.datetime.combine(date, time)
            scheduled_at = timezone.make_aware(naive, self._teacher_timezone())
            # Нельзя планировать урок в прошлом (с запасом 5 минут,
            # чтобы можно было создать урок «прямо сейчас»)
            if scheduled_at < timezone.now() - timezone.timedelta(minutes=5):
                self.add_error(
                    "scheduled_date",
                    "Нельзя запланировать урок в прошлом. Проверьте дату и время.",
                )
            cleaned["scheduled_at"] = scheduled_at
        return cleaned

    def save(self, commit=True):
        lesson = super().save(commit=False)
        if "scheduled_at" in self.cleaned_data:
            lesson.scheduled_at = self.cleaned_data["scheduled_at"]
        if commit:
            lesson.save()
            self.save_m2m()
        return lesson
