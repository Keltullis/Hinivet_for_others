from django.urls import path
from . import views

app_name = 'users'

urlpatterns = [
    # Авторизация
    path('register/', views.register_view, name='register'),
    path('register/verify/', views.register_verify_view, name='register_verify'),
    path('onboarding/', views.onboarding_view, name='onboarding'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),

    # Восстановление пароля
    path('password-reset/', views.password_reset_view, name='password_reset'),
    path('password-reset/verify/', views.password_reset_verify_view, name='password_reset_verify'),
    path('password-reset/new/', views.password_reset_set_view, name='password_reset_set'),

    # Капча
    path('captcha/<str:captcha_id>/', views.captcha_image_view, name='captcha_image'),
    path('captcha-refresh/', views.captcha_refresh_view, name='captcha_refresh'),

    # Личный кабинет
    path('dashboard/', views.dashboard_view, name='dashboard'),

    # Профиль
    path('profile/', views.profile_view, name='profile'),

    # Настройки визуала
    path('settings/', views.settings_view, name='settings'),

    # API настроек визуала
    path('api/settings/', views.get_user_settings, name='get_settings'),
    path('api/settings/save/', views.save_user_settings, name='save_settings'),
]
