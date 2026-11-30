from django import template
import json

register = template.Library()


@register.filter
def mod_color_class(value):
    """Возвращает класс цвета для модуля (0-5)"""
    try:
        idx = int(value) % 6
    except (ValueError, TypeError):
        idx = 0
    
    colors = ['0', '1', '2', '3', '4', '5']
    return colors[idx]


@register.filter
def mod_color_idx(value):
    """Возвращает индекс цвета для модуля (0-5)"""
    try:
        idx = int(value) % 6
    except (ValueError, TypeError):
        idx = 0
    return idx


@register.filter
def get_item(dictionary, key):
    """Получить элемент из словаря по ключу"""
    try:
        return dictionary.get(key)
    except (AttributeError, TypeError):
        return None


@register.filter
def modulo(num, val):
    """Возвращает остаток от деления num на val"""
    try:
        return num % val
    except (ValueError, TypeError):
        return 0


@register.filter
def format_time(seconds):
    """Форматирует секунды в человекочитаемый формат"""
    if not seconds:
        return "--"
    try:
        seconds = int(seconds)
        if seconds < 60:
            return f"{seconds} сек"
        elif seconds < 3600:
            minutes = seconds // 60
            secs = seconds % 60
            if secs == 0:
                return f"{minutes} мин"
            return f"{minutes} мин {secs} сек"
        else:
            hours = seconds // 3600
            minutes = (seconds % 3600) // 60
            return f"{hours} ч {minutes} мин"
    except (ValueError, TypeError):
        return "--"


@register.filter
def format_ordering_answer(value):
    """Форматирует JSON массив порядка в читаемый вид"""
    try:
        if isinstance(value, str):
            data = json.loads(value)
        else:
            data = value
        
        if isinstance(data, list):
            return " → ".join(data)
        elif isinstance(data, dict):
            items = list(data.items())
            items.sort(key=lambda x: int(x[1]) if str(x[1]).isdigit() else 0)
            return " → ".join([item[0] for item in items])
        return str(value)
    except:
        return value


@register.filter
def format_matching_answer(value):
    """Форматирует JSON объект сопоставления в читаемый вид"""
    try:
        if isinstance(value, str):
            data = json.loads(value)
        else:
            data = value
        
        if isinstance(data, dict):
            pairs = [f"{k} → {v}" for k, v in data.items()]
            return ", ".join(pairs)
        return str(value)
    except:
        return value


@register.filter
def format_fill_blank_answer(value):
    """Форматирует JSON ответ для fill_blank в читаемый вид"""
    try:
        if isinstance(value, str):
            data = json.loads(value)
        else:
            data = value
        
        if isinstance(data, dict):
            blanks = [f"Пропуск {int(k)+1}: {v}" for k, v in data.items()]
            return ", ".join(blanks)
        return str(value)
    except:
        return value


@register.filter
def truncate_text(value, length=100):
    """Обрезает текст до указанной длины"""
    try:
        length = int(length)
        if len(value) > length:
            return value[:length] + "..."
        return value
    except (ValueError, TypeError, AttributeError):
        return value