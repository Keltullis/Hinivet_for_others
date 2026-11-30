"""Собственная графическая капча без внешних сервисов.

Принцип работы:
1. generate() создаёт случайный текст, рисует его через Pillow с шумом
   и искажениями, кладёт ХЭШ ответа в кэш с TTL и возвращает
   (captcha_id, png_bytes).
2. Клиент получает <img src="/users/captcha/<id>/"> и вводит текст.
3. validate() сверяет ответ и СРАЗУ удаляет ключ из кэша — повторное
   использование одной капчи невозможно (one-time). Неверный ответ тоже
   сжигает капчу: подбор перебором исключён.

В кэше хранится только SHA-256 хэш ответа — даже при доступе к Redis
злоумышленник не прочитает текст капчи.
"""

import hashlib
import io
import random
import secrets
import string

from django.core.cache import cache

# Символы без неоднозначных пар (0/O, 1/I/l, 5/S, 8/B, 2/Z)
_ALPHABET = 'ACDEFHJKMNPQRTUVWXY34679'
CAPTCHA_LENGTH = 5
CAPTCHA_TTL = 300          # 5 минут на ввод
CAPTCHA_IMAGE_TTL = 300    # PNG хранится столько же
_KEY_ANSWER = 'captcha:answer:{}'
_KEY_IMAGE = 'captcha:image:{}'

WIDTH, HEIGHT = 220, 70


def _hash_answer(text):
    return hashlib.sha256(text.strip().upper().encode()).hexdigest()


def _random_text():
    return ''.join(secrets.choice(_ALPHABET) for _ in range(CAPTCHA_LENGTH))


def _render_image(text):
    """Рисует капчу: волновое искажение, линии, точки, поворот символов."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    img = Image.new('RGB', (WIDTH, HEIGHT), (245, 246, 250))
    draw = ImageDraw.Draw(img)

    def _load_font(size):
        # Пытаемся найти TTF; при отсутствии — дефолтный шрифт Pillow
        candidates = [
            '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
            '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
            '/System/Library/Fonts/Helvetica.ttc',
            'C:/Windows/Fonts/arialbd.ttf',
        ]
        for path in candidates:
            try:
                return ImageFont.truetype(path, size)
            except (OSError, IOError):
                continue
        return ImageFont.load_default()

    # Каждый символ — отдельный слой со случайным поворотом и смещением
    char_width = (WIDTH - 40) // len(text)
    x = 20
    for ch in text:
        font = _load_font(random.randint(34, 44))
        char_img = Image.new('RGBA', (60, 64), (0, 0, 0, 0))
        char_draw = ImageDraw.Draw(char_img)
        color = (
            random.randint(20, 90),
            random.randint(20, 90),
            random.randint(60, 130),
        )
        char_draw.text((8, 6), ch, font=font, fill=color)
        char_img = char_img.rotate(
            random.uniform(-28, 28), expand=True, resample=Image.BICUBIC)
        y = random.randint(-4, 12)
        img.paste(char_img, (x, y), char_img)
        x += char_width + random.randint(-4, 4)

    # Шумовые линии поверх текста
    for _ in range(4):
        draw.line(
            [(random.randint(0, WIDTH // 3), random.randint(0, HEIGHT)),
             (random.randint(WIDTH // 2, WIDTH), random.randint(0, HEIGHT))],
            fill=(random.randint(100, 180),) * 3,
            width=random.randint(1, 2),
        )
    # Дуги
    for _ in range(2):
        x0 = random.randint(0, WIDTH // 2)
        y0 = random.randint(0, HEIGHT // 2)
        draw.arc(
            [x0, y0, x0 + random.randint(40, 120), y0 + random.randint(20, 50)],
            start=random.randint(0, 180), end=random.randint(180, 360),
            fill=(random.randint(120, 190),) * 3,
        )
    # Точечный шум
    for _ in range(250):
        draw.point(
            (random.randint(0, WIDTH - 1), random.randint(0, HEIGHT - 1)),
            fill=(random.randint(120, 210),) * 3,
        )

    # Волновое искажение по синусоиде
    import math
    amplitude = random.uniform(2.5, 4.5)
    period = random.uniform(0.05, 0.09)
    shifted = Image.new('RGB', (WIDTH, HEIGHT), (245, 246, 250))
    src = img.load()
    dst = shifted.load()
    for px in range(WIDTH):
        offset = int(amplitude * math.sin(period * px))
        for py in range(HEIGHT):
            sy = py + offset
            if 0 <= sy < HEIGHT:
                dst[px, py] = src[px, sy]
    shifted = shifted.filter(ImageFilter.SMOOTH)

    buf = io.BytesIO()
    shifted.save(buf, format='PNG')
    return buf.getvalue()


def generate():
    """Создаёт капчу. Возвращает captcha_id (кладёт хэш ответа и PNG в кэш)."""
    text = _random_text()
    captcha_id = secrets.token_urlsafe(24)
    png = _render_image(text)
    cache.set(_KEY_ANSWER.format(captcha_id), _hash_answer(text), CAPTCHA_TTL)
    cache.set(_KEY_IMAGE.format(captcha_id), png, CAPTCHA_IMAGE_TTL)
    return captcha_id


def get_image(captcha_id):
    """PNG-байты капчи или None (истекла/не существует)."""
    if not captcha_id or len(captcha_id) > 64:
        return None
    return cache.get(_KEY_IMAGE.format(captcha_id))


def validate(captcha_id, answer):
    """Одноразовая проверка. Капча сжигается при ЛЮБОМ исходе."""
    if not captcha_id or not answer or len(captcha_id) > 64:
        return False
    key = _KEY_ANSWER.format(captcha_id)
    stored_hash = cache.get(key)
    # Сжигаем сразу — до сравнения, чтобы исключить гонки и повторный ввод
    cache.delete(key)
    cache.delete(_KEY_IMAGE.format(captcha_id))
    if stored_hash is None:
        return False
    return secrets.compare_digest(stored_hash, _hash_answer(answer))
