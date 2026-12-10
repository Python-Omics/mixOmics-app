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

"""El cliente de LLM y el registro de proveedores (P1).

Lo que estos tests fijan, y por qué:

- Un cliente sirve para **cualquier** nombre de modelo. La clase `OpenAI` de
  llama_index valida el nombre contra una tabla de modelos de OpenAI y falla con
  `qwen2.5:1.5b` o `meta-llama/llama-3.1-8b-instruct`: por eso el cliente es
  una subclase que declara su propia metadata.
- El tope de salida va en `max_tokens`, no en `additional_kwargs` (que llega al
  SDK de OpenAI y no acepta `num_predict`).
- La clave **no se guarda**: se usa para la llamada y se descarta.
"""

from __future__ import annotations

import json
import urllib.error
from types import SimpleNamespace
from typing import Any

import pytest

from app.llm import (
    ErrorDeProveedor,
    construir_llm,
    estado_del_proveedor,
    listar_modelos,
    obtener_proveedor,
    preguntar,
    registro_de_proveedores,
    resumen_de_proveedores,
)
from app.llm import proveedores as mod


def test_el_registro_tiene_los_cuatro_proveedores() -> None:
    ids = set(registro_de_proveedores())
    assert ids == {"ollama", "openrouter", "openai", "groq"}


def test_ollama_es_local_y_no_pide_clave() -> None:
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None
    assert proveedor.es_local is True
    assert proveedor.requiere_clave is False
    assert proveedor.base_url.endswith("/v1")


def test_los_proveedores_remotos_piden_clave() -> None:
    for id_ in ("openrouter", "openai", "groq"):
        proveedor = obtener_proveedor(id_)
        assert proveedor is not None, id_
        assert proveedor.requiere_clave is True, id_
        assert proveedor.es_local is False, id_


def test_openrouter_manda_las_cabeceras_que_pide() -> None:
    proveedor = obtener_proveedor("openrouter")
    assert proveedor is not None
    assert "HTTP-Referer" in proveedor.cabeceras_extra
    assert "X-Title" in proveedor.cabeceras_extra


def test_un_proveedor_desconocido_no_existe() -> None:
    assert obtener_proveedor("no-existe") is None
    assert obtener_proveedor("") is None


