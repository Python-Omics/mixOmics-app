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

"""La PCA clásica en la app: el mismo trío de figuras que el sPCA.

La PCA se ajusta **una vez por bloque** (como el sPCA y la familia iPCA),
así que cada bloque de variables tiene su sample plot, su loading plot y su
círculo de variables. El estimador (``NipalsPCA``) no tiene la forma que
esperan las figuras de la biblioteca: el app la arma con un adaptador.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import pytest

from app.api import app

#: Los nombres reales de las variables del bloque de prueba.
VARIABLES = ["GABBR1", "ACAD8", "SCD1", "CD36", "FASN", "PPARG"]


def _esperar_job(
    client: Any, job_id: str, *, timeout_s: float = 60.0
) -> dict[str, Any]:
    """Espera a que un job alcance un estado terminal y devuelve su JSON."""
    limite = time.monotonic() + timeout_s
    ultimo: dict[str, Any] = {}
    while time.monotonic() < limite:
        respuesta = client.get(f"/v1/jobs/{job_id}/")
        assert respuesta.status_code == 200, respuesta.text
        ultimo = respuesta.json()
        if ultimo["status"] in {"completed", "failed", "cancelled"}:
            return ultimo
        time.sleep(0.05)
    return ultimo


def _bloque_de_variables(n: int = 24) -> str:
    lineas = ["sample," + ",".join(VARIABLES)]
    for indice in range(n):
        valores = [
            f"{(indice % 2) * 2.0 + (columna % 3) * 0.5 + indice * 0.01 * (columna + 1):.4f}"
            for columna in range(len(VARIABLES))
        ]
        lineas.append(f"S{indice}," + ",".join(valores))
    return "\n".join(lineas) + "\n"


def _receta(client: Any, write_block: Any, *, segundo_bloque: bool = False) -> str:
    """La receta: un bloque de variables (y otro, opcional)."""
    write_block("genes.csv", _bloque_de_variables())
    bloques = [{"name": "genes.csv", "role": "block"}]
    if segundo_bloque:
        write_block("lipidos.csv", _bloque_de_variables())
        bloques.append({"name": "lipidos.csv", "role": "block"})

    dataset = client.post("/v1/datasets/", json={"blocks": bloques})
    assert dataset.status_code == 201, dataset.text
    dataset_id = dataset.json()["id"]

    alineacion = client.post(
        f"/v1/datasets/{dataset_id}/align/",
        json={"blocks": [b["name"] for b in bloques], "confirmed": True},
    )
    assert alineacion.status_code == 200, alineacion.text
    return dataset_id


def test_la_pca_dibuja_el_trio_de_figuras_por_bloque(
    client: Any, write_block: Any
) -> None:
    """Cada bloque tiene su sample plot, su loading plot y su círculo."""
    dataset_id = _receta(client, write_block, segundo_bloque=True)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "PCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    figuras = job["result"]["figures"]
    kinds = {figura["kind"] for figura in figuras}
    assert kinds == {"pca", "biomarkers", "variables"}, kinds
    nombres = {figura["name"] for figura in figuras}
    for bloque in ("genes", "lipidos"):
        assert f"scores_{bloque}" in nombres, nombres
        assert f"biomarkers_{bloque}" in nombres, nombres
        assert f"variables_{bloque}" in nombres, nombres
    assert job["result"].get("warnings") == [], job["result"].get("warnings")


def test_con_un_solo_componente_no_hay_plano_para_el_sample_plot(
    client: Any, write_block: Any
) -> None:
    """Un componente no da plano: el análisis no se pierde por eso."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "PCA",
            "n_components": 1,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    nombres = {figura["name"] for figura in job["result"]["figures"]}
    assert "scores_genes" not in nombres, nombres
    assert "variables_genes" not in nombres, nombres
    # El resultado sigue intacto: lo que falta son las figuras.
    assert len(job["result"]["scores"]["genes.csv"]) == 24


