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

"""Pruebas directas del protocolo interno del worker (T7)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from app.schemas import ModelResult, Provenance


class _ModeloFalso:
    """Modelo mínimo con la forma que usan las figuras del DIABLO."""

    def __init__(
        self,
        loadings: dict[str, Any],
        names: dict[str, list[str]],
        x_dict: dict[str, Any] | None = None,
        y: Any = None,
    ) -> None:
        self.loadings_ = loadings
        self.names_ = names
        self.X_dict_ = x_dict if x_dict is not None else {}
        self.Y_ = y if y is not None else np.array(["wt", "ppar"])


def test_el_worker_registra_las_etapas_en_orden(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El progreso pasa por las seis etapas, después de ``queued``."""
    from app import worker

    etapas: list[str] = []
    escritura_original = worker.write_json_atomic

    def registrar(path: Path, payload: Any) -> None:
        if isinstance(payload, dict) and "stage" in payload:
            etapas.append(payload["stage"])
        escritura_original(path, payload)

    monkeypatch.setattr(worker, "write_json_atomic", registrar)
    monkeypatch.setattr(worker, "_load_blocks", lambda blocks: [])
    monkeypatch.setattr(worker, "_align_blocks", lambda loaded, ids: [])
    monkeypatch.setattr(worker, "_fit_pca", lambda blocks, n_components: [])

    resultado = ModelResult(
        model_type="PCA",
        blocks=[],
        n_components=1,
        provenance=Provenance(
            pythomics_version="prueba",
            seed=1,
            params={},
            preprocessing=[],
            created_at="2025-01-01T00:00:00+00:00",
        ),
    )
    monkeypatch.setattr(
        worker,
        "_build_result",
        lambda fitted, *, n_components, seed, bloques=None, target=None, paleta_efectiva=None, dpi: resultado,
    )

    spec = worker.JobSpec.model_validate(
        {
            "job_id": "job_0123456789ab",
            "dataset_id": "ds_0123456789ab",
            "blocks": [
                {
                    "name": "gene.csv",
                    "role": "block",
                    "path": str(tmp_path / "gene.csv"),
                    "n_samples": 1,
                    "n_variables": 1,
                    "n_numeric_variables": 1,
                    "categorical_columns": [],
                    "sample_ids": ["S1"],
                }
            ],
            "alignment": {
                "sample_ids": ["S1"],
                "discarded": {},
                "confirmed": True,
            },
            "target": None,
            "model": {
                "model_type": "PCA",
                "n_components": 1,
                "keepX": None,
                "design": None,
                "seed": 1,
            },
            "paths": {
                "spec": str(tmp_path / "spec.json"),
                "progress": str(tmp_path / "progress.json"),
                "result": str(tmp_path / "result.json"),
                "error": str(tmp_path / "error.json"),
                "log": str(tmp_path / "worker.log"),
            },
        }
    )

    worker.run_job(spec)

    assert etapas == [
        "queued",
        "load",
        "align",
        "preprocess",
        "fit",
        "transform",
        "figures",
    ]

    # RNF-3: la provenance deja constancia del pico de RAM del análisis (el
    # máximo de la memoria residente del worker, que incluye R embebida).
    # En Windows no hay forma de medirlo: queda en null, no falla.
    if sys.platform == "win32":
        assert resultado.provenance.peak_rss_mb is None
    else:
        assert resultado.provenance.peak_rss_mb is not None
        assert resultado.provenance.peak_rss_mb >= 0


def test_el_pico_de_memoria_se_mide_en_megabytes() -> None:
    """La métrica de RAM es un número en MB (nunca bytes ni KiB)."""
    from app import worker

    pico = worker._pico_rss_mb()

    if sys.platform == "win32":
        assert pico is None
    else:
        assert pico is not None
        # Un proceso de Python vivo ya usa bastante más que 1 MB.
        assert pico > 1


