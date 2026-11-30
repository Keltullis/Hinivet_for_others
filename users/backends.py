# -*- coding: utf-8 -*-
"""Бэкенд аутентификации: вход по username ИЛИ email.

Стандартный ModelBackend Django проверяет только username, из-за чего
пользователь, вводящий свой email (который он указывал при регистрации
и восстановлении пароля), получал «неверные данные». Этот бэкенд ищет
пользователя по обоим полям.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

UserModel = get_user_model()


class EmailOrUsernameBackend(ModelBackend):
    """Позволяет войти как по имени пользователя, так и по email.

    Наследуемся от ModelBackend, чтобы сохранить все стандартные
    проверки (is_active, права и т.д.) — переопределяем только поиск.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(UserModel.USERNAME_FIELD)
        if username is None or password is None:
            return None

        username = username.strip()

        # Сначала точное совпадение по username, затем по email.
        # email__iexact — регистр в адресе почты не важен.
        user = UserModel.objects.filter(username=username).first()
        if user is None and '@' in username:
            # filter().first() вместо get(): на старых данных могут быть
            # дубли email — берём первого, а не падаем с MultipleObjects
            user = (UserModel.objects
                    .filter(email__iexact=username)
                    .order_by('pk')
                    .first())

        if user is None:
            # Тайминг-защита: прогоняем хэширование, чтобы время ответа
            # не выдавало, существует ли пользователь (как в ModelBackend)
            UserModel().set_password(password)
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
