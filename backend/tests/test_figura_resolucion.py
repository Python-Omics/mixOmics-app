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

"""Pruebas de la resolución de las figuras (S1, S3).

La resolución de las figuras es **presentacional**: no cambia los números
del análisis (RB-8), pero sí el tamaño del archivo y la nitidez en
pantalla. Por eso las pruebas miran tres cosas:

* la **resolución efectiva** (el chunk ``pHYs`` del PNG, no los rcParams de
  matplotlib: lo que importa es lo que quedó escrito en el archivo);
* que **nada se recorte** al guardar con ``bbox_inches="tight"`` (S1.6): el
  contenido no blanco no puede tocar el borde del PNG;
* que el **dpi no cambie los números** del análisis (S3.1).

Las figuras del DIABLO se dibujan con un modelo **falso**: la biblioteca de
figuras solo necesita la superficie del modelo (``names_``, ``loadings_``,
``X_dict_``, ``Y_``, ``transform`` y ``get_biomarkers``), así que estas
pruebas no dependen de R.
"""

from __future__ import annotations

import logging
import struct
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import pytest

from app import worker

#: Firma binaria de un archivo PNG.
FIRMA_PNG = b"\x89PNG\r\n\x1a\n"

#: Una pulgada en metros: el chunk ``pHYs`` guarda pixeles por metro.
PULGADA_EN_METROS = 0.0254

#: Umbral de luminancia para distinguir el contenido del fondo blanco.
UMBRAL_BLANCO = 250

#: Bloque de variables de ejemplo: tres muestras, dos variables numéricas.
CONTENIDO_GENE = "sample,g1,g2\nS1,1.5,2.5\nS2,3.5,4.5\nS3,5.5,6.5\n"

#: Bloque de metadatos de ejemplo: la variable de clase.
CONTENIDO_META = "sample,grupo\nS1,A\nS2,B\nS3,A\n"


# ──────────────────────────── PNG: lectura ────────────────────────────


def _chunks_png(ruta: Path) -> dict[str, bytes]:
    """Devuelve los chunks del PNG por nombre.

    El archivo se lee entero: los chunks son ``<largo><tipo><datos><crc>``
    y el largo es lo que permite saltar de uno al siguiente.
    """
    datos = ruta.read_bytes()
    assert datos.startswith(FIRMA_PNG), "El archivo no es un PNG."

    chunks: dict[str, bytes] = {}
    offset = 8
    while offset + 8 <= len(datos):
        (largo,) = struct.unpack(">I", datos[offset : offset + 4])
        tipo = datos[offset + 4 : offset + 8].decode("ascii")
        chunks[tipo] = datos[offset + 8 : offset + 8 + largo]
        offset += 12 + largo
    return chunks


def _dpi_png(ruta: Path) -> int:
    """Resolución declarada en el chunk ``pHYs`` del PNG.

    Es la **única** prueba de que el guardado real usó el dpi pedido: los
    rcParams de matplotlib son solo la intención, el chunk es lo que
    quedó escrito en el archivo.
    """
    chunks = _chunks_png(ruta)
    assert "pHYs" in chunks, "El PNG no declara su resolución (chunk pHYs)."

    x_por_metro, y_por_metro, unidad = struct.unpack(">IIB", chunks["pHYs"])
    assert unidad == 1, "El chunk pHYs no está en pixeles por metro."
    assert x_por_metro == y_por_metro

    return round(x_por_metro * PULGADA_EN_METROS)


def _dimensiones_png(ruta: Path) -> tuple[int, int]:
    """Ancho y alto del PNG, leídos del chunk ``IHDR``."""
    chunks = _chunks_png(ruta)
    ancho, alto = struct.unpack(">II", chunks["IHDR"][:8])
    return ancho, alto


