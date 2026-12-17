from django import template

from core import unidades

register = template.Library()


@register.filter
def masa(valor, unidad):
    """Convierte t o t/ha a la unidad elegida: ``{{ rinde|masa:unidad.codigo }}``."""
    try:
        return unidades.masa_a_vista(float(valor), unidad)
    except (TypeError, ValueError):
        return valor


@register.filter
def por_masa(valor, unidad):
    """Convierte USD/t a USD por la unidad elegida: ``{{ precio|por_masa:unidad.codigo }}``."""
    try:
        return unidades.por_masa_a_vista(float(valor), unidad)
    except (TypeError, ValueError):
        return valor


@register.filter
def porcentaje(valor):
    """Proporción (0,25) → porcentaje (25)."""
    try:
        return float(valor) * 100
    except (TypeError, ValueError):
        return valor
