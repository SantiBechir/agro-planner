"""Alta agronómica y económica de cultivos en una única transacción."""

import unicodedata
from datetime import datetime
from math import isfinite

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef

from core.models import (
    AsignacionLoteSlot, ConfiguracionCultivoUsuario, CompatibilidadCultivoSuelo,
    Costo, Cultivo, HistorialLoteCultivo, LimiteSuperficieCultivoCampania,
    RendimientoCultivoSuelo, RendimientoCultivoSueloUsuario, TipoSuelo,
)
from core.services.authorization import require_authenticated, require_editor


def cultivos_habilitados_para_usuario(usuario):
    """Cultivos habilitados para el usuario: preferencia personal o catálogo base del Excel."""
    require_authenticated(usuario)
    config_propia = ConfiguracionCultivoUsuario.objects.filter(
        usuario=usuario, cultivo_id=OuterRef("pk"),
    )
    tiene_referencia = Costo.objects.filter(
        es_referencia=True, cultivo_id=OuterRef("pk"),
    )
    return Cultivo.objects.filter(
        Exists(config_propia.filter(habilitado_optimizacion=True))
        | (~Exists(config_propia) & Exists(tiene_referencia))
    )


def _parse_fecha_campania(valor, base_year):
    """Convierte 'MM-DD', 'DD/MM' o 'YYYY-MM-DD' en una fecha dentro de la campaña 01/06–31/05."""
    valor = (valor or "").strip()
    if len(valor) == 10 and valor[4] == "-" and valor[7] == "-":
        return datetime.strptime(valor, "%Y-%m-%d")
    if "-" in valor:
        mes_raw, dia_raw = valor.split("-", 1)
    elif "/" in valor:
        dia_raw, mes_raw = valor.split("/", 1)
    else:
        raise ValueError("Formato de fecha inválido")
    mes, dia = int(mes_raw), int(dia_raw)
    anio = base_year if mes >= 6 else base_year + 1
    return datetime(anio, mes, dia)


def _validar_datos_cultivo(*, nombre, tipo, duracion_dias, siembra_inicio_fecha,
                           siembra_fin_fecha, rendimientos, excluir_pk=None):
    nombre = (nombre or "").strip()
    if len(nombre) > 100:
        raise ValidationError("El nombre del cultivo debe tener hasta 100 caracteres.")
    codigo = (
        unicodedata.normalize("NFD", nombre).encode("ascii", "ignore")
        .decode("utf-8").upper().strip()
    ) if nombre else ""
    qs_nombre = Cultivo.objects.filter(nombre__iexact=nombre)
    if excluir_pk is not None:
        qs_nombre = qs_nombre.exclude(pk=excluir_pk)
    if nombre and qs_nombre.exists():
        raise ValidationError(f"Ya existe un cultivo con el nombre '{nombre}'.")
    if excluir_pk is None and Cultivo.objects.filter(codigo=codigo).exists():
        raise ValidationError(f"Ya existe un cultivo con el código '{codigo}'.")
    if not all((codigo, nombre, tipo, duracion_dias, siembra_inicio_fecha, siembra_fin_fecha)):
        raise ValidationError("Todos los campos son obligatorios.")
    if len(codigo) > 50 or tipo not in Cultivo.Tipo.values:
        raise ValidationError("El tipo de cultivo o la longitud del nombre no es válido.")
    try:
        base_year = datetime.now().year
        base_date = datetime(base_year, 6, 1)
        inicio_dt = _parse_fecha_campania(siembra_inicio_fecha, base_year)
        fin_dt = _parse_fecha_campania(siembra_fin_fecha, base_year)
        siembra_inicio = (inicio_dt - base_date).days + 1
        siembra_fin = (fin_dt - base_date).days + 1
    except (TypeError, ValueError) as exc:
        raise ValidationError("Ingrese fechas de siembra válidas.") from exc
    if siembra_fin < siembra_inicio:
        raise ValidationError("La fecha de fin de siembra no puede ser anterior a la de inicio.")
    try:
        duracion = int(duracion_dias)
        if not 1 <= duracion <= 365:
            raise ValueError
        rendimientos_limpios = {
            key: float(value.strip().replace(",", ".")) if isinstance(value, str) else float(value)
            for key, value in rendimientos.items()
        }
        if any(not isfinite(value) or value < 0 for value in rendimientos_limpios.values()):
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError(
            "Ingrese una duración de 1 a 365 días y rendimientos válidos mayores o iguales a cero."
        ) from exc
    return {
        "codigo": codigo.strip().upper(),
        "nombre": nombre,
        "tipo": tipo,
        "duracion": duracion,
        "siembra_inicio": siembra_inicio,
        "siembra_fin": siembra_fin,
        "rendimientos": rendimientos_limpios,
    }


