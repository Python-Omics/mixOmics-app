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

"""Worker analítico en un proceso hijo.

El proceso de la API no importa ``pythomics.models`` ni ``rpy2``. Este módulo
se ejecuta como proceso separado::

    python -m app.worker <spec.json>

La especificación recibida contiene la receta completa y las rutas del
protocolo de archivos. El worker materializa los CSV, los alinea por ID,
registra el progreso por etapa y escribe el resultado o el error.

El preprocesamiento queda deliberadamente fuera del MVP: la etapa
``preprocess`` deja constancia, pero no transforma los datos. ``NipalsPCA``
centra por defecto y no escala, que son los valores predeterminados de
mixOmics.

El DIABLO (RF-8) se ajusta con ``DIABLOWrapper``, que llama a ``block.splsda``
de mixOmics en R: el resultado **es** el de R, y la paridad es inherente. Es
un modelo **supervisado**: sin variable de clase no se puede ajustar.

Las figuras se generan **acá**, en el proceso hijo: el proceso de la API
nunca importa matplotlib ni ``pythomics.visualizations``.
"""

from __future__ import annotations

import csv
import errno
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from app.datasets import DatasetStore
from app.errors import (
    ErrorCode,
    PythomicsError,
    WarningCode,
    derive_warning_message_key,
)
from app.jobs import write_error, write_json_atomic
from app.paths import DATASETS_SUBDIR
from app.schemas import (
    Biomarker,
    BlockRef,
    DataFileFingerprint,
    Figure,
    FigureWarning,
    JobSpec,
    ModelResult,
    PaletteSpec,
    Progress,
    Provenance,
    ReportJobSpec,
    ReportOutcome,
    TargetSpec,
    VariableLoading,
    es_color_valido,
    es_colormap_valido,
)

#: Registrador del worker. Los avisos salen por stderr, que el proceso
#: padre redirige al ``worker.log`` del job.
logger = logging.getLogger(__name__)

#: Etapas del pipeline, en orden. El índice es base 0.
STAGES = (
    "load",
    "align",
    "preprocess",
    "fit",
    "transform",
    "figures",
)

#: Cantidad total de etapas del progreso.
TOTAL_STAGES = len(STAGES)

#: Prefijo de los archivos de figura con los scores (sample plot).
PREFIXO_FIGURA_SCORES = "scores"

#: Nombre de la figura con los loadings de los biomarcadores (DIABLO).
MODELO_SPLSDA = "sPLS-DA"
MODELO_SPCA = "sPCA"

#: La familia PCA independiente: el iPCA y su variante sparse.
MODELO_IPCA = "iPCA"
MODELO_SIPCA = "siPCA"

#: El RCC: la correlación canónica regularizada entre dos bloques.
MODELO_RCC = "RCC"

#: Parámetros del ajuste de la familia iPCA: los defaults de la biblioteca,
#: que son los de R (``mixOmics::ipca``). La app no los expone: los declara
#: en la provenance para que el análisis sea reproducible.
IPCA_MODE = "deflation"
IPCA_FUN = "logcosh"
IPCA_SCALE = False
IPCA_MAX_ITER = 200
IPCA_TOL = 1e-4

NOMBRE_FIGURA_SCORES = "scores"
NOMBRE_FIGURA_VARIABLES = "variables"
NOMBRE_FIGURA_BIOMARKERS = "biomarkers"

#: Nombre de la figura con el barplot de las correlaciones canónicas (RCC).
NOMBRE_FIGURA_CORRELATIONS = "canonical_correlations"

#: Nombre de la figura con el arrow plot entre los dos bloques (RCC).
NOMBRE_FIGURA_ARROW = "arrow"

#: Cuántas variables por bloque y componente entran en los biomarcadores
#: del RCC.
#:
#: El RCC no selecciona variables (no hay ``keepX``): los biomarcadores son
#: las de mayor |loading| de cada bloque, y por eso hay que limitar
#: cuantas se listan.
BIOMARCADORES_RCC_POR_COMPONENTE = 5

#: Nombre de la figura con el círculo de correlaciones (DIABLO).
NOMBRE_FIGURA_CIRCOS = "circos"

#: Nombre de la figura con el heatmap de loadings (DIABLO).
NOMBRE_FIGURA_HEATMAP = "heatmap"

#: Nombre de la figura con la red de relevancia (DIABLO).
NOMBRE_FIGURA_NETWORK = "network"

#: Paleta de colores de las clases en el círculo de correlaciones.
COLORES_CLASES = (
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
)

#: Paleta de colores de los bloques en el heatmap y en la red de
#: relevancia.
#:
#: El heatmap colorea las columnas por **bloque** y la red colorea los
#: nodos por **bloque** también (son los bloques los que agrupan las
#: variables). Se usa la misma paleta sobria que la de las clases para que
#: las figuras de un mismo análisis se vean juntas.
COLORES_BLOQUES = (
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
)

#: Mapa de temperatura del heatmap (CIM) cuando la receta no define otro.
#:
#: Es el que usa hoy la biblioteca (``plot_cim``): sin ``cmap`` en la
#: receta, el CIM tiene que quedar **idéntico** al de siempre (S12.3,
#: S8.1).
CMAP_POR_DEFECTO_CIM = "Spectral_r"

#: Colores de las correlaciones positiva y negativa cuando la receta no
#: define otros (S13.3).
#:
#: Son los defaults de la biblioteca (``plot_circos``):
#: ``('#CE671C', '#343434')``. El default es apto para daltonismo (ΔE00
#: 33.2 protan / 41.0 deutan / 38.7 tritan) y no se toca (S13.4).
LINK_COLORS_POR_DEFECTO = ("#CE671C", "#343434")

#: Cantidad de variables por bloque que muestran el heatmap (CIM) y la red
#: de relevancia.
#:
#: La biblioteca dibuja **todas** las variables del modelo: con un modelo
#: real (breast.TCGA: 200 variables de mRNA, 184 de miRNA y 142 de
#: proteína) el heatmap tiene más de 500 columnas y la red de relevancia es
#: un enredo ilegible. Las dos figuras usan solo las variables más
#: importantes de cada bloque: las que el modelo seleccionó.
VARIABLES_POR_BLOQUE_FIGURAS = 20

#: Cantidad de muestras a partir de la cual el heatmap omite los
#: identificadores de muestra: con muchas muestras los nombres se
#: superponen y no se leen (el color de la fila ya dice la clase).
UMBRAL_NOMBRES_MUESTRA_HEATMAP = 60

#: Cortes de correlación que se prueban para la red de relevancia, del más
#: estricto al más laxo.
#:
#: Con datos weakly discriminantes ninguna correlación llega a 0.5 y la red
#: quedaría vacía: se afloja el corte antes de abandonar la figura. El corte
#: que se usó queda escrito en el título de la figura.
CORTES_RELEVANCE = (0.5, 0.4, 0.3, 0.2)

#: Tamaño de lectura para el cálculo de la huella de los archivos.
TAMANO_HASH = 1024 * 1024

#: Variable de entorno con la resolución (dpi) de las figuras.
#:
#: Es un knob de operador (S2.2): no hay control de resolución en el UI.
#: El worker lo lee **una sola vez por corrida** y todas las figuras de
#: esa corrida salen con la misma resolución.
DPI_ENV = "PYTHOMICS_FIGURA_DPI"

#: Resolución (dpi) por defecto de las figuras.
#:
#: POR QUÉ 150 y no el 100 de matplotlib: el panel del renderer muestra la
#: figura en una columna de ~700 px CSS, y una pantalla 2x (Retina) pide
#: 1400 px de dispositivo. Una figura de 969 px (a 100 dpi) se ve estirada;
#: a 150 dpi la misma figura mide ~1454 px, o sea que es **nativa** en la
#: pantalla. Los 300 dpi son el objetivo de **impresión**, no de pantalla:
#: triplican el peso del archivo (~6 MB por figura de círculos) sin ganar
#: nada en un monitor.
DPI_FIGURA_POR_DEFECTO = 150

#: Rango del dpi que se acepta: de 72 (el mínimo de una pantalla) a 600
#: (muy por encima de lo necesario, pero sin dejar que un error de tipeo
#: genere una imagen de veinte gigabytes).
DPI_FIGURA_MINIMO = 72
DPI_FIGURA_MAXIMO = 600


@dataclass(slots=True)
class _LoadedBlock:
    """Bloque materializado, todavía sin alinear."""

    reference: BlockRef
    frame: pd.DataFrame
    id_column: str
    numeric_columns: list[str]


@dataclass(slots=True)
class _FittedModel:
    """Ajuste PCA de un bloque de variables.

    ``samples`` son los ids de las muestras del bloque, en el orden de las
    filas de ``matrix``: las figuras los necesitan para nombrar los
    variates.
    """

    block_name: str
    estimator: Any
    variables: list[str]
    matrix: pd.DataFrame
    samples: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _ModeloPCA:
    """El resultado de la PCA con la forma que esperan las figuras.

    Las figuras de la biblioteca (``plot_var``) leen el modelo como si fuera
    un resultado de la familia PCA: la matriz (``X``), los loadings y los
    variates por bloque (bajo la clave ``"X"``) y los nombres. El estimador
    ``NipalsPCA`` no tiene esa forma, así que el app la arma.
    """

    X: np.ndarray
    loadings: dict[str, pd.DataFrame]
    variates: dict[str, pd.DataFrame]
    names: dict[str, Any]
    ncomp: int


@dataclass(slots=True)
class _FittedSpca:
    """Ajuste sPCA de un bloque de variables.

    ``model`` es el ``SPCAResult`` de la biblioteca: expone los variates
    (``variates``), los loadings (``loadings``), los nombres
    (``names``), la proporción de varianza (``prop_expl_var``) y las
    variables seleccionadas (``select_var``).
    """

    model: Any
    block_name: str
    variables: list[str]
    seed: int
    n_components: int
    keep_x: list[int]
    scale: bool


@dataclass(slots=True)
class _FittedIpca:
    """Ajuste iPCA (o siPCA) de un bloque de variables.

    ``model`` es el ``IPCAResult`` (o el ``SIPCAResult``) de la biblioteca:
    expone los variates (``variates``), los loadings (``loadings``), la
    curtosis (``kurtosis``) y las matrices de mezcla (``mixing`` y
    ``unmixing``).

    ``n_components`` es el número de componentes **con el que se ajustó** el
    bloque: puede ser menor que el pedido si el bloque no tiene variables
    suficientes.
    """

    model: Any
    block_name: str
    variables: list[str]
    seed: int
    n_components: int
    keep_x: list[int]
    scale: bool
    mode: str
    fun: str
    max_iter: int
    tol: float
    sparse: bool


@dataclass(slots=True)
class _FittedRcc:
    """Ajuste RCC entre dos bloques de variables.

    ``model`` es el ``RCCResult`` de la biblioteca: expone las
    correlaciones canónicas (``cor``), los loadings (``xcoef`` e
    ``ycoef``), los variates (``variates_x`` y ``variates_y``), la
    proporción de varianza por bloque (``prop_expl_var``) y los nombres.

    ``lambda1`` y ``lambda2`` son los **efectivos**: con 'shrinkage' los
    estima la biblioteca y no son los que se pidieron.
    """

    model: Any
    x_block: str
    y_block: str
    x_variables: list[str]
    y_variables: list[str]
    seed: int
    n_components: int
    method: str
    lambda1: float
    lambda2: float


@dataclass(slots=True)
class _FittedSplsda:
    """Ajuste sPLS-DA de un bloque de variables.

    ``model`` es el ``PLSResult`` de la biblioteca: expone los variates
    (``variates``), los loadings (``loadings``), los nombres de las variables
    (``names``), la proporción de varianza (``prop_expl_var``) y las clases
    (``classes``).
    """

    model: Any
    block_name: str
    variables: list[str]
    classes: list[str]
    seed: int
    n_components: int
    keep_x: list[int]
    scale: bool
    palette: PaletteSpec | None = None


@dataclass(slots=True)
class _FittedDiablo:
    """Ajuste DIABLO de varios bloques de variables.

    ``model`` es el ``DIABLOWrapper`` de la biblioteca: expone los variates
    (``transform``), los loadings (``loadings_``), los nombres de las
    variables (``names_``) y los biomarcadores (``get_biomarkers``).

    ``palette`` es la paleta de colores del proyecto (S5): vive en la
    receta y viaja con el ajuste para que las figuras la usen. ``None``
    cuando el proyecto no define paleta: las figuras se dibujan con los
    defaults de siempre (S8.1).
    """

    model: Any
    blocks: list[str]
    variables: dict[str, list[str]]
    classes: list[str]
    seed: int
    n_components: int
    design: list[list[float]]
    keepX: dict[str, list[int]] | None
    palette: PaletteSpec | None = None


def _write_progress(path: Path, stage: str) -> None:
    """Escribe atómicamente la etapa actual del trabajo."""
    if stage == "queued":
        index = 0
    else:
        index = STAGES.index(stage)
    write_json_atomic(
        path,
        Progress(stage=stage, index=index, total=TOTAL_STAGES).model_dump(
            mode="json"
        ),
    )


def _detect_delimiter(path: Path) -> str:
    """Detecta el separador del CSV o TSV de entrada."""
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as archivo:
            muestra = archivo.read(64 * 1024)
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_UNEXPECTED,
            detail={"file": path.name, "reason": str(exc)},
        ) from exc

    if muestra.strip():
        try:
            return csv.Sniffer().sniff(muestra, delimiters=",\t;").delimiter
        except csv.Error:
            pass

    return "\t" if path.suffix.lower() == ".tsv" else ","


def _read_frame(path: Path, reference: BlockRef) -> pd.DataFrame:
    """Lee un bloque como tabla de texto, sin inferir tipos."""
    delimiter = _detect_delimiter(path)
    try:
        frame = pd.read_csv(
            path,
            sep=delimiter,
            dtype=str,
            keep_default_na=False,
        )
    except (OSError, pd.errors.ParserError) as exc:
        raise PythomicsError(
            ErrorCode.E_UNEXPECTED,
            detail={"file": reference.name, "reason": str(exc)},
        ) from exc

    if frame.empty or len(frame.columns) == 0:
        raise PythomicsError(
            ErrorCode.E_EMPTY_FILE,
            detail={"file": reference.name},
        )

    return frame


def _numeric_columns(
    frame: pd.DataFrame,
    reference: BlockRef,
    delimiter: str,
) -> list[str]:
    """Selecciona las columnas numéricas declaradas por la receta."""
    categoricas = set(reference.categorical_columns)
    selected: list[str] = []

    for column in frame.columns[1:]:
        nombre = str(column)
        if nombre in categoricas:
            continue

        valores = frame[column].astype(str).str.strip()
        if delimiter != ",":
            valores = valores.str.replace(",", ".", regex=False)
        convertidos = pd.to_numeric(valores, errors="coerce")

        if convertidos.isna().any():
            raise PythomicsError(
                ErrorCode.E_NOT_NUMERIC,
                detail={
                    "block": reference.name,
                    "column": nombre,
                },
            )

        selected.append(nombre)

    return selected


def _load_blocks(blocks: list[BlockRef]) -> list[_LoadedBlock]:
    """Materializa todos los bloques de la receta.

    Se cargan también los bloques de metadatos: el bloque del target tiene
    que alinearse por ID aunque sus variables no entren al PCA.
    """
    loaded: list[_LoadedBlock] = []

    for reference in blocks:
        path = Path(reference.path)
        frame = _read_frame(path, reference)
        delimiter = _detect_delimiter(path)
        id_column = str(frame.columns[0])
        numeric = _numeric_columns(frame, reference, delimiter)

        if len(frame) != reference.n_samples:
            raise PythomicsError(
                ErrorCode.E_BLOCK_ROWS_MISMATCH,
                detail={
                    "block": reference.name,
                    "expected_rows": reference.n_samples,
                    "found_rows": len(frame),
                },
            )

        loaded.append(
            _LoadedBlock(
                reference=reference,
                frame=frame,
                id_column=id_column,
                numeric_columns=numeric,
            )
        )

    return loaded


def _validate_target(
    loaded: list[_LoadedBlock],
    target: Any,
) -> None:
    """Comprueba que el bloque y la columna del target existan."""
    if target is None:
        return

    bloque = next(
        (
            candidate
            for candidate in loaded
            if candidate.reference.name == target.block
        ),
        None,
    )
    if bloque is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    if target.column not in bloque.frame.columns:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )


def _align_blocks(
    loaded: list[_LoadedBlock],
    sample_ids: list[str],
) -> list[_LoadedBlock]:
    """Alinea todos los bloques por la lista canónica de IDs."""
    if not sample_ids:
        raise PythomicsError(
            ErrorCode.E_NO_COMMON_SAMPLES,
            detail={"reason": "empty_alignment"},
        )

    aligned: list[_LoadedBlock] = []
    for block in loaded:
        indexed = block.frame.set_index(block.id_column, drop=False)
        available = set(indexed.index.astype(str))
        faltantes = [
            sample_id for sample_id in sample_ids if sample_id not in available
        ]
        if faltantes:
            raise PythomicsError(
                ErrorCode.E_BLOCK_ROWS_MISMATCH,
                detail={
                    "block": block.reference.name,
                    "missing_samples": len(faltantes),
                    "examples": faltantes[:10],
                },
            )

        frame = indexed.loc[sample_ids].reset_index(drop=True)
        aligned.append(
            _LoadedBlock(
                reference=block.reference,
                frame=frame,
                id_column=block.id_column,
                numeric_columns=block.numeric_columns,
            )
        )

    return aligned


def _fit_pca(
    blocks: list[_LoadedBlock],
    n_components: int,
) -> list[_FittedModel]:
    """Ajusta un ``NipalsPCA`` por cada bloque de variables.

    La importación se hace dentro de la función: el proceso de la API nunca
    carga ``pythomics`` ni R.
    """
    try:
        from pythomics.tools import NipalsPCA
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "pythomics_not_available"},
        ) from exc

    feature_blocks = [
        block for block in blocks if block.reference.role == "block"
    ]
    if not feature_blocks:
        raise PythomicsError(
            ErrorCode.E_NOT_NUMERIC,
            detail={"reason": "no_feature_blocks"},
        )

    fitted: list[_FittedModel] = []
    for block in feature_blocks:
        if not block.numeric_columns:
            raise PythomicsError(
                ErrorCode.E_NOT_NUMERIC,
                detail={"block": block.reference.name},
            )

        matrix = block.frame[block.numeric_columns].astype(float)
        estimator = NipalsPCA(
            n_components=n_components,
            center=True,
            scale=False,
        )
        estimator.fit(matrix.to_numpy())
        fitted.append(
            _FittedModel(
                block_name=block.reference.name,
                estimator=estimator,
                variables=list(block.numeric_columns),
                matrix=matrix,
                samples=[str(muestra) for muestra in block.frame[block.id_column]],
            )
        )

    return fitted


