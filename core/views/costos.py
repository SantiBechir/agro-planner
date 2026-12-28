from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import render

from accounts.roles import has_editor_access
from core import unidades
from core.presentation import economia
from core.services import costos
from core.services.cultivos import cultivos_habilitados_para_usuario
from core.services.economic_indicators import build_economic_indicators


def _filtros_costos(params, *, default_tab="detalle", saved_comparisons=None):
    saved_comparisons = saved_comparisons or {}
    saved_margenes = saved_comparisons.get("margenes", {})
    saved_indiferencia = saved_comparisons.get("indiferencia", {})
    selected_tab = params.get("tab", default_tab)
    if selected_tab not in {"margenes", "indiferencia", "detalle"}:
        selected_tab = "detalle"
    selected_tipo = params.get("tipo", "")
    selected_campania = params.get("campania", "")
    selected_cultivo = params.get("cultivo", "")
    selected_suelo = params.get("suelo", "")
    mb_selected_campanias = params.getlist("mb_campania") or saved_margenes.get("campanias", [])
    mb_selected_suelos = params.getlist("mb_suelo") or saved_margenes.get("suelos", [])
    mb_selected_cultivos = params.getlist("mb_cultivo") or saved_margenes.get("cultivos", [])
    mb_cultivo_mode = params.get("mb_cultivo_mode", saved_margenes.get("cultivo_mode", "selected"))
    if mb_cultivo_mode not in {"all", "selected"}:
        mb_cultivo_mode = "selected"
    mb_view = params.get("mb_view", "grafico")
    if mb_view not in {"lista", "grafico"}:
        mb_view = "grafico"
    ri_view = params.get("ri_view", "grafico")
    if ri_view not in {"lista", "grafico"}:
        ri_view = "grafico"
    ri_selected_campanias = params.getlist("ri_campania") or saved_indiferencia.get("campanias", [])
    ri_selected_cultivos = params.getlist("ri_cultivo") or saved_indiferencia.get("cultivos", [])
    ri_cultivo_mode = params.get("ri_cultivo_mode", saved_indiferencia.get("cultivo_mode", "selected"))
    if ri_cultivo_mode not in {"all", "selected"}:
        ri_cultivo_mode = "selected"
    selected_page = params.get("page", "1")
    selected_arrendamiento_page = params.get("arrendamiento_page", "1")
    return {
        "selected_tab": selected_tab,
        "solo_pendientes": params.get("pendientes") == "1",
        "filtrar_lista": params.get("filtrar") == "1",
        "tiene_pagina": "page" in params or "arrendamiento_page" in params,
        "selected_tipo": selected_tipo,
        "selected_campania": selected_campania,
        "selected_cultivo": selected_cultivo,
        "selected_suelo": selected_suelo,
        "mb_selected_campanias": mb_selected_campanias,
        "mb_selected_suelos": mb_selected_suelos,
        "mb_selected_cultivos": mb_selected_cultivos,
        "mb_cultivo_mode": mb_cultivo_mode,
        "mb_view": mb_view,
        "ri_view": ri_view,
        "ri_selected_campanias": ri_selected_campanias,
        "ri_selected_cultivos": ri_selected_cultivos,
        "ri_cultivo_mode": ri_cultivo_mode,
        "selected_page": selected_page,
        "selected_arrendamiento_page": selected_arrendamiento_page,
    }


def _lista_filtrada(filtros, *, es_post=False):
    if es_post:
        return True
    tab = filtros["selected_tab"]
    if tab == "detalle":
        return bool(
            filtros["filtrar_lista"]
            or filtros["selected_tipo"]
            or filtros["selected_campania"]
            or filtros["selected_cultivo"]
            or filtros["solo_pendientes"]
            or filtros["tiene_pagina"]
        )
    if tab == "margenes" and filtros["mb_view"] == "lista":
        return bool(
            filtros["filtrar_lista"]
            or filtros["selected_campania"]
            or filtros["selected_cultivo"]
            or filtros["selected_suelo"]
        )
    if tab == "indiferencia" and filtros["ri_view"] == "lista":
        return bool(
            filtros["filtrar_lista"]
            or filtros["selected_campania"]
            or filtros["selected_cultivo"]
        )
    return True