def _caja_contenido(ruta: Path) -> tuple[int, int, int, int]:
    """Caja que envuelve el contenido no blanco: (izq, arr, der, abajo)."""
    Image = pytest.importorskip("PIL.Image")
    with Image.open(ruta) as imagen:
        gris = np.asarray(imagen.convert("L"))

    mascara = gris < UMBRAL_BLANCO
    filas = np.flatnonzero(mascara.any(axis=1))
    columnas = np.flatnonzero(mascara.any(axis=0))
    assert filas.size, "El PNG no tiene contenido."
    assert columnas.size, "El PNG no tiene contenido."

    return int(columnas[0]), int(filas[0]), int(columnas[-1]), int(filas[-1])


def _margen_blanco(ruta: Path) -> float:
    """Proporción de la imagen que es margen (fuera de la caja de contenido).

    Es la misma cuenta que la del análisis del volumen: la parte de la
    imagen que no aporta información (el borde vacío alrededor del
    dibujo).
    """
    izquierda, arriba, derecha, abajo = _caja_contenido(ruta)
    ancho, alto = _dimensiones_png(ruta)

    contenido = (derecha - izquierda + 1) * (abajo - arriba + 1)
    return 1.0 - contenido / (ancho * alto)


# ──────────────────────────── El knob ────────────────────────────


def test_el_dpi_por_defecto_es_150(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin variable de entorno, las figuras se guardan a 150 dpi."""
    monkeypatch.delenv(worker.DPI_ENV, raising=False)

    assert worker.DPI_FIGURA_POR_DEFECTO == 150
    assert worker._resolver_dpi_figura() == 150


def test_sin_la_variable_de_entorno_no_hay_aviso(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """El default no es un error: no deja ningún aviso en el log."""
    monkeypatch.delenv(worker.DPI_ENV, raising=False)

    with caplog.at_level(logging.WARNING, logger=worker.__name__):
        assert worker._resolver_dpi_figura() == 150

    assert caplog.records == []


@pytest.mark.parametrize("valor", ["72", "100", "150", "200", "300", "600"])
def test_un_dpi_valido_se_usa(
    monkeypatch: pytest.MonkeyPatch,
    valor: str,
) -> None:
    """Un dpi entero dentro del rango sano se usa tal cual."""
    monkeypatch.setenv(worker.DPI_ENV, valor)

    assert worker._resolver_dpi_figura() == int(valor)


@pytest.mark.parametrize(
    "valor",
    ["auto", "0", "-3", "9999", "", "150.7", "12.5", "nan", "inf", "1e400"],
)
def test_un_dpi_invalido_cae_al_default_con_un_solo_aviso(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    valor: str,
) -> None:
    """Un knob mal tipeado no tumba nada: avisa una vez y usa el default.

    Es el requisito S1.4: el valor recibido queda escrito en el aviso, para
    que el operador vea qué se ignoró y pueda corregirlo.
    """
    monkeypatch.setenv(worker.DPI_ENV, valor)

    with caplog.at_level(logging.WARNING, logger=worker.__name__):
        dpi = worker._resolver_dpi_figura()

    assert dpi == worker.DPI_FIGURA_POR_DEFECTO
    assert dpi == 150

    avisos = [
        registro
        for registro in caplog.records
        if registro.levelno >= logging.WARNING
    ]
    assert len(avisos) == 1, [registro.getMessage() for registro in avisos]
    assert valor in avisos[0].getMessage()
    assert worker.DPI_ENV in avisos[0].getMessage()


def test_un_dpi_fracclonal_se_recorta_al_entero(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un dpi con decimales se recorta al entero, con aviso.

    El recorte es **hacia cero**, no al entero más cercano: el caso
    ``150.7`` tiene que caer en el default (150) y no inventar un dpi de
    151 que nadie pidió.
    """
    monkeypatch.setenv(worker.DPI_ENV, "250.9")

    with caplog.at_level(logging.WARNING, logger=worker.__name__):
        assert worker._resolver_dpi_figura() == 250

    assert len(caplog.records) == 1


# ──────────────────────────── El job de punta a punta ────────────────────────────


def _correr_pca(
    client: Any,
    esperar_job: Callable[..., dict[str, Any]],
    dataset_id: str,
    *,
    n_components: int = 2,
    seed: int = 42,
) -> dict[str, Any]:
    """Encola un PCA y devuelve el job ya terminado."""
    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "PCA",
            "n_components": n_components,
            "seed": seed,
        },
    )
    assert aceptado.status_code == 202, aceptado.text
    return esperar_job(aceptado.json()["job_id"])