def _matriz_del_ajuste(modelo: _FittedModel) -> np.ndarray:
    """La matriz centrada (y escalada) sobre la que se ajustó la PCA.

    ``NipalsPCA`` documenta ``mean_`` y ``scale_`` (el centro y la escala
    del ajuste): la matriz del ajuste es ``(X - mean_) / scale_``. El atributo
    ``X_`` es el atajo de la biblioteca, pero no está documentado: se usa
    solo si faltan los dos anteriores.
    """
    estimador = modelo.estimator
    media = getattr(estimador, "mean_", None)
    escala = getattr(estimador, "scale_", None)
    if media is None or escala is None:
        return np.asarray(estimador.X_, dtype=float)

    valores = np.asarray(modelo.matrix, dtype=float)
    return (valores - np.asarray(media, dtype=float)) / np.asarray(
        escala, dtype=float
    )


def _adaptar_pca(modelo: _FittedModel) -> _ModeloPCA:
    """El resultado de la PCA con la forma de un resultado de la biblioteca.

    El estimador (``NipalsPCA``) expone los loadings y los variates como
    arrays, y sus nombres son posicionales (``X1``, ``X2``...): las figuras
    los leen como el resultado de un modelo de bloque, así que acá se les
    ponen los nombres reales del bloque.

    La familia PCA de la biblioteca guarda todo bajo la clave ``"X"``, no
    bajo el nombre del bloque: el nombre del bloque solo se usa para el
    rótulo del loading plot y para el nombre del archivo.
    """
    estimador = modelo.estimator
    ncomp = int(estimador.variates_.shape[1])
    componentes = [f"PC{indice + 1}" for indice in range(ncomp)]

    loadings = pd.DataFrame(
        np.asarray(estimador.loadings_, dtype=float),
        index=list(modelo.variables),
        columns=componentes,
    )
    variates = pd.DataFrame(
        np.asarray(estimador.variates_, dtype=float),
        index=list(modelo.samples),
        columns=componentes,
    )

    return _ModeloPCA(
        X=_matriz_del_ajuste(modelo),
        loadings={"X": loadings},
        variates={"X": variates},
        names={
            "X": list(modelo.variables),
            "var": list(modelo.variables),
            "sample": list(modelo.samples),
        },
        ncomp=ncomp,
    )


def _pythomics_version() -> str:
    """Obtiene la versión instalada de pythomics para la provenance."""
    try:
        return version("pythomics")
    except PackageNotFoundError:
        return "unknown"


# ---------------------------------------------------------------------------
# DIABLO (RF-8): el modelo supervisado multi-bloque
# ---------------------------------------------------------------------------


def _clases_de_la_variable(valores: Any) -> list[str]:
    """Clases distintas de la variable de clase, en orden de aparición."""
    vistas: dict[str, None] = {}
    for valor in valores:
        vistas.setdefault(str(valor), None)
    return list(vistas)


def _matrices_diablo(
    bloques: list[_LoadedBlock],
    target: TargetSpec | None,
) -> tuple[dict[str, pd.DataFrame], np.ndarray]:
    """Arma el diccionario de bloques y el vector de clase del DIABLO.

    Solo entran los bloques con rol ``block``: la tabla de phenotypes aporta
    la clase, no variables. La columna de clase se excluye de las variables
    aunque su bloque tenga rol ``block``: una variable de clase nunca es una
    variable del modelo.

    El vector de clase sale del bloque **alineado**, así que viene en el
    orden canónico de las muestras: la clase nunca se asigna a la muestra
    equivocada (S39).
    """
    if target is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={
                "reason": "diablo_requires_target",
                "model_type": "DIABLO",
            },
        )

    bloque_clase = next(
        (
            candidate
            for candidate in bloques
            if candidate.reference.name == target.block
        ),
        None,
    )
    if bloque_clase is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    if target.column not in bloque_clase.frame.columns:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    matrices: dict[str, pd.DataFrame] = {}
    for bloque in bloques:
        if bloque.reference.role != "block":
            continue

        variables = [
            columna
            for columna in bloque.numeric_columns
            if not (
                bloque.reference.name == target.block
                and columna == target.column
            )
        ]
        if not variables:
            raise PythomicsError(
                ErrorCode.E_NOT_NUMERIC,
                detail={
                    "block": bloque.reference.name,
                    "reason": "no_numeric_variables",
                },
            )

        matrices[bloque.reference.name] = bloque.frame[variables].astype(float)

    if not matrices:
        raise PythomicsError(
            ErrorCode.E_NOT_NUMERIC,
            detail={"reason": "no_feature_blocks"},
        )

    clase = bloque_clase.frame[target.column].astype(str).to_numpy()
    return matrices, clase


def _matrices_splsda(
    bloques: list[_LoadedBlock],
    target: TargetSpec | None,
) -> tuple[pd.DataFrame, np.ndarray, str]:
    """Arma la matriz de variables y el vector de clase del sPLS-DA.

    El sPLS-DA de la biblioteca es **mono-bloque**: una matriz de variables y
    un vector de clases. Si la receta tiene más de un bloque de variables, la
    solicitud se rechaza: no es un límite del modelo, es del contrato.

    La columna de clase se excluye de las variables aunque su bloque tenga
    rol ``block``: una variable de clase nunca es una variable del modelo.
    """
    if target is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={
                "reason": "splsda_requires_target",
                "model_type": MODELO_SPLSDA,
            },
        )

    bloque_clase = next(
        (
            candidate
            for candidate in bloques
            if candidate.reference.name == target.block
        ),
        None,
    )
    if bloque_clase is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    if target.column not in bloque_clase.frame.columns:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    bloques_variables = [
        bloque for bloque in bloques if bloque.reference.role == "block"
    ]
    if not bloques_variables:
        raise PythomicsError(
            ErrorCode.E_NOT_NUMERIC,
            detail={"reason": "no_feature_blocks"},
        )
    if len(bloques_variables) > 1:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={
                "reason": "splsda_is_single_block",
                "model_type": MODELO_SPLSDA,
                "blocks": [bloque.reference.name for bloque in bloques_variables],
            },
        )

    bloque = bloques_variables[0]
    variables = [
        columna
        for columna in bloque.numeric_columns
        if not (
            bloque.reference.name == target.block
            and columna == target.column
        )
    ]
    if not variables:
        raise PythomicsError(
            ErrorCode.E_NOT_NUMERIC,
            detail={"block": bloque.reference.name, "reason": "no_numeric_variables"},
        )

    matriz = bloque.frame[variables].astype(float)
    clase = bloque_clase.frame[target.column].astype(str).to_numpy()
    return matriz, clase, bloque.reference.name


def _nombres_de_variables(modelo: Any, bloque: str) -> list[str]:
    """Los nombres de las variables de un bloque, del modelo que sea.

    Los resultados de la familia PLS guardan los nombres en
    ``names["colnames"][bloque]``; los de la familia PCA, directo bajo el
    bloque (``names[bloque]``). Los dos se leen acá.
    """
    names = getattr(modelo, "names", None)
    if not isinstance(names, dict):
        return []
    columnas = names.get("colnames")
    if isinstance(columnas, dict) and bloque in columnas:
        return [str(valor) for valor in columnas[bloque]]
    directos = names.get(bloque)
    if isinstance(directos, (list, tuple, np.ndarray)):
        return [str(valor) for valor in directos]
    return []


def _keep_x_por_bloque(
    keepX: dict[str, list[int]] | None,
    bloque: str,
    n_components: int,
) -> list[int]:
    """El ``keepX`` de la app (por bloque) como vector por componente.

    La app usa la convención de mixOmics, que es por bloque
    (``dict[bloque, list[int]]``); la biblioteca toma el vector del bloque
    único. Si no viene nada, la lista queda vacía y la biblioteca usa su
    default (selección por umbral).
    """
    if not keepX:
        return []
    valores = keepX.get(bloque)
    if valores is None:
        return []
    if len(valores) != n_components:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={
                "reason": "keepx_length_mismatch",
                "block": bloque,
                "expected": n_components,
                "received": len(valores),
            },
        )
    return [int(valor) for valor in valores]


def _keep_x_de_splsda(
    keepX: dict[str, list[int]] | None,
    bloque: str,
    n_components: int,
) -> list[int]:
    """El ``keep_x`` del sPLS-DA: un valor por componente.

    La app usa la convención de mixOmics, que es por bloque
    (``dict[bloque, list[int]]``); la biblioteca toma el vector del bloque
    único. Si no viene nada, la lista queda vacía y la biblioteca usa su
    default (selección por umbral).
    """
    return _keep_x_por_bloque(keepX, bloque, n_components)


def _fit_splsda(
    bloques: list[_LoadedBlock],
    target: TargetSpec | None,
    *,
    n_components: int,
    keepX: dict[str, list[int]] | None,
    seed: int | None,
    paleta: PaletteSpec | None = None,
) -> _FittedSplsda:
    """Ajusta el sPLS-DA de la biblioteca con el bloque y la clase.

    El sPLS-DA es **Python puro** en la biblioteca: no necesita R ni rpy2, así
    que funciona en la imagen default.

    La importación es local: el proceso de la API nunca carga la biblioteca.
    """
    try:
        from pythomics.models import splsda
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "pythomics_models_not_available"},
        ) from exc

    matriz, clase, nombre_bloque = _matrices_splsda(bloques, target)
    keep_x = _keep_x_de_splsda(keepX, nombre_bloque, n_components)
    semilla = _effective_seed(seed)

    try:
        modelo = splsda(
            matriz.to_numpy(),
            clase,
            ncomp=n_components,
            keep_x=keep_x or None,
            scale=True,
        )
    except Exception as exc:
        logger.exception("El ajuste del sPLS-DA falló.")
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "splsda_failed", "message": str(exc)},
        ) from exc

    variables = [
        str(variable)
        for variable in (modelo.names.get("colnames") or {}).get("X", [])
    ]

    return _FittedSplsda(
        model=modelo,
        block_name=nombre_bloque,
        variables=variables,
        classes=_clases_de_la_variable(clase),
        seed=semilla,
        n_components=n_components,
        keep_x=keep_x,
        scale=True,
        palette=paleta,
    )


def _design_efectivo(
    design: list[list[float]] | None,
    n_bloques: int,
) -> list[list[float]]:
    """Matriz de diseño efectiva del DIABLO.

    Sin diseño explícito se usa el valor predeterminado de mixOmics: ceros en
    la diagonal y unos en el resto (todos los bloques se conectan entre sí).
    """
    if design is None:
        return [
            [0.0 if fila == columna else 1.0 for columna in range(n_bloques)]
            for fila in range(n_bloques)
        ]

    matriz = [[float(valor) for valor in fila] for fila in design]
    filas = len(matriz)
    columnas = len(matriz[0]) if filas else 0

    if filas != n_bloques or columnas != n_bloques:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={
                "reason": "invalid_design",
                "expected_shape": [n_bloques, n_bloques],
                "received_shape": [filas, columnas],
            },
        )

    return matriz


def _keepX_efectivo(
    keepX: dict[str, list[int]] | None,
    bloques: list[str],
    n_components: int,
) -> dict[str, list[int]] | None:
    """Normaliza el ``keepX`` del model request a la convención de mixOmics.

    En mixOmics ``keepX`` es una lista con una entrada por bloque, y cada
    entrada tiene un valor por componente. Un bloque desconocido o una
    longitud que no corresponde son un error del request, no un silencio de R.
    """
    if keepX is None:
        return None

    desconocidos = sorted(name for name in keepX if name not in bloques)
    if desconocidos:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={
                "reason": "keepX_unknown_block",
                "unknown_blocks": desconocidos,
                "blocks": bloques,
            },
        )

    efectivo: dict[str, list[int]] = {}
    for name, valores in keepX.items():
        lista = [int(valor) for valor in valores]
        if len(lista) != n_components:
            raise PythomicsError(
                ErrorCode.E_ANALYSIS_FAILED,
                detail={
                    "reason": "keepX_length_mismatch",
                    "block": name,
                    "expected": n_components,
                    "received": len(lista),
                },
            )
        efectivo[name] = lista

    return efectivo


def _fijar_semilla_en_r(semilla: int) -> None:
    """Fija la semilla de R antes del ajuste (RB-6).

    El ajuste de ``block.splsda`` es determinista, pero dejar la semilla
    fijada en R hace que cualquier paso estocástico que aparezca adentro
    (una validación cruzada, un bootstrap) sea reproducible. La semilla que
    se registra en la provenance es la misma.
    """
    try:
        import rpy2.robjects as robjects

        # R acepta enteros de 32 bits con signo: la semilla se reduce.
        robjects.r(f"set.seed({semilla % 2147483647})")
    except Exception:  # pragma: no cover - depende del entorno
        logger.warning("No se pudo fijar la semilla en R.", exc_info=True)


def _design_nativo(
    design: list[list[float]] | None,
    n_bloques: int,
) -> list[list[float]]:
    """El design del DIABLO nativo: (p+1)×(p+1), con el bloque de la clase.

    La app arma un design p×p (los p bloques de variables); la biblioteca lo
    quiere con el bloque de la respuesta incluido, que va al final. La regla
    es la misma que usa la app (ceros en la diagonal, unos en el resto), así
    que la fila y la columna de la respuesta se agregan con ese mismo patrón.
    """
    base = _design_efectivo(design, n_bloques)
    fila_respuesta = [1.0] * n_bloques + [0.0]
    return [fila + [1.0] for fila in base] + [fila_respuesta]


def _fit_diablo_nativo(
    bloques: list[_LoadedBlock],
    target: TargetSpec | None,
    *,
    n_components: int,
    design: list[list[float]] | None,
    keepX: dict[str, list[int]] | None,
    seed: int | None,
    paleta: PaletteSpec | None = None,
) -> _FittedDiablo:
    """Ajusta el DIABLO con el modelo **nativo** de la biblioteca.

    Es el mismo método que el wrapper ejecutaba en R (``block.splsda``), pero
    en Python: sin rpy2, sin R y sin el proceso de R.

    La importación es local: el proceso de la API nunca carga la biblioteca.
    """
    try:
        from pythomics.models import block_splsda
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "pythomics_models_not_available"},
        ) from exc

    from app.diablo_nativo import AdaptadorDiabloNativo

    matrices, clase = _matrices_diablo(bloques, target)
    nombres = list(matrices)
    design_efectivo = _design_nativo(design, len(nombres))
    keepX_efectivo = _keepX_efectivo(keepX, nombres, n_components)
    semilla = _effective_seed(seed)

    try:
        nativo = block_splsda(
            matrices,
            Y=clase,
            ncomp=n_components,
            design=design_efectivo,
            keepX=keepX_efectivo,
            # El wrapper le pasa esto a R (near.zero.var = TRUE).
            near_zero_var=True,
        )
    except Exception as exc:
        logger.exception("El ajuste del DIABLO nativo falló.")
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "diablo_failed", "message": str(exc)},
        ) from exc

    modelo = AdaptadorDiabloNativo(nativo)
    variables = {
        nombre: [str(variable) for variable in modelo.names_.get(nombre, [])]
        for nombre in nombres
    }

    return _FittedDiablo(
        model=modelo,
        blocks=nombres,
        variables=variables,
        classes=_clases_de_la_variable(clase),
        seed=semilla,
        n_components=n_components,
        design=design_efectivo,
        keepX=keepX_efectivo or {},
        palette=paleta,
    )


def _fit_diablo(
    bloques: list[_LoadedBlock],
    target: TargetSpec | None,
    *,
    n_components: int,
    design: list[list[float]] | None,
    keepX: dict[str, list[int]] | None,
    seed: int | None,
    paleta: PaletteSpec | None = None,
) -> _FittedDiablo:
    """Ajusta el ``DIABLOWrapper`` con los bloques de variables y la clase.

    La importación es local: el proceso de la API nunca carga R.
    """
    try:
        from pythomics.models import DIABLOWrapper
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_R_NOT_AVAILABLE,
            detail={"reason": "pythomics_models_not_available"},
        ) from exc

    # El camino nativo (Python) es el default; con
    # PYTHOMICS_DIABLO_NATIVO=0 se vuelve al wrapper deprecado (que calcula
    # el modelo en R).
    if os.environ.get("PYTHOMICS_DIABLO_NATIVO", "1") != "0":
        return _fit_diablo_nativo(
            bloques,
            target,
            n_components=n_components,
            design=design,
            keepX=keepX,
            seed=seed,
            paleta=paleta,
        )

    matrices, clase = _matrices_diablo(bloques, target)
    nombres = list(matrices)
    design_efectivo = _design_efectivo(design, len(nombres))
    keepX_efectivo = _keepX_efectivo(keepX, nombres, n_components)
    semilla = _effective_seed(seed)

    _fijar_semilla_en_r(semilla)

    modelo = DIABLOWrapper(
        n_components=n_components,
        design=design_efectivo,
        keepX=keepX_efectivo,
    )

    try:
        modelo.fit(matrices, clase)
    except Exception as exc:
        # La salida de R queda en el log del worker: el error del job dice
        # qué pasó y el log dice qué dijo R.
        logger.exception("El ajuste del DIABLO falló dentro de R.")
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "diablo_failed", "message": str(exc)},
        ) from exc

    variables = {
        nombre: [str(variable) for variable in modelo.names_.get(nombre, [])]
        for nombre in nombres
    }

    return _FittedDiablo(
        model=modelo,
        blocks=nombres,
        variables=variables,
        classes=_clases_de_la_variable(clase),
        seed=semilla,
        n_components=n_components,
        design=design_efectivo,
        keepX=keepX_efectivo,
        palette=paleta,
    )


def _correlacion_entre_variates(
    variates_a: np.ndarray,
    variates_b: np.ndarray,
) -> list[list[float]]:
    """Correlación de Pearson entre los componentes de dos bloques.

    Es la correlación entre los variates (scores) del bloque A y los del
    bloque B: una matriz de ``ncomp_A`` por ``ncomp_B``.
    """
    a = np.asarray(variates_a, dtype=float)
    b = np.asarray(variates_b, dtype=float)

    if a.ndim != 2 or b.ndim != 2 or a.shape[0] != b.shape[0]:
        return [[0.0] * b.shape[1] for _ in range(a.shape[1])]

    muestras = a.shape[0]
    if muestras < 2:
        return [[0.0] * b.shape[1] for _ in range(a.shape[1])]

    centrado_a = a - a.mean(axis=0)
    centrado_b = b - b.mean(axis=0)
    desviacion_a = a.std(axis=0)
    desviacion_b = b.std(axis=0)

    numerador = centrado_a.T @ centrado_b
    denominador = muestras * np.outer(desviacion_a, desviacion_b)

    with np.errstate(divide="ignore", invalid="ignore"):
        correlacion = np.where(
            denominador != 0, numerador / denominador, 0.0
        )

    return [[float(valor) for valor in fila] for fila in correlacion]


