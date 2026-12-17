"""Cálculos, consultas y edición de precios y costos."""

from dataclasses import dataclass
from math import isfinite
from typing import Dict, Tuple, Any

from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Exists, OuterRef, Q

from core import unidades
from core.models import Campania, ConfiguracionCultivoUsuario, Costo, Cultivo, Lote, TipoCosto, TipoSuelo
from core.services.authorization import require_authenticated, require_editor
from core.services.arrendamientos import completar_arrendamientos
from core.services.orden_lotes import ordenar_por_codigo_lote

# Componentes oficiales del costo de siembra desagregado
COMPONENTES_SIEMBRA = (
    "sc_seed",
    "sc_agro",
    "sc_fert",
    "sc_labor",
    "sc_structure",
)

COMPONENTES_SIEMBRA_SET = frozenset(COMPONENTES_SIEMBRA)
ARRENDAMIENTO_CODES = ("frc", "vr")


def costos_para_usuario(usuario):
    """Resuelve un valor por clave: personal revisado, referencia o pendiente."""
    require_authenticated(usuario)
    # Separar campaña asignada y global permite usar los índices únicos parciales existentes.
    ref_camp = Costo.objects.filter(
        es_referencia=True,
        cultivo_id=OuterRef("cultivo_id"),
        tipo_costo_id=OuterRef("tipo_costo_id"),
        campania__isnull=False,
        campania_id=OuterRef("campania_id"),
    )
    ref_base = Costo.objects.filter(
        es_referencia=True,
        cultivo_id=OuterRef("cultivo_id"),
        tipo_costo_id=OuterRef("tipo_costo_id"),
        campania__isnull=True,
    )
    pers_camp = Costo.objects.filter(
        usuario=usuario,
        configurado=True,
        lote__isnull=True,
        cultivo_id=OuterRef("cultivo_id"),
        tipo_costo_id=OuterRef("tipo_costo_id"),
        campania__isnull=False,
        campania_id=OuterRef("campania_id"),
    )
    pers_base = Costo.objects.filter(
        usuario=usuario,
        configurado=True,
        lote__isnull=True,
        cultivo_id=OuterRef("cultivo_id"),
        tipo_costo_id=OuterRef("tipo_costo_id"),
        campania__isnull=True,
    )
    sin_referencia = (
        (Q(campania__isnull=False) & ~Exists(ref_camp))
        | (Q(campania__isnull=True) & ~Exists(ref_base))
    )
    propios = Q(usuario=usuario) & (
        Q(configurado=True) | Q(lote__isnull=False) | sin_referencia
    )
    heredados = ~Q(tipo_costo__codigo__in=ARRENDAMIENTO_CODES) & (
        (Q(es_referencia=True, campania__isnull=False) & ~Exists(pers_camp))
        | (Q(es_referencia=True, campania__isnull=True) & ~Exists(pers_base))
    )
    return Costo.objects.filter(propios | heredados)


def calcular_costo_siembra(valores: Dict[str, float]) -> float:
    """Calcula el costo total de siembra (sc) sumando sus 5 componentes.

    Valores es un diccionario donde las claves pueden ser los códigos de los componentes
    ('sc_seed', 'sc_agro', 'sc_fert', 'sc_labor', 'sc_structure').
    """
    return sum(
        float(valores.get(code, 0.0) or 0.0)
        for code in COMPONENTES_SIEMBRA
    )


def calcular_sc_para_cultivo_campania(
    costos_lookup: Dict[Tuple[Any, str, Any, Any], float],
    cultivo_id: Any,
    campania_id: Any,
) -> float:
    """Calcula sc a partir de una lookup de costos con claves (cultivo_id, tipo_codigo, campania_id, lote_id)."""
    return sum(
        float(
            costos_lookup.get(
                (cultivo_id, code, campania_id, None),
                costos_lookup.get((cultivo_id, code, None, None), 0.0),
            )
            or 0.0
        )
        for code in COMPONENTES_SIEMBRA
    )


BARBECHO_COST_Q = Q(cultivo__codigo__icontains="BARBECHO") | Q(cultivo__nombre__icontains="BARBECHO")


@dataclass(frozen=True)
class ActualizacionCostos:
    modificados: int
    pendientes: int = 0
    cultivo_habilitado: Cultivo | None = None


def codigos_tipo_costo(costo_ids):
    """Pares (id de costo como texto, código de su tipo) para los ids dados."""
    return [
        (str(pk), codigo)
        for pk, codigo in Costo.objects.filter(pk__in=costo_ids).values_list("pk", "tipo_costo__codigo")
    ]


