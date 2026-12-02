"""Analytical indicators derived from the database without changing the solver."""

from collections import defaultdict

from django.db.models import Q

from core.models import Campania, CompatibilidadCultivoSuelo, Cultivo, Lote
from core.services.authorization import require_authenticated
from core.services.costos import calcular_sc_para_cultivo_campania, costos_para_usuario
from core.services.rendimientos import rendimientos_para_usuario


# Escenarios de productividad del modelo v5.1.
PRODUCTIVITY_LEVELS = {"A": 1.2, "M": 1.0, "B": 0.8}


def build_economic_indicators(usuario):
    """Return margins and break-even yields from the current database inputs.

    This mirrors the current solver's revenue and cost equations.  It never
    instantiates or changes the Pyomo model, the database, or Excel inputs.
    """
    require_authenticated(usuario)
    barbecho_q = Q(codigo__iexact="BARBECHO") | Q(nombre__iexact="BARBECHO")
    cultivos = list(Cultivo.objects.filter(pk__in=costos_para_usuario(usuario).values("cultivo_id")).exclude(barbecho_q).order_by("codigo"))
    campanias = list(Campania.objects.order_by("orden"))

    values = _cost_values(cultivos, usuario)
    yield_by_crop_soil = rendimientos_para_usuario(usuario, cultivos)
    soils_by_crop = defaultdict(list)
    compatible = set()
    for compatibility in CompatibilidadCultivoSuelo.objects.filter(
        cultivo__in=cultivos, compatible=True
    ).select_related("tipo_suelo"):
        soils_by_crop[compatibility.cultivo_id].append(compatibility.tipo_suelo)
        compatible.add((compatibility.cultivo_id, compatibility.tipo_suelo_id))
    rental_by_crop_campaign = _average_rental_per_hectare(
        cultivos, campanias, usuario, costs=values, compatible=compatible
    )

    margins = []
    break_even = []
    for cultivo in cultivos:
        for campania in campanias:
            inputs = _inputs_for(cultivo.id, campania.id, values)
            for suelo in soils_by_crop[cultivo.id]:
                base_yield = yield_by_crop_soil.get((cultivo.id, suelo.id))
                if base_yield is None:
                    continue
                for level, factor in PRODUCTIVITY_LEVELS.items():
                    yield_ton_ha = base_yield * factor
                    row = _margin_row(
                        cultivo,
                        campania,
                        suelo,
                        level,
                        yield_ton_ha,
                        inputs,
                        rental_by_crop_campaign[(cultivo.id, campania.id)],
                    )
                    margins.append(row)
                    break_even.append(
                        {
                            "cultivo": cultivo.codigo,
                            "cultivo_id": cultivo.id,
                            "campania": _campania_label(campania),
                            "campania_id": campania.id,
                            "suelo": suelo.nombre,
                            "suelo_id": suelo.id,
                            "nivel": level,
                            "rendimiento_estimado": yield_ton_ha,
                            "rendimiento_indiferencia": row["rendimiento_indiferencia"],
                            "precio_neto": row["precio_neto"],
                        }
                    )
    return {"margins": margins, "break_even": break_even}


def _cost_values(cultivos, usuario):
    values = {}
    for costo in costos_para_usuario(usuario).filter(cultivo__in=cultivos).select_related(
        "tipo_costo"
    ):
        values[(costo.cultivo_id, costo.tipo_costo.codigo, costo.campania_id, costo.lote_id)] = costo.valor
    return values


def _campania_label(campania):
    if campania.fecha_inicio:
        inicio = campania.fecha_inicio.year
    else:
        inicio = 2024 + campania.orden
    return f"{inicio}/{inicio + 1}"


def _inputs_for(cultivo_id, campania_id, values):
    def value(code):
        return values.get(
            (cultivo_id, code, campania_id, None),
            values.get((cultivo_id, code, None, None), 0.0),
        )

    inputs = {
        code: value(code)
        for code in ("fsp", "hc", "tf", "scp", "cp", "st", "cst", "clt")
    }
    sc_val = calcular_sc_para_cultivo_campania(
        values, cultivo_id, campania_id
    )
    inputs["sc"] = sc_val if sc_val > 0 or not value("sc") else value("sc")
    return inputs


def _average_rental_per_hectare(cultivos, campanias, usuario, *, costs=None, compatible=None):
    """Weighted rental inputs per ha, using the solver's fixed/variable inputs."""
    result = defaultdict(lambda: (0.0, 0.0))
    lots = list(Lote.objects.filter(usuario=usuario).select_related("tipo_suelo"))
    if costs is None:
        costs = _cost_values(cultivos, usuario)

    if compatible is None:
        compatible = {
            (item.cultivo_id, item.tipo_suelo_id)
            for item in CompatibilidadCultivoSuelo.objects.filter(
                cultivo__in=cultivos, compatible=True
            )
        }
    for cultivo in cultivos:
        for campania in campanias:
            total_area = total_fixed = total_variable_rate = 0.0
            for lote in lots:
                if (cultivo.id, lote.tipo_suelo_id) not in compatible:
                    continue
                fixed = costs.get((cultivo.id, "frc", campania.id, lote.id), 0.0)
                variable_rate = costs.get(
                    (cultivo.id, "vr", campania.id, lote.id), 0.0
                )
                total_fixed += fixed * lote.superficie_ha
                total_variable_rate += variable_rate * lote.superficie_ha
                total_area += lote.superficie_ha
            result[(cultivo.id, campania.id)] = (
                (
                    total_fixed / total_area,
                    total_variable_rate / total_area,
                )
                if total_area
                else (0.0, 0.0)
            )
    return result


def _margin_row(cultivo, campania, suelo, level, yield_ton_ha, inputs, rental):
    fixed_rent, variable_rent_rate = rental
    price = inputs["fsp"]
    cultivation = inputs["sc"]
    harvest = inputs["hc"]
    commercial = inputs["tf"] * price * yield_ton_ha
    conditioning = inputs["scp"] * inputs["cp"] * yield_ton_ha
    transport = (
        inputs["st"] * inputs["cst"] + inputs["clt"]
    ) * yield_ton_ha
    gross_income = price * yield_ton_ha
    direct_costs = cultivation + harvest + commercial + conditioning + transport
    variable_rent = price * variable_rent_rate * yield_ton_ha
    price_net = price * (1 - inputs["tf"]) - inputs["scp"] * inputs["cp"] - (
        inputs["st"] * inputs["cst"] + inputs["clt"]
    )
    break_even = (cultivation + harvest) / price_net if price_net > 0 else None

    return {
        "cultivo": cultivo.codigo,
        "cultivo_id": cultivo.id,
        "campania": _campania_label(campania),
        "campania_id": campania.id,
        "suelo": suelo.nombre,
        "suelo_id": suelo.id,
        "nivel": level,
        "precio_cosecha": price,
        "rendimiento": yield_ton_ha,
        "ingreso_bruto": gross_income,
        "costo_cultivo": cultivation,
        "costo_cosecha": harvest,
        "costo_comercializacion": commercial,
        "costo_acondicionamiento": conditioning,
        "costo_flete": transport,
        "costo_arrendamiento_fijo": fixed_rent,
        "costo_arrendamiento_variable": variable_rent,
        "costos_directos": direct_costs,
        "subtotal_costos": direct_costs,
        "costo_arrendamiento": fixed_rent + variable_rent,
        "margen_bruto": gross_income - direct_costs,
        "margen_con_arrendamiento": gross_income - direct_costs - fixed_rent - variable_rent,
        "precio_neto": price_net,
        "rendimiento_indiferencia": break_even,
    }
