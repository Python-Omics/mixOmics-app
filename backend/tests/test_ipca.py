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

"""La familia PCA independiente en la app (iPCA y siPCA).

El ``iPCA`` es la PCA de componentes independientes y el ``siPCA`` su
variante sparse. Los dos son **no supervisados** (no piden variable de clase)
y se ajustan **una vez por bloque**, como el ``sPCA``: la biblioteca los
implementa en Python puro (no necesitan R) y son mono-bloque.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from app.api import app


def _esperar_job(
    client: Any, job_id: str, *, timeout_s: float = 30.0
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


def _bloque_de_variables(n: int = 24, variables: int = 6) -> str:
    lineas = ["sample," + ",".join(f"v{i}" for i in range(variables))]
    for indice in range(n):
        valores = [f"{(indice % 2) * 2.0 + j * 0.01:.4f}" for j in range(variables)]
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


def test_el_ipca_corre_sin_pedir_clase(client: Any, write_block: Any) -> None:
    """No es supervisado: el target es opcional."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "iPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]
    assert resultado["model_type"] == "iPCA"
    assert resultado["blocks"] == ["genes.csv"]
    assert len(resultado["scores"]["genes.csv"]) == 24
    assert len(resultado["loadings"]["genes.csv"]) == 6 * 2
    assert resultado["explained_variance_ratio"] is not None
    assert len(resultado["explained_variance_ratio"]) == 2


def test_el_ipca_declara_los_parametros_del_ajuste(
    client: Any, write_block: Any
) -> None:
    """La provenance dice qué se ajustó (S6)."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "iPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    params = job["result"]["provenance"]["params"]
    assert params["model_type"] == "iPCA"
    assert params["estimator"] == "ipca"
    assert params["n_components"] == 2
    assert params["mode"] == "deflation"
    assert params["fun"] == "logcosh"
    assert params["scale"] is False
    assert params["max_iter"] == 200
    assert params["tol"] == 1e-4
    assert params["blocks"] == ["genes.csv"]
    # El iPCA no selecciona variables: no declara keep_x.
    assert "keep_x" not in params


def test_el_ipca_trae_la_curtosis_y_las_matrices_de_mezcla(
    client: Any, write_block: Any
) -> None:
    """Las tres claves propias de la familia iPCA (S4)."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "iPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]

    # La curtosis es por componente y los nombres son IPC1, IPC2 (R).
    assert list(resultado["kurtosis"]) == ["IPC1", "IPC2"]
    assert all(isinstance(valor, float) for valor in resultado["kurtosis"].values())

    # Las matrices de mezcla y de desmezcla son component x component.
    assert len(resultado["mixing"]) == 2
    assert all(len(fila) == 2 for fila in resultado["mixing"])
    assert len(resultado["unmixing"]) == 2
    assert all(len(fila) == 2 for fila in resultado["unmixing"])


