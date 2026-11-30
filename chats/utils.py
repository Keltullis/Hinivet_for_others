"""Утилиты чатов: сжатие изображений и нормализация текста сообщений."""
import io
import re
from pathlib import Path

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

# --- изображения ---
MAX_IMAGE_DIMENSION = 1600
JPEG_QUALITY = 82

# --- текст сообщения ---
MAX_CONSECUTIVE_NEWLINES = 2   # максимум 2 переноса подряд (= одна пустая строка)
MAX_SPACES_RUN = 3             # максимум 3 пробела/таба подряд
MAX_MESSAGE_LENGTH = 5000      # жёсткий лимит на длину


def compress_image(uploaded_file, max_dim=MAX_IMAGE_DIMENSION, quality=JPEG_QUALITY):
    """
    Сжимает изображение: ресайзит до max_dim по большей стороне,
    сохраняет в JPEG с качеством quality.
    Возвращает ContentFile или None, если сжать нельзя (GIF / не изображение).
    """
    try:
        img = Image.open(uploaded_file)
        img = ImageOps.exif_transpose(img)
    except Exception:
        return None

    fmt = (img.format or '').upper()
    if fmt == 'GIF':
        return None  # анимация — не трогаем

    # Приводим к RGB (прозрачность заливаем белым)
    if img.mode in ('RGBA', 'LA', 'P'):
        if img.mode == 'P':
            img = img.convert('RGBA')
        background = Image.new('RGB', img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1] if img.mode in ('RGBA', 'LA') else None)
        img = background
    elif img.mode != 'RGB':
        img = img.convert('RGB')

    w, h = img.size
    if max(w, h) > max_dim:
        if w >= h:
            new_size = (max_dim, int(h * max_dim / w))
        else:
            new_size = (int(w * max_dim / h), max_dim)
        img = img.resize(new_size, Image.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=quality, optimize=True)
    buf.seek(0)

    stem = Path(uploaded_file.name).stem[:60] or 'image'
    return ContentFile(buf.read(), name=f'{stem}.jpg')


def normalize_message_text(text):
    """
    Нормализует текст сообщения:

    - приводит \\r\\n и \\r к \\n;
    - схлопывает 3+ переносов подряд до 2 (одна пустая строка между абзацами);
    - убирает trailing пробелы/табы в каждой строке;
    - схлопывает 4+ пробелов/табов подряд до 3;
    - обрезает краевые пробелы и переносы;
    - режет по MAX_MESSAGE_LENGTH символов (защита от обхода клиентского maxlength).
    """
    if not text:
        return ''

    text = text.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'\n{%d,}' % (MAX_CONSECUTIVE_NEWLINES + 1),
                  '\n' * MAX_CONSECUTIVE_NEWLINES, text)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'[ \t]{%d,}' % (MAX_SPACES_RUN + 1),
                  ' ' * MAX_SPACES_RUN, text)
    text = text.strip()
    return text[:MAX_MESSAGE_LENGTH]