def _correlaciones_entre_bloques(
    variates: dict[str, np.ndarray],
    bloques: list[str],
) -> dict[str, list[list[float]]]:
    """Correlación entre cada par de bloques, indexada por el par.

    La clave es ``"bloqueA|bloqueB"``, con los bloques en el orden de la
    receta (el primero es el que fija el orden canónico de las muestras).
    """
    correlaciones: dict[str, list[list[float]]] = {}

    for indice, bloque_a in enumerate(bloques):
        for bloque_b in bloques[indice + 1 :]:
            correlaciones[f"{bloque_a}|{bloque_b}"] = _correlacion_entre_variates(
                variates[bloque_a],
                variates[bloque_b],
            )

    return correlaciones


def _versiones_r() -> tuple[str | None, str | None]:
    """Versión de R y del paquete mixOmics, para la provenance (RB-7)."""
    try:
        import rpy2.robjects as robjects

        version_r = str(robjects.r("R.version.string")[0]).strip()
        version_mixomics = str(
            robjects.r('as.character(packageVersion("mixOmics"))')[0]
        ).strip()
    except Exception:  # pragma: no cover - depende del entorno
        logger.warning("No se pudieron leer las versiones de R.", exc_info=True)
        return None, None

    return version_r, version_mixomics


def _resultado_diablo(
    fitted: _FittedDiablo,
    *,
    n_components: int,
    bloques: list[_LoadedBlock] | None = None,
    target: TargetSpec | None = None,
    dpi: int,
) -> ModelResult:
    """Construye el resultado serializable del DIABLO.

    Los scores son los variates de cada bloque, los loadings los pesos de
    cada variable en cada componente, los biomarcadores las variables que el
    modelo seleccionó y las correlaciones la relación entre los componentes
    de cada par de bloques.
    """
    modelo = fitted.model
    variates = modelo.transform(modelo.X_dict_)

    scores: dict[str, list[list[float]]] = {}
    for nombre in fitted.blocks:
        matriz = np.asarray(variates[nombre], dtype=float)
        scores[nombre] = [
            [float(valor) for valor in fila] for fila in matriz
        ]

    loadings: dict[str, list[VariableLoading]] = {}
    for nombre in fitted.blocks:
        matriz = modelo.loadings_.get(nombre)
        variables = fitted.variables.get(nombre, [])

        entradas: list[VariableLoading] = []
        if matriz is not None:
            for indice, variable in enumerate(variables):
                for componente in range(n_components):
                    valor = (
                        float(matriz[indice, componente])
                        if componente < matriz.shape[1]
                        else 0.0
                    )
                    entradas.append(
                        VariableLoading(
                            variable_id=variable,
                            loading=valor,
                            component=componente + 1,
                        )
                    )
        loadings[nombre] = entradas

    biomarkers: list[Biomarker] = []
    for nombre in fitted.blocks:
        for componente in range(1, n_components + 1):
            seleccion = modelo.get_biomarkers(nombre, componente)
            for variable, valor in seleccion["value"].items():
                biomarkers.append(
                    Biomarker(
                        variable_id=str(variable),
                        loading=float(valor),
                        stability=None,
                        component=componente,
                        block=nombre,
                    )
                )

    correlations = _correlaciones_entre_bloques(variates, fitted.blocks)

    bloques = bloques or []
    huellas = _data_fingerprint(bloques)
    version_r, version_mixomics = _versiones_r()
    provenance = Provenance(
        pythomics_version=_pythomics_version(),
        r_version=version_r,
        mixomics_version=version_mixomics,
        seed=fitted.seed,
        figura_dpi=dpi,
        params={
            "model_type": "DIABLO",
            "estimator": "block_splsda",
            "center": True,
            "scale": False,
            "n_components": n_components,
            "preprocessing": [],
            "blocks": list(fitted.blocks),
            "target": (
                {"block": target.block, "column": target.column}
                if target is not None
                else None
            ),
            "design": fitted.design,
            "keepX": fitted.keepX,
        },
        preprocessing=[],
        data_files=huellas,
        data_fingerprint=_fingerprint_combinada(huellas),
        palette=_paleta_efectiva(
            fitted.blocks, fitted.classes, fitted.palette
        ),
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    return ModelResult(
        model_type="DIABLO",
        blocks=list(fitted.blocks),
        n_components=n_components,
        explained_variance_ratio=None,
        scores=scores,
        loadings=loadings,
        biomarkers=biomarkers,
        correlations=correlations,
        figures=[],
        provenance=provenance,
    )


def _effective_seed(seed: int | None) -> int:
    """Devuelve la semilla pedida o genera una y la deja registrada."""
    if seed is not None:
        return seed
    return secrets.randbelow(2**63)


def _pico_rss_mb() -> float | None:
    """Pico de memoria residente del worker, en MB.

    Es la métrica de RNF-R-3 (RAM pico durante análisis ≤ 4 GB). Se mide
    sobre el propio worker, que es donde vive el consumo: R embebida vía
    rpy2, matplotlib y los datos materializados.

    `ru_maxrss` viene en KiB en Linux y en bytes en macOS. En Windows no
    existe `resource`: la métrica queda sin medir (no es un error).
    """
    try:
        import resource
    except ImportError:  # pragma: no cover - solo Windows
        return None

    pico = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        # macOS lo reporta en bytes.
        return round(pico / (1024 * 1024), 1)
    # Linux lo reporta en KiB (KiB -> MB en base 1024, que es como se
    # reporta la memoria en el resto de la app).
    return round(pico / 1024, 1)


def _hash_archivo(path: Path) -> tuple[str, int]:
    """Calcula la huella SHA-256 de un archivo y su tamaño en bytes.

    La huella liga el resultado con el archivo **exacto** que entró al
    análisis: si el archivo cambia, la huella cambia (RB-7).
    """
    resumen = hashlib.sha256()
    total = 0

    try:
        with path.open("rb") as archivo:
            while True:
                trozo = archivo.read(TAMANO_HASH)
                if not trozo:
                    break
                resumen.update(trozo)
                total += len(trozo)
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_UNEXPECTED,
            detail={"file": path.name, "reason": str(exc)},
        ) from exc

    return resumen.hexdigest(), total


def _data_fingerprint(blocks: list[_LoadedBlock]) -> list[DataFileFingerprint]:
    """Calcula la huella de cada archivo de datos de la receta.

    Se incluyen **todos** los bloques que entraron al trabajo, no solo los
    de variables: el archivo de metadatos también es parte de lo que define
    el resultado.
    """
    huellas: list[DataFileFingerprint] = []

    for block in blocks:
        sha256, size_bytes = _hash_archivo(Path(block.reference.path))
        huellas.append(
            DataFileFingerprint(
                name=block.reference.name,
                role=block.reference.role,
                sha256=sha256,
                size_bytes=size_bytes,
            )
        )

    return huellas


def _fingerprint_combinada(huellas: list[DataFileFingerprint]) -> str | None:
    """Resume la huella de todos los archivos en un solo valor.

    Es la forma rápida de comparar dos corridas: si el valor coincide, los
    archivos son los mismos.
    """
    if not huellas:
        return None

    resumen = hashlib.sha256()
    for huella in huellas:
        resumen.update(huella.name.encode("utf-8"))
        resumen.update(b"\0")
        resumen.update(huella.sha256.encode("ascii"))
        resumen.update(b"\n")

    return resumen.hexdigest()


def _slug_bloque(nombre: str) -> str:
    """Convierte el nombre de un bloque en un fragmento seguro de archivo.

    El nombre del bloque es el nombre del archivo (``nutrimouse_gene.csv``):
    se le quita la extensión y se reemplazan los caracteres que no son
    seguros en un nombre de archivo.
    """
    sin_extension = Path(nombre).stem
    limpio = re.sub(r"[^A-Za-z0-9_-]+", "_", sin_extension).strip("_")
    return limpio or "bloque"


def _nombre_figura(base: str, usados: set[str]) -> str:
    """Devuelve un nombre de figura que no se repita dentro del job."""
    nombre = base
    contador = 2

    while nombre in usados:
        nombre = f"{base}_{contador}"
        contador += 1

    usados.add(nombre)
    return nombre


def _resolver_dpi_figura() -> int:
    """Resuelve la resolución (dpi) de las figuras de la corrida.

    Lee :data:`DPI_ENV` y devuelve el dpi con el que se guardan todas las
    figuras. **Nunca falla** (S1.4): un valor inválido (basura, 0, negativo
    o fuera de rango) avisa y cae al default, para que un knob mal tipeado
    no pueda tumbar un análisis ni dejar un error opaco.

    El valor se resuelve **una sola vez por corrida** (``run_job``): el
    aviso sale una vez, no una vez por figura.

    Un valor con decimales se recorta **hacia cero** al entero, no se
    redondea al entero más cercano: ``150.7`` cae así en el default (150) y
    no inventa un dpi de 151 que nadie pidió.
    """
    if DPI_ENV not in os.environ:
        return DPI_FIGURA_POR_DEFECTO

    crudo = os.environ.get(DPI_ENV, "").strip()

    if not crudo:
        logger.warning(
            "%s está vacía: las figuras se guardan con el dpi por defecto "
            "(%d).",
            DPI_ENV,
            DPI_FIGURA_POR_DEFECTO,
        )
        return DPI_FIGURA_POR_DEFECTO

    try:
        valor = float(crudo)
    except ValueError:
        logger.warning(
            "%s vale '%s' y no es un número: las figuras se guardan con el "
            "dpi por defecto (%d).",
            DPI_ENV,
            crudo,
            DPI_FIGURA_POR_DEFECTO,
        )
        return DPI_FIGURA_POR_DEFECTO

    if not math.isfinite(valor):
        logger.warning(
            "%s vale '%s' y no es un número finito: las figuras se guardan "
            "con el dpi por defecto (%d).",
            DPI_ENV,
            crudo,
            DPI_FIGURA_POR_DEFECTO,
        )
        return DPI_FIGURA_POR_DEFECTO

    entero = int(valor)

    if not DPI_FIGURA_MINIMO <= entero <= DPI_FIGURA_MAXIMO:
        logger.warning(
            "%s vale '%s' y está fuera del rango [%d, %d]: las figuras se "
            "guardan con el dpi por defecto (%d).",
            DPI_ENV,
            crudo,
            DPI_FIGURA_MINIMO,
            DPI_FIGURA_MAXIMO,
            DPI_FIGURA_POR_DEFECTO,
        )
        return DPI_FIGURA_POR_DEFECTO

    if entero != valor:
        logger.warning(
            "%s vale '%s': se recorta al entero %d.",
            DPI_ENV,
            crudo,
            entero,
        )

    return entero


def _guardar_figura(figura: Any, ruta: Path, dpi: int) -> None:
    """Guarda la figura como PNG, con la resolución de la corrida y sin borde.

    ``dpi`` es el valor resuelto para la corrida (S1.1): todas las figuras
    salen con la misma resolución.

    ``bbox_inches="tight"`` recorta el lienzo a la caja del contenido
    (S1.5): la figura no arrastra el borde vacío de la página. No se pasa
    ``pad_inches`` (queda el que matplotlib tenga configurado) ni
    ``quality``: el formato sigue siendo PNG (S2.1).

    OJO: la biblioteca (``pycirclize``, que usa ``plot_circos``) cambia
    los rcParams **globales** de matplotlib al importarse
    (``savefig.bbox='tight'`` y ``savefig.pad_inches=0.5``). Las figuras ya
    salían recortadas por esa mutación global. Pasar el recorte de forma
    explícita deja el comportamiento en la llamada y no en el estado
    global de matplotlib.

    El recorte nunca come contenido: las leyendas, los títulos y la barra
    de color son artistas de la figura, así que matplotlib los tiene en
    cuenta al calcular la caja.
    """
    figura.savefig(ruta, format="png", dpi=dpi, bbox_inches="tight")


def _dimensiones_png(ruta: Path) -> tuple[int, int] | None:
    """Lee el ancho y el alto de un PNG desde su cabecera IHDR.

    No hace falta abrir la imagen: los primeros 24 bytes del archivo llevan
    la firma y las dimensiones.
    """
    try:
        with ruta.open("rb") as archivo:
            cabecera = archivo.read(24)
    except OSError:
        return None

    if len(cabecera) < 24 or not cabecera.startswith(b"\x89PNG\r\n\x1a\n"):
        return None

    ancho = int.from_bytes(cabecera[16:20], "big")
    alto = int.from_bytes(cabecera[20:24], "big")
    return ancho, alto


def _metadata_figura(
    bloques: list[_LoadedBlock],
    target: TargetSpec | None,
    sample_ids: list[str],
) -> tuple[pd.DataFrame, str | None]:
    """Construye el DataFrame de metadatos del sample plot.

    Devuelve el DataFrame y el nombre de la columna con la que se colorea
    (``None`` cuando el análisis no es supervisado).

    El DataFrame tiene **siempre** una fila por muestra canónica: la
    biblioteca concatena el frame de metadatos con los scores del modelo, así
    que un número de filas distinto produce un gráfico con filas vacías.
    """
    indice = pd.Index(sample_ids, name="sample")

    if target is None:
        return pd.DataFrame(index=indice), None

    bloque = next(
        (
            candidate
            for candidate in bloques
            if candidate.reference.name == target.block
        ),
        None,
    )
    if bloque is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    valores = bloque.frame[target.column].to_numpy()

    return pd.DataFrame({target.column: valores}, index=indice), target.column


def _clases_del_metadata(metadata: pd.DataFrame, hue: str | None) -> list[str]:
    """Clases distintas del frame de metadatos, en orden de aparición.

    Es el mismo criterio que usa el worker para las clases del DIABLO
    (``_clases_de_la_variable``): la paleta se indexa por el valor de la
    clase, tal como aparece en los datos.
    """
    if hue is None or hue not in metadata.columns:
        return []

    return _clases_de_la_variable(metadata[hue].tolist())


def _generar_sample_plot(
    modelo: _FittedModel,
    metadata: pd.DataFrame,
    hue: str | None,
    ruta: Path,
    colores_clase: dict[str, str] | None = None,
    *,
    dpi: int,
) -> Figure:
    """Genera el sample plot de un bloque y lo guarda como PNG.

    ``colores_clase`` es la paleta del proyecto para las clases: cuando
    viene, el sample plot se colorea con esos colores (S6.5). Cuando no
    viene, la figura se dibuja con el default de la biblioteca (la paleta
    ``Set1`` de seaborn): pasarle ``palette=None`` cambiaría los colores
    de hoy (S8.1).

    ``dpi`` es la resolución resuelta para la corrida (S1.1).

    La importación de matplotlib y de la biblioteca de figuras es **local**:
    el proceso de la API no debe cargar ninguno de los dos.
    """
    try:
        import matplotlib

        # El worker no muestra nada en pantalla: el backend Agg dibuja sobre
        # un lienzo en memoria. Se fija antes de importar pyplot.
        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_pca
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    if colores_clase is None:
        figura, _ = plot_pca(
            modelo.estimator,
            metadata,
            hue=hue,
            title="PCA sample plot",
        )
    else:
        figura, _ = plot_pca(
            modelo.estimator,
            metadata,
            hue=hue,
            title="PCA sample plot",
            palette=colores_clase,
        )

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="pca",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _build_figures(
    fitted: list[_FittedModel],
    metadata: pd.DataFrame,
    hue: str | None,
    directorio: Path,
    *,
    paleta: PaletteSpec | None = None,
    dpi: int,
) -> tuple[list[Figure], list[FigureWarning]]:
    """Genera las figuras del análisis y las deja en el directorio del job.

    Por cada bloque de variables se dibujan tres figuras: el sample plot, el
    loading plot y el círculo de variables. Es el mismo trío que dibujan el
    sPCA y la familia iPCA: la PCA se ajusta una vez por bloque, así que
    cada bloque tiene sus propias figuras.

    El sample plot y el círculo son **bidimensionales**: con un solo
    componente no hay segundo eje, así que no se generan (queda avisado en el
    log del worker) y el resultado no se pierde. El loading plot solo usa el
    componente 1, así que se dibuja siempre.

    El sample plot se colorea por **clase**, no por bloque: hay uno por
    bloque, así que el color de bloque no discrimina (S6.5). La paleta del
    proyecto se aplica a las clases; sin paleta de clases, la figura usa el
    default de la biblioteca (S8.1).

    El sample plot **no** tiene respaldo (el PCA no degrada: si no se puede
    dibujar, el job falla). El loading plot y el círculo sí: si uno falla,
    queda aviso y el trabajo sigue con los demás.
    """
    if not fitted:
        return [], []

    clases = _clases_del_metadata(metadata, hue)
    colores_clase: dict[str, str] | None = None
    if paleta is not None and paleta.group_colors:
        colores_clase = _resolver_colores_clase(clases, paleta)

    figuras: list[Figure] = []
    avisos: list[FigureWarning] = []
    usados: set[str] = set()

    for modelo in fitted:
        componentes = int(modelo.estimator.variates_.shape[1])
        etiqueta = _slug_bloque(modelo.block_name)
        adaptado = _adaptar_pca(modelo)

        if componentes >= 2:
            nombre = _nombre_figura(
                f"{PREFIXO_FIGURA_SCORES}_{etiqueta}",
                usados,
            )
            figuras.append(
                _generar_sample_plot(
                    modelo,
                    metadata,
                    hue,
                    directorio / f"{nombre}.png",
                    colores_clase,
                    dpi=dpi,
                )
            )
        else:
            logger.warning(
                "El sample plot es bidimensional: con %d componente(s) no se "
                "genera la figura del bloque '%s'.",
                componentes,
                modelo.block_name,
            )

        dibujadores: tuple[
            tuple[str, Callable[[_FittedModel, Path], Figure | None]], ...
        ] = (
            (
                f"{NOMBRE_FIGURA_BIOMARKERS}_{etiqueta}",
                lambda m, r, a=adaptado: _figura_loadings(
                    a,
                    m.block_name,
                    r,
                    dpi=dpi,
                ),
            ),
        )

        if componentes >= 2:
            dibujadores = dibujadores + (
                (
                    f"{NOMBRE_FIGURA_VARIABLES}_{etiqueta}",
                    lambda m, r, a=adaptado: _figura_variables(a, r, dpi=dpi),
                ),
            )
        else:
            logger.warning(
                "El círculo de variables es bidimensional: con %d componente(s) "
                "no se genera la figura del bloque '%s'.",
                componentes,
                modelo.block_name,
            )

        for nombre, dibujar in dibujadores:
            nombre_unico = _nombre_figura(nombre, usados)
            figura, aviso = _figura_pca_con_respaldo(
                nombre_unico,
                dibujar,
                modelo,
                directorio / f"{nombre_unico}.png",
            )
            if figura is not None:
                figuras.append(figura)
            if aviso is not None:
                avisos.append(aviso)

    return figuras, avisos


