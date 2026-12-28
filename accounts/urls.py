from django.urls import path

from . import views

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path(
        "recuperar-contrasena/",
        views.password_recovery_request,
        name="password_recovery_request",
    ),
    path(
        "cuenta/solicitar-cambio-contrasena/",
        views.password_change_request,
        name="password_change_request",
    ),
    path(
        "cuenta/cambiar-contrasena/<uidb64>/<token>/",
        views.password_change_confirm,
        name="password_change_confirm",
    ),
]