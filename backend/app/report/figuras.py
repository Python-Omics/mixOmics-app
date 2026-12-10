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

"""Regla de figuras clave del reporte (S7, S8).

La regla vive acá y no en ``app/rag``: el reporte se genera también en las
builds sin RAG (S4), así que el camino que reemplaza el ``501`` (T3) tiene
que elegir exactamente las mismas figuras que el camino con RAG.

Dos decisiones se toman en este módulo:

* **cuáles** son las figuras clave de cada tipo de modelo (S7);
* **qué se hace** con las que faltan (S8): un recuadro visible que las
  nombra en humano, y la ausencia queda en el retorno del reporte.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

#: Sección del documento donde van las figuras del resumen.
SECCION_RESUMEN = "resumen"

#: Sección del documento donde van las figuras de la tabla de biomarcadores.
SECCION_BIOMARCADORES = "biomarcadores"

#: Tope de figuras embebidas por reporte (L6; L21 lo sube a cuatro cuando
#: el usuario pidió el plot de pesos de los biomarcadores).
MAXIMO_FIGURAS = 4


@dataclass(frozen=True)
class FiguraClave:
    """Una figura clave: su clave lógica, la sección donde va y su rótulo.

    ``repetible`` marca las claves que hay una vez por bloque (el sample
    plot del PCA): la regla las pide con un tope, en vez de quedarse con
    la primera.
    """

    clave: str
    seccion: str
    rotulo: str
    repetible: bool = False
    maximo_instancias: int = 1


@dataclass(frozen=True)
class ModeloReporte:
    """Lo que el reporte sabe de un tipo de modelo."""

    clave: str
    supervisado: bool
    figuras: tuple[FiguraClave, ...]


#: Las figuras de los modelos que se ajustan **una vez por bloque** (la PCA
#: clásica, el sPCA y la familia PCA independiente): hay una figura de cada
#: tipo por bloque y el PDF toma las primeras instancias de cada una (el
#: presupuesto de páginas manda).
FIGURAS_POR_BLOQUE: tuple[FiguraClave, ...] = (
    FiguraClave(
        "pca",
        SECCION_RESUMEN,
        "figura_pca",
        repetible=True,
        maximo_instancias=1,
    ),
    FiguraClave(
        "biomarkers",
        SECCION_BIOMARCADORES,
        "figura_biomarkers",
        repetible=True,
        maximo_instancias=2,
    ),
    FiguraClave(
        "variables",
        SECCION_RESUMEN,
        "figura_variables",
        repetible=True,
        maximo_instancias=1,
    ),
)


#: Figuras clave por tipo de modelo (S7).
#:
#: En un DIABLO el círculo de correlaciones y la red de relevancia van con el
#: resumen, y el CIM arriba de la tabla de biomarcadores. En un PCA (y en el
#: sPCA y la familia iPCA) van el sample plot, el loading plot y el círculo
#: de variables: son las tres figuras que el modelo dibuja, una por bloque,
#: y la clave se repite y entra con un tope.
MODELOS: dict[str, ModeloReporte] = {
    "PCA": ModeloReporte("PCA", False, FIGURAS_POR_BLOQUE),
    "sPCA": ModeloReporte("sPCA", False, FIGURAS_POR_BLOQUE),
    "iPCA": ModeloReporte("iPCA", False, FIGURAS_POR_BLOQUE),
    "siPCA": ModeloReporte("siPCA", False, FIGURAS_POR_BLOQUE),
    # El RCC: no es supervisado y su ajuste es uno solo (X contra Y), así
    # que el sample plot y el círculo son una figura cada uno (con los dos
    # paneles adentro) y no una por bloque. Las dos figuras propias del
    # rCCA (el barplot de las correlaciones canónicas y el arrow plot)
    # entran con su rótulo del catálogo de rótulos del reporte.
    "RCC": ModeloReporte(
        "RCC",
        False,
        (
            FiguraClave("pca", SECCION_RESUMEN, "figura_pca"),
            FiguraClave("variables", SECCION_RESUMEN, "figura_variables"),
            FiguraClave(
                "correlations", SECCION_RESUMEN, "figura_correlations"
            ),
            FiguraClave("arrow", SECCION_RESUMEN, "figura_arrow"),
        ),
    ),
    "sPLS-DA": ModeloReporte(
        "sPLS-DA",
        True,
        (
            FiguraClave("pca", SECCION_RESUMEN, "figura_pca"),
            FiguraClave("biomarkers", SECCION_BIOMARCADORES, "figura_biomarkers"),
            FiguraClave("variables", SECCION_RESUMEN, "figura_variables"),
        ),
    ),
    "DIABLO": ModeloReporte(
        "DIABLO",
        True,
        (
            FiguraClave("circos", SECCION_RESUMEN, "figura_circos"),
            FiguraClave("network", SECCION_RESUMEN, "figura_network"),
            FiguraClave("heatmap", SECCION_BIOMARCADORES, "figura_heatmap"),
            FiguraClave("biomarkers", SECCION_BIOMARCADORES, "figura_biomarkers"),
        ),
    ),
}


@dataclass(frozen=True)
class Entrada:
    """Una figura del documento: presente (con ruta) o ausente."""

    figura: FiguraClave
    ruta: Path | None
    bloque: str = ""


@dataclass(frozen=True)
class Truncamiento:
    """Una figura repetida que entró recortada: cuántos bloques hay y cuántos."""

    clave: str
    rotulo: str
    bloques: int
    mostradas: int


@dataclass(frozen=True)
class Seleccion:
    """El plan de figuras del documento."""

    resumen: tuple[Entrada, ...] = ()
    biomarcadores: tuple[Entrada, ...] = ()
    extras: tuple[Entrada, ...] = ()
    truncadas: tuple[Truncamiento, ...] = ()

    @property
    def ausentes(self) -> tuple[str, ...]:
        """Las claves de las figuras clave que no se pudieron incluir."""
        return tuple(
            entrada.figura.clave
            for entrada in (*self.resumen, *self.biomarcadores)
            if entrada.ruta is None
        )


def _buscar_modelo(tipo: str) -> ModeloReporte | None:
    """El modelo del reporte por su nombre.

    El nombre del modelo es **nomenclatura publicada** y no se traduce ni se
    normaliza a mayúsculas: `sPCA` y `sPLS-DA` llevan minúsculas y guion.
    Por eso se busca primero el nombre exacto y después, por compatibilidad
    con  las mayúsculas de los nombres viejos (PCA, DIABLO), la versión en
    mayúsculas.
    """
    nombre = str(tipo or "").strip()
    return MODELOS.get(nombre) or MODELOS.get(nombre.upper())


def modelo_de(resultado: Mapping[str, Any] | None) -> ModeloReporte | None:
    """El modelo del reporte, si la regla lo conoce."""
    if not isinstance(resultado, Mapping):
        return None
    return _buscar_modelo(str(resultado.get("model_type") or ""))


def figuras_clave(model_type: str) -> tuple[FiguraClave, ...]:
    """Las figuras clave de un tipo de modelo (vacío si no se conoce)."""
    modelo = _buscar_modelo(model_type)
    return modelo.figuras if modelo else ()


def _clave_normalizada(clave: str) -> str:
    """La clave lógica de una figura, aunque venga como nombre de archivo."""
    texto = str(clave).split(":", 1)[0]
    base = Path(texto).name
    if base.lower().endswith(".png"):
        base = base[: -len(".png")]
    return base


def _ruta_usable(ruta: Path | None) -> Path | None:
    """La ruta de una figura, solo si el archivo está en disco."""
    if ruta is None:
        return None
    return ruta if Path(ruta).is_file() else None


def _slug(nombre: str) -> str:
    """El nombre de un bloque como el worker lo escribe en los archivos."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", Path(nombre).stem).strip("_")


