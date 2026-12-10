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

"""El RCC en la app (correlación canónica regularizada).

El RCC relaciona **dos bloques** de variables (X contra Y): no se apoya en
una variable de clase y no selecciona variables (no hay ``keepX``). El
ajuste es **uno solo**, con los dos bloques, y no necesita R.

La app usa la API de la biblioteca tal cual (``pythomics.models.rcc``): la
librería no se toca (S12).
"""

from __future__ import annotations

from typing import Any, Callable

import pytest

from app.api import app


# ---------------------------------------------------------------------------
# Los bloques de la receta
# ---------------------------------------------------------------------------


def _bloque_de_variables(n: int = 24, variables: int = 6) -> str:
    """Un bloque de variables con una fila por muestra."""
    lineas = ["sample," + ",".join(f"v{i}" for i in range(variables))]
    for indice in range(n):
        valores = [f"{(indice % 2) * 2.0 + j * 0.01:.4f}" for j in range(variables)]
        lineas.append(f"S{indice}," + ",".join(valores))
    return "\n".join(lineas) + "\n"


def _bloque_de_lipidos(n: int = 24, variables: int = 6) -> str:
    """El segundo bloque: otro patrón, para que no sea una copia del primero."""
    lineas = ["sample," + ",".join(f"l{i}" for i in range(variables))]
    for indice in range(n):
        valores = [f"{(indice % 3) * 1.5 + j * 0.02:.4f}" for j in range(variables)]
        lineas.append(f"S{indice}," + ",".join(valores))
    return "\n".join(lineas) + "\n"


def _receta(client: Any, write_block: Any) -> str:
    """La receta del RCC: dos bloques de variables y la alineación confirmada."""
    write_block("genes.csv", _bloque_de_variables())
    write_block("lipidos.csv", _bloque_de_lipidos())
    bloques = [
        {"name": "genes.csv", "role": "block"},
        {"name": "lipidos.csv", "role": "block"},
    ]

    dataset = client.post("/v1/datasets/", json={"blocks": bloques})
    assert dataset.status_code == 201, dataset.text
    dataset_id = dataset.json()["id"]

    alineacion = client.post(
        f"/v1/datasets/{dataset_id}/align/",
        json={"blocks": [b["name"] for b in bloques], "confirmed": True},
    )
    assert alineacion.status_code == 200, alineacion.text
    return dataset_id


def _solicitud(dataset_id: str, **extra: Any) -> dict[str, Any]:
    """El cuerpo de una solicitud de RCC."""
    cuerpo: dict[str, Any] = {
        "dataset_id": dataset_id,
        "model_type": "RCC",
        "n_components": 2,
        "x_block": "genes.csv",
        "y_block": "lipidos.csv",
    }
    cuerpo.update(extra)
    return cuerpo


# ---------------------------------------------------------------------------
# El modelo
# ---------------------------------------------------------------------------