def _figura_pca_con_respaldo(
    nombre: str,
    dibujar: Callable[[_FittedModel, Path], Figure | None],
    modelo: _FittedModel,
    ruta: Path,
) -> tuple[Figure | None, FigureWarning | None]:
    """Dibuja una figura de la PCA sin tumbar el job si falla."""
    try:
        return dibujar(modelo, ruta), None
    except Exception as exc:  # noqa: BLE001 - degradar, no tumbar el job
        logger.warning(
            "No se pudo dibujar la figura '%s' de la PCA: %s. El job sigue sin ella.",
            nombre,
            exc,
            exc_info=True,
        )
        return None, _aviso_de_figura(nombre, exc)


def _figura_biomarkers(fitted: _FittedDiablo, ruta: Path, *, dpi: int) -> Figure:
    """Dibuja el loading plot de los biomarcadores, un panel por bloque.

    ``dpi`` es la resolución resuelta para la corrida (S1.1).

    La importación de matplotlib y de la biblioteca de figuras es **local**:
    el proceso de la API no debe cargar ninguno de los dos.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_biomarkers
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    figura, _ = plot_biomarkers(
        fitted.model,
        comp=1,
        block_colors=_colores_de_bloques_si_hay_paleta(fitted),
        title="Biomarker loadings",
    )

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="biomarkers",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _figura_circos(fitted: _FittedDiablo, ruta: Path, *, dpi: int) -> Figure | None:
    """Dibuja el círculo de correlaciones entre los bloques del DIABLO.

    El círculo usa la API de DIABLO/PLS de la biblioteca: los loadings, los
    nombres de las variables, las matrices de entrada y los variates del
    modelo. Por eso no sirve el sample plot del PCA.

    El círculo es **bidimensional**: con un solo componente no se dibuja
    (queda avisado en el log del worker) y el resultado no se pierde (S3).

    ``dpi`` es la resolución resuelta para la corrida (S1.1).
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_circos
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    if fitted.n_components < 2:
        logger.warning(
            "El círculo de correlaciones es bidimensional: con %d componente(s) "
            "no se genera la figura.",
            fitted.n_components,
        )
        return None

    # El círculo se dibuja sobre el modelo recortado: con todas las
    # variables del modelo los nombres de los sectores se superponen y no
    # se lee nada.
    modelo = _modelo_recortado(
        fitted.model,
        VARIABLES_POR_BLOQUE_FIGURAS,
        fitted.n_components,
    )
    if modelo is None:
        logger.warning("El círculo no se dibuja: el modelo no devolvió loadings.")
        return None

    colores_bloque = _colores_de_bloques(fitted)

    argumentos: dict[str, Any] = {
        "cutoff": 0.5,
        "comp": (1, max(1, min(2, fitted.n_components))),
        # La biblioteca indexa los colores **por posición** del bloque, así
        # que van como lista en el orden de los bloques (no como dict).
        "color_blocks": [
            colores_bloque.get(
                bloque, COLORES_BLOQUES[indice % len(COLORES_BLOQUES)]
            )
            for indice, bloque in enumerate(modelo.X_dict_)
        ],
        # El anillo de expresión: un color por nivel de clase, en el orden
        # de niveles que usa la biblioteca (S2).
        "color_y": _color_y_de_los_niveles(
            modelo, _colores_de_clases(fitted)
        ),
        "line": True,
        "title": "Circos plot",
    }

    # Los colores de la correlación positiva y negativa: solo si la receta
    # los define (S13.1). Sin ellos, la biblioteca usa sus defaults.
    link_colors = _link_colors_de_la_paleta(fitted.palette)
    if link_colors is not None:
        argumentos["color_cor"] = link_colors

    figura, _ = plot_circos(modelo, **argumentos)

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="circos",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


class _ModeloRecortado:
    """Vista de un modelo DIABLO limitada a sus variables más importantes.

    El heatmap (CIM) y la red de relevancia de la biblioteca se dibujan con
    **todas** las variables del modelo. Con un modelo real (breast.TCGA: 200
    variables de mRNA, 184 de miRNA y 142 de proteína) el heatmap tiene más
    de 500 columnas y la red es un enredo ilegible.

    Esta clase expone la misma superficie que usa la biblioteca
    (``X_dict_``, ``loadings_``, ``names_``, ``Y_``, ``get_biomarkers`` y
    ``transform``) pero recortada a las variables con mayor |loading| de
    cada bloque: las que el modelo seleccionó.

    Los nombres de las variables se muestran tal cual: la biblioteca hace
    únicos los identificadores por bloque y colorea el CIM por posición
    (S1).
    """

    def __init__(
        self,
        modelo: Any,
        n_variables: int,
        n_componentes: int,
    ) -> None:
        self._modelo = modelo
        self._seleccion: dict[str, tuple[list[str], np.ndarray]] = {}
        self.Y_ = modelo.Y_
        # La biblioteca resuelve las clases por `classes` (no por `Y_`) para
        # pintar los perfiles del círculo.
        self.classes = getattr(modelo, "classes", None)
        self.X_dict_: dict[str, pd.DataFrame] = {}
        self.loadings_: dict[str, np.ndarray] = {}
        self.names_: dict[str, list[str]] = {}

        seleccion: dict[str, tuple[list[str], np.ndarray]] = {}
        for bloque, matriz in modelo.loadings_.items():
            matriz = np.asarray(matriz, dtype=float)
            if matriz.ndim != 2 or matriz.shape[0] == 0:
                continue

            nombres = [str(nombre) for nombre in modelo.names_.get(bloque, [])]
            if len(nombres) != matriz.shape[0]:
                # R y Python no deberían discrepar: si lo hacen, se dibuja
                # igual, pero con nombres posicionales y queda avisado.
                logger.warning(
                    "El bloque '%s' tiene %d loadings y %d nombres: se usan "
                    "nombres posicionales.",
                    bloque,
                    matriz.shape[0],
                    len(nombres),
                )
                nombres = [
                    f"var_{indice + 1}" for indice in range(matriz.shape[0])
                ]

            componentes = matriz[:, :n_componentes]
            # Se conservan las variables con mayor |loading| en algún
            # componente (las que el modelo seleccionó) y se ordenan por el
            # loading del primero: es el criterio del círculo de
            # correlaciones, así que las figuras cuentan la misma historia.
            importancia = np.max(np.abs(componentes), axis=1)
            indices = np.argsort(-importancia, kind="stable")[:n_variables]
            indices = indices[
                np.argsort(-componentes[indices, 0], kind="stable")
            ]

            marco = modelo.X_dict_.get(bloque)
            if marco is not None:
                # La biblioteca busca las columnas por nombre: si un
                # nombre no está en el dataframe, se descarta.
                disponibles = [
                    indice
                    for indice in indices
                    if nombres[indice] in marco.columns
                ]
                indices = np.array(disponibles, dtype=int)
                if indices.size == 0:
                    continue

            seleccion[bloque] = (
                [nombres[indice] for indice in indices],
                matriz[indices, :],
            )

        for bloque, (nombres, matriz) in seleccion.items():
            self.names_[bloque] = list(nombres)
            self.loadings_[bloque] = matriz
            self._seleccion[bloque] = (list(nombres), matriz)

            marco = modelo.X_dict_.get(bloque)
            if marco is None:
                continue
            self.X_dict_[bloque] = marco[nombres]

    @property
    def ncomp(self) -> dict[str, int]:
        """El número de componentes por bloque: el CIM lo usa para saber
        que esto es un modelo de bloque."""
        return {
            bloque: matriz.shape[1]
            for bloque, matriz in self.loadings_.items()
        }

    @property
    def X(self) -> dict[str, pd.DataFrame]:
        """Los bloques recortados, con la API de los modelos de bloque."""
        return self.X_dict_

    @property
    def loadings(self) -> dict[str, pd.DataFrame]:
        """Los loadings recortados, como DataFrames (la API de bloque)."""
        return {
            bloque: pd.DataFrame(matriz, index=list(nombres))
            for bloque, (nombres, matriz) in self._seleccion.items()
        }

    @property
    def names(self) -> dict[str, Any]:
        """Los nombres de las variables y de las muestras (API de bloque)."""
        nombres = getattr(self._modelo, "names", None)
        muestras = (
            list(nombres.get("sample", [])) if isinstance(nombres, dict) else []
        )
        return {
            "colnames": {
                bloque: list(nombres)
                for bloque, (nombres, _matriz) in self._seleccion.items()
            },
            "sample": muestras,
        }

    @property
    def variates(self) -> dict[str, Any]:
        """Los variates del modelo, por bloque.

        Se devuelven como los tiene el modelo (con el índice de las
        muestras): el CIM los usa para nombrar las filas.
        """
        return dict(getattr(self._modelo, "variates", {}) or {})

    def get_biomarkers(self, block: str, comp: int = 1) -> pd.DataFrame:
        """Biomarcadores del bloque, con la forma que espera la biblioteca."""
        matriz = self.loadings_[block]
        nombres = np.array(self.names_[block], dtype=object)
        columna = min(max(int(comp), 1), matriz.shape[1]) - 1
        valores = matriz[:, columna]

        mascara = valores != 0
        valores = valores[mascara]
        nombres = nombres[mascara]

        orden = np.argsort(-np.abs(valores), kind="stable")
        marcadores = pd.DataFrame(
            {"value": valores[orden]},
            index=nombres[orden],
        )
        marcadores.index.name = "Variable"
        return marcadores

    def transform(self, x_dict: dict[str, pd.DataFrame]) -> dict[str, Any]:
        """Variates del modelo original (la red de relevancia los usa)."""
        return self._modelo.transform(x_dict)


def _modelo_recortado(
    modelo: Any,
    n_variables: int,
    n_componentes: int,
) -> _ModeloRecortado | None:
    """Arma la vista recortada del modelo para las figuras del DIABLO.

    ``None`` cuando el modelo no tiene variables que dibujar: no hay
    figura que hacer y el job sigue sin ella.
    """
    loadings = getattr(modelo, "loadings_", None) or {}
    if not loadings:
        return None

    recortado = _ModeloRecortado(modelo, n_variables, n_componentes)
    if not recortado.loadings_:
        return None

    return recortado


def _colores_de_clases(fitted: _FittedDiablo) -> dict[str, str]:
    """Un color por clase del análisis, para colorear filas o grupos."""
    return _resolver_colores_clase(fitted.classes, fitted.palette)


def _niveles_de_clase(clases: Any) -> list[str]:
    """Los niveles de clase, en el orden en que los usa la biblioteca.

    La biblioteca indexa ``color_y`` por nivel: si el backend mandara los
    colores en otro orden, cada clase se pintaría con el color de otra. El
    orden es el de las categorías de un ``pd.Categorical`` y, cuando no hay
    categorías, el alfabético de los valores distintos (S2).
    """
    if isinstance(clases, pd.Categorical):
        return [str(valor) for valor in clases.categories]
    if isinstance(clases, pd.Series) and isinstance(
        clases.dtype, pd.CategoricalDtype
    ):
        return [str(valor) for valor in clases.cat.categories]
    if clases is None:
        return []
    return sorted({str(valor) for valor in np.asarray(clases).ravel()})


def _color_y_de_los_niveles(
    modelo: Any,
    colores_clase: dict[str, str],
) -> list[str]:
    """Un color por nivel de clase, en el orden de la biblioteca (S2).

    La biblioteca exige que haya exactamente un color por nivel y los
    indexa por posición: el color de un nivel tiene que ser el de su clase.
    """
    niveles = _niveles_de_clase(getattr(modelo, "classes", None))
    return [
        colores_clase.get(nivel, COLORES_CLASES[indice % len(COLORES_CLASES)])
        for indice, nivel in enumerate(niveles)
    ]


def _colores_de_bloques(fitted: _FittedDiablo) -> dict[str, str]:
    """Un color por bloque, para colorear columnas o nodos."""
    return _resolver_colores_bloque(fitted.blocks, fitted.palette)


def _colores_de_bloques_si_hay_paleta(
    fitted: _FittedDiablo,
) -> dict[str, str] | None:
    """Los colores por bloque, o ``None`` si el proyecto no define paleta.

    Algunas figuras de la biblioteca usan su propio color por bloque cuando
    no se le pasan colores (el gris de los sectores del círculo, el azul
    acero del loading plot). Sin paleta, la figura se dibuja como siempre:
    pasarle los colores del backend cambiaría la figura de hoy (S8.1). Con
    paleta, los sectores y los paneles se colorean por bloque (S6.1, S6.2).
    """
    if fitted.palette is None:
        return None
    return _resolver_colores_bloque(fitted.blocks, fitted.palette)


def _resolver_colores_bloque(
    bloques: list[str],
    paleta: PaletteSpec | None,
) -> dict[str, str]:
    """Un color por bloque: el de la paleta del proyecto o el default.

    Sin paleta, cada bloque toma su color de :data:`COLORES_BLOQUES`, por
    orden de bloque (S8.1). Con paleta, el color que nombra el usuario
    gana y los bloques que no nombra siguen con el default.
    """
    colores: dict[str, str] = {}

    for indice, bloque in enumerate(bloques):
        color = COLORES_BLOQUES[indice % len(COLORES_BLOQUES)]
        if paleta is not None:
            color = paleta.block_colors.get(bloque, color)
        colores[bloque] = color

    return colores


def _resolver_colores_clase(
    clases: list[str],
    paleta: PaletteSpec | None,
) -> dict[str, str]:
    """Un color por clase: el de la paleta del proyecto o el default.

    Sin paleta, cada clase toma su color de :data:`COLORES_CLASES`, por
    orden de clase (S8.1). Con paleta, el color que nombra el usuario gana
    y las clases que no nombra siguen con el default.
    """
    colores: dict[str, str] = {}

    for indice, clase in enumerate(clases):
        color = COLORES_CLASES[indice % len(COLORES_CLASES)]
        if paleta is not None:
            color = paleta.group_colors.get(clase, color)
        colores[clase] = color

    return colores


def _cmap_de_la_paleta(paleta: PaletteSpec | None) -> str:
    """El mapa de temperatura del heatmap: el de la receta o el de siempre.

    Sin ``cmap`` en la receta, el CIM se dibuja con ``Spectral_r``, que es
    exactamente lo que hace hoy (S12.3, S8.1). Con ``cmap`` en la receta,
    manda el del usuario: el colormap es el mismo del "Color Key" del CIM
    (S12.1).
    """
    if paleta is not None and paleta.cmap:
        return paleta.cmap
    return CMAP_POR_DEFECTO_CIM


def _link_colors_de_la_paleta(
    paleta: PaletteSpec | None,
) -> tuple[str, str] | None:
    """Los colores de correlación de la receta, o ``None`` si no los define.

    ``None`` significa "no le pases nada a la biblioteca": sus defaults
    (``('#CE671C', '#343434')``) son los de siempre y son aptos para
    daltonismo (S13.3, S13.4). La tupla va en el orden
    ``[positivo, negativo]`` (S13.2).
    """
    if paleta is None:
        return None
    if len(paleta.link_colors) != 2:
        return None
    return (paleta.link_colors[0], paleta.link_colors[1])


def _paleta_efectiva(
    bloques: list[str],
    clases: list[str],
    paleta: PaletteSpec | None,
) -> dict[str, Any]:
    """La paleta que se usó en las figuras, con los defaults ya resueltos.

    Es lo que queda en la provenance (S7.3): qué colores pintaron las
    figuras y si vinieron de la receta o de los defaults del backend. Del
    mapa de temperatura y de los colores de correlación también queda
    constancia: los que se usaron de verdad, no los que se pidieron.
    """
    link_colors = _link_colors_de_la_paleta(paleta)

    return {
        "source": "recipe" if paleta is not None else "defaults",
        "block_colors": _resolver_colores_bloque(bloques, paleta),
        "group_colors": _resolver_colores_clase(clases, paleta),
        "cmap": _cmap_de_la_paleta(paleta),
        "link_colors": list(
            link_colors if link_colors is not None else LINK_COLORS_POR_DEFECTO
        ),
    }


def _paleta_del_proyecto(palette: PaletteSpec | None) -> PaletteSpec | None:
    """La paleta del proyecto, o ``None`` si no define ningun color.

    Una paleta vacia (sin bloques ni clases, sin mapa y sin colores de
    correlación) es como no tener paleta: las figuras se dibujan con los
    defaults de siempre (S8.1).
    """
    if palette is None:
        return None
    if (
        not palette.block_colors
        and not palette.group_colors
        and not palette.link_colors
        and not palette.cmap
    ):
        return None
    return palette


def _paleta_sin_colores_invalidos(
    palette: PaletteSpec | None,
) -> PaletteSpec | None:
    """Deja pasar solo lo que la biblioteca entiende.

    La API ya valida los colores y el mapa (S7.1), pero la receta vive en
    un archivo de disco que alguien podria editar a mano. Un color invalido
    (o un mapa que no existe) que llega al worker tumba el job con un
    error opaco en el subproceso (S7.2): mejor descartarlo y seguir con los
    defaults.
    """
    if palette is None:
        return None

    block_colors = {
        nombre: color
        for nombre, color in palette.block_colors.items()
        if es_color_valido(color)
    }
    group_colors = {
        nombre: color
        for nombre, color in palette.group_colors.items()
        if es_color_valido(color)
    }

    link_colors = list(palette.link_colors)
    if len(link_colors) != 2 or not all(
        es_color_valido(color) for color in link_colors
    ):
        link_colors = []

    cmap = palette.cmap
    if cmap is not None and not es_colormap_valido(cmap):
        cmap = None

    if (
        len(block_colors) != len(palette.block_colors)
        or len(group_colors) != len(palette.group_colors)
        or len(link_colors) != len(palette.link_colors)
        or cmap != palette.cmap
    ):
        logger.warning(
            "La paleta del proyecto trae colores o un mapa con un formato "
            "invalido: se descartan y las figuras usan los defaults para "
            "esos casos."
        )

    return PaletteSpec(
        block_colors=block_colors,
        group_colors=group_colors,
        link_colors=link_colors,
        cmap=cmap,
    )


def _cargar_paleta(dataset_id: str, spec_path: Path) -> PaletteSpec | None:
    """Lee la paleta de la receta del dataset, si la tiene.

    La paleta vive **en la receta** (S5) y el worker la lee del disco: el
    ``dataset_id`` viaja en la especificación del job. El directorio de
    recetas se deduce de la ruta del propio job (``<data_dir>/jobs/<id>/
    spec.json`` -> ``<data_dir>/datasets``), así que el worker no depende
    de variables de entorno.

    Si la receta no se puede leer, el análisis sigue con los defaults:
    perder la paleta no puede tumbar el job.
    """
    directorio = spec_path.parent.parent.parent / DATASETS_SUBDIR

    if not directorio.is_dir():
        logger.warning(
            "No se encontró el directorio de recetas ('%s'): el análisis "
            "usa los colores por defecto.",
            directorio,
        )
        return None

    try:
        receta = DatasetStore(directorio).get(dataset_id)
    except PythomicsError:
        logger.warning(
            "No se pudo leer la receta '%s': el análisis usa los colores "
            "por defecto.",
            dataset_id,
            exc_info=True,
        )
        return None

    return _paleta_del_proyecto(_paleta_sin_colores_invalidos(receta.palette))


