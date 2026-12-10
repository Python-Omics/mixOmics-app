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

"""Proveedores de LLM: Ollama local y servicios externos.

Todas las rutas usan el dialecto OpenAI-compatible: el cliente habla con
`{base_url}/chat/completions` y con `{base_url}/models`. Eso permite que Ollama
(local) y OpenRouter/OpenAI/Groq (remotos) compartan el mismo cliente y el
mismo camino de código, y que la diferencia sea **solo configuración**.

Sobre la clase `OpenAI` de llama_index: valida el nombre del modelo contra una
lista fija de modelos de OpenAI y falla con cualquier otro (`qwen2.5:1.5b`,
`meta-llama/llama-3.1-8b-instruct`). Por eso `LLMCompatible` es una subclase
que declara la ventana de contexto y el tipo de modelo ella misma.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from llama_index.core.llms import ChatMessage, LLMMetadata, MessageRole
from llama_index.llms.openai import OpenAI

#: Variable de entorno con la URL base del Ollama local.
ENV_OLLAMA_URL = "PYTHOMICS_OLLAMA_URL"

#: URL por defecto del Ollama local. DENTRO de un contenedor, `127.0.0.1` es el
#: propio contenedor: por eso el compose apunta a `host.docker.internal`.
OLLAMA_URL_POR_DEFECTO = "http://127.0.0.1:11434"

#: La API de Ollama no pide clave, pero el SDK de OpenAI sí la exige.
API_KEY_OLLAMA = "ollama"


@dataclass(frozen=True)
class Proveedor:
    """Un proveedor de LLM y cómo se le habla."""

    id: str
    nombre: str
    base_url: str
    requiere_clave: bool
    #: Si es local, los datos no salen de la máquina.
    es_local: bool
    #: Modelo que se propone cuando el usuario no elige ninguno.
    modelo_por_defecto: str | None = None
    #: Cabeceras que el proveedor necesita (OpenRouter, por ejemplo).
    cabeceras_extra: dict[str, str] = field(default_factory=dict)


def _url_ollama() -> str:
    return os.environ.get(ENV_OLLAMA_URL, OLLAMA_URL_POR_DEFECTO).rstrip("/")


def _cabeceras_openrouter() -> dict[str, str]:
    """OpenRouter pide identificar la app; no es obligatorio, pero lo hace."""
    return {
        "HTTP-Referer": os.environ.get(
            "PYTHOMICS_OPENROUTER_REFERER", "http://localhost"
        ),
        "X-Title": os.environ.get("PYTHOMICS_OPENROUTER_TITLE", "Pythomics"),
    }


def registro_de_proveedores() -> dict[str, Proveedor]:
    """Los proveedores que la app conoce, con su configuración."""
    return {
        "ollama": Proveedor(
            id="ollama",
            nombre="Ollama (local)",
            base_url=f"{_url_ollama()}/v1",
            requiere_clave=False,
            es_local=True,
            modelo_por_defecto=os.environ.get("PYTHOMICS_OLLAMA_MODEL", "llama3.1:8b"),
        ),
        "openrouter": Proveedor(
            id="openrouter",
            nombre="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            requiere_clave=True,
            es_local=False,
            modelo_por_defecto="meta-llama/llama-3.1-8b-instruct:free",
            cabeceras_extra=_cabeceras_openrouter(),
        ),
        "openai": Proveedor(
            id="openai",
            nombre="OpenAI",
            base_url="https://api.openai.com/v1",
            requiere_clave=True,
            es_local=False,
            modelo_por_defecto="gpt-4o-mini",
        ),
        "groq": Proveedor(
            id="groq",
            nombre="Groq",
            base_url="https://api.groq.com/openai/v1",
            requiere_clave=True,
            es_local=False,
            modelo_por_defecto="llama-3.1-8b-instant",
        ),
    }


def obtener_proveedor(proveedor_id: str) -> Proveedor | None:
    """El proveedor con ese id, o None si no lo conocemos."""
    return registro_de_proveedores().get(str(proveedor_id or "").strip().lower())


class LLMCompatible(OpenAI):
    """Cliente OpenAI-compatible con nombre de modelo libre.

    La clase de llama_index resuelve la ventana de contexto a partir de una
    tabla de modelos de OpenAI y falla con cualquier otro nombre. Al declarar
    la metadata ella misma, sirve para Ollama y para los proveedores remotos
    (cuyos identificadores tampoco están en esa tabla).
    """

    context_window: int = 8192

    #: Por qué terminó la última respuesta ("stop", "length"...). "length"
    #: significa que el modelo se topó con el tope de tokens: la respuesta
    #: quedó **cortada**. El worker lo lee para avisar.
    ultimo_finish_reason: str | None = None

    @property
    def metadata(self) -> LLMMetadata:
        return LLMMetadata(
            context_window=self.context_window,
            num_output=self.max_tokens or -1,
            is_chat_model=True,
            is_function_calling_model=False,
            model_name=self.model,
        )

    def chat(self, messages: Any, **kwargs: Any) -> Any:
        """Guarda por qué terminó la respuesta.

        El motor de consulta no expone el `finish_reason` de la API: se lee
        de la respuesta cruda del cliente OpenAI.
        """
        respuesta = super().chat(messages, **kwargs)
        crudo = getattr(respuesta, "raw", None)
        opciones = getattr(crudo, "choices", None) if crudo is not None else None
        if opciones:
            self.ultimo_finish_reason = getattr(
                opciones[0], "finish_reason", None
            )
        return respuesta


def construir_llm(
    proveedor: Proveedor,
    *,
    modelo: str | None = None,
    api_key: str | None = None,
    timeout: float = 240.0,
    max_tokens: int = 600,
    temperatura: float = 0.1,
    context_window: int = 8192,
) -> LLMCompatible:
    """Arma el cliente de un proveedor.

    La clave no se guarda en ningún lado: llega en el request, se usa para esta
    llamada y se descarta.
    """
    clave = api_key or (API_KEY_OLLAMA if not proveedor.requiere_clave else "")
    if proveedor.requiere_clave and not clave:
        raise ValueError(f"el proveedor {proveedor.id} necesita una API key")

    return LLMCompatible(
        model=modelo or proveedor.modelo_por_defecto or "",
        api_base=proveedor.base_url,
        api_key=clave,
        temperature=temperatura,
        timeout=timeout,
        max_tokens=max_tokens,
        default_headers=proveedor.cabeceras_extra or None,
        context_window=context_window,
    )


def preguntar(llm: LLMCompatible, prompt: str, sistema: str | None = None) -> str:
    """Una pregunta al modelo, con el formato que espera llama_index."""
    mensajes: list[ChatMessage] = []
    if sistema:
        mensajes.append(ChatMessage(role=MessageRole.SYSTEM, content=sistema))
    mensajes.append(ChatMessage(role=MessageRole.USER, content=prompt))
    return str(llm.chat(mensajes).message.content or "")


def resumen_de_proveedores() -> list[dict[str, Any]]:
    """Los proveedores, en forma que la API pueda servir."""
    return [
        {
            "id": p.id,
            "nombre": p.nombre,
            "base_url": p.base_url,
            "requiere_clave": p.requiere_clave,
            "es_local": p.es_local,
            "modelo_por_defecto": p.modelo_por_defecto,
        }
        for p in registro_de_proveedores().values()
    ]
