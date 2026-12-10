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

"""Pruebas del reporte PDF como job asíncrono (T3, S9-S12).

El reporte se encola en la **misma cola** que los análisis: ``POST
/v1/reporte/`` devuelve 202 y el PDF lo arma el proceso hijo. El artefacto es
**uno por análisis** (``reporte.pdf`` en el directorio del job de análisis) y
se sirve por ``GET /v1/artefactos/{job_id}/{name}.pdf``.

La prueba de aceptación corre contra un servidor **real** (uvicorn en un
subproceso) y no contra el ``TestClient``: ``Job.warnings`` es un campo con
valor por defecto, y un ``response_model`` puede droppearlo en silencio (el
mismo tipo de bug que mordió con la visibilidad de los fallos de figura).
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

import httpx
import pytest
from pypdf import PdfReader

from app import api as api_modulo
from app.api import app
from app.auth import TOKEN_HEADER
from app.jobs import JobManager, new_job_id
from app.report.labels import etiqueta

#: Token compartido de las pruebas.
TOKEN = "token-de-prueba"

#: Job real de DIABLO (3 bloques, 1052 biomarcadores) del volumen de datos.
JOB_DIABLO_REAL = "job_26cddffa8284"

#: Las cinco secciones del documento, con su clave en el catálogo de rótulos.
SECCIONES = (
    "titulo",
    "seccion_resumen",
    "seccion_biomarcadores",
    "seccion_interpretacion",
    "seccion_trazabilidad",
)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def _png(ancho: int = 24, alto: int = 16) -> bytes:
    """Un PNG mínimo (RGB) armado a mano, para no depender de matplotlib."""

    def chunk(tipo: bytes, datos: bytes) -> bytes:
        return (
            struct.pack(">I", len(datos))
            + tipo
            + datos
            + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)
        )

    fila = b"\x00" + bytes((200, 30, 30)) * ancho
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(fila * alto))
        + chunk(b"IEND", b"")
    )


def _resultado() -> dict[str, Any]:
    """Un ``result.json`` sintético, con la forma que valida ``ModelResult``."""
    return {
        "model_type": "DIABLO",
        "blocks": ["gene.csv"],
        "n_components": 2,
        "explained_variance_ratio": [0.42, 0.18],
        "scores": {"gene.csv": [[0.1, 0.2], [0.3, 0.4]]},
        "loadings": {
            "gene.csv": [
                {"variable_id": "G1", "loading": 0.8, "component": 1},
                {"variable_id": "G2", "loading": -0.5, "component": 1},
            ]
        },
        "biomarkers": [
            {
                "variable_id": "G1",
                "loading": 0.8,
                "stability": None,
                "component": 1,
                "block": "gene.csv",
            }
        ],
        "correlations": {},
        "figures": [
            {
                "kind": "pca",
                "path": "scores_gene.png",
                "name": "scores_gene",
                "mime": "image/png",
                "width": 24,
                "height": 16,
            }
        ],
        "warnings": [],
        "provenance": {
            "pythomics_version": "0.1.0a1",
            "r_version": None,
            "mixomics_version": None,
            "seed": 42,
            "figura_dpi": 150,
            "peak_rss_mb": 128.0,
            "params": {
                "model_type": "DIABLO",
                "n_components": 2,
                "blocks": ["gene.csv"],
            },
            "preprocessing": [],
            "data_files": [],
            "data_fingerprint": None,
            "palette": {
                "origin": "defaults",
                "blocks": {},
                "groups": {},
                "cmap": None,
                "link_colors": [],
            },
            "created_at": "2026-12-07T10:00:00+00:00",
        },
    }


def _job_de_analisis(
    manager: JobManager,
    *,
    con_figura_en_disco: bool = True,
    dataset_id: str | None = "ds_000000000000",
) -> str:
    """Crea en disco un job de análisis ya terminado.

    El ``result.json`` es válido como ``ModelResult``, así que la API lo ve
    como un job completado sin necesidad de correr un análisis de verdad.
    """
    job_id = new_job_id()
    directorio = manager.root / job_id
    directorio.mkdir(parents=True)
    spec: dict[str, Any] = {
        "job_id": job_id,
        "model": {"model_type": "DIABLO", "n_components": 2},
    }
    if dataset_id is not None:
        spec["dataset_id"] = dataset_id
    (directorio / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (directorio / "result.json").write_text(
        json.dumps(_resultado()), encoding="utf-8"
    )
    if con_figura_en_disco:
        (directorio / "scores_gene.png").write_bytes(_png())
    return job_id


def _texto_del_pdf(destino: Path) -> str:
    """Todo el texto del PDF, página por página."""
    lector = PdfReader(str(destino))
    return "\n".join(pagina.extract_text() for pagina in lector.pages)


def _paginas_del_pdf(destino: Path) -> int:
    """Cuántas páginas tiene el PDF."""
    return len(PdfReader(str(destino)).pages)


def _esperar(
    cliente: httpx.Client,
    job_id: str,
    *,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Espera a que un job termine y devuelve su JSON."""
    limite = time.monotonic() + timeout_s
    ultimo: dict[str, Any] = {}
    while time.monotonic() < limite:
        respuesta = cliente.get(f"/v1/jobs/{job_id}/")
        assert respuesta.status_code == 200, respuesta.text
        ultimo = respuesta.json()
        if ultimo["status"] in {"completed", "failed", "cancelled"}:
            return ultimo
        time.sleep(0.05)
    raise AssertionError(f"El job no terminó dentro del plazo: {ultimo}")


