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

"""Pruebas de los avisos de figuras que no se pudieron generar (T1).

Cuando el worker dibuja una figura y falla, **no tumba el job**: pierde la
figura y sigue (la política de degradar no se toca). Lo que faltaba era que
el resultado **diga cuál** se perdió (S1-S3).

Estas pruebas corren el job **en el proceso** (no en el subproceso) para
poder inyectar un dibujador que falla: el dibujador es lo que se rompe. El
ajuste del DIABLO se sustituye por uno falso cuando la prueba no necesita R;
los variates del ajuste falso salen de los datos, así que los números del
resultado dependen de la entrada y la comparación "los números no cambian"
tiene algo que comparar.

Lo que se cubre acá:

* el aviso se emite con el código y la ``message_key`` **derivados**;
* el detalle crudo de la excepción no viaja al resultado (S2.3);
* un fallo al construir el aviso no tumba el job (S2.4);
* el PCA **no** cambia de semántica: si su figura falla, el job falla
  (PRESERVE);
* los números del análisis no cambian por tener avisos.
"""

from __future__ import annotations

import errno
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from app import worker
from app.errors import WarningCode, derive_warning_message_key
from app.schemas import (
    BlockRef,
    Figure,
    FigureWarning,
    ModelResult,
    Provenance,
)

#: Directorio del backend: el subproceso corre desde acá para que ``app``
#: sea importable.
BACKEND_DIR = Path(__file__).resolve().parents[1]

#: Guion que corre el job del DIABLO **real** en un proceso aparte.
#:
#: El ajuste real del DIABLO importa ``pythomics.models`` y el proceso de
#: la API no puede cargarlo (S30): por eso la corrida real va en un
#: subproceso, como la del worker.
GUION_DIABLO = """
import json
import sys
from pathlib import Path

from app import worker
from app.schemas import Figure

directorio = Path(sys.argv[1])
fallar = sys.argv[2] == "fallar"


def _buena(kind):
    def _dibujar(fitted, ruta, *, dpi):
        return Figure(
            kind=kind,
            path=ruta.name,
            name=ruta.stem,
            mime="image/png",
        )

    return _dibujar


def _rota(fitted, ruta, *, dpi):
    raise RuntimeError("fallo el dibujo")


worker._figura_biomarkers = _buena("biomarkers")
worker._figura_heatmap = _rota if fallar else _buena("heatmap")
worker._figura_network = _buena("network")
worker._figura_circos = _buena("circos")

spec = worker.JobSpec.model_validate(
    json.loads((directorio / "spec.json").read_text(encoding="utf-8"))
)
worker.run_job(spec)
"""

#: Bloque de variables de ejemplo: seis muestras, tres variables.
CONTENIDO_GENE = (
    "sample,g1,g2,g3\n"
    "S1,1.0,0.5,2.0\n"
    "S2,2.0,1.5,1.0\n"
    "S3,3.0,2.5,4.0\n"
    "S4,4.0,3.5,3.0\n"
    "S5,5.0,4.5,5.0\n"
    "S6,6.0,5.5,6.0\n"
)

#: Segundo bloque de variables: seis muestras, dos variables.
CONTENIDO_LIPID = (
    "sample,l1,l2\n"
    "S1,0.1,1.1\n"
    "S2,0.2,2.2\n"
    "S3,0.3,3.3\n"
    "S4,2.4,1.4\n"
    "S5,2.5,2.5\n"
    "S6,2.6,3.6\n"
)

#: Tabla de phenotypes: la variable de clase (S39).
CONTENIDO_META = (
    "sample,grupo\n"
    "S1,wt\n"
    "S2,wt\n"
    "S3,wt\n"
    "S4,ppar\n"
    "S5,ppar\n"
    "S6,ppar\n"
)

#: IDs de muestra del ejemplo, en el orden canónico.
IDS = ["S1", "S2", "S3", "S4", "S5", "S6"]

#: Semilla de la corrida: la misma en las dos comparaciones (RB-6).
SEMILLA = 42


