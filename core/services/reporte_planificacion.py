"""Reporte económico y productivo de una planificación resuelta.

Replica los indicadores de ``save_to_excel`` del modelo de referencia
(docs/Plan_agricola_v5.1 (1).py): resumen de ingresos y egresos, indicadores
económicos por campaña, ingresos y egresos por cultivo y campaña, margen bruto
real por hectárea y resultado por lote.

Todo se calcula con los parámetros congelados al ejecutar (``datos_entrada``)
y la producción que eligió el solver (``AsignacionLoteSlot.rendimiento``, la
variable Y del modelo, en toneladas), así el reporte no cambia aunque después
se editen precios o costos. Las cantidades se devuelven en toneladas; la
conversión a la unidad del usuario se hace al mostrarlas.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from core.services.orden_lotes import clave_codigo_lote
from core.services.planificacion_escenario import restaurar_entradas

CONCEPTOS_EGRESO = (
    ("siembra", "Costo de cultivo (siembra)"),
    ("cosecha", "Costo de cosecha"),
    ("arrendamiento", "Arrendamiento"),
    ("comercializacion", "Comercialización"),
    ("acondicionamiento", "Acondicionamiento"),
    ("flete", "Flete"),
)
CLAVES_EGRESO = tuple(clave for clave, _ in CONCEPTOS_EGRESO)


class ReporteNoDisponible(Exception):
    """La planificación no tiene los datos necesarios para el reporte."""


@dataclass
class Acumulado:
    ha: float = 0.0
    produccion: float = 0.0
    ingreso: float = 0.0
    egresos: dict = field(default_factory=lambda: dict.fromkeys(CLAVES_EGRESO, 0.0))

    def sumar(self, ha, produccion, ingreso, egresos):
        self.ha += ha
        self.produccion += produccion
        self.ingreso += ingreso
        for clave, valor in egresos.items():
            self.egresos[clave] += valor

    @property
    def poscosecha(self):
        return self.egresos["comercializacion"] + self.egresos["acondicionamiento"] + self.egresos["flete"]

    @property
    def egreso_total(self):
        return sum(self.egresos.values())

    @property
    def inversion(self):
        # Como en v5.1: costos de cultivo (siembra) + arrendamiento.
        return self.egresos["siembra"] + self.egresos["arrendamiento"]

    @property
    def margen(self):
        return self.ingreso - self.egreso_total


def _dividir(numerador, denominador):
    return numerador / denominador if denominador else None


def _nombre_campania(campania):
    fecha = campania.get("fecha_inicio")
    if fecha:
        anio = int(str(fecha)[:4])
        return f"{campania['codigo']} · {anio}/{anio + 1}"
    return campania["codigo"]


def _indicadores(acumulado):
    return {
        "ingreso": acumulado.ingreso,
        "egresos": acumulado.egreso_total,
        "inversion": acumulado.inversion,
        "margen": acumulado.margen,
        "rentabilidad": _dividir(acumulado.margen, acumulado.inversion),
        "rotacion_inversion": _dividir(acumulado.ingreso, acumulado.inversion),
        "productividad": _dividir(acumulado.ingreso, acumulado.egreso_total),
    }


def construir_reporte(planificacion):
    snapshot = planificacion.datos_entrada or {}
    if snapshot.get("version") != 1 or not snapshot.get("parametros"):
        raise ReporteNoDisponible(
            "Esta planificación no guardó sus datos de ejecución; volvé a ejecutarla para ver el reporte."
        )
    data = restaurar_entradas(snapshot)
    etiquetas = snapshot.get("etiquetas", {})
    cultivos_por_id = {obj["id"]: obj for obj in etiquetas.get("cultivos", [])}
    lotes_por_id = {obj["id"]: obj for obj in etiquetas.get("lotes", [])}
    slots_por_id = {obj["id"]: obj["codigo"] for obj in etiquetas.get("slots", [])}
    campanias = {obj["codigo"]: obj for obj in etiquetas.get("campanias", [])}
    orden_campanias = list(data["c"])
    campania_de_slot = {slot: camp for camp in data["c"] for slot in data["tc_dict"][camp]}

    def param(nombre, *clave):
        return data.get(f"{nombre}_dict", {}).get(clave[0] if len(clave) == 1 else clave, 0.0) or 0.0

    total = Acumulado()
    por_campania = defaultdict(Acumulado)
    por_cultivo_campania = defaultdict(Acumulado)
    por_lote = defaultdict(Acumulado)
    cultivos_por_lote = defaultdict(list)

    asignaciones = planificacion.asignaciones.select_related("lote", "cultivo", "slot").order_by("slot__orden")
    for asig in asignaciones:
        cultivo = cultivos_por_id.get(asig.cultivo_id, {"codigo": asig.cultivo.codigo, "nombre": asig.cultivo.nombre})
        i = cultivo["codigo"]
        j = lotes_por_id.get(asig.lote_id, {"codigo": asig.lote.codigo})["codigo"]
        t = slots_por_id.get(asig.slot_id, asig.slot.codigo)
        c = campania_de_slot.get(t)
        if c is None:
            continue
        barbecho = cultivo.get("barbecho") or i.upper() == "BARBECHO"
        ha = data["ha"].get(j, 0.0)
        y = asig.rendimiento or 0.0
        precio = param("fsp", i, c)
        ingreso = precio * y
        egresos = {
            "siembra": param("sc", i, c) * ha,
            "cosecha": param("hc", i, c) * ha,
            "arrendamiento": param("frc", i, j, c) * ha + precio * param("vr", i, j, c) * y,
            "comercializacion": param("tf", i) * precio * y,
            "acondicionamiento": param("scp", i) * param("cp", i, c) * y,
            "flete": (param("st", i) * param("cst", i, c) + param("clt", i, c)) * y,
        }
        ha_sembrada = 0.0 if barbecho else ha
        for acumulado in (total, por_campania[c], por_lote[j]):
            acumulado.sumar(ha_sembrada, y, ingreso, egresos)
        if not barbecho:
            por_cultivo_campania[(i, c)].sumar(ha, y, ingreso, egresos)
            cultivos_por_lote[j].append(cultivo.get("nombre") or i)

    nombres_cultivo = {obj["codigo"]: obj.get("nombre") or obj["codigo"] for obj in cultivos_por_id.values()}

    indicadores_campania = [
        {"campania": _nombre_campania(campanias.get(c, {"codigo": c})), **_indicadores(por_campania[c])}
        for c in orden_campanias if c in por_campania
    ]

    filas_cultivo = []
    for (i, c), acumulado in sorted(
        por_cultivo_campania.items(),
        key=lambda item: (orden_campanias.index(item[0][1]), nombres_cultivo.get(item[0][0], item[0][0])),
    ):
        precio = param("fsp", i, c)
        rinde = _dividir(acumulado.produccion, acumulado.ha)
        por_ha = {clave: _dividir(valor, acumulado.ha) for clave, valor in acumulado.egresos.items()}
        subtotal = sum(v for k, v in por_ha.items() if k != "arrendamiento" and v is not None)
        ingreso_ha = _dividir(acumulado.ingreso, acumulado.ha)
        contribucion = precio * (1 - param("tf", i)) - (
            param("scp", i) * param("cp", i, c) + param("st", i) * param("cst", i, c) + param("clt", i, c)
        )
        filas_cultivo.append({
            "cultivo": nombres_cultivo.get(i, i),
            "campania": _nombre_campania(campanias.get(c, {"codigo": c})),
            "ha": acumulado.ha,
            "produccion": acumulado.produccion,
            "ingreso": acumulado.ingreso,
            "egresos": dict(acumulado.egresos),
            "poscosecha": acumulado.poscosecha,
            "egreso_total": acumulado.egreso_total,
            "margen": acumulado.margen,
            # Margen bruto real por hectárea (hoja RDO_Margen_Bruto de v5.1).
            "precio": precio,
            "rinde": rinde,
            "ingreso_ha": ingreso_ha,
            "egresos_ha": por_ha,
            "subtotal_ha": subtotal,
            "margen_bruto_ha": (ingreso_ha or 0.0) - subtotal,
            "margen_con_arrendamiento_ha": (ingreso_ha or 0.0) - subtotal - (por_ha["arrendamiento"] or 0.0),
            "rendimiento_indiferencia": (
                (param("sc", i, c) + param("hc", i, c)) / contribucion if contribucion > 0 else None
            ),
        })

    filas_lote = [
        {
            "lote": codigo,
            "nombre": next((obj.get("nombre") for obj in lotes_por_id.values() if obj["codigo"] == codigo), "") or codigo,
            "superficie": data["ha"].get(codigo, 0.0),
            "cultivos": " → ".join(cultivos_por_lote[codigo]) or "Barbecho",
            "produccion": acumulado.produccion,
            "ingreso": acumulado.ingreso,
            "egresos": acumulado.egreso_total,
            "margen": acumulado.margen,
            "margen_ha": _dividir(acumulado.margen, data["ha"].get(codigo, 0.0)),
        }
        for codigo, acumulado in sorted(por_lote.items(), key=lambda item: clave_codigo_lote(item[0]))
    ]

    produccion_cultivo = defaultdict(lambda: {"ha": 0.0, "produccion": 0.0})
    for (i, _), acumulado in por_cultivo_campania.items():
        produccion_cultivo[i]["ha"] += acumulado.ha
        produccion_cultivo[i]["produccion"] += acumulado.produccion
    filas_produccion = sorted(
        (
            {"cultivo": nombres_cultivo.get(i, i), "ha": valores["ha"], "produccion": valores["produccion"],
             "rinde": _dividir(valores["produccion"], valores["ha"])}
            for i, valores in produccion_cultivo.items()
        ),
        key=lambda fila: -fila["produccion"],
    )

    colores = ("#166534", "#4d8b4f", "#7c3aed", "#2563b9", "#eab308", "#f97316")
    composicion_egresos = [
        {"concepto": etiqueta, "valor": total.egresos[clave], "color": color,
         "porcentaje": _dividir(total.egresos[clave] * 100, total.egreso_total) or 0.0}
        for (clave, etiqueta), color in zip(CONCEPTOS_EGRESO, colores)
    ]

    return {
        "composicion_egresos": composicion_egresos,
        "resumen": {
            "ingreso": total.ingreso,
            "egresos": dict(total.egresos),
            "poscosecha": total.poscosecha,
            "egreso_total": total.egreso_total,
            "margen": total.margen,
            "ilu": planificacion.ilu,
            "ha_sembradas": total.ha,
            "superficie": sum(data["ha"].values()),
            "produccion": total.produccion,
            "campanias": len(orden_campanias),
            **{k: v for k, v in _indicadores(total).items() if k not in {"ingreso", "egresos", "margen"}},
        },
        "conceptos_egreso": CONCEPTOS_EGRESO,
        "indicadores_campania": indicadores_campania,
        "indicadores_total": _indicadores(total),
        "cultivos": filas_cultivo,
        "produccion_cultivo": filas_produccion,
        "lotes": filas_lote,
    }
