"""boards/schemas.py — серверная валидация элементов доски.

Клиент присылает JSON, мы НИКОГДА не сохраняем его как есть: каждый тип
элемента собирается заново из проверенных полей. Всё лишнее отбрасывается,
числа ограничены разумными пределами, строки обрезаются, цвета — только #rrggbb.
"""

import math
import re
import uuid

COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')

KINDS = ('path', 'rect', 'ellipse', 'line', 'text', 'note', 'image')

COORD_LIMIT = 1_000_000       # мировые координаты
SIZE_LIMIT = 100_000          # ширина/высота объекта
MAX_POINTS = 4000             # точек в одном штрихе
MAX_TEXT = 4000               # символов в тексте / стикере
MAX_STROKE_WIDTH = 60
MIN_FONT, MAX_FONT = 8, 240

# Лимиты доски
MAX_ELEMENTS_PER_BOARD = 3000
MAX_DELETE_BATCH = 200


class ValidationError(ValueError):
    pass


def _num(value, lo, hi, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f'{name}: not a number')
    if not math.isfinite(value):
        raise ValidationError(f'{name}: not finite')
    if value < lo or value > hi:
        raise ValidationError(f'{name}: out of range')
    return round(float(value), 2)


def _color(value, name='color', default='#1a1a2e'):
    if value is None:
        return default
    if not isinstance(value, str) or not COLOR_RE.match(value):
        raise ValidationError(f'{name}: bad color')
    return value.lower()


def _optional_color(value, name):
    """Цвет заливки: '' = без заливки."""
    if value in (None, '', 'transparent'):
        return ''
    return _color(value, name)


def _text(value, max_len=MAX_TEXT):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValidationError('text: not a string')
    # Убираем управляющие символы, кроме перевода строки и таба
    cleaned = ''.join(ch for ch in value if ch == '\n' or ch == '\t' or ord(ch) >= 32)
    return cleaned[:max_len]


def _bool(value):
    return bool(value)


def validate_element_id(value):
    if not isinstance(value, str):
        raise ValidationError('id: not a string')
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise ValidationError('id: not a uuid')


