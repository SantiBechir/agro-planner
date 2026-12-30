"""Operaciones de lotes y ambientes, independientes de la interfaz HTTP."""

import re
from math import isfinite

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from core.models import Ambiente, AsignacionLoteSlot, Lote, Planificacion, TipoSuelo
from core.services.authorization import require_editor


class LoteConPlanificacionesError(ValidationError):
    """El lote figura en planificaciones guardadas y requiere confirmación explícita."""

    def __init__(self, planificaciones):
        self.planificaciones = list(planificaciones)
        nombres = ", ".join(plan.nombre for plan in self.planificaciones)
        super().__init__(
            f"El lote figura en {len(self.planificaciones)} planificación(es) guardada(s): {nombres}."
        )


def _next_lote_codigo(actor):
    max_n = 0
    for codigo in Lote.objects.filter(usuario=actor).values_list("codigo", flat=True):
        match = re.fullmatch(r"J(\d+)", codigo or "")
        if match:
            max_n = max(max_n, int(match.group(1)))
    return f"J{max_n + 1}"


MAX_AMBIENTES_POR_LOTE = 3


def validar_ambientes(ambientes):
    """Recibe una secuencia de (suelo_id, rendimiento, superficie)."""
    if not ambientes:
        raise ValidationError("Debe cargar al menos un ambiente para el lote.")
    if len(ambientes) > MAX_AMBIENTES_POR_LOTE:
        raise ValidationError(
            f"Puede cargar hasta {MAX_AMBIENTES_POR_LOTE} ambientes por lote."
        )
    suelos = {str(s.pk): s for s in TipoSuelo.objects.all()}
    vistos = set()
    data = []
    for suelo_id, rendimiento, ha_raw in ambientes:
        suelo_id = str(suelo_id)
        if suelo_id not in suelos:
            raise ValidationError("Cada ambiente debe tener un tipo de suelo válido.")
        if rendimiento not in ("A", "M", "B"):
            raise ValidationError("El rendimiento esperado debe ser Alto, Medio o Bajo.")
        clave = (suelo_id, rendimiento)
        if clave in vistos:
            raise ValidationError(
                "No puede repetir el mismo tipo de suelo y nivel de rendimiento en dos ambientes del lote."
            )
        vistos.add(clave)
        try:
            ha = float(ha_raw)
            if not isfinite(ha) or ha <= 0:
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise ValidationError("La superficie de cada ambiente debe ser un número mayor a cero.") from exc
        data.append((suelos[suelo_id], rendimiento, ha))
    return data


def _suelo_dominante(ambientes_data):
    """Tipo de suelo con mayor superficie acumulada dentro del lote."""
    por_suelo = {}
    suelos_obj = {}
    for suelo, _, ha in ambientes_data:
        por_suelo[suelo.pk] = por_suelo.get(suelo.pk, 0.0) + ha
        suelos_obj[suelo.pk] = suelo
    return suelos_obj[max(por_suelo, key=lambda pk: por_suelo[pk])]


def _validar_lote(actor, nombre, ambientes, *, lote_id=None):
    # El nombre conserva prioridad sobre los errores de ambientes en el formulario.
    if not nombre:
        raise ValidationError("El nombre del lote es obligatorio.")
    if len(nombre) > 100:
        raise ValidationError("El nombre del lote debe tener hasta 100 caracteres.")
    existentes = Lote.objects.filter(usuario=actor, nombre__iexact=nombre)
    if lote_id is not None:
        existentes = existentes.exclude(pk=lote_id)
    if existentes.exists():
        raise ValidationError(f'Ya existe un lote con el nombre "{nombre}".')
    data = validar_ambientes(ambientes)
    if not isfinite(sum(ha for _, _, ha in data)):
        raise ValidationError("La superficie total del lote está fuera de rango.")
    return data


def _guardar_ambientes(lote, ambientes):
    Ambiente.objects.bulk_create([
        Ambiente(lote=lote, tipo_suelo=suelo, rendimiento_esperado=rendimiento, superficie_ha=ha)
        for suelo, rendimiento, ha in ambientes
    ])