def test_el_ipca_dibuja_las_tres_figuras(client: Any, write_block: Any) -> None:
    """Sample plot (por bloque), loading plot y círculo de variables."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "iPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    kinds = {figura["kind"] for figura in job["result"]["figures"]}
    assert kinds == {"pca", "biomarkers", "variables"}, kinds
    assert job["result"].get("warnings") == [], job["result"].get("warnings")


def test_el_ipca_dibuja_las_figuras_de_cada_bloque(
    client: Any, write_block: Any
) -> None:
    """Cada bloque tiene sus figuras: si no, sus variables no se ven."""
    dataset_id = _receta(client, write_block, segundo_bloque=True)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "iPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    nombres = {figura["name"] for figura in job["result"]["figures"]}
    for bloque in ("genes", "lipidos"):
        assert f"scores_{bloque}" in nombres, nombres
        assert f"biomarkers_{bloque}" in nombres, nombres
        assert f"variables_{bloque}" in nombres, nombres
    assert job["result"].get("warnings") == [], job["result"].get("warnings")


def test_el_ipca_admite_varios_bloques(client: Any, write_block: Any) -> None:
    """Como el sPCA, el iPCA se ajusta una vez por bloque."""
    dataset_id = _receta(client, write_block, segundo_bloque=True)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "iPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    assert job["result"]["blocks"] == ["genes.csv", "lipidos.csv"]


def test_el_sipca_admite_el_keepx_por_bloque(
    client: Any, write_block: Any
) -> None:
    """El siPCA selecciona variables: el keepX es de cada bloque (S3)."""
    dataset_id = _receta(client, write_block, segundo_bloque=True)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "siPCA",
            "n_components": 2,
            "keepX": {"genes.csv": [3, 3], "lipidos.csv": [2, 2]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]
    assert resultado["model_type"] == "siPCA"
    assert resultado["blocks"] == ["genes.csv", "lipidos.csv"]
    params = resultado["provenance"]["params"]
    assert params["estimator"] == "sipca"
    assert params["keep_x"] == {"genes.csv": [3, 3], "lipidos.csv": [2, 2]}


def test_un_keepx_de_otra_longitud_se_rechaza(
    client: Any, write_block: Any
) -> None:
    """La lista tiene que tener un valor por componente."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "siPCA",
            "n_components": 2,
            "keepX": {"genes.csv": [3]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "failed", job
    assert job["error"]["detail"]["reason"] == "keepx_length_mismatch"


def test_la_familia_ipca_no_necesita_r(client: Any) -> None:
    """Es Python puro: no depende de R ni de mixOmics."""
    from app import capabilities as capabilities_mod

    capabilities = capabilities_mod.probe_capabilities()

    assert "iPCA" in capabilities.models
    assert "siPCA" in capabilities.models


def test_el_contrato_declara_los_dos_modelos() -> None:
    """El contrato compartido tiene una entrada por modelo (S8)."""
    contrato = json.loads(
        (Path(__file__).with_name("contract.json")).read_text(encoding="utf-8")
    )
    por_nombre = {peticion["name"]: peticion for peticion in contrato["requests"]}

    assert "runModelIpca" in por_nombre
    assert "runModelSipca" in por_nombre

    ipca = por_nombre["runModelIpca"]["body"]
    assert ipca["model_type"] == "iPCA"
    # El iPCA no pide variable de clase.
    assert "target" not in ipca

    sipca = por_nombre["runModelSipca"]["body"]
    assert sipca["model_type"] == "siPCA"
    assert "target" not in sipca
    assert sipca["keepX"]


def test_el_reporte_conoce_los_dos_modelos() -> None:
    """La tabla de figuras clave los cubre (S7)."""
    from app.report.figuras import MODELOS, figuras_clave

    for nombre in ("iPCA", "siPCA"):
        assert nombre in MODELOS, MODELOS.keys()
        claves = {figura.clave for figura in figuras_clave(nombre)}
        assert claves == {"pca", "biomarkers", "variables"}, (nombre, claves)


# ---------------------------------------------------------------------------
# Las unidades, en proceso
#
# El job corre en un subproceso que pytest-cov no ve: si el iPCA solo se
# probara por la API, su código no contaría para la cobertura.
# ---------------------------------------------------------------------------


def test_las_unidades_del_ipca_en_proceso(client: Any, write_block: Any) -> None:
    """El ajuste y el resultado, llamados directamente."""
    from app.worker import _fit_ipca, _resultado_ipca

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    from app.worker import _load_blocks

    bloques = _load_blocks(list(receta.blocks))

    ajustes = _fit_ipca(
        bloques,
        n_components=2,
        keepX=None,
        seed=42,
        sparse=False,
    )
    assert len(ajustes) == 1
    assert ajustes[0].block_name == "genes.csv"
    assert ajustes[0].keep_x == []

    resultado = _resultado_ipca(
        ajustes,
        n_components=2,
        seed=42,
        bloques=bloques,
        dpi=150,
    )
    assert resultado.model_type == "iPCA"
    assert len(resultado.scores["genes.csv"]) == 24
    assert len(resultado.loadings["genes.csv"]) == 6 * 2
    assert resultado.explained_variance_ratio is not None
    assert len(resultado.explained_variance_ratio) == 2
    assert list(resultado.kurtosis) == ["IPC1", "IPC2"]
    assert len(resultado.mixing) == 2
    assert len(resultado.unmixing) == 2
    assert resultado.provenance.params["estimator"] == "ipca"
    assert resultado.provenance.params["scale"] is False


def test_las_variables_del_modelo_se_llaman_como_en_el_bloque(
    client: Any,
    write_block: Any,
) -> None:
    """El modelo lleva los nombres reales: sin eso las figuras salen V1, V2...

    El ajuste de la familia PCA de la biblioteca es sobre la matriz y no
    recibe los nombres, asi que quedan posicionales. Las figuras los toman
    del modelo, no del resultado.
    """
    from app.worker import _fit_ipca

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    from app.worker import _load_blocks

    bloques = _load_blocks(list(receta.blocks))
    ajustes = _fit_ipca(bloques, n_components=2, keepX=None, seed=42, sparse=False)

    modelo = ajustes[0].model
    assert list(modelo.names["X"]) == ajustes[0].variables
    assert list(modelo.loadings["X"].index) == ajustes[0].variables


def test_las_unidades_del_sipca_en_proceso(client: Any, write_block: Any) -> None:
    """El siPCA toma el keepX del bloque y lo deja en la provenance."""
    from app.worker import _fit_ipca, _resultado_ipca

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    from app.worker import _load_blocks

    bloques = _load_blocks(list(receta.blocks))

    ajustes = _fit_ipca(
        bloques,
        n_components=2,
        keepX={"genes.csv": [3, 4]},
        seed=42,
        sparse=True,
    )
    assert ajustes[0].keep_x == [3, 4]

    resultado = _resultado_ipca(
        ajustes,
        n_components=2,
        seed=42,
        bloques=bloques,
        dpi=150,
    )
    assert resultado.model_type == "siPCA"
    assert resultado.provenance.params["keep_x"] == {"genes.csv": [3, 4]}
    assert resultado.provenance.params["estimator"] == "sipca"


def test_el_keep_x_por_bloque_rechaza_otra_longitud() -> None:
    """La lista tiene que tener un valor por componente."""
    from app.errors import PythomicsError
    from app.worker import _keep_x_por_bloque

    with pytest.raises(PythomicsError) as error:
        _keep_x_por_bloque({"genes.csv": [1]}, "genes.csv", 2)

    assert error.value.detail["reason"] == "keepx_length_mismatch"
    assert _keep_x_por_bloque(None, "genes.csv", 2) == []
    assert _keep_x_por_bloque({"otro.csv": [1, 2]}, "genes.csv", 2) == []
