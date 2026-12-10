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

"""El estado de la pieza de RAG (P6).

El panel de "Servicios externos" necesita poder decir "aquí falta algo"
sin que la consulta falle: por eso este endpoint **responde siempre**,
también en una build sin el stack de RAG.
"""

from __future__ import annotations

from typing import Any

from app.paths import resolve_rag_index_dir


def test_el_estado_del_rag_responde_siempre(client: Any) -> None:
    respuesta = client.request("GET", "/v1/rag/estado")

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert isinstance(cuerpo["disponible"], bool)
    assert isinstance(cuerpo["indice"], bool)
    assert cuerpo["modelo_embeddings"]


def test_el_estado_refleja_el_indice_en_disco(client: Any) -> None:
    """El índice se refleja por el archivo que lo persiste, no por memoria."""
    respuesta = client.request("GET", "/v1/rag/estado")
    indice = respuesta.json()["indice"]

    esperado = (resolve_rag_index_dir() / "docstore.json").is_file()
    assert indice is esperado


def test_el_endpoint_no_pide_clave(client: Any) -> None:
    """El estado es local: no tiene nada que ver con la clave del proveedor."""
    respuesta = client.request("GET", "/v1/rag/estado")

    assert respuesta.status_code == 200, respuesta.text