# ---------------------------------------------------------------------------
# El servidor real (uvicorn en un subproceso)
# ---------------------------------------------------------------------------


def _puerto_libre() -> int:
    """Un puerto libre del loopback."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def _servidor_real(data_dir: Path) -> Iterator[httpx.Client]:
    """Levanta el backend real (uvicorn) y da un cliente HTTP sobre el socket.

    El servidor corre en un subproceso con su propio ``PYTHOMICS_DATA_DIR``:
    es el mismo proceso que corre en la app, no el ``TestClient`` in-process.
    """
    puerto = _puerto_libre()
    log = data_dir / "servidor.log"
    entorno = dict(os.environ)
    entorno["PYTHOMICS_API_TOKEN"] = TOKEN
    entorno["PYTHOMICS_DATA_DIR"] = str(data_dir)

    with log.open("wb") as salida:
        proceso = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(puerto),
                "--log-level",
                "warning",
            ],
            cwd=str(Path(__file__).resolve().parents[1]),
            env=entorno,
            stdout=salida,
            stderr=subprocess.STDOUT,
        )

    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{puerto}",
            headers={TOKEN_HEADER: TOKEN},
            timeout=30.0,
        ) as cliente:
            limite = time.monotonic() + 60
            while time.monotonic() < limite:
                if proceso.poll() is not None:
                    raise AssertionError(
                        f"El servidor no arrancó:\n{log.read_text(errors='replace')}"
                    )
                try:
                    if cliente.get("/v1/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                raise AssertionError(
                    f"El servidor no respondió:\n{log.read_text(errors='replace')}"
                )
            yield cliente
    finally:
        proceso.terminate()
        try:
            proceso.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proceso.kill()


def _analisis_pca(cliente: httpx.Client, data_dir: Path) -> tuple[str, str]:
    """Crea la receta, la alinea y corre un PCA real.

    Devuelve el ``job_id`` del análisis y el identificador de la receta.
    """
    (data_dir / "gene.csv").write_text(
        "sample,g1,g2\nS1,1.5,2.5\nS2,3.5,4.5\nS3,5.5,6.5\nS4,2.5,1.5\n",
        encoding="utf-8",
    )
    receta = cliente.post(
        "/v1/datasets/",
        json={"blocks": [{"name": "gene.csv", "role": "block"}]},
    )
    assert receta.status_code == 201, receta.text
    dataset_id = receta.json()["id"]

    alineacion = cliente.post(
        f"/v1/datasets/{dataset_id}/align/",
        json={"blocks": ["gene.csv"], "confirmed": True},
    )
    assert alineacion.status_code == 200, alineacion.text

    aceptado = cliente.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "PCA",
            "n_components": 2,
            "seed": 42,
        },
    )
    assert aceptado.status_code == 202, aceptado.text
    job_id = aceptado.json()["job_id"]

    job = _esperar(cliente, job_id, timeout_s=300.0)
    assert job["status"] == "completed", job
    return job_id, dataset_id


# ---------------------------------------------------------------------------
# La prueba de aceptación, contra el servidor real
# ---------------------------------------------------------------------------


def test_el_reporte_se_produce_sin_rag_y_los_avisos_llegan_por_http(
    tmp_path: Path,
) -> None:
    """El PDF se genera en la imagen sin RAG y ``Job.warnings`` viaja por HTTP.

    Es la prueba de aceptación de T3: en una build sin las dependencias del
    RAG, pedir el reporte de un análisis terminado devuelve 202, el job
    termina y el PDF aparece en el directorio del análisis.
    """
    with _servidor_real(tmp_path) as cliente:
        analisis_id, receta_id = _analisis_pca(cliente, tmp_path)

        aceptado = cliente.post(
            "/v1/reporte/",
            json={"job_id": analisis_id, "language": "es"},
        )
        assert aceptado.status_code == 202, aceptado.text
        assert aceptado.json()["job_id"].startswith("job_")

        job = _esperar(cliente, aceptado.json()["job_id"])
        assert job["status"] == "completed", job
        # El job de reporte no trae resultado: `Job.result` es del análisis.
        assert job["result"] is None
        # Y los avisos del job viajan como lista (nunca null).
        assert job["warnings"] == []

        pdf = tmp_path / "jobs" / analisis_id / "reporte.pdf"
        assert pdf.is_file(), "El reporte no quedó en el directorio del análisis."

        texto = _texto_del_pdf(pdf)
        assert _paginas_del_pdf(pdf) > 0
        for clave in ("titulo", "seccion_resumen", "seccion_interpretacion"):
            assert etiqueta(clave, "es") in texto, clave

        # S2: el documento no imprime el identificador de la receta.
        assert receta_id not in texto

        # El artefacto se sirve por la ruta nueva.
        servido = cliente.get(f"/v1/artefactos/{analisis_id}/reporte.pdf")
        assert servido.status_code == 200, servido.text
        assert servido.headers["content-type"] == "application/pdf"
        assert servido.content.startswith(b"%PDF-")

        # Una figura que el análisis declaró y que ya no está en disco es un
        # hecho nuevo: el job de reporte lo avisa (L11).
        (tmp_path / "jobs" / analisis_id / "scores_gene.png").unlink()

        segundo = cliente.post(
            "/v1/reporte/",
            json={"job_id": analisis_id, "language": "es"},
        )
        assert segundo.status_code == 202, segundo.text
        job = _esperar(cliente, segundo.json()["job_id"])
        assert job["status"] == "completed", job

        avisos = job["warnings"]
        assert avisos, "El job de reporte no avisó la figura que falta."
        assert avisos[0]["code"] == "W_REPORT_FIGURE_MISSING"
        assert avisos[0]["message_key"] == "job.warnings.reportFigureMissing"


def test_el_reporte_de_un_job_real_de_diablo_cierra_el_presupuesto(
    client: Any,
    data_dir: Path,
) -> None:
    """El job real de DIABLO, alcanzado por la ruta nueva, da 5 páginas.

    Es el criterio de S2 medido sobre el job real (3 bloques, 1052
    biomarcadores): el presupuesto de páginas es un assert, no una promesa.
    """
    origen = Path(os.environ.get("PYTHOMICS_DATA_DIR", "")) / "jobs" / JOB_DIABLO_REAL
    if not (origen / "result.json").is_file():
        pytest.skip(f"El job real {JOB_DIABLO_REAL} no está en el volumen de datos.")

    destino = data_dir / "jobs" / JOB_DIABLO_REAL
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(origen, destino)

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": JOB_DIABLO_REAL, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar(client, aceptado.json()["job_id"], timeout_s=300.0)
    assert job["status"] == "completed", job

    pdf = destino / "reporte.pdf"
    assert pdf.is_file()
    assert _paginas_del_pdf(pdf) <= 7, "El reporte se pasó del presupuesto de S2."

    texto = _texto_del_pdf(pdf)
    for clave in SECCIONES:
        assert etiqueta(clave, "es") in texto, clave


# ---------------------------------------------------------------------------
# El camino determinista no necesita el stack RAG
# ---------------------------------------------------------------------------


def test_el_reporte_no_depende_del_stack_rag(
    client: Any,
    data_dir: Path,
) -> None:
    """Sin el stack RAG, el reporte determinista se genera igual."""
    if api_modulo._rag is not None:  # pragma: no cover
        pytest.skip("Este entorno tiene el stack RAG instalado.")

    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar(client, aceptado.json()["job_id"], timeout_s=120.0)
    assert job["status"] == "completed", job
    assert (data_dir / "jobs" / analisis_id / "reporte.pdf").is_file()


def test_la_narrativa_del_llm_pide_el_stack_rag(
    client: Any,
    data_dir: Path,
) -> None:
    """Con narrativa pedida y sin RAG, el error es el del LLM, no un 501."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)

    respuesta = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es", "include_llm_narrative": True},
    )

    if api_modulo._rag is not None:  # pragma: no cover
        # Con el stack RAG presente, la narrativa depende de un LLM real: el
        # job construye el indice (baja el modelo de embeddings si no esta
        # cacheado) y consulta al proveedor. No se espera: la cola es serial y
        # bloquearia el resto de la suite. El caso con RAG se cubre en la
        # prueba de humo (backend/scripts/smoke_rag.py).
        assert respuesta.status_code == 202, respuesta.text
        return
    assert respuesta.status_code == 503, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_RAG_LLM_UNAVAILABLE"
    assert error["message_key"] == "errors.ragLlmUnavailable"

    # El camino determinista no se entera: el PDF sale igual.
    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text
    job = _esperar(client, aceptado.json()["job_id"], timeout_s=120.0)
    assert job["status"] == "completed", job
    assert (data_dir / "jobs" / analisis_id / "reporte.pdf").is_file()


