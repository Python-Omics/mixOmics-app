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

"""Listado de modelos que ofrece un proveedor.

Ollama y los proveedores remotos exponen el mismo endpoint en dialecto
OpenAI: `GET {base_url}/models`. La diferencia es que el remoto exige la clave
y devuelve cientos de modelos; el local no la pide y devuelve los que el
usuario tiene descargados.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .proveedores import Proveedor


class ErrorDeProveedor(RuntimeError):
    """El proveedor no respondió, o respondió algo que no se puede usar."""


def _pedir_json(url: str, api_key: str | None, timeout: float) -> Any:
    cabeceras: dict[str, str] = {"accept": "application/json"}
    if api_key:
        cabeceras["authorization"] = f"Bearer {api_key}"

    peticion = urllib.request.Request(url, headers=cabeceras)
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
            return json.loads(respuesta.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detalle = exc.read().decode("utf-8", "replace")[:200]
        raise ErrorDeProveedor(
            f"{url} respondió {exc.code}: {detalle}"
        ) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ErrorDeProveedor(f"no se pudo alcanzar {url}: {exc}") from exc


def listar_modelos(
    proveedor: Proveedor,
    *,
    api_key: str | None = None,
    timeout: float = 20.0,
) -> list[str]:
    """Los modelos que el proveedor ofrece, ordenados.

    Lanza `ErrorDeProveedor` si el proveedor no está al alcance o la clave es
    incorrecta: la UI tiene que poder distinguir "no hay modelos" de "no
    pude preguntar".
    """
    url = f"{proveedor.base_url.rstrip('/')}/models"
    carga = _pedir_json(url, api_key, timeout)

    datos = carga.get("data") if isinstance(carga, dict) else None
    if datos is None:
        # Ollama sin modelos responde `{"object":"list","data":null}`.
        return []

    nombres: list[str] = []
    for entrada in datos:
        if isinstance(entrada, dict):
            nombre = entrada.get("id") or entrada.get("name")
            if isinstance(nombre, str) and nombre:
                nombres.append(nombre)
    return sorted(set(nombres))


def estado_del_proveedor(
    proveedor: Proveedor,
    *,
    api_key: str | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Si el proveedor está al alcance, y qué modelos ofrece.

    Es la base del "estado por pieza" de la configuración: por cada pieza se
    puede decir "anda y ofrece estos modelos" o "no la pude alcanzar".
    """
    try:
        modelos = listar_modelos(proveedor, api_key=api_key, timeout=timeout)
    except ErrorDeProveedor as exc:
        return {
            "alcanzable": False,
            "modelos": [],
            "detalle": str(exc),
        }
    return {
        "alcanzable": True,
        "modelos": modelos,
        "detalle": None,
    }