def _bloques_del_analisis(resultado: Mapping[str, Any] | None) -> list[str]:
    """Los bloques del análisis, tal como los nombra el resultado."""
    if not isinstance(resultado, Mapping):
        return []
    bloques = resultado.get("blocks")
    return [str(bloque) for bloque in bloques] if isinstance(bloques, list) else []


def _bloque_de_figura(nombre: str, bloques: Sequence[str]) -> str:
    """El bloque al que pertenece una figura, por el nombre de su archivo.

    El worker nombra la figura ``scores_<bloque>``, así que el bloque es el
    final del nombre: se busca el final más largo para no confundirse con
    un bloque que sea prefijo de otro.
    """
    raiz = Path(nombre).stem
    candidatos = [
        (Path(str(bloque)).stem, _slug(str(bloque)))
        for bloque in bloques
        if Path(str(bloque)).stem
    ]
    for etiqueta, slug in sorted(candidatos, key=lambda par: -len(par[0])):
        if raiz.endswith(etiqueta) or (slug and raiz.endswith(slug)):
            return etiqueta
    for etiqueta, slug in sorted(candidatos, key=lambda par: -len(par[0])):
        if etiqueta in raiz or (slug and slug in raiz):
            return etiqueta
    return raiz


def seleccionar(
    resultado: Mapping[str, Any] | None,
    figuras: Mapping[str, Path] | None,
) -> Seleccion:
    """Elige las figuras clave del modelo y marca las que no están."""
    modelo = modelo_de(resultado)
    if modelo is None:
        # Un modelo que la regla no conoce: se incluyen las figuras que
        # trae el llamador, sin inventar una regla nueva.
        extras = tuple(
            Entrada(FiguraClave(str(clave), SECCION_RESUMEN, ""), Path(ruta))
            for clave, ruta in (figuras or {}).items()
            if ruta is not None
        )
        return Seleccion(extras=extras)

    disponibles: dict[str, list[Path]] = {}
    for clave, ruta in (figuras or {}).items():
        if ruta is None:
            continue
        disponibles.setdefault(_clave_normalizada(clave), []).append(Path(ruta))

    bloques = _bloques_del_analisis(resultado)
    resumen: list[Entrada] = []
    biomarcadores: list[Entrada] = []
    truncadas: list[Truncamiento] = []
    for figura_clave in modelo.figuras:
        candidatas = disponibles.get(figura_clave.clave, [])
        if figura_clave.repetible:
            presentes = [
                ruta for ruta in candidatas if _ruta_usable(ruta) is not None
            ]
            elegidas = presentes[: figura_clave.maximo_instancias]
            entradas = [
                Entrada(figura_clave, ruta, _bloque_de_figura(ruta.name, bloques))
                for ruta in elegidas
            ]
            if not entradas:
                # Ninguna instancia en disco: la figura clave está ausente y
                # se anuncia (S8).
                entradas = [Entrada(figura_clave, None)]
            total = len(bloques) or len(presentes)
            if elegidas and total and len(elegidas) < total:
                truncadas.append(
                    Truncamiento(
                        figura_clave.clave,
                        figura_clave.rotulo,
                        total,
                        len(elegidas),
                    )
                )
        else:
            ruta = next(
                (ruta for ruta in candidatas if _ruta_usable(ruta) is not None),
                None,
            )
            entradas = [Entrada(figura_clave, ruta)]
        for entrada in entradas:
            if figura_clave.seccion == SECCION_BIOMARCADORES:
                biomarcadores.append(entrada)
            else:
                resumen.append(entrada)
    return Seleccion(
        tuple(resumen),
        tuple(biomarcadores),
        (),
        tuple(truncadas),
    )


