from datetime import datetime, timedelta
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.roles import editor_required
from core.models import ConfiguracionCultivoUsuario, Cultivo, RendimientoCultivoSuelo, TipoSuelo
from core.services.cultivos import (
    actualizar_cultivo,
    crear_cultivo,
    cultivos_habilitados_para_usuario,
    eliminar_cultivo,
)
from core.services.costos import costos_para_usuario

logger = logging.getLogger(__name__)

# Meses ordenados según el año agrícola (01/06 al 31/05), sin año calendario.
MESES_SIEMBRA = (
    (6, "Junio", 30),
    (7, "Julio", 31),
    (8, "Agosto", 31),
    (9, "Septiembre", 30),
    (10, "Octubre", 31),
    (11, "Noviembre", 30),
    (12, "Diciembre", 31),
    (1, "Enero", 31),
    (2, "Febrero", 28),
    (3, "Marzo", 31),
    (4, "Abril", 30),
    (5, "Mayo", 31),
)


def _fecha_siembra_post(post, prefijo):
    dia = (post.get(f"{prefijo}_dia") or "").strip()
    mes = (post.get(f"{prefijo}_mes") or "").strip()
    if dia or mes:
        if not (dia.isdigit() and mes.isdigit()):
            return "invalid"
        return f"{int(mes):02d}-{int(dia):02d}"
    return (post.get(f"{prefijo}_fecha") or "").strip()


@login_required(login_url="login")
def cultivo_list(
    request,
    form_data=None,
    open_modal=False,
    edit_form_data=None,
    open_edit_modal=False,
    edit_error=None,
):
    cultivos = list(
        Cultivo.objects.exclude(
            Q(codigo__icontains="BARBECHO") | Q(nombre__icontains="BARBECHO")
        )
        .prefetch_related(
            Prefetch(
                "rendimientocultivosuelo_set",
                queryset=RendimientoCultivoSuelo.objects.select_related("tipo_suelo").order_by(
                    "tipo_suelo__codigo"
                ),
                to_attr="rendimientos_ordenados",
            )
        )
        .order_by("codigo")
    )
    cultivo_ids = [cultivo.pk for cultivo in cultivos]
    conteos_por_cultivo = (
        {
            row["cultivo_id"]: row
            for row in costos_para_usuario(request.user)
            .filter(cultivo_id__in=cultivo_ids)
            .values("cultivo_id")
            .annotate(
                costos_totales=Count("id"),
                costos_pendientes=Count("id", filter=Q(configurado=False)),
                arrendamientos_pendientes=Count(
                    "id",
                    filter=Q(configurado=False, tipo_costo__codigo__in=("frc", "vr")),
                ),
            )
        }
        if cultivo_ids
        else {}
    )
    tipos_suelo = list(TipoSuelo.objects.all().order_by("codigo"))
    form_data = form_data or {}
    base_year = datetime.now().year
    base_date = datetime(base_year, 6, 1)

    for suelo in tipos_suelo:
        suelo.form_value = form_data.get(f"rendimiento_{suelo.id}", "")

    habilitados = set(
        cultivos_habilitados_para_usuario(request.user).values_list("pk", flat=True)
    )
    for cultivo in cultivos:
        conteos = conteos_por_cultivo.get(cultivo.pk)
        cultivo.costos_totales = conteos["costos_totales"] if conteos else 0
        cultivo.costos_pendientes = conteos["costos_pendientes"] if conteos else 0
        cultivo.arrendamientos_pendientes = conteos["arrendamientos_pendientes"] if conteos else 0
        cultivo.habilitado_optimizacion = cultivo.pk in habilitados
        # Calcular fechas de inicio y fin asumiendo campaña del 01/06 al 31/05 (sin año)
        st_date = base_date + timedelta(days=int(cultivo.siembra_inicio) - 1)
        ht_date = base_date + timedelta(days=int(cultivo.siembra_fin) - 1)
        cultivo.siembra_inicio_fecha = st_date.strftime("%d/%m")
        cultivo.siembra_fin_fecha = ht_date.strftime("%d/%m")
        # Rendimientos por tipo de suelo
        cultivo.rendimientos = [
            {
                "suelo": r.tipo_suelo.nombre or r.tipo_suelo.codigo,
                "valor": r.valor,
            }
            for r in cultivo.rendimientos_ordenados
        ]
        if cultivo.creado_por_id == request.user.pk:
            cultivo.edit_payload = json.dumps({
                "url": reverse("cultivo_update", args=[cultivo.pk]),
                "nombre": cultivo.nombre,
                "tipo": cultivo.tipo,
                "duracion_dias": str(cultivo.duracion_dias),
                "inicio_dia": str(st_date.day),
                "inicio_mes": str(st_date.month),
                "fin_dia": str(ht_date.day),
                "fin_mes": str(ht_date.month),
                "no_repetir": bool(cultivo.no_repetir_sin_intermedio),
                "rendimientos": {
                    str(r.tipo_suelo_id): r.valor for r in cultivo.rendimientos_ordenados
                },
            })

    return render(
        request,
        "core/cultivos_list.html",
        {
            "cultivos": cultivos,
            "tipos_suelo": tipos_suelo,
            "meses_siembra": MESES_SIEMBRA,
            "dias_mes": range(1, 32),
            "form_data": form_data,
            "open_modal": open_modal,
            "edit_form_data": edit_form_data,
            "open_edit_modal": open_edit_modal,
            "edit_error": edit_error,
        }
    )