# ---------------------------------------------------------------------------
# El encolado
# ---------------------------------------------------------------------------


def test_el_encabezado_no_imprime_el_id_de_la_receta(
    client: Any,
    crear_dataset: Any,
    write_block: Any,
    data_dir: Path,
) -> None:
    """S2 (L16): el id de la receta es irrelevante para quien lee el reporte."""
    write_block("gene.csv", "sample,g1\nS1,1.0\nS2,2.0\n")
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager, dataset_id=dataset_id)

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text
    assert _esperar(client, aceptado.json()["job_id"])["status"] == "completed"

    texto = _texto_del_pdf(manager.root / analisis_id / "reporte.pdf")
    assert dataset_id not in texto
    for clave in ("encabezado_modelo", "encabezado_fecha", "encabezado_version"):
        assert etiqueta(clave, "es") in texto, clave


def test_sin_receta_el_reporte_no_inventa_un_nombre(
    client: Any,
    data_dir: Path,
) -> None:
    """Sin receta en la especificación, el encabezado no inventa ni id ni conteo."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager, dataset_id=None)

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text
    assert _esperar(client, aceptado.json()["job_id"])["status"] == "completed"

    texto = _texto_del_pdf(manager.root / analisis_id / "reporte.pdf")
    assert "bloques de datos" not in texto
    assert "ds_" not in texto, texto[:400]


def test_un_analisis_sin_terminar_no_encola_ningun_reporte(
    client: Any,
    data_dir: Path,
) -> None:
    """Un análisis que no terminó da 404 y no deja un job de reporte colgado."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = new_job_id()
    (manager.root / analisis_id).mkdir(parents=True)

    antes = sorted(p.name for p in manager.root.iterdir())

    respuesta = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )

    assert respuesta.status_code == 404, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_JOB_RESULT_NOT_FOUND"
    assert error["message_key"] == "errors.jobResultNotFound"

    despues = sorted(p.name for p in manager.root.iterdir())
    assert despues == antes, "Se encoló un job de reporte que no debía."