def test_el_modelo_recortado_deja_las_variables_mas_importantes() -> None:
    """El recorte deja las variables con mayor |loading| de cada bloque."""
    from app import worker

    # Veinticinco variables: solo las tres con mayor |loading| deben
    # quedar, y el recorte se corta en el tope de variables por bloque.
    loadings = np.zeros((25, 2))
    loadings[0, 0] = 0.9
    loadings[1, 1] = -0.8
    loadings[2, 0] = 0.7
    loadings[3:, :] = 0.01

    marco = pd.DataFrame(
        np.zeros((2, 25)),
        columns=[f"g{indice}" for indice in range(25)],
    )
    modelo = _ModeloFalso(
        {"gene.csv": loadings},
        {"gene.csv": [f"g{indice}" for indice in range(25)]},
        {"gene.csv": marco},
    )

    recortado = worker._modelo_recortado(modelo, 3, 2)

    assert recortado is not None
    # Las tres variables importantes no se pierden en el recorte, y el
    # recorte no se queda con más de las pedidas.
    assert recortado.names_["gene.csv"] == ["g0", "g2", "g1"]
    assert recortado.loadings_["gene.csv"].shape == (3, 2)
    # La biblioteca solo usa las columnas que están en el recorte.
    assert list(recortado.X_dict_["gene.csv"].columns) == ["g0", "g2", "g1"]
    # Los biomarcadores que expone son los del recorte.
    marcadores = recortado.get_biomarkers("gene.csv", comp=1)
    assert set(marcadores.index) == {"g0", "g2"}


def test_el_modelo_recortado_muestra_las_variables_tal_cual() -> None:
    """Los nombres de las variables se muestran tal cual (S1).

    La biblioteca hace únicos los identificadores por bloque: el prefijo
    del backend era redundante y además se veía en la figura.
    """
    from app import worker

    loadings = {"gene.csv": np.array([[0.9], [0.4]]), "lipid.csv": np.array([[0.8]])}
    nombres = {"gene.csv": ["TP53", "GAPDH"], "lipid.csv": ["TP53"]}
    marcos = {
        "gene.csv": pd.DataFrame([[1.0, 2.0]], columns=["TP53", "GAPDH"]),
        "lipid.csv": pd.DataFrame([[3.0]], columns=["TP53"]),
    }
    modelo = _ModeloFalso(loadings, nombres, marcos)

    recortado = worker._modelo_recortado(modelo, 5, 1)

    assert recortado is not None
    # La variable repetida conserva su nombre en los dos bloques.
    assert recortado.names_["gene.csv"] == ["TP53", "GAPDH"]
    assert recortado.names_["lipid.csv"] == ["TP53"]
    # Los dataframes quedan con los mismos nombres que los loadings: la
    # biblioteca busca las columnas por nombre.
    assert list(recortado.X_dict_["lipid.csv"].columns) == ["TP53"]


def test_los_niveles_de_clase_siguen_el_orden_de_la_biblioteca() -> None:
    """Los niveles se calculan como los calcula la biblioteca (S2).

    La biblioteca indexa ``color_y`` por nivel: si el backend los ordenara
    distinto, los colores se correrían de clase.
    """
    from app import worker

    categorias = pd.Categorical(["b", "a", "b"], categories=["b", "a"])

    # Un ``pd.Categorical`` manda: sus categorías, en su orden.
    assert worker._niveles_de_clase(categorias) == ["b", "a"]
    # Sin categorías, mandan los valores distintos ordenados.
    assert worker._niveles_de_clase(np.array(["b", "a", "b"])) == ["a", "b"]
    assert worker._niveles_de_clase(None) == []