class _ModeloFalso:
    """Ajuste DIABLO mínimo: lo justo para armar el resultado.

    Los variates salen de los datos (las dos primeras variables de cada
    bloque), así que los números del resultado dependen de la entrada y no
    son una constante.
    """

    def __init__(
        self, matrices: dict[str, pd.DataFrame], n_componentes: int
    ) -> None:
        self.X_dict_ = matrices
        self.n_componentes = n_componentes
        self.names_ = {
            nombre: list(marco.columns) for nombre, marco in matrices.items()
        }
        self.loadings_ = {
            nombre: np.column_stack(
                [
                    np.linspace(0.1, 1.0, marco.shape[1]),
                    np.linspace(1.0, 0.1, marco.shape[1]),
                ]
            )
            for nombre, marco in matrices.items()
        }

    def transform(self, x_dict: dict[str, pd.DataFrame]) -> dict[str, Any]:
        """Variates del ajuste: las primeras columnas de cada bloque."""
        variates: dict[str, Any] = {}
        for nombre, marco in x_dict.items():
            datos = marco.to_numpy(dtype=float)
            variates[nombre] = datos[:, : self.n_componentes]
        return variates

    def get_biomarkers(self, bloque: str, comp: int = 1) -> pd.DataFrame:
        """Biomarcadores del bloque, con la forma que espera el worker."""
        matriz = self.loadings_[bloque]
        nombres = np.array(self.names_[bloque], dtype=object)
        columna = min(max(int(comp), 1), matriz.shape[1]) - 1
        marcadores = pd.DataFrame({"value": matriz[:, columna]}, index=nombres)
        marcadores.index.name = "Variable"
        return marcadores


def _ajuste_falso(
    bloques: list[Any],
    target: Any,
    *,
    n_components: int,
    design: list[list[float]] | None,
    keepX: dict[str, list[int]] | None,
    seed: int | None,
    paleta: Any = None,
) -> Any:
    """Ajuste falso del DIABLO: los mismos bloques, sin R.

    Sustituye a ``_fit_diablo`` cuando la prueba no necesita el ajuste real:
    lo que se prueba es el camino de las figuras y el del resultado, no el
    modelo.
    """
    matrices = {
        bloque.reference.name: bloque.frame[
            list(bloque.numeric_columns)
        ].astype(float)
        for bloque in bloques
        if bloque.reference.role == "block"
    }
    nombres = list(matrices)

    return worker._FittedDiablo(
        model=_ModeloFalso(matrices, n_components),
        blocks=nombres,
        variables={
            nombre: list(matrices[nombre].columns) for nombre in nombres
        },
        classes=["wt", "ppar"],
        seed=seed if seed is not None else SEMILLA,
        n_components=n_components,
        design=design if design is not None else [],
        keepX=keepX,
        palette=paleta,
    )


def _figura_buena(kind: str) -> Any:
    """Dibujador que devuelve una figura sin tocar el disco."""

    def _dibujar(fitted: Any, ruta: Path, *, dpi: int) -> Figure:
        return Figure(
            kind=kind,
            path=ruta.name,
            name=ruta.stem,
            mime="image/png",
        )

    return _dibujar


def _figura_rota(exc: Exception) -> Any:
    """Dibujador que levanta la excepción dada."""

    def _dibujar(fitted: Any, ruta: Path, *, dpi: int) -> Figure:
        raise exc

    return _dibujar


def _sin_espacio_envuelto() -> Exception:
    """El ENOSPC llega envuelto en otra excepción (caso de PIL)."""
    try:
        raise OSError(errno.ENOSPC, "No space left on device")
    except OSError as causa:
        error = RuntimeError("no se pudo escribir el PNG")
        # Así es como Python encadena las causas: el ``errno`` real queda
        # en la excepción de abajo, no en la de arriba.
        error.__cause__ = causa
        return error


