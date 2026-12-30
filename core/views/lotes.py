import json
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.roles import editor_required
from core import unidades
from core.models import CampaniaHistorica, Cultivo, HistorialLoteCultivo, Lote, Planificacion, TipoSuelo
from core.services import historial, lotes
from core.services.orden_lotes import ordenar_por_codigo_lote


def _rinde_historial_a_vista(kg_ha, unidad):
    """El historial se guarda en kg/ha; se muestra en la unidad elegida."""
    if kg_ha is None:
        return None
    return round(unidades.masa_a_vista(kg_ha / unidades.KG_POR_TONELADA, unidad), 3)


def _rinde_historial_desde_vista(raw, unidad):
    if not raw or unidades.normalizar(unidad) == unidades.KILOGRAMOS:
        return raw
    try:
        valor = float(raw.replace(",", "."))
    except ValueError:
        return raw  # el servicio informa el error de validación
    return repr(round(unidades.masa_desde_vista(valor, unidad) * unidades.KG_POR_TONELADA, 3))


def _delete_lote_payload(lote, asociadas):
    return {
        "id": lote.pk,
        "nombre": lote.nombre,
        "url": reverse("lote_delete", args=[lote.pk]),
        "tiene_activa": any(
            plan.estado in (Planificacion.Estado.PENDIENTE, Planificacion.Estado.EJECUTANDO)
            for plan in asociadas
        ),
        "planificaciones": [
            {
                "nombre": plan.nombre,
                "fecha": plan.fecha_creacion.strftime("%d/%m/%Y %H:%M"),
                "estado": plan.get_estado_display(),
                "activa": plan.estado in (Planificacion.Estado.PENDIENTE, Planificacion.Estado.EJECUTANDO),
            }
            for plan in asociadas
        ],
    }


@login_required(login_url="login")
def lote_list(
    request,
    create_error=None,
    create_nombre="",
    create_ambientes=None,
    delete_confirm_lote=None,
    historial_confirmacion=None,
):
    lotes_usuario = (
        Lote.objects.filter(usuario=request.user)
        .select_related("tipo_suelo")
        .prefetch_related("ambientes__tipo_suelo")
        .prefetch_related(
            Prefetch(
                "historiallotecultivo_set",
                queryset=HistorialLoteCultivo.objects.filter(presente=True)
                .select_related("cultivo", "campania_historica")
                .order_by("-campania_historica__anio_inicio", "cultivo__codigo"),
                to_attr="historial_registros",
            )
        )
    )
    lotes_usuario = ordenar_por_codigo_lote(lotes_usuario)
    planes_map = lotes.planificaciones_por_lote(
        request.user, [lote.pk for lote in lotes_usuario]
    )
    unidad = unidades.unidad_usuario(request.user)

    for lote in lotes_usuario:
        asociadas = planes_map.get(lote.pk, [])
        lote.planificaciones_asociadas = asociadas
        lote.delete_payload = json.dumps(_delete_lote_payload(lote, asociadas))
        # Group history by campaign: one entry per campaign holding 1-2 crops
        campanias_map = {}
        for h in lote.historial_registros:
            h.rendimiento_vista = _rinde_historial_a_vista(h.rendimiento_kg_ha, unidad)
            key = h.campania_historica_id
            if key not in campanias_map:
                campanias_map[key] = {
                    "codigo": h.campania_historica.codigo,
                    "anio_inicio": h.campania_historica.anio_inicio,
                    "campania_mostrar": h.campania_historica.etiqueta,
                    "cultivos": [],
                }
            campanias_map[key]["cultivos"].append(h)

        # Most recent campaign first
        lote.historial = sorted(
            campanias_map.values(),
            key=lambda c: c["anio_inicio"],
            reverse=True,
        )
        orden_estacion = {"invierno": 0, "verano": 1}
        for campania in lote.historial:
            campania["cultivos"].sort(
                key=lambda h: (
                    orden_estacion.get(historial.estacion_de_cultivo(h.cultivo), 2),
                    h.cultivo.codigo,
                )
            )
            cultivos_historial = campania["cultivos"]
            campania["cultivo_1"] = cultivos_historial[0].cultivo
            campania["rendimiento_1"] = cultivos_historial[0].rendimiento_vista
            if len(cultivos_historial) > 1:
                campania["cultivo_2"] = cultivos_historial[1].cultivo
                campania["rendimiento_2"] = cultivos_historial[1].rendimiento_vista

    # Load window: any finished campaign within the last 15 years
    base_year = CampaniaHistorica.anio_base_actual()
    anios_cargables = [
        {"valor": anio, "etiqueta": f"{anio}/{anio + 1}"}
        for anio in range(base_year - 1, base_year - 16, -1)
    ]

    cultivos_historial = list(
        Cultivo.objects.filter(duracion_dias__gt=0).order_by("codigo")
    )
    for cultivo in cultivos_historial:
        cultivo.estacion_historial = historial.estacion_de_cultivo(cultivo).title()

    context = {
        "lotes": lotes_usuario,
        "tipos_suelo": TipoSuelo.objects.all().order_by("codigo"),
        "cultivos": cultivos_historial,
        "anios_cargables": anios_cargables,
        "create_error": create_error,
        "create_nombre": create_nombre,
        "create_ambientes": create_ambientes or [
            {"suelo": "", "rendimiento": "", "ha": ""}
        ],
        "delete_confirm_lote": delete_confirm_lote,
        "historial_confirmacion": historial_confirmacion,
    }
    return render(request, "core/lotes_list.html", context)


