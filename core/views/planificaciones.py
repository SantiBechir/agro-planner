from datetime import datetime, timedelta
from math import isfinite
import json

from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import FloatField
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_GET, require_http_methods

from core.models import Cultivo, LimiteSuperficieCultivoCampania, Planificacion, RendimientoCultivoSueloUsuario
from core import unidades
from core.presentation.parametros_planificacion import parametros_guardados, parametros_vigentes, valor_desde_vista
from core.services.authorization import require_editor
from core.services.costos import actualizar_costos
from core.services.limites import limites_para_usuario
from accounts.roles import editor_required, has_editor_access
from django.http import HttpResponse
from django.utils.html import escape
from core.services.planificaciones import eliminar_planificacion, solicitar_planificacion
from core.services.reporte_planificacion import ReporteNoDisponible, construir_reporte
from core.services.planificacion_escenario import opciones_planificacion
from core.services.orden_lotes import clave_codigo_lote


def _build_gantt_data(asignaciones, snapshot=None):
    """Construye los datos del Gantt a partir de asignaciones de una planificación."""
    base_year = datetime.now().year
    base_date = datetime(base_year, 6, 1)
    etiquetas = (snapshot or {}).get("etiquetas", {})
    if etiquetas.get("fecha_base"):
        base_date = datetime.fromisoformat(etiquetas["fecha_base"])
    lotes_guardados = {obj["id"]: obj["codigo"] for obj in etiquetas.get("lotes", [])}
    cultivos_guardados = {obj["id"]: obj["codigo"] for obj in etiquetas.get("cultivos", [])}
    slots_guardados = {obj["id"]: obj["codigo"] for obj in etiquetas.get("slots", [])}

    asignaciones = sorted(asignaciones, key=lambda asig: (
        clave_codigo_lote(lotes_guardados.get(asig.lote_id, asig.lote.codigo)), asig.slot.orden,
    ))
    lotes_list = sorted({lotes_guardados.get(asig.lote_id, asig.lote.codigo) for asig in asignaciones}, key=clave_codigo_lote)
    y_pos = {lote_cod: idx for idx, lote_cod in enumerate(lotes_list)}

    gantt_data = []
    for asig in asignaciones:
        lote_codigo = lotes_guardados.get(asig.lote_id, asig.lote.codigo)
        st_date = base_date + timedelta(days=int(asig.dia_siembra) - 1)
        ht_date = base_date + timedelta(days=int(asig.dia_cosecha) - 1)
        duration = (ht_date - st_date).days

        gantt_data.append({
            "lote": lote_codigo,
            "y_pos": y_pos[lote_codigo],
            "cultivo": cultivos_guardados.get(asig.cultivo_id, asig.cultivo.codigo),
            "slot": slots_guardados.get(asig.slot_id, asig.slot.codigo),
            "fecha_siembra": st_date.strftime("%d/%m/%Y"),
            "fecha_cosecha": ht_date.strftime("%d/%m/%Y"),
            "duration": duration,
            "dia_siembra": asig.dia_siembra,
            "dia_cosecha": asig.dia_cosecha,
            "ingreso": asig.ingreso,
            "costo": asig.costo,
            "profit": asig.ingreso - asig.costo if asig.ingreso is not None and asig.costo is not None else 0
        })

    return gantt_data, lotes_list


@login_required(login_url="login")
def planificacion_list(request):
    planificaciones = Planificacion.objects.filter(usuario=request.user).order_by("-fecha_creacion")
    return render(
        request,
        "core/planificaciones.html",
        {"planificaciones": planificaciones},
    )


@login_required(login_url="login")
@require_POST
def planificacion_delete(request, pk):
    get_object_or_404(Planificacion, pk=pk, usuario=request.user)
    try:
        nombre = eliminar_planificacion(request.user, pk)
    except Planificacion.DoesNotExist:
        messages.error(request, "La planificación ya no existe.")
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"Planificación «{nombre}» eliminada.")
    return planificacion_list(request)


