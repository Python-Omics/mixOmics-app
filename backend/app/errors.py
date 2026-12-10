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

"""Registro de códigos de error del backend de Pythomics.

El backend **no traduce**. Devuelve ``code`` + ``message_key`` + ``detail``
estructurado, y el renderer formatea el mensaje con ICU contra el catálogo
``frontend/src/i18n/{es,en}.json`` (S22, S28). Ningún mensaje escrito en
español viaja por la API: lo que viaja es un código estable y datos
estructurados que el renderer usa para interpolar sus propios textos.

Convención de ``message_key`` para errores:
``errors.<camelCaseDelCodigo>``, derivado programáticamente del código, por
ejemplo:

* ``E_DUPLICATE_SAMPLES`` → ``errors.duplicateSamples``
* ``E_NO_COMMON_SAMPLES`` → ``errors.noCommonSamples``
* ``E_R_NOT_AVAILABLE`` → ``errors.rNotAvailable``

La derivación es determinística: el mismo código produce siempre la misma
clave, sin escribirla a mano. Para agregar un código nuevo basta con
declararlo en :class:`ErrorCode`; la clave de i18n y el estado HTTP se
resuelven solos.

Los avisos no son errores y no tienen estado HTTP. Usan códigos propios en
:class:`WarningCode` y la clave ``ingest.warnings.<camelCaseDelCodigo>``.
Viajan en tres lugares, con la misma forma (``code`` + ``message_key`` +
``detail``): ``IngestResponse.warnings`` (lo que la ingesta detectó al leer
un bloque), ``ModelResult.warnings`` (las figuras que no se pudieron generar)
y ``Job.warnings`` (los avisos del job de reporte). El renderer los traduce
con el ``message_key`` que acompaña a cada aviso.
"""

from enum import StrEnum
from typing import Any

from .schemas import ApiError, ErrorEnvelope


class ErrorCode(StrEnum):
    """Códigos de error canónicos del MVP (§5.4 del plan ODD).

    Cada código tiene un estado HTTP asociado en
    :data:`HTTP_STATUS_BY_CODE` y una clave de i18n derivada en
    :data:`MESSAGE_KEY_BY_CODE`.

    ``E_NOT_NUMERIC`` ya no se lanza desde la ingesta: esta acepta tablas
    categóricas y registra su clasificación. Se usa al validar un model
    request que requiera un bloque de variables numéricas.

    ``E_MALFORMED_FILE`` se lanza cuando las filas del archivo no coinciden
    con su encabezado. Sin esa validación, ``pandas`` consume los campos
    sobrantes de una fila como índice y desplaza en silencio los IDs de
    muestra y los valores (caso típico: un CSV con coma decimal).

    ``E_INVALID_COLOR`` se lanza en el borde de la API cuando la paleta de
    las figuras trae un color que no es un hexadecimal válido ni un nombre
    de color de matplotlib (S7.1). Un color inválido nunca llega al
    worker: este corre en un subproceso y el error sería opaco (S7.2).

    ``E_INVALID_COLORMAP`` se lanza cuando la paleta nombra un mapa de
    temperatura del heatmap que no está en la lista permitida de mapas de
    matplotlib (S12.2, S12.4). Es un código **propio** y no una reutilización
    de ``E_INVALID_COLOR``: son cosas distintas (un color contra un mapa) y
    el renderer traduce por código.

    ``E_TARGET_NOT_SET`` se lanza cuando se piden los valores de la variable
    de clase de una receta que todavía no tiene variable de clase.
    """

    # Validación de la carga (RB-14, RF-1)
    E_FILE_EXTENSION = "E_FILE_EXTENSION"
    E_EMPTY_FILE = "E_EMPTY_FILE"
    E_MALFORMED_FILE = "E_MALFORMED_FILE"
    E_MISSING_VALUES = "E_MISSING_VALUES"
    E_NOT_NUMERIC = "E_NOT_NUMERIC"

    # Integridad de las matrices (RB-1, RB-3, RF-2)
    E_DUPLICATE_SAMPLES = "E_DUPLICATE_SAMPLES"
    E_NO_COMMON_SAMPLES = "E_NO_COMMON_SAMPLES"
    E_BLOCK_ROWS_MISMATCH = "E_BLOCK_ROWS_MISMATCH"

    # Recursos inexistentes
    E_UNKNOWN_BLOCK = "E_UNKNOWN_BLOCK"
    E_UNKNOWN_DATASET = "E_UNKNOWN_DATASET"
    E_JOB_NOT_FOUND = "E_JOB_NOT_FOUND"

    # Precondiciones del modelo
    E_MODEL_UNKNOWN = "E_MODEL_UNKNOWN"
    E_TARGET_COLUMN_MISSING = "E_TARGET_COLUMN_MISSING"

    # Precondiciones del RCC: dos bloques de variables distintos (S11)
    #
    # Es un código **propio** y no una reutilización de ``E_UNKNOWN_BLOCK``:
    # aquel es 404 y habla de un archivo que no existe en el disco, y esto
    # es 422 y habla de una configuración de modelo inválida.
    E_RCC_BLOCKS_INVALID = "E_RCC_BLOCKS_INVALID"

    # Precondiciones de la paleta de las figuras (S7.1, S12.2)
    E_INVALID_COLOR = "E_INVALID_COLOR"
    E_INVALID_COLORMAP = "E_INVALID_COLORMAP"
    E_TARGET_NOT_SET = "E_TARGET_NOT_SET"

    # Precondiciones de la alineación (RF-2, S39)
    E_TARGET_BLOCK_NOT_ALIGNED = "E_TARGET_BLOCK_NOT_ALIGNED"

    # Dependencias ausentes en el entorno
    E_R_NOT_AVAILABLE = "E_R_NOT_AVAILABLE"
    E_MIXOMICS_NOT_AVAILABLE = "E_MIXOMICS_NOT_AVAILABLE"

    # Fallos de ejecución
    E_WORKER_CRASHED = "E_WORKER_CRASHED"
    E_ANALYSIS_FAILED = "E_ANALYSIS_FAILED"

    # RAG, LLM local y reportes
    E_RAG_INDEX_NOT_READY = "E_RAG_INDEX_NOT_READY"
    E_RAG_LLM_UNAVAILABLE = "E_RAG_LLM_UNAVAILABLE"
    E_REPORT_GENERATION_FAILED = "E_REPORT_GENERATION_FAILED"
    E_JOB_RESULT_NOT_FOUND = "E_JOB_RESULT_NOT_FOUND"

    # Proveedores de LLM (P3)
    E_LLM_PROVIDER_UNKNOWN = "E_LLM_PROVIDER_UNKNOWN"
    E_LLM_KEY_MISSING = "E_LLM_KEY_MISSING"
    E_LLM_PROVIDER_UNREACHABLE = "E_LLM_PROVIDER_UNREACHABLE"

    # Genéricos: respaldo para lo que no tiene un código propio
    E_UNEXPECTED = "E_UNEXPECTED"
    E_NOT_IMPLEMENTED = "E_NOT_IMPLEMENTED"
    E_UNAUTHORIZED = "E_UNAUTHORIZED"


