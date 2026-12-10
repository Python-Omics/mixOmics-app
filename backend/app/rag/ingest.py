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

"""Ingesta de documentos para el índice RAG.

Fuentes:
1. Conocimiento curado (markdown/txt/pdf) desde `backend/knowledge/` (repo) y/o
   `DATA_DIR/knowledge/`.
2. (Opcional) Resúmenes de resultados de jobs completados (`result.json`), para
   poder preguntar sobre "los datos entregados por mixOmics" en una corrida.

Importante: nunca indexar matrices crudas completas; solo resúmenes/agregados.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from llama_index.core import Document, SimpleDirectoryReader

from app.paths import resolve_jobs_dir, resolve_knowledge_dir

from .config import resolve_bundled_knowledge_dir


def _safe_read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_knowledge_documents(extra_dirs: Iterable[Path] | None = None) -> list[Document]:
    """Carga documentos de conocimiento (guías de interpretación, etc.)."""
    dirs: list[Path] = []
    bundled = resolve_bundled_knowledge_dir()
    if bundled:
        dirs.append(bundled)
    data_knowledge = resolve_knowledge_dir()
    if data_knowledge not in dirs:
        dirs.append(data_knowledge)
    if extra_dirs:
        for d in extra_dirs:
            if d and Path(d).is_dir() and Path(d) not in dirs:
                dirs.append(Path(d))

    docs: list[Document] = []
    for d in dirs:
        try:
            reader = SimpleDirectoryReader(
                input_dir=str(d),
                recursive=True,
                required_exts=[".md", ".txt", ".pdf"],
                exclude_hidden=True,
            )
            loaded = reader.load_data()
            for doc in loaded:
                doc.metadata = {
                    **(doc.metadata or {}),
                    "source_kind": "knowledge",
                    "source_dir": str(d),
                }
            docs.extend(loaded)
        except Exception:
            # Un directorio vacío o sin archivos soportados no debe tumbar la ingesta.
            continue
    return docs


def _summarize_job_result(job_id: str, result: dict) -> str:
    """Resumen textual compacto de un resultado (sin matrices crudas)."""
    lines: list[str] = [f"Job ID: {job_id}"]
    lines.append(f"Modelo: {result.get('model_type')}")
    lines.append(f"Bloques: {', '.join(result.get('blocks', []))}")
    lines.append(f"Componentes: {result.get('n_components')}")
    evr = result.get("explained_variance_ratio")
    if evr:
        lines.append(f"Varianza explicada (ratio) por componente: {evr}")

    biomarkers = result.get("biomarkers") or []
    if biomarkers:
        lines.append(f"Biomarcadores (top {min(30, len(biomarkers))}):")
        for b in biomarkers[:30]:
            lines.append(
                f"- bloque={b.get('block')} comp={b.get('component')} "
                f"var={b.get('variable_id')} loading={b.get('loading')} "
                f"stability={b.get('stability')}"
            )

    correlations = result.get("correlations") or {}
    if correlations:
        lines.append("Correlaciones entre bloques (resumen de matrices de variates):")
        for pair, mat in list(correlations.items())[:10]:
            # mat es matriz componenteA x componenteB; resumimos valores máximos absolutos
            try:
                flat = [abs(float(v)) for row in mat for v in row]
                peak = max(flat) if flat else 0.0
            except Exception:
                peak = 0.0
            lines.append(f"- {pair}: max|cor|={peak:.4f}")

    prov = result.get("provenance") or {}
    if prov:
        lines.append(
            "Provenance: "
            f"pythomics={prov.get('pythomics_version')} "
            f"R={prov.get('r_version')} mixOmics={prov.get('mixomics_version')} "
            f"seed={prov.get('seed')} created_at={prov.get('created_at')}"
        )
        params = prov.get("params") or {}
        if params:
            lines.append(f"Parámetros efectivos: {json.dumps(params, ensure_ascii=False)}")

    figures = result.get("figures") or []
    if figures:
        lines.append("Figuras: " + ", ".join(f.get("name", f.get("kind", "?")) for f in figures))

    return "\n".join(lines)


def load_job_result_documents(jobs_dir: Path | None = None) -> list[Document]:
    """Convierte resultados de jobs completados en documentos indexables."""
    root = Path(jobs_dir) if jobs_dir is not None else resolve_jobs_dir()
    docs: list[Document] = []
    if not root.is_dir():
        return docs

    for job_dir in root.iterdir():
        if not job_dir.is_dir():
            continue
        result_path = job_dir / "result.json"
        if not result_path.is_file():
            continue
        result = _safe_read_json(result_path)
        if not result:
            continue
        job_id = job_dir.name
        text = _summarize_job_result(job_id, result)
        docs.append(
            Document(
                text=text,
                metadata={
                    "source_kind": "job_result",
                    "job_id": job_id,
                    "model_type": result.get("model_type", ""),
                    "source": f"job:{job_id}",
                },
            )
        )
    return docs


def load_all_documents(include_jobs: bool = True) -> list[Document]:
    """Carga conocimiento + (opcional) resultados de jobs."""
    docs = load_knowledge_documents()
    if include_jobs:
        docs.extend(load_job_result_documents())
    return docs
