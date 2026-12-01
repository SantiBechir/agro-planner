"""Rendimientos base del modelo y valores personalizados."""

from core.models import RendimientoCultivoSuelo, RendimientoCultivoSueloUsuario


def rendimientos_para_usuario(usuario, cultivos, *, campos=("cultivo_id", "tipo_suelo_id")):
    base = RendimientoCultivoSuelo.objects.filter(cultivo__in=cultivos)
    propios = RendimientoCultivoSueloUsuario.objects.filter(usuario=usuario, cultivo__in=cultivos)
    return {
        (cultivo, suelo): valor
        for consulta in (base, propios)
        for cultivo, suelo, valor in consulta.values_list(*campos, "valor")
    }