def test_regenerar_reemplaza_el_mismo_artefacto(
    client: Any,
    data_dir: Path,
) -> None:
    """Regenerar el reporte reescribe el mismo archivo, con las opciones nuevas."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)
    directorio = manager.root / analisis_id

    primero = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert primero.status_code == 202, primero.text
    assert _esperar(client, primero.json()["job_id"])["status"] == "completed"

    segundo = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "en"},
    )
    assert segundo.status_code == 202, segundo.text
    assert _esperar(client, segundo.json()["job_id"])["status"] == "completed"

    pdfs = sorted(p.name for p in directorio.glob("*.pdf"))
    assert pdfs == ["reporte.pdf"], pdfs

    texto = _texto_del_pdf(directorio / "reporte.pdf")
    assert etiqueta("seccion_trazabilidad", "en") in texto
    assert etiqueta("seccion_trazabilidad", "es") not in texto


def test_el_reporte_es_determinista(
    client: Any,
    data_dir: Path,
) -> None:
    """El mismo análisis con las mismas opciones da el mismo PDF, byte a byte."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)
    directorio = manager.root / analisis_id

    bytes_uno = None
    for _ in range(2):
        aceptado = client.post(
            "/v1/reporte/",
            json={"job_id": analisis_id, "language": "es"},
        )
        assert aceptado.status_code == 202, aceptado.text
        assert _esperar(client, aceptado.json()["job_id"])["status"] == "completed"

        contenido = (directorio / "reporte.pdf").read_bytes()
        if bytes_uno is None:
            bytes_uno = contenido
        else:
            assert contenido == bytes_uno


