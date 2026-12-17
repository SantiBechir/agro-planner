"""Filas y filtros de los parámetros vigentes y de una ejecución guardada."""

from itertools import product

from django.core.paginator import Paginator
from django.db.models import Q

from core import unidades
from core.models import Campania, Cultivo, Lote, TipoCosto, TipoSuelo
from core.presentation.economia import TRADUCCIONES_TIPO_COSTO
from core.services.costos import COMPONENTES_SIEMBRA, costos_para_usuario
from core.services.orden_lotes import ordenar_por_codigo_lote
from core.services.planificacion_escenario import BARBECHO, restaurar_entradas
from core.services.rendimientos import rendimientos_para_usuario


FILAS_POR_PAGINA = 15
SECCIONES = (
    ("precios", "Precios"),
    ("costos", "Costos"),
    ("rendimientos", "Rendimientos"),
)
CAMPANIA_COSTOS = ("fsp", *COMPONENTES_SIEMBRA, "sc", "hc", "cp", "cst", "clt")
LOTE_COSTOS = ("frc", "vr")
GENERALES_COSTOS = ("tf", "scp", "st")


def _tipo_nombre(codigo, alternativo=""):
    if codigo == "sc":
        return "Costo total de siembra"
    return TRADUCCIONES_TIPO_COSTO.get(codigo, alternativo or codigo)


def _opciones(objetos):
    return [(str(obj.pk), obj.nombre or obj.codigo) for obj in objetos]


def _campania_nombre(codigo, fecha_inicio):
    if fecha_inicio:
        anio = int(str(fecha_inicio)[:4])
        return f"{codigo} · {anio}/{anio + 1}"
    return codigo


def _referencias(filtros, campo, etiqueta, opciones):
    opciones = list(opciones)
    seleccionado = filtros.get(campo, "")
    if seleccionado not in dict(opciones):
        seleccionado = ""
    return {"campo": campo, "etiqueta": etiqueta, "opciones": opciones, "valor": seleccionado}


def _seccion(params):
    seccion = params.get("seccion")
    return seccion if seccion in dict(SECCIONES) else "costos"


def _pagina(filas, params):
    return Paginator(filas, FILAS_POR_PAGINA).get_page(params.get("pagina", 1))


def _a_vista(filas, unidad):
    """Convierte los valores (guardados en t, t/ha y USD/t) a la unidad elegida."""
    etiquetas = unidades.etiquetas(unidad)
    for fila in filas:
        fila["valor_base"] = fila["valor"]
        magnitud = fila.get("magnitud")
        if magnitud == "masa":
            fila["valor"] = unidades.masa_a_vista(fila["valor"], unidad)
            fila["unidad"] = etiquetas["rinde"]
        elif magnitud == "por_masa":
            valor = unidades.por_masa_a_vista(fila["valor"], unidad)
            fila["valor"] = round(valor, 6) if valor is not None else None
            fila["unidad"] = etiquetas["precio"]
    return filas


def valor_desde_vista(fila, valor, unidad):
    """Inverso de ``_a_vista`` para un valor cargado en el formulario."""
    if fila.get("magnitud") == "masa":
        return round(unidades.masa_desde_vista(valor, unidad), 6)
    if fila.get("magnitud") == "por_masa":
        return round(unidades.por_masa_desde_vista(valor, unidad), 6)
    return valor


def _contexto(params, seccion, filtros, pagina, filas, *, editable=False):
    query = params.copy()
    query.clear()
    query.update({"seccion": seccion})
    query.update({f["campo"]: f["valor"] for f in filtros if f["valor"]})
    return {
        "seccion": seccion, "secciones": SECCIONES, "filtros": filtros,
        "pagina": pagina, "filas": filas, "editable": editable,
        "consulta": query.urlencode(),
    }


