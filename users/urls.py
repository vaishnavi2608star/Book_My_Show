
from django.urls import path
from .views import (
    register,
    login_view,
    profile,
    reset_password,
    home
)
from django.contrib.auth import views as auth_views


urlpatterns = [

    # Home
    path(
        '',
        home,
        name='home'
    ),

    # Register
    path(
        'register/',
        register,
        name='register'
    ),

    # Login
    path(
        'login/',
        login_view,
        name='login'
    ),

    # Profile
    path(
        'profile/',
        profile,
        name='profile'
    ),

    # Reset password
    path(
        'reset-password/',
        reset_password,
        name='reset-password'
    ),

    # Logout
    path(
        'logout/',
        auth_views.LogoutView.as_view(
            next_page='/'
        ),
        name='logout'
    ),

    # Password reset
    path(
        'password-reset/',
        auth_views.PasswordResetView.as_view(
            template_name='users/reset_password.html'
        ),
        name='password_reset'
    ),

    # Password reset done
    path(
        'password-reset/done/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='users/password_reset_done.html'
        ),
        name='password_reset_done'
    ),

    # Password reset confirm
    path(
        'password-reset-confirm/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='users/password_reset_confirm.html'
        ),
        name='password_reset_confirm'
    ),

    # Password reset complete
    path(
        'password-reset-complete/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='users/password_reset_complete.html'
        ),
        name='password_reset_complete'
    ),
]

