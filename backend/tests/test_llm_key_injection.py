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

"""La clave del LLM viaja del proceso Electron al proceso hijo (P5).

Dos propiedades que no se pueden relajar:

1. La clave **no se escribe nunca en disco**. El ``spec.json`` del job es un
   archivo: si la clave estuviera ahí, quedaría en el disco (RNF-S-1).
2. La clave **sí llega al proceso hijo**, por el entorno (``Popen(env=...)``),
   que es el único canal que el worker puede leer.

Además: al terminar el job, la clave desaparece de la memoria del gestor.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.jobs import JobManager


def _spec_de_analisis(job_id: str, directorio: Path) -> None:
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


def _analisis_terminado(tmp_path: Path) -> tuple[Path, Path]:
    analisis = tmp_path / "analisis"
    analisis.mkdir()
    _spec_de_analisis("job_analisis0001", analisis)
    (analisis / "result.json").write_text('{"ok": true}', encoding="utf-8")
    return analisis, analisis


def test_la_clave_no_se_escribe_en_el_spec(tmp_path: Path) -> None:
    """El spec.json es un archivo en disco: la clave no puede estar ahí."""
    gestor = JobManager(tmp_path / "jobs")
    try:
        analisis, _ = _analisis_terminado(tmp_path)

        job_id = gestor.create_report(
            analysis_job_id="job_analisis0001",
            analysis_dir=analisis,
            include_llm_narrative=True,
            llm_key="sk-secreta-de-prueba",
        )

        spec = (gestor.root / job_id / "spec.json").read_text(encoding="utf-8")
        assert "sk-secreta-de-prueba" not in spec
        assert "llm_key" not in spec
        assert "api_key" not in spec
    finally:
        gestor.shutdown()


def test_la_clave_queda_en_memoria_hasta_que_el_job_parte(tmp_path: Path) -> None:
    gestor = JobManager(tmp_path / "jobs")
    try:
        analisis, _ = _analisis_terminado(tmp_path)

        job_id = gestor.create_report(
            analysis_job_id="job_analisis0001",
            analysis_dir=analisis,
            llm_key="sk-secreta-de-prueba",
        )

        assert gestor._llm_keys[job_id] == "sk-secreta-de-prueba"
    finally:
        gestor.shutdown()


def test_el_proceso_hijo_recibe_la_clave_por_el_entorno(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La clave llega al worker por ``env``, que es lo que el worker lee."""
    gestor = JobManager(tmp_path / "jobs")
    capturado: dict[str, Any] = {}

    class _ProcesoFalso:
        def __init__(self) -> None:
            self.returncode = 0

        def poll(self) -> int | None:
            return 0

        def wait(self) -> int:
            return 0

        def kill(self) -> None:
            return None

    def _popen_falso(args: list[str], **kwargs: Any) -> _ProcesoFalso:
        capturado["env"] = kwargs.get("env")
        capturado["args"] = args
        return _ProcesoFalso()

    monkeypatch.setattr(subprocess, "Popen", _popen_falso)

    try:
        analisis, _ = _analisis_terminado(tmp_path)
        job_id = gestor.create_report(
            analysis_job_id="job_analisis0001",
            analysis_dir=analisis,
            llm_key="sk-secreta-de-prueba",
        )
        gestor._run_job(job_id)

        assert capturado["env"]["PYTHOMICS_LLM_KEY"] == "sk-secreta-de-prueba"
    finally:
        gestor.shutdown()


def test_sin_clave_el_entorno_no_trae_la_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un proveedor local (Ollama) no necesita clave: no se inventa una."""
    gestor = JobManager(tmp_path / "jobs")
    capturado: dict[str, Any] = {}

    class _ProcesoFalso:
        def poll(self) -> int | None:
            return 0

        def wait(self) -> int:
            return 0

        def kill(self) -> None:
            return None

    def _popen_falso(args: list[str], **kwargs: Any) -> _ProcesoFalso:
        capturado["env"] = kwargs.get("env")
        return _ProcesoFalso()

    monkeypatch.setattr(subprocess, "Popen", _popen_falso)

    try:
        analisis, _ = _analisis_terminado(tmp_path)
        job_id = gestor.create_report(
            analysis_job_id="job_analisis0001",
            analysis_dir=analisis,
        )
        gestor._run_job(job_id)

        assert "PYTHOMICS_LLM_KEY" not in capturado["env"]
    finally:
        gestor.shutdown()


def test_la_clave_se_borra_cuando_el_job_termino(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gestor = JobManager(tmp_path / "jobs")

    class _ProcesoFalso:
        def poll(self) -> int | None:
            return 0

        def wait(self) -> int:
            return 0

        def kill(self) -> None:
            return None

    monkeypatch.setattr(subprocess, "Popen", lambda args, **kwargs: _ProcesoFalso())

    try:
        analisis, _ = _analisis_terminado(tmp_path)
        job_id = gestor.create_report(
            analysis_job_id="job_analisis0001",
            analysis_dir=analisis,
            llm_key="sk-secreta-de-prueba",
        )
        gestor._run_job(job_id)

        assert job_id not in gestor._llm_keys
    finally:
        gestor.shutdown()
