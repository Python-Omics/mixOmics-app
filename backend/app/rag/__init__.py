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

"""RAG local (LlamaIndex) para interpretación de resultados mixOmics y reportes.

Módulos:
- config:      configuración de LLM/embeddings/rutas.
- prompts:     prompts de sistema para Q&A y reporte.
- ingest:      carga de documentos (conocimiento + resultados de jobs).
- index_store: construcción, persistencia y carga del índice.
- query:       motor de consulta (chat) con recuperación.
- report:      generación de reportes PDF apoyada en RAG.
"""

from .config import RagSettings, get_settings
from .index_store import build_or_load_index, ensure_index
from .query import answer_question
from .report import generate_job_report

__all__ = [
    "RagSettings",
    "get_settings",
    "build_or_load_index",
    "ensure_index",
    "answer_question",
    "generate_job_report",
]
