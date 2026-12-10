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

"""Catálogo de rótulos del reporte PDF (S5).

Un solo lugar con los textos del documento, en las dos variantes del
idioma. La nomenclatura publicada (PCA, DIABLO, keepX, BER, EVR) NO se
traduce (RNF-U-3): son valores que vienen del análisis, no rótulos.
"""

from __future__ import annotations

#: Idiomas con rótulos.
IDIOMAS = ("es", "en")

#: Rótulos del documento: clave -> {idioma: texto}.
ETIQUETAS: dict[str, dict[str, str]] = {
    # --- Encabezado de la primera hoja (S2: no hay portada) ---
    "titulo": {
        "es": "Reporte de análisis multi-ómico",
        "en": "Multi-omics analysis report",
    },
    "subtitulo": {
        "es": "Análisis local: los datos no salen de este equipo",
        "en": "Local analysis: no data leaves this machine",
    },
    "encabezado_modelo": {"es": "Tipo de análisis", "en": "Analysis type"},
    "encabezado_fecha": {"es": "Fecha del análisis", "en": "Analysis date"},
    "encabezado_version": {"es": "Versión de Pythomics", "en": "Pythomics version"},
    # --- Secciones ---
    "seccion_resumen": {"es": "Resumen del pipeline", "en": "Pipeline summary"},
    "seccion_biomarcadores": {"es": "Biomarcadores", "en": "Biomarkers"},
    "seccion_interpretacion": {"es": "Interpretación", "en": "Interpretation"},
    # El descargo del LLM (RB-12): el análisis con IA no es un resultado
    # biológico ni clínico. Sale de la app, no del modelo: no depende de que
    # el LLM lo cumpla.
    "descargo_llm": {
        "es": (
            "La totalidad del análisis presentado a continuación es generado "
            "automáticamente mediante Inteligencia Artificial (LLM). Su propósito "
            "es ofrecer un análisis estrictamente exploratorio y orientativo "
            "preliminar. Por lo tanto, no debe, bajo ninguna circunstancia, "
            "considerarse como una conclusión biológica o clínica definitiva."
        ),
        "en": (
            "The entirety of the analysis presented below is generated "
            "automatically by Artificial Intelligence (LLM). Its purpose is to "
            "offer a strictly exploratory and preliminary orientative analysis. "
            "Therefore, under no circumstances should it be considered a "
            "definitive biological or clinical conclusion."
        ),
    },
    "seccion_trazabilidad": {"es": "Trazabilidad", "en": "Traceability"},
    # --- Resumen del pipeline ---
    "rotulo_bloques": {"es": "Bloques", "en": "Blocks"},
    "rotulo_muestras": {"es": "Muestras", "en": "Samples"},
    "rotulo_variables": {"es": "Variables", "en": "Variables"},
    "rotulo_tamanos": {
        "es": "Tamaños de bloque (muestras × variables)",
        "en": "Block sizes (samples × variables)",
    },
    "rotulo_preprocesamiento": {"es": "Preprocesamiento", "en": "Preprocessing"},
    "rotulo_varianza": {
        "es": "Varianza explicada (EVR)",
        "en": "Explained variance (EVR)",
    },
    "rotulo_componentes": {"es": "Componentes", "en": "Components"},
    "rotulo_correlacion": {
        "es": "Correlación máxima entre bloques",
        "en": "Maximum correlation between blocks",
    },
    # --- Tabla de biomarcadores ---
    "col_bloque": {"es": "Bloque", "en": "Block"},
    "col_componente": {"es": "Componente", "en": "Component"},
    "col_variable": {"es": "Variable", "en": "Variable"},
    "col_loading": {"es": "Loading", "en": "Loading"},
    "col_estabilidad": {"es": "Estabilidad", "en": "Stability"},
    "biomarcadores_vacios": {
        "es": "El modelo no seleccionó biomarcadores.",
        "en": "The model selected no biomarkers.",
    },
    "biomarcadores_truncados": {
        "es": "Se muestran los {mostrados} biomarcadores de mayor peso de {total}.",
        "en": "Showing the {mostrados} highest-weight biomarkers of {total}.",
    },
    "biomarcadores_corte": {
        "es": "Se muestran {mostrados} de {total} biomarcadores: los {por_bloque} "
        "de mayor peso absoluto de cada bloque.",
        "en": "Showing {mostrados} of {total} biomarkers: the {por_bloque} with the "
        "largest absolute weight in each block.",
    },
    # --- Interpretación ---
    "interpretacion_1": {
        "es": "El análisis {modelo} ajustó {componentes} componentes sobre "
        "{bloques} bloques ({muestras} muestras, {variables} variables).",
        "en": "The {modelo} analysis fitted {componentes} components on "
        "{bloques} blocks ({muestras} samples, {variables} variables).",
    },
    "interpretacion_2": {
        "es": "La varianza explicada (EVR) del primer componente es {varianza}.",
        "en": "The explained variance (EVR) of the first component is {varianza}.",
    },
    "interpretacion_3": {
        "es": "El modelo seleccionó {biomarcadores} biomarcadores.",
        "en": "The model selected {biomarcadores} biomarkers.",
    },
    "interpretacion_4": {
        "es": "Los de mayor peso absoluto son {top}.",
        "en": "The largest absolute weights are {top}.",
    },
    "interpretacion_5": {
        "es": "La correlación máxima entre bloques es {correlacion}.",
        "en": "The maximum correlation between blocks is {correlacion}.",
    },
    "interpretacion_6": {
        "es": "Este reporte no incluye narrativa de un modelo de lenguaje: "
        "todas las cifras son deterministas y se reproducen con la misma "
        "semilla.",
        "en": "This report includes no language-model narrative: every number "
        "is deterministic and reproduces with the same seed.",
    },
    # --- Trazabilidad ---
    "rotulo_semilla": {"es": "Semilla", "en": "Seed"},
    "rotulo_versiones": {"es": "Versiones", "en": "Versions"},
    "rotulo_parametros": {"es": "Parámetros efectivos", "en": "Effective parameters"},
    "rotulo_dpi": {"es": "Resolución de las figuras", "en": "Figure resolution"},
    "rotulo_paleta": {"es": "Paleta", "en": "Palette"},
    "rotulo_fecha": {"es": "Generado", "en": "Generated"},
    # --- Figuras ---
    "figura_pca": {"es": "Sample plot (PCA)", "en": "Sample plot (PCA)"},
    "figura_biomarkers": {
        "es": "Loading plot",
        "en": "Loading plot",
    },
    "figura_circos": {"es": "Círculo de correlaciones", "en": "Correlation circle"},
    "figura_variables": {
        "es": "Círculo de correlaciones (variables)",
        "en": "Correlation circle (variables)",
    },
    "figura_heatmap": {
        "es": "CIM (mapa de calor clusterizado)",
        "en": "CIM (clustered heatmap)",
    },
    "figura_network": {"es": "Red de relevancia", "en": "Relevance network"},
    "figura_correlations": {
        "es": "Correlaciones canónicas",
        "en": "Canonical correlations",
    },
    "figura_arrow": {
        "es": "Arrow plot (X contra Y)",
        "en": "Arrow plot (X vs Y)",
    },
    "figuras_vacias": {
        "es": "No hay figuras para incluir en este reporte.",
        "en": "No figures to include in this report.",
    },
    "figura_ausente": {
        "es": "{figura} no disponible para este análisis.",
        "en": "{figura} not available for this analysis.",
    },
    "figuras_truncadas": {
        "es": "{rotulo}: {mostradas} de {bloques} bloques.",
        "en": "{rotulo}: {mostradas} of {bloques} blocks.",
    },
    # --- Varios ---
    "pie_pagina": {"es": "pág", "en": "page"},
    "sin_dato": {"es": "sin dato", "en": "no data"},
    "lista_vacia": {"es": "vacío", "en": "empty"},
    "booleano_si": {"es": "sí", "en": "yes"},
    "booleano_no": {"es": "no", "en": "no"},
}


def etiqueta(clave: str, idioma: str = "es") -> str:
    """Devuelve el rótulo de `clave` en `idioma` (español si no se conoce)."""
    fila = ETIQUETAS[clave]
    return fila.get(idioma, fila["es"])
