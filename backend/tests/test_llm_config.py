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

"""La configuración del proveedor y el cableado por request (P1).

Lo que se fija acá:

- La elección del usuario (proveedor + modelo) se guarda en el directorio de
  datos, **sin la API key**: la clave nunca se escribe en un archivo.
- El subproceso del job de reporte lee esa misma elección.
- El proveedor se pasa **por consulta**, no por el `Settings.llm` global: con
  el global, dos consultas con proveedores distintos se pisarían.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.llm import config as cfg_mod
from app.llm.config import (
    ConfiguracionLLM,
    guardar_configuracion,
    leer_configuracion,
    resolver_proveedor,
    ruta_de_configuracion,
)


def test_sin_archivo_se_usa_la_configuracion_por_defecto(
    data_dir: Path,
) -> None:
    configuracion = leer_configuracion(data_dir=data_dir)

    assert configuracion.proveedor == "ollama"
    assert configuracion.modelo is None


def test_la_configuracion_guardada_se_relee(data_dir: Path) -> None:
    guardar_configuracion(
        ConfiguracionLLM(proveedor="openrouter", modelo="meta-llama/llama-3.1-8b-instruct:free"),
        data_dir=data_dir,
    )

    configuracion = leer_configuracion(data_dir=data_dir)

    assert configuracion.proveedor == "openrouter"
    assert configuracion.modelo == "meta-llama/llama-3.1-8b-instruct:free"


def test_la_clave_nunca_se_guarda(data_dir: Path) -> None:
    """La config guarda la referencia; la clave viaja por request."""
    guardar_configuracion(
        ConfiguracionLLM(proveedor="openrouter", modelo="m"),
        data_dir=data_dir,
    )

    contenido = ruta_de_configuracion(data_dir).read_text(encoding="utf-8")

    assert "api_key" not in contenido
    assert "clave" not in contenido
    carga = json.loads(contenido)
    assert set(carga) == {"proveedor", "modelo", "base_url"}


def test_un_archivo_corrupto_no_volta_la_app(data_dir: Path) -> None:
    ruta = ruta_de_configuracion(data_dir)
    ruta.write_text("{esto no es json", encoding="utf-8")

    configuracion = leer_configuracion(data_dir=data_dir)

    assert configuracion.proveedor == "ollama"


def test_un_archivo_con_otra_forma_no_volta_la_app(data_dir: Path) -> None:
    ruta = ruta_de_configuracion(data_dir)
    ruta.write_text("[1, 2, 3]", encoding="utf-8")

    assert leer_configuracion(data_dir=data_dir).proveedor == "ollama"


def test_resolver_proveedor_conocido(data_dir: Path) -> None:
    proveedor = resolver_proveedor(ConfiguracionLLM(proveedor="ollama"))

    assert proveedor is not None
    assert proveedor.id == "ollama"


def test_resolver_proveedor_desconocido_devuelve_none(data_dir: Path) -> None:
    assert resolver_proveedor(ConfiguracionLLM(proveedor="no-existe")) is None


def test_el_base_url_de_la_configuracion_pisa_el_del_registro(
    data_dir: Path,
) -> None:
    proveedor = resolver_proveedor(
        ConfiguracionLLM(proveedor="ollama", base_url="http://otro:9999/v1")
    )

    assert proveedor is not None
    assert proveedor.base_url == "http://otro:9999/v1"


def test_la_configuracion_vive_en_el_directorio_de_datos(data_dir: Path) -> None:
    """El subproceso del job lee el mismo volumen: tiene que estar ahí."""
    ruta = guardar_configuracion(ConfiguracionLLM(proveedor="ollama"), data_dir=data_dir)

    assert ruta.parent == data_dir
    assert ruta.is_file()


def test_el_cliente_se_construye_con_el_proveedor_configurado(
    data_dir: Path,
) -> None:
    """El camino que usa el worker: config -> proveedor -> cliente."""
    from app.worker import _cliente_del_llm_configurado

    guardar_configuracion(
        ConfiguracionLLM(proveedor="ollama", modelo="qwen2.5:1.5b"),
        data_dir=data_dir,
    )
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(cfg_mod, "resolve_data_dir", lambda: data_dir)
    monkeypatch.setenv("PYTHOMICS_LLM_KEY", "")

    try:
        cliente = _cliente_del_llm_configurado()
    finally:
        monkeypatch.undo()

    assert cliente is not None
    assert cliente.model == "qwen2.5:1.5b"
    assert cliente.api_base.endswith("/v1")


def test_la_consulta_acepta_un_proveedor_por_request() -> None:
    """`as_query_engine(llm=...)` es lo que evita el `Settings.llm` global."""
    import inspect

    from llama_index.core.indices.vector_store.base import VectorStoreIndex

    assert "llm" in inspect.signature(VectorStoreIndex.as_query_engine).parameters

    from app.rag.query import answer_question

    parametros = inspect.signature(answer_question).parameters
    assert "proveedor" in parametros
    assert "api_key" in parametros