def _figura_heatmap(fitted: _FittedDiablo, ruta: Path, *, dpi: int) -> Figure | None:
    """Dibuja el heatmap clusterizado (CIM) del DIABLO.

    El CIM es el **Clustered Image Map** de la biblioteca: las muestras en
    las filas (coloreadas por clase), las variables en las columnas
    (coloreadas por bloque) y el valor de la variable como color, con los
    dos dendrogramas de la jerarquía. Es la figura que muestra qué
    muestras se parecen entre sí y qué variables las separan.

    La biblioteca dibuja **todas** las variables del modelo: con un modelo
    real eso son cientos de columnas y el mapa no se lee. Por eso la
    figura se dibuja sobre un modelo recortado a las
    :data:`VARIABLES_POR_BLOQUE_FIGURAS` variables más importantes de cada
    bloque.

    ``dpi`` es la resolución resuelta para la corrida (S1.1).

    Devuelve ``None`` cuando no hay nada que dibujar: el job no se pierde
    por una figura.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_cim
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    # El CIM exige el **modelo de bloque**: la vista recortada de la app
    # también lo es (expone `ncomp`, `X`, `loadings` y `names`), y mantiene
    # el recorte a las variables más importantes de cada bloque, que es lo
    # que hace legible la figura.
    modelo = _modelo_recortado(
        fitted.model,
        VARIABLES_POR_BLOQUE_FIGURAS,
        fitted.n_components,
    )
    if modelo is None:
        logger.warning(
            "El heatmap no se dibuja: el modelo no devolvió loadings por "
            "bloque."
        )
        return None

    componentes = (1, max(1, min(2, fitted.n_components)))

    muestras = 0
    for bloque in fitted.blocks:
        marco = modelo.X_dict_.get(bloque)
        if marco is not None:
            muestras = max(muestras, len(marco.index))

    # El CIM de la biblioteca recorta la matriz a ±3 pero **no** estandariza
    # (sus parámetros `center` y `scale` no se aplican). Sin un z-score por
    # columna, el bloque con más escala satura el color de todos y los
    # demás quedan como un rectángulo plano.
    for bloque, marco in list(modelo.X_dict_.items()):
        desviacion = marco.std(axis=0)
        modelo.X_dict_[bloque] = (marco - marco.mean(axis=0)) / desviacion.replace(
            0.0, 1.0
        )

    grilla = plot_cim(
        modelo,
        comp=componentes,
        color_blocks=_colores_de_bloques(fitted),
        color_classes=_colores_de_clases(fitted),
        show_var_names=True,
        # Con muchas muestras los identificadores se superponen: el color
        # de la fila ya dice de qué clase es cada muestra.
        show_sample_names=muestras <= UMBRAL_NOMBRES_MUESTRA_HEATMAP,
        title="CIM - clustered heatmap",
        figsize=(14, 10),
        # La escala de temperatura la manda la receta (S12.1). Sin mapa en
        # la receta, es el de siempre: Spectral_r (S12.3).
        cmap=_cmap_de_la_paleta(fitted.palette),
    )

    try:
        _guardar_figura(grilla.fig, ruta, dpi)
    finally:
        plt.close(grilla.fig)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="heatmap",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _margen_para_la_red(eje: Any) -> None:
    """Abre un margen en el eje para que los nodos no queden cortados.

    La biblioteca dibuja los nodos con un tamaño fijo en puntos y los
    nombres al lado: sin margen, el nodo del borde queda medio fuera del
    dibujo.
    """
    x_min, x_max = eje.get_xlim()
    y_min, y_max = eje.get_ylim()
    ancho = x_max - x_min
    alto = y_max - y_min

    eje.set_xlim(x_min - 0.22 * ancho, x_max + 0.08 * ancho)
    eje.set_ylim(y_min - 0.18 * alto, y_max + 0.08 * alto)


def _figura_network(fitted: _FittedDiablo, ruta: Path, *, dpi: int) -> Figure | None:
    """Dibuja la red de relevancia entre los bloques del DIABLO.

    La red usa ``network`` de la biblioteca: cruza las variables de bloques
    distintos según su correlación con los variates, y descarta las
    variables que no están conectadas con nadie.

    ``dpi`` es la resolución resuelta para la corrida (S1.1).

    La biblioteca no acepta un corte que venga del usuario: se prueban los
    cortes de :data:`CORTES_RELEVANCE`, del más estricto al más laxo, y el
    que se usó queda escrito en el título de la figura. Si ningún par de
    variables llega al corte más laxo, no hay red que dibujar y la figura se
    omite (el job no se pierde por eso).
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import network
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    if fitted.n_components < 2:
        # La biblioteca solo usa los bloques con más de un componente.
        logger.warning(
            "La red de relevancia necesita dos componentes: con %d componente(s) "
            "no se genera la figura.",
            fitted.n_components,
        )
        return None

    modelo = _modelo_recortado(
        fitted.model,
        VARIABLES_POR_BLOQUE_FIGURAS,
        fitted.n_components,
    )
    if modelo is None:
        logger.warning(
            "La red de relevancia no se dibuja: el modelo no devolvió "
            "loadings por bloque."
        )
        return None

    colores = _colores_de_bloques(fitted)
    # Un color por bloque: la biblioteca los usa para los nodos.
    node_colors = [
        colores.get(bloque, COLORES_BLOQUES[indice % len(COLORES_BLOQUES)])
        for indice, bloque in enumerate(modelo.X_dict_)
    ]

    for corte in CORTES_RELEVANCE:
        argumentos: dict[str, Any] = {
            "cutoff": corte,
            "comp": (1, max(1, min(2, fitted.n_components))),
            "node_colors": node_colors,
            "title": f"Relevance network (|r| >= {corte})",
            "figsize": (14, 9),
        }

        # Los colores de la correlación positiva y negativa: solo si la
        # receta los define (S13.1). Sin ellos, la biblioteca usa sus
        # defaults.
        link_colors = _link_colors_de_la_paleta(fitted.palette)
        if link_colors is not None:
            # La red recibe una paleta y la ordena por el signo del
            # enlace: el primer color es el de las correlaciones negativas.
            argumentos["colors"] = (link_colors[1], link_colors[0])

        try:
            figura, eje = network(modelo, **argumentos)
        except ValueError as exc:
            # La biblioteca lanza ValueError cuando ninguna correlación
            # llega al corte: se afloja y se vuelve a intentar.
            logger.info(
                "La red de relevancia no llegó al corte %s: %s",
                corte,
                exc,
            )
            continue

        # Los nodos llegan hasta el borde: se abre un margen para que no
        # queden cortados.
        _margen_para_la_red(eje)

        try:
            _guardar_figura(figura, ruta, dpi)
        finally:
            plt.close(figura)

        dimensiones = _dimensiones_png(ruta)

        return Figure(
            kind="network",
            path=ruta.name,
            name=ruta.stem,
            mime="image/png",
            width=dimensiones[0] if dimensiones else None,
            height=dimensiones[1] if dimensiones else None,
        )

    logger.warning(
        "La red de relevancia no se dibuja: ninguna correlación entre "
        "variables de bloques distintos llegó al corte %s.",
        CORTES_RELEVANCE[-1],
    )
    return None


def _es_error_de_espacio(exc: BaseException) -> bool:
    """¿La excepción es (o envuelve) un ``ENOSPC``?

    ``PIL`` y ``pythomics`` pueden envolver el error de escritura del PNG
    en otra excepción: el ``errno`` no llega en la excepción de arriba sino
    en su cadena de ``__cause__``/``__context__``. Por eso se recorre la
    cadena completa y no solo la excepción que se capturó.
    """
    vistos: set[int] = set()
    actual: BaseException | None = exc
    while actual is not None and id(actual) not in vistos:
        vistos.add(id(actual))
        if isinstance(actual, OSError) and actual.errno == errno.ENOSPC:
            return True
        actual = actual.__cause__ or actual.__context__
    return False


def _aviso_de_figura(nombre: str, exc: BaseException) -> FigureWarning | None:
    """Construye el aviso de una figura que no se pudo dibujar.

    Devuelve ``None`` si el aviso no se puede construir (S2.4): la
    telemetría nunca puede tumbar el trabajo.
    """
    try:
        codigo = (
            WarningCode.W_FIGURE_NO_SPACE
            if _es_error_de_espacio(exc)
            else WarningCode.W_FIGURE_RENDER_FAILED
        )
        return FigureWarning(
            code=codigo.value,
            message_key=derive_warning_message_key(codigo),
            # Solo el nombre de la figura: el texto de la excepción puede
            # traer rutas del contenedor y no es traducible (S2.3).
            detail={"figure": nombre},
        )
    except Exception:  # noqa: BLE001 - la telemetría no tumba el job
        logger.warning(
            "No se pudo construir el aviso de la figura '%s'.",
            nombre,
            exc_info=True,
        )
        return None


def _figura_con_respaldo(
    nombre: str,
    dibujar: Callable[[_FittedDiablo, Path], Figure | None],
    fitted: _FittedDiablo,
    ruta: Path,
    *,
    dpi: int,
) -> tuple[Figure | None, FigureWarning | None]:
    """Dibuja una figura sin tumbar el job si falla.

    El job ya tiene resultados válidos: perder una figura es preferible a
    perder el análisis. El motivo del fallo queda en el log del worker y
    el resultado se queda con un aviso que nombra la figura que falta
    (S2.1).

    Devuelve la figura (o ``None`` si falló) y el aviso del fallo (o
    ``None`` si la figura salió bien o si el aviso no se pudo construir).

    NOTA: acá **no** se avisan las figuras que faltan por diseño (el sample
    plot del PCA con menos de dos componentes, el CIM sin variables, el
    círculo y la red del DIABLO con un solo componente): esas ausencias son
    esperadas y un aviso sobre ellas enseña al usuario a ignorar los avisos
    (S1.2.b, diferido a propósito).
    """
    try:
        return dibujar(fitted, ruta, dpi=dpi), None
    except Exception as exc:  # noqa: BLE001 - degradar, no tumbar el job
        logger.warning(
            "No se pudo dibujar la figura '%s': %s. El job sigue sin ella.",
            nombre,
            exc,
            exc_info=True,
        )
        return None, _aviso_de_figura(nombre, exc)


def _nombrar_variables_del_modelo(
    modelo: Any,
    variables: list[str],
    muestras: list[str],
) -> None:
    """Pone los nombres reales de las variables y de las muestras en el modelo.

    El ajuste de la familia PCA de la biblioteca es sobre la matriz: no
    recibe los nombres, asi que quedan posicionales (``V1``, ``X1``) y las
    figuras los muestran asi. El nombre del bloque se lo pone la app.
    """
    nombres = getattr(modelo, "names", None)
    if isinstance(nombres, dict):
        nombres["X"] = list(variables)
        nombres["var"] = list(variables)
        if "sample" in nombres:
            nombres["sample"] = list(muestras)
    for atributo in ("loadings", "variates"):
        datos = getattr(modelo, atributo, None)
        if not isinstance(datos, dict) or "X" not in datos:
            continue
        marco = datos["X"]
        if not hasattr(marco, "index"):
            continue
        if len(marco.index) == len(variables):
            marco.index = list(variables)
        elif len(marco.index) == len(muestras):
            marco.index = list(muestras)


def _fit_spca(
    bloques: list[_LoadedBlock],
    *,
    n_components: int,
    keepX: dict[str, list[int]] | None,
    seed: int | None,
) -> list[_FittedSpca]:
    """Ajusta un sPCA por cada bloque de variables.

    El sPCA de la biblioteca es **Python puro** (no necesita R) y su paridad
    con ``mixOmics::spca`` está medida contra R vivo.

    La importación es local: el proceso de la API nunca carga la biblioteca.
    """
    try:
        from pythomics.tools import spca
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "pythomics_tools_not_available"},
        ) from exc

    feature_blocks = [
        bloque for bloque in bloques if bloque.reference.role == "block"
    ]
    if not feature_blocks:
        raise PythomicsError(
            ErrorCode.E_NOT_NUMERIC,
            detail={"reason": "no_feature_blocks"},
        )

    semilla = _effective_seed(seed)
    ajustados: list[_FittedSpca] = []
    for bloque in feature_blocks:
        if not bloque.numeric_columns:
            raise PythomicsError(
                ErrorCode.E_NOT_NUMERIC,
                detail={"block": bloque.reference.name},
            )

        matriz = bloque.frame[bloque.numeric_columns].astype(float)
        keep_x = _keep_x_por_bloque(
            keepX, bloque.reference.name, n_components
        )
        try:
            modelo = spca(
                matriz.to_numpy(),
                ncomp=n_components,
                keepX=keep_x or None,
            )
            _nombrar_variables_del_modelo(
                modelo,
                list(bloque.numeric_columns),
                [str(muestra) for muestra in bloque.frame.index],
            )
        except Exception as exc:
            logger.exception("El ajuste del sPCA falló.")
            raise PythomicsError(
                ErrorCode.E_ANALYSIS_FAILED,
                detail={
                    "reason": "spca_failed",
                    "block": bloque.reference.name,
                    "message": str(exc),
                },
            ) from exc

        ajustados.append(
            _FittedSpca(
                model=modelo,
                block_name=bloque.reference.name,
                variables=list(bloque.numeric_columns),
                seed=semilla,
                n_components=n_components,
                keep_x=keep_x,
                scale=True,
            )
        )

    return ajustados


def _fit_ipca(
    bloques: list[_LoadedBlock],
    *,
    n_components: int,
    keepX: dict[str, list[int]] | None,
    seed: int | None,
    sparse: bool,
) -> list[_FittedIpca]:
    """Ajusta un iPCA (o su variante sparse) por cada bloque de variables.

    La familia iPCA de la biblioteca es **Python puro** (no necesita R) y es
    **mono-bloque**: no admite ``Y`` ni clases. Por eso el ajuste es uno por
    bloque, el mismo molde que el sPCA, y por eso los dos modelos no piden
    variable de clase.

    La importación es local: el proceso de la API nunca carga la biblioteca.
    """
    try:
        from pythomics.tools import ipca, sipca
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "pythomics_tools_not_available"},
        ) from exc

    feature_blocks = [
        bloque for bloque in bloques if bloque.reference.role == "block"
    ]
    if not feature_blocks:
        raise PythomicsError(
            ErrorCode.E_NOT_NUMERIC,
            detail={"reason": "no_feature_blocks"},
        )

    semilla = _effective_seed(seed)
    ajustados: list[_FittedIpca] = []
    for bloque in feature_blocks:
        if not bloque.numeric_columns:
            raise PythomicsError(
                ErrorCode.E_NOT_NUMERIC,
                detail={"block": bloque.reference.name},
            )

        matriz = bloque.frame[bloque.numeric_columns].astype(float)
        valores = matriz.to_numpy()
        # La biblioteca no admite más componentes que variables: el bloque se
        # ajusta con los componentes que quepan.
        ncomp = min(n_components, valores.shape[0], valores.shape[1])
        keep_x = _keep_x_por_bloque(
            keepX, bloque.reference.name, n_components
        )
        if keep_x:
            keep_x = keep_x[:ncomp]

        try:
            if sparse:
                modelo = sipca(
                    valores,
                    ncomp=ncomp,
                    keepX=keep_x or None,
                )
            else:
                modelo = ipca(valores, ncomp=ncomp)
            _nombrar_variables_del_modelo(
                modelo,
                list(bloque.numeric_columns),
                [str(muestra) for muestra in bloque.frame.index],
            )
        except Exception as exc:
            logger.exception("El ajuste del %s falló.", "siPCA" if sparse else "iPCA")
            raise PythomicsError(
                ErrorCode.E_ANALYSIS_FAILED,
                detail={
                    "reason": "sipca_failed" if sparse else "ipca_failed",
                    "block": bloque.reference.name,
                    "message": str(exc),
                },
            ) from exc

        ajustados.append(
            _FittedIpca(
                model=modelo,
                block_name=bloque.reference.name,
                variables=list(bloque.numeric_columns),
                seed=semilla,
                n_components=ncomp,
                keep_x=keep_x,
                scale=IPCA_SCALE,
                mode=IPCA_MODE,
                fun=IPCA_FUN,
                max_iter=IPCA_MAX_ITER,
                tol=IPCA_TOL,
                sparse=sparse,
            )
        )

    return ajustados


