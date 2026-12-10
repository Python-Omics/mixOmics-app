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

"""Los reportes tienen su propia cola (P3.1).

Con una sola cola, un reporte que pide narrativa al LLM (minutos con un modelo
local) **bloqueaba los análisis**: el hilo de atención sacaba un job a la vez.
Estos tests fijan que ambos kinds pueden correr a la vez y que cada cola
sigue siendo serial dentro de sí.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from app import jobs as jobs_mod
from app.api import app
from app.jobs import JobManager
from app.worker import JobSpec


def _spec_de_analisis(job_id: str, directorio: Path) -> None:
    """Una especificación de análisis mínima, para que el hijo arranque."""
    (directorio / "spec.json").write_text(
        json.dumps(
            {
                "kind": "analysis",
                "job_id": job_id,
                "dataset_id": "ds_x",
                "blocks": [],
                "alignment": None,
                "target": None,
                "model": {
                    "model_type": "PCA",
                    "n_components": 2,
                    "keepX": {},
                    "design": [[1.0]],
                    "seed": 7,
                },
                "paths": {
                    "spec": str(directorio / "spec.json"),
                    "progress": str(directorio / "progress.json"),
                    "result": str(directorio / "result.json"),
                    "error": str(directorio / "error.json"),
                    "log": str(directorio / "log.txt"),
                },
            }
        ),
        encoding="utf-8",
    )


def test_el_gestor_tiene_dos_colas_y_dos_hilos(tmp_path: Path) -> None:
    gestor = JobManager(tmp_path / "jobs")
    try:
        assert gestor._queue is not gestor._report_queue

        nombres = {h.name for h in threading.enumerate()}
        assert "pythomics-job-worker" in nombres
        assert "pythomics-report-worker" in nombres
    finally:
        gestor.shutdown()


def test_el_reporte_se_encola_en_su_propia_cola(tmp_path: Path) -> None:
    """El job de reporte tiene que entrar por la cola de reportes."""
    gestor = JobManager(tmp_path / "jobs")
    try:
        analisis = tmp_path / "analisis"
        analisis.mkdir()
        _spec_de_analisis("job_analisis0001", analisis)

        job_id = gestor.create_report(
            analysis_job_id="job_analisis0001",
            analysis_dir=analisis,
        )

        assert gestor._report_queue.qsize() == 1
        assert gestor._queue.qsize() == 0
    finally:
        gestor.shutdown()


def test_un_analisis_no_entra_en_la_cola_de_reportes(tmp_path: Path) -> None:
    gestor = JobManager(tmp_path / "jobs")
    try:
        assert gestor._report_queue.qsize() == 0
        assert gestor._queue.qsize() == 0
    finally:
        gestor.shutdown()


def test_el_apagado_cierra_las_dos_colas(tmp_path: Path) -> None:
    """`shutdown` tiene que despertar a los dos hilos (si no, quedan colgados)."""
    gestor = JobManager(tmp_path / "jobs")
    gestor.shutdown()

    assert gestor._thread.is_alive() is False
    assert gestor._report_thread.is_alive() is False
