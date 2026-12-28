import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

logger = logging.getLogger(__name__)


REMEMBER_ME_SECONDS = 30 * 24 * 60 * 60


@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.user.is_authenticated:
        return redirect("home")

    if request.method == "POST":
        correo = (request.POST.get("email") or "").strip().lower()
        clave = request.POST.get("password")

        try:
            validate_email(correo)
        except ValidationError:
            user = None
        else:
            user = authenticate(request, email=correo, password=clave)
        if user is not None:
            login(request, user)
            # Sin marcar, rige la configuración global: se cierra con el navegador.
            if request.POST.get("remember"):
                request.session.set_expiry(REMEMBER_ME_SECONDS)
            return redirect("home")
        messages.error(request, "Usuario o contraseña incorrectos.")

    return render(request, "core/login.html")


@require_POST
def logout_view(request):
    logout(request)
    return redirect("login")


def _send_password_change_email(request, user):
    """Envía un enlace de un solo uso para definir una contraseña nueva."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    reset_url = request.build_absolute_uri(
        reverse("password_change_confirm", kwargs={"uidb64": uid, "token": token})
    )
    message = render_to_string(
        "accounts/password_change_email.txt",
        {
            "user": user,
            "reset_url": reset_url,
            "expires_hours": max(1, settings.PASSWORD_RESET_TIMEOUT // 3600),
        },
    )
    send_mail(
        "AgroPlanner: cambio de contraseña",
        message,
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
        fail_silently=False,
    )


@login_required(login_url="login")
@require_POST
def password_change_request(request):
    """Solicita el cambio para el correo de la cuenta activa, sin pedirlo otra vez."""
    try:
        _send_password_change_email(request, request.user)
    except Exception:
        logger.exception("No se pudo enviar el correo de cambio de contraseña")
        messages.error(
            request,
            "No se pudo enviar el enlace de cambio de contraseña. Intentá nuevamente más tarde.",
        )
    else:
        messages.success(
            request,
            f"Enviamos un enlace de cambio de contraseña a {request.user.email}.",
        )
    return redirect("home")


@require_http_methods(["GET", "POST"])
def password_recovery_request(request):
    """Recuperación desde login, sin revelar si un correo tiene cuenta."""
    if request.user.is_authenticated:
        return redirect("home")

    if request.method == "POST":
        email = (request.POST.get("email") or "").strip().lower()
        user = None
        try:
            validate_email(email)
        except ValidationError:
            pass
        else:
            user = get_user_model().objects.filter(email__iexact=email, is_active=True).first()

        if user is not None:
            try:
                _send_password_change_email(request, user)
            except Exception:
                logger.exception("No se pudo enviar el correo de recuperación de contraseña")

        messages.success(
            request,
            "Enviamos un enlace de recuperación al correo ingresado.",
        )
        return redirect("login")

    return render(request, "core/password_recovery_request.html")


@sensitive_post_parameters("new_password1", "new_password2")
@require_http_methods(["GET", "POST"])
def password_change_confirm(request, uidb64, token):
    """Valida el enlace de un solo uso y permite definir una contraseña nueva."""
    user = None
    try:
        user_id = force_str(urlsafe_base64_decode(uidb64))
        user = get_user_model().objects.get(pk=user_id)
    except (TypeError, ValueError, OverflowError, get_user_model().DoesNotExist):
        pass

    if user is None or not default_token_generator.check_token(user, token):
        return render(request, "core/password_reset_confirm.html", {"validlink": False})

    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        # Invalidar la sesión anterior evita que una contraseña cambiada conserve
        # sesiones abiertas con la clave previa.
        logout(request)
        messages.success(request, "Tu contraseña fue actualizada. Ya podés iniciar sesión.")
        return redirect("login")

    return render(
        request,
        "core/password_reset_confirm.html",
        {"validlink": True, "form": form},
    )