def figuras_del_job(
    figuras: Sequence[dict] | None,
    directorio: Path,
) -> dict[str, Path]:
    """Indexa las figuras de un job por su clave lógica.

    Hay tipos que se repiten (un sample plot por bloque): el primero queda
    bajo su tipo y los siguientes llevan el nombre del archivo, para que
    ninguno se pierda.
    """
    directorio = Path(directorio)
    mapa: dict[str, Path] = {}
    for figura in figuras or []:
        if not isinstance(figura, dict):
            continue
        tipo = figura.get("kind")
        ruta = figura.get("path")
        if not tipo or not ruta:
            continue
        clave = str(tipo)
        if clave in mapa:
            clave = f"{tipo}:{figura.get('name', ruta)}"
        mapa[clave] = directorio / str(ruta)
    return mapa


def pie_de_figura(rotulo: str | None, ruta: Path, bloque: str | None = None) -> str:
    """El pie de una figura: rótulo, bloque y nombre, sin repetir el texto."""
    nombre = Path(ruta).name
    if rotulo and rotulo == nombre:
        rotulo = ""
    if bloque and bloque in nombre:
        # el nombre del archivo ya dice el bloque: no se repite
        return f"{rotulo} — {bloque}" if rotulo else bloque
    if not rotulo:
        return nombre
    if bloque:
        return f"{rotulo} — {bloque} — {nombre}"
    return f"{rotulo} — {nombre}"
