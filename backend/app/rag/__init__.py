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
