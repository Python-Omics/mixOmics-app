"""Configuración del RAG local.

Valores por defecto pensados para ejecución 100% local:
- Embeddings: sentence-transformers (HuggingFace) en CPU.
- LLM: Ollama corriendo en localhost (http://127.0.0.1:11434).

Se pueden sobreescribir con variables de entorno.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class RagSettings:
    # --- LLM (Ollama local) ---
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.1:8b"
    request_timeout: float = 120.0
    temperature: float = 0.1

    # --- Embeddings locales ---
    embed_model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    # --- Indexación / recuperación ---
    chunk_size: int = 900
    chunk_overlap: int = 120
    similarity_top_k: int = 4

    # --- Directorio de conocimiento versionado en repo (opcional) ---
    bundled_knowledge_dir: str | None = None


@lru_cache(maxsize=1)
def get_settings() -> RagSettings:
    """Lee la configuración desde variables de entorno (con defaults)."""
    bundled = os.environ.get("PYTHOMICS_BUNDLED_KNOWLEDGE_DIR")
    return RagSettings(
        ollama_base_url=os.environ.get("PYTHOMICS_OLLAMA_URL", "http://127.0.0.1:11434"),
        ollama_model=os.environ.get("PYTHOMICS_OLLAMA_MODEL", "llama3.1:8b"),
        request_timeout=float(os.environ.get("PYTHOMICS_RAG_TIMEOUT", "120")),
        temperature=float(os.environ.get("PYTHOMICS_RAG_TEMPERATURE", "0.1")),
        embed_model_name=os.environ.get(
            "PYTHOMICS_EMBED_MODEL",
            "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        ),
        chunk_size=int(os.environ.get("PYTHOMICS_RAG_CHUNK_SIZE", "900")),
        chunk_overlap=int(os.environ.get("PYTHOMICS_RAG_CHUNK_OVERLAP", "120")),
        similarity_top_k=int(os.environ.get("PYTHOMICS_RAG_TOP_K", "4")),
        bundled_knowledge_dir=bundled,
    )


def resolve_bundled_knowledge_dir() -> Path | None:
    """Ruta al conocimiento versionado en `backend/knowledge/` (si existe)."""
    settings = get_settings()
    if settings.bundled_knowledge_dir:
        p = Path(settings.bundled_knowledge_dir)
        return p if p.is_dir() else None
    # backend/app/rag/config.py -> backend/knowledge
    candidate = Path(__file__).resolve().parents[2] / "knowledge"
    return candidate if candidate.is_dir() else None
