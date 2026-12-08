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
    prompt = (
        "Genera una interpretación ejecutiva del análisis: qué indica la varianza "
        "explicada, qué sugieren los biomarcadores/loadings principales y qué "
        "implican las correlaciones entre bloques. Señala limitaciones."
        if language.startswith("es")
        else "Write an executive interpretation: explained variance, key biomarkers/"
        "loadings, cross-block correlations, and limitations."
    )
    try:
        out = answer_question(
            prompt, job_id=job_id, language=language, top_k=6, proveedor=proveedor
        )
        return out.get("answer", "")
    except Exception:
        # Si el LLM no está disponible, el reporte se genera igualmente (sin narrativa).
        return (
            "(Narrativa LLM no disponible. Verifica que Ollama esté activo y que el "
            "índice RAG esté construido.)"
            if language.startswith("es")
            else "(LLM narrative unavailable. Ensure Ollama is running and the RAG index is built.)"
        )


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
