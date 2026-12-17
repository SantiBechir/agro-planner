"""Unidad de masa elegida por el productor para ver y cargar datos.

El modelo y la base de datos trabajan siempre en toneladas (rindes en t/ha,
producción en t y precios/costos en USD/t). Estas funciones convierten solo
en la frontera con la interfaz: al mostrar valores y al leer lo que se carga.
"""

TONELADAS = "t"
KILOGRAMOS = "kg"
UNIDADES = (TONELADAS, KILOGRAMOS)
KG_POR_TONELADA = 1000.0

# Tipos de costo expresados por tonelada (USD/t).
COSTOS_POR_MASA = frozenset({"fsp", "cp", "cst", "clt"})


def normalizar(unidad):
    return unidad if unidad in UNIDADES else TONELADAS


def unidad_usuario(usuario):
    return normalizar(getattr(usuario, "unidad_masa", TONELADAS))


def factor(unidad):
    """Cuántas unidades visibles hay en una tonelada."""
    return KG_POR_TONELADA if normalizar(unidad) == KILOGRAMOS else 1.0


def masa_a_vista(valor, unidad):
    """t o t/ha → unidad visible (kg o kg/ha)."""
    return None if valor is None else valor * factor(unidad)


def masa_desde_vista(valor, unidad):
    """Unidad visible (kg o kg/ha) → t o t/ha."""
    return None if valor is None else valor / factor(unidad)


def por_masa_a_vista(valor, unidad):
    """USD/t → USD por unidad visible (USD/kg)."""
    return None if valor is None else valor / factor(unidad)


def por_masa_desde_vista(valor, unidad):
    """USD por unidad visible (USD/kg) → USD/t."""
    return None if valor is None else valor * factor(unidad)


def costo_a_vista(codigo, valor, unidad):
    return por_masa_a_vista(valor, unidad) if codigo in COSTOS_POR_MASA else valor


def costo_desde_vista(codigo, valor, unidad):
    return por_masa_desde_vista(valor, unidad) if codigo in COSTOS_POR_MASA else valor


def etiquetas(unidad):
    unidad = normalizar(unidad)
    kg = unidad == KILOGRAMOS
    return {
        "codigo": unidad,
        "masa": "kg" if kg else "t",
        "rinde": "kg/ha" if kg else "t/ha",
        "precio": "USD/kg" if kg else "USD/t",
        "nombre": "kilogramos" if kg else "toneladas",
        "decimales_masa": 0 if kg else 2,
        "decimales_precio": 4 if kg else 2,
        # Argumentos para |floatformat con separador de miles.
        "formato_masa": "0g" if kg else "2g",
        "formato_precio": "4g" if kg else "2g",
    }