@login_required(login_url="login")
@editor_required
@require_POST
def cultivo_create(request):
    form_data = request.POST.dict()
    form_data["no_repetir_sin_intermedio"] = request.POST.get("no_repetir_sin_intermedio") == "on"
    try:
        cultivo = crear_cultivo(
            request.user, nombre=request.POST.get("nombre"), tipo=request.POST.get("tipo"),
            duracion_dias=request.POST.get("duracion_dias"),
            siembra_inicio_fecha=_fecha_siembra_post(request.POST, "siembra_inicio"),
            siembra_fin_fecha=_fecha_siembra_post(request.POST, "siembra_fin"),
            no_repetir=form_data["no_repetir_sin_intermedio"],
            rendimientos={suelo_id: request.POST.get(f"rendimiento_{suelo_id}", 0.0)
                          for suelo_id in TipoSuelo.objects.values_list("id", flat=True)},
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return cultivo_list(request, form_data=form_data, open_modal=True)
    except Exception:
        logger.exception("Error interno al crear un cultivo")
        messages.error(request, "No se pudo crear el cultivo. Intentá nuevamente o contactá al administrador.")
        return cultivo_list(request, form_data=form_data, open_modal=True)
    messages.success(request, f"Cultivo {cultivo.nombre} creado. Completa sus precios y costos antes de habilitarlo.")
    return cultivo_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def cultivo_update(request, pk):
    suelo_ids = list(TipoSuelo.objects.values_list("id", flat=True))
    no_repetir = request.POST.get("no_repetir_sin_intermedio") == "on"
    edit_payload = {
        "url": reverse("cultivo_update", args=[pk]),
        "nombre": (request.POST.get("nombre") or "").strip(),
        "tipo": request.POST.get("tipo") or "principal",
        "duracion_dias": request.POST.get("duracion_dias") or "",
        "inicio_dia": request.POST.get("siembra_inicio_dia") or "",
        "inicio_mes": request.POST.get("siembra_inicio_mes") or "",
        "fin_dia": request.POST.get("siembra_fin_dia") or "",
        "fin_mes": request.POST.get("siembra_fin_mes") or "",
        "no_repetir": no_repetir,
        "rendimientos": {
            str(suelo_id): request.POST.get(f"rendimiento_{suelo_id}", "")
            for suelo_id in suelo_ids
        },
    }
    try:
        cultivo = actualizar_cultivo(
            request.user,
            cultivo_id=pk,
            nombre=request.POST.get("nombre"),
            tipo=request.POST.get("tipo"),
            duracion_dias=request.POST.get("duracion_dias"),
            siembra_inicio_fecha=_fecha_siembra_post(request.POST, "siembra_inicio"),
            siembra_fin_fecha=_fecha_siembra_post(request.POST, "siembra_fin"),
            no_repetir=no_repetir,
            rendimientos={
                suelo_id: request.POST.get(f"rendimiento_{suelo_id}", 0.0)
                for suelo_id in suelo_ids
            },
        )
    except ValidationError as exc:
        return cultivo_list(
            request,
            edit_form_data=edit_payload,
            open_edit_modal=True,
            edit_error=exc.messages[0],
        )
    messages.success(request, f"Cultivo {cultivo.nombre} actualizado.")
    return cultivo_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def cultivo_desactivar(request, pk):
    cultivo = get_object_or_404(Cultivo, pk=pk)
    ConfiguracionCultivoUsuario.objects.update_or_create(
        usuario=request.user, cultivo=cultivo,
        defaults={"habilitado_optimizacion": False},
    )
    messages.success(request, f"Cultivo {cultivo.nombre} deshabilitado para tus planificaciones.")
    return cultivo_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def cultivo_delete(request, pk):
    try:
        nombre = eliminar_cultivo(request.user, cultivo_id=pk)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"Cultivo {nombre} eliminado.")
    return cultivo_list(request)
