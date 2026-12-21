from core import unidades as unidades_service


def unidades(request):
    """Expone ``unidad`` con las etiquetas de la unidad de masa del usuario."""
    usuario = getattr(request, "user", None)
    unidad = unidades_service.unidad_usuario(usuario) if usuario and usuario.is_authenticated else unidades_service.TONELADAS
    return {"unidad": unidades_service.etiquetas(unidad)}