def test_la_red_afloja_el_corte_hasta_que_hay_enlaces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si el corte estricto no deja enlaces, la red afloja el corte (S4).

    Los cortes se prueban del más estricto al más laxo y el que se usó
    queda escrito en el título de la figura.
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figura, eje = plt.subplots()
    intentos: list[dict[str, Any]] = []

    def _red_falsa(modelo: Any, **kwargs: Any) -> Any:
        intentos.append(kwargs)
        if kwargs["cutoff"] > 0.3:
            raise ValueError("ninguna correlación llega al corte")
        return figura, eje

    monkeypatch.setattr(visualizaciones, "network", _red_falsa)

    modelo = _ModeloFalso(
        {"gene.csv": np.array([[0.9], [0.4]])},
        {"gene.csv": ["g1", "g2"]},
        {"gene.csv": pd.DataFrame([[1.0, 2.0]], columns=["g1", "g2"])},
    )
    ajustado = worker._FittedDiablo(
        model=modelo,
        blocks=["gene.csv"],
        variables={"gene.csv": ["g1", "g2"]},
        classes=["wt"],
        seed=42,
        n_components=2,
        design=[[0.0]],
        keepX=None,
    )

    dibujada = worker._figura_network(
        ajustado,
        tmp_path / "network.png",
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert dibujada is not None
    assert [intento["cutoff"] for intento in intentos] == [0.5, 0.4, 0.3]
    assert intentos[-1]["title"] == "Relevance network (|r| >= 0.3)"


def test_el_circulo_no_se_dibuja_con_un_solo_componente(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Con un solo componente el círculo no se dibuja, pero el job sigue (S3).

    Es lo mismo que hace el sample plot del PCA con menos de dos
    componentes: la ausencia queda avisada en el log del worker, no es un
    fallo del trabajo.
    """
    from app import worker

    modelo = _ModeloFalso(
        {"gene.csv": np.array([[0.9], [0.4]])},
        {"gene.csv": ["g1", "g2"]},
        {"gene.csv": pd.DataFrame([[1.0, 2.0]], columns=["g1", "g2"])},
    )
    ajustado = worker._FittedDiablo(
        model=modelo,
        blocks=["gene.csv"],
        variables={"gene.csv": ["g1", "g2"]},
        classes=["wt"],
        seed=42,
        n_components=1,
        design=[[0.0]],
        keepX=None,
    )

    with caplog.at_level(logging.WARNING, logger=worker.__name__):
        figura = worker._figura_circos(
            ajustado,
            tmp_path / "circos.png",
            dpi=worker.DPI_FIGURA_POR_DEFECTO,
        )

    assert figura is None
    assert not (tmp_path / "circos.png").exists()
    assert any(
        "componente" in registro.getMessage() for registro in caplog.records
    ), [registro.getMessage() for registro in caplog.records]


def test_el_modelo_recortado_usa_nombres_posicionales_si_faltan_nombres() -> None:
    """Si R y Python discrepan en la cantidad de nombres, la figura sale igual."""
    from app import worker

    modelo = _ModeloFalso(
        {"gene.csv": np.array([[0.5, 0.2], [0.1, 0.4]])},
        {"gene.csv": ["g0"]},
    )

    recortado = worker._modelo_recortado(modelo, 5, 2)

    assert recortado is not None
    assert len(recortado.names_["gene.csv"]) == 2
    assert all(nombre.startswith("var_") for nombre in recortado.names_["gene.csv"])


def test_un_modelo_sin_loadings_no_tiene_recorte() -> None:
    """Un modelo sin loadings no aporta nada que dibujar."""
    from app import worker

    modelo = _ModeloFalso({}, {})

    assert worker._modelo_recortado(modelo, 5, 2) is None


def test_una_figura_que_falla_no_tumba_el_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si una figura falla, el job sigue y devuelve las demás.

    El análisis ya está hecho: perder una figura es preferible a perder el
    trabajo.
    """
    from app import worker
    from app.schemas import Figure

    ajustado = worker._FittedDiablo(
        model=_ModeloFalso({}, {}),
        blocks=["gene.csv"],
        variables={"gene.csv": ["g1"]},
        classes=["wt"],
        seed=42,
        n_components=2,
        design=[[0.0]],
        keepX=None,
    )

    def _figura_buena(kind: str):
        def _dibujar(fitted: Any, ruta: Path, *, dpi: int) -> Figure:
            return Figure(
                kind=kind,
                path=ruta.name,
                name=ruta.stem,
                mime="image/png",
            )

        return _dibujar

    def _figura_rota(fitted: Any, ruta: Path, *, dpi: int) -> Figure:
        raise RuntimeError("no hay memoria")

    monkeypatch.setattr(worker, "_figura_biomarkers", _figura_buena("biomarkers"))
    monkeypatch.setattr(worker, "_figura_heatmap", _figura_rota)
    monkeypatch.setattr(worker, "_figura_network", _figura_buena("network"))
    monkeypatch.setattr(worker, "_figura_circos", _figura_buena("circos"))

    figuras, avisos = worker._build_diablo_figures(
        ajustado, tmp_path, dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    assert [figura.kind for figura in figuras] == [
        "biomarkers",
        "network",
        "circos",
    ]
    # Y la figura que falta queda avisada, con su nombre (S2.1).
    assert [aviso.detail["figure"] for aviso in avisos] == ["heatmap"]


def test_si_todas_las_figuras_fallan_el_job_no_tumba(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ni siquiera un fallo de todas las figuras puede tumbar el job."""
    from app import worker

    ajustado = worker._FittedDiablo(
        model=_ModeloFalso({}, {}),
        blocks=["gene.csv"],
        variables={"gene.csv": ["g1"]},
        classes=["wt"],
        seed=42,
        n_components=2,
        design=[[0.0]],
        keepX=None,
    )

    def _figura_rota(fitted: Any, ruta: Path, *, dpi: int) -> Any:
        raise RuntimeError("no hay memoria")

    for nombre in (
        "_figura_biomarkers",
        "_figura_heatmap",
        "_figura_network",
        "_figura_circos",
    ):
        monkeypatch.setattr(worker, nombre, _figura_rota)

    figuras, avisos = worker._build_diablo_figures(
        ajustado, tmp_path, dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    assert figuras == []
    assert len(avisos) == 4