def test_el_rcc_corre_sin_pedir_clase(
    client: Any, write_block: Any, esperar_job: Callable[..., dict[str, Any]]
) -> None:
    """No es supervisado: el target es opcional y el resultado no lo pide."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post("/v1/model/", json=_solicitud(dataset_id))
    assert aceptado.status_code == 202, aceptado.text

    job = esperar_job(aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    resultado = job["result"]
    assert resultado["model_type"] == "RCC"
    assert resultado["blocks"] == ["genes.csv", "lipidos.csv"]
    assert resultado["n_components"] == 2

    # Los scores y los loadings van por bloque, con los dos nombres.
    assert len(resultado["scores"]["genes.csv"]) == 24
    assert len(resultado["scores"]["lipidos.csv"]) == 24
    assert len(resultado["loadings"]["genes.csv"]) == 6 * 2
    assert len(resultado["loadings"]["lipidos.csv"]) == 6 * 2

    # La varianza explicada es la del bloque X.
    assert resultado["explained_variance_ratio"] is not None
    assert len(resultado["explained_variance_ratio"]) == 2

    # Las correlaciones canónicas: una por componente.
    assert len(resultado["canonical_correlations"]) == 2
    for correlacion in resultado["canonical_correlations"]:
        assert 0.0 <= correlacion <= 1.0

    # Los biomarcadores: las variables de mayor |loading| de cada bloque.
    assert resultado["biomarkers"]
    assert {marcador["block"] for marcador in resultado["biomarkers"]} == {
        "genes.csv",
        "lipidos.csv",
    }

    assert job["result"].get("warnings") == [], job["result"].get("warnings")


def test_la_provenance_del_rcc_declara_lo_que_se_uso(
    client: Any, write_block: Any, esperar_job: Callable[..., dict[str, Any]]
) -> None:
    """El ajuste queda registrado: método, penalización, bloques y semilla."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post(
        "/v1/model/",
        json=_solicitud(dataset_id, method="shrinkage", n_components=1),
    )
    assert aceptado.status_code == 202, aceptado.text

    job = esperar_job(aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    params = job["result"]["provenance"]["params"]
    assert params["estimator"] == "rcc"
    assert params["method"] == "shrinkage"
    assert params["n_components"] == 1
    assert params["x_block"] == "genes.csv"
    assert params["y_block"] == "lipidos.csv"
    assert params["blocks"] == ["genes.csv", "lipidos.csv"]
    assert "lambda1" in params
    assert "lambda2" in params
    assert job["result"]["provenance"]["seed"] is not None


def test_el_rcc_usa_el_ajuste_por_defecto_de_la_app(
    client: Any, write_block: Any, esperar_job: Callable[..., dict[str, Any]]
) -> None:
    """Sin ``method`` ni ``lambda``: ridge con lambda1 = lambda2 = 0.1.

    El default de la biblioteca (0) es la CCA clásica, que da Cholesky
    singular cuando hay más variables que muestras.
    """
    dataset_id = _receta(client, write_block)

    aceptado = client.post("/v1/model/", json=_solicitud(dataset_id))
    assert aceptado.status_code == 202, aceptado.text

    job = esperar_job(aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    params = job["result"]["provenance"]["params"]
    assert params["method"] == "ridge"
    assert params["lambda1"] == 0.1
    assert params["lambda2"] == 0.1


def test_el_rcc_dibuja_las_cinco_figuras(
    client: Any, write_block: Any, esperar_job: Callable[..., dict[str, Any]]
) -> None:
    """Sample plot, círculo, loading plot de cada bloque, barplot y arrow."""
    dataset_id = _receta(client, write_block)

    aceptado = client.post("/v1/model/", json=_solicitud(dataset_id))
    assert aceptado.status_code == 202, aceptado.text

    job = esperar_job(aceptado.json()["job_id"])

    assert job["status"] == "completed", job
    figuras = job["result"]["figures"]
    kinds = {figura["kind"] for figura in figuras}
    assert kinds == {"pca", "variables", "biomarkers", "correlations", "arrow"}, kinds

    # El loading plot es de cada bloque: si no, sus variables no se ven.
    nombres = {figura["name"] for figura in figuras}
    assert "biomarkers_genes" in nombres, nombres
    assert "biomarkers_lipidos" in nombres, nombres

    assert job["result"].get("warnings") == [], job["result"].get("warnings")


# ---------------------------------------------------------------------------
# El borde de la API
# ---------------------------------------------------------------------------


def test_el_rcc_rechaza_un_bloque_inexistente(client: Any, write_block: Any) -> None:
    """Un bloque que no está en la receta no se puede ajustar."""
    dataset_id = _receta(client, write_block)

    respuesta = client.post(
        "/v1/model/",
        json=_solicitud(dataset_id, x_block="no-existe.csv"),
    )

    assert respuesta.status_code == 422, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_RCC_BLOCKS_INVALID"
    assert error["message_key"] == "errors.rccBlocksInvalid"
    assert error["detail"]["reason"] == "rcc_unknown_block"
    assert error["detail"]["x_block"] == "no-existe.csv"


def test_el_rcc_rechaza_dos_bloques_iguales(client: Any, write_block: Any) -> None:
    """Los dos bloques tienen que ser distintos."""
    dataset_id = _receta(client, write_block)

    respuesta = client.post(
        "/v1/model/",
        json=_solicitud(dataset_id, y_block="genes.csv"),
    )

    assert respuesta.status_code == 422, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_RCC_BLOCKS_INVALID"
    assert error["message_key"] == "errors.rccBlocksInvalid"
    assert error["detail"]["reason"] == "rcc_same_block"


def test_el_rcc_rechaza_un_bloque_de_metadatos(
    client: Any, write_block: Any
) -> None:
    """El RCC relaciona variables: el bloque de metadatos no sirve."""
    write_block("genes.csv", _bloque_de_variables())
    write_block("fenotipo.csv", "sample,grupo\nS0,a\nS1,b\n")
    bloques = [
        {"name": "genes.csv", "role": "block"},
        {"name": "fenotipo.csv", "role": "metadata"},
    ]
    dataset = client.post("/v1/datasets/", json={"blocks": bloques})
    assert dataset.status_code == 201, dataset.text
    dataset_id = dataset.json()["id"]

    respuesta = client.post(
        "/v1/model/",
        json=_solicitud(dataset_id, y_block="fenotipo.csv"),
    )

    assert respuesta.status_code == 422, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_RCC_BLOCKS_INVALID"
    assert error["detail"]["reason"] == "rcc_not_variable_block"


def test_el_rcc_no_necesita_r(client: Any) -> None:
    """Es Python puro: no depende de R ni de mixOmics."""
    from app import capabilities as capabilities_mod

    capabilities = capabilities_mod.probe_capabilities()

    assert "RCC" in capabilities.models


# ---------------------------------------------------------------------------
# La costura del contrato compartido
# ---------------------------------------------------------------------------


def _sustituir(valor: Any, valores: dict[str, Any]) -> Any:
    """Reemplaza los placeholders del contrato por valores concretos."""
    if isinstance(valor, str):
        return valores.get(valor, valor)
    if isinstance(valor, dict):
        return {clave: _sustituir(item, valores) for clave, item in valor.items()}
    if isinstance(valor, list):
        return [_sustituir(item, valores) for item in valor]
    return valor


def test_el_rcc_acepta_el_cuerpo_canonico_del_contrato(
    client: Any,
    esperar_job: Callable[..., dict[str, Any]],
    crear_dataset: Callable[..., str],
) -> None:
    """El cuerpo canónico del contrato lo acepta la API real.

    Es el cierre de la costura: el renderer manda ese cuerpo y el backend
    tiene que devolver un job que cumpla el contrato de la respuesta.
    """
    from test_contract_seam import (
        cargar_contrato,
        exigir_campos,
        peticion,
        subir_ejemplos,
    )

    contrato = cargar_contrato()
    valores = {"$seed": 42}

    subir_ejemplos(client, contrato)
    dataset_id = crear_dataset(
        [
            {"name": "nutrimouse_gene.csv", "role": "block"},
            {"name": "nutrimouse_lipid.csv", "role": "block"},
            {"name": "nutrimouse_meta.csv", "role": "metadata"},
        ]
    )

    canonica = peticion(contrato, "runModelRcc")
    cuerpo = _sustituir(
        canonica["body"], {**valores, "$dataset_id": dataset_id}
    )

    respuesta = client.post(canonica["path"], json=cuerpo)
    assert respuesta.status_code == canonica["status"], respuesta.text

    job = esperar_job(respuesta.json()["job_id"], timeout_s=600.0)
    assert job["status"] == "completed", job
    exigir_campos(contrato, "job", job)

    resultado = job["result"]
    assert resultado["model_type"] == "RCC"
    assert resultado["canonical_correlations"]


# ---------------------------------------------------------------------------
# Las unidades, en proceso
#
# El job corre en un subproceso que pytest-cov no ve: si el RCC solo se
# probara por la API, su código no contaría para la cobertura.
# ---------------------------------------------------------------------------


def test_las_unidades_del_rcc_en_proceso(
    client: Any, write_block: Any
) -> None:
    """El ajuste y el resultado, llamados directamente."""
    from app.worker import _fit_rcc, _load_blocks, _resultado_rcc

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    bloques = _load_blocks(list(receta.blocks))

    ajuste = _fit_rcc(
        bloques,
        n_components=2,
        x_block="genes.csv",
        y_block="lipidos.csv",
        method="ridge",
        lambda1=0.1,
        lambda2=0.1,
        seed=42,
    )

    resultado = _resultado_rcc(
        ajuste,
        bloques=bloques,
        dpi=150,
    )
    assert resultado.model_type == "RCC"
    assert resultado.blocks == ["genes.csv", "lipidos.csv"]
    assert len(resultado.scores["genes.csv"]) == 24
    assert len(resultado.loadings["genes.csv"]) == 6 * 2
    assert resultado.canonical_correlations is not None
    assert len(resultado.canonical_correlations) == 2
    assert resultado.explained_variance_ratio is not None
    assert len(resultado.explained_variance_ratio) == 2
    assert resultado.provenance.params["estimator"] == "rcc"
    assert resultado.provenance.params["x_block"] == "genes.csv"


def test_el_rcc_ajusta_un_solo_modelo_con_los_dos_bloques(
    client: Any, write_block: Any
) -> None:
    """El ajuste es uno solo: X contra Y, no uno por bloque."""
    from app.worker import _fit_rcc, _load_blocks

    dataset_id = _receta(client, write_block)
    receta = app.state.DATASET_STORE.get(dataset_id)
    bloques = _load_blocks(list(receta.blocks))

    ajuste = _fit_rcc(
        bloques,
        n_components=2,
        x_block="genes.csv",
        y_block="lipidos.csv",
        method="ridge",
        lambda1=0.1,
        lambda2=0.1,
        seed=42,
    )

    assert ajuste.x_block == "genes.csv"
    assert ajuste.y_block == "lipidos.csv"
    assert ajuste.model.ncomp == 2
    assert len(ajuste.model.cor) == 6
    assert ajuste.model.variates_x.shape == (24, 2)
    assert ajuste.model.variates_y.shape == (24, 2)


def test_el_rcc_rechaza_un_bloque_que_no_existe() -> None:
    """El worker también valida: un bloque que no está no se ajusta."""
    from app.errors import PythomicsError
    from app.worker import _fit_rcc

    with pytest.raises(PythomicsError) as error:
        _fit_rcc(
            [],
            n_components=2,
            x_block="genes.csv",
            y_block="lipidos.csv",
            method="ridge",
            lambda1=0.1,
            lambda2=0.1,
            seed=42,
        )

    assert error.value.detail["reason"] == "rcc_unknown_block"
