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

"""Configuración del proveedor de LLM elegido por el usuario.

Vive en un archivo JSON dentro del directorio de datos de la app, para que el
**subproceso** del job de reporte (que no ve ni el `localStorage` del renderer
ni el estado del proceso API) pueda leer la misma elección.

Lo que se guarda acá es **la referencia**: qué proveedor y qué modelo. **La API
key nunca**: esa viaja por request desde Electron y vive solo en memoria.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.paths import resolve_data_dir

#: Nombre del archivo de configuración, dentro del directorio de datos.
ARCHIVO_CONFIG = "llm.json"

#: Proveedor por defecto cuando el usuario no eligió ninguno.
PROVEEDOR_POR_DEFECTO = "ollama"


@dataclass(frozen=True)
class ConfiguracionLLM:
    """La elección del usuario: qué proveedor y qué modelo."""

    proveedor: str = PROVEEDOR_POR_DEFECTO
    modelo: str | None = None
    #: Si se define, pisa el `base_url` del proveedor (para gateways propios).
    base_url: str | None = None

    def como_diccionario(self) -> dict[str, Any]:
        return {
            "proveedor": self.proveedor,
            "modelo": self.modelo,
            "base_url": self.base_url,
        }


def ruta_de_configuracion(data_dir: Path | None = None) -> Path:
    """Dónde vive el archivo de configuración."""
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    return base / ARCHIVO_CONFIG


def leer_configuracion(data_dir: Path | None = None) -> ConfiguracionLLM:
    """La configuración guardada, o la de por defecto si no hay archivo.

    Un archivo corrupto no debe voltear la app: se ignora y se usa el default.
    """
    ruta = ruta_de_configuracion(data_dir)
    if not ruta.is_file():
        return ConfiguracionLLM()
    try:
        carga = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ConfiguracionLLM()
    if not isinstance(carga, dict):
        return ConfiguracionLLM()
    return ConfiguracionLLM(
        proveedor=str(carga.get("proveedor") or PROVEEDOR_POR_DEFECTO),
        modelo=carga.get("modelo") if isinstance(carga.get("modelo"), str) else None,
        base_url=(
            carga.get("base_url") if isinstance(carga.get("base_url"), str) else None
        ),
    )


def guardar_configuracion(
    configuracion: ConfiguracionLLM,
    data_dir: Path | None = None,
) -> Path:
    """Guarda la elección. Devuelve la ruta del archivo."""
    ruta = ruta_de_configuracion(data_dir)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(configuracion.como_diccionario(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return ruta


def resolver_proveedor(
    configuracion: ConfiguracionLLM,
    *,
    api_key: str | None = None,
):
    """El proveedor de la configuración, con su `base_url` final.

    Devuelve `None` si el proveedor no existe: la UI tiene que poder mostrar
    "esa configuración ya no corresponde a ningún proveedor conocido".
    """
    from .proveedores import obtener_proveedor

    proveedor = obtener_proveedor(configuracion.proveedor)
    if proveedor is None:
        return None
    if configuracion.base_url:
        from dataclasses import replace

        proveedor = replace(proveedor, base_url=configuracion.base_url.rstrip("/"))
    return proveedor