def test_el_png_por_defecto_declara_150_dpi(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin variable de entorno, el PNG guardado declara 150 dpi.

    La evidencia es el chunk ``pHYs`` del archivo: es lo único que
    demuestra que el guardado real usó la resolución resuelta.
    """
    monkeypatch.delenv(worker.DPI_ENV, raising=False)

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])
    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    png = data_dir / "jobs" / job["job_id"] / "scores_gene.png"
    assert png.is_file()

    assert _dpi_png(png) == 150


def test_el_png_usa_el_dpi_de_la_variable_de_entorno(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``PYTHOMICS_FIGURA_DPI=300`` produce un PNG que declara 300 dpi."""
    monkeypatch.setenv(worker.DPI_ENV, "300")

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])
    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    png = data_dir / "jobs" / job["job_id"] / "scores_gene.png"

    assert _dpi_png(png) == 300


def test_un_dpi_invalido_no_tumba_el_job_y_avisa_una_sola_vez(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un dpi inválido deja el job terminado y el aviso sale una sola vez.

    El aviso tiene que salir **una vez**, no una vez por figura: el dpi se
    resuelve una sola vez por corrida.
    """
    monkeypatch.setenv(worker.DPI_ENV, "auto")

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])
    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job

    png = data_dir / "jobs" / job["job_id"] / "scores_gene.png"
    assert _dpi_png(png) == 150

    log = (data_dir / "jobs" / job["job_id"] / "worker.log").read_text(
        encoding="utf-8",
        errors="replace",
    )
    assert log.count(worker.DPI_ENV) == 1, log


def test_el_ancho_y_el_alto_de_la_figura_coinciden_con_el_png(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``Figure.width``/``Figure.height`` son los del archivo real.

    Con ``bbox_inches="tight"`` el PNG ya no tiene el tamaño nominal de la
    figura: el ancho y el alto tienen que salir de la cabecera del archivo,
    no de la figura de matplotlib.
    """
    monkeypatch.delenv(worker.DPI_ENV, raising=False)

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])
    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    figura = job["result"]["figures"][0]
    png = data_dir / "jobs" / job["job_id"] / "scores_gene.png"

    assert figura["mime"] == "image/png"
    assert (figura["width"], figura["height"]) == _dimensiones_png(png)


