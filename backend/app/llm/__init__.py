"""Proveedores de LLM de la app: registro, cliente y listado de modelos."""

from __future__ import annotations

from .modelos import ErrorDeProveedor, estado_del_proveedor, listar_modelos
from .proveedores import (
    LLMCompatible,
    Proveedor,
    construir_llm,
    obtener_proveedor,
    preguntar,
    registro_de_proveedores,
    resumen_de_proveedores,
)

__all__ = [
    "ErrorDeProveedor",
    "LLMCompatible",
    "Proveedor",
    "construir_llm",
    "estado_del_proveedor",
    "listar_modelos",
    "obtener_proveedor",
    "preguntar",
    "registro_de_proveedores",
    "resumen_de_proveedores",
]