def test_la_figura_que_falta_deja_un_aviso_en_el_job(
    client: Any,
) -> None:
    """Una figura declarada y ausente en disco se avisa en el job del reporte."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager, con_figura_en_disco=False)

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text

    job = _esperar(client, aceptado.json()["job_id"])
    assert job["status"] == "completed", job

    avisos = job["warnings"]
    assert len(avisos) == 1, avisos
    assert avisos[0]["code"] == "W_REPORT_FIGURE_MISSING"
    assert avisos[0]["message_key"] == "job.warnings.reportFigureMissing"
    assert avisos[0]["detail"]["figure"] == "scores_gene"


def test_un_job_sin_el_campo_warnings_sigue_validando(
    client: Any,
) -> None:
    """Un job viejo, sin el campo, sigue validando y devuelve la lista vacía."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)

    # Un result.json sin la clave "warnings" (lo que guardaba el worker antes).
    resultado = json.loads(
        (manager.root / analisis_id / "result.json").read_text(encoding="utf-8")
    )
    resultado.pop("warnings")
    (manager.root / analisis_id / "result.json").write_text(
        json.dumps(resultado), encoding="utf-8"
    )

    job = client.get(f"/v1/jobs/{analisis_id}/")
    assert job.status_code == 200, job.text
    cuerpo = job.json()
    assert cuerpo["warnings"] == []
    assert cuerpo["result"]["warnings"] == []