def _resultado_spca(
    ajustados: list[_FittedSpca],
    *,
    n_components: int,
    seed: int | None,
    bloques: list[_LoadedBlock] | None = None,
    paleta_efectiva: dict[str, Any] | None = None,
    dpi: int,
) -> ModelResult:
    """Construye el resultado serializable a partir de los ajustes sPCA."""
    scores: dict[str, list[list[float]]] = {}
    loadings: dict[str, list[VariableLoading]] = {}
    biomarkers: list[Biomarker] = []
    explained_variance_ratio: list[float] | None = None

    for ajuste in ajustados:
        modelo = ajuste.model
        variates = np.asarray(modelo.variates.get("X", []), dtype=float)
        loadings_bloque = np.asarray(modelo.loadings.get("X", []), dtype=float)
        nombres = _nombres_de_variables(modelo, "X") or ajuste.variables

        scores[ajuste.block_name] = variates.tolist()

        variables: list[VariableLoading] = []
        for indice_variable, variable in enumerate(nombres):
            for indice_componente in range(n_components):
                if indice_variable >= loadings_bloque.shape[0]:
                    break
                variables.append(
                    VariableLoading(
                        variable_id=variable,
                        loading=float(
                            loadings_bloque[indice_variable, indice_componente]
                        ),
                        component=indice_componente + 1,
                    )
                )
        loadings[ajuste.block_name] = variables

        if explained_variance_ratio is None:
            explained_variance_ratio = [
                float(valor) for valor in _prop_expl_var(modelo)
            ]

        for indice_componente in range(n_components):
            try:
                seleccion = modelo.select_var(comp=indice_componente + 1)
                seleccionadas = list(seleccion.get("name", []))
            except Exception:  # noqa: BLE001 - sin selección, sin biomarcadores
                seleccionadas = []
            for variable in seleccionadas:
                nombre_variable = str(variable)
                loading = 0.0
                if nombre_variable in nombres:
                    indice_variable = nombres.index(nombre_variable)
                    if indice_variable < loadings_bloque.shape[0]:
                        loading = float(
                            loadings_bloque[indice_variable, indice_componente]
                        )
                biomarkers.append(
                    Biomarker(
                        variable_id=nombre_variable,
                        loading=loading,
                        stability=None,
                        component=indice_componente + 1,
                        block=ajuste.block_name,
                    )
                )

    bloques = bloques or []
    huellas = _data_fingerprint(bloques)
    provenance = Provenance(
        pythomics_version=_pythomics_version(),
        seed=ajustados[0].seed if ajustados else _effective_seed(seed),
        figura_dpi=dpi,
        params={
            "model_type": MODELO_SPCA,
            "estimator": "spca",
            "scale": True,
            "n_components": n_components,
            "keep_x": {ajuste.block_name: ajuste.keep_x for ajuste in ajustados},
            "preprocessing": [],
            "blocks": [ajuste.block_name for ajuste in ajustados],
        },
        preprocessing=[],
        data_files=huellas,
        data_fingerprint=_fingerprint_combinada(huellas),
        palette=paleta_efectiva or {},
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    return ModelResult(
        model_type=MODELO_SPCA,
        blocks=[ajuste.block_name for ajuste in ajustados],
        n_components=n_components,
        explained_variance_ratio=explained_variance_ratio,
        scores=scores,
        loadings=loadings,
        biomarkers=biomarkers,
        figures=[],
        provenance=provenance,
    )


def _prop_expl_var(modelo: Any) -> list[float]:
    """La proporción de varianza por componente, como lista.

    La familia PCA la devuelve como una **Serie de pandas** (indexada por
    PC1/PC2) y la familia PLS como una lista: acá se normaliza.
    """
    valores = getattr(modelo, "prop_expl_var", None)
    if valores is None:
        return []
    if isinstance(valores, dict):
        valores = valores.get("X", [])
    if hasattr(valores, "to_numpy"):
        valores = valores.to_numpy()
    return [float(valor) for valor in valores]


def _curtosis_por_componente(modelo: Any, n_components: int) -> dict[str, float]:
    """La curtosis de cada componente, con los nombres de la app.

    La biblioteca indexa la curtosis con el nombre del componente: ``IPC1``
    en el iPCA y ``IPC 1`` en el siPCA. La app usa ``IPC1`` en los dos
    (convención de R).
    """
    valores = getattr(modelo, "kurtosis", None)
    if valores is None:
        return {}
    if hasattr(valores, "to_numpy"):
        valores = valores.to_numpy()
    lista = [float(valor) for valor in np.asarray(valores).ravel()]
    return {
        f"IPC{indice + 1}": valor
        for indice, valor in enumerate(lista[:n_components])
    }


def _matriz_del_modelo(modelo: Any, atributo: str) -> list[list[float]]:
    """Una matriz del resultado del modelo (la de mezcla o la de desmezcla)."""
    valores = getattr(modelo, atributo, None)
    if valores is None:
        return []
    if hasattr(valores, "to_numpy"):
        valores = valores.to_numpy()
    return [[float(valor) for valor in fila] for fila in np.asarray(valores)]


def _resultado_ipca(
    ajustados: list[_FittedIpca],
    *,
    n_components: int,
    seed: int | None,
    bloques: list[_LoadedBlock] | None = None,
    paleta_efectiva: dict[str, Any] | None = None,
    dpi: int,
) -> ModelResult:
    """Construye el resultado serializable a partir de los ajustes iPCA.

    La familia iPCA expone tres cosas que el PCA no: la **curtosis** de cada
    componente (que es lo que la hace independiente) y las matrices de
    **mezcla** y **desmezcla**. Las tres son del bloque con el que se ajustó
    (como la varianza explicada: el resultado expone las del primero).
    """
    scores: dict[str, list[list[float]]] = {}
    loadings: dict[str, list[VariableLoading]] = {}
    biomarkers: list[Biomarker] = []
    explained_variance_ratio: list[float] | None = None

    for ajuste in ajustados:
        modelo = ajuste.model
        variates = np.asarray(modelo.variates.get("X", []), dtype=float)
        loadings_bloque = np.asarray(modelo.loadings.get("X", []), dtype=float)
        nombres = _nombres_de_variables(modelo, "X") or ajuste.variables

        scores[ajuste.block_name] = variates.tolist()

        variables: list[VariableLoading] = []
        for indice_variable, variable in enumerate(nombres):
            for indice_componente in range(ajuste.n_components):
                if indice_variable >= loadings_bloque.shape[0]:
                    break
                variables.append(
                    VariableLoading(
                        variable_id=variable,
                        loading=float(
                            loadings_bloque[indice_variable, indice_componente]
                        ),
                        component=indice_componente + 1,
                    )
                )
        loadings[ajuste.block_name] = variables

        if explained_variance_ratio is None:
            explained_variance_ratio = [
                float(valor) for valor in _prop_expl_var(modelo)
            ]

        if not ajuste.sparse:
            continue

        # El siPCA elige las variables con un umbral blando: las que quedan
        # con loading distinto de cero son las seleccionadas. El iPCA no
        # selecciona variables, así que no trae biomarcadores.
        for indice_componente in range(ajuste.n_components):
            for indice_variable, variable in enumerate(nombres):
                if indice_variable >= loadings_bloque.shape[0]:
                    break
                loading = float(
                    loadings_bloque[indice_variable, indice_componente]
                )
                if loading == 0.0:
                    continue
                biomarkers.append(
                    Biomarker(
                        variable_id=variable,
                        loading=loading,
                        stability=None,
                        component=indice_componente + 1,
                        block=ajuste.block_name,
                    )
                )

    primero = ajustados[0] if ajustados else None
    kurtosis = (
        _curtosis_por_componente(primero.model, primero.n_components)
        if primero is not None
        else {}
    )
    mixing = _matriz_del_modelo(primero.model, "mixing") if primero else []
    unmixing = _matriz_del_modelo(primero.model, "unmixing") if primero else []

    sparse = bool(primero.sparse) if primero is not None else False
    nombre_modelo = MODELO_SIPCA if sparse else MODELO_IPCA

    bloques = bloques or []
    huellas = _data_fingerprint(bloques)
    params: dict[str, Any] = {
        "model_type": nombre_modelo,
        "estimator": "sipca" if sparse else "ipca",
        "n_components": n_components,
        "mode": IPCA_MODE,
        "fun": IPCA_FUN,
        "scale": IPCA_SCALE,
        "max_iter": IPCA_MAX_ITER,
        "tol": IPCA_TOL,
        "preprocessing": [],
        "blocks": [ajuste.block_name for ajuste in ajustados],
    }
    if sparse:
        params["keep_x"] = {
            ajuste.block_name: ajuste.keep_x for ajuste in ajustados
        }

    provenance = Provenance(
        pythomics_version=_pythomics_version(),
        seed=primero.seed if primero is not None else _effective_seed(seed),
        figura_dpi=dpi,
        params=params,
        preprocessing=[],
        data_files=huellas,
        data_fingerprint=_fingerprint_combinada(huellas),
        palette=paleta_efectiva or {},
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    return ModelResult(
        model_type=nombre_modelo,
        blocks=[ajuste.block_name for ajuste in ajustados],
        n_components=n_components,
        explained_variance_ratio=explained_variance_ratio,
        scores=scores,
        loadings=loadings,
        biomarkers=biomarkers,
        kurtosis=kurtosis,
        mixing=mixing,
        unmixing=unmixing,
        figures=[],
        provenance=provenance,
    )


def _matriz_con_ids(bloque: _LoadedBlock) -> pd.DataFrame:
    """La matriz numérica del bloque, con los ids de muestra en el índice.

    La biblioteca toma del DataFrame los nombres de las columnas y los ids
    de las muestras del índice: sin el índice puesto, los variates salen
    sin nombre y las figuras no pueden rotular las muestras.
    """
    indexado = bloque.frame.set_index(bloque.id_column, drop=False)
    return indexado[bloque.numeric_columns].astype(float)


def _fit_rcc(
    bloques: list[_LoadedBlock],
    *,
    n_components: int,
    x_block: str,
    y_block: str,
    method: str,
    lambda1: float,
    lambda2: float,
    seed: int | None,
) -> _FittedRcc:
    """Ajusta el RCC entre dos bloques de variables.

    El ajuste es **uno solo**: el RCC relaciona X contra Y (a diferencia del
    sPCA y el iPCA, que ajustan uno por bloque).

    La importación es local: el proceso de la API nunca carga la librería.
    """
    try:
        from pythomics.models import rcc
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "pythomics_models_not_available"},
        ) from exc

    por_nombre = {bloque.reference.name: bloque for bloque in bloques}
    bloque_x = por_nombre.get(x_block)
    bloque_y = por_nombre.get(y_block)

    if bloque_x is None or bloque_y is None:
        raise PythomicsError(
            ErrorCode.E_RCC_BLOCKS_INVALID,
            detail={
                "reason": "rcc_unknown_block",
                "block": x_block if bloque_x is None else y_block,
                "x_block": x_block,
                "y_block": y_block,
            },
        )

    if x_block == y_block:
        raise PythomicsError(
            ErrorCode.E_RCC_BLOCKS_INVALID,
            detail={
                "reason": "rcc_same_block",
                "x_block": x_block,
                "y_block": y_block,
            },
        )

    for bloque in (bloque_x, bloque_y):
        if not bloque.numeric_columns:
            raise PythomicsError(
                ErrorCode.E_NOT_NUMERIC,
                detail={"block": bloque.reference.name},
            )

    datos_x = _matriz_con_ids(bloque_x)
    datos_y = _matriz_con_ids(bloque_y)

    # La biblioteca no admite más componentes que variables: el ajuste se
    # hace con los que quepan.
    ncomp = min(n_components, datos_x.shape[1], datos_y.shape[1])

    try:
        modelo = rcc(
            datos_x,
            datos_y,
            ncomp=ncomp,
            method=method,
            lambda1=lambda1,
            lambda2=lambda2,
        )
    except Exception as exc:
        logger.exception("El ajuste del RCC falló.")
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={
                "reason": "rcc_failed",
                "x_block": x_block,
                "y_block": y_block,
                "message": str(exc),
            },
        ) from exc

    return _FittedRcc(
        model=modelo,
        x_block=x_block,
        y_block=y_block,
        x_variables=list(bloque_x.numeric_columns),
        y_variables=list(bloque_y.numeric_columns),
        seed=_effective_seed(seed),
        n_components=ncomp,
        method=method,
        lambda1=float(modelo.lambda1),
        lambda2=float(modelo.lambda2),
    )


def _resultado_rcc(
    ajuste: _FittedRcc,
    *,
    bloques: list[_LoadedBlock] | None = None,
    paleta_efectiva: dict[str, Any] | None = None,
    dpi: int,
) -> ModelResult:
    """Construye el resultado serializable a partir del ajuste del RCC.

    El RCC expone las claves de siempre y dos cosas propias: las
    **correlaciones canónicas** (una por componente) y los scores y
    loadings **por bloque**, con los dos nombres de bloque.

    La varianza explicada es la del **bloque X**: el RCC tiene una por
    bloque y el resultado expone una sola.
    """
    modelo = ajuste.model
    variates_x = np.asarray(modelo.variates_x, dtype=float)
    variates_y = np.asarray(modelo.variates_y, dtype=float)
    loadings_x = np.asarray(modelo.xcoef, dtype=float)
    loadings_y = np.asarray(modelo.ycoef, dtype=float)

    scores: dict[str, list[list[float]]] = {
        ajuste.x_block: variates_x.tolist(),
        ajuste.y_block: variates_y.tolist(),
    }

    loadings: dict[str, list[VariableLoading]] = {}
    biomarkers: list[Biomarker] = []

    for bloque, nombres, matriz in (
        (ajuste.x_block, ajuste.x_variables, loadings_x),
        (ajuste.y_block, ajuste.y_variables, loadings_y),
    ):
        variables: list[VariableLoading] = []
        for indice_variable, variable in enumerate(nombres):
            for indice_componente in range(ajuste.n_components):
                if indice_variable >= matriz.shape[0]:
                    break
                variables.append(
                    VariableLoading(
                        variable_id=variable,
                        loading=float(
                            matriz[indice_variable, indice_componente]
                        ),
                        component=indice_componente + 1,
                    )
                )
        loadings[bloque] = variables

        # El RCC no selecciona variables (no hay keepX): los biomarcadores
        # son las variables de mayor |loading| de cada bloque.
        for indice_componente in range(ajuste.n_components):
            pesos = np.abs(matriz[:, indice_componente])
            orden = np.argsort(pesos)[::-1][:BIOMARCADORES_RCC_POR_COMPONENTE]
            for indice_variable in orden:
                biomarkers.append(
                    Biomarker(
                        variable_id=nombres[indice_variable],
                        loading=float(
                            matriz[indice_variable, indice_componente]
                        ),
                        stability=None,
                        component=indice_componente + 1,
                        block=bloque,
                    )
                )

    canonical_correlations = [
        float(valor)
        for valor in np.asarray(modelo.cor, dtype=float)[: ajuste.n_components]
    ]

    bloques = bloques or []
    huellas = _data_fingerprint(bloques)
    params: dict[str, Any] = {
        "model_type": MODELO_RCC,
        "estimator": "rcc",
        "method": ajuste.method,
        "lambda1": ajuste.lambda1,
        "lambda2": ajuste.lambda2,
        "n_components": ajuste.n_components,
        "blocks": [ajuste.x_block, ajuste.y_block],
        "x_block": ajuste.x_block,
        "y_block": ajuste.y_block,
        "preprocessing": [],
    }

    provenance = Provenance(
        pythomics_version=_pythomics_version(),
        seed=ajuste.seed,
        figura_dpi=dpi,
        params=params,
        preprocessing=[],
        data_files=huellas,
        data_fingerprint=_fingerprint_combinada(huellas),
        palette=paleta_efectiva or {},
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    return ModelResult(
        model_type=MODELO_RCC,
        blocks=[ajuste.x_block, ajuste.y_block],
        n_components=ajuste.n_components,
        explained_variance_ratio=[float(v) for v in _prop_expl_var(modelo)],
        scores=scores,
        loadings=loadings,
        biomarkers=biomarkers,
        canonical_correlations=canonical_correlations,
        figures=[],
        provenance=provenance,
    )


def _resultado_splsda(
    fitted: _FittedSplsda,
    *,
    n_components: int,
    seed: int | None,
    bloques: list[_LoadedBlock] | None = None,
    target: TargetSpec | None = None,
    paleta_efectiva: dict[str, Any] | None = None,
    dpi: int,
) -> ModelResult:
    """Construye el resultado serializable del sPLS-DA.

    Mapea el ``PLSResult`` de la biblioteca a las claves que la app ya lee:
    ``scores``, ``loadings``, ``biomarkers`` y ``explained_variance_ratio``.
    No se agrega ninguna clave nueva al contrato del resultado.
    """
    modelo = fitted.model
    variates = np.asarray(modelo.variates.get("X", []), dtype=float)
    loadings = np.asarray(modelo.loadings.get("X", []), dtype=float)
    nombres = [
        str(variable)
        for variable in (modelo.names.get("colnames") or {}).get("X", [])
    ]
    prop_expl_var = (modelo.prop_expl_var or {}).get("X")

    scores: dict[str, list[list[float]]] = {fitted.block_name: variates.tolist()}

    variables: list[VariableLoading] = []
    for indice_variable, variable in enumerate(nombres):
        for indice_componente in range(n_components):
            if indice_variable >= loadings.shape[0]:
                break
            variables.append(
                VariableLoading(
                    variable_id=variable,
                    loading=float(loadings[indice_variable, indice_componente]),
                    component=indice_componente + 1,
                )
            )
    loadings_por_bloque = {fitted.block_name: variables}

    explained_variance_ratio: list[float] | None = None
    if prop_expl_var is not None:
        explained_variance_ratio = [float(valor) for valor in prop_expl_var]

    biomarkers: list[Biomarker] = []
    for indice_componente in range(n_components):
        try:
            seleccion = modelo.select_var(comp=indice_componente + 1)
            seleccionadas = list(seleccion.get("name", []))
        except Exception:  # noqa: BLE001 - sin selección, sin biomarcadores
            seleccionadas = []
        for variable in seleccionadas:
            nombre_variable = str(variable)
            loading = 0.0
            if nombre_variable in nombres:
                indice_variable = nombres.index(nombre_variable)
                if indice_variable < loadings.shape[0]:
                    loading = float(loadings[indice_variable, indice_componente])
            biomarkers.append(
                Biomarker(
                    variable_id=nombre_variable,
                    loading=loading,
                    stability=None,
                    component=indice_componente + 1,
                    block=fitted.block_name,
                )
            )

    bloques = bloques or []
    huellas = _data_fingerprint(bloques)
    provenance = Provenance(
        pythomics_version=_pythomics_version(),
        seed=fitted.seed,
        figura_dpi=dpi,
        params={
            "model_type": MODELO_SPLSDA,
            "estimator": "splsda",
            "scale": fitted.scale,
            "n_components": n_components,
            "keep_x": fitted.keep_x,
            "preprocessing": [],
            "blocks": [fitted.block_name],
            "classes": fitted.classes,
            "target": (
                {"block": target.block, "column": target.column}
                if target is not None
                else None
            ),
        },
        preprocessing=[],
        data_files=huellas,
        data_fingerprint=_fingerprint_combinada(huellas),
        palette=paleta_efectiva or {},
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    return ModelResult(
        model_type=MODELO_SPLSDA,
        blocks=[fitted.block_name],
        n_components=n_components,
        explained_variance_ratio=explained_variance_ratio,
        scores=scores,
        loadings=loadings_por_bloque,
        biomarkers=biomarkers,
        figures=[],
        provenance=provenance,
    )


def _figura_sample_variates(
    modelo: Any,
    ruta: Path,
    *,
    dpi: int,
    metadata: pd.DataFrame | None = None,
    hue: str | None = None,
    colores_clase: list[str] | None = None,
) -> Figure:
    """Dibuja el sample plot: las muestras en el plano de los dos componentes.

    Es el plot de Individuos de mixOmics, que la biblioteca dibuja con la API
    genérica (``plot_indiv``), la misma que usan los resultados de la familia
    PLS y los de la familia PCA.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_indiv
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    kwargs: dict[str, Any] = {"comp": (1, 2)}
    if hue and metadata is not None and hue in metadata.columns:
        # El plot quiere la etiqueta **por muestra**, no la lista de clases:
        # una son 63, la otra son 4.
        kwargs["group"] = [str(valor) for valor in metadata[hue].tolist()]
    if colores_clase:
        # El plot espera una **secuencia** de colores, en el orden de las
        # clases: un dict haría que `list(colors)` devuelva los nombres de
        # las clases y matplotlib los tomaría por colores.
        kwargs["colors"] = list(colores_clase)
    figura, _ = plot_indiv(modelo, **kwargs)

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="pca",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


#: Cuántas variables entran en el loading plot.
TOP_LOADINGS = 20


def _loadings_de_bloque(modelo: Any, bloque: str) -> tuple[np.ndarray, list[str]]:
    """Los loadings de un bloque y los nombres de sus variables.

    La familia PCA los devuelve como un DataFrame (los nombres en el índice) y
    la familia PLS como un array (los nombres aparte): acá se normaliza.
    """
    datos = getattr(modelo, "loadings", {}).get(bloque)
    if datos is None:
        return np.array([]), []
    if hasattr(datos, "index"):
        nombres = [str(valor) for valor in datos.index]
        return np.asarray(datos.to_numpy(), dtype=float), nombres
    return (
        np.asarray(datos, dtype=float),
        _nombres_de_variables(modelo, bloque),
    )


def _figura_loadings(
    modelo: Any,
    bloque: str,
    ruta: Path,
    *,
    dpi: int,
) -> Figure:
    """Dibuja el loading plot: el peso de las variables.

    El plot es **propio de la app** y no el de la biblioteca: el de
    ``plot_loadings`` dibuja un scatter (componente 1, componente 2) con la
    etiqueta de cada variable, y con un análisis real queda ilegible (las
    etiquetas se pisan y el segundo componente aplasta el eje). Acá se hace un
    gráfico de barras horizontales con las variables más pesadas, que es lo
    que el investigador necesita leer.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "matplotlib_not_available"},
        ) from exc

    loadings, nombres = _loadings_de_bloque(modelo, "X")
    if loadings.size == 0 or not nombres:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "spca_without_loadings"},
        )

    pesos = np.abs(loadings[:, 0])
    orden = np.argsort(pesos)[::-1][:TOP_LOADINGS]
    etiquetas = [nombres[indice] for indice in orden]
    valores = [float(pesos[indice]) for indice in orden]

    figura, ejes = plt.subplots(figsize=(8, max(4, 0.25 * len(etiquetas))))
    ejes.barh(range(len(etiquetas)), valores, color="#4A6FA5")
    ejes.set_yticks(range(len(etiquetas)))
    ejes.set_yticklabels(etiquetas, fontsize=8)
    ejes.invert_yaxis()
    ejes.set_xlabel(f"|loading| · {bloque} · componente 1", fontsize=9)
    ejes.set_title("loadings", fontsize=11)
    ejes.spines[["top", "right"]].set_visible(False)
    figura.tight_layout()

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="biomarkers",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _figura_variables(modelo: Any, ruta: Path, *, dpi: int) -> Figure:
    """Dibuja el círculo de correlaciones de las variables (el ``plotVar``).

    Va **sin los nombres** a propósito: el círculo muestra la estructura
    (qué variables se mueven juntas) y con muchas variables los nombres se
    pisan y tapan los puntos. Los nombres, con sus pesos, están en el loading
    plot, que es la figura complementaria.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_var
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    figura, _ = plot_var(modelo, comp=(1, 2), var_names=False)
    # La biblioteca titula el eje con el nombre del bloque ("X"); el título
    # del modelo dice más.
    for eje in figura.axes:
        eje.set_title("variables")

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="variables",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _figura_rcc_loadings(
    modelo: Any,
    clave: str,
    bloque: str,
    ruta: Path,
    *,
    dpi: int,
) -> Figure:
    """El loading plot de un bloque del RCC.

    Es el mismo gráfico de barras propio de la app (no el
    ``plot_loadings`` de la biblioteca): las variables más pesadas del
    bloque, con el nombre del bloque en el rótulo.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "matplotlib_not_available"},
        ) from exc

    loadings, nombres = _loadings_de_bloque(modelo, clave)
    if loadings.size == 0 or not nombres:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "rcc_without_loadings", "block": bloque},
        )

    pesos = np.abs(loadings[:, 0])
    orden = np.argsort(pesos)[::-1][:TOP_LOADINGS]
    etiquetas = [nombres[indice] for indice in orden]
    valores = [float(pesos[indice]) for indice in orden]

    figura, ejes = plt.subplots(figsize=(8, max(4, 0.25 * len(etiquetas))))
    ejes.barh(range(len(etiquetas)), valores, color="#4A6FA5")
    ejes.set_yticks(range(len(etiquetas)))
    ejes.set_yticklabels(etiquetas, fontsize=8)
    ejes.invert_yaxis()
    ejes.set_xlabel(f"|loading| · {bloque} · componente 1", fontsize=9)
    ejes.set_title("loadings", fontsize=11)
    ejes.spines[["top", "right"]].set_visible(False)
    figura.tight_layout()

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="biomarkers",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _figura_rcc_correlaciones(modelo: Any, ruta: Path, *, dpi: int) -> Figure:
    """El barplot de las correlaciones canónicas.

    Es la figura que hace legible un rCCA: una barra por componente, con
    la correlación canónica de ese componente.

    La biblioteca dibuja **todas** las correlaciones que calcula (min(p, q));
    acá se muestran solo las de los componentes ajustados.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "matplotlib_not_available"},
        ) from exc

    correlaciones = np.asarray(modelo.cor, dtype=float)
    ajustadas = replace(modelo, cor=correlaciones[: int(modelo.ncomp)])

    figura, ejes = ajustadas.plot(type="barplot")
    ejes.set_title("canonical correlations", fontsize=11)

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="correlations",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _figura_rcc_arrow(
    modelo: Any,
    ruta: Path,
    *,
    dpi: int,
    metadata: pd.DataFrame | None = None,
    hue: str | None = None,
    colores_clase: list[str] | None = None,
) -> Figure:
    """El arrow plot: las variantes de X y las de Y, muestra por muestra.

    Es la figura propia del rCCA: cada muestra es un punto en el plano de
    X y otro en el de Y, unidos por una flecha.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt

        from pythomics.visualizations import plot_arrow
    except ImportError as exc:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "visualizations_not_available"},
        ) from exc

    kwargs: dict[str, Any] = {"comp": (1, 2), "ind_names": False}
    if hue and metadata is not None and hue in metadata.columns:
        kwargs["group"] = [str(valor) for valor in metadata[hue].tolist()]
    if colores_clase:
        kwargs["colors"] = list(colores_clase)

    figura, _ = plot_arrow(modelo, **kwargs)

    try:
        _guardar_figura(figura, ruta, dpi)
    finally:
        plt.close(figura)

    dimensiones = _dimensiones_png(ruta)

    return Figure(
        kind="arrow",
        path=ruta.name,
        name=ruta.stem,
        mime="image/png",
        width=dimensiones[0] if dimensiones else None,
        height=dimensiones[1] if dimensiones else None,
    )


