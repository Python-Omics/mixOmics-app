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

"""El sPCA en la app (P14).

Es el PCA con selección de variables: cada componente queda con unas pocas
variables. A diferencia del sPLS-DA y el DIABLO, **no es supervisado**: no
pide variable de clase. Es Python puro (no necesita R) y admite varios bloques
de variables, cada uno con su ``keepX``.
"""

from __future__ import annotations

import time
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


def test_el_spca_corre_sin_pedir_clase(client: Any, write_block: Any) -> None:
    """No es supervisado: el target es opcional."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]
    assert resultado["model_type"] == "sPCA"
    assert resultado["blocks"] == ["genes.csv"]
    assert len(resultado["scores"]["genes.csv"]) == 24
    assert len(resultado["loadings"]["genes.csv"]) == 6 * 2
    assert resultado["explained_variance_ratio"] is not None
    assert len(resultado["explained_variance_ratio"]) == 2


def test_el_spca_dibuja_las_tres_figuras(client: Any, write_block: Any) -> None:
    """Sample plot (por bloque), loading plot y círculo de variables."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPCA",
            "n_components": 2,
            "keepX": {"genes.csv": [3, 4]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    kinds = {figura["kind"] for figura in job["result"]["figures"]}
    assert kinds == {"pca", "biomarkers", "variables"}, kinds
    assert job["result"].get("warnings") == [], job["result"].get("warnings")


def test_el_spca_dibuja_las_figuras_de_cada_bloque(
    client: Any, write_block: Any
) -> None:
    """Cada bloque tiene sus figuras: si no, sus variables no se ven.

    El sPCA se ajusta una vez por bloque, así que el loading plot y el
    círculo del primer bloque dejarían a los demás sin ninguna figura.
    """
    dataset_id = _receta(client, write_block, segundo_bloque=True)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPCA",
            "n_components": 2,
            "keepX": {"genes.csv": [3, 3], "lipidos.csv": [2, 2]},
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


def test_el_spca_admite_varios_bloques(client: Any, write_block: Any) -> None:
    """A diferencia del sPLS-DA, el sPCA es multi-bloque."""
    dataset_id = _receta(client, write_block, segundo_bloque=True)

    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "sPCA",
            "n_components": 2,
            "keepX": {"genes.csv": [3, 3], "lipidos.csv": [2, 2]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    assert job["result"]["blocks"] == ["genes.csv", "lipidos.csv"]
    params = job["result"]["provenance"]["params"]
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
            "model_type": "sPCA",
            "n_components": 2,
            "keepX": {"genes.csv": [3]},
        },
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar_job(client, aceptado.json()["job_id"])

    assert job["status"] == "failed", job
    assert job["error"]["detail"]["reason"] == "keepx_length_mismatch"


def test_el_spca_no_necesita_r(client: Any) -> None:
    """Es Python puro: no depende de R ni de mixOmics."""
    from app import capabilities as capabilities_mod

    capabilities = capabilities_mod.probe_capabilities()

    assert "sPCA" in capabilities.models


# ---------------------------------------------------------------------------
# Las unidades, en proceso
#
# El job corre en un subproceso que pytest-cov no ve: si el sPCA solo se
# probara por la API, su código no contaría para la cobertura.
# ---------------------------------------------------------------------------


def test_las_unidades_del_spca_en_proceso(client: Any, write_block: Any) -> None:
    """El ajuste y el resultado, llamados directamente."""
    from app.worker import _fit_spca, _resultado_spca

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    from app.worker import _load_blocks

    bloques = _load_blocks(list(receta.blocks))

    ajustes = _fit_spca(
        bloques,
        n_components=2,
        keepX={"genes.csv": [3, 4]},
        seed=42,
    )
    assert len(ajustes) == 1
    assert ajustes[0].block_name == "genes.csv"
    assert ajustes[0].keep_x == [3, 4]

    resultado = _resultado_spca(
        ajustes,
        n_components=2,
        seed=42,
        bloques=bloques,
        dpi=150,
    )
    assert resultado.model_type == "sPCA"
    assert len(resultado.scores["genes.csv"]) == 24
    assert len(resultado.loadings["genes.csv"]) == 6 * 2
    assert resultado.explained_variance_ratio is not None
    assert len(resultado.explained_variance_ratio) == 2
    assert resultado.provenance.params["keep_x"] == {"genes.csv": [3, 4]}
    assert resultado.provenance.params["scale"] is True


def test_el_keep_x_por_bloque_rechaza_otra_longitud() -> None:
    """La lista tiene que tener un valor por componente."""
    from app.errors import PythomicsError
    from app.worker import _keep_x_por_bloque

    with pytest.raises(PythomicsError) as error:
        _keep_x_por_bloque({"genes.csv": [1]}, "genes.csv", 2)

    assert error.value.detail["reason"] == "keepx_length_mismatch"
    assert _keep_x_por_bloque(None, "genes.csv", 2) == []
    assert _keep_x_por_bloque({"otro.csv": [1, 2]}, "genes.csv", 2) == []
