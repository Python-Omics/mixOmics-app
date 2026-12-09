"""El cliente del proveedor que el usuario configuró.

La configuración (proveedor y modelo) vive en ``DATA_DIR/llm.json`` y la
eligen **por consulta**: el chat y el reporte la leen en el momento de
usarla, así que dos consultas con proveedores distintos no se pisan.

La clave **no está acá**: llega por request (o por el entorno del proceso
hijo) y se usa para esa llamada.
"""

from __future__ import annotations

from typing import Any


def cliente_configurado(api_key: str | None = None) -> Any | None:
    """El cliente del proveedor configurado, o ``None`` para el de por defecto.

    ``None`` significa "usá el cliente global de llama_index": pasa cuando
    esta build no tiene el stack de RAG (que es lo que arrastra el cliente
    de llama_index) o cuando todavía no hay configuración guardada.
    """
    try:
        from app.llm.config import leer_configuracion, resolver_proveedor
        from app.llm.proveedores import construir_llm
        from app.rag.config import get_settings
    except ModuleNotFoundError:
        return None

    configuracion = leer_configuracion()
    proveedor = resolver_proveedor(configuracion, api_key=api_key)
    if proveedor is None:
        return None

    cfg = get_settings()
    return construir_llm(
        proveedor,
        modelo=configuracion.modelo,
        api_key=api_key,
        timeout=cfg.request_timeout,
        max_tokens=cfg.max_tokens,
        temperatura=cfg.temperature,
    )