def _spec(directorio: Path, *, modelo: str = "DIABLO") -> Any:
    """Arma (y escribe) la especificación del job de ejemplo."""
    directorio.mkdir(parents=True, exist_ok=True)

    genes = directorio / "gene.csv"
    genes.write_bytes(CONTENIDO_GENE.encode("utf-8"))
    lipids = directorio / "lipid.csv"
    lipids.write_bytes(CONTENIDO_LIPID.encode("utf-8"))
    metas = directorio / "meta.csv"
    metas.write_bytes(CONTENIDO_META.encode("utf-8"))

    bloques = [
        BlockRef(
            name="gene.csv",
            role="block",
            path=str(genes),
            n_samples=6,
            n_variables=3,
            n_numeric_variables=3,
            categorical_columns=[],
            sample_ids=IDS,
        ),
        BlockRef(
            name="lipid.csv",
            role="block",
            path=str(lipids),
            n_samples=6,
            n_variables=2,
            n_numeric_variables=2,
            categorical_columns=[],
            sample_ids=IDS,
        ),
        BlockRef(
            name="meta.csv",
            role="metadata",
            path=str(metas),
            n_samples=6,
            n_variables=1,
            n_numeric_variables=0,
            categorical_columns=["grupo"],
            sample_ids=IDS,
        ),
    ]

    spec = worker.JobSpec.model_validate(
        {
            "job_id": "job_0123456789ab",
            "dataset_id": "ds_0123456789ab",
            "blocks": [bloque.model_dump() for bloque in bloques],
            "alignment": {
                "sample_ids": IDS,
                "discarded": {},
                "confirmed": True,
            },
            "target": {"block": "meta.csv", "column": "grupo"},
            "model": {
                "model_type": modelo,
                "n_components": 2,
                "keepX": None,
                "design": None,
                "seed": SEMILLA,
            },
            "paths": {
                "spec": str(directorio / "spec.json"),
                "progress": str(directorio / "progress.json"),
                "result": str(directorio / "result.json"),
                "error": str(directorio / "error.json"),
                "log": str(directorio / "worker.log"),
            },
        }
    )
    (directorio / "spec.json").write_text(
        spec.model_dump_json(indent=2), encoding="utf-8"
    )
    return spec


def _correr_diablo(
    directorio: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fallos: dict[str, Exception] | None = None,
) -> dict[str, Any]:
    """Corre el job del DIABLO en el proceso y devuelve el ``result.json``.

    ``fallos`` mapea el nombre de la figura (``heatmap``, ``network``, ...)
    a la excepción que su dibujador levanta. Las demás figuras se dibujan
    sin tocar el disco.
    """
    spec = _spec(directorio, modelo="DIABLO")

    monkeypatch.setattr(worker, "_fit_diablo", _ajuste_falso)

    fallos = fallos or {}
    for nombre in ("biomarkers", "heatmap", "network", "circos"):
        dibujador = (
            _figura_rota(fallos[nombre])
            if nombre in fallos
            else _figura_buena(nombre)
        )
        monkeypatch.setattr(worker, f"_figura_{nombre}", dibujador)

    worker.run_job(spec)

    return json.loads(
        (directorio / "result.json").read_text(encoding="utf-8")
    )


@pytest.fixture(scope="module")
def entorno_con_r() -> None:
    """Omite las pruebas si la maquina no tiene R con ``mixOmics``.

    El DIABLO real no tiene implementacion en Python: sin R el job falla con
    un error de entorno, no con un error del codigo.
    """
    from app.capabilities import probe_capabilities

    capabilities = probe_capabilities()
    if not capabilities.r or not capabilities.mixomics:
        pytest.skip(
            "El entorno no tiene R con el paquete mixOmics: "
            "las pruebas de DIABLO no se pueden ejecutar."
        )


