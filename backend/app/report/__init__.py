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

"""Motor determinista de reportes PDF (S4).

La generación del reporte vive acá y no en ``app/rag``: ``reportlab`` está
presente en toda imagen del backend, así que el PDF no depende de las
dependencias opcionales del RAG (S4). El guard de RAG queda para la
narrativa del LLM, que sí lo necesita.

Uso::

    from app.report import generar_reporte

    generar_reporte(resultado=resultado, destino=destino, idioma="es")
"""

from __future__ import annotations

from pathlib import Path

from .motor import construir_pdf

__all__ = ["generar_reporte"]


def generar_reporte(
    *,
    resultado: dict,
    destino: Path,
    idioma: str = "es",
    figuras: dict[str, Path] | None = None,
    narrativa: str | None = None,
    nombre_dataset: str | None = None,
) -> dict[str, object]:
    """Genera el PDF del reporte y devuelve sus metadatos.

    Parámetros:
        resultado: el resultado del análisis, como se guarda en ``result.json``.
        destino: archivo ``.pdf`` donde se escribe el reporte.
        idioma: ``"es"`` o ``"en"``; elige los rótulos del documento.
        figuras: nombre lógico -> PNG existente. Se incluyen en el orden
            dado; las que no están en disco se devuelven en ``figuras_ausentes``.
        narrativa: texto interpretativo del LLM. Sin él, la sección de
            interpretación es determinista.
        nombre_dataset: nombre real de la receta, si el backend lo resolvió.
            El documento no lo imprime (S2): se acepta por compatibilidad
            con el seam.

    Devuelve:
        ``{"destino": str, "paginas": int, "figuras_incluidas": int,
        "figuras_ausentes": list[str], "figuras_truncadas": list[dict]}``
        — ``figuras_ausentes`` son las claves que el modelo sí produce y no
        estaban en disco; ``figuras_truncadas`` son las que estaban pero no
        entraron por el presupuesto de figuras.
    """
    return construir_pdf(
        resultado=resultado,
        destino=destino,
        idioma=idioma,
        figuras=figuras,
        narrativa=narrativa,
        nombre_dataset=nombre_dataset,
    )
