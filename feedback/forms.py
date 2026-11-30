from django import forms

from .models import Feedback, Idea, MAX_ATTACHMENTS


class FeedbackForm(forms.ModelForm):
    class Meta:
        model = Feedback
        fields = ["category", "message"]
        widgets = {
            "category": forms.RadioSelect(),
            "message": forms.Textarea(
                attrs={
                    "rows": 5,
                    "placeholder": "Расскажите нам, что вы думаете...",
                }
            ),
        }

    def clean_message(self):
        message = (self.cleaned_data.get("message") or "").strip()
        if not message:
            raise forms.ValidationError("Пожалуйста, напишите сообщение.")
        return message


class IdeaForm(forms.ModelForm):
    class Meta:
        model = Idea
        fields = ["title", "description"]
        widgets = {
            "title": forms.TextInput(
                attrs={"placeholder": "Краткое, описательное название", "maxlength": 150}
            ),
            "description": forms.Textarea(
                attrs={"rows": 4, "placeholder": "Любые дополнительные сведения..."}
            ),
        }

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if not title:
            raise forms.ValidationError("Пожалуйста, укажите название идеи.")
        return title


# Максимальный размер одного вложения (5 МБ)
MAX_ATTACHMENT_SIZE = 5 * 1024 * 1024


def validate_attachments(files):
    """
    Проверяет список загруженных файлов: не больше MAX_ATTACHMENTS штук,
    только настоящие изображения, каждое не больше MAX_ATTACHMENT_SIZE.

    Безопасность: content_type приходит от клиента и легко подделывается,
    поэтому дополнительно проверяем сам файл через Pillow (как ImageField).
    Возвращает очищенный список файлов.
    """
    from PIL import Image

    files = [f for f in files if f]
    if len(files) > MAX_ATTACHMENTS:
        raise forms.ValidationError(
            f"Можно прикрепить не более {MAX_ATTACHMENTS} фото."
        )
    for f in files:
        if f.size > MAX_ATTACHMENT_SIZE:
            raise forms.ValidationError(
                "Каждое изображение должно быть не больше 5 МБ."
            )
        content_type = getattr(f, "content_type", "") or ""
        if not content_type.startswith("image/"):
            raise forms.ValidationError("Прикреплять можно только изображения.")
        # Проверяем содержимое файла, а не только заголовок клиента
        try:
            image = Image.open(f)
            image.verify()
        except Exception:
            raise forms.ValidationError(
                "Файл повреждён или не является изображением."
            )
        finally:
            f.seek(0)
    return files
