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

"""El paquete RAG es opcional: sin sus dependencias la API sigue arrancando (S3).

`docker/backend.Dockerfile` excluye `llama-index-embeddings-huggingface` y
`sentence-transformers` cuando `PYTHOMICS_RAG != 1`, que es el default de la
imagen de desarrollo, de la de producción y de los tres jobs de CI. Si
`app.api` importara `app.rag` a nivel de módulo, el backend entero no
arrancaría en esas imágenes.

El fallo de import se simula en un **subproceso**: recargar `app.api` en
proceso rebinda `api_mod.app` a un FastAPI nuevo (los fixtures parchean el
viejo) y deja hilos `pythomics-job-worker` colgando.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app import api as api_mod
from app.api import app as app_del_modulo
from app.paths import DATA_DIR_ENV

#: Raíz del backend: el directorio que contiene el paquete `app`.
BACKEND_DIR = Path(__file__).resolve().parents[1]

#: Rutas que dependen del paquete RAG.
RUTAS_RAG = (
    "/v1/rag/index",
    "/v1/rag/chat",
    "/v1/reporte/",
    "/v1/model_llm/",
)

#: Métodos de FastAPI que pueden registrar una ruta.
METODOS_DE_RUTA = frozenset(
    {"get", "post", "put", "delete", "patch", "head", "options"}
)

#: Script del hijo: instala un finder que rompe el import de `app.rag`.
SCRIPT_HIJO = '''
import os
import sys
from pathlib import Path


class _RomperImport:
    """Finder de `sys.meta_path` que hace fallar el import de `app.rag`."""

    def __init__(self, error):
        self._error = error

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "app.rag" or fullname.startswith("app.rag."):
            raise self._error
        return None


sys.meta_path.insert(0, _RomperImport(__ERROR__))

from app import api

esperado = Path(os.environ["PYTHOMICS_DATA_DIR"]).resolve()
if Path(api.app.state.DATA_DIR).resolve() != esperado:
    raise SystemExit("el hijo no respeta el directorio de datos del padre")

registradas = [r.path for r in api.app.routes]
cuantas = sum(1 for r in __RUTAS__ if r in registradas)
print("RESULT rag_is_none=%s routes=%d" % (api._rag is None, cuantas))
'''

#: Falta de una dependencia opcional: el caso legítimo de "RAG no instalado".
ERROR_DEPS_OPCIONALES = (
    "ModuleNotFoundError(\"No module named 'llama_index.embeddings.huggingface'\", "
    "name='llama_index.embeddings.huggingface')"
)

#: Rotura interna de `app/rag`: no es "RAG ausente", es un bug.
ERROR_INTERNO_DE_RAG = (
    "ImportError(\"cannot import name 'resolve_inventado' from 'app.paths'\")"
)

#: Falta de un módulo que no es opcional: tampoco es "RAG ausente".
ERROR_MODULO_AJENO = "ModuleNotFoundError(\"No module named 'numpy'\", name='numpy')"


def _correr_hijo(error: str, data_dir: Path) -> subprocess.CompletedProcess[str]:
    """Corre el script del hijo con el directorio de datos en un temporal."""
    env = dict(os.environ)
    env[DATA_DIR_ENV] = str(data_dir)
    script = SCRIPT_HIJO.replace("__ERROR__", error).replace(
        "__RUTAS__", repr(RUTAS_RAG)
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_el_import_sin_las_deps_opcionales_deja_rag_ausente(tmp_path: Path) -> None:
    """Sin `llama_index` la API arranca igual y las cuatro rutas RAG quedan."""
    proceso = _correr_hijo(ERROR_DEPS_OPCIONALES, tmp_path)

    assert proceso.returncode == 0, proceso.stderr
    assert "RESULT rag_is_none=True routes=4" in proceso.stdout


def test_un_import_error_interno_de_rag_no_puede_pasarse_por_rag_ausente(
    tmp_path: Path,
) -> None:
    """Un `ImportError` interno de `app/rag` revienta: no degrada a 501."""
    proceso = _correr_hijo(ERROR_INTERNO_DE_RAG, tmp_path)

    assert proceso.returncode != 0, proceso.stdout
    assert "RESULT" not in proceso.stdout
    assert "resolve_inventado" in proceso.stderr


def test_un_modulo_ajeno_ausente_no_puede_pasarse_por_rag_ausente(
    tmp_path: Path,
) -> None:
    """Falta de un módulo que no es opcional tampoco se报告中 como RAG ausente."""
    proceso = _correr_hijo(ERROR_MODULO_AJENO, tmp_path)

    assert proceso.returncode != 0, proceso.stdout
    assert "RESULT" not in proceso.stdout
    assert "numpy" in proceso.stderr


def _es_decorador_de_ruta(decorador: ast.expr) -> bool:
    """True si el decorador registra una ruta (`@app.post(...)`)."""
    return (
        isinstance(decorador, ast.Call)
        and isinstance(decorador.func, ast.Attribute)
        and decorador.func.attr in METODOS_DE_RUTA
        and isinstance(decorador.func.value, ast.Name)
        and decorador.func.value.id == "app"
    )


def _handlers_de_ruta(arbol: ast.Module) -> dict[str, ast.FunctionDef]:
    """Handlers de ruta del módulo, indexados por nombre."""
    handlers: dict[str, ast.FunctionDef] = {}
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_es_decorador_de_ruta(d) for d in nodo.decorator_list):
                handlers[nodo.name] = nodo
    return handlers


def _lineas_de_uso_de_rag(handler: ast.FunctionDef) -> list[int]:
    """Líneas en las que el handler lee `_rag.<algo>`."""
    return [
        nodo.lineno
        for nodo in ast.walk(handler)
        if isinstance(nodo, ast.Attribute)
        and isinstance(nodo.value, ast.Name)
        and nodo.value.id == "_rag"
    ]


def _lineas_del_guard(handler: ast.FunctionDef) -> list[int]:
    """Líneas en las que el handler llama a `_requerir_rag`."""
    return [
        nodo.lineno
        for nodo in ast.walk(handler)
        if isinstance(nodo, ast.Call)
        and isinstance(nodo.func, ast.Name)
        and nodo.func.id == "_requerir_rag"
    ]


def test_todo_handler_de_rag_llama_al_guard_antes_de_usarlo() -> None:
    """Ninguna ruta nueva puede usar `_rag` sin pasar antes por el guard."""
    arbol = ast.parse((BACKEND_DIR / "app" / "api.py").read_text(encoding="utf-8-sig"))
    handlers = _handlers_de_ruta(arbol)
    assert handlers, "no se encontró ningún handler de ruta"

    delegables = {
        nombre
        for nombre, handler in handlers.items()
        if _lineas_de_uso_de_rag(handler)
    }
    sin_guard: list[str] = []
    for nombre, handler in handlers.items():
        usos = _lineas_de_uso_de_rag(handler)
        delegaciones = [
            nodo.lineno
            for nodo in ast.walk(handler)
            if isinstance(nodo, ast.Call)
            and isinstance(nodo.func, ast.Name)
            and nodo.func.id in delegables
            and nodo.func.id != nombre
        ]
        if not usos and not delegaciones:
            continue
        guards = _lineas_del_guard(handler)
        primero = min(usos + delegaciones)
        if not guards or min(guards) >= primero:
            sin_guard.append(f"{nombre} (guard={guards}, uso={usos + delegaciones})")

    assert not sin_guard, (
        "handlers de RAG sin guard previo: " + ", ".join(sin_guard)
    )


@pytest.mark.parametrize(
    ("ruta", "cuerpo"),
    [
        ("/v1/rag/index", {"include_jobs": False}),
        ("/v1/rag/chat", {"question": "¿Cómo leo el loading plot?"}),
        ("/v1/model_llm/", {"question": "¿Cómo leo el loading plot?"}),
    ],
)
def test_sin_rag_instalado_los_endpoints_responden_501(
    client: Any, ruta: str, cuerpo: dict[str, Any]
) -> None:
    """Sin las deps, 501 con el sobre uniforme: no un NameError ni un 500."""
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(api_mod, "_rag", None)
    try:
        respuesta = client.post(ruta, json=cuerpo)
    finally:
        monkeypatch.undo()

    assert respuesta.status_code == 501, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_NOT_IMPLEMENTED"
    assert set(error) == {"code", "message_key", "detail"}
    assert error["detail"]["endpoint"] == ruta


def test_el_reporte_no_exige_el_stack_rag_sin_la_narrativa(client: Any) -> None:
    """S4: sin las deps opcionales, el PDF determinista se puede pedir igual."""
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(api_mod, "_rag", None)
    try:
        respuesta = client.post(
            "/v1/reporte/",
            json={"job_id": "job_000000000000", "language": "es"},
        )
    finally:
        monkeypatch.undo()

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_JOB_NOT_FOUND"


def test_la_narrativa_del_reporte_exige_el_stack_rag(client: Any) -> None:
    """Pedida la narrativa sin las deps, el error es el del LLM, no el del job."""
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(api_mod, "_rag", None)
    try:
        respuesta = client.post(
            "/v1/reporte/",
            json={
                "job_id": "job_000000000000",
                "language": "es",
                "include_llm_narrative": True,
            },
        )
    finally:
        monkeypatch.undo()

    assert respuesta.status_code == 503, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_RAG_LLM_UNAVAILABLE"
    assert error["message_key"] == "errors.ragLlmUnavailable"


def test_con_rag_disponible_los_endpoints_sigan_sin_501(client: Any) -> None:
    """Con el paquete presente, el guard es transparente: no cambia la respuesta."""
    falso = SimpleNamespace(
        build_or_load_index=lambda **kw: (
            object(),
            {"documents": 3, "chunks": 7, "index_dir": "/tmp/indice"},
        ),
        answer_question=lambda pregunta, **kw: {"answer": "ok", "sources": []},
        generate_job_report=lambda job_id, **kw: {
            "job_id": job_id,
            "filename": "reporte.pdf",
            "path": "/tmp/reporte.pdf",
        },
    )

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(api_mod, "_rag", falso)
    try:
        indice = client.post("/v1/rag/index", json={"include_jobs": False})
        chat = client.post("/v1/rag/chat", json={"question": "hola"})
        alias = client.post("/v1/model_llm/", json={"question": "hola"})
    finally:
        monkeypatch.undo()

    assert indice.status_code == 200, indice.text
    assert indice.json() == {
        "documents": 3,
        "chunks": 7,
        "index_dir": "/tmp/indice",
    }
    assert chat.status_code == 200, chat.text
    assert chat.json()["answer"] == "ok"
    assert alias.status_code == 200, alias.text


def test_un_body_invalido_devuelve_422_con_el_sobre_crudo(client: Any) -> None:
    """Sin body válido, FastAPI responde 422 con su sobre crudo, no con el del repo.

    La validación de Pydantic corre antes del handler, así que el guard de RAG
    no llega a ejecutarse: es el comportamiento global de la API.
    """
    respuesta = client.post("/v1/reporte/")

    assert respuesta.status_code == 422, respuesta.text
    cuerpo = respuesta.json()
    assert "error" not in cuerpo
    assert isinstance(cuerpo["detail"], list)


def test_el_modulo_de_api_no_se_recarga_en_proceso() -> None:
    """El `FastAPI` que ven los fixtures es el mismo que importa el módulo."""
    assert app_del_modulo is api_mod.app


def test_no_se_acumulan_hilos_de_worker() -> None:
    """Recargar `app.api` multiplicaba los hilos `pythomics-job-worker`."""
    vivos = [
        t
        for t in threading.enumerate()
        if t.name == "pythomics-job-worker" and t.is_alive()
    ]

    assert len(vivos) <= 2, [t.name for t in vivos]