def test_se_puede_cancelar_un_job_de_reporte(
    client: Any,
) -> None:
    """DELETE cancela un job de reporte, igual que a uno de análisis."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)

    # Un job delante en la cola ocupa al hilo: el de reporte queda en "queued".
    ocupante = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert ocupante.status_code == 202, ocupante.text

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text
    job_id = aceptado.json()["job_id"]

    cancelacion = client.delete(f"/v1/jobs/{job_id}/")
    assert cancelacion.status_code == 202, cancelacion.text
    assert cancelacion.json()["job_id"] == job_id

    job = client.get(f"/v1/jobs/{job_id}/").json()
    assert job["status"] == "cancelled", job


# ---------------------------------------------------------------------------
# El worker del reporte (in-process: el subproceso no lo ve la cobertura)
# ---------------------------------------------------------------------------


def _spec_del_reporte(
    tmp_path: Path,
    analisis_id: str,
    *,
    include_llm_narrative: bool = False,
) -> Any:
    """La especificación de un job de reporte, como la arma la API."""
    from app.schemas import ReportJobSpec

    analisis = tmp_path / "jobs" / analisis_id
    return ReportJobSpec.model_validate(
        {
            "kind": "report",
            "job_id": "job_reporte",
            "analysis_job_id": analisis_id,
            "analysis_dir": str(analisis),
            "artifact": str(analisis / "reporte.pdf"),
            "language": "es",
            "include_llm_narrative": include_llm_narrative,
            "dataset_name": "ds_000000000000",
            "paths": {
                "spec": str(tmp_path / "spec.json"),
                "progress": str(tmp_path / "progress.json"),
                "error": str(tmp_path / "error.json"),
                "log": str(tmp_path / "worker.log"),
                "report": str(tmp_path / "report.json"),
            },
        }
    )


def test_el_worker_del_reporte_escribe_el_pdf_y_sus_metadatos(
    tmp_path: Path,
) -> None:
    """El worker del reporte deja el PDF y el ``report.json`` con sus avisos."""
    from app.worker import run_report_job

    analisis = tmp_path / "jobs" / "job_analisis"
    analisis.mkdir(parents=True)
    (analisis / "result.json").write_text(
        json.dumps(_resultado()), encoding="utf-8"
    )
    (analisis / "scores_gene.png").write_bytes(_png())

    spec = _spec_del_reporte(tmp_path, "job_analisis")
    run_report_job(spec)

    pdf = analisis / "reporte.pdf"
    assert pdf.is_file()
    assert _paginas_del_pdf(pdf) > 0

    meta = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert meta["analysis_job_id"] == "job_analisis"
    assert meta["artifact"] == str(pdf)
    assert meta["pages"] > 0
    assert meta["warnings"] == []


def test_el_worker_del_reporte_avisa_la_figura_que_no_esta(
    tmp_path: Path,
) -> None:
    """La figura que el análisis declara y no está en disco deja un aviso."""
    from app.worker import run_report_job

    analisis = tmp_path / "jobs" / "job_analisis"
    analisis.mkdir(parents=True)
    (analisis / "result.json").write_text(
        json.dumps(_resultado()), encoding="utf-8"
    )

    spec = _spec_del_reporte(tmp_path, "job_analisis")
    run_report_job(spec)

    meta = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert len(meta["warnings"]) == 1, meta
    assert meta["warnings"][0]["code"] == "W_REPORT_FIGURE_MISSING"
    assert meta["warnings"][0]["message_key"] == "job.warnings.reportFigureMissing"


def test_el_worker_del_reporte_falla_si_el_analisis_no_esta(
    tmp_path: Path,
) -> None:
    """Sin ``result.json`` del análisis, el job de reporte falla con su error."""
    from app.errors import PythomicsError
    from app.worker import run_report_job

    (tmp_path / "jobs" / "job_analisis").mkdir(parents=True)
    spec = _spec_del_reporte(tmp_path, "job_analisis")

    with pytest.raises(PythomicsError) as error:
        run_report_job(spec)

    assert error.value.code.value == "E_JOB_RESULT_NOT_FOUND"


def test_el_worker_del_reporte_pide_el_stack_rag_para_la_narrativa(
    tmp_path: Path,
) -> None:
    """La narrativa sin stack RAG falla con el error del LLM, no con un 501."""
    if api_modulo._rag is not None:  # pragma: no cover
        pytest.skip("Este entorno tiene el stack RAG instalado.")

    from app.errors import PythomicsError
    from app.worker import run_report_job

    analisis = tmp_path / "jobs" / "job_analisis"
    analisis.mkdir(parents=True)
    (analisis / "result.json").write_text(
        json.dumps(_resultado()), encoding="utf-8"
    )

    spec = _spec_del_reporte(tmp_path, "job_analisis", include_llm_narrative=True)
    with pytest.raises(PythomicsError) as error:
        run_report_job(spec)

    assert error.value.code.value == "E_RAG_LLM_UNAVAILABLE"


# ---------------------------------------------------------------------------
# La ruta de artefactos
# ---------------------------------------------------------------------------


def test_el_artefacto_se_sirve_y_no_deja_salir_del_job(
    client: Any,
    data_dir: Path,
) -> None:
    """El PDF se sirve; un nombre con traversal no puede escapar del job."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)

    aceptado = client.post(
        "/v1/reporte/",
        json={"job_id": analisis_id, "language": "es"},
    )
    assert aceptado.status_code == 202, aceptado.text
    assert _esperar(client, aceptado.json()["job_id"])["status"] == "completed"

    valido = client.get(f"/v1/artefactos/{analisis_id}/reporte.pdf")
    assert valido.status_code == 200, valido.text
    assert valido.headers["content-type"] == "application/pdf"
    assert valido.content.startswith(b"%PDF-")

    traversal = client.get(
        f"/v1/artefactos/{analisis_id}/{quote('../reporte.pdf', safe='')}"
    )
    assert traversal.status_code != 200
    assert b"%PDF-" not in traversal.content

    desconocido = client.get("/v1/artefactos/job_000000000000/reporte.pdf")
    assert desconocido.status_code == 404, desconocido.text