def test_el_contenido_de_la_figura_no_toca_el_borde_del_png(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S1.6: con ``bbox_inches="tight"`` no se recorta nada.

    El contenido no blanco tiene que quedar **dentro** del PNG: si tocara
    el borde, el recorte se habría comido un pedazo del dibujo.
    """
    monkeypatch.delenv(worker.DPI_ENV, raising=False)

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])
    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    png = data_dir / "jobs" / job["job_id"] / "scores_gene.png"

    ancho, alto = _dimensiones_png(png)
    izquierda, arriba, derecha, abajo = _caja_contenido(png)

    assert izquierda > 0, "El contenido toca el borde izquierdo."
    assert arriba > 0, "El contenido toca el borde superior."
    assert derecha < ancho - 1, "El contenido toca el borde derecho."
    assert abajo < alto - 1, "El contenido toca el borde inferior."


def test_el_tamano_de_la_figura_crece_con_el_dpi(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 150 dpi la figura es ~1.5 veces más ancha que a 100 dpi.

    La figura es la misma (mismo dataset, misma semilla): lo único que
    cambia es la resolución del guardado.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    monkeypatch.setenv(worker.DPI_ENV, "100")
    job_100 = _correr_pca(client, esperar_job, dataset_id)
    monkeypatch.setenv(worker.DPI_ENV, "150")
    job_150 = _correr_pca(client, esperar_job, dataset_id)

    assert job_100["status"] == "completed", job_100
    assert job_150["status"] == "completed", job_150

    ancho_100 = job_100["result"]["figures"][0]["width"]
    ancho_150 = job_150["result"]["figures"][0]["width"]

    assert 1.45 <= ancho_150 / ancho_100 <= 1.55, (ancho_100, ancho_150)


def test_la_provenance_registra_el_dpi_efectivo(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``provenance.figura_dpi`` dice con qué resolución se guardaron las figuras.

    Sin variable de entorno, el default; con la variable, el valor pedido.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    monkeypatch.delenv(worker.DPI_ENV, raising=False)
    job_sin = _correr_pca(client, esperar_job, dataset_id)

    monkeypatch.setenv(worker.DPI_ENV, "300")
    job_con = _correr_pca(client, esperar_job, dataset_id)

    assert job_sin["status"] == "completed", job_sin
    assert job_con["status"] == "completed", job_con

    assert job_sin["result"]["provenance"]["figura_dpi"] == 150
    assert job_con["result"]["provenance"]["figura_dpi"] == 300


def test_la_resolucion_no_cambia_los_numeros_del_analisis(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S3.1: con la misma semilla, los números no cambian con el dpi.

    La resolución es presentacional: el modelo se ajusta antes de que se
    dibuje ninguna figura, así que el resultado analítico es idéntico.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    write_block("meta.csv", CONTENIDO_META)
    dataset_id = crear_dataset(
        [
            {"name": "gene.csv", "role": "block"},
            {"name": "meta.csv", "role": "metadata"},
        ],
        target={"block": "meta.csv", "column": "grupo"},
    )

    monkeypatch.setenv(worker.DPI_ENV, "100")
    job_100 = _correr_pca(client, esperar_job, dataset_id, seed=7)
    monkeypatch.setenv(worker.DPI_ENV, "300")
    job_300 = _correr_pca(client, esperar_job, dataset_id, seed=7)

    assert job_100["status"] == "completed", job_100
    assert job_300["status"] == "completed", job_300

    assert job_100["result"]["scores"] == job_300["result"]["scores"]
    assert job_100["result"]["loadings"] == job_300["result"]["loadings"]
    assert (
        job_100["result"]["provenance"]["seed"]
        == job_300["result"]["provenance"]["seed"]
    )


# ──────────────────────── Las figuras del DIABLO (sin R) ────────────────────────


class _ModeloDiabloFalso:
    """Modelo DIABLO mínimo: la superficie que la biblioteca de figuras usa.

    Los valores están construidos para que las correlaciones entre bloques
    sean altas (las figuras del círculo y de la red necesitan enlaces) y
    para que las dos clases se separen.
    """

    def __init__(
        self,
        x_dict: dict[str, pd.DataFrame],
        loadings: dict[str, np.ndarray],
        names: dict[str, list[str]],
        y: np.ndarray,
    ) -> None:
        self.X_dict_ = x_dict
        self.loadings_ = loadings
        self.names_ = names
        self.Y_ = y
        # Las clases por muestra (la biblioteca las usa para los
        # perfiles de expresión del círculo).
        self.classes = y

        # La API de **modelo de bloque**: la que exigen el CIM y el círculo
        # de la biblioteca.
        self.ncomp = {
            bloque: np.asarray(matriz).shape[1]
            for bloque, matriz in loadings.items()
        }
        self.X = x_dict
        self.loadings = {
            bloque: pd.DataFrame(
                np.asarray(matriz, dtype=float),
                index=list(names.get(bloque, [])),
            )
            for bloque, matriz in loadings.items()
        }
        muestras: list[str] = []
        for marco in x_dict.values():
            muestras = [str(valor) for valor in marco.index]
            if muestras:
                break
        self.names = {
            "colnames": {
                bloque: list(nombres) for bloque, nombres in names.items()
            },
            "sample": muestras,
        }
        # Los variates: el círculo calcula con ellos la varianza de cada
        # variable, así que tienen que estar做强 correlacionados con los
        # datos (acá, las primeras columnas de cada bloque).
        self.variates = {
            bloque: pd.DataFrame(
                x_dict[bloque].to_numpy()[:, : self.ncomp[bloque]],
                index=muestras,
            )
            for bloque in loadings
        }

    def transform(self, x_dict: dict[str, pd.DataFrame]) -> dict[str, Any]:
        """Variates del modelo: la proyección de los datos sobre los loadings."""
        return {
            bloque: x_dict[bloque].to_numpy() @ self.loadings_[bloque]
            for bloque in x_dict
        }

    def get_biomarkers(self, block: str, comp: int = 1) -> pd.DataFrame:
        """Biomarcadores del bloque, con la forma que espera la biblioteca."""
        matriz = self.loadings_[block]
        nombres = np.array(self.names_[block])
        valores = matriz[:, comp - 1]
        mascara = valores != 0
        marcadores = pd.DataFrame(
            {"value": valores[mascara]},
            index=nombres[mascara],
        )
        marcadores.index.name = "Variable"
        return marcadores


def _modelo_diablo_falso() -> _ModeloDiabloFalso:
    """Arma el modelo falso de dos bloques y dos clases."""
    rng = np.random.default_rng(7)
    muestras = 12
    y = np.array(["wt"] * 6 + ["ppar"] * 6)
    senal = (y == "ppar").astype(float)
    base = np.column_stack([senal, rng.normal(0, 0.1, muestras)])

    gene = pd.DataFrame(
        {
            "g1": base[:, 0] * 2 + base[:, 1],
            "g2": base[:, 0] * 1.5 + base[:, 1] * 0.5,
            "g3": base[:, 0] * 1.2 - base[:, 1] * 0.3,
            "g4": base[:, 0] * 0.8 + base[:, 1] * 0.2,
        }
    )
    lipid = pd.DataFrame(
        {
            "l1": base[:, 0] * 1.9 + base[:, 1] * 0.9,
            "l2": base[:, 0] * 1.4 + base[:, 1] * 0.4,
            "l3": base[:, 0] * 1.1 - base[:, 1] * 0.2,
            "l4": base[:, 0] * 0.7 + base[:, 1] * 0.1,
        }
    )

    return _ModeloDiabloFalso(
        x_dict={"gene.csv": gene, "lipid.csv": lipid},
        loadings={
            "gene.csv": np.array(
                [[0.9, 0.2], [0.7, -0.1], [0.5, 0.3], [0.3, -0.2]]
            ),
            "lipid.csv": np.array(
                [[0.85, 0.15], [0.65, -0.05], [0.45, 0.25], [0.25, -0.15]]
            ),
        },
        names={
            "gene.csv": ["g1", "g2", "g3", "g4"],
            "lipid.csv": ["l1", "l2", "l3", "l4"],
        },
        y=y,
    )


@pytest.fixture
def ajustado_diablo() -> Any:
    """Un ajuste DIABLO con el modelo falso."""
    return worker._FittedDiablo(
        model=_modelo_diablo_falso(),
        blocks=["gene.csv", "lipid.csv"],
        variables={
            "gene.csv": ["g1", "g2", "g3", "g4"],
            "lipid.csv": ["l1", "l2", "l3", "l4"],
        },
        classes=["wt", "ppar"],
        seed=42,
        n_components=2,
        design=[[0.0]],
        keepX=None,
    )


@pytest.mark.parametrize(
    "dibujar",
    [
        worker._figura_biomarkers,
        worker._figura_circos,
        worker._figura_heatmap,
        worker._figura_network,
    ],
    ids=["biomarkers", "circos", "heatmap", "network"],
)
def test_las_figuras_del_diablo_se_guardan_a_la_resolucion_resuelta(
    tmp_path: Path,
    ajustado_diablo: Any,
    dibujar: Callable[..., Any],
) -> None:
    """Las cuatro figuras del DIABLO se guardan con el dpi de la corrida.

    Y el archivo lo declara: el chunk ``pHYs`` del PNG.
    """
    ruta = tmp_path / "figura.png"

    figura = dibujar(ajustado_diablo, ruta, dpi=worker.DPI_FIGURA_POR_DEFECTO)

    assert figura is not None
    assert figura.mime == "image/png"
    assert _dpi_png(ruta) == 150
    assert (figura.width, figura.height) == _dimensiones_png(ruta)


@pytest.mark.parametrize(
    "dibujar",
    [
        worker._figura_biomarkers,
        worker._figura_circos,
        worker._figura_heatmap,
        worker._figura_network,
    ],
    ids=["biomarkers", "circos", "heatmap", "network"],
)
def test_las_figuras_del_diablo_no_pierden_nada_al_recortar(
    tmp_path: Path,
    ajustado_diablo: Any,
    dibujar: Callable[..., Any],
) -> None:
    """S1.6: el recorte no se come ni el borde ni las leyendas.

    Es el caso que más riesgo tiene: la barra de color y las leyendas del
    CIM viven **fuera** del eje principal, y el círculo tiene los textos y
    las leyendas pegados al borde. Si el recorte los cortara, el contenido
    no blanco tocaría el borde del PNG.
    """
    ruta = tmp_path / "figura.png"

    figura = dibujar(ajustado_diablo, ruta, dpi=worker.DPI_FIGURA_POR_DEFECTO)

    assert figura is not None
    ancho, alto = _dimensiones_png(ruta)
    izquierda, arriba, derecha, abajo = _caja_contenido(ruta)

    assert izquierda > 0, "El contenido toca el borde izquierdo."
    assert arriba > 0, "El contenido toca el borde superior."
    assert derecha < ancho - 1, "El contenido toca el borde derecho."
    assert abajo < alto - 1, "El contenido toca el borde inferior."


def test_el_recorte_lo_aplica_el_worker_y_no_los_rcparams_globales(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El worker recorta aunque el estado global de matplotlib no lo diga.

    La biblioteca (``pycirclize``) deja ``savefig.bbox`` en ``'tight'`` al
    importarse, así que hasta ahora el recorte de las figuras dependía de
    esa mutación global. Con el ``bbox_inches`` explícito, el recorte es de
    la llamada: la misma figura, guardada sin el recorte, da otro tamaño.
    """
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    monkeypatch.setitem(matplotlib.rcParams, "savefig.bbox", None)

    figura, eje = plt.subplots(figsize=(4, 3))
    eje.plot([0, 1], [0, 1])

    try:
        sin_recorte = tmp_path / "sin_recorte.png"
        figura.savefig(sin_recorte, format="png", dpi=150)

        con_recorte = tmp_path / "con_recorte.png"
        worker._guardar_figura(figura, con_recorte, dpi=150)
    finally:
        plt.close(figura)

    # Sin recorte, el archivo es el lienzo completo de la figura.
    assert _dimensiones_png(sin_recorte) == (600, 450)
    # Con el recorte del worker, no.
    assert _dimensiones_png(con_recorte) != (600, 450)
    assert _dpi_png(con_recorte) == 150


def test_el_recorte_explicito_no_cambia_la_geometria_de_antes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PRESERVE: el recorte explícito deja la figura como estaba.

    Las figuras ya salían recortadas: la biblioteca (``pycirclize``) deja
    ``savefig.bbox`` en ``'tight'`` al importarse. Pasar el recorte de
    forma explícita no cambia **nada** de la geometría: el mismo dibujo,
    el mismo tamaño.
    """
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    monkeypatch.setitem(matplotlib.rcParams, "savefig.bbox", "tight")

    figura, eje = plt.subplots(figsize=(4, 3))
    eje.plot([0, 1], [0, 1])

    try:
        antes = tmp_path / "antes.png"
        figura.savefig(antes, format="png", dpi=150)

        despues = tmp_path / "despues.png"
        worker._guardar_figura(figura, despues, dpi=150)
    finally:
        plt.close(figura)

    assert _dimensiones_png(antes) == _dimensiones_png(despues)
    assert _dimensiones_png(despues) != (600, 450)