def _configuracion_response(request, errores=None):
    campanias, cultivos, lotes = opciones_planificacion(request.user)
    enviado = request.method == "POST"
    seleccion_cultivos = request.POST.getlist("cultivos") if enviado else [str(obj.pk) for obj in cultivos]
    seleccion_lotes = request.POST.getlist("lotes") if enviado else [str(obj.pk) for obj in lotes]
    cantidad = request.POST.get("cantidad_campanias", "") if enviado else len(campanias)
    try:
        cantidad_estado = int(cantidad)
    except (ValueError, TypeError):
        cantidad_estado = 0
    limites = {(obj.cultivo_id, obj.campania_id): obj for obj in
               LimiteSuperficieCultivoCampania.objects.filter(usuario=request.user)}
    filas = []
    for cultivo in cultivos:
        celdas = []
        for indice, campania in enumerate(campanias):
            limite = limites.get((cultivo.pk, campania.pk))
            key = f"{cultivo.pk}_{campania.pk}"
            minimo = limite.min_ha if limite else 0
            maximo = limite.max_ha if limite else 500
            celdas.append({"campania": campania, "indice": indice, "key": key,
                          "min": request.POST.get(f"min_{key}", minimo) if enviado else minimo,
                          "max": request.POST.get(f"max_{key}", maximo) if enviado else maximo})
        filas.append({"cultivo": cultivo, "celdas": celdas})
    estado = {"cultivos": seleccion_cultivos, "lotes": seleccion_lotes, "cantidad": cantidad_estado,
              "todosCultivos": [str(obj.pk) for obj in cultivos], "todosLotes": [str(obj.pk) for obj in lotes],
              "areas": {str(obj.pk): obj.superficie_ha for obj in lotes}}
    return render(request, "core/planificacion_configuracion.html", {
        "campanias": campanias, "cultivos": cultivos, "lotes": lotes, "filas": filas,
        "cantidad": cantidad, "configuracion_json": json.dumps(estado), "errores": errores,
        "nombre": request.POST.get("nombre", "") if enviado else f"Planificación Campaña {datetime.now().year}",
    })


@login_required(login_url="login")
@require_GET
def planificacion_configuracion(request):
    return _configuracion_response(request)


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def planificacion_parametros(request):
    if request.method == "POST":
        require_editor(request.user)
    unidad = unidades.unidad_usuario(request.user)
    contexto = parametros_vigentes(request.user, request.GET, editable=has_editor_access(request.user), unidad=unidad)
    contexto.update({"url": reverse("planificacion_parametros"), "vigente": True})
    if request.method == "POST":
        try:
            cantidad = _guardar_parametros(request, contexto)
        except ValidationError as exc:
            contexto["error"] = exc.messages[0]
        else:
            contexto = {
                **parametros_vigentes(request.user, request.GET, editable=True, unidad=unidad),
                "url": contexto["url"], "vigente": True,
                "confirmacion": f"Valores guardados: {cantidad}." if cantidad else "No hay cambios para guardar.",
            }
    return render(request, "core/planificacion_parametros.html", contexto)


def _guardar_parametros(request, contexto):
    filas = {str(fila["id"]): fila for fila in contexto["filas"]}
    cambios = {}
    for clave, fila in filas.items():
        valor = request.POST.get(f"valor_{clave}")
        if valor is None:
            continue
        fila["entrada"] = valor
        original = request.POST.get(f"original_{clave}", "")
        fila["original"] = original
        if valor == original:
            continue
        try:
            nuevo = FloatField(min_value=0).clean(valor.strip().replace(",", "."))
        except ValidationError:
            fila["invalido"] = True
            cambios[clave] = None
        else:
            cambios[clave] = valor_desde_vista(fila, nuevo, unidades.unidad_usuario(request.user))

    if None in cambios.values():
        raise ValidationError("Revisá las filas marcadas. Ingresá números finitos mayores o iguales a cero.")
    if contexto["seccion"] == "rendimientos":
        with transaction.atomic():
            for clave, valor in cambios.items():
                fila = filas[clave]
                RendimientoCultivoSueloUsuario.objects.update_or_create(
                    usuario=request.user, cultivo_id=fila["cultivo_id"], tipo_suelo_id=fila["suelo_id"],
                    defaults={"valor": valor},
                )
    elif cambios:
        resultado = actualizar_costos(request.user, cambios)
        return resultado.modificados + sum(
            filas[clave]["pendiente"] and filas[clave]["valor_base"] == valor
            for clave, valor in cambios.items()
        )
    return len(cambios)


@login_required(login_url="login")
@require_GET
def planificacion_datos(request, pk):
    planificacion = get_object_or_404(Planificacion, pk=pk, usuario=request.user)
    snapshot = planificacion.datos_entrada or {}
    datos = snapshot.get("etiquetas")
    if datos:
        datos = {
            **datos,
            "lotes": sorted(datos.get("lotes", []), key=lambda lote: clave_codigo_lote(lote["codigo"])),
            "cultivos": [cultivo for cultivo in datos.get("cultivos", [])
                         if not cultivo.get("barbecho") and cultivo.get("codigo", "").upper() != "BARBECHO"],
        }
    parametros = {}
    if snapshot.get("version") == 1 and snapshot.get("parametros"):
        parametros = parametros_guardados(snapshot, request.GET, unidades.unidad_usuario(request.user))
        parametros["url"] = reverse("planificacion_datos", args=[pk])
        if request.headers.get("HX-Target") == "tabla-parametros":
            return render(request, "core/planificacion_parametros.html", parametros)
    return render(request, "core/planificacion_datos.html", {
        "planificacion": planificacion, "datos": datos,
        "tab_datos": True, **parametros,
    })


