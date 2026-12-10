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

"""El sPLS-DA en la app (P13).

Es el RF-7 del MVP: el sPLS-DA de la biblioteca (Python puro, sin R) como
tercer modelo del contrato. Estos tests fijan las reglas del feature:

* es **supervisado**: sin variable de clase la solicitud se rechaza;
* es **mono-bloque**: con dos bloques de variables se rechaza;
* el resultado usa las **claves que la app ya lee** (scores, loadings,
  biomarkers, explained_variance_ratio): no se agrega ninguna nueva;
* el ``keepX`` de la app (por bloque) se mapea al ``keep_x`` de la biblioteca
  (un valor por componente).
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from app.api import app


def _esperar_job(client: Any, job_id: str, *, timeout_s: float = 30.0) -> dict[str, Any]:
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


def _bloque_con_clases(n: int = 24, variables: int = 6) -> str:
    """Un bloque numérico con una separación clara entre dos clases."""
    lineas = ["sample," + ",".join(f"v{i}" for i in range(variables))]
    for indice in range(n):
        grupo = "A" if indice < n // 2 else "B"
        valores = [
            f"{(3.0 if grupo == 'A' else -3.0) + indice * 0.01 * (j + 1):.4f}"
            for j in range(variables)
        ]
        lineas.append(f"S{indice}," + ",".join(valores))
    return "\n".join(lineas) + "\n"


def _meta_con_clases(n: int = 24) -> str:
    lineas = ["sample,grupo"]
    for indice in range(n):
        lineas.append(f"S{indice}," + ("A" if indice < n // 2 else "B"))
    return "\n".join(lineas) + "\n"


def _receta_con_clase(
    client: Any,
    write_block: Any,
    *,
    segundo_bloque: bool = False,
) -> str:
    """Crea la receta de un bloque de variables + la tabla de clases."""
    write_block("genes.csv", _bloque_con_clases())
    write_block("meta.csv", _meta_con_clases())
    bloques = [
        {"name": "genes.csv", "role": "block"},
        {"name": "meta.csv", "role": "metadata"},
    ]
    if segundo_bloque:
        write_block("lipidos.csv", _bloque_con_clases())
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


def test_el_splsda_corre_y_usa_las_claves_del_contrato(
    client: Any, write_block: Any
) -> None:
    """El sPLS-DA completa y su resultado tiene las claves de siempre."""
    dataset_id = _receta_con_clase(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
            "target": {"block": "meta.csv", "column": "grupo"},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]
    assert resultado["model_type"] == "sPLS-DA"
    assert resultado["blocks"] == ["genes.csv"]
    assert resultado["n_components"] == 2
    # Las claves que el reporte y la UI ya leen.
    assert len(resultado["scores"]["genes.csv"]) == 24
    assert len(resultado["loadings"]["genes.csv"]) == 6 * 2
    assert resultado["explained_variance_ratio"] is not None
    assert len(resultado["explained_variance_ratio"]) == 2
    assert isinstance(resultado["biomarkers"], list)
    # La provenance registra lo que se ejecutó.
    params = resultado["provenance"]["params"]
    assert params["model_type"] == "sPLS-DA"
    assert params["scale"] is True
    assert params["n_components"] == 2
    assert params["classes"] == ["A", "B"]


def test_el_splsda_sin_clase_se_rechaza(client: Any, write_block: Any) -> None:
    """Es supervisado: sin variable de clase no hay a qué preguntar."""
    dataset_id = _receta_con_clase(client, write_block)

    respuesta = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
        },
    )

    assert respuesta.status_code == 422, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_TARGET_COLUMN_MISSING"


def test_el_splsda_con_dos_bloques_se_rechaza(
    client: Any, write_block: Any
) -> None:
    """El sPLS-DA es mono-bloque: la app lo dice, no lo ajusta a medias."""
    dataset_id = _receta_con_clase(client, write_block, segundo_bloque=True)

    respuesta = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
            "target": {"block": "meta.csv", "column": "grupo"},
        },
    )

    assert respuesta.status_code == 202, respuesta.text
    job = _esperar_job(client, respuesta.json()["job_id"])

    assert job["status"] == "failed", job
    error = job["error"]
    assert error["code"] == "E_ANALYSIS_FAILED"
    assert error["detail"]["reason"] == "splsda_is_single_block"


def test_el_keepx_de_la_app_se_mapea_al_keep_x_de_la_biblioteca(
    client: Any, write_block: Any
) -> None:
    """El ``keepX`` viaja por bloque; la biblioteca toma un vector."""
    dataset_id = _receta_con_clase(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
            "target": {"block": "meta.csv", "column": "grupo"},
            "keepX": {"genes.csv": [2, 3]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    params = job["result"]["provenance"]["params"]
    assert params["keep_x"] == [2, 3]


def test_un_keepx_de_otra_longitud_se_rechaza(
    client: Any, write_block: Any
) -> None:
    """La lista tiene que tener un valor por componente."""
    dataset_id = _receta_con_clase(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
            "target": {"block": "meta.csv", "column": "grupo"},
            "keepX": {"genes.csv": [2]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "failed", job
    assert job["error"]["detail"]["reason"] == "keepx_length_mismatch"


def test_el_splsda_no_necesita_r(client: Any, write_block: Any) -> None:
    """Es Python puro: el job no toca R (a diferencia del DIABLO)."""
    from app import capabilities as capabilities_mod

    capabilities = capabilities_mod.probe_capabilities()
    assert "sPLS-DA" in capabilities.models


# ---------------------------------------------------------------------------
# Las unidades, en proceso
#
# El job corre en un subproceso que pytest-cov no ve: si el sPLS-DA solo se
# probara por la API, su código no contaría para la cobertura y el número
# del módulo bajaría sin que nadie lo note. Estos tests llaman a las
# funciones directamente.
# ---------------------------------------------------------------------------


def _bloques_de_prueba(
    client: Any,
    write_block: Any,
    *,
    segundo_bloque: bool = False,
) -> list[Any]:
    """Los bloques ya cargados, como los que arma el worker.

    Las referencias salen de la receta que crea la API: es la misma forma
    que usa el job, sin duplicar el formato del ``BlockRef``.
    """
    from app.worker import _load_blocks

    write_block("genes.csv", _bloque_con_clases())
    write_block("meta.csv", _meta_con_clases())
    bloques = [
        {"name": "genes.csv", "role": "block"},
        {"name": "meta.csv", "role": "metadata"},
    ]
    if segundo_bloque:
        write_block("lipidos.csv", _bloque_con_clases())
        bloques.append({"name": "lipidos.csv", "role": "block"})

    dataset = client.post("/v1/datasets/", json={"blocks": bloques})
    assert dataset.status_code == 201, dataset.text
    receta = app.state.DATASET_STORE.get(dataset.json()["id"])
    return _load_blocks(list(receta.blocks))


def test_las_unidades_del_splsda_en_proceso(client: Any, write_block: Any) -> None:
    """El ajuste y el resultado, llamados directamente."""
    from app.schemas import TargetSpec
    from app.worker import _fit_splsda, _resultado_splsda

    bloques = _bloques_de_prueba(client, write_block)
    target = TargetSpec(block="meta.csv", column="grupo")

    ajuste = _fit_splsda(
        bloques,
        target,
        n_components=2,
        keepX={"genes.csv": [3, 4]},
        seed=42,
    )
    assert ajuste.block_name == "genes.csv"
    assert ajuste.keep_x == [3, 4]
    assert ajuste.classes == ["A", "B"]

    resultado = _resultado_splsda(
        ajuste,
        n_components=2,
        seed=42,
        bloques=bloques,
        target=target,
        dpi=150,
    )
    assert resultado.model_type == "sPLS-DA"
    assert len(resultado.scores["genes.csv"]) == 24
    assert len(resultado.loadings["genes.csv"]) == 6 * 2
    assert resultado.explained_variance_ratio is not None
    assert resultado.biomarkers, "el modelo tiene que seleccionar biomarcadores"
    assert resultado.provenance.params["keep_x"] == [3, 4]
    assert resultado.provenance.params["scale"] is True


def test_las_matrices_del_splsda_rechazan_dos_bloques(client: Any, write_block: Any) -> None:
    """Mono-bloque: con dos bloques de variables no hay modelo."""
    from app.errors import PythomicsError
    from app.schemas import TargetSpec
    from app.worker import _matrices_splsda

    bloques = _bloques_de_prueba(client, write_block, segundo_bloque=True)
    target = TargetSpec(block="meta.csv", column="grupo")

    with pytest.raises(PythomicsError) as error:
        _matrices_splsda(bloques, target)

    assert error.value.code.value == "E_ANALYSIS_FAILED"
    assert error.value.detail["reason"] == "splsda_is_single_block"


def test_el_keep_x_rechaza_una_lista_de_otra_longitud() -> None:
    """La lista tiene que tener un valor por componente."""
    from app.errors import PythomicsError
    from app.worker import _keep_x_de_splsda

    with pytest.raises(PythomicsError) as error:
        _keep_x_de_splsda({"genes.csv": [1]}, "genes.csv", 2)

    assert error.value.detail["reason"] == "keepx_length_mismatch"


def test_el_keep_x_de_otro_bloque_no_se_usa() -> None:
    """El keepX de un bloque que no es el del modelo no se aplica."""
    from app.worker import _keep_x_de_splsda

    assert _keep_x_de_splsda({"otro.csv": [1, 2]}, "genes.csv", 2) == []
    assert _keep_x_de_splsda(None, "genes.csv", 2) == []


def test_el_splsda_con_paleta_dibuja_las_dos_figuras(
    client: Any, write_block: Any
) -> None:
    """Con paleta del proyecto, el sample plot igual se dibuja.

    El plot de Individuos recibe los colores como **secuencia**, en el orden
    de las clases: con un dict, `list(colors)` devuelve los nombres de las
    clases y matplotlib los toma por colores (la figura se pierde y queda el
    aviso). Es el caso real de una receta con paleta.
    """
    dataset_id = _receta_con_clase(client, write_block)

    paleta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={
            "block_colors": {"genes.csv": "#e6194b"},
            "group_colors": {"A": "tab:blue", "B": "#3cb44b"},
        },
    )
    assert paleta.status_code == 200, paleta.text

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
            "target": {"block": "meta.csv", "column": "grupo"},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]
    nombres = {figura["name"] for figura in resultado["figures"]}
    assert "scores" in nombres, resultado["figures"]
    assert "biomarkers" in nombres, resultado["figures"]
    assert resultado.get("warnings") == [], resultado.get("warnings")


def test_el_splsda_dibuja_las_tres_figuras(client: Any, write_block: Any) -> None:
    """Sample plot, loading plot y círculo de variables.

    El círculo es propio de la app: el ``plot_var`` de la biblioteca dibuja
    todas las variables que el modelo seleccionó con su nombre, y con un
    keepX de 50 el resultado es ilegible.
    """
    dataset_id = _receta_con_clase(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPLS-DA",
            "n_components": 2,
            "target": {"block": "meta.csv", "column": "grupo"},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    kinds = {figura["kind"] for figura in job["result"]["figures"]}
    assert kinds == {"pca", "biomarkers", "variables"}, kinds
    for figura in job["result"]["figures"]:
        assert figura["mime"] == "image/png"
        assert figura["width"] and figura["height"]
