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

"""Cola serial y protocolo de archivos para los jobs de análisis.

La API no calcula: encola una especificación y un proceso hijo la ejecuta. El
protocolo entre ambos vive en archivos dentro de
``<DATA_DIR>/jobs/<job_id>/``:

* ``spec.json``: trabajo completo que se entrega al hijo por ``argv``;
* ``progress.json``: etapa actual, reescrita de forma atómica;
* ``result.json``: resultado serializable del análisis;
* ``report.json``: metadatos del reporte (solo en los jobs de reporte);
* ``error.json``: error estructurado si el trabajo falla;
* ``worker.log``: salida estándar y de error del proceso hijo.

La cola es **serial**: hay un solo proceso de cálculo activo. Así el pico de
memoria del trabajo no se multiplica y se respeta el techo de 4 GB de
RNF-R-3. Este módulo no importa ``pythomics`` ni ``rpy2``: el único proceso
que puede importar la biblioteca analítica es el worker hijo.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.errors import ErrorCode, PythomicsError
from app.schemas import (
    ApiError,
    Dataset,
    ErrorEnvelope,
    FigureWarning,
    Job,
    ModelRequest,
    ModelResult,
    Progress,
    ReportOutcome,
)

#: Formato estricto del identificador de un job.
JOB_ID_PATTERN = re.compile(r"^job_[0-9a-f]{12}$")

#: Prefijo de los identificadores de job.
JOB_ID_PREFIX = "job_"

#: Cantidad de hexadecimales del identificador.
JOB_ID_HEX_LENGTH = 12

#: Cantidad total de etapas que informa el progreso.
TOTAL_STAGES = 6

#: Nombres de los archivos del protocolo dentro del directorio del job.
SPEC_FILENAME = "spec.json"
PROGRESS_FILENAME = "progress.json"
RESULT_FILENAME = "result.json"
ERROR_FILENAME = "error.json"
LOG_FILENAME = "worker.log"

#: Metadatos del job de reporte (el PDF que produjo y sus avisos).
REPORT_FILENAME = "report.json"

#: Tipo de trabajo de un job.
KIND_ANALYSIS = "analysis"
KIND_REPORT = "report"

#: El RCC: el único modelo que viaja con dos bloques y su regularización.
MODELO_RCC = "RCC"

#: Nombre del PDF del reporte: uno por job de análisis, y se reescribe.
REPORTE_PDF_NAME = "reporte.pdf"

#: Etapas de un job de reporte (cargar el resultado y armar el PDF).
TOTAL_STAGES_REPORTE = 2


def new_job_id() -> str:
    """Genera un identificador de job nuevo."""
    return f"{JOB_ID_PREFIX}{uuid4().hex[:JOB_ID_HEX_LENGTH]}"


def write_json_atomic(path: Path, payload: Any) -> None:
    """Escribe un JSON de forma atómica.

    Primero se escribe un temporal en el mismo directorio y después se
    renombra con :func:`os.replace`. Un lector concurrente nunca observa un
    JSON a medio escribir.

    En Windows el renombrado falla con ``Permission denied`` si el archivo
    destino está abierto en otro proceso: el backend abre ``progress.json``
    para leerlo mientras el worker hijo lo reescribe, y Windows no permite
    reemplazar un archivo abierto. Por eso el renombrado se reintenta.
    """
    temporal = path.with_name(f"{path.name}.{uuid4().hex[:8]}.tmp")
    try:
        temporal.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        _renombrar(temporal, path)
    except OSError:
        try:
            temporal.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _renombrar(origen: Path, destino: Path, intentos: int = 25) -> None:
    """Renombra un archivo reintentando si el destino está abierto.

    En Linux el renombrado nunca falla por esto; en Windows sí, y el
    ``Permission denied`` dura lo que el lector tarda en cerrar el archivo
    (microsegundos), así que un par de esperas cortas lo resuelven.

    :param origen: archivo temporal ya escrito.
    :param destino: ruta final.
    :param intentos: cuántas veces se reintenta antes de rendirse.
    """
    for intento in range(intentos):
        try:
            os.replace(origen, destino)
            return
        except PermissionError:
            if intento == intentos - 1:
                raise
            time.sleep(0.02)


def _leer_texto(path: Path, intentos: int = 25) -> str:
    """Lee un archivo reintentando si está siendo reemplazado.

    Es el otro lado de la misma carrera: en Windows, mientras el escritor
    renombra el temporal sobre el destino, el archivo queda *delete-pending*
    y abrirlo falla con ``Permission denied``. La ventana es cortísima, pero
    el backend consulta el progreso del job en cada ``GET``, así que aparece.

    :param path: archivo a leer.
    :param intentos: cuántas veces se reintenta antes de rendirse.
    :returns: el contenido del archivo.
    """
    for intento in range(intentos):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if intento == intentos - 1:
                raise
            time.sleep(0.02)


def write_error(path: Path, error: ApiError) -> None:
    """Escribe un error en el sobre uniforme del protocolo."""
    write_json_atomic(
        path,
        ErrorEnvelope(error=error).model_dump(mode="json"),
    )


@dataclass(frozen=True, slots=True)
class JobPaths:
    """Rutas de los archivos que pertenecen a un job."""

    directory: Path
    spec: Path
    progress: Path
    result: Path
    error: Path
    log: Path
    report: Path

    @classmethod
    def for_job(cls, root: Path, job_id: str) -> "JobPaths":
        """Construye las rutas de un job después de validar su identificador."""
        directory = cls._validated_directory(root, job_id)
        return cls(
            directory=directory,
            spec=directory / SPEC_FILENAME,
            progress=directory / PROGRESS_FILENAME,
            result=directory / RESULT_FILENAME,
            error=directory / ERROR_FILENAME,
            log=directory / LOG_FILENAME,
            report=directory / REPORT_FILENAME,
        )

    @staticmethod
    def _validated_directory(root: Path, job_id: str) -> Path:
        """Valida el identificador antes de construir cualquier ruta."""
        if not job_id or not JOB_ID_PATTERN.match(job_id):
            raise PythomicsError(
                ErrorCode.E_JOB_NOT_FOUND,
                detail={"job_id": job_id},
            )
        return Path(root) / job_id


@dataclass(slots=True)
class _JobState:
    """Estado mutable de un job conocido por el gestor."""

    status: str
    kind: str = KIND_ANALYSIS
    process: subprocess.Popen[bytes] | None = None


class JobManager:
    """Gestiona la cola serial y el ciclo de vida de los procesos hijo."""

    def __init__(self, root: Path) -> None:
        """Crea el gestor y su hilo de atención de la cola.

        Parámetros:
            root: Directorio donde viven los jobs. Se crea si no existe.
        """
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._queue: queue.Queue[str | None] = queue.Queue()
        # Los reportes van a su propia cola: consultar a un LLM local puede
        # tardar minutos, y con una sola cola bloquearía los análisis.
        self._report_queue: queue.Queue[str | None] = queue.Queue()
        self._states: dict[str, _JobState] = {}
        # Las claves de LLM viven SOLO en memoria: el spec.json se escribe en
        # disco y la clave no puede quedar ahí (RNF-S-1). Se leen al encolar
        # el job y se pasan al proceso hijo por el entorno.
        self._llm_keys: dict[str, str] = {}
        self._lock = threading.RLock()
        self._stopping = False
        self._thread = threading.Thread(
            target=self._consume_queue,
            name="pythomics-job-worker",
            daemon=True,
        )
        self._thread.start()
        self._report_thread = threading.Thread(
            target=self._consume_report_queue,
            name="pythomics-report-worker",
            daemon=True,
        )
        self._report_thread.start()

    def create(self, dataset: Dataset, model: ModelRequest) -> str:
        """Crea la especificación de un job y lo encola.

        La receta completa viaja en el spec: el hijo no consulta la API ni
        necesita al proceso padre para saber qué bloques y qué alineación debe
        materializar.

        Devuelve:
            El identificador del job recién creado.
        """
        job_id = new_job_id()
        paths = JobPaths.for_job(self.root, job_id)
        paths.directory.mkdir(parents=True, exist_ok=False)

        target = model.target if model.target is not None else dataset.target
        alignment = (
            dataset.alignment.model_dump(mode="json")
            if dataset.alignment is not None
            else None
        )
        modelo_spec: dict[str, Any] = {
            "model_type": model.model_type,
            "n_components": model.n_components,
            "keepX": model.keepX,
            "design": model.design,
            "seed": model.seed,
        }
        if model.model_type == MODELO_RCC:
            # El RCC es el único modelo con dos bloques y su regularización:
            # los demás no los usan y el spec no los lleva.
            modelo_spec.update(
                {
                    "x_block": model.x_block,
                    "y_block": model.y_block,
                    "method": model.method,
                    "lambda1": model.lambda1,
                    "lambda2": model.lambda2,
                }
            )
        spec = {
            "kind": KIND_ANALYSIS,
            "job_id": job_id,
            "dataset_id": dataset.id,
            "blocks": [block.model_dump(mode="json") for block in dataset.blocks],
            "alignment": alignment,
            "target": target.model_dump(mode="json") if target is not None else None,
            "model": modelo_spec,
            "paths": {
                "spec": str(paths.spec),
                "progress": str(paths.progress),
                "result": str(paths.result),
                "error": str(paths.error),
                "log": str(paths.log),
            },
        }

        write_json_atomic(paths.spec, spec)
        write_json_atomic(
            paths.progress,
            Progress(stage="queued", index=0, total=TOTAL_STAGES).model_dump(
                mode="json"
            ),
        )
        paths.log.touch(exist_ok=True)

        with self._lock:
            self._states[job_id] = _JobState(status="queued", kind=KIND_ANALYSIS)
        self._queue.put(job_id)
        return job_id

    def create_report(
        self,
        *,
        analysis_job_id: str,
        analysis_dir: Path,
        language: str = "es",
        include_llm_narrative: bool = False,
        dataset_name: str | None = None,
        llm_key: str | None = None,
    ) -> str:
        """Crea la especificación de un job de reporte y lo encola.

        El PDF es **uno por análisis**: se escribe en el directorio del job de
        análisis (``reporte.pdf``), así que regenerarlo reescribe el mismo
        archivo en vez de acumular artefactos.

        Devuelve:
            El identificador del job de reporte recién creado.
        """
        job_id = new_job_id()
        paths = JobPaths.for_job(self.root, job_id)
        paths.directory.mkdir(parents=True, exist_ok=False)

        analysis_dir = Path(analysis_dir)
        artifact = analysis_dir / REPORTE_PDF_NAME
        spec = {
            "kind": KIND_REPORT,
            "job_id": job_id,
            "analysis_job_id": analysis_job_id,
            "analysis_dir": str(analysis_dir),
            "artifact": str(artifact),
            "language": language,
            "include_llm_narrative": include_llm_narrative,
            "dataset_name": dataset_name,
            "paths": {
                "spec": str(paths.spec),
                "progress": str(paths.progress),
                "error": str(paths.error),
                "log": str(paths.log),
                "report": str(paths.report),
            },
        }

        write_json_atomic(paths.spec, spec)
        write_json_atomic(
            paths.progress,
            Progress(stage="queued", index=0, total=TOTAL_STAGES_REPORTE).model_dump(
                mode="json"
            ),
        )
        paths.log.touch(exist_ok=True)

        with self._lock:
            self._states[job_id] = _JobState(status="queued", kind=KIND_REPORT)
            if llm_key:
                self._llm_keys[job_id] = llm_key
        self._report_queue.put(job_id)
        return job_id

    def dataset_id(self, job_id: str) -> str | None:
        """La receta del job, leída de su especificación.

        El proceso hijo no alcanza el registro de recetas: el nombre real de
        la receta lo resuelve quien encola el reporte.
        """
        try:
            paths = JobPaths.for_job(self.root, job_id)
        except PythomicsError:
            return None

        try:
            payload = json.loads(_leer_texto(paths.spec))
        except (OSError, ValueError):
            return None

        if not isinstance(payload, dict):
            return None
        valor = payload.get("dataset_id")
        return str(valor) if valor else None

    def get(self, job_id: str) -> Job:
        """Devuelve el estado actual de un job.

        El estado terminal se combina con los archivos del directorio: el
        resultado y el error no se guardan únicamente en memoria.
        """
        paths = JobPaths.for_job(self.root, job_id)
        if not paths.directory.is_dir():
            raise PythomicsError(
                ErrorCode.E_JOB_NOT_FOUND,
                detail={"job_id": job_id},
            )

        with self._lock:
            state = self._states.get(job_id)
            if state is None:
                kind = self._kind_de(paths)
                status = self._infer_status(paths, kind)
            else:
                kind = state.kind
                status = state.status

        if kind == KIND_REPORT:
            # Un job de reporte no tiene resultado: `Job.result` es del
            # análisis (S9). Sus avisos van en el campo del job.
            return Job(
                job_id=job_id,
                status=status,
                progress=self._read_progress(paths.progress),
                result=None,
                error=self._read_error(paths.error),
                warnings=self._read_warnings(paths.report),
            )

        return Job(
            job_id=job_id,
            status=status,
            progress=self._read_progress(paths.progress),
            result=self._read_result(paths.result),
            error=self._read_error(paths.error),
        )

    def cancel(self, job_id: str) -> str:
        """Cancela un job y mata su proceso hijo si todavía está corriendo.

        La cancelación es idempotente: un job ya terminado conserva su estado
        final.
        """
        paths = JobPaths.for_job(self.root, job_id)
        if not paths.directory.is_dir():
            raise PythomicsError(
                ErrorCode.E_JOB_NOT_FOUND,
                detail={"job_id": job_id},
            )

        with self._lock:
            state = self._states.get(job_id)
            if state is None:
                kind = self._kind_de(paths)
                state = _JobState(status=self._infer_status(paths, kind), kind=kind)
                self._states[job_id] = state

            if state.status in {"completed", "failed", "cancelled"}:
                return state.status

            state.status = "cancelled"
            process = state.process

        if process is not None and process.poll() is None:
            try:
                process.kill()
            except OSError:
                # El proceso pudo terminar entre ``poll`` y ``kill``. El hilo
                # que lo supervisa conserva el estado terminal real.
                pass

        return "cancelled"

    def shutdown(self) -> None:
        """Detiene la cola y cancela el proceso activo.

        Se usa al cerrar la aplicación y al terminar una prueba, para no
        dejar procesos analíticos huérfanos.
        """
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            active_processes = [
                state.process
                for state in self._states.values()
                if state.process is not None
            ]
            for state in self._states.values():
                if state.status in {"queued", "running"}:
                    state.status = "cancelled"

        for process in active_processes:
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass

        self._queue.put(None)
        self._report_queue.put(None)
        self._thread.join(timeout=5)
        self._report_thread.join(timeout=5)

    def _consume_queue(self) -> None:
        """Atiende los jobs uno por uno mientras el gestor esté activo."""
        self._consume(self._queue)

    def _consume_report_queue(self) -> None:
        """Atiende los reportes, en su propia cola y en paralelo con los análisis."""
        self._consume(self._report_queue)

    def _consume(self, cola: queue.Queue[str | None]) -> None:
        """Saca jobs de una cola y los ejecuta de a uno."""
        while True:
            job_id = cola.get()
            try:
                if job_id is None:
                    return
                self._run_job(job_id)
            finally:
                cola.task_done()

    def _run_job(self, job_id: str) -> None:
        """Ejecuta un job y actualiza su estado terminal."""
        paths = JobPaths.for_job(self.root, job_id)

        with self._lock:
            state = self._states.get(job_id)
            if state is None:
                state = _JobState(status="queued")
                self._states[job_id] = state
            if state.status != "queued":
                return
            state.status = "running"
            kind = state.kind

        backend_dir = Path(__file__).resolve().parent.parent
        entorno = os.environ.copy()
        with self._lock:
            clave = self._llm_keys.get(job_id)
        if clave:
            entorno["PYTHOMICS_LLM_KEY"] = clave
        try:
            with paths.log.open("ab") as log:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "app.worker",
                        str(paths.spec),
                    ],
                    cwd=str(backend_dir),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=entorno,
                )
        except OSError as exc:
            error = ApiError(
                code=ErrorCode.E_WORKER_CRASHED.value,
                message_key="errors.workerCrashed",
                detail={"reason": str(exc)},
            )
            try:
                write_error(paths.error, error)
            finally:
                with self._lock:
                    state = self._states[job_id]
                    state.status = "failed"
            return

        with self._lock:
            state = self._states[job_id]
            state.process = process
            cancelled = state.status == "cancelled"

        if cancelled and process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass

        return_code = process.wait()

        with self._lock:
            self._llm_keys.pop(job_id, None)
            state = self._states[job_id]
            state.process = None
            if state.status == "cancelled":
                return

            if kind == KIND_REPORT:
                # El worker del reporte deja sus metadatos, no un resultado.
                if paths.report.is_file():
                    state.status = "completed"
                    return
            elif paths.result.is_file():
                state.status = "completed"
                return

            if paths.error.is_file():
                state.status = "failed"
                return

        error = ApiError(
            code=ErrorCode.E_WORKER_CRASHED.value,
            message_key="errors.workerCrashed",
            detail={"return_code": return_code},
        )
        try:
            write_error(paths.error, error)
        finally:
            with self._lock:
                state = self._states[job_id]
                state.status = "failed"

    @staticmethod
    def _kind_de(paths: JobPaths) -> str:
        """El tipo de trabajo de un job, leído de su especificación.

        Las especificaciones viejas (las analyses anteriores a los jobs de
        reporte) no traen el campo: son análisis.
        """
        try:
            payload = json.loads(_leer_texto(paths.spec))
        except (OSError, ValueError):
            return KIND_ANALYSIS
        if not isinstance(payload, dict):
            return KIND_ANALYSIS
        kind = payload.get("kind")
        return str(kind) if kind else KIND_ANALYSIS

    @staticmethod
    def _infer_status(paths: JobPaths, kind: str = KIND_ANALYSIS) -> str:
        """Deduce el estado de un job que no está en memoria."""
        if kind == KIND_REPORT:
            if paths.report.is_file():
                return "completed"
        elif paths.result.is_file():
            return "completed"
        if paths.error.is_file():
            return "failed"
        return "queued"

    @staticmethod
    def _read_progress(path: Path) -> Progress | None:
        """Lee el progreso del job, si existe."""
        if not path.is_file():
            return None
        try:
            return Progress.model_validate_json(_leer_texto(path))
        except (OSError, ValueError) as exc:
            raise PythomicsError(
                ErrorCode.E_UNEXPECTED,
                detail={"file": path.name, "reason": str(exc)},
            ) from exc

    @staticmethod
    def _read_result(path: Path) -> ModelResult | None:
        """Lee el resultado del job, si existe."""
        if not path.is_file():
            return None
        try:
            return ModelResult.model_validate_json(_leer_texto(path))
        except (OSError, ValueError) as exc:
            raise PythomicsError(
                ErrorCode.E_UNEXPECTED,
                detail={"file": path.name, "reason": str(exc)},
            ) from exc

    @staticmethod
    def _read_error(path: Path) -> ApiError | None:
        """Lee el error estructurado del job, si existe."""
        if not path.is_file():
            return None
        try:
            payload = json.loads(_leer_texto(path))
            if isinstance(payload, dict) and "error" in payload:
                payload = payload["error"]
            return ApiError.model_validate(payload)
        except (OSError, ValueError) as exc:
            raise PythomicsError(
                ErrorCode.E_UNEXPECTED,
                detail={"file": path.name, "reason": str(exc)},
            ) from exc

    @staticmethod
    def _read_warnings(path: Path) -> list[FigureWarning]:
        """Los avisos del job de reporte, si el worker dejó los metadatos."""
        if not path.is_file():
            return []
        try:
            payload = json.loads(_leer_texto(path))
            outcome = ReportOutcome.model_validate(payload)
        except (OSError, ValueError) as exc:
            raise PythomicsError(
                ErrorCode.E_UNEXPECTED,
                detail={"file": path.name, "reason": str(exc)},
            ) from exc
        return list(outcome.warnings)