def _actualizar_costos(request, cultivo_id):
    valores = {
        key.removeprefix("costo_"): value.strip().replace(",", ".")
        for key, value in request.POST.items() if key.startswith("costo_")
        and value != request.POST.get(f"original_{key}")
    }
    valores = costos.costos_desde_vista(valores, unidades.unidad_usuario(request.user))
    try:
        resultado = costos.actualizar_costos(
            request.user, valores, cultivo_id=cultivo_id,
            habilitar=request.POST.get("action") == "enable",
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return
    if resultado.pendientes:
        messages.error(request, f"Todavía faltan revisar {resultado.pendientes} valores antes de habilitar el cultivo.")
    elif resultado.cultivo_habilitado is not None:
        messages.success(request, f"Cultivo {resultado.cultivo_habilitado.codigo} habilitado para optimización.")
    if valores:
        messages.success(request, "Se guardaron los valores ingresados.")
    return resultado


def _decorar_costos_vista(costos_lista, unidad):
    etiquetas = unidades.etiquetas(unidad)
    for costo in costos_lista:
        codigo = costo.tipo_costo.codigo
        por_masa = codigo in unidades.COSTOS_POR_MASA
        valor = unidades.costo_a_vista(codigo, costo.valor, unidad)
        costo.valor_vista = round(valor, 6) if por_masa and valor is not None else valor
        costo.unidad_vista = etiquetas["precio"] if por_masa else costo.tipo_costo.unidad
        costo.decimales_vista = etiquetas["formato_precio"] if por_masa else "2g"


def _contexto_costos(usuario, filtros, cultivo, *, es_post=False):
    unidad = unidades.unidad_usuario(usuario)
    selected_tab = filtros["selected_tab"]
    lista_filtrada = _lista_filtrada(filtros, es_post=es_post)
    catalogos = costos.consultar_catalogos()
    anio_base = costos.anio_base_costos()
    contexto = {
        **catalogos,
        **{key: value for key, value in filtros.items() if key != "selected_arrendamiento_page"},
        "lista_sin_filtros": not lista_filtrada,
        "show_standard_indicator_filters": (
            selected_tab == "margenes" and filtros["mb_view"] == "lista"
        ) or (selected_tab == "indiferencia" and filtros["ri_view"] == "lista"),
        "show_costo_cultivo_help": False,
        "show_costos_generales": False,
        "show_costos_arrendamiento": False,
        "costos": [],
        "costos_arrendamiento": [],
        "totales_siembra": [],
        "selected_cultivo_obj": cultivo,
        "costos_pendientes": 0,
        "margenes": [],
        "indiferencias": [],
        "indiferencias_agrupadas": [],
        "mb_cost_charts": [],
        "ri_chart_data": '{"labels": [], "datasets": []}',
        "ri_chart_has_data": False,
        "ri_chart_legend": [],
        "ri_chart_campaign_count": 0,
        "ri_chart_crop_count": 0,
        "ri_maximo": None,
        "ri_maximo_valor": None,
    }

    if selected_tab == "detalle":
        if not lista_filtrada:
            economia.decorar_catalogos(
                None, None, catalogos["campanias"], catalogos["tipos_costo"], anio_base,
            )
            return contexto
        listado = costos.consultar_costos(usuario, **{
            key: filtros[key] for key in (
                "selected_tipo", "selected_campania", "selected_cultivo",
                "selected_page", "selected_arrendamiento_page", "solo_pendientes",
            )
        })
        tipo_codigo = listado.pop("tipo_seleccionado_codigo")
        economia.decorar_catalogos(
            listado["page_obj"], listado["arrendamiento_page_obj"],
            catalogos["campanias"], catalogos["tipos_costo"], anio_base,
        )
        _decorar_costos_vista(listado["page_obj"].object_list, unidad)
        _decorar_costos_vista(listado["arrendamiento_page_obj"].object_list, unidad)
        contexto.update({
            **listado,
            "costos": listado["page_obj"].object_list,
            "costos_arrendamiento": listado["arrendamiento_page_obj"].object_list,
            "show_costo_cultivo_help": tipo_codigo in costos.COMPONENTES_SIEMBRA,
            "totales_siembra": [] if filtros["solo_pendientes"] else costos.consultar_totales_siembra(
                usuario,
                tipo_seleccionado_codigo=tipo_codigo,
                selected_campania=filtros["selected_campania"],
                selected_cultivo=filtros["selected_cultivo"],
            ),
            "costos_pendientes": costos.contar_costos_pendientes(cultivo, usuario),
        })
        return contexto

    economia.decorar_catalogos(None, None, catalogos["campanias"], (), anio_base)
    if not lista_filtrada:
        return contexto
    indicator_filter_keys = ["selected_campania", "selected_cultivo"]
    if selected_tab == "margenes":
        indicator_filter_keys.append("selected_suelo")
    indicadores = economia.filtrar_indicadores(
        build_economic_indicators(usuario),
        **{key: filtros[key] for key in indicator_filter_keys},
    )
    if selected_tab == "margenes":
        if filtros["mb_view"] == "grafico":
            contexto["mb_cost_charts"] = economia.preparar_graficos_margen(
                indicadores["margins"],
                **{
                    key: filtros[key] for key in (
                        "mb_selected_campanias", "mb_selected_suelos",
                        "mb_selected_cultivos", "mb_cultivo_mode",
                    )
                },
                unidad=unidad,
            )
        else:
            contexto.update(economia.preparar_tablas(indicadores))
    elif selected_tab == "indiferencia":
        if filtros["ri_view"] == "grafico":
            contexto.update(economia.preparar_grafico_indiferencia(
                indicadores,
                **{
                    key: filtros[key] for key in (
                        "ri_selected_campanias", "ri_selected_cultivos", "ri_cultivo_mode",
                    )
                },
                unidad=unidad,
            ))
        else:
            contexto.update(economia.preparar_tablas(indicadores))
    return contexto


@login_required(login_url="login")
def costo_list(request):
    session = getattr(request, "session", None)
    saved_comparisons = session.get("costos_comparaciones", {}) if session else {}
    filtros = _filtros_costos(
        request.GET,
        default_tab=session.get("costos_ultima_subpestana", "detalle") if session else "detalle",
        saved_comparisons=saved_comparisons,
    )
    if session is not None:
        session["costos_ultima_subpestana"] = filtros["selected_tab"]
        prefijo = {"margenes": "mb", "indiferencia": "ri"}.get(filtros["selected_tab"])
        if prefijo:
            # Campañas y cultivos se comparten entre Márgenes y Rendimiento de
            # indiferencia; los suelos solo existen en Márgenes.
            compartido = {
                "campanias": filtros[f"{prefijo}_selected_campanias"],
                "cultivos": filtros[f"{prefijo}_selected_cultivos"],
                "cultivo_mode": filtros[f"{prefijo}_cultivo_mode"],
            }
            suelos = (
                filtros["mb_selected_suelos"] if prefijo == "mb"
                else saved_comparisons.get("margenes", {}).get("suelos", [])
            )
            saved_comparisons["margenes"] = {**compartido, "suelos": suelos}
            saved_comparisons["indiferencia"] = dict(compartido)
        session["costos_comparaciones"] = saved_comparisons
    cultivo = (
        costos.obtener_cultivo(filtros["selected_cultivo"])
        if filtros["selected_tab"] == "detalle" or request.method == "POST"
        else None
    )
    if cultivo is not None:
        if has_editor_access(request.user):
            costos.preparar_costos_cultivo(request.user, cultivo)
        cultivo.habilitado_optimizacion = cultivos_habilitados_para_usuario(
            request.user
        ).filter(pk=cultivo.pk).exists()
    if request.method == "POST":
        resultado = _actualizar_costos(request, cultivo.pk if cultivo else None)
        if resultado is not None and resultado.cultivo_habilitado is not None:
            cultivo = resultado.cultivo_habilitado
    return render(
        request,
        "core/costos_list.html",
        _contexto_costos(request.user, filtros, cultivo, es_post=request.method == "POST"),
    )