def _build_rcc_figures(
    ajuste: _FittedRcc,
    directorio: Path,
    *,
    dpi: int,
    metadata: pd.DataFrame | None = None,
    hue: str | None = None,
    colores_clase: list[str] | None = None,
) -> tuple[list[Figure], list[FigureWarning]]:
    """Genera las figuras del RCC.

    Son cinco: el **sample plot** (los dos paneles, X e Y), el **círculo de
    variables** (los dos paneles), el **loading plot de cada bloque**, el
    **barplot de las correlaciones canónicas** y el **arrow plot** entre las
    variantes de X y las de Y.

    Ninguna figura puede tumbar el job: si una falla, queda aviso en el log
    y el trabajo sigue con las demás.
    """
    modelo = ajuste.model
    etiqueta_x = _slug_bloque(ajuste.x_block)
    etiqueta_y = _slug_bloque(ajuste.y_block)

    dibujadores: tuple[tuple[str, Callable[[Path], Figure]], ...] = (
        (
            NOMBRE_FIGURA_SCORES,
            lambda r: _figura_sample_variates(
                modelo,
                r,
                dpi=dpi,
                metadata=metadata,
                hue=hue,
                colores_clase=colores_clase,
            ),
        ),
        (
            NOMBRE_FIGURA_VARIABLES,
            lambda r: _figura_variables(modelo, r, dpi=dpi),
        ),
        (
            f"{NOMBRE_FIGURA_BIOMARKERS}_{etiqueta_x}",
            lambda r: _figura_rcc_loadings(
                modelo, "X", ajuste.x_block, r, dpi=dpi
            ),
        ),
        (
            f"{NOMBRE_FIGURA_BIOMARKERS}_{etiqueta_y}",
            lambda r: _figura_rcc_loadings(
                modelo, "Y", ajuste.y_block, r, dpi=dpi
            ),
        ),
        (
            NOMBRE_FIGURA_CORRELATIONS,
            lambda r: _figura_rcc_correlaciones(modelo, r, dpi=dpi),
        ),
        (
            NOMBRE_FIGURA_ARROW,
            lambda r: _figura_rcc_arrow(
                modelo,
                r,
                dpi=dpi,
                metadata=metadata,
                hue=hue,
                colores_clase=colores_clase,
            ),
        ),
    )

    figuras: list[Figure] = []
    avisos: list[FigureWarning] = []

    for nombre, dibujar in dibujadores:
        figura, aviso = _figura_rcc_con_respaldo(
            nombre, dibujar, directorio / f"{nombre}.png"
        )
        if figura is not None:
            figuras.append(figura)
        if aviso is not None:
            avisos.append(aviso)

    return figuras, avisos


def _figura_rcc_con_respaldo(
    nombre: str,
    dibujar: Callable[[Path], Figure],
    ruta: Path,
) -> tuple[Figure | None, FigureWarning | None]:
    """Dibuja una figura del RCC sin tumbar el job si falla."""
    try:
        return dibujar(ruta), None
    except Exception as exc:  # noqa: BLE001 - degradar, no tumbar el job
        logger.warning(
            "No se pudo dibujar la figura '%s' del RCC: %s. El job sigue sin ella.",
            nombre,
            exc,
            exc_info=True,
        )
        return None, _aviso_de_figura(nombre, exc)


def _build_spca_figures(
    ajustados: list[_FittedSpca],
    directorio: Path,
    *,
    dpi: int,
    metadata: pd.DataFrame | None = None,
    hue: str | None = None,
    colores_clase: list[str] | None = None,
) -> tuple[list[Figure], list[FigureWarning]]:
    """Genera las figuras del sPCA.

    El sPCA se ajusta **una vez por bloque** (como el PCA que la app ya
    tenía), así que cada bloque tiene sus propias figuras: el sample plot,
    el loading plot y el círculo de correlaciones. Mostrar solo el primer
    bloque dejaría las variables de los demás sin aparecer en ninguna figura.

    Ninguna figura puede tumbar el job: si una falla, queda aviso en el log y
    el trabajo sigue con las demás.
    """
    figuras: list[Figure] = []
    avisos: list[FigureWarning] = []

    for ajuste in ajustados:
        etiqueta = ajuste.block_name.rsplit(".", 1)[0]

        dibujadores: tuple[tuple[str, Callable[[_FittedSpca, Path], Figure | None]], ...] = (
            (
                f"{NOMBRE_FIGURA_SCORES}_{etiqueta}",
                lambda f, r: _figura_sample_variates(
                    f.model,
                    r,
                    dpi=dpi,
                    metadata=metadata,
                    hue=hue,
                    colores_clase=colores_clase,
                ),
            ),
            (
                f"{NOMBRE_FIGURA_BIOMARKERS}_{etiqueta}",
                lambda f, r: _figura_loadings(f.model, f.block_name, r, dpi=dpi),
            ),
            (
                f"{NOMBRE_FIGURA_VARIABLES}_{etiqueta}",
                lambda f, r: _figura_variables(f.model, r, dpi=dpi),
            ),
        )

        for nombre, dibujar in dibujadores:
            figura, aviso = _figura_spca_con_respaldo(
                nombre,
                dibujar,
                ajuste,
                directorio / f"{nombre}.png",
            )
            if figura is not None:
                figuras.append(figura)
            if aviso is not None:
                avisos.append(aviso)

    return figuras, avisos


def _figura_spca_con_respaldo(
    nombre: str,
    dibujar: Callable[[_FittedSpca, Path], Figure | None],
    ajuste: _FittedSpca,
    ruta: Path,
) -> tuple[Figure | None, FigureWarning | None]:
    """Dibuja una figura del sPCA sin tumbar el job si falla."""
    try:
        return dibujar(ajuste, ruta), None
    except Exception as exc:  # noqa: BLE001 - degradar, no tumbar el job
        logger.warning(
            "No se pudo dibujar la figura '%s' del sPCA: %s. El job sigue sin ella.",
            nombre,
            exc,
            exc_info=True,
        )
        return None, _aviso_de_figura(nombre, exc)


def _build_ipca_figures(
    ajustados: list[_FittedIpca],
    directorio: Path,
    *,
    dpi: int,
    metadata: pd.DataFrame | None = None,
    hue: str | None = None,
    colores_clase: list[str] | None = None,
) -> tuple[list[Figure], list[FigureWarning]]:
    """Genera las figuras de la familia iPCA.

    Igual que el sPCA, el ajuste es **una vez por bloque**: cada bloque tiene
    su sample plot, su loading plot y su círculo de variables. Mostrar solo
    el primer bloque dejaría a los demás sin ninguna figura.

    Ninguna figura puede tumbar el job: si una falla, queda aviso en el log y
    el trabajo sigue con las demás.
    """
    figuras: list[Figure] = []
    avisos: list[FigureWarning] = []

    for ajuste in ajustados:
        etiqueta = ajuste.block_name.rsplit(".", 1)[0]

        dibujadores: tuple[tuple[str, Callable[[_FittedIpca, Path], Figure | None]], ...] = (
            (
                f"{NOMBRE_FIGURA_SCORES}_{etiqueta}",
                lambda f, r: _figura_sample_variates(
                    f.model,
                    r,
                    dpi=dpi,
                    metadata=metadata,
                    hue=hue,
                    colores_clase=colores_clase,
                ),
            ),
            (
                f"{NOMBRE_FIGURA_BIOMARKERS}_{etiqueta}",
                lambda f, r: _figura_loadings(f.model, f.block_name, r, dpi=dpi),
            ),
            (
                f"{NOMBRE_FIGURA_VARIABLES}_{etiqueta}",
                lambda f, r: _figura_variables(f.model, r, dpi=dpi),
            ),
        )

        for nombre, dibujar in dibujadores:
            figura, aviso = _figura_ipca_con_respaldo(
                nombre,
                dibujar,
                ajuste,
                directorio / f"{nombre}.png",
            )
            if figura is not None:
                figuras.append(figura)
            if aviso is not None:
                avisos.append(aviso)

    return figuras, avisos


def _figura_ipca_con_respaldo(
    nombre: str,
    dibujar: Callable[[_FittedIpca, Path], Figure | None],
    ajuste: _FittedIpca,
    ruta: Path,
) -> tuple[Figure | None, FigureWarning | None]:
    """Dibuja una figura de la familia iPCA sin tumbar el job si falla."""
    try:
        return dibujar(ajuste, ruta), None
    except Exception as exc:  # noqa: BLE001 - degradar, no tumbar el job
        logger.warning(
            "No se pudo dibujar la figura '%s' del iPCA: %s. El job sigue sin ella.",
            nombre,
            exc,
            exc_info=True,
        )
        return None, _aviso_de_figura(nombre, exc)


def _build_splsda_figures(
    fitted: _FittedSplsda,
    directorio: Path,
    *,
    dpi: int,
    metadata: pd.DataFrame | None = None,
    hue: str | None = None,
    colores_clase: list[str] | None = None,
) -> tuple[list[Figure], list[FigureWarning]]:
    """Genera las figuras del sPLS-DA: el sample plot y el loading plot.

    Ninguna figura puede tumbar el job: si una falla, queda aviso en el log y
    el trabajo sigue con las demás.
    """
    dibujadores: tuple[tuple[str, Callable[[_FittedSplsda, Path], Figure | None]], ...] = ()
    if fitted.n_components >= 2:
        dibujadores = dibujadores + (
            (
                NOMBRE_FIGURA_SCORES,
                lambda f, r: _figura_sample_variates(
                    f.model,
                    r,
                    dpi=dpi,
                    metadata=metadata,
                    hue=hue,
                    colores_clase=colores_clase,
                ),
            ),
        )
    dibujadores = dibujadores + (
        (
            NOMBRE_FIGURA_BIOMARKERS,
            lambda f, r: _figura_loadings(f.model, f.block_name, r, dpi=dpi),
        ),
    )
    if fitted.n_components >= 2:
        dibujadores = dibujadores + (
            (
                NOMBRE_FIGURA_VARIABLES,
                lambda f, r: _figura_variables(f.model, r, dpi=dpi),
            ),
        )

    figuras: list[Figure] = []
    avisos: list[FigureWarning] = []
    for nombre, dibujar in dibujadores:
        figura, aviso = _figura_splsda_con_respaldo(
            nombre,
            dibujar,
            fitted,
            directorio / f"{nombre}.png",
        )
        if figura is not None:
            figuras.append(figura)
        if aviso is not None:
            avisos.append(aviso)

    return figuras, avisos


def _figura_splsda_con_respaldo(
    nombre: str,
    dibujar: Callable[[_FittedSplsda, Path], Figure | None],
    fitted: _FittedSplsda,
    ruta: Path,
) -> tuple[Figure | None, FigureWarning | None]:
    """Dibuja una figura del sPLS-DA sin tumbar el job si falla."""
    try:
        return dibujar(fitted, ruta), None
    except Exception as exc:  # noqa: BLE001 - degradar, no tumbar el job
        logger.warning(
            "No se pudo dibujar la figura '%s' del sPLS-DA: %s. El job sigue sin ella.",
            nombre,
            exc,
            exc_info=True,
        )
        return None, _aviso_de_figura(nombre, exc)


def _build_diablo_figures(
    fitted: _FittedDiablo,
    directorio: Path,
    *,
    dpi: int,
) -> tuple[list[Figure], list[FigureWarning]]:
    """Genera las figuras del DIABLO y las deja en el directorio del job.

    Son cuatro: el **loading plot** (las variables con mayor |loading| por
    bloque), el **heatmap clusterizado** (las muestras agrupadas por
    jerarquía, con las variables más importantes de cada bloque), la **red
    de relevancia** (qué variables de un bloque se relacionan con las de
    otro) y el **círculo de correlaciones** (la relación entre las
    variables seleccionadas de cada bloque).

    Ninguna figura puede tumbar el job: si una falla (falta una
    dependencia, R devuelve un error, se queda sin memoria), se deja
    aviso en el log y el trabajo sigue con las demás. El heatmap, la red y
    el círculo además pueden faltar sin error: cuando el modelo no tiene
    datos para dibujarlos o cuando hay un solo componente (el círculo y la
    red son bidimensionales).

    Devuelve las figuras que salieron y los avisos de las que no (S2.1):
    el aviso nombra la figura y el job sigue completo.
    """
    if not fitted.blocks:
        return [], []

    dibujadores = (
        (NOMBRE_FIGURA_BIOMARKERS, _figura_biomarkers),
        (NOMBRE_FIGURA_HEATMAP, _figura_heatmap),
        (NOMBRE_FIGURA_NETWORK, _figura_network),
        (NOMBRE_FIGURA_CIRCOS, _figura_circos),
    )

    figuras: list[Figure] = []
    avisos: list[FigureWarning] = []
    for nombre, dibujar in dibujadores:
        figura, aviso = _figura_con_respaldo(
            nombre,
            dibujar,
            fitted,
            directorio / f"{nombre}.png",
            dpi=dpi,
        )
        if figura is not None:
            figuras.append(figura)
        if aviso is not None:
            avisos.append(aviso)

    return figuras, avisos