def parametros_vigentes(usuario, params, *, editable, unidad=unidades.TONELADAS):
    seccion = _seccion(params)
    cultivos = Cultivo.objects.exclude(BARBECHO).order_by("nombre", "codigo")
    if seccion != "rendimientos":
        cultivos = cultivos.filter(pk__in=costos_para_usuario(usuario).values("cultivo_id"))
    filtros = [_referencias(params, "cultivo", "Cultivo", _opciones(cultivos))]
    cultivo_id = filtros[0]["valor"]
    if seccion == "rendimientos":
        suelos = TipoSuelo.objects.order_by("codigo")
        filtros.append(_referencias(params, "suelo", "Tipo de suelo", _opciones(suelos)))
        if cultivo_id:
            cultivos = cultivos.filter(pk=cultivo_id)
        if filtros[1]["valor"]:
            suelos = suelos.filter(pk=filtros[1]["valor"])
        cultivos = list(cultivos)
        suelos = list(suelos)
        pagina = _pagina(range(len(cultivos) * len(suelos)), params)
        pares = [(cultivos[n // len(suelos)], suelos[n % len(suelos)]) for n in pagina]
        cultivos_pagina = {cultivo for cultivo, _ in pares}
        valores = rendimientos_para_usuario(usuario, cultivos_pagina)
        filas = [{
            "id": f"{cultivo.pk}_{suelo.pk}", "cultivo_id": cultivo.pk, "suelo_id": suelo.pk,
            "cultivo": cultivo.nombre, "suelo": str(suelo), "unidad": "t/ha",
            "valor": valores.get((cultivo.pk, suelo.pk)), "magnitud": "masa",
        } for cultivo, suelo in pares]
    else:
        campanias = [(str(c.pk), _campania_nombre(c.codigo, c.fecha_inicio)) for c in Campania.objects.all()]
        filtros.append(_referencias(params, "campania", "Campaña", campanias))
        costos = costos_para_usuario(usuario).filter(cultivo__in=cultivos).select_related(
            "cultivo", "tipo_costo", "campania", "lote",
        )
        if seccion == "precios":
            costos = costos.filter(tipo_costo__codigo="fsp")
        else:
            costos = costos.exclude(tipo_costo__codigo="fsp")
            tipos = TipoCosto.objects.filter(pk__in=costos.values("tipo_costo_id")).order_by("codigo")
            filtros.extend((
                _referencias(params, "tipo", "Concepto", (
                    (str(t.pk), _tipo_nombre(t.codigo, t.descripcion)) for t in tipos
                )),
                _referencias(params, "lote", "Lote", [
                    ("global", "Sin lote específico"), *_opciones(ordenar_por_codigo_lote(Lote.objects.filter(usuario=usuario))),
                ]),
            ))
        for filtro in filtros:
            campo, valor = filtro["campo"], filtro["valor"]
            if valor:
                campo_id = "tipo_costo_id" if campo == "tipo" else f"{campo}_id"
                costos = costos.filter(**{campo_id: None if valor == "global" else valor})
        pagina = _pagina(costos.order_by("cultivo__nombre", "campania__orden", "tipo_costo__codigo", "lote__codigo", "pk"), params)
        filas = [{
            "id": costo.pk, "cultivo": costo.cultivo.nombre, "valor": costo.valor,
            "concepto": _tipo_nombre(costo.tipo_costo.codigo, costo.tipo_costo.descripcion),
            "campania": _campania_nombre(costo.campania.codigo, costo.campania.fecha_inicio) if costo.campania else "Global",
            "lote": costo.lote.codigo if costo.lote else "—",
            "unidad": "Proporción" if costo.tipo_costo.es_porcentual else costo.tipo_costo.unidad,
            "pendiente": not costo.configurado,
            "magnitud": "por_masa" if costo.tipo_costo.codigo in unidades.COSTOS_POR_MASA else "",
        } for costo in pagina]
    return _contexto(params, seccion, filtros, pagina, _a_vista(filas, unidad), editable=editable)


def parametros_guardados(snapshot, params, unidad=unidades.TONELADAS):
    data = restaurar_entradas(snapshot)
    etiquetas = snapshot.get("etiquetas", {})
    nombres = {c["codigo"]: c["nombre"] or c["codigo"] for c in etiquetas.get("cultivos", [])}
    campanias = {c["codigo"]: _campania_nombre(c["codigo"], c.get("fecha_inicio")) for c in etiquetas.get("campanias", [])}
    suelos = {s["codigo"]: s["nombre"] or s["codigo"] for s in etiquetas.get("suelos", [])}
    lotes = {l["codigo"]: l["nombre"] or l["codigo"] for l in etiquetas.get("lotes", [])}
    cultivos = sorted(c for c in data["i"] if c.upper() != "BARBECHO")
    seccion = _seccion(params)
    filtros = [_referencias(params, "cultivo", "Cultivo", ((c, nombres.get(c, c)) for c in cultivos))]
    if filtros[0]["valor"]:
        cultivos = [filtros[0]["valor"]]
    filas = []
    if seccion == "rendimientos":
        suelos_usados = {suelo for (_, suelo), proporcion in data["ep_dict"].items() if proporcion > 0}
        filtros.append(_referencias(params, "suelo", "Tipo de suelo", (
            (s, suelos.get(s, s)) for s in data["s"] if s in suelos_usados
        )))
        valores = data["y_max_dict"]
        for cultivo, suelo in product(cultivos, _seleccion(filtros[1])):
            filas.append({
                "cultivo": nombres.get(cultivo, cultivo), "suelo": suelos.get(suelo, suelo),
                "unidad": "t/ha", "valor": valores.get((suelo, cultivo), 0), "magnitud": "masa",
            })
    else:
        filtro_campania = _referencias(params, "campania", "Campaña", (
            (c, campanias.get(c, c)) for c in data["c"]
        ))
        filtros.append(filtro_campania)
        codigos = ["fsp"] if seccion == "precios" else [
            codigo for codigo in (*CAMPANIA_COSTOS[1:], *LOTE_COSTOS, *GENERALES_COSTOS)
            if f"{codigo}_dict" in data
        ]
        campanias_elegidas = _seleccion(filtro_campania)
        lote_elegido = ""
        if seccion == "costos":
            filtros.extend((
                _referencias(params, "tipo", "Concepto", ((code, _tipo_nombre(code)) for code in codigos)),
                _referencias(params, "lote", "Lote", (
                    (l, lotes.get(l, l)) for l in data["j"]
                )),
            ))
            codigos = _seleccion(filtros[2])
            lote_elegido = filtros[3]["valor"]
        for codigo in codigos:
            if lote_elegido and codigo not in LOTE_COSTOS:
                continue
            valores = data[f"{codigo}_dict"]
            if codigo in GENERALES_COSTOS:
                if not filtro_campania["valor"]:
                    filas.extend(_fila_costo(codigo, nombres.get(c, c), valores.get(c, 0)) for c in cultivos)
                continue
            grupos = [lote_elegido] if lote_elegido else data["j"] if codigo in LOTE_COSTOS else [None]
            for cultivo, campania, lote in product(cultivos, campanias_elegidas, grupos):
                clave = (cultivo, lote, campania) if lote is not None else (cultivo, campania)
                filas.append(_fila_costo(codigo, nombres.get(cultivo, cultivo), valores.get(clave, 0),
                                         campanias.get(campania, campania), lote or "—"))
    pagina = _pagina(filas, params)
    return _contexto(params, seccion, filtros, pagina, _a_vista(list(pagina.object_list), unidad))


def _seleccion(filtro):
    opciones = [codigo for codigo, _ in filtro["opciones"]]
    return [filtro["valor"]] if filtro["valor"] else opciones


def _fila_costo(codigo, cultivo, valor, campania="Global", lote="—"):
    if codigo in (*GENERALES_COSTOS, "vr"):
        unidad = "Proporción"
    elif codigo in {"fsp", "cp", "cst", "clt"}:
        unidad = "USD/t"
    else:
        unidad = "USD/ha"
    return {"cultivo": cultivo, "concepto": _tipo_nombre(codigo), "valor": valor,
            "campania": campania, "lote": lote, "unidad": unidad,
            "magnitud": "por_masa" if codigo in unidades.COSTOS_POR_MASA else ""}
