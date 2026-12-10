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

"""Los endpoints de proveedores de LLM (P3).

Lo que fijan:

- La API key **nunca** se guarda en el backend y **nunca** aparece en una
  respuesta ni en el detalle de un error (RNF-S-1).
- Un proveedor remoto sin clave da un error claro, no un 500.
- Un proveedor que no responde da 503 con el motivo, no un reventón.
- Guardar la configuración **no** guarda la clave: solo proveedor y modelo.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.api import app
from app.auth import LLM_KEY_HEADER


def test_los_proveedores_se_listan_sin_clave(client: Any) -> None:
    respuesta = client.request("GET", "/v1/llm/proveedores")

    assert respuesta.status_code == 200, respuesta.text
    proveedores = respuesta.json()["proveedores"]
    ids = {p["id"] for p in proveedores}
    assert ids == {"ollama", "openrouter", "openai", "groq"}
    ollama = next(p for p in proveedores if p["id"] == "ollama")
    assert ollama["es_local"] is True
    assert ollama["requiere_clave"] is False
    openrouter = next(p for p in proveedores if p["id"] == "openrouter")
    assert openrouter["requiere_clave"] is True
    assert openrouter["es_local"] is False


def test_un_proveedor_desconocido_da_422(client: Any) -> None:
    respuesta = client.request("GET", "/v1/llm/modelos?proveedor=inventado")

    assert respuesta.status_code == 422, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_LLM_PROVIDER_UNKNOWN"
    assert error["message_key"] == "errors.llmProviderUnknown"
    assert "inventado" in error["detail"]["proveedor"]


def test_un_proveedor_remoto_sin_clave_da_401(client: Any) -> None:
    respuesta = client.request("GET", "/v1/llm/modelos?proveedor=openrouter")

    assert respuesta.status_code == 401, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_LLM_KEY_MISSING"
    assert error["message_key"] == "errors.llmKeyMissing"


def test_un_proveedor_inalcanzable_da_503_con_el_motivo(client: Any) -> None:
    """Ollama apagado: se dice que no se pudo contactar, con el detalle."""
    from app.llm import proveedores as mod

    original = mod.registro_de_proveedores

    def _sin_ollama() -> dict[str, Any]:
        registro = original()
        from dataclasses import replace

        registro["ollama"] = replace(
            registro["ollama"], base_url="http://127.0.0.1:1/v1"
        )
        return registro

    mod.registro_de_proveedores = _sin_ollama
    try:
        respuesta = client.request("GET", "/v1/llm/modelos?proveedor=ollama")
    finally:
        mod.registro_de_proveedores = original

    assert respuesta.status_code == 503, respuesta.text
    error = respuesta.json()["error"]
    assert error["code"] == "E_LLM_PROVIDER_UNREACHABLE"
    assert error["detail"]["proveedor"] == "ollama"
    assert error["detail"]["motivo"]


def test_la_configuracion_se_guarda_y_se_relee(
    client: Any, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHOMICS_DATA_DIR", str(data_dir))

    respuesta = client.request("POST",
        "/v1/llm/config",
        json={"proveedor": "openrouter", "modelo": "meta-llama/llama-3.1-8b-instruct:free"},
    )
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["proveedor"] == "openrouter"

    leida = client.request("GET", "/v1/llm/config")
    assert leida.status_code == 200, leida.text
    assert leida.json()["proveedor"] == "openrouter"
    assert leida.json()["modelo"] == "meta-llama/llama-3.1-8b-instruct:free"


def test_guardar_un_proveedor_desconocido_da_422(
    client: Any, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHOMICS_DATA_DIR", str(data_dir))

    respuesta = client.request("POST", "/v1/llm/config", json={"proveedor": "inventado"}
    )

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_LLM_PROVIDER_UNKNOWN"


def test_la_api_key_no_se_guarda_ni_vuelve(
    client: Any, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La clave llega por cabecera y desaparece: ni archivo, ni respuesta."""
    monkeypatch.setenv("PYTHOMICS_DATA_DIR", str(data_dir))

    respuesta = client.request("GET",
        "/v1/llm/modelos?proveedor=openrouter",
        headers={LLM_KEY_HEADER: "sk-secreta-de-prueba"},
    )

    # El proveedor remoto no es alcanzable desde la suite: da 503, pero la
    # clave no puede aparecer en la respuesta ni en el detalle del error.
    assert "sk-secreta-de-prueba" not in respuesta.text

    archivo = data_dir / "llm.json"
    if archivo.is_file():
        assert "sk-secreta-de-prueba" not in archivo.read_text(encoding="utf-8")

    # Y tampoco al guardar la configuración.
    client.request("POST", "/v1/llm/config", json={"proveedor": "ollama", "modelo": "m"})
    if archivo.is_file():
        contenido = json.loads(archivo.read_text(encoding="utf-8"))
        assert set(contenido) == {"proveedor", "modelo", "base_url"}


def test_el_cuerpo_de_la_configuracion_no_acepta_una_clave(
    client: Any, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`extra="forbid"`: mandar la clave en el cuerpo se rechaza."""
    monkeypatch.setenv("PYTHOMICS_DATA_DIR", str(data_dir))

    respuesta = client.request("POST",
        "/v1/llm/config",
        json={"proveedor": "ollama", "api_key": "sk-secreta"},
    )

    assert respuesta.status_code == 422, respuesta.text
    assert "api_key" in respuesta.text


def test_el_chat_usa_el_proveedor_configurado(
    client: Any, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El chat tiene que hablar con el proveedor que el usuario eligió.

    El caso real: con `qwen2.5:1.5b` configurado, el chat seguía usando el
    cliente global de llama_index (`llama3.1:8b`), que no existe en la
    máquina del usuario. La ruta ahora arma el cliente configurado.
    """
    from app import api as api_modulo
    from app.llm.config import ConfiguracionLLM, guardar_configuracion

    guardar_configuracion(
        ConfiguracionLLM(proveedor="ollama", modelo="qwen2.5:1.5b"),
        data_dir=data_dir,
    )

    capturado: dict[str, Any] = {}

    def _answer(*args: Any, **kwargs: Any) -> dict:
        capturado.update(kwargs)
        return {"answer": "ok", "sources": []}

    monkeypatch.setattr(api_modulo._rag, "answer_question", _answer)

    respuesta = client.post(
        "/v1/rag/chat",
        json={"question": "¿qué dice?", "language": "es"},
    )

    assert respuesta.status_code == 200, respuesta.text
    cliente = capturado.get("proveedor")
    assert cliente is not None, "el chat no usó el cliente configurado"
    assert cliente.model == "qwen2.5:1.5b"