def _build_result(
    fitted: list[_FittedModel],
    *,
    n_components: int,
    seed: int | None,
    bloques: list[_LoadedBlock] | None = None,
    target: TargetSpec | None = None,
    paleta_efectiva: dict[str, Any] | None = None,
    dpi: int,
) -> ModelResult:
    """Construye el resultado serializable a partir de los ajustes PCA."""
    scores: dict[str, list[list[float]]] = {}
    loadings: dict[str, list[VariableLoading]] = {}
    explained_variance_ratio: list[float] | None = None

    for model in fitted:
        transformed = model.estimator.transform(model.matrix.to_numpy())
        scores[model.block_name] = transformed.tolist()

        variables: list[VariableLoading] = []
        for variable_index, variable in enumerate(model.variables):
            for component_index in range(n_components):
                variables.append(
                    VariableLoading(
                        variable_id=variable,
                        loading=float(
                            model.estimator.loadings_[
                                variable_index,
                                component_index,
                            ]
                        ),
                        component=component_index + 1,
                    )
                )
        loadings[model.block_name] = variables

        if explained_variance_ratio is None:
            explained_variance_ratio = [
                float(value)
                for value in model.estimator.explained_variance_ratio_
            ]

    effective_seed = _effective_seed(seed)
    bloques = bloques or []
    huellas = _data_fingerprint(bloques)
    provenance = Provenance(
        pythomics_version=_pythomics_version(),
        seed=effective_seed,
        figura_dpi=dpi,
        params={
            "model_type": "PCA",
            "estimator": "NipalsPCA",
            "center": True,
            "scale": False,
            "n_components": n_components,
            "preprocessing": [],
            "blocks": [model.block_name for model in fitted],
            "target": (
                {"block": target.block, "column": target.column}
                if target is not None
                else None
            ),
        },
        preprocessing=[],
        data_files=huellas,
        data_fingerprint=_fingerprint_combinada(huellas),
        palette=paleta_efectiva or {},
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    return ModelResult(
        model_type="PCA",
        blocks=[model.block_name for model in fitted],
        n_components=n_components,
        explained_variance_ratio=explained_variance_ratio,
        scores=scores,
        loadings=loadings,
        figures=[],
        provenance=provenance,
    )


def run_job(spec: JobSpec) -> None:
    """Ejecuta el trabajo descrito por la especificación."""
    progress_path = Path(spec.paths.progress)
    result_path = Path(spec.paths.result)

    # La resolución de las figuras se resuelve **una sola vez por corrida**:
    # si el valor del entorno no sirve, el aviso sale una vez (no una vez
    # por figura) y todas las figuras de la corrida salen con la misma
    # resolución (S1.4).
    dpi = _resolver_dpi_figura()

    _write_progress(progress_path, "queued")

    _write_progress(progress_path, "load")
    loaded = _load_blocks(spec.blocks)

    _write_progress(progress_path, "align")
    if spec.alignment is None or not spec.alignment.confirmed:
        raise PythomicsError(
            ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": "alignment_not_confirmed"},
        )
    sample_ids = list(spec.alignment.sample_ids)
    _validate_target(loaded, spec.target)
    aligned = _align_blocks(loaded, sample_ids)

    _write_progress(progress_path, "preprocess")
    # RF-3 queda fuera del MVP: esta etapa deja constancia y no transforma.

    # La paleta vive en la receta (S5): se lee del disco con el
    # ``dataset_id`` del job. Sin paleta, las figuras usan los defaults de
    # siempre (S8.1).
    paleta = _cargar_paleta(spec.dataset_id, Path(spec.paths.spec))

    _write_progress(progress_path, "fit")
    if spec.model.model_type == MODELO_SPCA:
        ajustados_spca = _fit_spca(
            aligned,
            n_components=spec.model.n_components,
            keepX=spec.model.keepX,
            seed=spec.model.seed,
        )

        metadata, hue = _metadata_figura(aligned, spec.target, sample_ids)
        clases = _clases_del_metadata(metadata, hue)

        _write_progress(progress_path, "transform")
        result = _resultado_spca(
            ajustados_spca,
            n_components=spec.model.n_components,
            seed=spec.model.seed,
            bloques=aligned,
            paleta_efectiva=_paleta_efectiva(
                [ajuste.block_name for ajuste in ajustados_spca], clases, paleta
            ),
            dpi=dpi,
        )

        _write_progress(progress_path, "figures")
        colores_clase = None
        if paleta is not None and paleta.group_colors:
            por_clase = _resolver_colores_clase(clases, paleta)
            colores_clase = [por_clase[clase] for clase in clases]
        result.figures, result.warnings = _build_spca_figures(
            ajustados_spca,
            result_path.parent,
            dpi=dpi,
            metadata=metadata,
            hue=hue,
            colores_clase=colores_clase,
        )
    elif spec.model.model_type in {MODELO_IPCA, MODELO_SIPCA}:
        sparse = spec.model.model_type == MODELO_SIPCA
        ajustados_ipca = _fit_ipca(
            aligned,
            n_components=spec.model.n_components,
            keepX=spec.model.keepX,
            seed=spec.model.seed,
            sparse=sparse,
        )

        metadata, hue = _metadata_figura(aligned, spec.target, sample_ids)
        clases = _clases_del_metadata(metadata, hue)

        _write_progress(progress_path, "transform")
        result = _resultado_ipca(
            ajustados_ipca,
            n_components=spec.model.n_components,
            seed=spec.model.seed,
            bloques=aligned,
            paleta_efectiva=_paleta_efectiva(
                [ajuste.block_name for ajuste in ajustados_ipca], clases, paleta
            ),
            dpi=dpi,
        )

        _write_progress(progress_path, "figures")
        colores_clase = None
        if paleta is not None and paleta.group_colors:
            por_clase = _resolver_colores_clase(clases, paleta)
            colores_clase = [por_clase[clase] for clase in clases]
        result.figures, result.warnings = _build_ipca_figures(
            ajustados_ipca,
            result_path.parent,
            dpi=dpi,
            metadata=metadata,
            hue=hue,
            colores_clase=colores_clase,
        )
    elif spec.model.model_type == MODELO_RCC:
        ajustado_rcc = _fit_rcc(
            aligned,
            n_components=spec.model.n_components,
            x_block=spec.model.x_block or "",
            y_block=spec.model.y_block or "",
            method=spec.model.method,
            lambda1=spec.model.lambda1,
            lambda2=spec.model.lambda2,
            seed=spec.model.seed,
        )

        metadata, hue = _metadata_figura(aligned, spec.target, sample_ids)
        clases = _clases_del_metadata(metadata, hue)

        _write_progress(progress_path, "transform")
        result = _resultado_rcc(
            ajustado_rcc,
            bloques=aligned,
            paleta_efectiva=_paleta_efectiva(
                [ajustado_rcc.x_block, ajustado_rcc.y_block], clases, paleta
            ),
            dpi=dpi,
        )

        _write_progress(progress_path, "figures")
        colores_clase = None
        if paleta is not None and paleta.group_colors:
            por_clase = _resolver_colores_clase(clases, paleta)
            colores_clase = [por_clase[clase] for clase in clases]
        result.figures, result.warnings = _build_rcc_figures(
            ajustado_rcc,
            result_path.parent,
            dpi=dpi,
            metadata=metadata,
            hue=hue,
            colores_clase=colores_clase,
        )
    elif spec.model.model_type == MODELO_SPLSDA:
        fitted_splsda = _fit_splsda(
            aligned,
            spec.target,
            n_components=spec.model.n_components,
            keepX=spec.model.keepX,
            seed=spec.model.seed,
            paleta=paleta,
        )

        metadata, hue = _metadata_figura(aligned, spec.target, sample_ids)
        clases = _clases_del_metadata(metadata, hue)

        _write_progress(progress_path, "transform")
        result = _resultado_splsda(
            fitted_splsda,
            n_components=spec.model.n_components,
            seed=spec.model.seed,
            bloques=aligned,
            target=spec.target,
            paleta_efectiva=_paleta_efectiva(
                [fitted_splsda.block_name], clases, paleta
            ),
            dpi=dpi,
        )

        _write_progress(progress_path, "figures")
        colores_clase = None
        if paleta is not None and paleta.group_colors:
            por_clase = _resolver_colores_clase(clases, paleta)
            # El orden es el de aparición de las clases: el plot indexa la
            # paleta por ese orden.
            colores_clase = [por_clase[clase] for clase in clases]
        result.figures, result.warnings = _build_splsda_figures(
            fitted_splsda,
            result_path.parent,
            dpi=dpi,
            metadata=metadata,
            hue=hue,
            colores_clase=colores_clase,
        )
    elif spec.model.model_type == "DIABLO":
        ajustado = _fit_diablo(
            aligned,
            spec.target,
            n_components=spec.model.n_components,
            design=spec.model.design,
            keepX=spec.model.keepX,
            seed=spec.model.seed,
            paleta=paleta,
        )

        _write_progress(progress_path, "transform")
        result = _resultado_diablo(
            ajustado,
            n_components=spec.model.n_components,
            bloques=aligned,
            target=spec.target,
            dpi=dpi,
        )

        _write_progress(progress_path, "figures")
        result.figures, result.warnings = _build_diablo_figures(
            ajustado,
            result_path.parent,
            dpi=dpi,
        )
    else:
        fitted = _fit_pca(aligned, spec.model.n_components)

        metadata, hue = _metadata_figura(aligned, spec.target, sample_ids)
        clases = _clases_del_metadata(metadata, hue)

        _write_progress(progress_path, "transform")
        result = _build_result(
            fitted,
            n_components=spec.model.n_components,
            seed=spec.model.seed,
            bloques=aligned,
            target=spec.target,
            paleta_efectiva=_paleta_efectiva(
                [modelo.block_name for modelo in fitted], clases, paleta
            ),
            dpi=dpi,
        )

        _write_progress(progress_path, "figures")
        result.figures, result.warnings = _build_figures(
            fitted,
            metadata,
            hue,
            result_path.parent,
            paleta=paleta,
            dpi=dpi,
        )

    # El pico de memoria se mide AL FINAL del job: las figuras (el CIM y la
    # red de relevancia) son las que más memoria mueven, y acá ya están
    # dibujadas.
    result.provenance.peak_rss_mb = _pico_rss_mb()

    write_json_atomic(result_path, result.model_dump(mode="json"))


def run_report_job(spec: ReportJobSpec) -> None:
    """Genera el PDF del reporte de un análisis ya terminado.

    El motor (``app.report``) no necesita el stack RAG: la única parte que
    lo usa es la narrativa del LLM, y solo si el usuario la pidió.
    """
    from app.report import generar_reporte
    from app.report.figuras import figuras_del_job

    progress_path = Path(spec.paths.progress)
    analysis_dir = Path(spec.analysis_dir)
    artifact = Path(spec.artifact)

    _write_progress(progress_path, "load")
    result_path = analysis_dir / "result.json"
    if not result_path.is_file():
        raise PythomicsError(
            ErrorCode.E_JOB_RESULT_NOT_FOUND,
            detail={"job_id": spec.analysis_job_id},
        )
    resultado = json.loads(result_path.read_text(encoding="utf-8"))

    figuras = figuras_del_job(resultado.get("figures"), analysis_dir)
    avisos = _avisos_de_figuras(resultado, analysis_dir)

    narrativa = None
    if spec.include_llm_narrative:
        try:
            narrativa, finish_reason = _narrativa_del_llm(
                spec.analysis_job_id,
                spec.language,
                api_key=os.environ.get("PYTHOMICS_LLM_KEY") or None,
            )
            if finish_reason == "length":
                # El modelo se topó con el tope de tokens: la respuesta quedó
                # a mitad. Se avisa, porque el PDF no lo dice.
                avisos.append(_aviso_de_truncamiento())
        except Exception as exc:
            # "No hay stack RAG" y "el LLM falló" son cosas distintas: la
            # primera significa que la narrativa era imposible (y la API
            # rechaza ese pedido antes de encolar); la segunda es un fallo de
            # ejecución, del que el reporte tiene que salir igual.
            if (
                isinstance(exc, PythomicsError)
                and exc.code == ErrorCode.E_RAG_LLM_UNAVAILABLE
            ):
                raise
            # La narrativa es opcional: el PDF sale igual, con la
            # interpretación determinista. Pero el motivo tiene que quedar a
            # la vista: sin esto, el job terminaba "bien" y el usuario solo
            # veía un texto dentro del PDF sin saber por qué.
            avisos.append(_aviso_de_narrativa(exc))

    _write_progress(progress_path, "figures")
    meta = generar_reporte(
        resultado=resultado,
        destino=artifact,
        idioma=spec.language,
        figuras=figuras,
        narrativa=narrativa,
        nombre_dataset=spec.dataset_name,
    )

    write_json_atomic(
        Path(spec.paths.report),
        ReportOutcome(
            analysis_job_id=spec.analysis_job_id,
            artifact=str(artifact),
            pages=int(meta.get("paginas") or 0),
            figures_included=int(meta.get("figuras_incluidas") or 0),
            warnings=avisos,
        ).model_dump(mode="json"),
    )


def _avisos_de_figuras(resultado: dict, directorio: Path) -> list[FigureWarning]:
    """Las figuras que el análisis declaró y que no están en disco.

    Es el único aviso del reporte (L11): la figura ausente es un hecho
    nuevo (el archivo desapareció o el disco se llenó). Una figura que el
    modelo nunca dibuja no es una ausencia, y una que falló al dibujarse ya
    la avisó el job del análisis.
    """
    avisos: list[FigureWarning] = []

    for figura in resultado.get("figures") or []:
        if not isinstance(figura, dict):
            continue
        ruta = figura.get("path")
        if not ruta:
            continue
        if (directorio / str(ruta)).is_file():
            continue
        avisos.append(
            FigureWarning(
                code=WarningCode.W_REPORT_FIGURE_MISSING.value,
                message_key=derive_warning_message_key(
                    WarningCode.W_REPORT_FIGURE_MISSING
                ),
                detail={"figure": str(figura.get("name") or ruta)},
            )
        )

    return avisos


def _motivo_de_narrativa(exc: Exception) -> str:
    """Clasifica por qué no se pudo generar la narrativa.

    El motivo va al aviso del job: es corto y traducible. El texto crudo de
    la excepción se queda en el log del worker (puede traer rutas internas).
    """
    texto = str(exc).lower()
    if "not found" in texto and "model" in texto:
        return "modelo_inexistente"
    if "api key" in texto or "unauthorized" in texto or "401" in texto:
        return "clave_invalida"
    if "connection" in texto or "connect" in texto or "refused" in texto:
        return "proveedor_inalcanzable"
    if "timeout" in texto or "timed out" in texto:
        return "tiempo_agotado"
    return "error_desconocido"


def _aviso_de_narrativa(exc: Exception) -> FigureWarning:
    """El aviso que deja constancia de que la narrativa no se pudo generar."""
    return FigureWarning(
        code=WarningCode.W_REPORT_NARRATIVE_UNAVAILABLE.value,
        message_key=derive_warning_message_key(
            WarningCode.W_REPORT_NARRATIVE_UNAVAILABLE
        ),
        detail={"motivo": _motivo_de_narrativa(exc)},
    )


def _aviso_de_truncamiento() -> FigureWarning:
    """El aviso que deja constancia de que la narrativa quedó a medias."""
    return FigureWarning(
        code=WarningCode.W_REPORT_NARRATIVE_TRUNCATED.value,
        message_key=derive_warning_message_key(
            WarningCode.W_REPORT_NARRATIVE_TRUNCATED
        ),
        detail={},
    )


def _narrativa_del_llm(
    job_id: str, idioma: str, api_key: str | None = None
) -> tuple[str, str | None]:
    """La narrativa interpretativa del LLM y por qué terminó la respuesta.

    El prompt vive en ``app.rag.report``: se reutiliza en vez de duplicarlo.
    El proveedor lo elige el usuario y vive en el archivo de configuración del
    directorio de datos (el subproceso lo lee de ahí).
    """
    try:
        from app.rag.report import _build_narrative
    except ModuleNotFoundError as exc:
        raise PythomicsError(
            ErrorCode.E_RAG_LLM_UNAVAILABLE,
            detail={"reason": str(exc)},
        ) from exc

    cliente = _cliente_del_llm_configurado(api_key)
    narrativa = _build_narrative(job_id, idioma, proveedor=cliente)
    return narrativa, getattr(cliente, "ultimo_finish_reason", None)


def _cliente_del_llm_configurado(api_key: str | None = None):
    """El cliente del proveedor configurado, o None para usar el de por defecto.

    Vive en `app.llm.cliente`: el chat lo usa igual que el reporte, para que
    los dos caminos hablen con el proveedor que el usuario eligió.
    """
    from app.llm.cliente import cliente_configurado

    return cliente_configurado(api_key)


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada del proceso hijo."""
    argumentos = list(sys.argv[1:] if argv is None else argv)
    if len(argumentos) != 1:
        print("Uso: python -m app.worker <spec.json>", file=sys.stderr)
        return 2

    spec_path = Path(argumentos[0])
    try:
        payload = json.loads(spec_path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and payload.get("kind") == "report":
            spec: JobSpec | ReportJobSpec = ReportJobSpec.model_validate(payload)
        else:
            spec = JobSpec.model_validate(payload)
    except (OSError, ValueError) as exc:
        print(f"No se pudo leer la especificación: {exc}", file=sys.stderr)
        return 2

    try:
        if isinstance(spec, ReportJobSpec):
            run_report_job(spec)
        else:
            run_job(spec)
    except PythomicsError as exc:
        try:
            write_error(Path(spec.paths.error), exc.to_api_error())
        except OSError as write_exc:
            print(f"No se pudo escribir el error: {write_exc}", file=sys.stderr)
        print(json.dumps(exc.to_envelope().model_dump(mode="json")), file=sys.stderr)
        return 1
    except Exception as exc:
        error = PythomicsError(
            ErrorCode.E_REPORT_GENERATION_FAILED
            if isinstance(spec, ReportJobSpec)
            else ErrorCode.E_ANALYSIS_FAILED,
            detail={"reason": type(exc).__name__, "message": str(exc)},
        )
        try:
            write_error(Path(spec.paths.error), error.to_api_error())
        except OSError as write_exc:
            print(f"No se pudo escribir el error: {write_exc}", file=sys.stderr)
        print(json.dumps(error.to_envelope().model_dump(mode="json")), file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