def crear_lote(actor, *, nombre, ambientes):
    require_editor(actor)
    nombre = nombre.strip()
    data = _validar_lote(actor, nombre, ambientes)
    try:
        with transaction.atomic():
            lote = Lote.objects.create(
                usuario=actor, codigo=_next_lote_codigo(actor), nombre=nombre,
                superficie_ha=sum(ha for _, _, ha in data),
                tipo_suelo=_suelo_dominante(data),
                max_cultivos_principales=10, max_cultivos_secundarios=10,
                habilitado=True,
            )
            _guardar_ambientes(lote, data)
            from core.services.costos import preparar_arrendamientos_lote
            preparar_arrendamientos_lote(actor, lote)
    except IntegrityError as exc:
        raise ValidationError(f'Ya existe un lote con el nombre "{nombre}".') from exc
    return lote


def actualizar_lote(actor, lote_id, *, nombre, ambientes):
    require_editor(actor)
    lote = Lote.objects.get(pk=lote_id, usuario=actor)
    nombre = nombre.strip()
    data = _validar_lote(actor, nombre, ambientes, lote_id=lote.pk)
    with transaction.atomic():
        lote.nombre = nombre
        lote.superficie_ha = sum(ha for _, _, ha in data)
        lote.tipo_suelo = _suelo_dominante(data)
        lote.save(update_fields=["nombre", "superficie_ha", "tipo_suelo"])
        lote.ambientes.all().delete()
        _guardar_ambientes(lote, data)
    return lote


def alternar_lote(actor, lote_id):
    require_editor(actor)
    lote = Lote.objects.get(pk=lote_id, usuario=actor)
    lote.habilitado = not lote.habilitado
    lote.save(update_fields=["habilitado"])
    return lote


def planificaciones_por_lote(usuario, lote_ids):
    """Mapea cada lote_id a las planificaciones del usuario que lo referencian."""
    target_ids = {int(pk) for pk in lote_ids}
    if not target_ids:
        return {}
    planes = list(
        Planificacion.objects.filter(usuario=usuario).order_by("-fecha_creacion")
    )
    resultado = {pk: [] for pk in target_ids}
    if not planes:
        return resultado
    asig_por_plan = {}
    for lote_id, plan_id in (
        AsignacionLoteSlot.objects.filter(
            planificacion__usuario=usuario,
            lote_id__in=target_ids,
        )
        .values_list("lote_id", "planificacion_id")
        .distinct()
    ):
        asig_por_plan.setdefault(plan_id, set()).add(str(lote_id))
    target_strs = {str(pk): pk for pk in target_ids}
    for plan in planes:
        refs = set(asig_por_plan.get(plan.pk, ()))
        escenario = plan.escenario or {}
        for ref in escenario.get("lotes", []) or ():
            if ref is not None:
                refs.add(str(ref))
        etiquetas = (plan.datos_entrada or {}).get("etiquetas") or {}
        for item in etiquetas.get("lotes", []) or ():
            if isinstance(item, dict) and item.get("id") is not None:
                refs.add(str(item["id"]))
        for ref in refs:
            lote_pk = target_strs.get(ref)
            if lote_pk is not None:
                resultado[lote_pk].append(plan)
    return resultado


def planificaciones_asociadas_a_lote(usuario, lote):
    return planificaciones_por_lote(usuario, [lote.pk]).get(lote.pk, [])


def eliminar_lote(actor, lote_id, *, eliminar_planificaciones=False):
    """Elimina definitivamente un lote y, si se confirma, sus planificaciones asociadas."""
    require_editor(actor)
    with transaction.atomic():
        if connection.vendor == "postgresql":
            # Mismo advisory lock que solicitar_planificacion para serializar admisión y borrado.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [800031])
        lote = Lote.objects.select_for_update().get(pk=lote_id, usuario=actor)
        asociadas = planificaciones_asociadas_a_lote(actor, lote)
        if asociadas:
            asociadas_bloqueadas = list(
                Planificacion.objects.select_for_update()
                .filter(pk__in=[plan.pk for plan in asociadas], usuario=actor)
                .order_by("-fecha_creacion")
            )
            if any(
                plan.estado in (Planificacion.Estado.PENDIENTE, Planificacion.Estado.EJECUTANDO)
                for plan in asociadas_bloqueadas
            ):
                raise ValidationError(
                    "No se puede eliminar el lote porque tiene planificaciones en espera o en ejecución."
                )
            if not eliminar_planificaciones:
                raise LoteConPlanificacionesError(asociadas_bloqueadas)
            Planificacion.objects.filter(
                pk__in=[plan.pk for plan in asociadas_bloqueadas],
                usuario=actor,
            ).delete()
            cantidad_planes = len(asociadas_bloqueadas)
        else:
            cantidad_planes = 0
        nombre = lote.nombre
        lote.delete()
    return nombre, cantidad_planes