def test_la_url_de_ollama_sigue_a_la_variable_de_entorno(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHOMICS_OLLAMA_URL", "http://otro:1234")
    assert mod.OLLAMA_URL_POR_DEFECTO != "http://otro:1234"
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None
    assert proveedor.base_url == "http://otro:1234/v1"


def test_el_cliente_acepta_cualquier_nombre_de_modelo() -> None:
    """Con la clase de llama_index pelada, esto revienta con ValueError."""
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    llm = construir_llm(proveedor, modelo="qwen2.5:1.5b")

    assert llm.model == "qwen2.5:1.5b"
    assert llm.metadata.model_name == "qwen2.5:1.5b"
    assert llm.metadata.context_window > 0


def test_el_cliente_acepta_un_modelo_de_openrouter() -> None:
    proveedor = obtener_proveedor("openrouter")
    assert proveedor is not None

    llm = construir_llm(
        proveedor, modelo="meta-llama/llama-3.1-8b-instruct:free", api_key="sk-x"
    )

    assert llm.metadata.model_name == "meta-llama/llama-3.1-8b-instruct:free"
    assert llm.api_base == "https://openrouter.ai/api/v1"


def test_el_tope_de_salida_va_en_max_tokens() -> None:
    """`additional_kwargs` llega al SDK de OpenAI, que no acepta `num_predict`."""
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    llm = construir_llm(proveedor, modelo="qwen2.5:1.5b", max_tokens=321)

    assert llm.max_tokens == 321
    assert "num_predict" not in llm.additional_kwargs


def test_un_proveedor_remoto_sin_clave_falla() -> None:
    proveedor = obtener_proveedor("openrouter")
    assert proveedor is not None

    with pytest.raises(ValueError):
        construir_llm(proveedor)


def test_ollama_no_necesita_clave_pero_se_pone_una() -> None:
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    llm = construir_llm(proveedor, modelo="qwen2.5:1.5b")

    assert llm.api_key == "ollama"


def test_la_clave_no_se_guarda_en_el_cliente() -> None:
    proveedor = obtener_proveedor("openrouter")
    assert proveedor is not None

    llm = construir_llm(proveedor, modelo="m", api_key="sk-secreta")

    # Vive en el cliente mientras dura la llamada, pero no en un archivo ni en
    # el registro de proveedores.
    assert llm.api_key == "sk-secreta"
    assert "sk-secreta" not in json.dumps(resumen_de_proveedores())


def test_el_resumen_de_proveedores_no_expone_claves() -> None:
    resumen = resumen_de_proveedores()
    assert {p["id"] for p in resumen} == {"ollama", "openrouter", "openai", "groq"}
    for proveedor in resumen:
        assert "api_key" not in proveedor
        assert "clave" not in proveedor


def test_listar_modelos_lee_la_respuesta_del_proveedor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    captured: dict[str, Any] = {}

    class _Respuesta:
        def read(self) -> bytes:
            return json.dumps(
                {"object": "list", "data": [{"id": "qwen2.5:1.5b"}, {"id": "llama3.2:1b"}]}
            ).encode()

        def __enter__(self) -> "_Respuesta":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    def _urlopen(peticion: Any, timeout: float = 0) -> _Respuesta:
        captured["url"] = getattr(peticion, "full_url", str(peticion))
        return _Respuesta()

    monkeypatch.setattr("app.llm.modelos.urllib.request.urlopen", _urlopen)

    modelos = listar_modelos(proveedor)

    assert modelos == ["llama3.2:1b", "qwen2.5:1.5b"]
    assert captured["url"].endswith("/v1/models")


def test_listar_modelos_con_ollama_sin_modelos_devuelve_lista_vacia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ollama responde `data: null` cuando no hay modelos bajados."""
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    class _Respuesta:
        def read(self) -> bytes:
            return json.dumps({"object": "list", "data": None}).encode()

        def __enter__(self) -> "_Respuesta":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(
        "app.llm.modelos.urllib.request.urlopen",
        lambda peticion, timeout=0: _Respuesta(),
    )

    assert listar_modelos(proveedor) == []


def test_un_proveedor_inalcanzable_da_error_y_no_excepcion_vacia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    def _rechazar(peticion: Any, timeout: float = 0) -> Any:
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr("app.llm.modelos.urllib.request.urlopen", _rechazar)

    with pytest.raises(ErrorDeProveedor):
        listar_modelos(proveedor)


def test_el_estato_distingue_de_no_alcanzar_de_no_tener_modelos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La UI tiene que poder decir las dos cosas por separado."""
    proveedor = obtener_proveedor("ollama")
    assert proveedor is not None

    def _rechazar(peticion: Any, timeout: float = 0) -> Any:
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr("app.llm.modelos.urllib.request.urlopen", _rechazar)
    estado = estado_del_proveedor(proveedor)
    assert estado["alcanzable"] is False
    assert estado["modelos"] == []
    assert estado["detalle"]

    class _Respuesta:
        def read(self) -> bytes:
            return json.dumps({"object": "list", "data": None}).encode()

        def __enter__(self) -> "_Respuesta":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(
        "app.llm.modelos.urllib.request.urlopen",
        lambda peticion, timeout=0: _Respuesta(),
    )
    estado = estado_del_proveedor(proveedor)
    assert estado["alcanzable"] is True
    assert estado["modelos"] == []
    assert estado["detalle"] is None


def test_preguntar_manda_el_prompt_como_mensaje_de_usuario() -> None:
    """El formato de llama_index: ChatMessage, no dict."""
    recibidos: list[Any] = []

    class _Respuesta:
        message = SimpleNamespace(content="la respuesta")

    class _LLM:
        def chat(self, mensajes: list[Any]) -> Any:
            recibidos.extend(mensajes)
            return _Respuesta()

    texto = preguntar(_LLM(), "¿qué es esto?", sistema="sos un bioinformático")

    assert texto == "la respuesta"
    assert len(recibidos) == 2
    assert recibidos[0].role.value == "system"
    assert recibidos[1].role.value == "user"