class WarningCode(StrEnum):
    """Códigos de avisos que no interrumpen el trabajo.

    A diferencia de :class:`ErrorCode`, estos avisos no tienen estado HTTP.
    Aparecen en tres lugares, con la misma forma (``code`` + ``message_key`` +
    ``detail``):

    * ``IngestResponse.warnings``: lo que la ingesta detectó al leer un
      bloque (columnas no numéricas, codificación reparada);
    * ``ModelResult.warnings``: lo que el análisis no pudo hacer sin tumbar
      el job (una figura que no se pudo dibujar);
    * ``Job.warnings``: lo que encontró el job de reporte (una figura que el
      análisis declaró y que no está en disco).

    Cada uno lleva su ``message_key`` derivado con
    :func:`derive_warning_message_key` para que el renderer lo traduzca.
    """

    # Ingesta
    W_NON_NUMERIC_COLUMNS = "W_NON_NUMERIC_COLUMNS"
    W_ENCODING_REPAIRED = "W_ENCODING_REPAIRED"

    # Figuras que no se pudieron generar (S1.2)
    W_FIGURE_RENDER_FAILED = "W_FIGURE_RENDER_FAILED"
    W_FIGURE_NO_SPACE = "W_FIGURE_NO_SPACE"

    # Avisos del job de reporte (familia propia: "job.warnings")
    W_REPORT_FIGURE_MISSING = "W_REPORT_FIGURE_MISSING"
    W_REPORT_NARRATIVE_UNAVAILABLE = "W_REPORT_NARRATIVE_UNAVAILABLE"
    W_REPORT_NARRATIVE_TRUNCATED = "W_REPORT_NARRATIVE_TRUNCATED"