def costos_desde_vista(valores, unidad):
    """Los precios por masa se cargan en la unidad elegida y se guardan en USD/t."""
    if unidades.factor(unidad) == 1 or not valores:
        return valores
    codigos = dict(codigos_tipo_costo([pk for pk in valores if pk.isdigit()]))
    convertidos = {}
    for pk, valor in valores.items():
        codigo = codigos.get(pk)
        if codigo in unidades.COSTOS_POR_MASA and valor:
            try:
                numero = float(valor)
            except ValueError:
                pass
            else:
                valor = repr(round(unidades.costo_desde_vista(codigo, numero, unidad), 6))
        convertidos[pk] = valor
    return convertidos


def actualizar_costos(actor, valores, *, cultivo_id=None, habilitar=False):
    """Guarda valores y, si están revisados, habilita el cultivo seleccionado.

    Los costos válidos se guardan aunque queden revisiones pendientes.
    Un identificador inexistente se ignora, como en la edición HTML original.
    """
    require_editor(actor)
    updates = []
    for costo_id, raw_value in valores.items():
        try:
            value = float(raw_value)
            if not isfinite(value) or value < 0:
                raise ValueError("negative")
            updates.append((int(costo_id), value))
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "Los valores deben ser números mayores o iguales a cero."
            ) from exc

    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=actor.pk)
        costos_by_id = costos_para_usuario(actor).in_bulk([pk for pk, _ in updates])
        changed = 0
        for pk, value in updates:
            costo = costos_by_id.get(pk)
            if costo is None:
                continue
            if costo.es_referencia:
                if costo.valor != value:
                    Costo.objects.update_or_create(
                        usuario=actor, cultivo_id=costo.cultivo_id, tipo_costo_id=costo.tipo_costo_id,
                        campania_id=costo.campania_id, lote=None,
                        defaults={"valor": value, "configurado": True},
                    )
                    changed += 1
                continue
            if costo.valor != value:
                costo.valor = value
                changed += 1
            costo.configurado = True
            costo.save(update_fields=["valor", "configurado"])

        pendientes = 0
        cultivo_habilitado = None
        cultivo = obtener_cultivo(cultivo_id) if habilitar else None
        if cultivo is not None:
            preparar_costos_cultivo(actor, cultivo)
            pendientes = contar_costos_pendientes(cultivo, actor)
            if not costos_para_usuario(actor).filter(cultivo=cultivo).exists():
                raise ValidationError("Inicializá el modelo y configurá los costos antes de habilitar el cultivo.")
            if not pendientes:
                ConfiguracionCultivoUsuario.objects.update_or_create(
                    usuario=actor, cultivo=cultivo, defaults={"habilitado_optimizacion": True},
                )
                cultivo.habilitado_optimizacion = True
                cultivo_habilitado = cultivo
    return ActualizacionCostos(changed, pendientes, cultivo_habilitado)


def consultar_costos(usuario, *, selected_tipo="", selected_campania="", selected_cultivo="", selected_page="1", selected_arrendamiento_page="1", solo_pendientes=False):
    require_authenticated(usuario)
    costos = (
        costos_para_usuario(usuario).select_related("cultivo", "tipo_costo", "campania", "lote")
        .exclude(BARBECHO_COST_Q)
    )
    costos = ordenar_por_codigo_lote(costos, campo="lote__codigo", antes=(
        "tipo_costo__codigo", "cultivo__codigo", "campania__orden",
    ))

    if selected_tipo:
        costos = costos.filter(tipo_costo_id=selected_tipo)
    if selected_campania:
        costos = costos.filter(campania_id=selected_campania)
    if selected_cultivo:
        costos = costos.filter(cultivo_id=selected_cultivo)
    if solo_pendientes:
        costos = costos.filter(configurado=False)

    tipo_seleccionado_codigo = (
        TipoCosto.objects.filter(pk=selected_tipo)
        .values_list("codigo", flat=True)
        .first()
        if selected_tipo
        else None
    )
    costos_generales = costos.exclude(tipo_costo__codigo__in=("frc", "vr"))
    costos_arrendamiento = costos.filter(tipo_costo__codigo__in=("frc", "vr"))
    paginator = Paginator(costos_generales, 7)
    page_obj = paginator.get_page(selected_page)
    arrendamiento_paginator = Paginator(costos_arrendamiento, 7)
    arrendamiento_page_obj = arrendamiento_paginator.get_page(
        selected_arrendamiento_page
    )

    return {
        "page_obj": page_obj,
        "paginator": paginator,
        "arrendamiento_page_obj": arrendamiento_page_obj,
        "arrendamiento_paginator": arrendamiento_paginator,
        "show_costos_generales": paginator.count > 0 if solo_pendientes else tipo_seleccionado_codigo not in {"frc", "vr"},
        "show_costos_arrendamiento": tipo_seleccionado_codigo in {"frc", "vr"} or (not selected_tipo and arrendamiento_paginator.count > 0),
        "tipo_seleccionado_codigo": tipo_seleccionado_codigo,
    }


