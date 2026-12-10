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
