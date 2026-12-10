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

"""El cache de modelos de HuggingFace vive en el directorio de datos (L11).

El modelo de embeddings del RAG pesa ~470 MB. Si se cacheara en el HOME del
contenedor, se perdería en cada `docker compose up` y habría que bajarlo de
nuevo: el cache tiene que vivir en el volumen de datos, que persiste.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest

from app import paths


def test_el_cache_de_modelos_vive_dentro_del_directorio_de_datos(
    data_dir: Path,
) -> None:
    """`HF_HOME` apunta a un subdirectorio del directorio de datos."""
    destino = paths.configurar_cache_de_modelos(data_dir=data_dir)

    assert destino == data_dir / paths.MODELOS_SUBDIR
    assert destino.is_dir()
    assert os.environ["HF_HOME"] == str(destino)
    # El cache de llama_index es el que usa el embedding: sin esto, los 470 MB
    # caen en el HOME del contenedor.
    assert os.environ["LLAMA_INDEX_CACHE_DIR"] == str(destino)


def test_el_cache_de_modelos_no_se_pisa_si_ya_esta_configurado(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un `HF_HOME` explícito del usuario gana: no se lo pisa."""
    monkeypatch.setenv("HF_HOME", "/tmp/cache-del-usuario")

    importlib.reload(paths)

    assert os.environ["HF_HOME"] == "/tmp/cache-del-usuario"


def test_la_telemetria_de_huggingface_queda_apagada(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La app no reporta uso a un tercero (RNF-S-3)."""
    monkeypatch.delenv("HF_HUB_DISABLE_TELEMETRY", raising=False)

    paths.configurar_cache_de_modelos(data_dir=data_dir)

    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"


def test_el_cache_se_configura_al_importar_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Se configura al importar el módulo: `huggingface_hub` lee la variable
    al importarse, y el import de RAG ocurre después."""
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.setenv(paths.DATA_DIR_ENV, "/tmp/pythomics-test-cache")

    importlib.reload(paths)

    assert os.environ["HF_HOME"].startswith("/tmp/pythomics-test-cache")
    assert paths.MODELOS_SUBDIR in os.environ["HF_HOME"]
