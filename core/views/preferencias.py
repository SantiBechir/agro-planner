import json

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.views.decorators.http import require_POST

from core import unidades


@login_required(login_url="login")
@require_POST
def preferencia_unidad(request):
    """Guarda la unidad de masa (t o kg) con la que el usuario ve sus datos."""
    unidad = request.POST.get("unidad")
    if unidad not in unidades.UNIDADES:
        return HttpResponseBadRequest("Unidad no válida.")
    if request.user.unidad_masa != unidad:
        request.user.unidad_masa = unidad
        request.user.save(update_fields=["unidad_masa"])
    respuesta = HttpResponse(status=204)
    respuesta["HX-Trigger"] = json.dumps({"unidad-cambiada": {"value": unidad}})
    return respuesta
