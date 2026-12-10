# Py-Omics Studio — port a Python de la librería mixOmics (R/Bioconductor).
#
# Copyright (C) 2026 Javier Campos
#
# SPDX-License-Identifier: AGPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""El cliente del proveedor que el usuario configuró.

La configuración (proveedor y modelo) vive en ``DATA_DIR/llm.json`` y la
eligen **por consulta**: el chat y el reporte la leen en el momento de
usarla, así que dos consultas con proveedores distintos no se pisan.

La clave **no está acá**: llega por request (o por el entorno del proceso
hijo) y se usa para esa llamada.
"""

from __future__ import annotations

from typing import Any


def cliente_configurado(
    api_key: str | None = None, data_dir: Any | None = None
) -> Any | None:
    """El cliente del proveedor configurado, o ``None`` para el de por defecto.

    ``None`` significa "usá el cliente global de llama_index": pasa cuando
    esta build no tiene el stack de RAG (que es lo que arrastra el cliente
    de llama_index) o cuando todavía no hay configuración guardada.

    ``data_dir`` es el directorio de datos de la app: la configuración se lee
    de ahí, como el resto de los datos, y no del entorno (que es otra cosa:
    el del proceso hijo del reporte).
    """
    try:
        from app.llm.config import leer_configuracion, resolver_proveedor
        from app.llm.proveedores import construir_llm
        from app.rag.config import get_settings
    except ModuleNotFoundError:
        return None

    configuracion = leer_configuracion(data_dir)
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
