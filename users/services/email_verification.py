"""Подтверждение email 6-значным кодом (регистрация и сброс пароля).

Флоу «код до создания аккаунта»:
1. start_registration(): данные формы (пароль — уже хэшированный!)
   сохраняются в кэш под одноразовым токеном, на почту летит код.
   Аккаунт в БД НЕ создаётся, username/email не блокируются мусором.
2. verify_code(): сверка кода. Максимум VERIFY_MAX_ATTEMPTS попыток,
   потом токен сжигается. Код хранится как SHA-256 хэш.
3. При успехе данные возвращаются вызывающему коду для создания аккаунта.

Аналогично для сброса пароля: start_password_reset() / verify_code().
"""

import hashlib
import logging
import secrets

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives

logger = logging.getLogger(__name__)

CODE_TTL = 600            # 10 минут на ввод кода
VERIFY_MAX_ATTEMPTS = 5   # попыток ввода, затем всё заново
RESEND_COOLDOWN = 60      # не чаще одного письма в минуту на email

_KEY_PENDING = 'emailverify:pending:{}'   # token -> {purpose, code_hash, attempts, data}
_KEY_COOLDOWN = 'emailverify:cooldown:{}' # email -> 1


class VerificationError(Exception):
    """Ошибка процесса подтверждения (текст безопасен для показа)."""


def _hash_code(code):
    return hashlib.sha256(str(code).strip().encode()).hexdigest()


def _generate_code():
    return f'{secrets.randbelow(1_000_000):06d}'


def _send_code_email(email, code, purpose):
    if purpose == 'register':
        subject = 'Ваш код подтверждения — Hinivet'
        title = 'Подтвердите почту'
        intro = ('Вы регистрируетесь на Hinivet — платформе для изучения '
                 'иностранных языков. Введите этот код на странице регистрации:')
    else:
        subject = 'Код восстановления пароля — Hinivet'
        title = 'Восстановление пароля'
        intro = ('Вы запросили восстановление пароля на Hinivet. '
                 'Введите этот код на странице восстановления:')

    # текстовая версия — фолбэк для клиентов без HTML
    text_body = (
        f'{title}\n\n'
        f'{intro}\n\n'
        f'Ваш код: {code}\n\n'
        f'Код действует 10 минут. Если это были не вы — '
        f'просто проигнорируйте это письмо.'
    )

    # HTML-версия: инлайновые стили и табличная вёрстка —
    # единственное, что стабильно работает в почтовых клиентах
    html_body = f'''\
<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width"></head>
<body style="margin:0;padding:0;background-color:#F4F1FC;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#F4F1FC;padding:32px 16px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;">

        <!-- шапка -->
        <tr><td align="center" style="padding-bottom:24px;">
          <span style="font-family:Arial,Helvetica,sans-serif;font-size:26px;font-weight:800;color:#6D28D9;letter-spacing:.5px;">Hinivet</span><br>
          <span style="font-family:Arial,Helvetica,sans-serif;font-size:12px;color:#6A6183;">учи языки играючи</span>
        </td></tr>

        <!-- карточка -->
        <tr><td style="background-color:#FFFFFF;border-radius:20px;padding:36px 32px;border:1px solid #E9E4F7;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            <tr><td align="center" style="font-family:Arial,Helvetica,sans-serif;">
              <h1 style="margin:0 0 14px;font-size:21px;color:#17102B;font-weight:800;">{title}</h1>
              <p style="margin:0 0 26px;font-size:14px;line-height:1.6;color:#6A6183;">{intro}</p>

              <!-- код -->
              <table role="presentation" cellpadding="0" cellspacing="0" align="center" style="margin:0 auto 26px;">
                <tr><td style="background-color:#F6F3FD;border:1px solid #DCD3F2;border-radius:14px;padding:18px 36px;">
                  <span style="font-family:'Courier New',monospace;font-size:34px;font-weight:800;letter-spacing:10px;color:#6D28D9;">{code}</span>
                </td></tr>
              </table>

              <p style="margin:0;font-size:13px;line-height:1.6;color:#6A6183;">
                Код действует <strong style="color:#17102B;">10 минут</strong>.<br>
                Никому не сообщайте этот код — сотрудники Hinivet его никогда не спрашивают.
              </p>
            </td></tr>
          </table>
        </td></tr>

        <!-- подвал -->
        <tr><td align="center" style="padding-top:24px;font-family:Arial,Helvetica,sans-serif;">
          <p style="margin:0 0 6px;font-size:12px;line-height:1.6;color:#9B93AF;">
            Если это были не вы — просто проигнорируйте это письмо,<br>с вашим аккаунтом ничего не произойдёт.
          </p>
          <p style="margin:0;font-size:12px;color:#9B93AF;">&copy; Hinivet</p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>'''

    msg = EmailMultiAlternatives(
        subject, text_body, settings.DEFAULT_FROM_EMAIL, [email])
    msg.attach_alternative(html_body, 'text/html')
    msg.send(fail_silently=False)