def _correr_diablo_real(directorio: Path, *, fallar: bool) -> dict[str, Any]:
    """Corre el job del DIABLO real (R de verdad) en un subproceso."""
    _spec(directorio, modelo="DIABLO")

    terminada = subprocess.run(
        [
            sys.executable,
            "-c",
            GUION_DIABLO,
            str(directorio),
            "fallar" if fallar else "sano",
        ],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    assert terminada.returncode == 0, terminada.stderr

    return json.loads(
        (directorio / "result.json").read_text(encoding="utf-8")
    )


# ---------------------------------------------------------------------------
# El aviso se emite con el codigo y la clave derivados
# ---------------------------------------------------------------------------


def test_una_figura_que_falla_deja_el_job_completado_con_un_aviso(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El job termina ``completed``, con las otras figuras y un aviso.

    El aviso nombra la figura que falta y su ``message_key`` está
    **derivada** del código, no escrita a mano.
    """
    resultado = _correr_diablo(
        tmp_path, monkeypatch, fallos={"heatmap": RuntimeError("falló el dibujo")}
    )

    # El análisis no se pierde: quedan las otras tres figuras.
    assert len(resultado["figures"]) == 3
    kinds = {figura["kind"] for figura in resultado["figures"]}
    assert kinds == {"biomarkers", "network", "circos"}

    assert len(resultado["warnings"]) == 1
    aviso = resultado["warnings"][0]
    assert aviso["code"] == "W_FIGURE_RENDER_FAILED"
    assert aviso["detail"] == {"figure": "heatmap"}
    assert aviso["message_key"] == derive_warning_message_key(
        WarningCode.W_FIGURE_RENDER_FAILED
    )
    assert aviso["message_key"] == "result.warnings.figureRenderFailed"


def test_el_disco_lleno_tiene_un_codigo_propio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un ``ENOSPC`` se avisa con su propio código, no con el genérico.

    "No hay espacio suficiente en disco" es accionable para el usuario;
    "no se pudo dibujar la figura" no le dice nada.
    """
    error = OSError(errno.ENOSPC, "No space left on device")

    resultado = _correr_diablo(tmp_path, monkeypatch, fallos={"heatmap": error})

    assert len(resultado["warnings"]) == 1
    aviso = resultado["warnings"][0]
    assert aviso["code"] == "W_FIGURE_NO_SPACE"
    assert aviso["detail"] == {"figure": "heatmap"}
    assert aviso["message_key"] == derive_warning_message_key(
        WarningCode.W_FIGURE_NO_SPACE
    )
    assert aviso["message_key"] == "result.warnings.figureNoSpace"


def test_el_disco_lleno_envuelto_tambien_se_reconoce(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El ENOSPC se busca en toda la cadena de causas, no solo arriba.

    Es el caso real del incidente: ``PIL`` no siempre propaga el ``errno``
    en la excepción de arriba, sino en su ``__cause__``.
    """
    resultado = _correr_diablo(
        tmp_path, monkeypatch, fallos={"heatmap": _sin_espacio_envuelto()}
    )

    assert len(resultado["warnings"]) == 1
    assert resultado["warnings"][0]["code"] == "W_FIGURE_NO_SPACE"
    assert resultado["warnings"][0]["detail"] == {"figure": "heatmap"}


def test_un_job_sin_fallos_no_tiene_avisos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un job sano trae ``warnings: []`` (la lista vacía, nunca ``null``).

    El renderer no tiene que tener dos representaciones de "nada".
    """
    resultado = _correr_diablo(tmp_path, monkeypatch)

    assert resultado["warnings"] == []
    assert len(resultado["figures"]) == 4

    texto = (tmp_path / "result.json").read_text(encoding="utf-8")
    assert '"warnings": []' in texto
    assert '"warnings": null' not in texto


def test_dos_figuras_fallidas_dejan_dos_avisos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cada figura que se pierde deja su propio aviso, con su nombre."""
    resultado = _correr_diablo(
        tmp_path,
        monkeypatch,
        fallos={
            "heatmap": RuntimeError("primer fallo"),
            "network": RuntimeError("segundo fallo"),
        },
    )

    assert len(resultado["figures"]) == 2
    assert len(resultado["warnings"]) == 2
    assert [aviso["detail"]["figure"] for aviso in resultado["warnings"]] == [
        "heatmap",
        "network",
    ]
    assert [aviso["code"] for aviso in resultado["warnings"]] == [
        "W_FIGURE_RENDER_FAILED",
        "W_FIGURE_RENDER_FAILED",
    ]


# ---------------------------------------------------------------------------
# El aviso no filtra el detalle crudo y no puede tumbar el job
# ---------------------------------------------------------------------------


def test_el_texto_de_la_excepcion_no_llega_al_resultado(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El resultado dice **qué** figura falta, no **por qué** falló.

    Un ``str(exc)`` puede traer rutas del contenedor y no es traducible: el
    detalle crudo queda en el log del worker.
    """
    mensaje = (
        "no se pudo guardar /data/jobs/job_abc/heatmap.png en /opt/pythomics"
    )

    resultado = _correr_diablo(
        tmp_path, monkeypatch, fallos={"heatmap": OSError(errno.ENOSPC, mensaje)}
    )

    texto = (tmp_path / "result.json").read_text(encoding="utf-8")
    assert mensaje not in texto
    assert "/data/" not in texto
    assert "/opt/" not in texto

    # Lo único que viaja es el nombre de la figura.
    assert resultado["warnings"][0]["detail"] == {"figure": "heatmap"}


def test_un_aviso_que_no_se_puede_construir_no_tumba_el_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si el aviso falla al construirse, el job sigue (S2.4).

    La telemetría nunca puede matar el trabajo: es la misma lección del
    incidente.
    """

    class _AvisoRoto:
        def __init__(self, **campos: Any) -> None:
            raise RuntimeError("no se puede construir el aviso")

    monkeypatch.setattr(worker, "FigureWarning", _AvisoRoto)

    resultado = _correr_diablo(
        tmp_path, monkeypatch, fallos={"heatmap": RuntimeError("falló el dibujo")}
    )

    # El job se completa y la figura se pierde, como siempre.
    assert len(resultado["figures"]) == 3
    # Sin aviso, pero sin job perdido.
    assert resultado["warnings"] == []


# ---------------------------------------------------------------------------
# El PCA no cambia de semántica (PRESERVE)
# ---------------------------------------------------------------------------


def test_el_pca_sigue_fallando_el_job_cuando_una_figura_falla(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """En el PCA una figura que falla tumba el job: eso no cambia.

    El PCA **no** tiene respaldo: si el sample plot falla, el job falla con
    ``E_ANALYSIS_FAILED``. Lo que se agrega es el canal de avisos de la
    ruta que sí degrada, no una degradación nueva.
    """

    def _rota(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("no se pudo dibujar el sample plot")

    monkeypatch.setattr(worker, "_generar_sample_plot", _rota)
    _spec(tmp_path, modelo="PCA")

    codigo = worker.main([str(tmp_path / "spec.json")])

    assert codigo == 1
    error = json.loads((tmp_path / "error.json").read_text(encoding="utf-8"))
    assert error["error"]["code"] == "E_ANALYSIS_FAILED"
    # El motivo es la figura: si el ajuste fallara, sería otro motivo.
    assert error["error"]["detail"]["reason"] == "RuntimeError"
    assert not (tmp_path / "result.json").exists()


def test_un_pca_sano_no_tiene_avisos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El PCA sano trae ``warnings: []`` y sus figuras de siempre.

    Son las tres por bloque (sample plot, loading plot y círculo): el
    ejemplo tiene dos bloques, así que seis figuras.
    """
    spec = _spec(tmp_path, modelo="PCA")

    worker.run_job(spec)

    resultado = json.loads(
        (tmp_path / "result.json").read_text(encoding="utf-8")
    )
    assert resultado["warnings"] == []
    assert len(resultado["figures"]) == 6


# ---------------------------------------------------------------------------
# Los números del análisis no cambian por tener avisos
# ---------------------------------------------------------------------------


def test_los_numeros_del_analisis_no_cambian_con_avisos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Con la misma semilla, los números son los mismos con y sin avisos.

    Perder una figura no puede mover el análisis: lo que cambia es la
    lista de figuras, no el resultado.
    """
    sano = _correr_diablo(tmp_path / "sano", monkeypatch)
    con_fallo = _correr_diablo(
        tmp_path / "con_fallo",
        monkeypatch,
        fallos={"heatmap": RuntimeError("falló el dibujo")},
    )

    assert sano["warnings"] == []
    assert len(con_fallo["warnings"]) == 1
    assert len(con_fallo["figures"]) == 3

    assert sano["scores"] == con_fallo["scores"]
    assert sano["loadings"] == con_fallo["loadings"]
    assert sano["biomarkers"] == con_fallo["biomarkers"]
    assert sano["correlations"] == con_fallo["correlations"]
    assert sano["n_components"] == con_fallo["n_components"]
    assert sano["provenance"]["seed"] == con_fallo["provenance"]["seed"]
    assert sano["provenance"]["seed"] == SEMILLA
    assert sano["provenance"]["params"] == con_fallo["provenance"]["params"]


def test_los_numeros_del_diablo_real_no_cambian_con_avisos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entorno_con_r: None,
) -> None:
    """Lo mismo, pero con el ajuste real de DIABLO (R de verdad).

    Acá los números son los de mixOmics: si un aviso moviera el resultado,
    se vería.
    """
    sano = _correr_diablo_real(tmp_path / "sano", fallar=False)
    con_fallo = _correr_diablo_real(tmp_path / "con_fallo", fallar=True)

    assert sano["model_type"] == "DIABLO"
    assert sano["warnings"] == []
    assert len(con_fallo["warnings"]) == 1
    assert con_fallo["warnings"][0]["detail"] == {"figure": "heatmap"}

    assert sano["scores"] == con_fallo["scores"]
    assert sano["loadings"] == con_fallo["loadings"]
    assert sano["biomarkers"] == con_fallo["biomarkers"]
    assert sano["correlations"] == con_fallo["correlations"]
    assert sano["provenance"]["seed"] == con_fallo["provenance"]["seed"]


# ---------------------------------------------------------------------------
# Transporte HTTP: que el aviso POBLADO sobreviva la serialización del Job.
#
# Los tests de arriba miran el dict que produce el worker. Este mira lo que ve
# un cliente: `GET /v1/jobs/{id}/` responde con `response_model=Job`, así que
# un campo que el esquema cargado no conoce se **droppa en silencio**. Eso no
# es teórico: pasó en vivo con un contenedor que seguía corriendo el esquema
# anterior a este trabajo, y el `warnings` no aparecía en la respuesta aunque
# el `result.json` del disco lo tuviera.
# ---------------------------------------------------------------------------

_JOB_ID = "job_0123456789ab"


def _job_en_disco(
    data_dir: Path,
    resultado: ModelResult,
    *,
    con_warnings: bool = True,
) -> Path:
    """Escribe un job terminal a mano, como lo dejaría el worker."""
    directorio = data_dir / "jobs" / _JOB_ID
    directorio.mkdir(parents=True, exist_ok=True)
    (directorio / "progress.json").write_text(
        json.dumps({"stage": "figures", "index": 5, "total": 6}),
        encoding="utf-8",
    )
    payload = resultado.model_dump(mode="json")
    if not con_warnings:
        # Simula el result.json de una versión anterior al campo.
        payload.pop("warnings", None)
    (directorio / "result.json").write_text(
        json.dumps(payload),
        encoding="utf-8",
    )
    return directorio


def _resultado_con_avisos() -> ModelResult:
    """Un resultado DIABLO al que se le cayó el heatmap por falta de disco."""
    return ModelResult(
        model_type="DIABLO",
        blocks=["gene.csv", "mirna.csv"],
        n_components=2,
        figures=[
            Figure(
                kind="circos",
                path="circos.png",
                name="circos",
                mime="image/png",
                width=100,
                height=100,
            ),
        ],
        warnings=[
            FigureWarning(
                code=WarningCode.W_FIGURE_NO_SPACE.value,
                message_key=derive_warning_message_key(
                    WarningCode.W_FIGURE_NO_SPACE
                ),
                detail={"figure": "heatmap"},
            ),
        ],
        provenance=Provenance(
            pythomics_version="prueba",
            seed=1,
            params={},
            preprocessing=[],
            created_at="2025-01-01T00:00:00+00:00",
        ),
    )


def test_el_aviso_poblado_llega_al_cliente_por_http(
    client: Any,
    data_dir: Path,
) -> None:
    """El `warnings` con contenido no se pierde al serializar la respuesta."""
    _job_en_disco(data_dir, _resultado_con_avisos())

    respuesta = client.get(f"/v1/jobs/{_JOB_ID}/")
    assert respuesta.status_code == 200, respuesta.text

    avisos = respuesta.json()["result"]["warnings"]
    assert len(avisos) == 1, (
        "response_model=Job está droppeando el aviso: T2 nunca lo vería"
    )
    assert avisos[0]["code"] == "W_FIGURE_NO_SPACE"
    assert avisos[0]["message_key"] == "result.warnings.figureNoSpace"
    assert avisos[0]["detail"] == {"figure": "heatmap"}


def test_un_resultado_sin_el_campo_no_rompe_la_respuesta(
    client: Any,
    data_dir: Path,
) -> None:
    """Un `result.json` anterior al campo sigue sirviendo, con `[]`.

    Importa para el paquete de demostración: un job escrito por una versión
    vieja no puede dejar la pantalla de Resultados sin datos.
    """
    _job_en_disco(data_dir, _resultado_con_avisos(), con_warnings=False)

    respuesta = client.get(f"/v1/jobs/{_JOB_ID}/")
    assert respuesta.status_code == 200, respuesta.text

    resultado = respuesta.json()["result"]
    assert resultado["warnings"] == []
    assert len(resultado["figures"]) == 1
