"""Generación de reporte PDF de un análisis (con narrativa RAG opcional)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from app.paths import resolve_jobs_dir, resolve_reports_dir

from .query import answer_question


def _load_result(job_id: str) -> dict:
    result_path = resolve_jobs_dir() / job_id / "result.json"
    if not result_path.is_file():
        raise FileNotFoundError(f"result.json no encontrado para job {job_id}")
    return json.loads(result_path.read_text(encoding="utf-8"))


def _build_narrative(job_id: str, language: str) -> str:
    prompt = (
        "Genera una interpretación ejecutiva del análisis: qué indica la varianza "
        "explicada, qué sugieren los biomarcadores/loadings principales y qué "
        "implican las correlaciones entre bloques. Señala limitaciones."
        if language.startswith("es")
        else "Write an executive interpretation: explained variance, key biomarkers/"
        "loadings, cross-block correlations, and limitations."
    )
    try:
        out = answer_question(prompt, job_id=job_id, language=language, top_k=6)
        return out.get("answer", "")
    except Exception:
        # Si el LLM no está disponible, el reporte se genera igualmente (sin narrativa).
        return (
            "(Narrativa LLM no disponible. Verifica que Ollama esté activo y que el "
            "índice RAG esté construido.)"
            if language.startswith("es")
            else "(LLM narrative unavailable. Ensure Ollama is running and the RAG index is built.)"
        )


def generate_job_report(
    job_id: str,
    *,
    language: str = "es",
    include_llm_narrative: bool = True,
) -> dict:
    """Crea un PDF en `DATA_DIR/reports/` y devuelve metadatos."""
    result = _load_result(job_id)
    reports_dir = resolve_reports_dir()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"report_{job_id}_{ts}.pdf"
    out_path = reports_dir / filename

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
    )
    styles = getSampleStyleSheet()
    story = []

    title = "Reporte de análisis mixOmics" if language.startswith("es") else "mixOmics analysis report"
    story.append(Paragraph(title, styles["Title"]))
    story.append(Spacer(1, 0.4 * cm))

    # Resumen de configuración/resultados (determinista, sin LLM)
    prov = result.get("provenance") or {}
    summary_lines = [
        f"<b>Job:</b> {job_id}",
        f"<b>Modelo:</b> {result.get('model_type')}",
        f"<b>Componentes:</b> {result.get('n_components')}",
        f"<b>Bloques:</b> {', '.join(result.get('blocks', []))}",
        f"<b>Varianza explicada:</b> {result.get('explained_variance_ratio')}",
        f"<b>Semilla:</b> {prov.get('seed')}",
        f"<b>pythomics:</b> {prov.get('pythomics_version')} | "
        f"<b>R:</b> {prov.get('r_version')} | <b>mixOmics:</b> {prov.get('mixomics_version')}",
        f"<b>Fecha (provenance):</b> {prov.get('created_at')}",
    ]
    for line in summary_lines:
        story.append(Paragraph(line, styles["Normal"]))
        story.append(Spacer(1, 0.15 * cm))

    # Biomarcadores (top)
    biomarkers = result.get("biomarkers") or []
    if biomarkers:
        story.append(Spacer(1, 0.3 * cm))
        story.append(Paragraph("<b>Biomarcadores destacados</b>", styles["Heading2"]))
        for b in biomarkers[:20]:
            txt = (
                f"Bloque {b.get('block')} · Comp {b.get('component')} · "
                f"{b.get('variable_id')} · loading={b.get('loading')}"
            )
            story.append(Paragraph(txt, styles["Normal"]))

    # Narrativa interpretativa (RAG+LLM)
    story.append(Spacer(1, 0.4 * cm))
    story.append(Paragraph("<b>Interpretación</b>", styles["Heading2"]))
    if include_llm_narrative:
        narrative = _build_narrative(job_id, language)
    else:
        narrative = (
            "Narrativa automática desactivada."
            if language.startswith("es")
            else "Automatic narrative disabled."
        )
    # Paragraph no maneja saltos de línea como <br/> implícitos en texto plano largo
    for para in narrative.split("\n"):
        para = para.strip()
        if para:
            safe = para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            story.append(Paragraph(safe, styles["Normal"]))
            story.append(Spacer(1, 0.12 * cm))

    story.append(Spacer(1, 0.5 * cm))
    story.append(
        Paragraph(
            "<i>Nota: reporte generado localmente. La interpretación es orientativa y no "
            "constituye diagnóstico clínico.</i>",
            styles["Italic"],
        )
    )

    doc.build(story)
    return {"job_id": job_id, "filename": filename, "path": str(out_path)}
