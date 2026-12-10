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

"""Motor de consulta RAG: responde preguntas sobre interpretación/resultados."""

from __future__ import annotations

import json

from app.paths import resolve_jobs_dir

from .config import get_settings
from .index_store import ensure_index
from .prompts import QA_SYSTEM_PROMPT_EN, QA_SYSTEM_PROMPT_ES


def _load_job_context(job_id: str) -> str | None:
    """Carga un resumen seguro del resultado del job (sin matrices crudas grandes)."""
    job_dir = resolve_jobs_dir() / job_id
    result_path = job_dir / "result.json"
    if not result_path.is_file():
        return None
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    # Reutiliza el mismo resumen compacto que el ingestor
    from .ingest import _summarize_job_result

    return _summarize_job_result(job_id, result)


def _filtros_de_recuperacion(job_id: str | None) -> Any:
    """Qué documentos puede recuperar la pregunta.

    El índice tiene dos cosas: el **conocimiento curado** de mixOmics y los
    resultados de **todos** los jobs. Sin filtro, una pregunta sobre un
    análisis recupera resultados de **otros** análisis (son parecidos) y el
    modelo los mezcla con el contexto del job: la respuesta termina
    hablando de otro modelo.

    Con el filtro, la recuperación se acota al conocimiento curado y, si la
    pregunta viene con un job, a ese job. Los metadatos ya están:
    ``source_kind`` vale ``"knowledge"`` o ``"job_result"``, y los documentos
    de un job traen su ``job_id``.
    """
    from llama_index.core.vector_stores import (
        FilterOperator,
        MetadataFilter,
        MetadataFilters,
    )

    if job_id:
        # OR: el conocimiento curado **o** el job en curso.
        return MetadataFilters(
            filters=[
                MetadataFilter(
                    key="source_kind",
                    value="knowledge",
                    operator=FilterOperator.EQ,
                ),
                MetadataFilter(
                    key="job_id",
                    value=job_id,
                    operator=FilterOperator.EQ,
                ),
            ],
            condition="or",
        )

    return MetadataFilters(
        filters=[
            MetadataFilter(
                key="source_kind",
                value="knowledge",
                operator=FilterOperator.EQ,
            )
        ]
    )


def answer_question(
    question: str,
    *,
    job_id: str | None = None,
    language: str = "es",
    top_k: int | None = None,
    proveedor=None,
    api_key: str | None = None,
) -> dict:
    """Ejecuta una consulta RAG y devuelve respuesta + fuentes.

    `proveedor` es el cliente de LLM a usar para ESTA consulta. Si no se pasa,
    se usa el global de llama_index (el de Ollama local por defecto). Pasarlo
    por request evita que dos consultas con proveedores distintos se pisen.
    """
    cfg = get_settings()
    index = ensure_index()
    k = top_k or cfg.similarity_top_k

    system = QA_SYSTEM_PROMPT_ES if language.startswith("es") else QA_SYSTEM_PROMPT_EN

    job_context = _load_job_context(job_id) if job_id else None
    prefix = ""
    if job_context:
        prefix = (
            "Contexto del análisis (resultado del job, agregado; sin matrices crudas):\n"
            f"{job_context}\n\n"
        )

    argumentos = {
        "similarity_top_k": k,
        "system_prompt": system,
        "filters": _filtros_de_recuperacion(job_id),
    }
    if proveedor is not None:
        argumentos["llm"] = proveedor
    query_engine = index.as_query_engine(**argumentos)
    response = query_engine.query(prefix + "Pregunta del usuario: " + question)

    sources = []
    for sn in getattr(response, "source_nodes", []) or []:
        node = sn.node
        text = node.get_content() if hasattr(node, "get_content") else str(getattr(node, "text", ""))
        excerpt = (text[:280] + "…") if len(text) > 280 else text
        sources.append(
            {
                "source": (node.metadata or {}).get("source")
                or (node.metadata or {}).get("file_name")
                or (node.metadata or {}).get("source_kind", "unknown"),
                "score": float(sn.score) if getattr(sn, "score", None) is not None else None,
                "excerpt": excerpt,
            }
        )

    return {"answer": str(response), "sources": sources}
