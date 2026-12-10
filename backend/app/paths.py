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

"""Resolución de rutas del backend.

La ruta de datos **no puede depender del entrypoint**. Si se define en
``main.py``, entonces ``uvicorn app.api:app`` — que no pasa por ``main.py`` —
arranca sin ``app.state.DATA_DIR`` y cualquier endpoint que la use revienta con
500. Por eso vive acá, en un módulo de la app, y se resuelve al importar.

Precedencia:

1. ``PYTHOMICS_DATA_DIR`` — la setea el proceso Electron. En producción apunta a
   ``app.getPath('userData')/data``, que siempre es escribible; el directorio
   junto al ejecutable puede no serlo (PyInstaller, ``/Applications``, etc.).
2. Carpeta de datos de un bundle congelado (PyInstaller), como mejor
   esfuerzo.
3. ``backend/data`` — desarrollo.

En todos los casos el directorio se crea si no existe.
"""

import os
import sys
import tempfile
from pathlib import Path

#: Variable de entorno que el proceso Electron setea para apuntar al
#: directorio de datos.
DATA_DIR_ENV = "PYTHOMICS_DATA_DIR"

#: Nombre del subdirectorio de datos dentro del perfil del usuario.
DATA_SUBDIR = "data"

#: Nombre del subdirectorio de recetas dentro del directorio de datos.
DATASETS_SUBDIR = "datasets"

#: Subdirectorios para RAG, conocimiento y reportes (viven en DATA_DIR).
KNOWLEDGE_SUBDIR = "knowledge"
RAG_INDEX_SUBDIR = "rag_index"
REPORTS_SUBDIR = "reports"

#: Subdirectorio donde se cachean los modelos que se bajan (embeddings).
MODELOS_SUBDIR = "modelos"


def _is_frozen() -> bool:
    """True si el proceso corre desde un bundle de PyInstaller."""
    return bool(getattr(sys, "frozen", False))


def resolve_data_dir() -> Path:
    """Devuelve el directorio donde se guardan archivos y resultados.

    El directorio se crea si no existe. Si no se puede crear (permisos), se
    cae a un temporal: la app tiene que poder arrancar aunque el disco esté
    en modo lectura.
    """
    env = os.environ.get(DATA_DIR_ENV)
    if env:
        candidate = Path(env).expanduser()
    elif _is_frozen():
        candidate = Path(sys.executable).resolve().parent / DATA_SUBDIR
    else:
        # backend/app/paths.py -> backend/data
        candidate = Path(__file__).resolve().parent.parent / DATA_SUBDIR

    try:
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    except OSError:
        fallback = Path(tempfile.mkdtemp(prefix="pythomics-data-"))
        return fallback


def resolve_jobs_dir(data_dir: Path | None = None) -> Path:
    """Directorio donde viven los jobs (spec, progreso, resultado, figuras).

    Vive dentro del directorio de datos, así que en producción también está
    en el perfil del usuario. ``data_dir`` permite que las pruebas usen un
    directorio temporal sin cambiar la variable de entorno del proceso.
    """
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    jobs = base / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    return jobs


def resolve_datasets_dir() -> Path:
    """Directorio donde viven las recetas de datos.

    Es hijo del directorio de datos: en producción también queda dentro del
    perfil del usuario, y las recetas nunca se mezclan con los archivos que
    sube el usuario.
    """
    datasets = resolve_data_dir() / DATASETS_SUBDIR
    datasets.mkdir(parents=True, exist_ok=True)
    return datasets


def resolve_knowledge_dir(data_dir: Path | None = None) -> Path:
    """Directorio de documentos de conocimiento para el RAG.

    En desarrollo puede apuntarse a una carpeta versionada copiando/sincronizando
    contenido; por defecto vive dentro del directorio de datos para ser escribible.
    """
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    path = base / KNOWLEDGE_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_rag_index_dir(data_dir: Path | None = None) -> Path:
    """Directorio donde se persiste el índice vectorial del RAG."""
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    path = base / RAG_INDEX_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_reports_dir(data_dir: Path | None = None) -> Path:
    """Directorio donde se guardan los reportes PDF generados."""
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    path = base / REPORTS_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_modelos_dir(data_dir: Path | None = None) -> Path:
    """Directorio donde se cachean los modelos que se bajan (embeddings)."""
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    path = base / MODELOS_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def configurar_cache_de_modelos(data_dir: Path | None = None) -> Path:
    """Apunta el cache de HuggingFace al directorio de datos de la app.

    El modelo de embeddings pesa ~470 MB: en el HOME del contenedor se
    perdería en cada recreación, y habría que bajarlo de nuevo. El volumen
    de datos persiste, y el usuario lo ve y lo puede borrar.

    `huggingface_hub` lee `HF_HOME` al importarse, así que esto tiene que
    correr antes de que se importe RAG: por eso se llama al importar este
    módulo, que RAG importa después.
    """
    destino = resolve_modelos_dir(data_dir)
    os.environ["HF_HOME"] = str(destino)
    # El cache de llama_index es el que de verdad se usa: `HuggingFaceEmbedding`
    # descarga por el mecanismo de llama_index, no por el de huggingface_hub.
    # Sin esto, los ~470 MB del modelo de embeddings caen en el HOME del
    # contenedor y se pierden en cada recreacion.
    os.environ["LLAMA_INDEX_CACHE_DIR"] = str(destino)
    # La app no reporta uso a un tercero (RNF-S-3).
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    return destino


# Al importar, solo si el usuario no fijó uno: el `HF_HOME` del entorno manda.
if "HF_HOME" not in os.environ:
    configurar_cache_de_modelos()