def test_la_ruta_de_figuras_sigue_sirviendo_png(
    client: Any,
    data_dir: Path,
) -> None:
    """La ruta de las figuras no cambia: mismo archivo, mismo tipo de contenido."""
    manager: JobManager = app.state.JOB_MANAGER
    analisis_id = _job_de_analisis(manager)

    figura = client.get(f"/v1/files/{analisis_id}/scores_gene.png")
    assert figura.status_code == 200, figura.text
    assert figura.headers["content-type"] == "image/png"
    assert figura.content.startswith(b"\x89PNG")

    traversal = client.get(
        f"/v1/files/{analisis_id}/{quote('../scores_gene.png', safe='')}"
    )
    assert traversal.status_code != 200


# ---------------------------------------------------------------------------
# El contrato compartido
# ---------------------------------------------------------------------------


def test_el_contrato_compartido_declara_el_reporte_y_los_artefactos() -> None:
    """La ruta nueva entra al contrato compartido (S12)."""
    contrato = json.loads(
        (Path(__file__).with_name("contract.json")).read_text(encoding="utf-8")
    )

    peticiones = {peticion["name"]: peticion for peticion in contrato["requests"]}
    assert "runReport" in peticiones, contrato["requests"]
    assert peticiones["runReport"]["method"] == "POST"
    assert peticiones["runReport"]["path"] == "/v1/reporte/"
    assert peticiones["runReport"]["status"] == 202

    assert "getReportArtifact" in peticiones
    assert peticiones["getReportArtifact"]["method"] == "GET"
    assert peticiones["getReportArtifact"]["path"].startswith("/v1/artefactos/")

    respuestas = contrato["responses"]
    assert "reporteAccepted" in respuestas, list(respuestas)
    campos = {campo["path"] for campo in respuestas["reporteAccepted"]["fields"]}
    assert "job_id" in campos

    # El job declara sus avisos: el campo existe y es una lista.
    campos_job = {campo["path"] for campo in respuestas["job"]["fields"]}
    assert "warnings" in campos_job
    assert "warnings[].code" in campos_job