def validate_element(raw, *, image_ids=None):
    """Вернуть (kind, data) — очищенное представление элемента.

    image_ids — множество UUID картинок, принадлежащих ЭТОЙ доске.
    Ссылка на любую другую картинку отклоняется.
    """
    if not isinstance(raw, dict):
        raise ValidationError('element: not an object')

    kind = raw.get('kind')
    if kind not in KINDS:
        raise ValidationError('kind: unknown')

    data = {}

    if kind == 'path':
        points = raw.get('points')
        if not isinstance(points, list) or len(points) < 1:
            raise ValidationError('points: empty')
        if len(points) > MAX_POINTS:
            raise ValidationError('points: too many')
        clean_points = []
        for p in points:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise ValidationError('points: bad point')
            clean_points.append([
                _num(p[0], -COORD_LIMIT, COORD_LIMIT, 'px'),
                _num(p[1], -COORD_LIMIT, COORD_LIMIT, 'py'),
            ])
        data['points'] = clean_points
        data['color'] = _color(raw.get('color'))
        data['stroke'] = _num(raw.get('stroke', 3), 1, MAX_STROKE_WIDTH, 'stroke')
        data['opacity'] = _num(raw.get('opacity', 1), 0.05, 1, 'opacity')

    elif kind in ('rect', 'ellipse'):
        data['x'] = _num(raw.get('x'), -COORD_LIMIT, COORD_LIMIT, 'x')
        data['y'] = _num(raw.get('y'), -COORD_LIMIT, COORD_LIMIT, 'y')
        data['w'] = _num(raw.get('w'), 1, SIZE_LIMIT, 'w')
        data['h'] = _num(raw.get('h'), 1, SIZE_LIMIT, 'h')
        data['color'] = _color(raw.get('color'))
        data['fill'] = _optional_color(raw.get('fill'), 'fill')
        data['stroke'] = _num(raw.get('stroke', 3), 1, MAX_STROKE_WIDTH, 'stroke')

    elif kind == 'line':
        data['x'] = _num(raw.get('x'), -COORD_LIMIT, COORD_LIMIT, 'x')
        data['y'] = _num(raw.get('y'), -COORD_LIMIT, COORD_LIMIT, 'y')
        data['x2'] = _num(raw.get('x2'), -COORD_LIMIT, COORD_LIMIT, 'x2')
        data['y2'] = _num(raw.get('y2'), -COORD_LIMIT, COORD_LIMIT, 'y2')
        data['color'] = _color(raw.get('color'))
        data['stroke'] = _num(raw.get('stroke', 3), 1, MAX_STROKE_WIDTH, 'stroke')
        data['arrow'] = _bool(raw.get('arrow', False))

    elif kind == 'text':
        data['x'] = _num(raw.get('x'), -COORD_LIMIT, COORD_LIMIT, 'x')
        data['y'] = _num(raw.get('y'), -COORD_LIMIT, COORD_LIMIT, 'y')
        data['text'] = _text(raw.get('text'))
        if not data['text'].strip():
            raise ValidationError('text: empty')
        data['color'] = _color(raw.get('color'))
        data['size'] = _num(raw.get('size', 24), MIN_FONT, MAX_FONT, 'size')

    elif kind == 'note':
        data['x'] = _num(raw.get('x'), -COORD_LIMIT, COORD_LIMIT, 'x')
        data['y'] = _num(raw.get('y'), -COORD_LIMIT, COORD_LIMIT, 'y')
        data['w'] = _num(raw.get('w', 220), 60, SIZE_LIMIT, 'w')
        data['h'] = _num(raw.get('h', 160), 60, SIZE_LIMIT, 'h')
        data['text'] = _text(raw.get('text'))
        data['color'] = _color(raw.get('color'), default='#fff3a3')

    elif kind == 'image':
        image_id = raw.get('image')
        try:
            image_uuid = str(uuid.UUID(str(image_id)))
        except (ValueError, TypeError):
            raise ValidationError('image: bad id')
        if image_ids is not None and image_uuid not in image_ids:
            raise ValidationError('image: not on this board')
        data['image'] = image_uuid
        data['x'] = _num(raw.get('x'), -COORD_LIMIT, COORD_LIMIT, 'x')
        data['y'] = _num(raw.get('y'), -COORD_LIMIT, COORD_LIMIT, 'y')
        data['w'] = _num(raw.get('w'), 4, SIZE_LIMIT, 'w')
        data['h'] = _num(raw.get('h'), 4, SIZE_LIMIT, 'h')

    return kind, data


def validate_live_stroke(raw):
    """Промежуточные точки штриха (не сохраняются, только ретранслируются)."""
    points = raw.get('pts')
    if not isinstance(points, list) or len(points) > 200:
        raise ValidationError('pts')
    clean = []
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise ValidationError('pts: bad point')
        clean.append([
            _num(p[0], -COORD_LIMIT, COORD_LIMIT, 'px'),
            _num(p[1], -COORD_LIMIT, COORD_LIMIT, 'py'),
        ])
    return {
        'id': validate_element_id(raw.get('id')),
        'pts': clean,
        'color': _color(raw.get('color')),
        'stroke': _num(raw.get('stroke', 3), 1, MAX_STROKE_WIDTH, 'stroke'),
        'opacity': _num(raw.get('opacity', 1), 0.05, 1, 'opacity'),
        'start': _bool(raw.get('start', False)),
    }


def validate_drag(raw):
    """Предпросмотр перетаскивания: id элементов + смещение (не сохраняется)."""
    ids = raw.get('ids')
    if not isinstance(ids, list) or not ids or len(ids) > 50:
        raise ValidationError('ids')
    return {
        'ids': [validate_element_id(i) for i in ids],
        'dx': _num(raw.get('dx', 0), -COORD_LIMIT, COORD_LIMIT, 'dx'),
        'dy': _num(raw.get('dy', 0), -COORD_LIMIT, COORD_LIMIT, 'dy'),
    }