def crear_cultivo(actor, *, nombre, tipo, duracion_dias, siembra_inicio_fecha,
                  siembra_fin_fecha, no_repetir, rendimientos):
    require_editor(actor)
    datos = _validar_datos_cultivo(
        nombre=nombre, tipo=tipo, duracion_dias=duracion_dias,
        siembra_inicio_fecha=siembra_inicio_fecha,
        siembra_fin_fecha=siembra_fin_fecha, rendimientos=rendimientos,
    )
    try:
        with transaction.atomic():
            cultivo = Cultivo.objects.create(
                codigo=datos["codigo"],
                nombre=datos["nombre"],
                creado_por=actor,
                tipo=datos["tipo"],
                duracion_dias=datos["duracion"],
                siembra_inicio=datos["siembra_inicio"],
                siembra_fin=datos["siembra_fin"],
                no_repetir_sin_intermedio=no_repetir,
                habilitado_optimizacion=False,
            )

            # Crear rendimientos y compatibilidades por cada tipo de suelo
            tipos_suelo = TipoSuelo.objects.all()
            for suelo in tipos_suelo:
                rend_val = datos["rendimientos"].get(suelo.id, 0.0)
                RendimientoCultivoSuelo.objects.create(
                    cultivo=cultivo,
                    tipo_suelo=suelo,
                    valor=float(rend_val)
                )
                CompatibilidadCultivoSuelo.objects.create(
                    cultivo=cultivo,
                    tipo_suelo=suelo,
                    compatible=True
                )

            from core.services.costos import preparar_costos_cultivo
            ConfiguracionCultivoUsuario.objects.create(usuario=actor, cultivo=cultivo)
            preparar_costos_cultivo(actor, cultivo)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Los datos del cultivo no son válidos.") from exc
    return cultivo


def actualizar_cultivo(actor, *, cultivo_id, nombre, tipo, duracion_dias,
                       siembra_inicio_fecha, siembra_fin_fecha, no_repetir, rendimientos):
    """Edita los parámetros agronómicos de un cultivo propio manteniendo su código fijo."""
    require_editor(actor)
    with transaction.atomic():
        cultivo = (
            Cultivo.objects.select_for_update()
            .filter(pk=cultivo_id, creado_por=actor)
            .first()
        )
        if cultivo is None:
            raise PermissionDenied("Solo podés editar los cultivos que agregaste.")
        datos = _validar_datos_cultivo(
            nombre=nombre, tipo=tipo, duracion_dias=duracion_dias,
            siembra_inicio_fecha=siembra_inicio_fecha,
            siembra_fin_fecha=siembra_fin_fecha, rendimientos=rendimientos,
            excluir_pk=cultivo.pk,
        )
        cultivo.nombre = datos["nombre"]
        cultivo.tipo = datos["tipo"]
        cultivo.duracion_dias = datos["duracion"]
        cultivo.siembra_inicio = datos["siembra_inicio"]
        cultivo.siembra_fin = datos["siembra_fin"]
        cultivo.no_repetir_sin_intermedio = bool(no_repetir)
        cultivo.save(update_fields=[
            "nombre", "tipo", "duracion_dias",
            "siembra_inicio", "siembra_fin", "no_repetir_sin_intermedio",
        ])
        for suelo in TipoSuelo.objects.all():
            rend_val = float(datos["rendimientos"].get(suelo.id, 0.0))
            RendimientoCultivoSuelo.objects.update_or_create(
                cultivo=cultivo, tipo_suelo=suelo, defaults={"valor": rend_val},
            )
            RendimientoCultivoSueloUsuario.objects.filter(
                usuario=actor, cultivo=cultivo, tipo_suelo=suelo,
            ).update(valor=rend_val)
    return cultivo


def eliminar_cultivo(actor, *, cultivo_id):
    require_editor(actor)
    with transaction.atomic():
        cultivo = (
            Cultivo.objects.select_for_update()
            .filter(pk=cultivo_id, creado_por=actor)
            .first()
        )
        if cultivo is None:
            raise PermissionDenied("Solo podés eliminar los cultivos que agregaste.")
        if (
            HistorialLoteCultivo.objects.filter(cultivo=cultivo).exists()
            or AsignacionLoteSlot.objects.filter(cultivo=cultivo).exists()
            or Costo.objects.filter(cultivo=cultivo, usuario__isnull=False).exclude(usuario=actor).exists()
            or ConfiguracionCultivoUsuario.objects.filter(cultivo=cultivo).exclude(usuario=actor).exists()
            or RendimientoCultivoSueloUsuario.objects.filter(cultivo=cultivo).exclude(usuario=actor).exists()
            or LimiteSuperficieCultivoCampania.objects.filter(cultivo=cultivo, usuario__isnull=False).exclude(usuario=actor).exists()
        ):
            raise ValidationError(
                "No se puede eliminar este cultivo porque figura en el historial "
                "de un lote o en una planificación guardada."
            )
        nombre = cultivo.nombre
        cultivo.delete()
    return nombre