@login_required(login_url="login")
@require_GET
def planificacion_reporte(request, pk):
    """Reporte económico y productivo; con ?imprimir=1 se arma la versión para imprimir/PDF."""
    planificacion = get_object_or_404(Planificacion, pk=pk, usuario=request.user)
    contexto = {"planificacion": planificacion, "tab_reporte": True, "reporte": None, "error": None}
    if planificacion.estado != Planificacion.Estado.COMPLETADO:
        contexto["error"] = "El reporte está disponible cuando la planificación termina con éxito."
    else:
        try:
            contexto["reporte"] = construir_reporte(planificacion)
        except ReporteNoDisponible as exc:
            contexto["error"] = str(exc)
    if request.GET.get("imprimir") == "1":
        return render(request, "core/planificacion_reporte_imprimir.html", contexto)
    return render(request, "core/planificacion_reporte.html", contexto)


@login_required(login_url="login")
@require_POST
def ejecutar_optimizacion(request):
    nombre = request.POST.get("nombre", "")

    try:
        limites = {}
        for key in request.POST:
            if key.startswith("min_"):
                limites[key[4:]] = {"min": request.POST[key], "max": request.POST.get(f"max_{key[4:]}")}
        planificacion = solicitar_planificacion(request.user, nombre=nombre, seleccion={
            "cantidad_campanias": request.POST.get("cantidad_campanias"),
            "cultivos": request.POST.getlist("cultivos"), "lotes": request.POST.getlist("lotes"),
            "limites": limites,
        })
    except ValidationError as exc:
        return _configuracion_response(request, errores=exc.messages)

    return redirect("planificacion_status", pk=planificacion.id)


def _respuesta_estado(request, pk):
    planificacion = get_object_or_404(Planificacion, pk=pk, usuario=request.user)

    if planificacion.estado == Planificacion.Estado.COMPLETADO:
        asignaciones = planificacion.asignaciones.select_related(
            "lote", "cultivo", "slot"
        ).order_by("lote__codigo", "slot__orden")
        gantt_data, lotes_list = _build_gantt_data(asignaciones, planificacion.datos_entrada)
        context = {
            "planificacion": planificacion,
            "gantt_data": gantt_data,
            "lotes_list": lotes_list,
        }
        return render(request, "core/resultados_planificacion.html", context)

    if planificacion.estado in (Planificacion.Estado.ERROR, Planificacion.Estado.INFACTIBLE):
        return render(
            request,
            "core/resultados_planificacion.html",
            {
                "error": planificacion.detalle_error or "Ocurrió un error al ejecutar el solver. Verifica la configuración de datos en tu base de datos.",
                "planificacion": planificacion,
            },
        )

    # PENDIENTE o EJECUTANDO: mostrar página de espera con polling
    return render(request, "core/planificacion_status.html", {"planificacion": planificacion})


@login_required(login_url="login")
def planificacion_status(request, pk):
    return _respuesta_estado(request, pk)


@login_required(login_url="login")
def planificacion_status_partial(request, pk):
    """Fragmento de estado para polling HTMX."""
    return _respuesta_estado(request, pk)


@login_required(login_url="login")
@editor_required
@require_POST
def planificacion_limites_update(request, pk):
    """Actualiza los límites del cultivo y avisa al instante si son inviables."""
    cultivo = get_object_or_404(Cultivo, pk=pk)
    limites = list(
        limites_para_usuario(request.user)
        .filter(cultivo=cultivo)
        .select_related("campania")
    )
    mensaje_error = None

    try:
        for limite in limites:
            minimo = float(request.POST[f"min_{limite.pk}"])
            maximo = float(request.POST[f"max_{limite.pk}"])
            if not isfinite(minimo) or not isfinite(maximo):
                raise ValidationError("Los límites deben ser números finitos.")
            if minimo < 0 or maximo < 0:
                raise ValidationError("Los límites de hectáreas no pueden ser negativos.")
            if minimo > maximo:
                raise ValidationError("El mínimo no puede ser mayor que el máximo.")
            limite.min_ha = minimo
            limite.max_ha = maximo

        for limite in limites:
            limite.full_clean()
    except (KeyError, TypeError, ValueError):
        mensaje_error = "Ingresá valores numéricos válidos para todos los límites."
    except ValidationError as exc:
        mensaje_error = " ".join(exc.messages)
    else:
        LimiteSuperficieCultivoCampania.objects.bulk_update(
            limites, ["min_ha", "max_ha"]
        )

    if request.headers.get("HX-Request"):
        if mensaje_error:
            return HttpResponse(
                f'<span class="text-[10px] font-semibold text-red-700">{escape(mensaje_error)}</span>'
            )
        return HttpResponse(
            '<span class="text-[10px] font-semibold text-emerald-700">Guardado automáticamente.</span>'
        )

    if mensaje_error:
        messages.error(request, mensaje_error)
    else:
        messages.success(request, f"Límites de {cultivo.nombre} guardados.")
    return planificacion_list(request)
