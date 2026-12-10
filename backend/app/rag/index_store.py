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

"""Construcción, persistencia y carga del índice vectorial (LlamaIndex)."""

from __future__ import annotations

import threading
from pathlib import Path

from llama_index.core import Settings, StorageContext, VectorStoreIndex, load_index_from_storage
from llama_index.core.node_parser import SentenceSplitter
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.llms.ollama import Ollama

from app.paths import resolve_rag_index_dir

from .config import get_settings
from .ingest import load_all_documents

_lock = threading.Lock()
_index_cache: VectorStoreIndex | None = None


def configure_llama_index() -> None:
    """Configura LLM y embeddings globales de LlamaIndex (local)."""
    cfg = get_settings()
    Settings.llm = Ollama(
        model=cfg.ollama_model,
        base_url=cfg.ollama_base_url,
        request_timeout=cfg.request_timeout,
        temperature=cfg.temperature,
        # Sin tope de salida, un modelo en CPU se pasa del timeout y el
        # reporte queda sin narrativa (medido: ~10 tok/s).
        additional_kwargs={"num_predict": cfg.max_tokens},
    )
    Settings.embed_model = HuggingFaceEmbedding(model_name=cfg.embed_model_name)
    Settings.node_parser = SentenceSplitter(
        chunk_size=cfg.chunk_size, chunk_overlap=cfg.chunk_overlap
    )


def _persist_dir(data_dir: Path | None = None) -> Path:
    return resolve_rag_index_dir(data_dir)


def index_exists(data_dir: Path | None = None) -> bool:
    p = _persist_dir(data_dir)
    return (p / "docstore.json").exists()


def build_or_load_index(
    data_dir: Path | None = None,
    *,
    rebuild: bool = False,
    include_jobs: bool = True,
) -> tuple[VectorStoreIndex, dict]:
    """Construye o carga el índice. Devuelve (índice, stats)."""
    global _index_cache
    configure_llama_index()
    persist_dir = _persist_dir(data_dir)

    with _lock:
        if not rebuild and index_exists(data_dir):
            storage = StorageContext.from_defaults(persist_dir=str(persist_dir))
            index = load_index_from_storage(storage)
            _index_cache = index
            return index, {
                "documents": -1,
                "chunks": -1,
                "index_dir": str(persist_dir),
                "reused": True,
            }

        docs = load_all_documents(include_jobs=include_jobs)
        if not docs:
            # Índice vacío pero válido: permite responder "no hay contexto".
            index = VectorStoreIndex.from_documents([])
        else:
            index = VectorStoreIndex.from_documents(docs, show_progress=False)
        index.storage_context.persist(persist_dir=str(persist_dir))
        _index_cache = index
        # chunks aproximados: número de nodos en docstore si disponible
        try:
            chunks = len(index.storage_context.docstore.docs)
        except Exception:
            chunks = len(docs)
        return index, {
            "documents": len(docs),
            "chunks": chunks,
            "index_dir": str(persist_dir),
            "reused": False,
        }


def ensure_index(data_dir: Path | None = None) -> VectorStoreIndex:
    """Obtiene un índice listo (carga o construye si no existe)."""
    global _index_cache
    with _lock:
        if _index_cache is not None:
            return _index_cache
    index, _ = build_or_load_index(data_dir=data_dir, rebuild=False, include_jobs=True)
    return index


def reset_cache() -> None:
    global _index_cache
    with _lock:
        _index_cache = None