def consultar_totales_siembra(usuario, *, tipo_seleccionado_codigo, selected_campania="", selected_cultivo=""):
    require_authenticated(usuario)
    totales_siembra = []
    if tipo_seleccionado_codigo in (None, *COMPONENTES_SIEMBRA):
        componentes = (
            costos_para_usuario(usuario).filter(tipo_costo__codigo__in=COMPONENTES_SIEMBRA)
            .exclude(BARBECHO_COST_Q)
            .select_related("cultivo", "tipo_costo", "campania")
        )
        if selected_campania:
            componentes = componentes.filter(campania_id=selected_campania)
        if selected_cultivo:
            componentes = componentes.filter(cultivo_id=selected_cultivo)
        agrupados = {}
        for costo in componentes:
            if costo.campania is None:
                continue
            key = (costo.cultivo_id, costo.campania_id)
            grupo = agrupados.setdefault(
                key,
                {
                    "cultivo": costo.cultivo.codigo,
                    "campania": (
                        f"{costo.campania.fecha_inicio.year}/{costo.campania.fecha_inicio.year + 1}"
                        if costo.campania.fecha_inicio
                        else f"{2024 + costo.campania.orden}/{2025 + costo.campania.orden}"
                    ),
                    "valores": {},
                },
            )
            grupo["valores"][costo.tipo_costo.codigo] = costo.valor
        for key, grupo in agrupados.items():
            valores = grupo["valores"]
            grupo["grupo"] = f"{key[0]}-{key[1]}"
            grupo["sc_seed"] = valores.get("sc_seed", 0)
            grupo["sc_agro"] = valores.get("sc_agro", 0)
            grupo["sc_fert"] = valores.get("sc_fert", 0)
            grupo["sc_labor"] = valores.get("sc_labor", 0)
            grupo["sc_structure"] = valores.get("sc_structure", 0)
            grupo["total"] = calcular_costo_siembra(valores)
            totales_siembra.append(grupo)
        totales_siembra.sort(key=lambda item: (item["cultivo"], item["campania"]))

    return totales_siembra


def consultar_catalogos():
    return {
        "campanias": Campania.objects.order_by("orden"),
        "tipos_costo": TipoCosto.objects.order_by("codigo"),
        "cultivos": Cultivo.objects.exclude(
            Q(codigo__icontains="BARBECHO") | Q(nombre__icontains="BARBECHO")
        ).order_by("codigo"),
        "suelos": TipoSuelo.objects.order_by("codigo"),
    }


def obtener_cultivo(cultivo_id):
    return Cultivo.objects.filter(pk=cultivo_id).first() if cultivo_id else None


def contar_costos_pendientes(cultivo, usuario):
    require_authenticated(usuario)
    return costos_para_usuario(usuario).filter(cultivo=cultivo, configurado=False).count() if cultivo else 0


def preparar_costos_cultivo(usuario, cultivo):
    """Crea únicamente las entradas faltantes del propietario, usando referencia del Excel si existe."""
    require_editor(usuario)
    tipos = {obj.codigo: obj for obj in TipoCosto.objects.all()}
    campanias = list(Campania.objects.all())
    lotes = list(Lote.objects.filter(usuario=usuario))
    referencias = {
        (tipo_id, campania_id): valor
        for tipo_id, campania_id, valor in Costo.objects.filter(
            es_referencia=True, cultivo=cultivo,
        ).values_list("tipo_costo_id", "campania_id", "valor")
    }
    for codigo in ("tf", "scp", "st", "fsp", *COMPONENTES_SIEMBRA, "hc", "cp", "cst", "clt", "frc", "vr"):
        if codigo not in tipos:
            continue
        if codigo in ("tf", "scp", "st"):
            combinations = [(None, None)]
        elif codigo in ("frc", "vr"):
            combinations = [(campania, lote) for campania in campanias for lote in lotes]
        else:
            combinations = [(campania, None) for campania in campanias]
        for campania, lote in combinations:
            clave_ref = (tipos[codigo].pk, campania.pk if campania else None)
            if lote is None and clave_ref in referencias:
                continue
            en_ref = lote is not None and clave_ref in referencias
            Costo.objects.get_or_create(
                usuario=usuario, cultivo=cultivo, tipo_costo=tipos[codigo],
                campania=campania, lote=lote,
                defaults={
                    "valor": referencias[clave_ref] if en_ref else 0.0,
                    "configurado": en_ref,
                },
            )



def anio_base_costos():
    return (Campania.objects.order_by("orden")
            .values_list("fecha_inicio__year", flat=True).first() or 2025)


def preparar_arrendamientos_lote(usuario, lote):
    require_editor(usuario)
    completar_arrendamientos(Lote.objects.filter(pk=lote.pk, usuario=usuario))