def test_si_la_narrativa_falla_el_job_termina_con_un_aviso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fallo del LLM no rompe el reporte: deja un aviso con el motivo.

    El caso real: el modelo configurado no existe en el proveedor. Antes el
    error se tragaba y el PDF llevaba una frase con la explicación, sin que
    nadie supiera la causa; ahora el job termina y el aviso la dice.
    """
    from app import worker as worker_modulo
    from app.worker import run_report_job

    def _falla(*args: Any, **kwargs: Any) -> str:
        raise RuntimeError("Error code: 404 - model 'llama3.1:8b' not found")

    monkeypatch.setattr(worker_modulo, "_narrativa_del_llm", _falla)

    analisis = tmp_path / "jobs" / "job_analisis"
    analisis.mkdir(parents=True)
    (analisis / "result.json").write_text(json.dumps(_resultado()), encoding="utf-8")

    spec = _spec_del_reporte(tmp_path, "job_analisis", include_llm_narrative=True)
    run_report_job(spec)

    meta = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    narrativa = [
        a
        for a in meta["warnings"]
        if a["code"] == "W_REPORT_NARRATIVE_UNAVAILABLE"
    ]
    assert len(narrativa) == 1, meta["warnings"]
    assert narrativa[0]["message_key"] == "job.warnings.reportNarrativeUnavailable"
    assert narrativa[0]["detail"]["motivo"] == "modelo_inexistente"
    # El PDF sale igual, con la interpretación determinista.
    assert (analisis / "reporte.pdf").is_file()


def test_el_motivo_de_la_narrativa_se_clasifica() -> None:
    """Cada fallo se traduce a un motivo corto y traducible."""
    from app.worker import _motivo_de_narrativa

    assert _motivo_de_narrativa(RuntimeError("404 - model 'x' not found")) == (
        "modelo_inexistente"
    )
    assert _motivo_de_narrativa(RuntimeError("401 Unauthorized")) == "clave_invalida"
    assert _motivo_de_narrativa(RuntimeError("Connection refused")) == (
        "proveedor_inalcanzable"
    )
    assert _motivo_de_narrativa(RuntimeError("Request timed out")) == "tiempo_agotado"
    assert _motivo_de_narrativa(RuntimeError("algo raro")) == "error_desconocido"


def test_si_la_narrativa_se_corta_deja_un_aviso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El modelo que se topa con el tope de tokens deja la narrativa a medias.

    Se avisa porque el PDF no lo dice: el lector ve un texto que termina en
    mitad y no sabe por qué.
    """
    from app import worker as worker_modulo
    from app.worker import run_report_job

    monkeypatch.setattr(
        worker_modulo, "_narrativa_del_llm", lambda *a, **k: ("texto a medias", "length")
    )

    analisis = tmp_path / "jobs" / "job_analisis"
    analisis.mkdir(parents=True)
    (analisis / "result.json").write_text(json.dumps(_resultado()), encoding="utf-8")

    spec = _spec_del_reporte(tmp_path, "job_analisis", include_llm_narrative=True)
    run_report_job(spec)

    meta = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    truncados = [
        a for a in meta["warnings"] if a["code"] == "W_REPORT_NARRATIVE_TRUNCATED"
    ]
    assert len(truncados) == 1, meta["warnings"]
    assert truncados[0]["message_key"] == "job.warnings.reportNarrativeTruncated"
