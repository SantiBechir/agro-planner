"""Entradas públicas compatibles de las vistas de core."""

from accounts.views import login_view, logout_view
from .dashboard import home
from .lotes import lote_list, lote_create, lote_update, lote_toggle, lote_delete, lote_historial_add, lote_historial_delete
from .cultivos import cultivo_list, cultivo_create, cultivo_update, cultivo_delete, cultivo_desactivar
from .costos import costo_list
from .planificaciones import planificacion_list, ejecutar_optimizacion, planificacion_status, planificacion_status_partial, planificacion_limites_update, planificacion_configuracion, planificacion_datos, planificacion_delete
from .planificaciones import planificacion_parametros, planificacion_reporte
from .preferencias import preferencia_unidad

__all__ = [
    "login_view",
    "logout_view",
    "home",
    "lote_list",
    "lote_create",
    "lote_update",
    "lote_toggle",
    "lote_delete",
    "lote_historial_add",
    "lote_historial_delete",
    "cultivo_list",
    "cultivo_create",
    "cultivo_update",
    "cultivo_delete",
    "planificacion_limites_update",
    "cultivo_desactivar",
    "costo_list",
    "planificacion_list",
    "planificacion_configuracion",
    "planificacion_datos",
    "planificacion_parametros",
    "planificacion_delete",
    "ejecutar_optimizacion",
    "planificacion_status",
    "planificacion_status_partial",
    "planificacion_reporte",
    "preferencia_unidad",
]