#: Estado HTTP de cada código, según la columna HTTP de §5.4.
HTTP_STATUS_BY_CODE: dict[ErrorCode, int] = {
    ErrorCode.E_FILE_EXTENSION: 400,
    ErrorCode.E_EMPTY_FILE: 400,
    ErrorCode.E_MALFORMED_FILE: 400,
    ErrorCode.E_MISSING_VALUES: 400,
    ErrorCode.E_NOT_NUMERIC: 400,
    ErrorCode.E_DUPLICATE_SAMPLES: 409,
    ErrorCode.E_NO_COMMON_SAMPLES: 400,
    ErrorCode.E_BLOCK_ROWS_MISMATCH: 409,
    ErrorCode.E_UNKNOWN_BLOCK: 404,
    ErrorCode.E_UNKNOWN_DATASET: 404,
    ErrorCode.E_JOB_NOT_FOUND: 404,
    ErrorCode.E_MODEL_UNKNOWN: 422,
    ErrorCode.E_TARGET_COLUMN_MISSING: 422,
    ErrorCode.E_RCC_BLOCKS_INVALID: 422,
    ErrorCode.E_INVALID_COLOR: 422,
    ErrorCode.E_INVALID_COLORMAP: 422,
    ErrorCode.E_TARGET_NOT_SET: 404,
    ErrorCode.E_TARGET_BLOCK_NOT_ALIGNED: 422,
    ErrorCode.E_R_NOT_AVAILABLE: 503,
    ErrorCode.E_MIXOMICS_NOT_AVAILABLE: 503,
    ErrorCode.E_WORKER_CRASHED: 500,
    ErrorCode.E_ANALYSIS_FAILED: 500,
    ErrorCode.E_RAG_INDEX_NOT_READY: 409,
    ErrorCode.E_RAG_LLM_UNAVAILABLE: 503,
    ErrorCode.E_REPORT_GENERATION_FAILED: 500,
    ErrorCode.E_LLM_PROVIDER_UNKNOWN: 422,
    ErrorCode.E_LLM_KEY_MISSING: 401,
    ErrorCode.E_LLM_PROVIDER_UNREACHABLE: 503,
    ErrorCode.E_JOB_RESULT_NOT_FOUND: 404,
    ErrorCode.E_UNEXPECTED: 500,
    ErrorCode.E_NOT_IMPLEMENTED: 501,
    ErrorCode.E_UNAUTHORIZED: 401,
}


def derive_message_key(code: str) -> str:
    """Deriva la clave de i18n de un código de error.

    Regla: se quita el prefijo ``E_``, se pasa el resto a minúsculas y se
    une en camelCase; la clave final es ``errors.<camelCase>``.

    Ejemplos: ``E_DUPLICATE_SAMPLES`` → ``errors.duplicateSamples``,
    ``E_R_NOT_AVAILABLE`` → ``errors.rNotAvailable``.
    """
    sufijo = code.removeprefix("E_")
    partes = [parte for parte in sufijo.lower().split("_") if parte]
    if not partes:
        raise ValueError(f"No se puede derivar la clave de i18n del código {code!r}.")
    camel = partes[0] + "".join(parte.capitalize() for parte in partes[1:])
    return f"errors.{camel}"


#: Clave de i18n de cada código, derivada de forma determinística.
MESSAGE_KEY_BY_CODE: dict[ErrorCode, str] = {
    code: derive_message_key(code.value) for code in ErrorCode
}


#: Avisos que nacen en el análisis (figuras), no en la carga de archivos.
#:
#: Existen para que el namespace de i18n se decida por el **código** y no por el
#: llamador: así es imposible que un aviso de figura salga con clave de ingesta,
#: y que la whitelist de avisos de ingesta del renderer lo acepte por error.
CODIGOS_DE_AVISO_FIGURA: frozenset[str] = frozenset(
    {
        WarningCode.W_FIGURE_RENDER_FAILED.value,
        WarningCode.W_FIGURE_NO_SPACE.value,
    }
)


#: Avisos que nacen en el **job** de reporte, no en el resultado del análisis.
#:
#: Son un campo del job (``Job.warnings``), así que no pueden reusar el
#: namespace de ``result.warnings``: la familia se decide por el código.
CODIGOS_DE_AVISO_JOB: frozenset[str] = frozenset(
    {
        WarningCode.W_REPORT_FIGURE_MISSING.value,
        WarningCode.W_REPORT_NARRATIVE_UNAVAILABLE.value,
        WarningCode.W_REPORT_NARRATIVE_TRUNCATED.value,
    }
)