def _raw_ambientes(request):
    indices = sorted({
        int(key.rsplit("_", 1)[1]) for key in request.POST
        if re.fullmatch(r"(suelo|rendimiento|ha)_\d+", key)
    })
    return [
        {"suelo": (request.POST.get(f"suelo_{i}") or "").strip(),
         "rendimiento": (request.POST.get(f"rendimiento_{i}") or "").strip(),
         "ha": (request.POST.get(f"ha_{i}") or "").strip()}
        for i in indices
    ]


def _ambientes_data(raw):
    return [(a["suelo"], a["rendimiento"], a["ha"]) for a in raw]


@login_required(login_url="login")
@editor_required
@require_POST
def lote_create(request):
    nombre = (request.POST.get("nombre") or "").strip()
    raw = _raw_ambientes(request)
    try:
        lote = lotes.crear_lote(request.user, nombre=nombre, ambientes=_ambientes_data(raw))
    except ValidationError as exc:
        return lote_list(request, create_error=exc.messages[0], create_nombre=nombre,
                         create_ambientes=raw)
    messages.success(request, f"Lote {lote.nombre} creado con éxito.")
    return lote_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def lote_update(request, pk):
    get_object_or_404(Lote, pk=pk, usuario=request.user)
    try:
        lote = lotes.actualizar_lote(
            request.user, pk, nombre=(request.POST.get("nombre") or "").strip(),
            ambientes=_ambientes_data(_raw_ambientes(request)),
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"Lote {lote.nombre} actualizado con éxito.")
    return lote_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def lote_toggle(request, pk):
    get_object_or_404(Lote, pk=pk, usuario=request.user)
    lote = lotes.alternar_lote(request.user, pk)
    estado = "activado" if lote.habilitado else "desactivado"
    messages.success(request, f"Lote {lote.nombre} {estado}.")
    return lote_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def lote_delete(request, pk):
    lote = get_object_or_404(Lote, pk=pk, usuario=request.user)
    eliminar_planes = request.POST.get("eliminar_planificaciones") == "1"
    try:
        nombre, cantidad_planes = lotes.eliminar_lote(
            request.user, pk, eliminar_planificaciones=eliminar_planes
        )
    except lotes.LoteConPlanificacionesError as exc:
        return lote_list(
            request,
            delete_confirm_lote=_delete_lote_payload(lote, exc.planificaciones),
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        if cantidad_planes == 1:
            messages.success(
                request,
                f"Lote {nombre} y 1 planificación asociada eliminados definitivamente.",
            )
        elif cantidad_planes > 1:
            messages.success(
                request,
                f"Lote {nombre} y {cantidad_planes} planificaciones asociadas eliminados definitivamente.",
            )
        else:
            messages.success(request, f"Lote {nombre} eliminado definitivamente.")
    return lote_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def lote_historial_add(request, pk):
    lote = get_object_or_404(Lote, pk=pk, usuario=request.user)
    unidad = unidades.unidad_usuario(request.user)
    anio_raw = (request.POST.get("anio_inicio") or "").strip()
    cultivo_1_raw = request.POST.get("cultivo_1")
    cultivo_2_raw = (request.POST.get("cultivo_2") or "").strip()
    rinde_1_raw = (request.POST.get("rendimiento_1") or "").strip()
    rinde_2_raw = (request.POST.get("rendimiento_2") or "").strip()
    confirmar_rinde = request.POST.get("confirmar_rinde") == "1"
    try:
        campania, lote = historial.cargar_historial(
            request.user, pk,
            anio_inicio=anio_raw,
            cultivo_1_id=cultivo_1_raw,
            cultivo_2_id=cultivo_2_raw,
            rendimiento_1=_rinde_historial_desde_vista(rinde_1_raw, unidad),
            rendimiento_2=_rinde_historial_desde_vista(rinde_2_raw, unidad),
            confirmar_rinde=confirmar_rinde,
        )
    except historial.RendimientoFueraDeRango as exc:
        try:
            anio_int = int(anio_raw)
            campania_etiqueta = f"{anio_int}/{anio_int + 1}"
        except (TypeError, ValueError):
            campania_etiqueta = anio_raw
        advertencias = [
            {
                "cultivo_nombre": item["cultivo_nombre"],
                "valor": _rinde_historial_a_vista(item["valor_kg_ha"], unidad),
                "min_esperable": _rinde_historial_a_vista(item["min_kg_ha"], unidad),
                "max_esperable": _rinde_historial_a_vista(item["max_kg_ha"], unidad),
                "sentido": item["sentido"],
            }
            for item in exc.advertencias
        ]
        return lote_list(
            request,
            historial_confirmacion={
                "lote_id": lote.pk,
                "lote_nombre": lote.nombre,
                "campania_etiqueta": campania_etiqueta,
                "anio_inicio": anio_raw,
                "cultivo_1": cultivo_1_raw or "",
                "cultivo_2": cultivo_2_raw,
                "rendimiento_1": rinde_1_raw,
                "rendimiento_2": rinde_2_raw,
                "advertencias": advertencias,
            },
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"Historial de {campania.etiqueta} cargado para el lote {lote.nombre}.")
    return lote_list(request)


@login_required(login_url="login")
@editor_required
@require_POST
def lote_historial_delete(request, pk, anio_inicio):
    get_object_or_404(Lote, pk=pk, usuario=request.user)
    eliminados = historial.eliminar_historial(request.user, pk, anio_inicio=anio_inicio)
    if eliminados:
        messages.success(request, f"Historial de la campaña {anio_inicio}/{anio_inicio + 1} eliminado.")
    else:
        messages.error(request, "No se encontró historial para esa campaña.")
    return lote_list(request)
