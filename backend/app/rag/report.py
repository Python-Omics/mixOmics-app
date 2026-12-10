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

"""Reporte PDF de un análisis, con narrativa RAG opcional.

El motor del documento vive en ``app.report`` (S4): ``reportlab`` está en
toda imagen del backend, así que el PDF no depende de las dependencias
opcionales del RAG. Acá solo se carga el resultado del job, se eligen las
figuras y, si el usuario la pidió, la narrativa del LLM.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.paths import resolve_jobs_dir, resolve_reports_dir
from app.report import generar_reporte
from app.report.figuras import figuras_del_job

from .query import answer_question


def _load_result(job_id: str) -> dict:
    result_path = resolve_jobs_dir() / job_id / "result.json"
    if not result_path.is_file():
        raise FileNotFoundError(f"result.json no encontrado para job {job_id}")
    return json.loads(result_path.read_text(encoding="utf-8"))


def _build_narrative(job_id: str, language: str, proveedor=None) -> str:
    # El formato se pide explícito: el modelo escribe markdown por su cuenta
    # (encabezados, negritas) y, si no se le dice qué estructura seguir, la
    # interpretación sale a veces cortada a mitad de un bloque.
    prompt = (
        "Genera una interpretación ejecutiva del análisis en markdown. "
        "Usá encabezados '###' para separar los bloques: varianza explicada, "
        "biomarcadores y loadings principales, correlaciones entre bloques y "
        "limitaciones. Marcá los términos clave con **negrita**. "
        "Decí qué indica la varianza explicada, qué sugieren los "
        "biomarcadores/loadings principales y qué implican las correlaciones "
        "entre bloques, y señalá las limitaciones. "
        "La interpretación va en español y es un borrador para el investigador: "
        "no puede ser una conclusión biológica o clínica definitiva."
        if language.startswith("es")
        else "Write an executive interpretation of the analysis in markdown. "
        "Use '###' headings to separate the blocks: explained variance, key "
        "biomarkers and loadings, cross-block correlations, and limitations. "
        "Mark key terms in **bold**. Explain what the explained variance "
        "indicates, what the main biomarkers/loadings suggest, and what the "
        "cross-block correlations imply, and state the limitations. "
        "Write it in English as a draft for the researcher: it cannot be a "
        "definitive biological or clinical conclusion."
    )
    # La excepción sube: quien llama decide qué hacer. Tragar el error acá
    # convertía un fallo (por ejemplo, un modelo que no existe) en una frase
    # dentro del PDF, sin que nadie supiera la causa.
    out = answer_question(
        prompt, job_id=job_id, language=language, top_k=6, proveedor=proveedor
    )
    return out.get("answer", "")


def _figuras_del_job(job_id: str, resultado: dict) -> dict[str, Path]:
    """Las figuras del job, indexadas por su tipo.

    La indexación vive en ``app.report.figuras``: es la misma regla que
    usa el camino sin RAG, así que los dos caminos eligen las mismas
    figuras (S4).
    """
    directorio = resolve_jobs_dir() / job_id
    return figuras_del_job(resultado.get("figures"), directorio)


def generate_job_report(
    job_id: str,
    *,
    language: str = "es",
    include_llm_narrative: bool = True,
) -> dict:
    """Crea un PDF en `DATA_DIR/reports/` y devuelve metadatos."""
    resultado = _load_result(job_id)
    reports_dir = resolve_reports_dir()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"report_{job_id}_{ts}.pdf"
    destino = reports_dir / filename

    narrativa = _build_narrative(job_id, language) if include_llm_narrative else None
    generar_reporte(
        resultado=resultado,
        destino=destino,
        idioma=language,
        figuras=_figuras_del_job(job_id, resultado),
        narrativa=narrativa,
    )

    return {"job_id": job_id, "filename": filename, "path": str(destino)}
