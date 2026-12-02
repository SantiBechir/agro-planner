"""Completa las combinaciones de arrendamiento al cargar lotes o el catálogo."""

from django.apps import apps


def completar_arrendamientos(lotes, *, modelos=apps):
    # La migración de datos usa el mismo cálculo con sus modelos históricos.
    db = lotes.db
    Costo = modelos.get_model("core", "Costo")
    costos = Costo.objects.using(db)
    tipos = list(modelos.get_model("core", "TipoCosto").objects.using(db).filter(
        codigo__in=("frc", "vr"),
    ).values_list("pk", flat=True))
    campanias = list(modelos.get_model("core", "Campania").objects.using(db).values_list("pk", flat=True))
    referencias = set(costos.filter(es_referencia=True).exclude(
        cultivo__codigo__icontains="BARBECHO",
    ).values_list("cultivo_id", flat=True).distinct())
    valores_ref = {
        (cultivo_id, campania_id, tipo_id): valor
        for cultivo_id, campania_id, tipo_id, valor in costos.filter(
            es_referencia=True, tipo_costo_id__in=tipos,
        ).values_list("cultivo_id", "campania_id", "tipo_costo_id", "valor")
    }
    configuraciones = modelos.get_model("core", "ConfiguracionCultivoUsuario").objects.using(db)
    for usuario_id in lotes.exclude(usuario_id=None).order_by().values_list("usuario_id", flat=True).distinct():
        cultivos = referencias.union(
            configuraciones.filter(usuario_id=usuario_id).values_list("cultivo_id", flat=True),
            costos.filter(usuario_id=usuario_id, lote_id=None).values_list("cultivo_id", flat=True).distinct(),
        )
        for lote_id in lotes.filter(usuario_id=usuario_id).values_list("pk", flat=True).iterator():
            existentes = {
                (obj.cultivo_id, obj.campania_id, obj.tipo_costo_id): obj
                for obj in costos.filter(usuario_id=usuario_id, lote_id=lote_id, tipo_costo_id__in=tipos)
            }
            nuevos = []
            actualizar = []
            for cultivo in cultivos:
                for campania in campanias:
                    for tipo in tipos:
                        clave = (cultivo, campania, tipo)
                        en_ref = clave in valores_ref
                        existente = existentes.get(clave)
                        if existente is None:
                            nuevos.append(Costo(
                                usuario_id=usuario_id, lote_id=lote_id, cultivo_id=cultivo,
                                campania_id=campania, tipo_costo_id=tipo,
                                valor=valores_ref[clave] if en_ref else 0,
                                configurado=en_ref,
                            ))
                        elif not existente.configurado and en_ref:
                            existente.valor = valores_ref[clave]
                            existente.configurado = True
                            actualizar.append(existente)
            if nuevos:
                costos.bulk_create(nuevos, batch_size=500, ignore_conflicts=True)
            if actualizar:
                costos.bulk_update(actualizar, ["valor", "configurado"], batch_size=500)
