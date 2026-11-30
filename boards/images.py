"""boards/images.py — безопасная обработка загружаемых картинок.

Что делаем с любым файлом от пользователя:
1. ограничиваем размер до чтения (MAX_UPLOAD_BYTES);
2. открываем через Pillow и проверяем, что это картинка допустимого формата
   (расширению и Content-Type не верим — только содержимому);
3. отклоняем «бомбы» по количеству пикселей ДО декодирования;
4. уменьшаем до MAX_SIDE px и перекодируем в WebP — на выходе всегда наш
   собственный файл без EXIF/метаданных/скриптов в SVG и т.п.;
5. лимитируем количество и суммарный объём картинок на доске.
"""

from io import BytesIO

from django.core.files.base import ContentFile
from django.db.models import Sum
from PIL import Image, ImageOps, UnidentifiedImageError

from .models import BoardImage

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 40_000_000               # ~6300x6300
MAX_SIDE = 1600
ALLOWED_FORMATS = {'JPEG', 'PNG', 'GIF', 'WEBP', 'BMP'}

MAX_IMAGES_PER_BOARD = 80
MAX_TOTAL_IMAGE_BYTES = 60 * 1024 * 1024


class ImageError(ValueError):
    pass


def check_board_quota(board):
    qs = BoardImage.objects.filter(board=board)
    count = qs.count()
    total = qs.aggregate(total=Sum('size_bytes'))['total'] or 0
    if count >= MAX_IMAGES_PER_BOARD:
        raise ImageError('На доске слишком много картинок.')
    if total >= MAX_TOTAL_IMAGE_BYTES:
        raise ImageError('Исчерпан лимит объёма картинок на этой доске.')


def process_upload(uploaded_file):
    """Вернуть (webp_bytes, width, height) или бросить ImageError."""
    if uploaded_file.size > MAX_UPLOAD_BYTES:
        raise ImageError('Файл больше 15 МБ.')

    raw = uploaded_file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ImageError('Файл больше 15 МБ.')

    try:
        probe = Image.open(BytesIO(raw))
        fmt = (probe.format or '').upper()
        if fmt not in ALLOWED_FORMATS:
            raise ImageError('Поддерживаются JPEG, PNG, GIF, WebP и BMP.')
        w, h = probe.size
        if w * h > MAX_PIXELS or w < 1 or h < 1:
            raise ImageError('Слишком большое изображение.')
        probe.verify()
    except UnidentifiedImageError:
        raise ImageError('Это не изображение.')
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ImageError('Файл повреждён или не поддерживается.')

    try:
        img = Image.open(BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        if getattr(img, 'is_animated', False):
            img.seek(0)
        has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
        img = img.convert('RGBA' if has_alpha else 'RGB')
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)

        out = BytesIO()
        img.save(out, format='WEBP', quality=82, method=4)
        if out.tell() > 1_500_000:
            out = BytesIO()
            img.save(out, format='WEBP', quality=65, method=4)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ImageError('Не удалось обработать изображение.')

    return out.getvalue(), img.width, img.height


def store_image(board, user, uploaded_file):
    check_board_quota(board)
    data, width, height = process_upload(uploaded_file)

    image = BoardImage(board=board, uploaded_by=user, width=width, height=height, size_bytes=len(data))
    image.file.save('image.webp', ContentFile(data), save=False)
    image.save()
    return image