def _start(email, purpose, data):
    """Общий запуск: cooldown, генерация кода, письмо, токен."""
    email = email.strip().lower()
    cooldown_key = _KEY_COOLDOWN.format(hashlib.sha256(email.encode()).hexdigest())
    if not cache.add(cooldown_key, 1, RESEND_COOLDOWN):
        raise VerificationError(
            'Письмо уже отправлено. Повторная отправка возможна через минуту.')

    code = _generate_code()
    token = secrets.token_urlsafe(32)
    cache.set(_KEY_PENDING.format(token), {
        'purpose': purpose,
        'email': email,
        'code_hash': _hash_code(code),
        'attempts': 0,
        'data': data,
    }, CODE_TTL)

    try:
        _send_code_email(email, code, purpose)
    except Exception:
        cache.delete(_KEY_PENDING.format(token))
        logger.exception('Не удалось отправить код на %s (purpose=%s)', email, purpose)
        raise VerificationError(
            'Не удалось отправить письмо. Проверьте адрес и попробуйте позже.')

    logger.info('Код подтверждения отправлен: email=%s purpose=%s', email, purpose)
    return token


def start_registration(email, registration_data):
    """registration_data: username, email, password_hash (НЕ сырой пароль)."""
    return _start(email, 'register', registration_data)


def start_password_reset(email, user_id):
    return _start(email, 'reset', {'user_id': user_id})


def verify_code(token, code, purpose):
    """Проверяет код. Возвращает сохранённые data при успехе.

    Считает попытки; после VERIFY_MAX_ATTEMPTS токен сжигается.
    """
    if not token or len(token) > 64:
        raise VerificationError('Сессия подтверждения не найдена. Начните заново.')

    key = _KEY_PENDING.format(token)
    pending = cache.get(key)
    if pending is None or pending.get('purpose') != purpose:
        raise VerificationError('Код истёк или сессия не найдена. Начните заново.')

    pending['attempts'] += 1
    if pending['attempts'] > VERIFY_MAX_ATTEMPTS:
        cache.delete(key)
        raise VerificationError('Превышено число попыток. Начните заново.')

    if not secrets.compare_digest(pending['code_hash'], _hash_code(code or '')):
        cache.set(key, pending, CODE_TTL)  # сохраняем счётчик попыток
        remaining = VERIFY_MAX_ATTEMPTS - pending['attempts']
        raise VerificationError(f'Неверный код. Осталось попыток: {remaining}.')

    cache.delete(key)  # одноразовость
    return pending['data'] | {'email': pending['email']}


def get_pending_email(token, purpose):
    """Email ожидающей сессии (для отображения на странице ввода кода)."""
    if not token or len(token) > 64:
        return None
    pending = cache.get(_KEY_PENDING.format(token))
    if pending is None or pending.get('purpose') != purpose:
        return None
    return pending['email']