def test_el_sample_plot_y_el_circulo_no_se_dibujan_con_un_solo_componente(
    client: Any,
    write_block: Any,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Con un solo componente no hay plano, y queda avisado en el log."""
    from app import worker

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    bloques = worker._load_blocks(list(receta.blocks))

    ajustes = worker._fit_pca(bloques, n_components=1)
    metadata, _ = worker._metadata_figura(
        bloques, None, [f"S{indice}" for indice in range(24)]
    )

    with caplog.at_level(logging.WARNING, logger="app.worker"):
        figuras, avisos = worker._build_figures(
            ajustes, metadata, None, tmp_path, dpi=150
        )

    nombres = {figura.name for figura in figuras}
    assert "scores_genes" not in nombres, nombres
    assert "variables_genes" not in nombres, nombres
    assert avisos == []
    assert "componente" in caplog.text


def test_una_figura_que_falla_no_tumba_el_job(
    client: Any,
    write_block: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si el círculo no se puede dibujar, el job sigue y queda aviso.

    Es el mismo patrón de respaldo del sPCA y del iPCA: se pierde la
    figura, no el análisis.
    """
    from app import worker

    def _rota(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("no se pudo dibujar el círculo")

    monkeypatch.setattr(worker, "_figura_variables", _rota)

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    bloques = worker._load_blocks(list(receta.blocks))

    ajustes = worker._fit_pca(bloques, n_components=2)
    metadata, _ = worker._metadata_figura(
        bloques, None, [f"S{indice}" for indice in range(24)]
    )

    figuras, avisos = worker._build_figures(
        ajustes, metadata, None, tmp_path, dpi=150
    )

    nombres = {figura.name for figura in figuras}
    assert "scores_genes" in nombres, nombres
    assert "biomarkers_genes" in nombres, nombres
    assert "variables_genes" not in nombres, nombres
    assert [aviso.detail["figure"] for aviso in avisos] == ["variables_genes"]
    assert avisos[0].code == "W_FIGURE_RENDER_FAILED"


def test_el_loading_plot_muestra_los_nombres_reales_de_las_variables(
    client: Any,
    write_block: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Las etiquetas del loading plot son las del bloque, no X1, X2...

    Y el rótulo del eje dice el bloque: el del loading plot, no "X".
    """
    from app import worker

    dibujadas: list[Any] = []
    monkeypatch.setattr(
        worker,
        "_guardar_figura",
        lambda figura, ruta, dpi: dibujadas.append(figura),
    )

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    bloques = worker._load_blocks(list(receta.blocks))

    ajustes = worker._fit_pca(bloques, n_components=2)
    modelo = worker._adaptar_pca(ajustes[0])

    worker._figura_loadings(
        modelo, "genes.csv", tmp_path / "biomarkers_genes.png", dpi=150
    )

    ejes = dibujadas[0].axes[0]
    assert {etiqueta.get_text() for etiqueta in ejes.get_yticklabels()} == set(
        VARIABLES
    )
    assert "genes.csv" in ejes.get_xlabel()


def test_el_modelo_de_la_pca_tiene_la_forma_de_un_resultado_de_la_biblioteca(
    client: Any, write_block: Any
) -> None:
    """El adaptador expone lo que las figuras de la biblioteca leen."""
    from app import worker

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    bloques = worker._load_blocks(list(receta.blocks))

    ajustes = worker._fit_pca(bloques, n_components=2)
    modelo = worker._adaptar_pca(ajustes[0])

    assert modelo.ncomp == 2
    assert modelo.X.shape == (24, len(VARIABLES))
    # La familia PCA de la biblioteca guarda todo bajo la clave "X".
    assert list(modelo.loadings["X"].index) == VARIABLES
    assert list(modelo.variates["X"].index)[:2] == ["S0", "S1"]
    assert list(modelo.names["X"]) == VARIABLES
    assert list(modelo.names["var"]) == VARIABLES
    assert list(modelo.names["sample"])[:2] == ["S0", "S1"]
    # La PCA no es discriminante: no hay clases ni matriz de indicadores.
    assert not hasattr(modelo, "classes")
    assert not hasattr(modelo, "ind_mat")


def test_el_reporte_de_la_pca_pide_las_tres_figuras_clave() -> None:
    """La regla del reporte pide el trío, como en el sPCA."""
    from app.report.figuras import figuras_clave

    assert [figura.clave for figura in figuras_clave("PCA")] == [
        "pca",
        "biomarkers",
        "variables",
    ]
