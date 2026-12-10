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

"""La recuperación del chat se acota (P14).

El índice del RAG tiene el conocimiento curado **y** los resultados de todos
los jobs. Sin filtro, una pregunta sobre un análisis recuperaba resultados de
otros análisis (son parecidos) y el modelo los mezclaba con el contexto del
job: la respuesta terminaba hablando de otro modelo.

Estos tests fijan que la recuperación lleva el filtro, y que el filtro deja
pasar el conocimiento curado y **solo** el job en curso.
"""

from __future__ import annotations

from typing import Any

import pytest


def test_sin_job_el_filtro_solo_deja_el_conocimiento() -> None:
    """Una pregunta general no trae resultados de análisis."""
    from app.rag.query import _filtros_de_recuperacion

    filtros = _filtros_de_recuperacion(None)

    assert len(filtros.filters) == 1
    assert filtros.filters[0].key == "source_kind"
    assert filtros.filters[0].value == "knowledge"


def test_con_job_el_filtro_deja_el_conocimiento_y_ese_job() -> None:
    """Con job: el conocimiento curado **o** ese job, nunca los demás."""
    from app.rag.query import _filtros_de_recuperacion

    filtros = _filtros_de_recuperacion("job_abc123")

    assert len(filtros.filters) == 2
    claves = {(f.key, f.value) for f in filtros.filters}
    assert ("source_kind", "knowledge") in claves
    assert ("job_id", "job_abc123") in claves
    # El "o" es lo que hace que la condición no sea una intersección.
    assert filtros.condition == "or"


def test_el_motor_de_consulta_recibe_el_filtro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El filtro tiene que llegar al motor de consulta, no quedar en el aire."""
    from app.rag import query as query_modulo

    capturado: dict[str, Any] = {}

    class _MotorFalso:
        def query(self, pregunta: str) -> Any:
            return type("Respuesta", (), {"source_nodes": []})()

    class _IndiceFalso:
        def as_query_engine(self, **kwargs: Any) -> Any:
            capturado.update(kwargs)
            return _MotorFalso()

    monkeypatch.setattr(query_modulo, "ensure_index", lambda *a, **k: _IndiceFalso())
    monkeypatch.setattr(
        query_modulo, "get_settings", lambda: type("Cfg", (), {"similarity_top_k": 4})()
    )

    query_modulo.answer_question("¿qué análisis se hizo?", job_id="job_abc123")

    filtros = capturado.get("filters")
    assert filtros is not None, capturado.keys()
    assert filtros.condition == "or"
    assert {f.key for f in filtros.filters} == {"source_kind", "job_id"}


def test_la_pregunta_sin_job_no_pide_job_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin job en curso, el filtro no menciona ningún job_id."""
    from app.rag import query as query_modulo

    capturado: dict[str, Any] = {}

    class _MotorFalso:
        def query(self, pregunta: str) -> Any:
            return type("Respuesta", (), {"source_nodes": []})()

    class _IndiceFalso:
        def as_query_engine(self, **kwargs: Any) -> Any:
            capturado.update(kwargs)
            return _MotorFalso()

    monkeypatch.setattr(query_modulo, "ensure_index", lambda *a, **k: _IndiceFalso())
    monkeypatch.setattr(
        query_modulo, "get_settings", lambda: type("Cfg", (), {"similarity_top_k": 4})()
    )

    query_modulo.answer_question("¿qué es mixOmics?")

    filtros = capturado.get("filters")
    assert filtros is not None
    assert {f.key for f in filtros.filters} == {"source_kind"}
