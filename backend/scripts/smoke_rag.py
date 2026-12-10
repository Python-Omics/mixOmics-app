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

"""Prueba de humo del camino RAG: índice + consulta + reporte con narrativa.

Es la verificación que faltaba: nadie había ejecutado el camino RAG completo
de punta a punta. Comprueba la mecánica, no la calidad del texto.

Uso (con la imagen ``PYTHOMICS_RAG=1`` ya construida y levantada)::

    docker compose exec -T -e PYTHONPATH=/opt/pythomics/app/backend \
        -e PYTHOMICS_OLLAMA_MODEL=qwen2.5:1.5b \
        backend python3 scripts/smoke_rag.py

El ``PYTHONPATH`` hace falta: al correr un script por ruta, Python pone el
directorio del script en ``sys.path``, no el directorio de trabajo.

Sale con código 1 si algo del camino no anda.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FALLOS: list[str] = []


def paso(nombre: str) -> None:
    print(f"\n=== {nombre} ===")


def check(condicion: bool, mensaje: str) -> None:
    print(f"  {'OK   ' if condicion else 'FALLA'} · {mensaje}")
    if not condicion:
        FALLOS.append(mensaje)


def main() -> int:
    paso("1 · el paquete RAG se importa y la API lo ve")
    from app import api as api_mod

    check(api_mod._rag is not None, "app.api puede importar app.rag (deps instaladas)")

    from app.llm.cliente import cliente_configurado
    from app.llm.config import leer_configuracion
    from app.rag.config import get_settings

    cfg = get_settings()
    # El proveedor y el modelo effective son los de la CONFIGURACION (la que
    # elige el usuario en la app), no los del entorno: el default de la app
    # (llama3.1:8b) no esta en ninguna instalacion.
    configuracion = leer_configuracion()
    cliente = cliente_configurado()
    modelo_efectivo = configuracion.modelo or cfg.ollama_model
    print(
        f"  · LLM configurado: {configuracion.proveedor}/{modelo_efectivo}"
        f" @ {cfg.ollama_base_url}"
    )

    paso("2 · el cache del modelo de embeddings")
    cache = Path(os.environ.get("HF_HOME", ""))
    check(cache.is_dir(), f"HF_HOME existe: {cache}")
    descargado = bool(cache.is_dir()) and any(cache.rglob("*.safetensors"))
    if not descargado:
        print("  · (no esta descargado todavia: se baja al construir el indice)")

    paso("3 · Ollama responde y tiene el modelo configurado")
    modelos: list[str] = []
    try:
        with urllib.request.urlopen(f"{cfg.ollama_base_url}/api/tags", timeout=10) as r:
            modelos = [m["name"] for m in json.load(r).get("models", [])]
    except (urllib.error.URLError, OSError) as exc:
        print(f"  · Ollama no responde: {exc}")
    check(bool(modelos), f"Ollama responde en {cfg.ollama_base_url} ({len(modelos)} modelos)")
    if modelos:
        print(f"  · modelos: {', '.join(modelos)}")
        # El modelo configurado tiene que existir en Ollama: el default de la
        # app (llama3.1:8b) no esta en ninguna instalacion.
        check(
            modelo_efectivo in modelos,
            f"el modelo configurado esta en Ollama: {modelo_efectivo}",
        )
        if modelo_efectivo not in modelos:
            print("  · (elegi el modelo en Servicios externos, en la app)")

    paso("4 · el indice se construye (o ya estaba)")
    from app.rag.index_store import ensure_index

    t0 = time.time()
    try:
        indice = ensure_index()
        check(indice is not None, f"indice disponible en {time.time() - t0:.1f}s")
    except Exception as exc:
        check(False, f"el indice no se pudo construir: {type(exc).__name__}: {exc}")
        return 1

    check(
        any(cache.rglob("*.safetensors")),
        "el modelo de embeddings quedo cacheado en el directorio de la app",
    )

    paso("5 · una consulta devuelve respuesta y fuentes")
    from app.rag.query import answer_question

    try:
        salida = answer_question(
            "¿Que variables tienen el peso mas alto? Responde en una frase.",
            language="es",
            proveedor=cliente,
        )
    except Exception as exc:
        check(False, f"la consulta fallo: {type(exc).__name__}: {exc}")
        return 1

    respuesta = str(salida.get("answer", ""))
    check(bool(respuesta.strip()), f"la consulta devolvio texto ({len(respuesta)} caracteres)")
    check(bool(salida.get("sources")), f"la consulta devolvio {len(salida.get('sources') or [])} fuentes")
    print(f"  · respuesta (300 primeros caracteres):\n    {respuesta[:300]}")

    paso("6 · el reporte con narrativa usa el LLM")
    from app.paths import resolve_jobs_dir

    jobs = [j for j in resolve_jobs_dir().glob("job_*") if (j / "result.json").is_file()]
    check(bool(jobs), f"hay jobs con resultado para resumir ({len(jobs)})")
    if not jobs:
        return 1

    job = max(jobs, key=lambda j: j.stat().st_mtime)
    resultado = json.loads((job / "result.json").read_text(encoding="utf-8"))
    from app.llm.cliente import cliente_configurado
    from app.rag.report import _build_narrative

    # El cliente configurado, como el worker: si la narrativa usara el cliente
    # global, hablaría con el modelo del entorno (que puede no estar
    # instalado en esta máquina).
    cliente = cliente_configurado()
    try:
        narrativa = _build_narrative(job.name, "es", proveedor=cliente)
    except Exception as exc:
        check(False, f"la narrativa fallo: {type(exc).__name__}: {exc}")
        return 1

    check(bool(narrativa.strip()), f"la narrativa tiene texto ({len(narrativa)} caracteres)")
    # El corte se comprueba con el `finish_reason` de la API: "length" quiere
    # decir que el modelo se topó con el tope de tokens y la respuesta quedó
    # a medias (era lo que pasaba con el tope de 600).
    check(
        getattr(cliente, "ultimo_finish_reason", None) != "length",
        "la narrativa no se cortó por el tope de tokens",
    )
    # El modelo escribe markdown: el motor lo convierte para el PDF.
    check("###" in narrativa, "la narrativa viene en markdown (encabezados)")
    print(f"  · narrativa (300 primeros caracteres):\n    {narrativa[:300]}")

    paso("7 · el PDF determinista (sin LLM) sigue funcionando")
    from app.report import generar_reporte

    salida_pdf = generar_reporte(
        resultado=resultado,
        destino=Path("/tmp/smoke_rag.pdf"),
        idioma="es",
    )
    check(salida_pdf["paginas"] > 0, f"PDF determinista: {salida_pdf['paginas']} paginas")

    print("\n" + "=" * 60)
    if FALLOS:
        print(f"FALLARON {len(FALLOS)} comprobaciones:")
        for f in FALLOS:
            print(f"  · {f}")
        return 1
    print("El camino RAG funciona de punta a punta.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
