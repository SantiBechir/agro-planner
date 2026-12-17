from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import redirect, render
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST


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
        else:
            messages.error(request, "Usuario o contraseña incorrectos.")

    return render(request, "core/login.html")


@require_POST
def logout_view(request):
    logout(request)
    return redirect("login")