def derive_warning_message_key(code: WarningCode | str) -> str:
    """Deriva la clave de i18n de un aviso.

    Regla: se quita el prefijo ``W_``, se pasa el resto a minúsculas y se une en
    camelCase. El **namespace depende de la familia del código**, no de quien
    llama.

    - Avisos de ingesta → ``ingest.warnings.<camelCase>`` (nacen de la carga de
      archivos y los muestra ``FileDetails``). Ejemplos:
      ``W_NON_NUMERIC_COLUMNS`` → ``ingest.warnings.nonNumericColumns``,
      ``W_ENCODING_REPAIRED`` → ``ingest.warnings.encodingRepaired``.
    - Avisos de figuras → ``result.warnings.<camelCase>`` (nacen del análisis y
      los muestra la pantalla de Resultados). Ejemplos:
      ``W_FIGURE_NO_SPACE`` → ``result.warnings.figureNoSpace``,
      ``W_FIGURE_RENDER_FAILED`` → ``result.warnings.figureRenderFailed``.
    - Avisos del job de reporte → ``job.warnings.<camelCase>`` (nacen del job
      que arma el PDF y los muestra quien lo pidió). Ejemplo:
      ``W_REPORT_FIGURE_MISSING`` → ``job.warnings.reportFigureMissing``.
    """
    codigo = code.value if isinstance(code, WarningCode) else code
    if codigo in CODIGOS_DE_AVISO_FIGURA:
        prefijo = "result.warnings"
    elif codigo in CODIGOS_DE_AVISO_JOB:
        prefijo = "job.warnings"
    else:
        prefijo = "ingest.warnings"
    sufijo = codigo.removeprefix("W_")
    partes = [parte for parte in sufijo.lower().split("_") if parte]
    if not partes:
        raise ValueError(f"No se puede derivar la clave de i18n del aviso {code!r}.")
    camel = partes[0] + "".join(parte.capitalize() for parte in partes[1:])
    return f"{prefijo}.{camel}"


#: Clave de i18n de cada aviso, derivada de forma determinística.
WARNING_MESSAGE_KEY_BY_CODE: dict[WarningCode, str] = {
    code: derive_warning_message_key(code) for code in WarningCode
}


class PythomicsError(Exception):
    """Error del backend con código, clave de i18n y detalle estructurado.

    Es la excepción que lanza la API y el worker; el manejador de errores
    la convierte en el sobre :class:`~app.schemas.ErrorEnvelope` con el
    estado HTTP del código.
    """

    def __init__(
        self,
        code: ErrorCode | str,
        *,
        detail: dict[str, Any] | None = None,
        message_key: str | None = None,
    ) -> None:
        """Crea el error.

        Args:
            code: Código canónico (``ErrorCode`` o su valor en texto).
                Un código desconocido lanza ``ValueError``: es un error de
                programación, no un caso de runtime.
            detail: Datos estructurados del error (archivo, IDs, etc.).
            message_key: Clave de i18n explícita; por defecto se deriva del
                código con :func:`derive_message_key`.
        """
        self.code: ErrorCode = code if isinstance(code, ErrorCode) else ErrorCode(code)
        self.message_key: str = message_key or MESSAGE_KEY_BY_CODE[self.code]
        self.detail: dict[str, Any] = dict(detail or {})
        super().__init__(f"{self.code.value} ({self.message_key})")

    @property
    def http_status(self) -> int:
        """Estado HTTP asociado al código (§5.4)."""
        return HTTP_STATUS_BY_CODE[self.code]

    def to_api_error(self) -> ApiError:
        """Convierte la excepción en el error estructurado de la API."""
        return ApiError(
            code=self.code.value,
            message_key=self.message_key,
            detail=self.detail,
        )

    def to_envelope(self) -> ErrorEnvelope:
        """Convierte la excepción en el sobre de error de la API."""
        return ErrorEnvelope(error=self.to_api_error())


def build_api_error(
    code: ErrorCode | str,
    *,
    detail: dict[str, Any] | None = None,
    message_key: str | None = None,
) -> ApiError:
    """Construye el error estructurado ``code`` + ``message_key`` + ``detail``."""
    resolved: ErrorCode = code if isinstance(code, ErrorCode) else ErrorCode(code)
    return ApiError(
        code=resolved.value,
        message_key=message_key or MESSAGE_KEY_BY_CODE[resolved],
        detail=dict(detail or {}),
    )


def build_error_envelope(
    code: ErrorCode | str,
    *,
    detail: dict[str, Any] | None = None,
    message_key: str | None = None,
) -> ErrorEnvelope:
    """Construye el sobre de error estándar de la API: ``{"error": {...}}``."""
    return ErrorEnvelope(
        error=build_api_error(code, detail=detail, message_key=message_key)
    )